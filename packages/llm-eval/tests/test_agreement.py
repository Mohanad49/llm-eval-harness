"""Tests for the agreement statistics.

The first test is the one that justifies the module existing at all.
"""

from __future__ import annotations

import pytest
from llm_eval.agreement import ConfusionMatrix, cohens_kappa, measure, wilson_interval


def test_a_judge_that_always_passes_scores_zero_kappa() -> None:
    """Why raw agreement alone is not evidence of anything.

    Fifty-four of sixty items deserve a pass. A judge that says "pass" to everything,
    including the six that should fail, agrees with the human 90% of the time and has
    learned nothing. Kappa reports that as zero.
    """
    pairs = [(True, True)] * 54 + [(True, False)] * 6

    result = measure(pairs)

    assert result.raw_agreement == pytest.approx(0.90)
    assert result.cohens_kappa == pytest.approx(0.0, abs=1e-9)


def test_perfect_agreement_on_a_mixed_set() -> None:
    result = measure([(True, True)] * 30 + [(False, False)] * 30)

    assert result.raw_agreement == 1.0
    assert result.cohens_kappa == pytest.approx(1.0)


def test_kappa_is_undefined_when_both_raters_used_one_label() -> None:
    """Not 1.0.

    Expected agreement is 1, so the denominator is 0. A naive implementation returns
    1.0 here by accident and reports flawless agreement for a judge that has
    demonstrated nothing.
    """
    assert (
        cohens_kappa(
            ConfusionMatrix(
                both_pass=60, both_fail=0, judge_pass_human_fail=0, judge_fail_human_pass=0
            )
        )
        is None
    )


def test_kappa_is_negative_when_the_judge_is_worse_than_chance() -> None:
    result = measure([(True, False)] * 15 + [(False, True)] * 15)

    assert result.cohens_kappa is not None
    assert result.cohens_kappa < 0


def test_the_interval_stays_inside_zero_and_one() -> None:
    """Where the textbook normal approximation produces a bound above 100%."""
    low, high = wilson_interval(58, 60)

    assert 0.0 <= low <= high <= 1.0
    assert high < 1.0


def test_a_small_sample_produces_a_wide_interval() -> None:
    """The reason every figure is reported with one.

    The same 90% from ten items and from a thousand are not the same claim, and a
    bare point estimate hides which one you have.
    """
    small_low, small_high = wilson_interval(9, 10)
    large_low, large_high = wilson_interval(900, 1000)

    assert (small_high - small_low) > 3 * (large_high - large_low)


def test_pass_rates_are_reported_so_a_low_kappa_can_be_diagnosed() -> None:
    """A low kappa can mean a bad judge or a lopsided set. The rates tell you which."""
    result = measure([(True, True)] * 54 + [(True, False)] * 6)

    assert result.judge_pass_rate == 1.0
    assert result.human_pass_rate == pytest.approx(0.9)
    assert "judge says pass 100%, human 90%" in result.summary()


def test_empty_input_does_not_claim_agreement() -> None:
    result = measure([])

    assert result.matrix.total == 0
    assert result.cohens_kappa is None
