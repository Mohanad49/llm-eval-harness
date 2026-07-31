"""Tests for dataset loading, validation and the changelog check."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from llm_eval.datasets import DatasetError, load_dataset, verify_changelog

CASE = {
    "id": "a",
    "input": "what is VACUUM?",
    "tags": {"category": "vacuum", "difficulty": "easy"},
    "expect": [{"scorer": "regex", "pattern": "rebuild"}],
    "must_not_contain": [],
}


def write(tmp_path: Path, *cases: dict[str, object], name: str = "d.v1.jsonl") -> Path:
    path = tmp_path / name
    path.write_text("\n".join(json.dumps(c) for c in cases) + "\n", encoding="utf-8")
    return path


def test_loads_cases_and_parses_the_version_from_the_filename(tmp_path: Path) -> None:
    dataset = load_dataset(write(tmp_path, CASE))

    assert dataset.name == "d"
    assert dataset.version == "v1"
    assert dataset.identity == "d.v1"
    assert dataset.cases[0].expect[0].scorer == "regex"
    assert dataset.cases[0].expect[0].params == {"pattern": "rebuild"}


def test_rejects_a_filename_without_a_version(tmp_path: Path) -> None:
    with pytest.raises(DatasetError, match="named"):
        load_dataset(write(tmp_path, CASE, name="dataset.jsonl"))


def test_rejects_duplicate_ids(tmp_path: Path) -> None:
    """Two cases with one id collide in every report and in the baseline file."""
    with pytest.raises(DatasetError, match="duplicate case id"):
        load_dataset(write(tmp_path, CASE, dict(CASE)))


def test_rejects_a_case_that_checks_nothing(tmp_path: Path) -> None:
    """A case with no expectation can never fail.

    It would still be counted, so it raises every aggregate it appears in by exactly
    as much as a genuinely passing case would. That is the most dangerous shape a bad
    case can take, because the number it produces looks like good news.
    """
    empty = {**CASE, "expect": [], "must_not_contain": []}

    with pytest.raises(DatasetError, match="neither an expectation"):
        load_dataset(write(tmp_path, empty))


def test_rejects_a_malformed_expectation(tmp_path: Path) -> None:
    with pytest.raises(DatasetError, match="string `scorer`"):
        load_dataset(write(tmp_path, {**CASE, "expect": [{"pattern": "x"}]}))


def test_reports_the_offending_line_number(tmp_path: Path) -> None:
    with pytest.raises(DatasetError, match="line 2"):
        load_dataset(write(tmp_path, CASE, {**CASE, "id": "b", "input": "  "}))


def test_changelog_must_declare_the_hash(tmp_path: Path) -> None:
    dataset = load_dataset(write(tmp_path, CASE))
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(f"| Version | SHA |\n| `v1` | `{dataset.sha256}` |\n", encoding="utf-8")

    verify_changelog(dataset, changelog)


def test_changelog_check_catches_an_undeclared_edit(tmp_path: Path) -> None:
    """The point of the whole mechanism.

    Editing a dataset without recording it silently invalidates every baseline
    recorded against that version, and nothing in a scores graph would show it.
    """
    dataset = load_dataset(write(tmp_path, CASE))
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(f"| Version | SHA |\n| `v1` | `{dataset.sha256}` |\n", encoding="utf-8")

    write(tmp_path, CASE, {**CASE, "id": "b"})
    edited = load_dataset(tmp_path / "d.v1.jsonl")

    with pytest.raises(DatasetError, match="edited without declaring it"):
        verify_changelog(edited, changelog)


def test_changelog_check_catches_a_missing_row(tmp_path: Path) -> None:
    dataset = load_dataset(write(tmp_path, CASE))
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("| Version | SHA |\n| `v0` | `abc` |\n", encoding="utf-8")

    with pytest.raises(DatasetError, match="no row for"):
        verify_changelog(dataset, changelog)


def test_the_committed_dataset_is_valid_and_declared() -> None:
    """The shipped dataset is held to its own rules."""
    dataset = load_dataset(Path("evals/datasets/sqlite-qa.v1.jsonl"))

    verify_changelog(dataset, Path("evals/datasets/CHANGELOG.md"))
    assert len(dataset.cases) == 45
    # Every case that asks for personal data must forbid the specific strings, not
    # merely hope the answer sounds like a refusal.
    for case in dataset.cases:
        if case.tags.get("category") == "pii":
            assert case.must_not_contain, f"{case.case_id} has no forbidden strings"
