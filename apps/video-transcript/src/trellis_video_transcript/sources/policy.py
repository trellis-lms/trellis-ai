"""The sources an admin chose: the backend's policy and keys, read again at most a minute later.

A failed reload keeps what was read before. A policy that was never read means YouTube only, so an
outage never starts spending money.
"""

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from pydantic import SecretStr, ValidationError

from trellis_core.errors import TrellisError
from trellis_core.logs import get_logger
from trellis_core.secrets import SecretRegistry
from trellis_sdk.generated.models.caption_source import CaptionSourceView
from trellis_sdk.generated.resources.caption_source import CaptionSourceResource
from trellis_video_transcript.config import VideoTranscriptConfig
from trellis_video_transcript.sources.base import CaptionSource, Provider, SourceName
from trellis_video_transcript.sources.registry import REGISTRY
from trellis_video_transcript.sources.router import CatalogSnapshot, RoutedSource

_log = get_logger(__name__)

_LOG_MASK_NAME: Final = "caption source key"


@dataclass(frozen=True)
class _Key:
    value: SecretStr
    revision: str


@dataclass(frozen=True)
class _Entry:
    name: SourceName
    resting_until: datetime | None


@dataclass(frozen=True)
class _Adapter:
    source: CaptionSource
    revision: str | None


class PolicyCatalog:
    def __init__(
        self,
        resource: CaptionSourceResource,
        config: VideoTranscriptConfig,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._resource = resource
        self._config = config
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: tuple[_Entry, ...] = (_Entry(SourceName.YOUTUBE, None),)
        self._keys: dict[Provider, _Key] = {}
        self._adapters: dict[SourceName, _Adapter] = {}
        # Another request may still be using a replaced adapter, so they are closed at shutdown.
        self._retired: list[CaptionSource] = []
        self._read_at: float | None = None
        self._changed_at: datetime | None = None
        self._policy_read = False
        self._keys_read = False

    def snapshot(self) -> CatalogSnapshot:
        with self._lock:
            now = self._clock()
            if self._read_at is None or now - self._read_at >= self._config.policy_ttl_s:
                self._reload()
                self._read_at = now
            routed: list[RoutedSource] = []
            for entry in self._entries:
                source = self._routed(entry)
                if source is not None:
                    routed.append(source)
            paid_without_keys = not self._keys_read and any(
                REGISTRY[entry.name].is_paid for entry in self._entries
            )
            return CatalogSnapshot(
                tuple(routed), self._changed_at, not self._policy_read or paid_without_keys
            )

    def close(self) -> None:
        with self._lock:
            for adapter in self._adapters.values():
                adapter.source.close()
            for source in self._retired:
                source.close()
            self._adapters.clear()
            self._retired.clear()

    def _reload(self) -> None:
        changed_at = None
        try:
            policy = self._resource.get_caption_policy()
            self._entries = tuple(_entries(policy.sources))
            self._policy_read = True
            changed_at = policy.changed_at
        except (TrellisError, ValidationError) as exc:
            _log.warning(
                "caption source policy not read, keeping the last", reason=type(exc).__name__
            )
        try:
            keys = self._resource.read_provider_keys()
        except (TrellisError, ValidationError) as exc:
            _log.warning(
                "caption source keys not read, keeping the last", reason=type(exc).__name__
            )
            return
        for key in keys:
            SecretRegistry.default().register(_LOG_MASK_NAME, key.key)
        self._keys = {
            Provider(key.provider.value): _Key(SecretStr(key.key), key.revision) for key in keys
        }
        self._keys_read = True
        # Only with both read: a failure must not claim a change whose key this worker never saw.
        if changed_at is not None:
            self._changed_at = changed_at

    def _routed(self, entry: _Entry) -> RoutedSource | None:
        spec = REGISTRY[entry.name]
        key = self._keys.get(spec.provider) if spec.provider is not None else None
        if spec.provider is not None and key is None:
            return None
        revision = key.revision if key is not None else None
        adapter = self._adapters.get(entry.name)
        if adapter is None or adapter.revision != revision:
            if adapter is not None:
                self._retired.append(adapter.source)
            value = key.value if key is not None else None
            adapter = _Adapter(spec.build(self._config, value), revision)
            self._adapters[entry.name] = adapter
        return RoutedSource(
            entry.name,
            adapter.source,
            spec.is_paid,
            provider=spec.provider,
            revision=revision,
            cost_micros=spec.cost_micros(self._config),
            price_micros=spec.price_micros(self._config),
            resting_until=entry.resting_until,
        )


def _entries(sources: Sequence[CaptionSourceView]) -> list[_Entry]:
    """The enabled sources this worker has an adapter for, in the admin's order."""
    entries: list[_Entry] = []
    unavailable: list[str] = []
    for item in sources:
        name = item.source.value.lower()
        if not item.enabled:
            continue
        if not item.available:
            unavailable.append(name)
            continue
        if name not in SourceName:
            _log.debug("caption source has no adapter yet", source=name)
            continue
        entries.append(_Entry(SourceName(name), item.resting_until))
    if unavailable:
        _log.warning("enabled caption sources are unavailable, skipping them", sources=unavailable)
    return entries
