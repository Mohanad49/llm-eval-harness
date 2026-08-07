"""Runtime configuration for an eval run.

The setting that matters is ``mode``, and it defaults to ``replay`` on purpose. The
obvious default is to call the model, and it is the wrong one here: a fresh checkout,
a fork, or a CI runner has no model, and a suite whose default behaviour is to hang
for an hour and then fail is a suite nobody runs twice.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

Mode = Literal["replay", "record", "live"]


class Settings(BaseSettings):
    """Environment-driven settings, all prefixed ``LLM_EVAL_``."""

    model_config = SettingsConfigDict(env_prefix="LLM_EVAL_", env_file=".env", extra="ignore")

    # replay — serve recorded cassettes; a miss fails the run.
    # record — call the system under test and commit what it said.
    # live   — call it, cache locally, commit nothing.
    mode: Mode = "replay"

    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_timeout_s: float = 600.0

    # A different model family from the system under test, on purpose: a model grading
    # its own output likes it, and one model in both roles shares a blind spot with
    # itself. Reasoning is off because it roughly doubles the token count, which on
    # this hardware decides whether a validation pass finishes overnight.
    judge_model: str = "qwen3:8b"
    judge_thinking: bool | None = False

    # Draws per case. One is the wrong default for a probabilistic system but the right
    # one for a suite whose cassettes are recorded a sample at a time: raising it makes
    # every unrecorded case fail on replay until the extra draws exist.
    samples: int = 1

    # Which recorded system to replay, when the cassette directory holds more than one.
    # Only needed once a second prompt version has been recorded.
    prompt_version: str | None = None

    # The exact identity key, for when prompt_version is ambiguous — which it becomes
    # as soon as two systems share a prompt and differ in corpus or model.
    system: str | None = None

    sut_url: str = "http://127.0.0.1:8099"
    sut_timeout_s: float = 600.0

    # Relative to the working directory, which is the repository root for every
    # documented entry point (`make eval`, `uv run pytest`). Absolute paths work if a
    # caller needs them.
    cassettes: Path = Path("evals/cassettes")
    cache: Path = Path(".llm-eval-cache")
    datasets: Path = Path("evals/datasets")
    labels: Path = Path("evals/labels")
    results: Path = Path("evals/results")


def load_settings() -> Settings:
    return Settings()
