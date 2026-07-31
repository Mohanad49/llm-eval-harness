"""Providers that wrap a store instead of a model.

Three modes, and the difference between them is entirely about what happens on a
cache miss:

* :class:`CachingProvider` — miss calls the model. For iterating locally.
* :class:`RecordingProvider` — miss calls the model and commits the result as a
  cassette. Run deliberately, when you intend to produce evidence.
* :class:`ReplayProvider` — miss is an error. For CI and for anyone reviewing this
  repository without a model to hand.

Making a replay miss fail loudly is the important one. The tempting alternative is to
fall back to the live model, which turns a missing recording into a slow test instead
of a failing one — and then CI, which has no model, produces a green run that
evaluated nothing.
"""

from __future__ import annotations

from llm_eval.cache import GenerationStore
from llm_eval.generation import (
    Capabilities,
    Generation,
    GenerationRequest,
    Provider,
    ProviderError,
)


class CassetteMissError(ProviderError):
    """A replayed run asked for a generation that was never recorded."""


class CachingProvider:
    """Serve from the store where possible, otherwise call the wrapped provider."""

    def __init__(self, inner: Provider, store: GenerationStore) -> None:
        self._inner = inner
        self._store = store
        self.name = inner.name

    def capabilities(self, model: str) -> Capabilities:
        """The wrapped provider's, unchanged.

        A cache does not make an unsupported control supported, and answering
        otherwise here would let a request that must fail against the live provider
        pass in a cached run.
        """
        return self._inner.capabilities(model)

    def generate(self, request: GenerationRequest) -> Generation:
        key = request.cache_key(self._inner.name)
        hit = self._store.get(key)
        if hit is not None:
            return hit
        generation = self._inner.generate(request)
        self._store.put(key, request, generation)
        return generation


class RecordingProvider(CachingProvider):
    """Identical to caching, named separately so the intent is visible.

    The two differ only in which store they are pointed at — a disposable cache or the
    committed cassette directory — and that is a decision the caller should make
    explicitly rather than discover from a path.
    """


class ReplayProvider:
    """Serve only from the store. A miss is a failure, not a fallback."""

    def __init__(self, store: GenerationStore, inner_name: str) -> None:
        self._store = store
        # The name of the provider whose recordings this replays. Keys are namespaced
        # by provider, so replaying needs the original name rather than "replay".
        self._inner_name = inner_name
        self.name = f"replay:{inner_name}"

    def capabilities(self, model: str) -> Capabilities:
        """Everything, because a replay only serves what was already recorded.

        The recording was made through the real provider, which enforced its own
        limits at the time. Re-imposing them here would mean a replayed run could
        refuse to serve a cassette that demonstrably exists.
        """
        return Capabilities(
            supports_temperature=True,
            supports_seed=True,
            supports_structured_output=True,
            supports_thinking=True,
        )

    def generate(self, request: GenerationRequest) -> Generation:
        key = request.cache_key(self._inner_name)
        hit = self._store.get(key)
        if hit is None:
            raise CassetteMissError(
                f"no recording for {self._inner_name} request {key[:12]} "
                f"(model={request.model!r}, sample={request.sample_index}). "
                f"Record it with `make eval-live`, then commit the cassette."
            )
        return hit
