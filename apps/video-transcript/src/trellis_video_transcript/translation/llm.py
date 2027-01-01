"""Line translation through Pydantic AI: structured output, validation retries, one class for every vendor."""

import asyncio
import math
import random
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Self

import anthropic
import httpx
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
    DEFAULT_CALL_TIMEOUT_S,
    KEY_REFUSED_MARKERS,
    MAX_MEANING_CHARS,
    MAX_WORD_CHARS,
    MIN_CALL_TIMEOUT_S,
    NO_CREDIT_MARKERS,
    NO_CREDIT_STATUS,
    OPENAI_REASONING_OFF_PREFIX,
    OUTPUT_RETRIES,
    OVERLOADED_STATUS_CODES,
    RATE_LIMIT_STATUS,
    RETRY_DELAYS_S,
    RETRY_JITTER,
    SERVER_ERROR_STATUS_FLOOR,
    UNKNOWN_MODEL_MARKERS,
    UNKNOWN_MODEL_STATUS,
    WORDS_PER_DEFAULT_BATCH,
    LlmProvider,
)
from trellis_video_transcript.translation.deadline import Deadline
from trellis_video_transcript.translation.errors import (
    ProviderCapReachedError,
    ProviderLimit,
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
from trellis_video_transcript.translation.pool import ProviderPool
from trellis_video_transcript.translation.prompt import (
    SYSTEM_PROMPT,
    WORDS_SYSTEM_PROMPT,
    build_prompt,
)
from trellis_video_transcript.translation.provider import ProviderTranslator
from trellis_video_transcript.translation.runtime import run_on_provider_loop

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
        case LlmProvider.GOOGLE_TRANSLATE:
            # Only the backend can keep its character limit, so it has no local form.
            raise ValueError("Google Cloud Translation is not an LLM")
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
        self._timeout_s = timeout_s
        self._usage_lock = threading.Lock()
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
        with self._usage_lock:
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
        timeout_s: float | None = None,
    ) -> TranslatedBatch:
        timeout_s = timeout_s or self._timeout_s
        word_limit = _word_limit(len(lines)) if self._word_meanings else 0
        prompt = build_prompt(
            lines, context, source_language, target_language, word_limit=word_limit
        )
        # Its own count: the request limit of a run is per count, and a job makes many calls.
        used = RunUsage()
        try:
            result = run_on_provider_loop(
                asyncio.wait_for(
                    self._agent.run(
                        prompt,
                        deps=len(lines),
                        usage=used,
                        model_settings=ModelSettings(timeout=timeout_s),
                    ),
                    # The SDK's timeout is per read; this one ends the call whatever it is doing.
                    timeout_s,
                )
            )
        except TimeoutError as exc:
            raise ProviderUnavailableError("no answer in time") from exc
        except httpx.TransportError as exc:
            # Google's SDK lets the connection's own errors through.
            raise ProviderUnavailableError(type(exc).__name__) from exc
        except ModelHTTPError as exc:
            raise _classify(exc) from exc
        except ModelAPIError as exc:
            # No HTTP status: the connection failed or timed out.
            raise ProviderUnavailableError(type(exc).__name__) from exc
        except UnexpectedModelBehavior as exc:
            # The validation retries ran out: the pipeline splits the batch.
            raise ValueError("the model did not return one translation per line") from exc
        finally:
            with self._usage_lock:
                self._usage.incr(used)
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
        return ProviderQuotaError(reason, retry_after_s=_retry_after_s(exc))
    if status == UNKNOWN_MODEL_STATUS or any(marker in body for marker in UNKNOWN_MODEL_MARKERS):
        return ProviderRejectedError(Rejection.UNKNOWN_MODEL, reason)
    if status >= SERVER_ERROR_STATUS_FLOOR:
        return ProviderUnavailableError(
            reason,
            retry_after_s=_retry_after_s(exc),
            limit=ProviderLimit.OVERLOADED if status in OVERLOADED_STATUS_CODES else None,
        )
    return TranslationRefusedError(TranslationFailureCode.UPSTREAM_ERROR, reason)


def _retry_after_s(exc: ModelHTTPError) -> float | None:
    """The Retry-After of the vendor's response, when it gives a number of seconds."""
    headers = getattr(getattr(exc.__cause__, "response", None), "headers", None)
    try:
        return max(0.0, float(headers["retry-after"])) if headers is not None else None
    except (KeyError, ValueError):
        return None


