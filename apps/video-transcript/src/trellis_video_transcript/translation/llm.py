"""Line translation through Pydantic AI: structured output, validation retries, one class for every vendor."""

import math
from collections.abc import Mapping, Sequence
from typing import Self

import anthropic
import openai
from pydantic import (
    BaseModel,
    ConfigDict,
    ModelWrapValidatorHandler,
    SecretStr,
    ValidationError,
    model_validator,
)
from pydantic_ai import Agent, ModelRetry, NativeOutput, RunContext
from pydantic_ai.exceptions import ModelAPIError, ModelHTTPError, UnexpectedModelBehavior
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import RunUsage

from trellis_core.logs import get_logger
from trellis_video_transcript.translation.config import VideoTranslationConfig
from trellis_video_transcript.translation.constants import (
    AUTH_STATUS_CODES,
    DEFAULT_BATCH_SIZE,
    KEY_REFUSED_MARKERS,
    MAX_MEANING_CHARS,
    MAX_WORD_CHARS,
    NO_CREDIT_MARKERS,
    NO_CREDIT_STATUS,
    OPENAI_REASONING_OFF_PREFIX,
    OUTPUT_RETRIES,
    RATE_LIMIT_STATUS,
    SERVER_ERROR_STATUS_FLOOR,
    UNKNOWN_MODEL_MARKERS,
    UNKNOWN_MODEL_STATUS,
    WORDS_PER_DEFAULT_BATCH,
    LlmProvider,
)
from trellis_video_transcript.translation.errors import (
    ProviderQuotaError,
    ProviderRejectedError,
    ProviderUnavailableError,
    Rejection,
    TranslationRefusedError,
)
from trellis_video_transcript.translation.model import (
    TranslatedBatch,
    TranslationFailureCode,
    WordMeaning,
    fits_backend_text,
)
from trellis_video_transcript.translation.prompt import (
    SYSTEM_PROMPT,
    WORDS_SYSTEM_PROMPT,
    build_prompt,
)

_log = get_logger(__name__)

type LlmModel = GoogleModel | AnthropicModel | OpenAIChatModel


class TranslatedLine(BaseModel):
    model_config = ConfigDict(extra="ignore")
    index: int
    text: str


