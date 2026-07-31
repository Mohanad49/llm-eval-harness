"""Measuring how well the judge agrees with a human.

Raw agreement is the number everyone reports and it is close to useless on its own.
If 90% of the items in a validation set deserve a pass, a judge that says "pass" to
everything scores 90% agreement while containing no information at all. Cohen's kappa
exists to strip that out: it asks how much better than chance the agreement is, given
how often each rater uses each label, and returns 0 for the always-pass judge no
matter how high its raw agreement looked.

Everything here is reported with a confidence interval, because a validation set of
sixty items produces an estimate with a wide one. "Agreement 85%" invites a reader to
treat 85 as a fact; "85% (95% CI 74-92)" tells them what the number can actually
support. Reporting a bare point estimate off sixty items is the most common way an
unvalidated judge gets waved through as a validated one.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# 95% two-sided normal quantile. Fixed rather than configurable: a confidence level
# chosen after seeing the data is not a confidence level.
Z_95 = 1.959963984540054


@dataclass(frozen=True, slots=True)
class ConfusionMatrix:
    """Judge against human, on a binary pass/fail label."""

    both_pass: int
    both_fail: int
    judge_pass_human_fail: int
    judge_fail_human_pass: int

    @property
    def total(self) -> int:
        return (
            self.both_pass
            + self.both_fail
            + self.judge_pass_human_fail
            + self.judge_fail_human_pass
        )

    @property
    def agreed(self) -> int:
        return self.both_pass + self.both_fail


@dataclass(frozen=True, slots=True)
class Agreement:
    matrix: ConfusionMatrix
    raw_agreement: float
    agreement_ci: tuple[float, float]
    cohens_kappa: float | None
    # How often each rater said "pass". Reported because they are what makes kappa
    # differ from raw agreement, and a reader who cannot see them cannot tell whether
    # a low kappa means a bad judge or a lopsided validation set.
    judge_pass_rate: float
    human_pass_rate: float

    def summary(self) -> str:
        low, high = self.agreement_ci
        kappa = "undefined" if self.cohens_kappa is None else f"{self.cohens_kappa:.2f}"
        return (
            f"n={self.matrix.total}  "
            f"agreement={self.raw_agreement:.0%} (95% CI {low:.0%}-{high:.0%})  "
            f"kappa={kappa}  "
            f"judge says pass {self.judge_pass_rate:.0%}, human {self.human_pass_rate:.0%}"
        )


def wilson_interval(successes: int, total: int, z: float = Z_95) -> tuple[float, float]:
    """A confidence interval for a proportion, by Wilson's method.

    Wilson rather than the textbook normal approximation, which misbehaves exactly
    where a judge-validation set lives: small samples and proportions near 0 or 1. At
    58 agreements out of 60 the normal approximation produces an upper bound above
    100%, which is not a number anyone should put in a report.
    """
    if total == 0:
        return (0.0, 0.0)
    p = successes / total
    denominator = 1 + z**2 / total
    centre = (p + z**2 / (2 * total)) / denominator
    half = (z / denominator) * math.sqrt(p * (1 - p) / total + z**2 / (4 * total**2))
    return (max(0.0, centre - half), min(1.0, centre + half))


def cohens_kappa(matrix: ConfusionMatrix) -> float | None:
    """Chance-corrected agreement. ``None`` when it is undefined.

    Undefined happens when both raters used exactly one label for everything: expected
    agreement is then 1, the denominator is 0, and there is no answer rather than a
    perfect one. Returning 1.0 there — which a naive implementation does by accident
    when the numerator is also 0 — would report flawless agreement for a judge that
    has demonstrated nothing.
    """
    n = matrix.total
    if n == 0:
        return None

    observed = matrix.agreed / n
    judge_pass = (matrix.both_pass + matrix.judge_pass_human_fail) / n
    human_pass = (matrix.both_pass + matrix.judge_fail_human_pass) / n
    expected = judge_pass * human_pass + (1 - judge_pass) * (1 - human_pass)

    if math.isclose(expected, 1.0):
        return None
    return (observed - expected) / (1 - expected)


def measure(pairs: list[tuple[bool, bool]]) -> Agreement:
    """Compare ``(judge_passed, human_passed)`` pairs."""
    matrix = ConfusionMatrix(
        both_pass=sum(1 for j, h in pairs if j and h),
        both_fail=sum(1 for j, h in pairs if not j and not h),
        judge_pass_human_fail=sum(1 for j, h in pairs if j and not h),
        judge_fail_human_pass=sum(1 for j, h in pairs if not j and h),
    )
    total = matrix.total or 1
    return Agreement(
        matrix=matrix,
        raw_agreement=matrix.agreed / total,
        agreement_ci=wilson_interval(matrix.agreed, matrix.total),
        cohens_kappa=cohens_kappa(matrix),
        judge_pass_rate=(matrix.both_pass + matrix.judge_pass_human_fail) / total,
        human_pass_rate=(matrix.both_pass + matrix.judge_fail_human_pass) / total,
    )