class FailoverTranslator:
    """Translates one batch with the first provider that will. A provider that fails or does not
    answer is tried again with growing waits, then the next one is asked for that batch; a limit moves
    on at once while there is a next one. One that rejects the key, has no credit or does not know the
    model is left out. One that used up its tries on a batch is asked after the others for a while,
    by every job sharing the pool. Batches may be translated from several threads at once; the object
    itself belongs to one job."""

    def __init__(
        self,
        translators: Sequence[ProviderTranslator],
        *,
        call_timeout_s: float = DEFAULT_CALL_TIMEOUT_S,
        pool: ProviderPool | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not translators:
            raise ValueError("at least one translator is required")
        self._translators = list(translators)
        self._rejections: list[Rejection] = []
        self._call_timeout_s = call_timeout_s
        self._pool = pool or ProviderPool(clock=clock)
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._deadline: Deadline | None = None
        self.throttled = False
        """A provider answered with a limit: send one batch at a time."""

    def within(self, deadline: Deadline) -> None:
        """Bounds the job that follows."""
        self._deadline = deadline
        self.throttled = False

    def close(self) -> None:
        for translator in self._translators:
            translator.close()

    def key_refused(self, provider: LlmProvider) -> None:
        """A provider refused its key."""

    def provider_limited(self, provider: LlmProvider, limit: ProviderLimit) -> None:
        """A provider did not answer for a reason the admin should see."""

    def provider_answered(self, provider: LlmProvider) -> None:
        """A provider translated a batch."""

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
        # Those that just failed go last; the sort keeps the rest in their order.
        order = sorted(self._translators, key=lambda each: self._pool.is_cooling(each.provider))
        failed: ProviderUnavailableError | None = None
        for position, translator in enumerate(order):
            is_last = position == len(order) - 1
            # An equal share of what is left of the job for each provider still to try.
            share_ends = self._clock() + self._remaining_s() / (len(order) - position)
            for tried in range(len(RETRY_DELAYS_S) + 1):
                waited_s = self._take_slot(translator.provider)
                # Waiting behind other jobs is not this provider's time.
                share_ends += waited_s
                try:
                    translated = translator.translate(
                        lines,
                        context=context,
                        source_language=source_language,
                        target_language=target_language,
                        timeout_s=self._timeout_until(share_ends),
                    )
                except ProviderRejectedError as rejected:
                    self._leave_out(translator, rejected.rejection)
                    break
                except ProviderUnavailableError as down:
                    failed = down
                    if down.limit is not None:
                        self.provider_limited(translator.provider, down.limit)
                    _log.warning(
                        "provider did not answer a batch",
                        provider=translator.provider.value,
                        model=translator.model_name,
                        reason=str(down),
                    )
                    if isinstance(down, ProviderQuotaError):
                        self.throttled = True
                    if _moves_on_at_once(down, is_last=is_last):
                        break
                    delay_s = _delay_s(tried, down) if tried < len(RETRY_DELAYS_S) else math.inf
                    if self._clock() + delay_s >= share_ends:
                        self._pool.cool_down(translator.provider)
                        break
                else:
                    if self._deadline is not None:
                        self._deadline.progressed()
                    self.provider_answered(translator.provider)
                    return translated
                finally:
                    self._pool.release(translator.provider)
                # Outside the slot, which another job can use meanwhile.
                self._sleep(delay_s)
        if failed is not None:
            raise TranslationRefusedError(
                TranslationFailureCode.UPSTREAM_ERROR, f"no provider translated a batch: {failed}"
            ) from failed
        code = (
            TranslationFailureCode.NOT_CONFIGURED
            if all(rejection is Rejection.KEY_REFUSED for rejection in self._rejections)
            else TranslationFailureCode.UPSTREAM_ERROR
        )
        raise TranslationRefusedError(code, "no configured provider accepts the request")

    def _remaining_s(self) -> float:
        if self._deadline is None:
            return math.inf
        remaining = self._deadline.remaining_s()
        if remaining <= 0:
            raise TranslationRefusedError(
                TranslationFailureCode.UPSTREAM_ERROR, "no provider answered in time"
            )
        return remaining

    def _take_slot(self, provider: LlmProvider) -> float:
        """Returns how long the wait for the provider's slot was."""
        remaining = self._remaining_s()
        start = self._clock()
        if not self._pool.acquire(provider, None if math.isinf(remaining) else remaining):
            raise TranslationRefusedError(
                TranslationFailureCode.UPSTREAM_ERROR, "no free call to the provider in time"
            )
        return self._clock() - start

    def _timeout_until(self, ends: float) -> float:
        return max(MIN_CALL_TIMEOUT_S, min(self._call_timeout_s, ends - self._clock()))

    def _leave_out(self, translator: ProviderTranslator, rejection: Rejection) -> None:
        with self._lock:
            if translator not in self._translators:
                return
            self._translators.remove(translator)
            self._rejections.append(rejection)
        _log.error(
            "provider rejected the request, leaving it out",
            provider=translator.provider.value,
            model=translator.model_name,
            reason=rejection.value,
        )
        if rejection is Rejection.KEY_REFUSED:
            self.key_refused(translator.provider)
        elif rejection is Rejection.NO_CREDIT:
            self.provider_limited(translator.provider, ProviderLimit.NO_CREDIT)


def _moves_on_at_once(failure: ProviderUnavailableError, *, is_last: bool) -> bool:
    # Past a character limit there is nothing to wait for; a smaller batch may still fit later.
    if isinstance(failure, ProviderCapReachedError):
        return True
    return isinstance(failure, ProviderQuotaError) and not is_last


def _delay_s(tried: int, failure: ProviderUnavailableError) -> float:
    delay = RETRY_DELAYS_S[tried] * random.uniform(1 - RETRY_JITTER, 1 + RETRY_JITTER)  # noqa: S311
    return max(delay, failure.retry_after_s or 0.0)


def select_models(
    config: VideoTranslationConfig, keys: Mapping[LlmProvider, SecretStr | None]
) -> list[tuple[LlmProvider, LlmModel]]:
    """The models of the configured providers that have a key, in order of preference."""
    models = [
        (
            provider,
            build_model(provider, config.model_for(provider), key, config.request_timeout_s),
        )
        for provider in dict.fromkeys(config.providers)
        if (key := keys.get(provider)) is not None
    ]
    if models:
        primary, *fallbacks = [f"{provider.value}:{model.model_name}" for provider, model in models]
        _log.info("translation provider selected", primary=primary, fallbacks=fallbacks)
    return models
