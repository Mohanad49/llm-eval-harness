"""Emitting JUnit XML, so eval results can be ingested by a test-observability tool.

Written against the parser that will actually read it — TestPulse's `junit.py`, whose
docstring is worth quoting: JUnit XML "was never standardised — there is no
specification, only a family of dialects that agree on the element names and disagree
on nearly every attribute." So this emitter targets the intersection those dialects
honour, and the four things that parser depends on are pinned by tests here:

* the root element is ``<testsuites>``
* every ``<testcase>`` carries a ``name``
* ``time`` is **seconds as a float**, not milliseconds — the parser multiplies by 1000,
  so getting this wrong is a silent 1000x error that reads as a performance regression
  rather than as a bug
* status is structural: a passing test is one with no ``failure``, ``error`` or
  ``skipped`` child, so absence means success and a truncated file would read as all
  green

## The part that needed a decision

A JUnit case is pass or fail. An eval case is a pass *rate* over N draws, and phase 3
exists because those are not the same thing. Flattening 3/5 to "failed" throws away
the finding that the case is unstable; flattening it to "passed" is worse.

So each eval case becomes **one testcase per draw** — `case_id[2]` for the third draw —
plus a synthetic `case_id` summary case that fails only if the case's pass rate misses
its threshold. A flake detector fed the per-draw cases sees exactly what it is built to
find: the same test id passing and failing within a single run. That is what TestPulse's
same-commit disagreement strategy looks for, and it is the honest shape of the data
rather than a compression of it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# stdlib ElementTree, used only to *serialise*. XXE and entity-expansion attacks are
# parser-side concerns and this module never parses untrusted input — a hardened parser
# would be the right call for anything reading JUnit from elsewhere, and adding that
# dependency to a writer would be cargo cult.
from xml.etree import ElementTree as ET

from llm_eval.sampling import SampleSummary


@dataclass(frozen=True, slots=True)
class JUnitDraw:
    """One draw of one case."""

    case_id: str
    sample_index: int
    category: str
    passed: bool
    duration_ms: int
    detail: str


@dataclass(frozen=True, slots=True)
class JUnitCase:
    case_id: str
    category: str
    summary: SampleSummary
    draws: list[JUnitDraw]


def _seconds(milliseconds: int) -> str:
    """JUnit's ``time`` attribute, in seconds.

    Every other duration in this project is milliseconds. The conversion is isolated
    here and directly tested because it is the single most consequential unit mistake
    available: an ingester that reads 31,448 as seconds instead of 31.448 records a
    test that took nine hours.
    """
    return f"{milliseconds / 1000:.3f}"


def build(suite_name: str, cases: list[JUnitCase], hostname: str = "llm-eval") -> ET.Element:
    root = ET.Element("testsuites")
    total_ms = sum(d.duration_ms for c in cases for d in c.draws)
    failures = sum(1 for c in cases for d in c.draws if not d.passed)
    failures += sum(1 for c in cases if not c.summary.passed())

    suite = ET.SubElement(
        root,
        "testsuite",
        {
            "name": suite_name,
            "tests": str(sum(len(c.draws) + 1 for c in cases)),
            "failures": str(failures),
            "errors": "0",
            "skipped": "0",
            "time": _seconds(total_ms),
            "hostname": hostname,
        },
    )

    for case in cases:
        for draw in case.draws:
            # classname carries the category, so an observability tool can group by it
            # without needing to understand this project's dataset format.
            element = ET.SubElement(
                suite,
                "testcase",
                {
                    "name": f"{draw.case_id}[{draw.sample_index}]",
                    "classname": f"{suite_name}.{draw.category}",
                    "time": _seconds(draw.duration_ms),
                },
            )
            if not draw.passed:
                failure = ET.SubElement(
                    element, "failure", {"message": draw.detail[:200], "type": "ScoreFailure"}
                )
                failure.text = draw.detail

        summary = ET.SubElement(
            suite,
            "testcase",
            {
                "name": case.case_id,
                "classname": f"{suite_name}.{case.category}",
                "time": _seconds(sum(d.duration_ms for d in case.draws)),
            },
        )
        if not case.summary.passed():
            low, high = case.summary.interval
            message = (
                f"{case.summary.passes}/{case.summary.total} draws passed "
                f"({case.summary.pass_rate:.0%}, 95% CI {low:.0%}-{high:.0%}), "
                f"{case.summary.stability.value}"
            )
            node = ET.SubElement(
                summary, "failure", {"message": message, "type": "PassRateBelowThreshold"}
            )
            node.text = message

    return root


def write(path: Path, suite_name: str, cases: list[JUnitCase]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tree = ET.ElementTree(build(suite_name, cases))
    ET.indent(tree, space="  ")
    tree.write(path, encoding="utf-8", xml_declaration=True)
