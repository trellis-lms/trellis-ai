"""Where a job's translators come from: the backend's admin page, or the environment for a dry run."""

from collections.abc import Sequence
from typing import Protocol

from pydantic import SecretStr

from trellis_core.errors import TrellisError
from trellis_core.logs import get_logger
from trellis_core.secrets import SecretRegistry
from trellis_sdk.generated.models.translation_provider import (
    ReportTranslationKeyRefusedRequest,
    ReportTranslationTokensRequest,
    WorkerTranslationProviderView,
)
from trellis_sdk.generated.resources.translation_provider import TranslationProviderResource
from trellis_video_transcript.translation.config import VideoTranslationConfig
from trellis_video_transcript.translation.constants import LlmProvider
from trellis_video_transcript.translation.errors import ProviderUnavailableError
from trellis_video_transcript.translation.llm import (
    FailoverTranslator,
    LlmModel,
    PydanticAiTranslator,
    build_model,
    select_translator,
)
from trellis_video_transcript.translation.provider import Translator

_log = get_logger(__name__)
_LOG_MASK_NAME = "translation provider key"


class JobTranslator(Translator, Protocol):
    def finish(self) -> None:
        """Called once when the job is over, however it went."""
        ...


class TranslatorSource(Protocol):
    def for_job(self) -> JobTranslator | None:
        """The translators of the providers usable now, or None when there is none."""
        ...


class EnvironmentTranslators:
    """``control = "local"``: the providers of the config file with the environment's keys."""

    def __init__(self, translator: FailoverTranslator | None) -> None:
        self._translator = translator

    @classmethod
    def select(
        cls, config: VideoTranslationConfig, keys: dict[LlmProvider, SecretStr | None]
    ) -> "EnvironmentTranslators":
        return cls(select_translator(config, keys))

    def for_job(self) -> JobTranslator | None:
        return self._translator


class BackendTranslators:
    """Asks the backend at every job, so a key saved in the admin page works without a restart.

    Keys stay in memory only. Refused keys are reported back, and so are the tokens used.
    """

    def __init__(
        self, resource: TranslationProviderResource, config: VideoTranslationConfig
    ) -> None:
        self._resource = resource
        self._config = config
        # The provider clients, kept while the admin changes neither the key nor the model.
        self._models: dict[tuple[LlmProvider, str, str], LlmModel] = {}

    def for_job(self) -> JobTranslator | None:
        try:
            saved = self._resource.read_translation_provider_keys()
        except TrellisError as exc:
            raise ProviderUnavailableError("the translation providers could not be read") from exc
        models: dict[tuple[LlmProvider, str, str], LlmModel] = {}
        translators: list[PydanticAiTranslator] = []
        revisions: dict[LlmProvider, str] = {}
        for entry in saved:
            SecretRegistry.default().register(_LOG_MASK_NAME, entry.key)
            provider = LlmProvider(entry.provider.value.lower())
            identity = (provider, entry.model, entry.revision)
            models[identity] = self._models.get(identity) or self._build(provider, entry)
            revisions[provider] = entry.revision
            translators.append(
                PydanticAiTranslator(
                    provider,
                    models[identity],
                    max_output_tokens=self._config.max_output_tokens,
                    timeout_s=self._config.request_timeout_s,
                    word_meanings=self._config.word_meanings,
                )
            )
        self._models = models
        if not translators:
            return None
        return _ReportedTranslators(self._resource, translators, revisions)

    def _build(self, provider: LlmProvider, entry: WorkerTranslationProviderView) -> LlmModel:
        return build_model(
            provider, entry.model, SecretStr(entry.key), self._config.request_timeout_s
        )


class _ReportedTranslators(FailoverTranslator):
    """One job's providers; what the backend should know about them is sent as it happens."""

    def __init__(
        self,
        resource: TranslationProviderResource,
        translators: Sequence[PydanticAiTranslator],
        revisions: dict[LlmProvider, str],
    ) -> None:
        super().__init__(translators)
        self._resource = resource
        self._revisions = revisions
        self._all = tuple(translators)

    def key_refused(self, provider: LlmProvider) -> None:
        try:
            self._resource.report_translation_key_refused(
                ReportTranslationKeyRefusedRequest.model_validate(
                    {"provider": provider.name, "revision": int(self._revisions[provider])}
                )
            )
        except TrellisError:
            # The next job finds out again.
            _log.warning("could not report a refused key", provider=provider.value)

    def finish(self) -> None:
        for translator in self._all:
            used = translator.take_usage()
            if not used.input_tokens and not used.output_tokens:
                continue
            try:
                self._resource.report_translation_tokens(
                    ReportTranslationTokensRequest.model_validate(
                        {
                            "provider": translator.provider.name,
                            "inputTokens": used.input_tokens,
                            "outputTokens": used.output_tokens,
                        }
                    )
                )
            except TrellisError:
                # A lost count must not cost the translation that was paid for.
                _log.warning(
                    "could not report the tokens used",
                    provider=translator.provider.value,
                    input_tokens=used.input_tokens,
                    output_tokens=used.output_tokens,
                )
