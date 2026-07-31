"""The service's own Ollama client.

This duplicates a little of ``llm_eval.providers.ollama`` on purpose. The system under
test must not import its own test harness: if it did, "the harness works" and "the
service works" would share code, and a bug in the shared part would be invisible to
both. It is also the more honest arrangement — a real system under test is written by
someone who has never heard of the eval suite that will be pointed at it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx


class GenerationError(RuntimeError):
    """The model could not be reached, or returned nothing usable."""


@dataclass(frozen=True, slots=True)
class Completion:
    text: str
    model: str
    latency_ms: int
    input_tokens: int | None
    output_tokens: int | None


class OllamaClient:
    def __init__(self, base_url: str, timeout_s: float) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = httpx.Client(timeout=timeout_s)

    def complete(
        self,
        model: str,
        system: str,
        user: str,
        max_tokens: int,
        temperature: float | None,
        seed: int | None,
    ) -> Completion:
        options: dict[str, Any] = {"num_predict": max_tokens}
        if temperature is not None:
            options["temperature"] = temperature
        if seed is not None:
            options["seed"] = seed

        started = time.perf_counter()
        try:
            response = self._client.post(
                f"{self._base_url}/api/chat",
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    "stream": False,
                    "options": options,
                },
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise GenerationError(f"ollama request failed: {exc}") from exc

        body: dict[str, Any] = response.json()
        message = body.get("message")
        if not isinstance(message, dict) or "content" not in message:
            raise GenerationError(f"ollama returned no message content: {body!r}")

        return Completion(
            text=str(message["content"]).strip(),
            model=str(body.get("model", model)),
            latency_ms=round((time.perf_counter() - started) * 1000),
            input_tokens=_as_int(body.get("prompt_eval_count")),
            output_tokens=_as_int(body.get("eval_count")),
        )


def _as_int(value: object) -> int | None:
    return int(value) if isinstance(value, int) else None
