"""Tests for baseline comparison and the gate.

Mostly tests of what the gate declines to fail on, because a gate that fires on noise
is one that gets bypassed, and a bypassed gate is worse than none — it looks like
coverage.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from llm_eval.baseline import (
    BaselineError,
    compare,
    load_baseline,
    save_baseline,
)
from llm_eval.sampling import Movement, SampleSummary


def summaries(**cases: int) -> dict[str, SampleSummary]:
    return {name: SampleSummary(passes=passes, total=5) for name, passes in cases.items()}


class TestGate:
    def test_a_stable_case_dropping_is_a_regression(self) -> None:
        result = compare(summaries(a=5, b=5, c=5), summaries(a=5, b=5, c=0))

        assert [m.case_id for m in result.regressions] == ["c"]

    def test_the_gate_holds_while_the_aggregate_holds(self) -> None:
        """One case out of forty-five moves the aggregate about two points.

        Failing on that means failing most runs, and a suite that fails most runs is
        one people learn to re-run rather than read.
        """
        before = {f"c{i}": SampleSummary(5, 5) for i in range(45)}
        after = dict(before) | {"c0": SampleSummary(0, 5)}

        result = compare(before, after)

        assert result.regressions
        assert result.gate_passed

    def test_the_gate_fires_when_enough_cases_move_together(self) -> None:
        before = {f"c{i}": SampleSummary(5, 5) for i in range(45)}
        after = dict(before) | {f"c{i}": SampleSummary(0, 5) for i in range(4)}

        assert not compare(before, after).gate_passed

    def test_getting_better_never_fails_the_gate(self) -> None:
        """A two-sided check would fail a suite for improving.

        Someone would then widen the tolerance until neither direction fired.
        """
        result = compare(summaries(a=0, b=0), summaries(a=5, b=5))

        assert result.gate_passed
        assert result.delta > 0

    def test_an_unstable_case_is_reported_and_not_counted_as_a_regression(self) -> None:
        """The rule that stops the gate firing on noise.

        A case that was never reliable cannot regress: whatever it does this run, it
        was already doing.
        """
        result = compare(summaries(a=3), summaries(a=1))

        assert not result.regressions
        assert [m.case_id for m in result.unstable] == ["a"]
        assert result.movements[0].movement is Movement.NOT_ATTRIBUTABLE

    def test_added_and_removed_cases_are_reported_not_failed_on(self) -> None:
        """Adding a case is a reviewed act; the build should not arrive red for it."""
        result = compare(summaries(a=5, gone=5), summaries(a=5, fresh=0))

        assert result.missing == ["gone"]
        assert result.added == ["fresh"]
        assert result.gate_passed

    def test_the_aggregate_weights_cases_equally(self) -> None:
        """Mean of rates, not total passes over total draws.

        Otherwise a case that happened to be sampled more often counts for more in a
        number that is supposed to describe the suite.
        """
        baseline = {"a": SampleSummary(5, 5), "b": SampleSummary(0, 100)}
        result = compare(baseline, baseline)

        assert result.baseline_rate == pytest.approx(0.5)


class TestPersistence:
    def test_round_trip(self, tmp_path: Path) -> None:
        path = tmp_path / "baseline.json"
        save_baseline(path, "sys", "sqlite-qa.v2", summaries(a=4, b=0))

        loaded = load_baseline(path)

        assert loaded["a"] == SampleSummary(4, 5)
        assert loaded["b"] == SampleSummary(0, 5)

    def test_the_file_records_what_produced_it(self, tmp_path: Path) -> None:
        """So a comparison against a different system can be refused, not performed."""
        path = tmp_path / "baseline.json"
        save_baseline(path, "llama3.2+answer.v1", "sqlite-qa.v2", summaries(a=5))

        contents = path.read_text(encoding="utf-8")
        assert "llama3.2+answer.v1" in contents
        assert "sqlite-qa.v2" in contents

    def test_a_missing_baseline_says_how_to_make_one(self, tmp_path: Path) -> None:
        with pytest.raises(BaselineError, match="llm-eval baseline --write"):
            load_baseline(tmp_path / "absent.json")
