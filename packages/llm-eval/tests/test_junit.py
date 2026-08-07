"""Tests for the JUnit emitter.

Written against the parser that will read it. Every assertion here corresponds to
something TestPulse's `junit.py` depends on, and the unit test is the one that matters
most: it is the only mistake in this file that produces a plausible number rather than
an error.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET

from llm_eval.junit import JUnitCase, JUnitDraw, build, write
from llm_eval.sampling import SampleSummary


def draws(case_id: str, outcomes: list[bool], duration_ms: int = 1500) -> list[JUnitDraw]:
    return [
        JUnitDraw(
            case_id=case_id,
            sample_index=i,
            category="limits",
            passed=ok,
            duration_ms=duration_ms,
            detail="" if ok else "regex did not match",
        )
        for i, ok in enumerate(outcomes)
    ]


def case(case_id: str, outcomes: list[bool]) -> JUnitCase:
    return JUnitCase(
        case_id=case_id,
        category="limits",
        summary=SampleSummary(sum(outcomes), len(outcomes)),
        draws=draws(case_id, outcomes),
    )


class TestParserContract:
    def test_the_root_is_testsuites(self) -> None:
        assert build("s", [case("a", [True])]).tag == "testsuites"

    def test_every_testcase_has_a_name(self) -> None:
        """The parser raises without one, naming the suite but not the case."""
        root = build("s", [case("a", [True, False])])

        for element in root.iter("testcase"):
            assert element.get("name")

    def test_time_is_seconds_not_milliseconds(self) -> None:
        """The one mistake here that yields a plausible number instead of an error.

        The parser multiplies `time` by 1000. Emitting milliseconds turns a 1.5-second
        draw into a 25-minute one, which reads as a performance regression rather than
        as a unit bug, and nothing about the resulting chart looks wrong.
        """
        root = build("s", [case("a", [True])])
        testcase = next(root.iter("testcase"))

        assert testcase.get("time") == "1.500"

    def test_a_passing_case_has_no_status_child(self) -> None:
        """Status is structural: absence means success."""
        root = build("s", [case("a", [True, True])])
        passing = [t for t in root.iter("testcase") if t.get("name") == "a[0]"]

        assert list(passing[0]) == []

    def test_a_failing_draw_carries_a_failure_element(self) -> None:
        root = build("s", [case("a", [True, False])])
        failing = next(t for t in root.iter("testcase") if t.get("name") == "a[1]")

        assert failing.find("failure") is not None
        assert failing.find("failure").get("message")  # type: ignore[union-attr]


class TestShape:
    def test_one_testcase_per_draw_plus_a_summary(self) -> None:
        """The shape that lets a flake detector do its job.

        A JUnit case is pass or fail and an eval case is a pass rate; flattening 3/5
        to either verdict throws the finding away. Emitting each draw separately hands
        a same-commit flake detector exactly what it looks for — one test id both
        passing and failing inside a single run.
        """
        root = build("s", [case("a", [True, False, True])])
        names = [t.get("name") for t in root.iter("testcase")]

        assert names == ["a[0]", "a[1]", "a[2]", "a"]

    def test_the_summary_fails_only_below_the_threshold(self) -> None:
        below = build("s", [case("a", [True, True, True, False, False])])
        above = build("s", [case("a", [True, True, True, True, False])])

        def failure(root: ET.Element) -> ET.Element | None:
            # `is not None`, never a truthiness test: an ElementTree element with no
            # children is falsy, so `assert element.find(...)` fails on an element that
            # is present and empty — which is exactly the shape of a <failure> whose
            # message lives in an attribute.
            return next(t for t in root.iter("testcase") if t.get("name") == "a").find("failure")

        assert failure(below) is not None
        assert failure(above) is None

    def test_the_summary_message_carries_the_interval(self) -> None:
        """So an ingesting tool shows why, not only that."""
        root = build("s", [case("a", [True, False, False, False, False])])
        message = (
            next(t for t in root.iter("testcase") if t.get("name") == "a")
            .find("failure")
            .get("message")
        )  # type: ignore[union-attr]

        assert "1/5" in str(message)
        assert "95% CI" in str(message)
        assert "unstable" in str(message)

    def test_the_category_travels_in_classname(self) -> None:
        """So a tool can group by it without understanding this project's dataset."""
        root = build("suite", [case("a", [True])])

        assert next(root.iter("testcase")).get("classname") == "suite.limits"

    def test_written_file_parses(self, tmp_path: Path) -> None:
        path = tmp_path / "junit.xml"
        write(path, "suite", [case("a", [True, False])])

        assert ET.parse(path).getroot().tag == "testsuites"
