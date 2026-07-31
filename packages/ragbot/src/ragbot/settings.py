"""Configuration for the system under test.

One setting is worth explaining. ``temperature`` and ``seed`` both default to unset,
which means the model runs at whatever it normally does — for Llama, sampling at
around 0.8. The tidier-looking choice is temperature 0 with a fixed seed, and it would
be the wrong one here: a system under test that returns the same string every time
has no variance to measure, and every number the harness exists to produce — pass
rate across N samples, variance flags, the difference between "the model got worse"
and "the model was never reliable here" — would be trivially zero.

The determinism this project needs comes from recording what the model said, not from
asking it to say the same thing twice.
"""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RAGBOT_", env_file=".env", extra="ignore")

    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_timeout_s: float = 600.0

    # Small on purpose. The brief for this project asks for a system under test that
    # is minimal and imperfect, and a 3B model produces exactly the ungrounded and
    # partially-correct answers the scorers need to have something to catch.
    model: str = "llama3.2:latest"
    max_tokens: int = 400
    temperature: float | None = None
    seed: int | None = None

    corpus: Path = Path("corpus")
    prompts: Path = Path("prompts")
    prompt_id: str = "answer"
    prompt_version: str = "v1"
    top_k: int = 3

    embedding_model: str = "BAAI/bge-small-en-v1.5"
