"""Tests for the JUnit emitter.

Written against the parser that will read it. Every assertion here corresponds to
something TestPulse's `junit.py` depends on, and two of them exist because the first
version of this module got the shape wrong in a way no unit test would have caught —
only ingesting the output did.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET

from llm_eval.junit import JUnitDraw, build, write_draws


def draws(*outcomes: bool, case_id: str = "a", duration_ms: int = 1500) -> list[JUnitDraw]:
    return [
        JUnitDraw(
            case_id=case_id,
            category="limits",
            passed=ok,
            duration_ms=duration_ms,
            detail="" if ok else "regex did not match",
        )
        for ok in outcomes
    ]


class TestParserContract:
    def test_the_root_is_testsuites(self) -> None:
        assert build("s", draws(True)).tag == "testsuites"

    def test_every_testcase_has_a_name(self) -> None:
        """The parser raises without one, naming the suite but not the case."""
        for element in build("s", draws(True, False)).iter("testcase"):
            assert element.get("name")

    def test_time_is_seconds_not_milliseconds(self) -> None:
        """The one mistake here that yields a plausible number instead of an error.

        The parser multiplies `time` by 1000. Emitting milliseconds turns a 1.5-second
        draw into a 25-minute one, which reads as a performance regression rather than
        as a unit bug, and nothing about the resulting chart looks wrong.
        """
        assert next(build("s", draws(True)).iter("testcase")).get("time") == "1.500"

    def test_a_passing_case_has_no_status_child(self) -> None:
        """Status is structural: absence means success."""
        assert list(next(build("s", draws(True)).iter("testcase"))) == []

    def test_a_failing_case_carries_a_failure_element(self) -> None:
        failing = next(build("s", draws(False)).iter("testcase"))

        assert failing.find("failure") is not None
        assert failing.find("failure").get("message")  # type: ignore[union-attr]

    def test_a_failure_with_no_detail_still_has_a_message(self) -> None:
        """An empty `message` attribute is legal XML and useless in a dashboard."""
        bare = [JUnitDraw("a", "limits", passed=False, duration_ms=1, detail="")]

        assert (
            next(build("s", bare).iter("testcase"))
            .find("failure")
            .get(  # type: ignore[union-attr]
                "message"
            )
        )

    def test_the_category_travels_in_classname(self) -> None:
        """So a tool can group by it without understanding this project's dataset."""
        assert next(build("suite", draws(True)).iter("testcase")).get("classname") == (
            "suite.limits"
        )


class TestShape:
    def test_the_test_id_is_stable_across_draws(self) -> None:
        """The mechanism the whole file exists for.

        A flake detector looks for one test id disagreeing with itself at a fixed
        commit. The first version of this module emitted `a[0]`, `a[1]` — N distinct
        ids, each with exactly one outcome, every one of them perfectly stable. Ingested
        into TestPulse it reported "No flaky tests" for a suite where a fifth of the
        cases answer the same question differently. Suffixing the id destroys the only
        signal the tool is looking for.
        """
        names = {t.get("name") for t in build("s", draws(True, False, True)).iter("testcase")}

        assert names == {"a"}

    def test_one_file_per_draw(self, tmp_path: Path) -> None:
        """Each draw is a run, not a test. Five draws are five executions."""
        written = write_draws(
            tmp_path,
            "sqlite-qa.v1",
            {0: draws(True), 1: draws(False), 2: draws(True)},
        )

        assert [p.name for p in written] == [
            "sqlite-qa.v1.draw0.junit.xml",
            "sqlite-qa.v1.draw1.junit.xml",
            "sqlite-qa.v1.draw2.junit.xml",
        ]

    def test_each_file_records_that_draw_s_outcome(self, tmp_path: Path) -> None:
        write_draws(tmp_path, "s", {0: draws(True), 1: draws(False)})

        def failed(name: str) -> bool:
            root = ET.parse(tmp_path / name).getroot()
            return next(root.iter("testcase")).find("failure") is not None

        assert not failed("s.draw0.junit.xml")
        assert failed("s.draw1.junit.xml")

    def test_a_suite_counts_only_its_own_draw(self, tmp_path: Path) -> None:
        root = build("s", draws(True, False, False, case_id="a"))
        suite = next(root.iter("testsuite"))

        assert suite.get("tests") == "3"
        assert suite.get("failures") == "2"

    def test_files_are_written_in_draw_order(self, tmp_path: Path) -> None:
        written = write_draws(tmp_path, "s", {2: draws(True), 0: draws(True), 1: draws(True)})

        assert [p.name for p in written] == [
            "s.draw0.junit.xml",
            "s.draw1.junit.xml",
            "s.draw2.junit.xml",
        ]
