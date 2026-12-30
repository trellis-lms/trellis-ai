"""Captions from YouTube through ``youtube-transcript-api``.

The library is synchronous and scrapes YouTube's player API; the pipeline runs actions on worker
threads, so a blocking call here never stalls an event loop. What the library raises is mapped to
the outcomes the router cares about (see :func:`classify`); the table is measured in
``docs/evidence/TL-7-transcript-spike.md``.
"""

import threading
from collections.abc import Callable, Iterable, Mapping
from datetime import timedelta
from typing import Final, Protocol

import requests
from pydantic import SecretStr
from requests.adapters import HTTPAdapter
from youtube_transcript_api import (
    AgeRestricted,
    CouldNotRetrieveTranscript,
    FetchedTranscript,
    IpBlocked,
    NoTranscriptFound,
    NotTranslatable,
    PoTokenRequired,
    RequestBlocked,
    Transcript,
    TranscriptList,
    TranscriptsDisabled,
    TranslationLanguageNotAvailable,
    VideoUnavailable,
    VideoUnplayable,
    YouTubeTranscriptApi,
)
from youtube_transcript_api._errors import InvalidVideoId
from youtube_transcript_api.proxies import GenericProxyConfig

from trellis_core.logs import get_logger
from trellis_video_transcript.constants import (
    LOGIN_REASON_MARKERS,
)
from trellis_video_transcript.errors import CaptionsRefusedError, SourceUnavailableError
from trellis_video_transcript.model import (
    Captions,
    FailureCode,
    Segment,
    TrackKind,
    TranscriptRequest,
)
from trellis_video_transcript.sources.segments import base_language, bound_segments

_log = get_logger(__name__)

# YouTube blocks are measured in minutes (docs/evidence/TL-7-transcript-spike.md), so one probe per
# window is enough; the router still asks YouTube when it is the only source left.
BLOCKED_REST: Final = timedelta(minutes=5)
_BLOCKED: Final = (IpBlocked, RequestBlocked, PoTokenRequired)
_GONE: Final = (VideoUnavailable, InvalidVideoId)
_NO_CAPTIONS: Final = (TranscriptsDisabled, NoTranscriptFound)
_TRANSLATION_REFUSED: Final = (NotTranslatable, TranslationLanguageNotAvailable)


class _TimeoutAdapter(HTTPAdapter):
    """The library passes no timeout, so a stalled socket would hang the worker forever."""

    def __init__(self, timeout_s: float) -> None:
        super().__init__()
        self._timeout_s = timeout_s

    def send(
        self,
        request: requests.PreparedRequest,
        stream: bool = False,
        timeout: float | tuple[float, float] | tuple[float, None] | None = None,
        verify: bool | str = True,
        cert: bytes | str | tuple[bytes | str, bytes | str] | None = None,
        proxies: Mapping[str, str] | None = None,
    ) -> requests.Response:
        return super().send(
            request,
            stream=stream,
            timeout=self._timeout_s if timeout is None else timeout,
            verify=verify,
            cert=cert,
            proxies=proxies,
        )


def build_api(proxy_url: SecretStr | None, timeout_s: float) -> YouTubeTranscriptApi:
    session = requests.Session()
    adapter = _TimeoutAdapter(timeout_s)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    proxy = (
        GenericProxyConfig(https_url=proxy_url.get_secret_value())
        if proxy_url is not None
        else None
    )
    return YouTubeTranscriptApi(proxy_config=proxy, http_client=session)


class TranscriptLister(Protocol):
    def list(self, video_id: str) -> TranscriptList: ...


class PerThreadApi:
    """The library's client is not safe to share between threads, so each thread builds its own."""

    def __init__(self, build: Callable[[], TranscriptLister]) -> None:
        self._build = build
        self._local = threading.local()

    def list(self, video_id: str) -> TranscriptList:
        api: TranscriptLister | None = getattr(self._local, "api", None)
        if api is None:
            api = self._local.api = self._build()
        return api.list(video_id)


