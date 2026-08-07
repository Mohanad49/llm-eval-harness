"""The client for the system under test, expressed as a provider.

The harness reaches the service over HTTP and never imports it. That is what keeps
this a harness rather than a test suite for one Python package: the same eval could be
pointed at a service written in anything, and swapping the implementation behind the
endpoint does not touch a line here.

Modelling it as a :class:`~llm_eval.generation.Provider` is the other half of that.
From the harness's side the service and a raw model are the same kind of thing — an
expensive, non-deterministic call from an input to text — so the store, the caching
and the record/replay wrappers work on both without knowing which they have. The
alternative was a second, parallel caching mechanism for system-under-test calls,
which would have had to grow the same cache-key, replay-miss and never-overwrite
rules, separately and slightly differently.

The retrieved chunk ids ride along in ``Generation.extra``. They are not text the
model produced, but they are part of what the call returned, and losing them would
make retrieval impossible to score on its own.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from llm_eval.generation import Capabilities, Generation, GenerationRequest, ProviderError

# The filename is prefixed so it sorts away from the hash-named cassettes beside it.
IDENTITY_FILE = "_systems-under-test.json"


@dataclass(frozen=True, slots=True)
class SutIdentity:
    """What the recordings in a cassette directory were produced by.

    Written when recording and read when replaying. Without it a replayed run could
    not build a cache key at all: the key includes the system's model, prompt version
    and corpus fingerprint, and those are read from the live service — which a replay,
    by definition, cannot reach.

    Writing it down also means the cassette directory answers "what was under test
    here" on its own, to a reader who has no way to run the thing.
    """

    model: str
    prompt_id: str
    prompt_version: str
    corpus_fingerprint: str
    top_k: int
    max_tokens: int
    embedding_model: str

    @property
    def key(self) -> str:
        """The identity string used as ``GenerationRequest.model``.

        Every component is something that changes the answers. Change the model, edit
        the prompt, add a document to the corpus or retrieve a different number of
        chunks, and previously recorded generations stop matching — which is correct,
        because they describe a different system.
        """
        return (
            f"{self.model}+{self.prompt_id}.{self.prompt_version}"
            f"+corpus:{self.corpus_fingerprint}+k{self.top_k}"
        )

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> SutIdentity:
        return cls(
            model=str(config["model"]),
            prompt_id=str(config["prompt_id"]),
            prompt_version=str(config["prompt_version"]),
            corpus_fingerprint=str(config["corpus_fingerprint"]),
            top_k=int(config["top_k"]),
            max_tokens=int(config["max_tokens"]),
            embedding_model=str(config["embedding_model"]),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "prompt_id": self.prompt_id,
            "prompt_version": self.prompt_version,
            "corpus_fingerprint": self.corpus_fingerprint,
            "top_k": self.top_k,
            "max_tokens": self.max_tokens,
            "embedding_model": self.embedding_model,
        }

    def save(self, directory: Path) -> None:
        """Register this system in the directory's index of recorded systems.

        This originally refused to record a second system into a directory that
        already held one, on the grounds that mixing generations from two systems is
        how a comparison ends up meaningless. That was the right instinct and the wrong
        mechanism: generations are already namespaced by an identity key that includes
        the model, prompt version, corpus fingerprint and top-k, so two systems cannot
        collide. The guard was preventing the one thing prompt-version comparison
        needs — two systems' recordings side by side.

        So the file became an index. Nothing is mixed; several systems are listed, and
        replay says which one it wants.
        """
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / IDENTITY_FILE
        index: dict[str, Any] = {}
        if path.is_file():
            index = json.loads(path.read_text(encoding="utf-8"))
        index[self.key] = self.as_dict()
        path.write_text(json.dumps(index, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    @classmethod
    def index(cls, directory: Path) -> dict[str, SutIdentity]:
        path = directory / IDENTITY_FILE
        if not path.is_file():
            raise ProviderError(
                f"no {IDENTITY_FILE} in {directory}. Replaying needs to know what was "
                f"recorded; run `make eval-live` to record, which writes it."
            )
        raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return {key: cls.from_config(config) for key, config in raw.items()}

    @classmethod
    def load(
        cls,
        directory: Path,
        prompt_version: str | None = None,
        key: str | None = None,
    ) -> SutIdentity:
        """The system to replay.

        With one system recorded, it is unambiguous. With several, the caller has to
        say which — silently picking one would make a replayed run report numbers for
        a system nobody chose, and the output would look exactly the same either way.

        ``prompt_version`` is the convenient selector and stops being sufficient as
        soon as two systems share a prompt but differ elsewhere, which is what happened
        the moment a second corpus arrived. ``key`` is the exact identity and always
        works; the error below prints the available ones to copy.
        """
        systems = cls.index(directory)
        if key is not None:
            if key not in systems:
                raise ProviderError(
                    f"no system {key!r} in {directory}. Recorded:\n  "
                    + "\n  ".join(sorted(systems))
                )
            return systems[key]
        if prompt_version is not None:
            matches = [s for s in systems.values() if s.prompt_version == prompt_version]
            if not matches:
                raise ProviderError(
                    f"no recordings for prompt version {prompt_version!r} in {directory}. "
                    f"Recorded: {sorted({s.prompt_version for s in systems.values()})}"
                )
            if len(matches) > 1:
                raise ProviderError(
                    f"{len(matches)} systems share prompt version {prompt_version!r} and "
                    f"differ in model or corpus. Pick one with LLM_EVAL_SYSTEM:\n  "
                    + "\n  ".join(sorted(m.key for m in matches))
                )
            return matches[0]
        if len(systems) == 1:
            return next(iter(systems.values()))
        raise ProviderError(
            f"{len(systems)} systems recorded in {directory}. Choose one with "
            f"LLM_EVAL_SYSTEM (exact) or LLM_EVAL_PROMPT_VERSION (if unique):\n  "
            + "\n  ".join(sorted(systems))
        )


class SutClient:
    """Calls the system under test's ``/ask`` endpoint."""

    def __init__(self, base_url: str, timeout_s: float) -> None:
        self.name = "ragbot"
        self._base_url = base_url.rstrip("/")
        self._client = httpx.Client(timeout=timeout_s)

    def capabilities(self, model: str) -> Capabilities:
        """Nothing. The service applies its own settings and takes no overrides.

        Saying so honestly means a case that tries to pin a temperature gets an error
        rather than having its request silently ignored. It does not vary by model
        here, because the model is the service's choice rather than the caller's.
        """
        return Capabilities(
            supports_temperature=False,
            supports_seed=False,
            supports_structured_output=False,
            supports_thinking=False,
        )

    def fetch_identity(self) -> SutIdentity:
        try:
            response = self._client.get(f"{self._base_url}/config")
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"cannot reach the system under test at {self._base_url}: {exc}. "
                f"Start it with `make sut`."
            ) from exc
        return SutIdentity.from_config(response.json())

    def generate(self, request: GenerationRequest) -> Generation:
        try:
            response = self._client.post(f"{self._base_url}/ask", json={"question": request.prompt})
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError(f"system under test failed: {exc}") from exc

        body: dict[str, Any] = response.json()
        return Generation(
            text=str(body["answer"]),
            provider=self.name,
            model=request.model,
            latency_ms=int(body["latency_ms"]),
            input_tokens=body.get("input_tokens"),
            output_tokens=body.get("output_tokens"),
            cost_usd=0.0,
            sample_index=request.sample_index,
            extra={
                "retrieved": [chunk["chunk_id"] for chunk in body.get("retrieved", [])],
                "retrieval_scores": [chunk["score"] for chunk in body.get("retrieved", [])],
                "retrieved_text": [chunk.get("text", "") for chunk in body.get("retrieved", [])],
                "prompt_version": body.get("prompt_version"),
            },
        )
