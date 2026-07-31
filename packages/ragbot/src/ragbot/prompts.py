"""Versioned prompt files.

Prompts live in ``prompts/`` at the repository root as ``{id}.{version}.md``, and a
version is never edited in place — a change means a new file. That is the whole basis
of the phase-4 regression comparison: to say "v2 scored three points worse than v1 and
cost twice as much" you have to still have v1.

Each file is front matter plus a ``# system`` and a ``# user`` section. The user
section is versioned along with the system prompt because how the retrieved context is
framed is prompt engineering too, and a versioning scheme that covered only the system
prompt would miss half the changes people actually make.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
SECTION = re.compile(r"^# (system|user)\s*$", re.MULTILINE)


class PromptError(RuntimeError):
    """A prompt file is missing or malformed."""


@dataclass(frozen=True, slots=True)
class Prompt:
    prompt_id: str
    version: str
    system: str
    user_template: str
    metadata: dict[str, str]

    def render_user(self, context: str, question: str) -> str:
        """Fill the user template.

        ``str.replace`` rather than ``str.format``: the reference material is SQLite
        documentation, which contains braces in its SQL and C examples, and
        ``format`` would either raise on them or silently treat them as fields.
        """
        return self.user_template.replace("{context}", context).replace("{question}", question)


def _parse_front_matter(block: str) -> dict[str, str]:
    """Read ``key: value`` lines.

    Not a YAML parser, and not trying to be. The metadata here is a handful of flat
    strings, and taking a YAML dependency to read them would mean the prompt format
    quietly acquires anchors, multi-line flows and type coercion that nobody asked
    for. Continuation lines indented under a key are folded into that key's value,
    which covers the one multi-line case the format needs.
    """
    metadata: dict[str, str] = {}
    key: str | None = None
    for line in block.splitlines():
        if not line.strip():
            continue
        if line[:1].isspace() and key is not None:
            metadata[key] = f"{metadata[key]} {line.strip()}".strip()
            continue
        name, separator, value = line.partition(":")
        if not separator:
            raise PromptError(f"front matter line is not `key: value`: {line!r}")
        key = name.strip()
        metadata[key] = value.strip().lstrip(">").strip()
    return metadata


def load_prompt(root: Path, prompt_id: str, version: str) -> Prompt:
    path = root / f"{prompt_id}.{version}.md"
    if not path.is_file():
        available = sorted(p.name for p in root.glob(f"{prompt_id}.*.md")) if root.is_dir() else []
        raise PromptError(f"no prompt at {path}. Available: {available or 'none'}")

    text = path.read_text(encoding="utf-8")
    matter = FRONT_MATTER.match(text)
    if matter is None:
        raise PromptError(f"{path} has no `---` front matter block")
    metadata = _parse_front_matter(matter.group(1))
    body = text[matter.end() :]

    sections: dict[str, str] = {}
    marks = list(SECTION.finditer(body))
    for index, mark in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(body)
        sections[mark.group(1)] = body[mark.end() : end].strip()

    missing = {"system", "user"} - sections.keys()
    if missing:
        raise PromptError(f"{path} is missing section(s): {sorted(missing)}")
    if "{context}" not in sections["user"] or "{question}" not in sections["user"]:
        raise PromptError(f"{path} user section must contain {{context}} and {{question}}")

    return Prompt(
        prompt_id=prompt_id,
        version=version,
        system=sections["system"],
        user_template=sections["user"],
        metadata=metadata,
    )
