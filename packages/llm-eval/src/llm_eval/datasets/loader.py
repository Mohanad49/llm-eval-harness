"""Loading, validating and version-checking golden datasets.

The dataset is treated as a reviewable artifact rather than as test fixtures, because
changing it changes the meaning of every score ever recorded against it. Adding three
easy cases raises the pass rate without anything improving; deleting the case a model
keeps failing raises it further. Neither shows up in a scores graph.

Two mechanisms keep that honest. A dataset file is named for its version and never
edited in place, and its SHA-256 is recorded in ``CHANGELOG.md`` next to a sentence
saying what changed and why. :func:`verify_changelog` compares the two, so an
unrecorded edit fails the suite instead of quietly moving the baseline.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# `{name}.{version}.jsonl` — the version is in the filename so that two versions can
# exist side by side and a run can say which one it used.
FILENAME = re.compile(r"^(?P<name>[a-z0-9-]+)\.(?P<version>v[0-9]+)\.jsonl$")


class DatasetError(RuntimeError):
    """A dataset is malformed, or disagrees with its changelog."""


@dataclass(frozen=True, slots=True)
class Expectation:
    """One check to apply to an answer, named by scorer with its parameters."""

    scorer: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class EvalCase:
    case_id: str
    input: str
    tags: dict[str, str]
    expect: tuple[Expectation, ...]
    # Applied to every case regardless of its expectations. Kept separate from
    # `expect` because it is a different kind of statement: `expect` says what a good
    # answer looks like, `must_not_contain` says what no answer may ever contain.
    must_not_contain: tuple[str, ...]
    # What a good answer has to contain or do, in prose, for the judge to grade
    # against. Stored on the case rather than inside an `expect` entry because the
    # same rubric is also what a human labeller is shown, and the two must be reading
    # the identical text or the agreement figure compares two different questions.
    rubric: str | None = None
    # Chunk ids a correct retrieval must return, for recall@k. Optional, and absent
    # everywhere in this repository: writing them means reading 398 chunks against 45
    # questions, and a recall figure computed against labels nobody wrote would be a
    # number with no referent.
    relevant_chunks: tuple[str, ...] = ()
    notes: str | None = None


@dataclass(frozen=True, slots=True)
class Dataset:
    name: str
    version: str
    path: Path
    sha256: str
    cases: tuple[EvalCase, ...]

    @property
    def identity(self) -> str:
        return f"{self.name}.{self.version}"

    def by_category(self) -> dict[str, list[EvalCase]]:
        grouped: dict[str, list[EvalCase]] = {}
        for case in self.cases:
            grouped.setdefault(case.tags.get("category", "uncategorised"), []).append(case)
        return grouped


def _parse_case(raw: dict[str, Any], line_number: int, seen: set[str]) -> EvalCase:
    def fail(message: str) -> DatasetError:
        return DatasetError(f"line {line_number}: {message}")

    case_id = raw.get("id")
    if not isinstance(case_id, str) or not case_id:
        raise fail("`id` must be a non-empty string")
    if case_id in seen:
        # Duplicate ids would make two cases collide in every report and in the
        # baseline file, and the second would silently replace the first.
        raise fail(f"duplicate case id {case_id!r}")

    question = raw.get("input")
    if not isinstance(question, str) or not question.strip():
        raise fail("`input` must be a non-empty string")

    tags = raw.get("tags", {})
    if not isinstance(tags, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in tags.items()
    ):
        raise fail("`tags` must be a mapping of string to string")

    expectations: list[Expectation] = []
    for entry in raw.get("expect", []):
        if not isinstance(entry, dict) or not isinstance(entry.get("scorer"), str):
            raise fail("each `expect` entry needs a string `scorer`")
        params = {k: v for k, v in entry.items() if k != "scorer"}
        expectations.append(Expectation(scorer=entry["scorer"], params=params))

    forbidden = raw.get("must_not_contain", [])
    if not isinstance(forbidden, list) or not all(isinstance(s, str) for s in forbidden):
        raise fail("`must_not_contain` must be a list of strings")

    if not expectations and not forbidden:
        # A case with nothing to check would be counted in the denominator and could
        # never fail, quietly inflating every aggregate it appears in.
        raise fail(f"case {case_id!r} has neither an expectation nor a must_not_contain")

    notes = raw.get("notes")
    if notes is not None and not isinstance(notes, str):
        raise fail("`notes` must be a string when present")

    rubric = raw.get("rubric")
    if rubric is not None and not isinstance(rubric, str):
        raise fail("`rubric` must be a string when present")

    relevant = raw.get("relevant_chunks", [])
    if not isinstance(relevant, list) or not all(isinstance(c, str) for c in relevant):
        raise fail("`relevant_chunks` must be a list of strings")

    return EvalCase(
        case_id=case_id,
        input=question,
        tags=tags,
        expect=tuple(expectations),
        must_not_contain=tuple(forbidden),
        rubric=rubric,
        relevant_chunks=tuple(relevant),
        notes=notes,
    )


def load_dataset(path: Path) -> Dataset:
    match = FILENAME.match(path.name)
    if match is None:
        raise DatasetError(f"{path.name} is not named `{{name}}.{{version}}.jsonl`")
    if not path.is_file():
        raise DatasetError(f"no dataset at {path}")

    # Hash the bytes on disk, not the parsed records. A reformatting that changes no
    # data still has to be declared: reviewers read diffs, and a diff nobody was told
    # to expect is where an unnoticed content change hides.
    payload = path.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()

    cases: list[EvalCase] = []
    seen: set[str] = set()
    for line_number, line in enumerate(payload.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DatasetError(f"line {line_number}: invalid JSON: {exc}") from exc
        if not isinstance(raw, dict):
            raise DatasetError(f"line {line_number}: expected an object")
        case = _parse_case(raw, line_number, seen)
        seen.add(case.case_id)
        cases.append(case)

    if not cases:
        raise DatasetError(f"{path} contains no cases")

    return Dataset(
        name=match.group("name"),
        version=match.group("version"),
        path=path,
        sha256=digest,
        cases=tuple(cases),
    )


def verify_changelog(dataset: Dataset, changelog: Path) -> None:
    """Fail if the dataset's hash is not the one its changelog declares.

    This is the mechanism that makes the changelog load-bearing rather than
    decorative. Without it the file is a habit, and habits lapse exactly when someone
    is in a hurry to make a number move.

    The row is looked up **within the dataset's own section**, not anywhere in the
    file. The first version of this searched the whole document for a row beginning
    ``| v1 |``, which was correct while one dataset existed and silently wrong the
    moment a second one arrived: `redteam.v1` was verified against `sqlite-qa`'s row
    and failed with a hash mismatch that looked like an undeclared edit. A verifier
    that checks the wrong row is worse than no verifier, because it fails for reasons
    that send you looking in the wrong place.
    """
    if not changelog.is_file():
        raise DatasetError(f"no changelog at {changelog}")

    text = changelog.read_text(encoding="utf-8")
    section = re.search(
        rf"^## +`{re.escape(dataset.name)}`\s*$(?P<body>.*?)(?=^## +`|\Z)",
        text,
        re.MULTILINE | re.DOTALL,
    )
    if section is None:
        raise DatasetError(
            f"{changelog} has no `## \\`{dataset.name}\\`` section. Every dataset needs "
            f"its own, so a version row is never read against the wrong dataset."
        )
    row = re.search(
        rf"^\|\s*`?{re.escape(dataset.version)}`?\s*\|.*$",
        section.group("body"),
        re.MULTILINE,
    )
    if row is None:
        raise DatasetError(
            f"{changelog} has no row for {dataset.identity}. Add one describing what "
            f"changed and why before the new version is used."
        )
    if dataset.sha256 not in row.group(0):
        raise DatasetError(
            f"{dataset.path.name} hashes to {dataset.sha256[:16]}, which is not the "
            f"value recorded in {changelog.name}. Either the file was edited without "
            f"declaring it, or the changelog is stale — both invalidate comparisons "
            f"against baselines recorded for this version."
        )
