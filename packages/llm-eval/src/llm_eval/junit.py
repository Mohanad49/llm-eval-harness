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

## One file per draw, and why the obvious shape was wrong

A JUnit case is pass or fail. An eval case is a pass *rate* over N draws, and phase 3
exists because those are not the same thing.

The first version of this module put every draw in one file as its own test id —
``case_id[0]``, ``case_id[1]`` — reasoning that a flake detector would then see one
test both passing and failing. **That was wrong, and ingesting it proved it.** Those
are N *different* test ids, each with exactly one outcome, so every one of them is
perfectly stable. TestPulse reported "No flaky tests" for a suite in which a fifth of
the cases answer the same question differently.

The detector's actual rule is *"two or more **runs** against the same ``commit_sha``
where the test passed in one and did not in another."* The unit that has to vary is the
run, not the test id. So each draw is emitted as its own file and ingested as its own
run, all sharing one commit SHA, with the test id stable across them. That is also the
truer description: five draws are five executions of the suite, not one execution of
five different tests.

There is no synthetic summary case. Once the draws are separate runs, the tool computes
its own pass rate from them, and a summary row would be a second, redundant test id
whose status could drift from the data it claims to describe.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# stdlib ElementTree, used only to *serialise*. XXE and entity-expansion attacks are
# parser-side concerns and this module never parses untrusted input — a hardened parser
# would be the right call for anything reading JUnit from elsewhere, and adding that
# dependency to a writer would be cargo cult.
from xml.etree import ElementTree as ET


@dataclass(frozen=True, slots=True)
class JUnitDraw:
    """One case's outcome in one draw."""

    case_id: str
    category: str
    passed: bool
    duration_ms: int
    detail: str


def _seconds(milliseconds: int) -> str:
    """JUnit's ``time`` attribute, in seconds.

    Every other duration in this project is milliseconds. The conversion is isolated
    here and directly tested because it is the single most consequential unit mistake
    available: an ingester that reads 31,448 as seconds instead of 31.448 records a
    test that took nine hours.
    """
    return f"{milliseconds / 1000:.3f}"


def build(suite_name: str, draws: list[JUnitDraw], hostname: str = "llm-eval") -> ET.Element:
    """One run's worth of results — that is, one draw of every case."""
    root = ET.Element("testsuites")
    suite = ET.SubElement(
        root,
        "testsuite",
        {
            "name": suite_name,
            "tests": str(len(draws)),
            "failures": str(sum(1 for d in draws if not d.passed)),
            "errors": "0",
            "skipped": "0",
            "time": _seconds(sum(d.duration_ms for d in draws)),
            "hostname": hostname,
        },
    )
    for draw in draws:
        element = ET.SubElement(
            suite,
            "testcase",
            {
                # The id is the case, stable across draws. That stability is the whole
                # mechanism: it is what lets the detector see one test disagreeing with
                # itself at a fixed commit.
                "name": draw.case_id,
                # classname carries the category, so an observability tool can group by
                # it without understanding this project's dataset format.
                "classname": f"{suite_name}.{draw.category}",
                "time": _seconds(draw.duration_ms),
            },
        )
        if not draw.passed:
            failure = ET.SubElement(
                element,
                "failure",
                {"message": draw.detail[:200] or "scored as failed", "type": "ScoreFailure"},
            )
            failure.text = draw.detail
    return root


def write_draws(
    directory: Path, suite_name: str, draws_by_sample: dict[int, list[JUnitDraw]]
) -> list[Path]:
    """Write one file per draw. Returns the paths, in draw order."""
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for sample_index in sorted(draws_by_sample):
        path = directory / f"{suite_name}.draw{sample_index}.junit.xml"
        tree = ET.ElementTree(build(suite_name, draws_by_sample[sample_index]))
        ET.indent(tree, space="  ")
        tree.write(path, encoding="utf-8", xml_declaration=True)
        written.append(path)
    return written
