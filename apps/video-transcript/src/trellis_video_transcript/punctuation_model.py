"""The punctuation model behind :mod:`trellis_video_transcript.punctuation`, run on CPU.

Its libraries are imported by name at run time: they come with the ``punctuation`` extra only.
"""

import importlib
import importlib.util
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol, TypedDict, cast

from trellis_core.cpu import usable_cpus
from trellis_core.env_vars import environ_snapshot
from trellis_core.errors import ConfigurationError
from trellis_core.json_types import JsonValue, as_json_value
from trellis_core.logs import get_logger
from trellis_video_transcript.constants import (
    PUNCTUATION_CONFIG_FILE,
    PUNCTUATION_GRAPH_FILE,
    PUNCTUATION_MODEL,
    PUNCTUATION_MODEL_REVISION,
    PUNCTUATION_NO_MARK_LABELS,
    PUNCTUATION_TOKENIZER_FILE,
    RUNTIME_TELEMETRY_OFF_VARIABLE,
)
from trellis_video_transcript.punctuation import ModelPunctuator, Piece, PiecePrediction

_LIBRARIES = ("huggingface_hub", "numpy", "onnxruntime", "sentencepiece", "yaml")
# The model's own limit counts the start and end markers around the pieces.
_MARKERS = 2

_log = get_logger(__name__)


class _Download(Protocol):
    def __call__(self, repo_id: str, filename: str, *, revision: str) -> str: ...


class _Offsets(TypedDict):
    ids: list[int]
    pieces: list[str]
    offsets: list[tuple[int, int]]


class _Tokenizer(Protocol):
    def encode(self, text: str, *, out_type: str) -> _Offsets: ...

    def bos_id(self) -> int: ...

    def eos_id(self) -> int: ...


class _TokenizerFactory(Protocol):
    def __call__(self, *, model_file: str) -> _Tokenizer: ...


class _Array(Protocol):
    def tolist(self) -> list[list[JsonValue]]: ...


class _Session(Protocol):
    def run(self, outputs: None, inputs: dict[str, object]) -> list[_Array]: ...


class _SessionOptions(Protocol):
    intra_op_num_threads: int
    inter_op_num_threads: int


class _SessionOptionsFactory(Protocol):
    def __call__(self) -> _SessionOptions: ...


class _SessionFactory(Protocol):
    def __call__(
        self, path: str, *, sess_options: _SessionOptions, providers: list[str]
    ) -> _Session: ...


class _ArrayFactory(Protocol):
    def __call__(self, values: list[list[int]], dtype: str) -> object: ...


class _ParseYaml(Protocol):
    def __call__(self, text: str) -> object: ...


def load_punctuator(budget_s: float) -> ModelPunctuator | None:
    """``None`` when the ``punctuation`` extra is not installed, or when the runtime would send
    telemetry: ONNX Runtime does so unless the variable is set before it starts, and the process
    environment is never written here."""
    if not all(importlib.util.find_spec(name) is not None for name in _LIBRARIES):
        _log.warning("punctuation is not restored: the 'punctuation' extra is not installed")
        return None
    if environ_snapshot().get(RUNTIME_TELEMETRY_OFF_VARIABLE) != "1":
        _log.warning(
            "punctuation is not restored: the model runtime's telemetry is not switched off",
            variable=RUNTIME_TELEMETRY_OFF_VARIABLE,
        )
        return None
    return ModelPunctuator(OnnxTokenModel, budget_s)


class OnnxTokenModel:
    def __init__(self) -> None:
        hub, numpy, runtime, tokenizers, yaml = map(importlib.import_module, _LIBRARIES)
        download = cast(_Download, hub.hf_hub_download)

        def fetch(filename: str) -> str:
            return download(PUNCTUATION_MODEL, filename, revision=PUNCTUATION_MODEL_REVISION)

        config = as_json_value(
            cast(_ParseYaml, yaml.safe_load)(
                Path(fetch(PUNCTUATION_CONFIG_FILE)).read_text(encoding="utf-8")
            )
        )
        if not isinstance(config, dict):
            raise ConfigurationError("the punctuation model's config is not a table")
        self._before = _labels(config, "pre_labels")
        self._after = _labels(config, "post_labels")
        max_length = config.get("max_length")
        if not isinstance(max_length, int):
            raise ConfigurationError("the punctuation model's config has no max_length")
        self.max_pieces = max_length - _MARKERS
        factory = cast(_TokenizerFactory, tokenizers.SentencePieceProcessor)
        self._tokenizer = factory(model_file=fetch(PUNCTUATION_TOKENIZER_FILE))
        session = cast(_SessionFactory, runtime.InferenceSession)
        options = cast(_SessionOptionsFactory, runtime.SessionOptions)()
        options.intra_op_num_threads = usable_cpus()
        options.inter_op_num_threads = 1
        self._session = session(
            fetch(PUNCTUATION_GRAPH_FILE),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self._array = cast(_ArrayFactory, numpy.array)

    def encode(self, text: str) -> list[Piece]:
        encoded = self._tokenizer.encode(text, out_type="offset_mapping")
        return [
            Piece(piece_id, piece, start, end)
            for piece_id, piece, (start, end) in zip(
                encoded["ids"], encoded["pieces"], encoded["offsets"], strict=True
            )
        ]

    def predict(self, piece_ids: Sequence[int]) -> list[PiecePrediction]:
        ids = [self._tokenizer.bos_id(), *piece_ids, self._tokenizer.eos_id()]
        outputs = self._session.run(None, {"input_ids": self._array([ids], "int64")})
        # Outputs are marks before, marks after, capitals and sentence ends, for one text.
        before, after, capitals = (output.tolist()[0] for output in outputs[:3])
        return [
            PiecePrediction(
                _mark(self._before, before[index]),
                _mark(self._after, after[index]),
                _flags(capitals[index]),
            )
            for index in range(1, len(ids) - 1)
        ]


def _labels(config: dict[str, JsonValue], name: str) -> list[str]:
    labels = config.get(name)
    if not isinstance(labels, list):
        raise ConfigurationError("the punctuation model's config has no labels")
    return ["" if label in PUNCTUATION_NO_MARK_LABELS else str(label) for label in labels]


def _mark(labels: Sequence[str], index: JsonValue) -> str:
    return labels[cast(int, index)]


def _flags(values: JsonValue) -> tuple[bool, ...]:
    return tuple(bool(value) for value in cast(list[JsonValue], values))
