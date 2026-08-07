"""Drawing a case more than once, and what can honestly be said about the result.

A single sample is not a measurement. This repository has the receipt: the same case,
against the same model, prompt and corpus, passed one morning and failed the same
afternoon — and the failing answer was the better of the two. Any suite that runs each
case once reports a number that is partly a coin toss, and nothing about the number
looks like a coin toss.

## Why N=5, honestly

The usual justification is "a balance of cost against confidence", which sounds like
statistics and is not. Here is what N=5 actually buys.

A case drawn five times gives a pass rate on a five-point scale. The Wilson intervals
at that sample size, computed rather than asserted:

    0/5 -> [0.00, 0.43]      3/5 -> [0.23, 0.88]
    1/5 -> [0.04, 0.62]      4/5 -> [0.38, 0.96]
    2/5 -> [0.12, 0.77]      5/5 -> [0.57, 1.00]

So a case scoring 4 out of 5 has a true rate somewhere between "fails three times in
five" and "essentially always works", and even a clean 5/5 is compatible with a case
that fails four times in ten. **N=5 cannot estimate a rate.** Anyone reporting "this
case passes 80% of the time" off five draws is reporting noise with a decimal point on
it.

What N=5 *can* do is separate three states that matter operationally and that N=1
cannot tell apart at all:

- **never** (0/5) — broken, fix it
- **always** (5/5) — working, as far as five draws can say
- **sometimes** (anything else) — unstable, and no single run of this case means
  anything

That third category is the whole point, and it is the LLM equivalent of a flaky test:
same input, same system, different verdict. Detecting instability needs far fewer
samples than estimating its rate, which is why the default is five rather than fifty.

Raising N buys precision on the rate, slowly: the interval on 80% narrows from 0.59
wide at N=5 to 0.34 wide at N=20, for four times the compute. On this hardware that is
roughly eighteen seconds per extra draw per case — about seventy minutes for N=5 over
45 cases, and four and a half hours for N=20 — to arrive at an interval still too wide
to gate on. The honest move is to detect instability cheaply and treat unstable cases
as unmeasured, rather than to buy a more precise estimate of how unmeasured they are.

## Why a regression cannot be read off an unstable case

If a case was 5/5 and is now 0/5, something changed. If it was 3/5 and is now 2/5,
nothing has been shown — a case with a true rate near a half produces anything from
0/5 to 5/5 on any given run, so the "movement" is the sampling noise doing what it
does. :func:`classify_movement` refuses to call that a regression, which is the
difference between "the model got worse" and "the model was never reliable here".
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from llm_eval.agreement import wilson_interval

# Five draws. See the module docstring: this is a stability detector, not a rate
# estimator, and it is sized for the former.
DEFAULT_SAMPLES = 5

# A case passes if it passed in at least this fraction of its draws. Not 1.0: requiring
# every draw to pass makes the suite's verdict track its flakiest component, and one
# unlucky sample would turn a working case red. Not 0.5 either, which would call a case
# that fails half the time a pass.
DEFAULT_PASS_THRESHOLD = 0.8


class Stability(StrEnum):
    """What five draws can say about a case on their own."""

    ALWAYS = "always"
    NEVER = "never"
    UNSTABLE = "unstable"


class Movement(StrEnum):
    """What a comparison against a baseline can say."""

    UNCHANGED = "unchanged"
    IMPROVED = "improved"
    REGRESSED = "regressed"
    # Either side was unstable, so the difference is not attributable to a change in
    # the system. Deliberately not called "unknown": something *is* known, namely that
    # this case cannot support a regression claim until it is stabilised.
    NOT_ATTRIBUTABLE = "not_attributable"


@dataclass(frozen=True, slots=True)
class SampleSummary:
    """The distribution of one case's draws."""

    passes: int
    total: int

    @property
    def pass_rate(self) -> float:
        return self.passes / self.total if self.total else 0.0

    @property
    def interval(self) -> tuple[float, float]:
        """A Wilson interval on the pass rate.

        Reported everywhere the pass rate is, because at N=5 the interval is most of
        the story. A bare "80%" invites a reader to compare it with another 80%; the
        interval says that at this sample size the two are indistinguishable from each
        other and from a good deal else.
        """
        return wilson_interval(self.passes, self.total)

    @property
    def stability(self) -> Stability:
        if self.total == 0:
            return Stability.UNSTABLE
        if self.passes == self.total:
            return Stability.ALWAYS
        if self.passes == 0:
            return Stability.NEVER
        return Stability.UNSTABLE

    @property
    def stable(self) -> bool:
        return self.stability is not Stability.UNSTABLE

    def passed(self, threshold: float = DEFAULT_PASS_THRESHOLD) -> bool:
        return self.pass_rate >= threshold

    def describe(self) -> str:
        low, high = self.interval
        return (
            f"{self.passes}/{self.total} ({self.pass_rate:.0%}, "
            f"95% CI {low:.0%}-{high:.0%}) {self.stability.value}"
        )


def summarise(outcomes: list[bool]) -> SampleSummary:
    return SampleSummary(passes=sum(outcomes), total=len(outcomes))


def classify_movement(baseline: SampleSummary, current: SampleSummary) -> Movement:
    """Compare a case against its baseline, refusing to over-claim.

    A difference is only called a regression or an improvement when **both** sides were
    stable. If either was unstable, the case was producing different verdicts for the
    same input before anything changed, and attributing the difference to a change in
    the system is reading a signal off noise.

    This is the check that separates "the model got worse" from "the model was never
    reliable here", and it is the one a dashboard usually gets wrong: an unstable case
    generates a regression alert on roughly half of all runs, the alerts are
    investigated, nothing is found, and eventually the whole gate stops being read.
    """
    if not baseline.stable or not current.stable:
        return Movement.NOT_ATTRIBUTABLE
    if baseline.pass_rate == current.pass_rate:
        return Movement.UNCHANGED
    return Movement.IMPROVED if current.pass_rate > baseline.pass_rate else Movement.REGRESSED
