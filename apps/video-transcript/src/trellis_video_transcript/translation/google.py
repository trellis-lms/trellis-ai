"""Line translation through Google Cloud Translation v2, which is billed by the character.

Every request books its characters with the backend first, which keeps the month's limit, and tells it
afterwards what became of them. Only a request that surely never left is given back; anything else
counts as spent, because Google may bill it.
"""

import uuid
from collections.abc import Iterator, Sequence
from typing import Protocol

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError
from pydantic.alias_generators import to_camel
from pydantic_ai.usage import RunUsage

from trellis_video_transcript.translation.constants import (
    DEFAULT_CALL_TIMEOUT_S,
    GOOGLE_BAD_REQUEST_STATUS,
    GOOGLE_KEY_REFUSED_MARKERS,
    GOOGLE_LIMIT_MARKERS,
    GOOGLE_MAX_CHARS_PER_REQUEST,
    GOOGLE_MAX_LINES_PER_REQUEST,
    GOOGLE_NO_BILLING_MARKERS,
    GOOGLE_TRANSLATE_URL,
    OVERLOADED_STATUS_CODES,
    RATE_LIMIT_STATUS,
    SERVER_ERROR_STATUS_FLOOR,
    LlmProvider,
)
from trellis_video_transcript.translation.errors import (
    ProviderCapReachedError,
    ProviderLimit,
    ProviderQuotaError,
    ProviderRejectedError,
    ProviderUnavailableError,
    Rejection,
)
from trellis_video_transcript.translation.model import TranslatedBatch

_KEY_HEADER = "x-goog-api-key"
_AUTH_STATUS_CODES = frozenset({401, 403})


class CharacterLedger(Protocol):
    """The backend's count of characters against the month's limit."""

    def reserve(self, key: str, characters: int) -> bool:
        """False when the limit would be passed; raises ``ProviderUnavailableError`` when unknown."""
        ...

    def settle(self, key: str, characters: int) -> None:
        """The request was sent, or may have been."""
        ...

    def release(self, key: str) -> None:
        """The request never left."""
        ...


class _Translation(BaseModel):
    model_config = ConfigDict(extra="ignore", alias_generator=to_camel, populate_by_name=True)
    translated_text: str


class _Data(BaseModel):
    model_config = ConfigDict(extra="ignore")
    translations: list[_Translation]


class _Answer(BaseModel):
    model_config = ConfigDict(extra="ignore")
    data: _Data


def billed_characters(lines: Sequence[str]) -> int:
    """UTF-16 code units, whitespace included: never fewer than Google bills."""
    return sum(len(line.encode("utf-16-le", "surrogatepass")) // 2 for line in lines)


def google_language(tag: str) -> str:
    """Google names Chinese by region and knows few other regional tags."""
    if tag in {"zh-TW", "zh-Hant"}:
        return "zh-TW"
    base = tag.split("-", 1)[0]
    return "zh-CN" if base == "zh" else base


def _requests(lines: Sequence[str]) -> Iterator[list[str]]:
    """Cuts a batch into what one request takes, without cutting a line."""
    chunk: list[str] = []
    size = 0
    for line in lines:
        length = billed_characters([line])
        if chunk and (
            len(chunk) == GOOGLE_MAX_LINES_PER_REQUEST
            or size + length > GOOGLE_MAX_CHARS_PER_REQUEST
        ):
            yield chunk
            chunk, size = [], 0
        chunk.append(line)
        size += length
    if chunk:
        yield chunk


class GoogleTranslator:
    provider = LlmProvider.GOOGLE_TRANSLATE

    def __init__(
        self,
        model_name: str,
        api_key: SecretStr,
        ledger: CharacterLedger,
        client: httpx.Client,
        *,
        url: str = GOOGLE_TRANSLATE_URL,
        timeout_s: float = DEFAULT_CALL_TIMEOUT_S,
    ) -> None:
        self.model_name = model_name
        self._api_key = api_key
        self._ledger = ledger
        self._client = client
        self._url = url
        self._timeout_s = timeout_s

    def take_usage(self) -> RunUsage:
        return RunUsage()

    def close(self) -> None:
        # The HTTP client is shared by the jobs and lives as long as the process.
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
        """``context`` is not sent: it would be billed, and v2 has no place for it."""
        texts: list[str] = []
        for chunk in _requests(lines):
            texts.extend(
                self._send(chunk, source_language, target_language, timeout_s or self._timeout_s)
            )
        return TranslatedBatch(tuple(texts), ())

    def _send(
        self, lines: list[str], source_language: str, target_language: str, timeout_s: float
    ) -> list[str]:
        characters = billed_characters(lines)
        if not characters:
            return list(lines)
        booking = str(uuid.uuid4())
        if not self._ledger.reserve(booking, characters):
            raise ProviderCapReachedError("the month's character limit is reached")
        try:
            response = self._client.post(
                self._url,
                headers={_KEY_HEADER: self._api_key.get_secret_value()},
                json={
                    "q": lines,
                    "source": google_language(source_language),
                    "target": google_language(target_language),
                    "format": "text",
                    "model": self.model_name,
                },
                timeout=timeout_s,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            self._ledger.release(booking)
            raise ProviderUnavailableError(type(exc).__name__) from exc
        except httpx.HTTPError as exc:
            self._ledger.settle(booking, characters)
            raise ProviderUnavailableError(type(exc).__name__) from exc
        self._ledger.settle(booking, characters)
        if not response.is_success:
            raise _classify_google(response)
        try:
            answer = _Answer.model_validate_json(response.content)
        except ValidationError as exc:
            raise ProviderUnavailableError("an answer that is not a translation") from exc
        if len(answer.data.translations) != len(lines):
            raise ValueError("Google did not return one translation per line")
        return [item.translated_text.strip() for item in answer.data.translations]


def _classify_google(response: httpx.Response) -> Exception:
    status = response.status_code
    # Only the status is put in the error: a vendor's body may repeat the key.
    body = response.text
    reason = f"status {status}"
    if any(marker in body for marker in GOOGLE_NO_BILLING_MARKERS):
        return ProviderRejectedError(Rejection.NO_CREDIT, reason)
    if status == RATE_LIMIT_STATUS or any(marker in body for marker in GOOGLE_LIMIT_MARKERS):
        return ProviderQuotaError(reason)
    if status in _AUTH_STATUS_CODES or any(m in body for m in GOOGLE_KEY_REFUSED_MARKERS):
        return ProviderRejectedError(Rejection.KEY_REFUSED, reason)
    if status >= SERVER_ERROR_STATUS_FLOOR:
        return ProviderUnavailableError(
            reason, limit=ProviderLimit.OVERLOADED if status in OVERLOADED_STATUS_CODES else None
        )
    # Such as a language pair Google does not know: another provider may still translate it.
    rejection = (
        Rejection.UNSUPPORTED_REQUEST
        if status == GOOGLE_BAD_REQUEST_STATUS
        else Rejection.UNKNOWN_MODEL
    )
    return ProviderRejectedError(rejection, reason)
