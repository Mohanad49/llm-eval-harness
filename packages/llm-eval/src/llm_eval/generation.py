"""The generation vocabulary: one request in, one recorded generation out.

Every provider implements :class:`Provider`, and so does the client for the system
under test. From the harness's side those are the same kind of thing — an expensive,
non-deterministic call that turns an input into text — and giving them one interface
means the store, the caching and the record/replay wrappers are written once instead
of twice.

The interface is deliberately narrow: no streaming, no chat history, no tool calls.
The harness only ever needs a single completed answer it can score, and anything
richer would be surface that no scorer uses and every new adapter has to implement.

The part worth arguing about is :class:`Capabilities`. The usual shape for this
interface is to accept ``temperature`` and ``seed`` everywhere and let each adapter
drop what it cannot use. That is wrong here, and increasingly wrong in general:
Anthropic's current models reject ``temperature``, ``top_p`` and ``top_k`` outright
with an HTTP 400, so "set temperature to 0 for reproducibility" is not advice that can
be followed against them at all. An adapter that quietly ignored the argument would
leave an eval reporting numbers it believes are pinned and are not, which is a worse
failure than an exception: it is wrong in a direction nobody checks.

So a control the provider does not support is an error, not a no-op.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


class ProviderError(RuntimeError):
    """A provider could not produce a generation."""


class UnsupportedControlError(ProviderError):
    """A request asked for a determinism control the provider does not offer.

    Raised rather than warned about. See the module docstring: silently dropping the
    control produces an eval whose reproducibility claims are false.
    """


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What a provider will let the caller control.

    These are statements about the provider's API, not about how well it works.
    ``supports_seed`` being true does not promise that two runs with the same seed
    return the same text — no provider promises that — only that the parameter is
    accepted. Reproducibility in this harness comes from recording generations, never
    from asking nicely for them to repeat.
    """

    supports_temperature: bool
    supports_seed: bool
    supports_structured_output: bool


@dataclass(frozen=True, slots=True)
class GenerationRequest:
    """Everything that determines a generation, and therefore its cache identity."""

    model: str
    prompt: str
    system: str | None = None
    max_tokens: int = 512
    temperature: float | None = None
    seed: int | None = None
    # A JSON Schema the provider must constrain its output to, where it can.
    json_schema: dict[str, Any] | None = None
    # Which draw this is from the same distribution. Never sent to the provider.
    #
    # It exists purely to give the k-th sample of a case its own slot in the store.
    # Without it, N-sampling against a cache collapses: every draw hashes to the same
    # key, the second through Nth reads return the first generation, and the measured
    # variance is exactly zero. That failure is silent and looks like a beautifully
    # stable model, which is why the field lives in the request rather than being
    # bolted onto the cache key somewhere further out.
    sample_index: int = 0

    def cache_key(self, provider: str) -> str:
        """A stable identity for this request against a named provider.

        The provider name is part of the key because the same prompt against the same
        model name on two different providers is not the same call, and a recording
        made against one must never be replayed as evidence about the other.
        """
        payload = {
            "provider": provider,
            "model": self.model,
            "system": self.system,
            "prompt": self.prompt,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "seed": self.seed,
            "json_schema": self.json_schema,
            "sample_index": self.sample_index,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Generation:
    """One completed generation, plus what it cost to obtain.

    ``cost_usd`` is provider billing only, so it is ``0.0`` for a locally hosted
    model. That is honest about the invoice and misleading about the expense: on a
    local model the real budget is wall-clock time, which is why ``latency_ms`` is
    recorded with the same care and reported alongside it.
    """

    text: str
    provider: str
    model: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float = 0.0
    finish_reason: str | None = None
    # Set when the generation came from a store rather than from the provider.
    replayed: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class Provider(Protocol):
    """A source of generations.

    Implementations must reject controls they do not support (see
    :class:`UnsupportedControlError`) rather than ignoring them.
    """

    name: str
    capabilities: Capabilities

    def generate(self, request: GenerationRequest) -> Generation: ...


def check_supported(provider: Provider, request: GenerationRequest) -> None:
    """Raise if the request asks for something the provider does not offer.

    Shared by every adapter so the rule is stated once. ``temperature`` is only
    treated as a request to control it when it is set: passing ``None`` means "use
    whatever the provider does by default", which every provider supports.
    """
    caps = provider.capabilities
    if request.temperature is not None and not caps.supports_temperature:
        raise UnsupportedControlError(
            f"{provider.name} does not accept a temperature. Leave it unset, or record "
            f"generations and replay them if you need a fixed answer."
        )
    if request.seed is not None and not caps.supports_seed:
        raise UnsupportedControlError(f"{provider.name} does not accept a seed.")
    if request.json_schema is not None and not caps.supports_structured_output:
        raise UnsupportedControlError(
            f"{provider.name} cannot constrain output to a JSON Schema. Score the raw "
            f"text instead, or use a provider that can."
        )
