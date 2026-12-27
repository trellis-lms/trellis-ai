"""The provider accounts an admin connected, read from the backend by the worker that pays with them."""

from dataclasses import dataclass
from typing import Final

from pydantic import SecretStr

from trellis_core.secrets import SecretRegistry
from trellis_sdk.generated.resources.caption_source import CaptionSourceResource

_LOG_MASK_NAME: Final = "provider key"


@dataclass(frozen=True)
class SavedKey:
    value: SecretStr
    revision: str
    """Changes when the key is replaced."""


def read_saved_keys(resource: CaptionSourceResource) -> dict[str, SavedKey]:
    """By provider name, the keys this worker may pay with; a refused key is not among them.

    Raises when the backend cannot be asked. Every key read is masked in the logs.
    """
    keys = resource.read_provider_keys()
    for key in keys:
        SecretRegistry.default().register(_LOG_MASK_NAME, key.key)
    return {key.provider.value: SavedKey(SecretStr(key.key), key.revision) for key in keys}
