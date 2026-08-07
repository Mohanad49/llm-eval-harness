"""The committed baseline, and what a suite is allowed to fail on.

A baseline is a file of per-case pass rates checked into the repository, so that a
change in behaviour shows up in a pull request diff as a changed number next to a case
id, rather than as a graph somebody has to remember to look at.

Three rules make it worth having, and each exists because of a way this goes wrong.

**The gate is on the aggregate, not on individual cases.** A suite that fails when any
one case drops will fail constantly, because some cases are unstable and will drop by
chance. Teams respond by re-running until green, which is how a gate becomes a
formality. The aggregate over 45 cases moves far less than any one of them.

**Unstable cases are excluded from the gate and reported separately.** A case that was
never reliable cannot regress; whatever it does this run, it was doing before. Counting
it as a regression means the gate fires on noise, and a gate that fires on noise is
one that gets bypassed.

**The baseline is never written by the same command that checks it.** Refreshing has to
be a deliberate act with its own diff, because a tool that quietly updates the numbers
it is measuring against will report success forever.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from llm_eval.sampling import Movement, SampleSummary, classify_movement

# How far the aggregate may move before the gate fires, as an absolute difference in
# pass rate. Five points on a 45-case suite is about two cases changing state — beneath
# that the aggregate wanders on its own, above it something happened.
DEFAULT_TOLERANCE = 0.05


class BaselineError(RuntimeError):
    """A baseline file is missing or malformed."""


@dataclass(frozen=True, slots=True)
class CaseMovement:
    case_id: str
    baseline: SampleSummary
    current: SampleSummary
    movement: Movement

    def describe(self) -> str:
        return (
            f"{self.case_id:<32} {self.baseline.passes}/{self.baseline.total} -> "
            f"{self.current.passes}/{self.current.total}  {self.movement.value}"
        )


@dataclass(frozen=True, slots=True)
class Comparison:
    """What changed between a baseline and a run, and whether that fails the suite."""

    movements: list[CaseMovement]
    baseline_rate: float
    current_rate: float
    tolerance: float
    missing: list[str]
    added: list[str]

    @property
    def delta(self) -> float:
        return self.current_rate - self.baseline_rate

    @property
    def regressions(self) -> list[CaseMovement]:
        return [m for m in self.movements if m.movement is Movement.REGRESSED]

    @property
    def unstable(self) -> list[CaseMovement]:
        return [m for m in self.movements if m.movement is Movement.NOT_ATTRIBUTABLE]

    @property
    def gate_passed(self) -> bool:
        """The aggregate has not fallen further than the tolerance allows.

        An improvement never fails the gate, which sounds obvious and is worth saying:
        a two-sided check would fail a suite for getting better, and someone would then
        widen the tolerance until neither direction fired.

        Cases present in one side and not the other do not fail it either. Adding a
        case to the dataset is a deliberate act with its own review; failing the build
        for it would mean every dataset change arrives red.
        """
        return self.delta >= -self.tolerance

    def report(self) -> str:
        lines = [
            f"aggregate {self.baseline_rate:.1%} -> {self.current_rate:.1%} "
            f"({self.delta:+.1%}, tolerance {self.tolerance:.0%})",
            f"{'PASS' if self.gate_passed else 'FAIL'}: "
            f"{len(self.regressions)} regression(s), "
            f"{len(self.unstable)} case(s) too unstable to attribute",
        ]
        lines += [f"  regressed  {m.describe()}" for m in self.regressions]
        lines += [f"  unstable   {m.describe()}" for m in self.unstable]
        if self.missing:
            lines.append(f"  in baseline, absent from this run: {', '.join(self.missing)}")
        if self.added:
            lines.append(f"  new since the baseline: {', '.join(self.added)}")
        return "\n".join(lines)


def load_baseline(path: Path) -> dict[str, SampleSummary]:
    if not path.is_file():
        raise BaselineError(
            f"no baseline at {path}. Record one with `llm-eval baseline --write` once "
            f"you are satisfied the current numbers are worth comparing against."
        )
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    cases = payload.get("cases", {})
    if not isinstance(cases, dict):
        raise BaselineError(f"{path} has no `cases` object")
    return {
        str(case_id): SampleSummary(passes=int(entry["passes"]), total=int(entry["total"]))
        for case_id, entry in cases.items()
    }


def save_baseline(
    path: Path, system: str, dataset: str, summaries: dict[str, SampleSummary]
) -> None:
    """Write a baseline. Deliberately its own command — see the module docstring."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        # Recorded so a comparison across a changed system or dataset can be refused
        # rather than silently performed against numbers that meant something else.
        "system": system,
        "dataset": dataset,
        "cases": {
            case_id: {"passes": s.passes, "total": s.total}
            for case_id, s in sorted(summaries.items())
        },
    }
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def compare(
    baseline: dict[str, SampleSummary],
    current: dict[str, SampleSummary],
    tolerance: float = DEFAULT_TOLERANCE,
) -> Comparison:
    shared = sorted(baseline.keys() & current.keys())
    movements = [
        CaseMovement(
            case_id=case_id,
            baseline=baseline[case_id],
            current=current[case_id],
            movement=classify_movement(baseline[case_id], current[case_id]),
        )
        for case_id in shared
    ]

    def aggregate(summaries: dict[str, SampleSummary]) -> float:
        # Mean of per-case pass rates, not total passes over total draws. The two differ
        # when cases have different sample counts, and the mean is the one that gives
        # every case equal weight — otherwise a case sampled twice as often counts twice
        # as much toward a number that is supposed to describe the suite.
        chosen = [summaries[c] for c in shared]
        return sum(s.pass_rate for s in chosen) / len(chosen) if chosen else 0.0

    return Comparison(
        movements=movements,
        baseline_rate=aggregate(baseline),
        current_rate=aggregate(current),
        tolerance=tolerance,
        missing=sorted(baseline.keys() - current.keys()),
        added=sorted(current.keys() - baseline.keys()),
    )