class AnsweredWord(BaseModel):
    model_config = ConfigDict(extra="ignore")
    word: str
    meaning: str
    line: int

    @model_validator(mode="wrap")
    @classmethod
    def _blank_when_malformed(cls, data: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        # A bad word must not cost a retry of the translations: it becomes an entry that the
        # filter drops and counts.
        try:
            return handler(data)
        except ValidationError:
            return cls(word="", meaning="", line=-1)


class TranslationAnswer(BaseModel):
    """What the model must return: one translation per numbered line, and optionally words."""

    model_config = ConfigDict(extra="ignore")
    translations: list[TranslatedLine]
    words: list[AnsweredWord] | None = None


def build_model(
    provider: LlmProvider, model_name: str, api_key: SecretStr, timeout_s: float
) -> LlmModel:
    """The Pydantic AI model of ``provider``; the key goes to the provider object, not the environment."""
    key = api_key.get_secret_value()
    # The SDKs' own retries are off (max_retries=0): the pipeline owns retries, backoff and the DLQ,
    # and a quota error must reach the failover at once instead of after the SDK's backoff.
    match provider:
        case LlmProvider.GEMINI:
            return GoogleModel(model_name, provider=GoogleProvider(api_key=key))
        case LlmProvider.ANTHROPIC:
            client = anthropic.AsyncAnthropic(api_key=key, timeout=timeout_s, max_retries=0)
            return AnthropicModel(model_name, provider=AnthropicProvider(anthropic_client=client))
        case LlmProvider.OPENAI:
            openai_client = openai.AsyncOpenAI(api_key=key, timeout=timeout_s, max_retries=0)
            return OpenAIChatModel(model_name, provider=OpenAIProvider(openai_client=openai_client))


class PydanticAiTranslator:
    def __init__(
        self,
        provider: LlmProvider,
        model: LlmModel,
        *,
        max_output_tokens: int,
        timeout_s: float,
        word_meanings: bool = False,
    ) -> None:
        self.provider = provider
        self._word_meanings = word_meanings
        self.model_name = model.model_name
        self._usage = RunUsage()
        settings = ModelSettings(max_tokens=max_output_tokens, timeout=timeout_s)
        # OpenAI's newest models take no function call while reasoning; its JSON schema output does.
        openai_model = provider is LlmProvider.OPENAI
        if openai_model and self.model_name.startswith(OPENAI_REASONING_OFF_PREFIX):
            settings = OpenAIChatModelSettings(
                max_tokens=max_output_tokens, timeout=timeout_s, openai_reasoning_effort="none"
            )
        self._agent = Agent(
            model,
            deps_type=int,
            output_type=NativeOutput(TranslationAnswer) if openai_model else TranslationAnswer,
            system_prompt=WORDS_SYSTEM_PROMPT if word_meanings else SYSTEM_PROMPT,
            retries=OUTPUT_RETRIES,
            model_settings=settings,
        )

        self._agent.output_validator(_one_per_line)

    def take_usage(self) -> RunUsage:
        """The tokens used since the last call, answered or not."""
        used, self._usage = self._usage, RunUsage()
        return used

    def close(self) -> None:
        # The HTTP clients live as long as the process, which exits right after the worker closes.
        return

    def translate(
        self,
        lines: Sequence[str],
        *,
        context: Sequence[str],
        source_language: str,
        target_language: str,
    ) -> TranslatedBatch:
        word_limit = _word_limit(len(lines)) if self._word_meanings else 0
        prompt = build_prompt(
            lines, context, source_language, target_language, word_limit=word_limit
        )
        try:
            result = self._agent.run_sync(prompt, deps=len(lines), usage=self._usage)
        except ModelHTTPError as exc:
            raise _classify(exc) from exc
        except ModelAPIError as exc:
            # No HTTP status: the connection failed or timed out.
            raise ProviderUnavailableError(type(exc).__name__) from exc
        except UnexpectedModelBehavior as exc:
            # The validation retries ran out: the pipeline splits the batch.
            raise ValueError("the model did not return one translation per line") from exc
        by_index = {item.index: item.text for item in result.output.translations}
        return TranslatedBatch(
            tuple(by_index[index].strip() for index in range(len(lines))),
            _usable_words(result.output.words or [], lines, word_limit),
        )


def _word_limit(line_count: int) -> int:
    return math.ceil(line_count * WORDS_PER_DEFAULT_BATCH / DEFAULT_BATCH_SIZE)


def _usable_words(
    answered: Sequence[AnsweredWord], lines: Sequence[str], limit: int
) -> tuple[WordMeaning, ...]:
    if not limit:
        return ()
    usable: list[WordMeaning] = []
    for entry in answered:
        word, meaning = entry.word.strip(), entry.meaning.strip()
        if (
            0 <= entry.line < len(lines)
            and fits_backend_text(word, MAX_WORD_CHARS)
            and word.casefold() in lines[entry.line].casefold()
            and fits_backend_text(meaning, MAX_MEANING_CHARS)
        ):
            usable.append(WordMeaning(word, meaning, entry.line))
    if len(usable) < len(answered):
        _log.warning("dropped invalid word entries", dropped=len(answered) - len(usable))
    return tuple(usable[:limit])


def _one_per_line(ctx: RunContext[int], answer: TranslationAnswer) -> TranslationAnswer:
    if sorted(item.index for item in answer.translations) != list(range(ctx.deps)):
        raise ModelRetry(
            f"Return exactly one translation for each index 0 to {ctx.deps - 1}, no more, "
            "no fewer, none merged."
        )
    return answer


def _classify(exc: ModelHTTPError) -> Exception:
    status = exc.status_code
    # Only the status is put in the error: a vendor's body may repeat the key.
    body = str(exc.body)
    reason = f"status {status}"
    if status in AUTH_STATUS_CODES or any(marker in body for marker in KEY_REFUSED_MARKERS):
        return ProviderRejectedError(Rejection.KEY_REFUSED, reason)
    if status == NO_CREDIT_STATUS or any(marker in body for marker in NO_CREDIT_MARKERS):
        return ProviderRejectedError(Rejection.NO_CREDIT, reason)
    if status == RATE_LIMIT_STATUS:
        return ProviderQuotaError(reason)
    if status == UNKNOWN_MODEL_STATUS or any(marker in body for marker in UNKNOWN_MODEL_MARKERS):
        return ProviderRejectedError(Rejection.UNKNOWN_MODEL, reason)
    if status >= SERVER_ERROR_STATUS_FLOOR:
        return ProviderUnavailableError(reason)
    return TranslationRefusedError(TranslationFailureCode.UPSTREAM_ERROR, reason)


class FailoverTranslator:
    """Tries each translator in order. A limit moves on to the next; so does a provider that rejects
    the key, has no credit or does not know the model, which is then left out."""

    def __init__(self, translators: Sequence[PydanticAiTranslator]) -> None:
        if not translators:
            raise ValueError("at least one translator is required")
        self._translators = list(translators)
        self._rejections: list[Rejection] = []

    def close(self) -> None:
        for translator in self._translators:
            translator.close()

    def key_refused(self, provider: LlmProvider) -> None:
        """A provider refused its key."""

    def finish(self) -> None:
        """The job is over."""

    def translate(
        self,
        lines: Sequence[str],
        *,
        context: Sequence[str],
        source_language: str,
        target_language: str,
    ) -> TranslatedBatch:
        limited: ProviderQuotaError | None = None
        for translator in tuple(self._translators):
            try:
                return translator.translate(
                    lines,
                    context=context,
                    source_language=source_language,
                    target_language=target_language,
                )
            except ProviderQuotaError as quota:
                _log.warning(
                    "provider limit reached, trying the next one",
                    provider=translator.provider.value,
                    model=translator.model_name,
                )
                limited = quota
            except ProviderRejectedError as rejected:
                _log.error(
                    "provider rejected the request, trying the next one",
                    provider=translator.provider.value,
                    model=translator.model_name,
                    reason=rejected.rejection.value,
                )
                self._translators.remove(translator)
                self._rejections.append(rejected.rejection)
                if rejected.rejection is Rejection.KEY_REFUSED:
                    self.key_refused(translator.provider)
        if limited is not None:
            # A later retry may find the limit lifted.
            raise ProviderUnavailableError("every usable provider is at its limit") from limited
        code = (
            TranslationFailureCode.NOT_CONFIGURED
            if all(rejection is Rejection.KEY_REFUSED for rejection in self._rejections)
            else TranslationFailureCode.UPSTREAM_ERROR
        )
        raise TranslationRefusedError(code, "no configured provider accepts the request")


def select_translator(
    config: VideoTranslationConfig, keys: Mapping[LlmProvider, SecretStr | None]
) -> FailoverTranslator | None:
    """The configured providers that have a key, in order of preference; ``None`` when none has."""
    translators = [
        PydanticAiTranslator(
            provider,
            build_model(provider, config.model_for(provider), key, config.request_timeout_s),
            max_output_tokens=config.max_output_tokens,
            timeout_s=config.request_timeout_s,
            word_meanings=config.word_meanings,
        )
        for provider in dict.fromkeys(config.providers)
        if (key := keys.get(provider)) is not None
    ]
    if not translators:
        return None
    primary, *fallbacks = translators
    _log.info(
        "translation provider selected",
        provider=primary.provider.value,
        model=primary.model_name,
        fallbacks=[f"{fallback.provider.value}:{fallback.model_name}" for fallback in fallbacks],
    )
    return FailoverTranslator(translators)
