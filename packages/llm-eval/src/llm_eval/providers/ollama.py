"""Adapter for a locally hosted Ollama server.

Ollama is the only live provider implemented so far, because it is the only one this
project has credentials for. That is a deliberate limit and not a design opinion: an
adapter that has never issued a request is not evidence that anything is
provider-agnostic, so the Anthropic and OpenAI adapters are absent rather than
stubbed.

It is also, usefully, the provider with the *widest* capability surface of the three
the harness is designed for — it accepts a temperature, a seed and a JSON Schema —
which means the capability checks in :mod:`llm_eval.generation` are the thing
under-exercised here, not over-exercised. Those checks matter most for the provider
that refuses the most, and that provider is Anthropic.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from llm_eval.generation import (
    Capabilities,
    Generation,
    GenerationRequest,
    ProviderError,
    check_supported,
)

DEFAULT_BASE_URL = "http://127.0.0.1:11434"

# Generous by the standards of an HTTP client and about right for this one. A 3B model
# on a CPU answers a retrieval-augmented question in tens of seconds, and an 8B judge
# in rather more; a conventional 30-second timeout would turn the slowest and most
# interesting cases into errors.
DEFAULT_TIMEOUT_S = 600.0

# Model families whose weights were trained to reason before answering, and which
# therefore honour Ollama's `think` switch. Everything else rejects it, so the list is
# an allow-list rather than a deny-list: a model nobody has checked is assumed not to
# reason, which fails a request that asks for it instead of sending a parameter the
# server will reject with a message about a field the caller never mentioned.
THINKING_FAMILIES = ("qwen3", "deepseek-r1", "gpt-oss", "magistral")


class OllamaProvider:
    """Calls a local Ollama server's chat endpoint."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        client: httpx.Client | None = None,
    ) -> None:
        self.name = "ollama"
        self._base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=timeout_s)

    def capabilities(self, model: str) -> Capabilities:
        """Ollama's own surface is uniform; only reasoning varies by model.

        Temperature, seed and JSON-Schema output are properties of the Ollama server
        rather than of the weights behind it, so they hold for anything it serves.
        Reasoning is a property of the model, which is exactly the split the per-model
        lookup exists for.
        """
        family = model.split(":", 1)[0].casefold()
        return Capabilities(
            supports_temperature=True,
            supports_seed=True,
            supports_structured_output=True,
            supports_thinking=family.startswith(THINKING_FAMILIES),
        )

    def generate(self, request: GenerationRequest) -> Generation:
        check_supported(self, request)

        messages: list[dict[str, str]] = []
        if request.system is not None:
            messages.append({"role": "system", "content": request.system})
        messages.append({"role": "user", "content": request.prompt})

        options: dict[str, Any] = {"num_predict": request.max_tokens}
        if request.temperature is not None:
            options["temperature"] = request.temperature
        if request.seed is not None:
            options["seed"] = request.seed

        payload: dict[str, Any] = {
            "model": request.model,
            "messages": messages,
            "stream": False,
            "options": options,
        }
        if request.json_schema is not None:
            payload["format"] = request.json_schema
        if request.thinking is not None:
            payload["think"] = request.thinking

        # Wall-clock, not the server's reported duration. The number that matters to
        # anyone running this suite is how long they waited, which includes queueing
        # behind another request and loading the model from disk — both of which
        # Ollama's own timings exclude.
        started = time.perf_counter()
        try:
            response = self._client.post(f"{self._base_url}/api/chat", json=payload)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError(f"ollama request failed: {exc}") from exc
        latency_ms = round((time.perf_counter() - started) * 1000)

        body: dict[str, Any] = response.json()
        message = body.get("message")
        if not isinstance(message, dict) or "content" not in message:
            raise ProviderError(f"ollama returned no message content: {body!r}")

        return Generation(
            text=str(message["content"]),
            provider=self.name,
            model=str(body.get("model", request.model)),
            latency_ms=latency_ms,
            input_tokens=_optional_int(body.get("prompt_eval_count")),
            output_tokens=_optional_int(body.get("eval_count")),
            # Nothing is billed for a local model. The expense is the latency above,
            # which is why it is recorded with the same care as a price would be.
            cost_usd=0.0,
            sample_index=request.sample_index,
            finish_reason=_optional_str(body.get("done_reason")),
        )


def _optional_int(value: object) -> int | None:
    return int(value) if isinstance(value, int) else None


def _optional_str(value: object) -> str | None:
    return str(value) if isinstance(value, str) else None
