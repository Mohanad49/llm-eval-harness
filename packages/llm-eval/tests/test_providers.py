"""Tests for the provider boundary, the store, and the three run modes.

None of these call a model. That is the property being protected: the machinery that
decides whether a generation is fetched, cached, recorded or refused has to be
testable without the thing it is deciding about.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from llm_eval.cache import GenerationStore
from llm_eval.generation import (
    Capabilities,
    Generation,
    GenerationRequest,
    Provider,
    UnsupportedControlError,
    check_supported,
)
from llm_eval.providers.recording import CachingProvider, CassetteMissError, ReplayProvider


class CountingProvider:
    """A provider that returns a fixed answer and counts how often it was asked."""

    def __init__(self, capabilities: Capabilities | None = None) -> None:
        self.name = "fake"
        self._capabilities = capabilities or Capabilities(
            supports_temperature=True,
            supports_seed=True,
            supports_structured_output=True,
        )
        self.calls = 0

    def capabilities(self, model: str) -> Capabilities:
        return self._capabilities

    def generate(self, request: GenerationRequest) -> Generation:
        check_supported(self, request)
        self.calls += 1
        return Generation(
            text=f"answer {self.calls}",
            provider=self.name,
            model=request.model,
            latency_ms=1,
            output_tokens=2,
        )


def a_request(**overrides: object) -> GenerationRequest:
    defaults: dict[str, object] = {"model": "m", "prompt": "what is VACUUM?"}
    defaults.update(overrides)
    return GenerationRequest(**defaults)  # type: ignore[arg-type]


def test_identical_requests_share_a_key() -> None:
    assert a_request().cache_key("p") == a_request().cache_key("p")


def test_sample_index_changes_the_key() -> None:
    """The regression that would make N-sampling report zero variance.

    If the k-th draw of a case hashed to the same key as the first, every sample after
    the first would be served the first one's text and the suite would conclude the
    model is perfectly stable. Nothing about that failure looks like a bug.
    """
    keys = {a_request(sample_index=i).cache_key("p") for i in range(5)}
    assert len(keys) == 5


def test_the_key_scheme_is_pinned() -> None:
    """A golden hash, so changing the scheme has to be a decision rather than a slip.

    Every recorded cassette in the repository is filed under a key produced by this
    function. Widening the payload — adding a field, or serialising an unset one as
    null — orphans all of them at once, and the symptom is a suite that abruptly cannot
    replay anything with no obvious cause.

    If this test fails, that is the change you just made. It may still be the right
    change; it has to be a deliberate one, taken with the cassettes deleted and
    re-recorded in the same commit.
    """
    key = GenerationRequest(model="m", prompt="what is VACUUM?").cache_key("p")

    assert key == "8f2498ed87fb6c78f21b54b2ed803d49278a614d52b5907d669a02b85d8108c5"


def test_unset_optional_controls_are_absent_from_the_key() -> None:
    """The property that lets a new control be added without orphaning cassettes.

    A request that says nothing about reasoning must hash identically whether the
    field exists or not, which means unset optional values are omitted from the
    payload rather than serialised as null.
    """
    payload = json.loads(a_request()._canonical_payload("p"))

    assert set(payload) == {"provider", "model", "prompt", "max_tokens", "sample_index"}
    assert None not in payload.values()


def test_setting_an_optional_control_does_change_the_key() -> None:
    """The other half: an unset control and a set one are different calls."""
    assert a_request().cache_key("p") != a_request(thinking=False).cache_key("p")
    assert a_request(thinking=True).cache_key("p") != a_request(thinking=False).cache_key("p")


def test_provider_name_changes_the_key() -> None:
    assert a_request().cache_key("ollama") != a_request().cache_key("anthropic")


@pytest.mark.parametrize(
    "field,value",
    [
        ("prompt", "something else"),
        ("system", "you are terse"),
        ("model", "other-model"),
        ("max_tokens", 64),
        ("temperature", 0.7),
        ("seed", 1),
        ("thinking", True),
    ],
)
def test_every_request_field_changes_the_key(field: str, value: object) -> None:
    assert a_request().cache_key("p") != a_request(**{field: value}).cache_key("p")


def test_store_round_trip_marks_the_result_replayed(tmp_path: Path) -> None:
    store = GenerationStore(tmp_path)
    request = a_request()
    original = Generation(text="hello", provider="fake", model="m", latency_ms=7)

    assert store.put(request.cache_key("fake"), request, original) is True
    restored = store.get(request.cache_key("fake"))

    assert restored is not None
    assert restored.text == "hello"
    assert restored.latency_ms == 7
    # The stored entry was written by a live call, so it was not replayed. Reading it
    # back is a replay, and the flag has to reflect how this copy was obtained.
    assert original.replayed is False
    assert restored.replayed is True


def test_store_refuses_to_overwrite(tmp_path: Path) -> None:
    """Recordings are evidence. Overwriting one hides that the output changed."""
    store = GenerationStore(tmp_path)
    request = a_request()
    key = request.cache_key("fake")

    store.put(key, request, Generation(text="first", provider="fake", model="m", latency_ms=1))
    written = store.put(
        key, request, Generation(text="second", provider="fake", model="m", latency_ms=1)
    )

    assert written is False
    kept = store.get(key)
    assert kept is not None and kept.text == "first"


def test_stored_entry_records_the_request(tmp_path: Path) -> None:
    """A cassette holding only an answer cannot be reviewed."""
    store = GenerationStore(tmp_path)
    request = a_request()
    key = request.cache_key("fake")
    store.put(key, request, Generation(text="x", provider="fake", model="m", latency_ms=1))

    contents = store.path_for(key).read_text(encoding="utf-8")
    assert "what is VACUUM?" in contents
    assert "recorded_at" in contents


def test_caching_provider_calls_the_model_once(tmp_path: Path) -> None:
    inner = CountingProvider()
    provider = CachingProvider(inner, GenerationStore(tmp_path))
    request = a_request()

    first = provider.generate(request)
    second = provider.generate(request)

    assert inner.calls == 1
    assert first.text == second.text
    assert first.replayed is False
    assert second.replayed is True


def test_caching_provider_keeps_the_inner_capabilities(tmp_path: Path) -> None:
    """A cache must not launder an unsupported control into a supported one."""
    inner = CountingProvider(
        Capabilities(
            supports_temperature=False,
            supports_seed=False,
            supports_structured_output=False,
        )
    )
    provider: Provider = CachingProvider(inner, GenerationStore(tmp_path))

    with pytest.raises(UnsupportedControlError, match="temperature"):
        provider.generate(a_request(temperature=0.0))


def test_replay_provider_serves_a_recording(tmp_path: Path) -> None:
    store = GenerationStore(tmp_path)
    request = a_request()
    store.put(
        request.cache_key("fake"),
        request,
        Generation(text="recorded", provider="fake", model="m", latency_ms=1),
    )

    assert ReplayProvider(store, "fake").generate(request).text == "recorded"


def test_replay_provider_fails_on_a_miss(tmp_path: Path) -> None:
    """The alternative — falling back to the live model — makes CI lie.

    CI has no model. A replay that silently fell through would either hang or error
    somewhere unrelated, and on a machine that does have one it would quietly evaluate
    against a generation nobody reviewed.
    """
    with pytest.raises(CassetteMissError, match="make eval-live"):
        ReplayProvider(GenerationStore(tmp_path), "fake").generate(a_request())


def test_unsupported_temperature_is_an_error_not_a_warning() -> None:
    """Mirrors Anthropic's current models, which reject temperature with a 400.

    Dropping the argument instead would leave the harness reporting a pinned
    temperature it never set.
    """
    provider = CountingProvider(
        Capabilities(
            supports_temperature=False,
            supports_seed=True,
            supports_structured_output=True,
        )
    )

    with pytest.raises(UnsupportedControlError):
        provider.generate(a_request(temperature=0.0))

    # Leaving it unset is not a request to control it, so it must still work.
    assert provider.generate(a_request()).text == "answer 1"
