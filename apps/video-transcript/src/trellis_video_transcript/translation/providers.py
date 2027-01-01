"""Where a job's translators come from: the backend's admin page, or the environment for a dry run."""

import threading
from collections.abc import Sequence
from typing import Protocol

import httpx
from pydantic import SecretStr

from trellis_core.errors import TrellisError
from trellis_core.logs import get_logger
from trellis_core.secrets import SecretRegistry
from trellis_sdk.generated.models.translation_provider import (
    ReleaseTranslationCharactersRequest,
    ReportTranslationKeyAnsweredRequest,
    ReportTranslationKeyLimitedRequest,
    ReportTranslationKeyRefusedRequest,
    ReportTranslationTokensRequest,
    ReserveTranslationCharactersRequest,
    SettleTranslationCharactersRequest,
    WorkerTranslationProviderView,
)
from trellis_sdk.generated.resources.translation_provider import TranslationProviderResource
from trellis_video_transcript.translation.config import VideoTranslationConfig
from trellis_video_transcript.translation.constants import LlmProvider
from trellis_video_transcript.translation.deadline import Deadline
from trellis_video_transcript.translation.errors import ProviderLimit, ProviderUnavailableError
from trellis_video_transcript.translation.google import GoogleTranslator
from trellis_video_transcript.translation.llm import (
    FailoverTranslator,
    LlmModel,
    PydanticAiTranslator,
    build_model,
    select_models,
)
from trellis_video_transcript.translation.pool import ProviderPool
from trellis_video_transcript.translation.provider import ProviderTranslator, Translator

_log = get_logger(__name__)
_LOG_MASK_NAME = "translation provider key"


class JobTranslator(Translator, Protocol):
    throttled: bool

    def within(self, deadline: Deadline) -> None:
        """Bounds the job that follows."""
        ...

    def finish(self) -> None:
        """Called once when the job is over, however it went."""
        ...


class TranslatorSource(Protocol):
    def for_job(self) -> JobTranslator | None:
        """The translators of the providers usable now, or None when there is none."""
        ...


def _translator(
    provider: LlmProvider, model: LlmModel, config: VideoTranslationConfig
) -> PydanticAiTranslator:
    """One job's own: it counts the job's tokens."""
    return PydanticAiTranslator(
        provider,
        model,
        max_output_tokens=config.max_output_tokens,
        timeout_s=config.request_timeout_s,
        word_meanings=config.word_meanings,
    )


class EnvironmentTranslators:
    """``control = "local"``: the providers of the config file with the environment's keys."""

    def __init__(
        self,
        models: Sequence[tuple[LlmProvider, LlmModel]],
        config: VideoTranslationConfig,
        pool: ProviderPool,
    ) -> None:
        self._models = models
        self._config = config
        self._pool = pool

    @classmethod
    def select(
        cls,
        config: VideoTranslationConfig,
        keys: dict[LlmProvider, SecretStr | None],
        pool: ProviderPool,
    ) -> "EnvironmentTranslators":
        return cls(select_models(config, keys), config, pool)

    def for_job(self) -> JobTranslator | None:
        if not self._models:
            return None
        return FailoverTranslator(
            [_translator(provider, model, self._config) for provider, model in self._models],
            call_timeout_s=self._config.request_timeout_s,
            pool=self._pool,
        )


class _BackendLedger:
    """The backend's count of the characters sent to a provider billed by them."""

    def __init__(self, resource: TranslationProviderResource, provider: LlmProvider) -> None:
        self._resource = resource
        self._provider = provider

    def reserve(self, key: str, characters: int) -> bool:
        try:
            return self._resource.reserve_translation_characters(
                ReserveTranslationCharactersRequest.model_validate(
                    {"key": key, "provider": self._provider.name, "characters": characters}
                )
            ).granted
        except TrellisError as exc:
            # Without a booking nothing is sent; one made unheard stays counted, the safe side.
            raise ProviderUnavailableError("the characters could not be booked") from exc

    def settle(self, key: str, characters: int) -> None:
        try:
            self._resource.settle_translation_characters(
                SettleTranslationCharactersRequest.model_validate(
                    {"key": key, "characters": characters}
                )
            )
        except TrellisError:
            # It stays reserved, which counts against the limit like spent.
            _log.warning("could not settle booked characters", characters=characters)

    def release(self, key: str) -> None:
        try:
            self._resource.release_translation_characters(
                ReleaseTranslationCharactersRequest.model_validate({"key": key})
            )
        except TrellisError:
            _log.warning("could not release booked characters")