def classify(error: Exception) -> CaptionsRefusedError | SourceUnavailableError | None:
    """Maps a library or transport error; ``None`` means it is not a YouTube/transport error."""
    result: CaptionsRefusedError | SourceUnavailableError | None = None
    if isinstance(error, AgeRestricted):
        result = CaptionsRefusedError(FailureCode.LOGIN_REQUIRED)
    elif isinstance(error, VideoUnplayable):
        reason = (error.reason or "").lower()
        needs_login = any(marker in reason for marker in LOGIN_REASON_MARKERS)
        result = CaptionsRefusedError(
            FailureCode.LOGIN_REQUIRED if needs_login else FailureCode.VIDEO_UNAVAILABLE
        )
    elif isinstance(error, _GONE):
        result = CaptionsRefusedError(FailureCode.VIDEO_UNAVAILABLE)
    elif isinstance(error, _NO_CAPTIONS):
        result = CaptionsRefusedError(FailureCode.NO_CAPTIONS)
    elif isinstance(error, _BLOCKED):
        result = SourceUnavailableError(
            FailureCode.UPSTREAM_BLOCKED, type(error).__name__, BLOCKED_REST
        )
    elif isinstance(error, requests.Timeout):
        result = SourceUnavailableError(FailureCode.TIMEOUT, type(error).__name__)
    elif isinstance(error, CouldNotRetrieveTranscript | requests.RequestException):
        result = SourceUnavailableError(FailureCode.UPSTREAM_ERROR, type(error).__name__)
    return result


def select_track(tracks: Iterable[Transcript], language: str) -> Transcript:
    """Exact language first, then the same primary language; a manual track beats a generated one.
    A video without the language gives its own captions, see :func:`_own_track`."""
    candidates = list(tracks)
    if not candidates:
        raise CaptionsRefusedError(FailureCode.NO_CAPTIONS)
    wanted = language.lower()
    matchers: tuple[Callable[[str], bool], ...] = (
        lambda code: code.lower() == wanted,
        lambda code: base_language(code) == base_language(wanted),
    )
    for matches in matchers:
        found = [track for track in candidates if matches(track.language_code)]
        if found:
            return min(found, key=lambda track: track.is_generated)
    return _own_track(candidates)


def _own_track(candidates: list[Transcript]) -> Transcript:
    """The captions of what is spoken: the automatic track tells the language, and a manual track
    in it reads better. Without an automatic track, the first one listed."""
    spoken = next((track for track in candidates if track.is_generated), None)
    if spoken is None:
        return candidates[0]
    language = base_language(spoken.language_code)
    return next(
        (
            track
            for track in candidates
            if not track.is_generated and base_language(track.language_code) == language
        ),
        spoken,
    )


class YoutubeCaptionSource:
    def __init__(self, api: TranscriptLister, max_segments: int) -> None:
        self._api = api
        self._max_segments = max_segments

    def close(self) -> None:
        """Nothing to release: the library's session lives with the process."""

    def fetch(self, request: TranscriptRequest) -> Captions:
        try:
            track = select_track(self._api.list(request.video_id), request.language)
            segments = self._segments(request, track.fetch())
        except CaptionsRefusedError:
            raise
        except (CouldNotRetrieveTranscript, requests.RequestException) as exc:
            raise (classify(exc) or exc) from exc
        return Captions(
            kind=TrackKind.GENERATED if track.is_generated else TrackKind.MANUAL,
            source_language=track.language_code,
            segments=segments,
            translation=self._translation(request, track),
        )

    def _translation(
        self, request: TranscriptRequest, track: Transcript
    ) -> tuple[Segment, ...] | None:
        target = request.translate_to
        # Captions in another language than the asked one are kept without a translation.
        if (
            target is None
            or base_language(track.language_code) != base_language(request.language)
            or base_language(target) == base_language(track.language_code)
        ):
            return None
        available = {item.language_code.lower() for item in track.translation_languages}
        if not track.is_translatable or target.lower() not in available:
            _log.warning("translation not offered for this track", video_id=request.video_id)
            return None
        try:
            translated = bound_segments(track.translate(target).fetch(), self._max_segments)
            return translated.kept or None
        except (*_TRANSLATION_REFUSED, *_BLOCKED, requests.RequestException) as exc:
            # YouTube rate-limits the translation endpoint on its own, long before plain caption
            # fetches (see the spike evidence), and retrying would not bring it back within the
            # backoff window. The source captions are still worth delivering.
            _log.warning(
                "translation skipped", video_id=request.video_id, reason=type(exc).__name__
            )
            return None

    def _segments(
        self, request: TranscriptRequest, fetched: FetchedTranscript
    ) -> tuple[Segment, ...]:
        segments = bound_segments(fetched, self._max_segments)
        if segments.cut:
            _log.warning("transcript truncated", video_id=request.video_id, kept=len(segments.kept))
        if not segments.kept:
            raise CaptionsRefusedError(FailureCode.NO_CAPTIONS)
        return segments.kept
