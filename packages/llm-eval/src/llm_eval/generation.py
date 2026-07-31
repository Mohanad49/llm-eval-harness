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
    """What a provider will let the caller control **for a given model**.

    These are statements about the API, not about how well it works. ``supports_seed``
    being true does not promise that two runs with the same seed return the same text —
    no provider promises that — only that the parameter is accepted. Reproducibility in
    this harness comes from recording generations, never from asking nicely for them to
    repeat.

    Capabilities are looked up per model rather than per provider, and that is not
    pedantry. Anthropic is the counter-example that forces it: Opus 5 rejects
    ``temperature`` with a 400 while Haiku 4.5 accepts it, so "does Anthropic support
    temperature" has no answer. A per-provider table would have had to pick one, and
    whichever it picked would be wrong for half the models behind it — silently, since
    the harness would either refuse a legal request or wave through one that 400s.
    """

    supports_temperature: bool
    supports_seed: bool
    supports_structured_output: bool
    # Whether the caller can switch the model's reasoning on or off. False covers both
    # "never reasons" and "always reasons and will not stop", which are different
    # models with the same consequence for a caller: asking is pointless.
    supports_thinking: bool = False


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
    # Whether the model should reason before answering, where it offers the choice.
    #
    # This is a generation control in the same family as temperature, not an Ollama
    # quirk: Anthropic's Opus 5 reasons by default and exposes the same switch. It
    # belongs on the request because it changes the output, and so must change the
    # cache key — a recording made with reasoning on is not evidence about a run with
    # it off. On this hardware it also roughly doubles the token count, which is why
    # the judge turns it off.
    thinking: bool | None = None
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

        Optional controls that are unset are **left out of the payload entirely**
        rather than serialised as null. That is what lets a new control be added later
        without invalidating every recording made before it existed: a request that
        does not ask for reasoning hashes the same as one made when the field did not
        exist, because in both cases the caller is saying nothing about it. Serialising
        ``"thinking": null`` instead would silently orphan every cassette in the
        repository the day the field landed, and the symptom would be a suite that
        suddenly cannot replay anything with no obvious cause.
        """
        return hashlib.sha256(self._canonical_payload(provider).encode("utf-8")).hexdigest()

    def _canonical_payload(self, provider: str) -> str:
        """The exact bytes that get hashed. Split out so a test can inspect them."""
        payload: dict[str, Any] = {
            "provider": provider,
            "model": self.model,
            "prompt": self.prompt,
            "max_tokens": self.max_tokens,
            "sample_index": self.sample_index,
        }
        optional: dict[str, Any] = {
            "system": self.system,
            "temperature": self.temperature,
            "seed": self.seed,
            "json_schema": self.json_schema,
            "thinking": self.thinking,
        }
        payload.update({k: v for k, v in optional.items() if v is not None})
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))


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
    # Which draw of the case this was. Carried on the result, not just the request, so
    # a scorer that makes its own model call — the judge — can key that call to the
    # same sample. Without it every sample of a case would share one judge verdict and
    # the judge's own variance would be invisible.
    sample_index: int = 0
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

    def capabilities(self, model: str) -> Capabilities: ...

    def generate(self, request: GenerationRequest) -> Generation: ...


def check_supported(provider: Provider, request: GenerationRequest) -> None:
    """Raise if the request asks for something the provider does not offer.

    Shared by every adapter so the rule is stated once. ``temperature`` is only
    treated as a request to control it when it is set: passing ``None`` means "use
    whatever the provider does by default", which every provider supports.
    """
    caps = provider.capabilities(request.model)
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
    if request.thinking is not None and not caps.supports_thinking:
        raise UnsupportedControlError(
            f"{provider.name} does not let the caller switch reasoning on or off."
        )
