"""Providers, and the wrapper that puts a store in front of one."""

from __future__ import annotations

from collections.abc import Callable

from llm_eval.cache import GenerationStore
from llm_eval.config import Settings
from llm_eval.generation import (
    Capabilities,
    Generation,
    GenerationRequest,
    Provider,
    ProviderError,
    UnsupportedControlError,
    check_supported,
)
from llm_eval.providers.recording import (
    CachingProvider,
    CassetteMissError,
    RecordingProvider,
    ReplayProvider,
)

__all__ = [
    "CachingProvider",
    "Capabilities",
    "CassetteMissError",
    "Generation",
    "GenerationRequest",
    "GenerationStore",
    "Provider",
    "ProviderError",
    "RecordingProvider",
    "ReplayProvider",
    "UnsupportedControlError",
    "check_supported",
    "wrap_for_mode",
]


def wrap_for_mode(
    settings: Settings,
    inner_name: str,
    make_inner: Callable[[], Provider],
) -> Provider:
    """Put the right store in front of a provider for the configured mode.

    ``make_inner`` is a factory rather than an instance because replaying must not
    require the live thing to exist. Constructing the system-under-test client opens a
    connection to it, and needing a running service in order to replay a recording of
    that service would defeat the point of having recorded it.
    """
    if settings.mode == "replay":
        return ReplayProvider(GenerationStore(settings.cassettes), inner_name)
    if settings.mode == "record":
        return RecordingProvider(make_inner(), GenerationStore(settings.cassettes))
    return CachingProvider(make_inner(), GenerationStore(settings.cache))
