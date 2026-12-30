"""Which caption sources exist and how each is built; adding one is an adapter plus an entry here."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from pydantic import SecretStr

from trellis_core.env_vars import TrellisSettings
from trellis_core.errors import ConfigurationError
from trellis_core.logs import get_logger
from trellis_video_transcript.config import VideoTranscriptConfig
from trellis_video_transcript.sources.base import CaptionSource, Provider, SourceName
from trellis_video_transcript.sources.dami import DamiCaptionSource
from trellis_video_transcript.sources.router import RoutedSource, StaticCatalog
from trellis_video_transcript.sources.supadata import SupadataCaptionSource
from trellis_video_transcript.sources.youtube import (
    PerThreadApi,
    YoutubeCaptionSource,
    build_api,
)

_log = get_logger(__name__)

_MICROS_PER_USD: Final = 1_000_000


@dataclass(frozen=True)
class SourceEntry:
    build: Callable[[VideoTranscriptConfig, SecretStr | None], CaptionSource]
    provider: Provider | None
    """The account whose key the source needs; ``None`` for a free source."""
    cost_micros: Callable[[VideoTranscriptConfig], int] = lambda _: 0
    """The most one call may cost. A source sold by the call counts calls, not money."""
    price_micros: Callable[[VideoTranscriptConfig], int] = lambda _: 0
    """What a delivered answer costs; never above ``cost_micros``."""
    only_for_requesters_without_listening: bool = False
    """Local order only: a scarce quota is kept for requesters who cannot hear the video. The
    backend's policy applies one order to every device."""

    @property
    def is_paid(self) -> bool:
        """Costs money or quota per call."""
        return self.provider is not None


def _youtube(config: VideoTranscriptConfig, key: SecretStr | None) -> CaptionSource:
    return YoutubeCaptionSource(
        PerThreadApi(lambda: build_api(config.proxy_url, config.request_timeout_s)),
        config.max_segments,
    )


def _required(key: SecretStr | None) -> SecretStr:
    if key is None:
        raise ConfigurationError("this caption source needs a key")
    return key


def _supadata(config: VideoTranscriptConfig, key: SecretStr | None) -> CaptionSource:
    return SupadataCaptionSource(
        _required(key),
        config.request_timeout_s,
        config.supadata_job_timeout_s,
        config.max_segments,
    )


def _dami(config: VideoTranscriptConfig, key: SecretStr | None) -> CaptionSource:
    return DamiCaptionSource(
        _required(key), config.dami_timeout_s, config.dami_max_charge_usd, config.max_segments
    )


def _dami_cost(config: VideoTranscriptConfig) -> int:
    return round(config.dami_max_charge_usd * _MICROS_PER_USD)


def _dami_price(config: VideoTranscriptConfig) -> int:
    return round(config.dami_price_usd * _MICROS_PER_USD)


REGISTRY: Final[Mapping[SourceName, SourceEntry]] = {
    SourceName.YOUTUBE: SourceEntry(_youtube, provider=None),
    SourceName.SUPADATA: SourceEntry(
        _supadata, provider=Provider.SUPADATA, only_for_requesters_without_listening=True
    ),
    SourceName.DAMI: SourceEntry(
        _dami, provider=Provider.APIFY, cost_micros=_dami_cost, price_micros=_dami_price
    ),
}


def environment_keys(settings: TrellisSettings) -> Mapping[Provider, SecretStr | None]:
    return {Provider.SUPADATA: settings.supadata_api_key, Provider.APIFY: settings.apify_token}


def build_local_catalog(config: VideoTranscriptConfig, settings: TrellisSettings) -> StaticCatalog:
    """The configured order with the environment's keys, skipping (and logging) those without one."""
    keys = environment_keys(settings)
    built: list[RoutedSource] = []
    for name in config.sources:
        entry = REGISTRY[name]
        key = keys[entry.provider] if entry.provider is not None else None
        if entry.provider is not None and key is None:
            _log.warning("caption source skipped: its key is not set", source=name.value)
            continue
        built.append(
            RoutedSource(
                name,
                entry.build(config, key),
                entry.is_paid,
                entry.only_for_requesters_without_listening,
                entry.provider,
            )
        )
    if not built:
        raise ConfigurationError(
            "no configured caption source can be built: set the keys of the sources listed in [worker] sources"
        )
    _log.info("caption sources ready", order=[routed.name.value for routed in built])
    return StaticCatalog(built)
