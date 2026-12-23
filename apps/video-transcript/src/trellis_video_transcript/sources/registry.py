"""Which caption sources exist and how each is built; adding one is an adapter plus an entry here."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from trellis_core.env_vars import TrellisSettings
from trellis_core.errors import ConfigurationError
from trellis_core.logs import get_logger
from trellis_video_transcript.config import VideoTranscriptConfig
from trellis_video_transcript.sources.base import CaptionSource, SourceName
from trellis_video_transcript.sources.dami import DamiCaptionSource
from trellis_video_transcript.sources.router import CaptionSourceRouter, RoutedSource
from trellis_video_transcript.sources.supadata import SupadataCaptionSource
from trellis_video_transcript.sources.youtube import YoutubeCaptionSource, build_api

_log = get_logger(__name__)


@dataclass(frozen=True)
class SourceEntry:
    build: Callable[[VideoTranscriptConfig, TrellisSettings], CaptionSource | None]
    """``None`` when the source has no key, so it is skipped."""
    is_paid: bool
    """Costs money or quota per call: when every source is resting, only free ones are asked anyway."""
    only_for_requesters_without_listening: bool
    """Asked only when the requester cannot hear the video themselves (``prefer_hosted``): the
    quota is scarce, and a desktop browser has listening mode when YouTube blocks the worker."""


def _youtube(config: VideoTranscriptConfig, settings: TrellisSettings) -> CaptionSource:
    return YoutubeCaptionSource(
        build_api(config.proxy_url, config.request_timeout_s), config.max_segments
    )


def _supadata(config: VideoTranscriptConfig, settings: TrellisSettings) -> CaptionSource | None:
    if settings.supadata_api_key is None:
        return None
    return SupadataCaptionSource(
        settings.supadata_api_key,
        config.request_timeout_s,
        config.supadata_job_timeout_s,
        config.max_segments,
    )


def _dami(config: VideoTranscriptConfig, settings: TrellisSettings) -> CaptionSource | None:
    if settings.apify_token is None:
        return None
    return DamiCaptionSource(
        settings.apify_token,
        config.dami_timeout_s,
        config.dami_max_charge_usd,
        config.max_segments,
    )


REGISTRY: Final[Mapping[SourceName, SourceEntry]] = {
    SourceName.YOUTUBE: SourceEntry(
        _youtube, is_paid=False, only_for_requesters_without_listening=False
    ),
    SourceName.SUPADATA: SourceEntry(
        _supadata, is_paid=True, only_for_requesters_without_listening=True
    ),
    SourceName.DAMI: SourceEntry(_dami, is_paid=True, only_for_requesters_without_listening=False),
}


def build_router(config: VideoTranscriptConfig, settings: TrellisSettings) -> CaptionSourceRouter:
    """Builds the configured sources in order, skipping (and logging) those without a key."""
    built: list[RoutedSource] = []
    for name in config.sources:
        entry = REGISTRY[name]
        source = entry.build(config, settings)
        if source is None:
            _log.warning("caption source skipped: its key is not set", source=name.value)
            continue
        built.append(
            RoutedSource(name, source, entry.is_paid, entry.only_for_requesters_without_listening)
        )
    if not built:
        raise ConfigurationError(
            "no configured caption source can be built: set the keys of the sources listed in [worker] sources"
        )
    _log.info("caption sources ready", order=[routed.name.value for routed in built])
    return CaptionSourceRouter(built)
