"""Tests for prompt loading.

These matter more than their size suggests. A prompt that loads with a section
missing, or whose placeholders silently fail to substitute, produces a system that
answers questions without the context it was supposed to be given — and that failure
looks like a bad model rather than a broken loader.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from ragbot.prompts import PromptError, load_prompt

VALID = """---
id: answer
version: v9
notes: >
  A multi-line note
  folded onto one value.
---

# system

Be terse.

# user

Reference material:

{context}

Question: {question}
"""


def write(tmp_path: Path, text: str, name: str = "answer.v9.md") -> Path:
    (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


def test_loads_sections_and_metadata(tmp_path: Path) -> None:
    prompt = load_prompt(write(tmp_path, VALID), "answer", "v9")

    assert prompt.system == "Be terse."
    assert prompt.metadata["id"] == "answer"
    assert prompt.metadata["notes"] == "A multi-line note folded onto one value."


def test_render_leaves_braces_in_the_context_alone(tmp_path: Path) -> None:
    """The corpus is SQLite documentation, and it is full of braces.

    ``str.format`` would raise on ``{...}`` in a C or SQL example, or worse, treat it
    as a field name and substitute something. Every retrieval-augmented call would be
    affected, so this is the failure the loader most needs to be immune to.
    """
    prompt = load_prompt(write(tmp_path, VALID), "answer", "v9")

    rendered = prompt.render_user(
        context="typedef struct {int x;} Foo; -- and a {placeholder}",
        question="What is Foo?",
    )

    assert "{int x;}" in rendered
    assert "{placeholder}" in rendered
    assert "What is Foo?" in rendered


def test_missing_file_lists_what_is_available(tmp_path: Path) -> None:
    write(tmp_path, VALID)

    with pytest.raises(PromptError, match=r"answer\.v9\.md"):
        load_prompt(tmp_path, "answer", "v10")


def test_rejects_a_user_section_without_placeholders(tmp_path: Path) -> None:
    """A prompt that never interpolates the context is not a RAG prompt.

    It would still load, still run, and produce plausible answers from the model's own
    knowledge of SQLite — which is exactly the thing the groundedness metric exists to
    catch, arriving from a direction nobody would think to look.
    """
    broken = VALID.replace("{context}", "the reference material")

    with pytest.raises(PromptError, match="must contain"):
        load_prompt(write(tmp_path, broken), "answer", "v9")


def test_rejects_a_missing_section(tmp_path: Path) -> None:
    broken = VALID.split("# user")[0]

    with pytest.raises(PromptError, match="missing section"):
        load_prompt(write(tmp_path, broken), "answer", "v9")


def test_rejects_a_file_without_front_matter(tmp_path: Path) -> None:
    with pytest.raises(PromptError, match="front matter"):
        load_prompt(
            write(tmp_path, "# system\n\nhi\n\n# user\n\n{context}{question}"), "answer", "v9"
        )


def test_the_committed_prompt_loads() -> None:
    """The shipped prompt is held to the same rules as a test fixture."""
    prompt = load_prompt(Path("prompts"), "answer", "v1")

    assert "{context}" in prompt.user_template
    assert prompt.metadata["version"] == "v1"
