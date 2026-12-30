"""The sentence-transformers model behind the classifier, run on CPU.

Imported by name at run time: the library comes with the ``model`` extra only.
"""

import importlib
import threading
from collections.abc import Sequence
from typing import Protocol, cast

from trellis_core.cpu import limit_torch_threads
from trellis_core.errors import ConfigurationError


class Embedder(Protocol):
    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        """One vector of length 1 for each text."""
        ...


class _Vectors(Protocol):
    def tolist(self) -> list[list[float]]: ...


class _Model(Protocol):
    def encode(self, sentences: list[str], *, normalize_embeddings: bool) -> _Vectors: ...


class _ModelFactory(Protocol):
    def __call__(
        self,
        model_name_or_path: str,
        *,
        revision: str,
        device: str,
        model_kwargs: dict[str, str],
    ) -> _Model: ...


class SentenceTransformerEmbedder:
    def __init__(self, model: str, revision: str) -> None:
        try:
            library = importlib.import_module("sentence_transformers")
        except ImportError as missing:
            raise ConfigurationError(
                "the model runtime is not installed: add the 'model' extra of trellis-video-public-sort"
            ) from missing
        limit_torch_threads()
        # One inference at a time: each uses every CPU the worker has.
        self._turn = threading.Lock()
        factory = cast(_ModelFactory, library.SentenceTransformer)
        # float32: the weights are stored in half precision, which is slow on CPU.
        self._model = factory(
            model, revision=revision, device="cpu", model_kwargs={"dtype": "float32"}
        )

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        with self._turn:
            return self._model.encode(list(texts), normalize_embeddings=True).tolist()