class BackendTranslators:
    """Asks the backend at every job, so a key saved in the admin page works without a restart.

    Keys stay in memory only. Refused keys are reported back, and so are the tokens used.
    """

    def __init__(
        self,
        resource: TranslationProviderResource,
        config: VideoTranslationConfig,
        pool: ProviderPool | None = None,
    ) -> None:
        self._resource = resource
        self._config = config
        self._pool = pool or ProviderPool(config.max_calls_per_provider)
        self._http = httpx.Client()
        # The provider clients, kept while the admin changes neither the key nor the model.
        self._models_lock = threading.Lock()
        self._models: dict[tuple[LlmProvider, str, str], LlmModel] = {}

    def for_job(self) -> JobTranslator | None:
        try:
            saved = self._resource.read_translation_provider_keys()
        except TrellisError as exc:
            raise ProviderUnavailableError("the translation providers could not be read") from exc
        translators: list[ProviderTranslator] = []
        revisions: dict[LlmProvider, str] = {}
        limited: set[LlmProvider] = set()
        with self._models_lock:
            models: dict[tuple[LlmProvider, str, str], LlmModel] = {}
            for entry in saved:
                SecretRegistry.default().register(_LOG_MASK_NAME, entry.key)
                provider = LlmProvider(entry.provider.value.lower())
                revisions[provider] = entry.revision
                if entry.limited:
                    limited.add(provider)
                if provider is LlmProvider.GOOGLE_TRANSLATE:
                    translators.append(self._google(entry))
                    continue
                identity = (provider, entry.model, entry.revision)
                models[identity] = self._models.get(identity) or self._build(provider, entry)
                translators.append(_translator(provider, models[identity], self._config))
            self._models = models
        if not translators:
            return None
        return _ReportedTranslators(
            self._resource,
            translators,
            revisions,
            limited,
            self._pool,
            self._config.request_timeout_s,
        )

    def _google(self, entry: WorkerTranslationProviderView) -> GoogleTranslator:
        return GoogleTranslator(
            entry.model,
            SecretStr(entry.key),
            _BackendLedger(self._resource, LlmProvider.GOOGLE_TRANSLATE),
            self._http,
            timeout_s=self._config.request_timeout_s,
        )

    def _build(self, provider: LlmProvider, entry: WorkerTranslationProviderView) -> LlmModel:
        return build_model(
            provider, entry.model, SecretStr(entry.key), self._config.request_timeout_s
        )


class _ReportedTranslators(FailoverTranslator):
    """One job's providers; what the backend should know about them is sent as it happens."""

    def __init__(
        self,
        resource: TranslationProviderResource,
        translators: Sequence[ProviderTranslator],
        revisions: dict[LlmProvider, str],
        limited: set[LlmProvider],
        pool: ProviderPool,
        call_timeout_s: float,
    ) -> None:
        super().__init__(translators, call_timeout_s=call_timeout_s, pool=pool)
        self._resource = resource
        self._revisions = revisions
        self._all = tuple(translators)
        # What the backend holds about each limited provider, so only a change is reported. None for
        # a limit noted before this job, whose kind the worker is not told.
        self._limits: dict[LlmProvider, ProviderLimit | None] = dict.fromkeys(limited)
        self._report_lock = threading.Lock()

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

    def provider_limited(self, provider: LlmProvider, limit: ProviderLimit) -> None:
        with self._report_lock:
            if self._limits.get(provider) is limit:
                return
            try:
                self._resource.report_translation_key_limited(
                    ReportTranslationKeyLimitedRequest.model_validate(
                        {
                            "provider": provider.name,
                            "revision": int(self._revisions[provider]),
                            "limit": limit.value,
                        }
                    )
                )
            except TrellisError:
                # The next answer of this kind is reported again.
                _log.warning("could not report a limited provider", provider=provider.value)
            else:
                self._limits[provider] = limit

    def provider_answered(self, provider: LlmProvider) -> None:
        with self._report_lock:
            if provider not in self._limits:
                return
            try:
                self._resource.report_translation_key_answered(
                    ReportTranslationKeyAnsweredRequest.model_validate(
                        {"provider": provider.name, "revision": int(self._revisions[provider])}
                    )
                )
            except TrellisError:
                _log.warning("could not report an answering provider", provider=provider.value)
            else:
                del self._limits[provider]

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
