"""Tests for N-sampling statistics.

The tests that matter are the ones about what the harness refuses to claim.
"""

from __future__ import annotations

import pytest
from llm_eval.sampling import (
    DEFAULT_PASS_THRESHOLD,
    Movement,
    Stability,
    classify_movement,
    summarise,
)


def draws(passes: int, total: int = 5) -> object:
    return summarise([True] * passes + [False] * (total - passes))


class TestStability:
    @pytest.mark.parametrize(
        "passes,expected",
        [
            (5, Stability.ALWAYS),
            (0, Stability.NEVER),
            (1, Stability.UNSTABLE),
            (3, Stability.UNSTABLE),
            (4, Stability.UNSTABLE),
        ],
    )
    def test_five_draws_sort_a_case_into_three_states(
        self, passes: int, expected: Stability
    ) -> None:
        """The one thing N=5 can do that N=1 cannot: spot the flip."""
        assert draws(passes).stability is expected  # type: ignore[attr-defined]

    def test_a_single_draw_can_never_report_instability(self) -> None:
        """Which is the whole argument for sampling.

        One draw of an unstable case looks exactly like one draw of a stable one. The
        suite reports a clean pass or a clean failure either way, and the fact that the
        answer was a coin toss is not in the output anywhere.
        """
        assert summarise([True]).stability is Stability.ALWAYS
        assert summarise([False]).stability is Stability.NEVER


class TestPassRate:
    def test_the_threshold_tolerates_one_unlucky_draw_and_not_two(self) -> None:
        assert draws(5).passed()  # type: ignore[attr-defined]
        assert draws(4).passed()  # type: ignore[attr-defined]
        assert not draws(3).passed()  # type: ignore[attr-defined]
        assert DEFAULT_PASS_THRESHOLD == 0.8

    def test_the_interval_is_wide_enough_to_be_worth_printing(self) -> None:
        """The honest reading of "80% at N=5".

        Four passes out of five is compatible with a true rate around a third and with
        one near certainty. Any report that prints 80% without this interval invites a
        comparison the data cannot support.
        """
        low, high = draws(4).interval  # type: ignore[attr-defined]

        assert (low, high) == pytest.approx((0.376, 0.964), abs=0.001)
        assert high - low > 0.5

    def test_a_perfect_run_still_does_not_promise_certainty(self) -> None:
        """Five passes out of five is compatible with failing four times in ten."""
        low, _ = draws(5).interval  # type: ignore[attr-defined]

        assert low == pytest.approx(0.566, abs=0.001)


class TestMovement:
    def test_stable_to_stable_is_a_real_change(self) -> None:
        assert classify_movement(draws(5), draws(0)) is Movement.REGRESSED
        assert classify_movement(draws(0), draws(5)) is Movement.IMPROVED
        assert classify_movement(draws(5), draws(5)) is Movement.UNCHANGED

    @pytest.mark.parametrize("baseline,current", [(3, 2), (5, 4), (2, 4), (1, 0)])
    def test_a_change_involving_an_unstable_case_is_not_attributable(
        self, baseline: int, current: int
    ) -> None:
        """The check that stops a dashboard crying wolf.

        A case with a true rate near a half produces anything from 0/5 to 5/5 on any
        run. Calling the difference a regression generates an alert roughly every other
        run, nobody ever finds a cause, and eventually the gate stops being read.
        """
        assert classify_movement(draws(baseline), draws(current)) is Movement.NOT_ATTRIBUTABLE

    def test_the_distinction_the_brief_asks_for(self) -> None:
        """ "The model got worse" versus "the model was never reliable here"."""
        got_worse = classify_movement(draws(5), draws(0))
        never_reliable = classify_movement(draws(3), draws(1))

        assert got_worse is Movement.REGRESSED
        assert never_reliable is Movement.NOT_ATTRIBUTABLE

    def test_an_empty_run_claims_nothing(self) -> None:
        assert classify_movement(summarise([]), draws(5)) is Movement.NOT_ATTRIBUTABLE
