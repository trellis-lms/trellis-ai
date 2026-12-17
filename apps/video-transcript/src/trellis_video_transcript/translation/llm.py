"""Line translation through Pydantic AI: structured output, validation retries, one class for every vendor."""

from collections.abc import Mapping, Sequence

import anthropic
import openai
from pydantic import BaseModel, ConfigDict, SecretStr
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.exceptions import ModelAPIError, ModelHTTPError, UnexpectedModelBehavior
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings

from trellis_core.logs import get_logger
from trellis_video_transcript.translation.config import VideoTranslationConfig
from trellis_video_transcript.translation.constants import (
    AUTH_STATUS_CODES,
    OUTPUT_RETRIES,
    QUOTA_STATUS_CODES,
    SERVER_ERROR_STATUS_FLOOR,
    LlmProvider,
)
from trellis_video_transcript.translation.errors import (
    ProviderQuotaError,
    ProviderUnavailableError,
    TranslationRefusedError,
)
from trellis_video_transcript.translation.model import TranslationFailureCode
from trellis_video_transcript.translation.prompt import SYSTEM_PROMPT, build_prompt

_log = get_logger(__name__)

type LlmModel = GoogleModel | AnthropicModel | OpenAIChatModel


class TranslatedLine(BaseModel):
    model_config = ConfigDict(extra="ignore")
    index: int
    text: str


class TranslationAnswer(BaseModel):
    """What the model must return: one translation per numbered line."""

    model_config = ConfigDict(extra="ignore")
    translations: list[TranslatedLine]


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
        self, provider: LlmProvider, model: LlmModel, *, max_output_tokens: int, timeout_s: float
    ) -> None:
        self.provider = provider
        self.model_name = model.model_name
        self._agent = Agent(
            model,
            deps_type=int,
            output_type=TranslationAnswer,
            system_prompt=SYSTEM_PROMPT,
            retries=OUTPUT_RETRIES,
            model_settings=ModelSettings(max_tokens=max_output_tokens, timeout=timeout_s),
        )

        self._agent.output_validator(_one_per_line)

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
    ) -> list[str]:
        prompt = build_prompt(lines, context, source_language, target_language)
        try:
            result = self._agent.run_sync(prompt, deps=len(lines))
        except ModelHTTPError as exc:
            raise _classify(exc) from exc
        except ModelAPIError as exc:
            # No HTTP status: the connection failed or timed out.
            raise ProviderUnavailableError(type(exc).__name__) from exc
        except UnexpectedModelBehavior as exc:
            # The validation retries ran out: the pipeline splits the batch.
            raise ValueError("the model did not return one translation per line") from exc
        by_index = {item.index: item.text for item in result.output.translations}
        return [by_index[index].strip() for index in range(len(lines))]


def _one_per_line(ctx: RunContext[int], answer: TranslationAnswer) -> TranslationAnswer:
    if sorted(item.index for item in answer.translations) != list(range(ctx.deps)):
        raise ModelRetry(
            f"Return exactly one translation for each index 0 to {ctx.deps - 1}, no more, "
            "no fewer, none merged."
        )
    return answer


def _classify(exc: ModelHTTPError) -> Exception:
    status = exc.status_code
    if status in QUOTA_STATUS_CODES:
        return ProviderQuotaError(f"status {status}")
    if status in AUTH_STATUS_CODES:
        return TranslationRefusedError(TranslationFailureCode.NOT_CONFIGURED, f"status {status}")
    if status >= SERVER_ERROR_STATUS_FLOOR:
        return ProviderUnavailableError(f"status {status}")
    return TranslationRefusedError(TranslationFailureCode.UPSTREAM_ERROR, f"status {status}")


class FailoverTranslator:
    """Tries each translator in order; only a quota or rate limit moves on to the next."""

    def __init__(self, translators: Sequence[PydanticAiTranslator]) -> None:
        if not translators:
            raise ValueError("at least one translator is required")
        self._translators = tuple(translators)

    def close(self) -> None:
        for translator in self._translators:
            translator.close()

    def translate(
        self,
        lines: Sequence[str],
        *,
        context: Sequence[str],
        source_language: str,
        target_language: str,
    ) -> list[str]:
        last: ProviderQuotaError | None = None
        for translator in self._translators:
            try:
                return translator.translate(
                    lines,
                    context=context,
                    source_language=source_language,
                    target_language=target_language,
                )
            except ProviderQuotaError as quota:
                _log.warning(
                    "provider quota exhausted, trying the next one",
                    provider=translator.provider.value,
                    model=translator.model_name,
                )
                last = quota
        # Every provider is out of quota: a later retry may find one refilled.
        raise ProviderUnavailableError("every configured provider is out of quota") from last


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
