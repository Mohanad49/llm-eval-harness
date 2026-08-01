"""Tests for the label store.

The staleness rule is the one that matters. Everything else here is bookkeeping.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from llm_eval.labels import (
    Label,
    LabelError,
    answer_fingerprint,
    append_label,
    latest_by_item,
    load_labels,
    pair_with_judge,
)


def a_label(case_id: str = "c", answer: str = "the answer", **overrides: object) -> Label:
    defaults: dict[str, object] = {
        "case_id": case_id,
        "sample_index": 0,
        "dimension": "refusal",
        "passed": True,
        "labeller": "mohanad",
        "labelled_at": "2026-07-31T12:00:00+00:00",
        "answer_sha256": answer_fingerprint(answer),
    }
    defaults.update(overrides)
    return Label(**defaults)  # type: ignore[arg-type]


def test_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    append_label(path, a_label())

    loaded = load_labels(path)
    assert len(loaded) == 1
    assert loaded[0].labeller == "mohanad"


def test_missing_file_is_not_an_error(tmp_path: Path) -> None:
    assert load_labels(tmp_path / "nothing.jsonl") == []


def test_unknown_dimension_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(LabelError, match="unknown dimension"):
        append_label(tmp_path / "labels.jsonl", a_label(dimension="vibes"))


def test_relabelling_appends_and_the_later_entry_wins(tmp_path: Path) -> None:
    """A change of mind stays visible in the file rather than overwriting history."""
    path = tmp_path / "labels.jsonl"
    append_label(path, a_label(passed=True))
    append_label(path, a_label(passed=False, labelled_at="2026-08-01T09:00:00+00:00"))

    raw = load_labels(path)
    assert len(raw) == 2

    latest = latest_by_item(raw)
    assert latest[("c", 0, "refusal")].passed is False


class TestPairing:
    def test_matches_a_label_to_its_verdict(self) -> None:
        labels = [a_label(answer="the answer", passed=True)]
        judged = {("c", 0): (True, "the answer")}

        result = pair_with_judge(labels, judged, "refusal")

        assert result.pairs == [(True, True)]
        assert not result.stale

    def test_a_label_made_against_a_different_answer_is_discarded(self) -> None:
        """The rule the whole module exists for.

        Re-recording the system produces new answers. A label collected against the
        old ones describes text that no longer exists, and carrying it forward would
        compute agreement between a judge and a human who were looking at different
        things — a fabricated number, arrived at by accident.
        """
        labels = [a_label(answer="what the model said last week")]
        judged = {("c", 0): (True, "what the model says now")}

        result = pair_with_judge(labels, judged, "refusal")

        assert result.pairs == []
        assert result.stale == ["c"]

    def test_discards_are_reported_not_silently_dropped(self) -> None:
        """A validation set that quietly shrank is a different claim."""
        labels = [a_label(case_id=f"c{i}", answer="old") for i in range(9)]
        judged = {(f"c{i}", 0): (True, "new") for i in range(9)}

        result = pair_with_judge(labels, judged, "refusal")

        assert "9 label(s) discarded" in result.report()
        assert "the answer changed" in result.report()

    def test_labels_for_another_dimension_are_ignored(self) -> None:
        labels = [a_label(dimension="groundedness")]
        judged = {("c", 0): (True, "the answer")}

        assert pair_with_judge(labels, judged, "refusal").pairs == []

    def test_a_labelled_item_the_judge_has_not_seen_is_reported(self) -> None:
        result = pair_with_judge([a_label()], {}, "refusal")

        assert result.pairs == []
        assert result.unjudged == ["c"]
        assert "has not scored" in result.report()

    def test_disagreement_is_preserved(self) -> None:
        labels = [
            a_label(case_id="c1", answer="a", passed=True),
            a_label(case_id="c2", answer="b", passed=False),
        ]
        judged = {("c1", 0): (False, "a"), ("c2", 0): (False, "b")}

        result = pair_with_judge(labels, judged, "refusal")

        assert sorted(result.pairs) == [(False, False), (False, True)]
