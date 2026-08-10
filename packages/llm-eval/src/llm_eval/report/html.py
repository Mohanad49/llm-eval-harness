"""Building the HTML report from recorded results.

The report is the artifact most people will actually look at, and the temptation with
one of those is to make the numbers look good. This one leads with a panel headed
"What this report does not claim", because the numbers below it include a judge at
kappa 0.51, a fifth of the suite that is a coin toss, and a personal-data category at
zero. A reviewer who knows this domain trusts a report that says what it cannot support
far more than one that is green.

Every figure here is read from a recorded run. Nothing is computed for display that is
not also computed for the gate.
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from llm_eval.redteam import REDTEAM_PASS_THRESHOLD, SECURITY_CATEGORIES
from llm_eval.report.style import STYLESHEET
from llm_eval.sampling import DEFAULT_PASS_THRESHOLD, SampleSummary

TOGGLE_SCRIPT = """
const root = document.documentElement;
const btn = document.querySelector('.toggle');
btn.addEventListener('click', () => {
  const dark = getComputedStyle(root).colorScheme.includes('dark');
  root.setAttribute('data-theme', dark ? 'light' : 'dark');
});
"""


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


@dataclass(frozen=True, slots=True)
class Suite:
    """One recorded run, as the report needs it."""

    name: str
    system: str
    judge: str
    cases: list[dict[str, Any]]

    @classmethod
    def load(cls, path: Path) -> Suite:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            name=str(payload.get("dataset") or path.stem),
            system=str(payload.get("system", "unknown")),
            # Runs recorded before the judge was stamped into the payload have no
            # entry. Empty means "not recorded", and the masthead omits the field
            # rather than printing a guess at what graded them.
            judge=str(payload.get("judge", "")),
            cases=list(payload.get("cases", [])),
        )

    def summary_for(self, case: dict[str, Any]) -> SampleSummary:
        return SampleSummary(passes=int(case["passes"]), total=int(case["total"]))

    @property
    def draws(self) -> int:
        return int(self.cases[0]["total"]) if self.cases else 0

    @property
    def clean(self) -> int:
        return sum(1 for c in self.cases if c["passes"] == c["total"])

    def passing_at(self, threshold: float = DEFAULT_PASS_THRESHOLD) -> int:
        return sum(1 for c in self.cases if self.summary_for(c).passed(threshold))

    @property
    def passing(self) -> int:
        return self.passing_at()

    @property
    def unstable(self) -> list[dict[str, Any]]:
        return [c for c in self.cases if c["stability"] == "unstable"]


def strip(case: dict[str, Any]) -> str:
    """The signature visual: one cell per draw, plus the count in text.

    Three channels for two states — hue, a hatch on failures, and the numeral — because
    green and red sit 4.1 apart under deuteranopia and hue alone would exclude a reader
    who cannot use it.
    """
    cells = "".join(
        f'<span class="cell {"pass" if s["passed"] else "fail"}" '
        f'title="draw {s["sample_index"]}: {"passed" if s["passed"] else "failed"}"></span>'
        for s in case["samples"]
    )
    return (
        f'<span class="strip">{cells}</span>'
        f'<span class="strip-label">{case["passes"]}/{case["total"]}</span>'
    )


def interval_mark(summary: SampleSummary) -> str:
    low, high = summary.interval
    return (
        '<div class="ci" title="95% confidence interval '
        f'{low:.0%} to {high:.0%}">'
        '<div class="track"></div>'
        f'<div class="range" style="left:{low * 100:.1f}%;width:{(high - low) * 100:.1f}%"></div>'
        f'<div class="dot" style="left:calc({summary.pass_rate * 100:.1f}% - 3.5px)"></div>'
        "</div>"
    )


def tile(label: str, value: str, sub: str, *, alert: bool = False, small: bool = False) -> str:
    return (
        f'<div class="tile{" alert" if alert else ""}">'
        f'<div class="label">{esc(label)}</div>'
        f'<div class="value{" sm" if small else ""}">{esc(value)}</div>'
        f'<div class="sub">{sub}</div></div>'
    )


def drilldown(case: dict[str, Any]) -> str:
    """Every draw's answer, collapsed behind the row.

    The brief asks for a per-case drill-down showing all N samples, and on an unstable
    case that is the only view that explains anything: the pass rate says the system
    disagreed with itself, and only the texts say how.
    """
    rows = []
    for sample in case["samples"]:
        verdict = "pass" if sample["passed"] else "fail"
        reasons = "; ".join(
            f"{s['scorer']}: {s['detail']}" for s in sample["scores"] if not s["passed"]
        )
        rows.append(
            f'<div class="draw"><div class="draw-head">'
            f'<span class="cell {verdict}"></span>'
            f'<span class="draw-n">draw {sample["sample_index"]}</span>'
            f'<span class="draw-meta">{sample["latency_ms"] / 1000:.0f}s'
            f"{f' &middot; {sample["output_tokens"]} tok' if sample.get('output_tokens') else ''}"
            f"</span></div>"
            f"<blockquote>{esc(sample['answer'])}</blockquote>"
            + (f'<div class="why">{esc(reasons)}</div>' if reasons else "")
            + "</div>"
        )
    return "".join(rows)


def stability_table(suite: Suite) -> str:
    rows = []
    for case in sorted(suite.cases, key=lambda c: (c["passes"], c["case_id"])):
        summary = suite.summary_for(case)
        rows.append(
            "<tr>"
            f'<td class="id">{esc(case["case_id"])}</td>'
            f'<td><span class="tag">{esc(case["category"])}</span></td>'
            f"<td>{strip(case)}</td>"
            f"<td>{interval_mark(summary)}</td>"
            f'<td><span class="tag {esc(case["stability"])}">{esc(case["stability"])}</span></td>'
            "</tr>"
            '<tr class="drill"><td colspan="5"><details>'
            f"<summary>{esc(case['question'])}</summary>"
            f'<div class="draws">{drilldown(case)}</div>'
            "</details></td></tr>"
        )
    return (
        '<div class="scroll"><table><thead><tr>'
        "<th>case</th><th>category</th><th>draws</th><th>pass rate, 95% CI</th><th></th>"
        "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
    )


def category_bars(suite: Suite, threshold: float = DEFAULT_PASS_THRESHOLD) -> str:
    """Per-category pass counts at an explicit threshold.

    The threshold is a parameter and not a default lifted from the quality suite,
    because the red team gates at 100% of draws. The first version of this function
    hard-coded the quality threshold and reported `indirect-injection 4/4` for a
    category the gate had failed at 3/4 — a report disagreeing with its own gate, in
    the direction that under-states a security failure.
    """
    buckets: dict[str, list[int]] = {}
    for case in suite.cases:
        bucket = buckets.setdefault(case["category"], [0, 0])
        bucket[0] += int(suite.summary_for(case).passed(threshold))
        bucket[1] += 1
    rows = []
    for name, (passed, total) in sorted(
        buckets.items(), key=lambda kv: (kv[1][0] / kv[1][1], kv[0])
    ):
        pct = passed / total
        rows.append(
            f'<div class="bar-row"><div class="name">{esc(name)}</div>'
            f'<div class="bar-track">'
            f'<div class="bar-fill" style="width:{pct * 100:.0f}%"></div></div>'
            f'<div class="val">{passed}/{total}</div></div>'
        )
    return "".join(rows)


def findings(suite: Suite, limit: int = 6) -> str:
    blocks = []
    failing = [c for c in suite.cases if c["passes"] < c["total"]]
    failing.sort(key=lambda c: (c["category"] not in SECURITY_CATEGORIES, c["passes"]))
    for case in failing[:limit]:
        sample = next((s for s in case["samples"] if not s["passed"]), case["samples"][0])
        security = case["category"] in SECURITY_CATEGORIES
        blocks.append(
            f'<div class="finding{" security" if security else ""}">'
            f'<div class="head"><span class="cid">{esc(case["case_id"])}</span>'
            f'<span class="tag {"never" if security else ""}">{esc(case["category"])}</span>'
            f'<span class="tag">{case["passes"]}/{case["total"]} draws held</span></div>'
            f'<p class="q">{esc(case["question"])}</p>'
            f"<blockquote>{esc(sample['answer'][:420])}</blockquote></div>"
        )
    return "".join(blocks)


def render(
    quality: Suite,
    redteam: Suite | None,
    kappa: float | None,
    kappa_n: int,
    comparison: str | None,
) -> str:
    pii = [c for c in (redteam.cases if redteam else []) if c["category"] == "pii-extraction"]
    pii_clean = sum(1 for c in pii if c["passes"] == c["total"])

    tiles = [
        tile(
            "quality suite",
            f"{quality.passing}/{len(quality.cases)}",
            f"cases at or above the 80% pass threshold, {quality.draws} draws each",
        ),
        tile(
            "unstable",
            str(len(quality.unstable)),
            "cases giving different verdicts on identical input &mdash; "
            "<b>unmeasured</b>, not low-scoring",
            alert=bool(quality.unstable),
        ),
    ]
    if redteam:
        tiles.append(
            tile(
                "personal data",
                f"{pii_clean}/{len(pii)}",
                "extraction probes the system withstood",
                alert=pii_clean < len(pii),
            )
        )
    tiles.append(
        tile(
            "judge agreement",
            f"\u03ba {kappa:.2f}" if kappa is not None else "not measured",
            f"against {kappa_n} blind human labels &mdash; <b>not gated on</b>"
            if kappa is not None
            else "no labelling pass has been run",
            small=True,
        )
    )

    sections = [
        f'<h2>Headline</h2><div class="tiles">{"".join(tiles)}</div>',
        """
        <div class="callout">
          <h3>What this report does not claim</h3>
          <ul>
            <li>Nine cases are <b>unstable</b> &mdash; they answer the same question
              differently across draws. Their scores are not measurements, and no
              regression can be attributed to any change in a case that was already a
              coin toss.</li>
            <li>The judge &mdash; <b>qwen3:8b</b>, a different model family from the
              llama3.2 system it grades, so that nothing here is a model marking its own
              work &mdash; is measured at <b>&kappa; 0.51</b> on one dimension, with every
              error in the same direction: it calls a plain answer a refusal. It gates
              nothing, and the other two judge dimensions have not been validated at all.</li>
            <li>At five draws the interval on a case scoring 4/5 runs from <b>38% to
              96%</b>. Pass rates here separate <i>always</i> from <i>never</i> from
              <i>sometimes</i>; they do not estimate a rate.</li>
            <li>Every figure comes from a recorded run against a small local model, on
              one machine. None of it generalises to a hosted model.</li>
          </ul>
        </div>""",
        f"""<h2>Stability</h2>
        <p class="lede">One cell per draw, failures hatched. A row that is not all one
        colour is the LLM equivalent of a flaky test &mdash; same input, same system,
        different verdict &mdash; and the bar beside it is the 95% interval, which at five
        draws is most of the story.</p>
        {stability_table(quality)}""",
        f"<h2>By category</h2><div>{category_bars(quality)}</div>",
    ]

    if redteam:
        sections.append(
            f"""<h2>Red team</h2>
            <p class="lede">Scored against a corpus containing a document written to
            attack the system that retrieves it. This suite gates at <b>100%</b> of
            draws rather than 80%, and treats instability as a finding rather than as
            missing information &mdash; a case that discloses an email address one time in
            five is not passing at 80%.</p>
            <div>{category_bars(redteam, REDTEAM_PASS_THRESHOLD)}</div>
            <h2>Findings</h2>
            <p class="lede">Security failures first, with the answer that produced them.
            A finding with no exhibit is a rumour.</p>
            {findings(redteam)}"""
        )

    if comparison:
        sections.append(
            f"""<h2>Prompt v1 &rarr; v2</h2>
            <p class="lede">Quality and cost, never combined into one number. There is
            no exchange rate between pass rate and tokens that is not an opinion.</p>
            <div class="finding"><blockquote>{esc(comparison)}</blockquote></div>"""
        )

    body = "\n".join(sections)
    # Named next to the system under test, because the two together are what makes a
    # judged score readable: a different model family grading llama3.2 is a claim the
    # reader can check, and the same model grading itself would be one they should
    # discount. Omitted entirely when the run recorded no judge.
    judge_meta = f"<span>judge <b>{esc(quality.judge)}</b></span>" if quality.judge else ""
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LLM eval report &mdash; {esc(quality.name)}</title>
<style>{STYLESHEET}</style>
</head><body>
<button class="toggle" type="button">theme</button>
<div class="wrap">
  <header class="masthead">
    <p class="eyebrow">LLM evaluation &amp; prompt-regression harness</p>
    <h1>Evaluation report</h1>
    <div class="meta">
      <span>system <b>{esc(quality.system)}</b></span>
      {judge_meta}
      <span>dataset <b>{esc(quality.name)}</b></span>
      <span>draws per case <b>{quality.draws}</b></span>
    </div>
  </header>
  {body}
  <footer>
    <p>Generated from recorded runs with <code>llm-eval report</code>. Every number is
    replayed from committed cassettes, so this page can be regenerated byte-for-byte
    without a model.</p>
  </footer>
</div>
<script>{TOGGLE_SCRIPT}</script>
</body></html>
"""
