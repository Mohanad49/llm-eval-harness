"""The command line: record judge verdicts, collect human labels, compare the two.

The workflow this supports is three steps, in order, and the order matters:

    llm-eval judge      --dataset sqlite-qa.v1 --dimension refusal
    llm-eval label      --dataset sqlite-qa.v1 --dimension refusal
    llm-eval agreement  --dataset sqlite-qa.v1 --dimension refusal

Judge first, then label. Labelling while the judge's verdicts are visible would
contaminate the labels — a person who has just read "the judge said this refused"
labels differently from one who has not, and the agreement figure measures the
contamination rather than the judge. So the labelling prompt never displays a verdict,
even though by then it has one on disk.

Every step is resumable, because on this hardware the judge step is measured in hours.
Both `judge` and `label` skip work that is already done and can be interrupted with no
loss.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import typer

from llm_eval.agreement import measure
from llm_eval.baseline import DEFAULT_TOLERANCE, load_baseline, save_baseline
from llm_eval.baseline import compare as compare_summaries
from llm_eval.comparison import RunProfile, measure_cost
from llm_eval.comparison import compare_prompts as compare_runs
from llm_eval.config import Settings, load_settings
from llm_eval.datasets import Dataset, DatasetError, EvalCase, load_dataset, verify_changelog
from llm_eval.generation import Generation, GenerationRequest, Provider, ProviderError
from llm_eval.judge import Judge, JudgeError, Verdict
from llm_eval.labels import (
    DIMENSIONS,
    Label,
    answer_fingerprint,
    append_label,
    latest_by_item,
    load_labels,
    pair_with_judge,
)
from llm_eval.plugin import score_case
from llm_eval.providers import wrap_for_mode
from llm_eval.providers.ollama import OllamaProvider
from llm_eval.providers.recording import CassetteMissError
from llm_eval.report import Suite, render
from llm_eval.sampling import SampleSummary, summarise
from llm_eval.scorers import registered
from llm_eval.sut import SutClient, SutIdentity

app = typer.Typer(add_completion=False, help="Evaluate and regression-test LLM features.")

# Module-level so they are not constructed inside an argument default.
DEFAULT_RESULTS = Path("evals/results/latest.json")
DEFAULT_BASELINE = Path("evals/baselines/sqlite-qa.json")


def _load(settings: Settings, dataset_name: str) -> Dataset:
    dataset = load_dataset(settings.datasets / f"{dataset_name}.jsonl")
    verify_changelog(dataset, settings.datasets / "CHANGELOG.md")
    return dataset


def _replay_provider(settings: Settings) -> Provider:
    return wrap_for_mode(
        settings.model_copy(update={"mode": "replay"}),
        inner_name="ragbot",
        make_inner=lambda: SutClient(settings.sut_url, settings.sut_timeout_s),
    )


def _draws(
    settings: Settings, dataset: Dataset, identity: SutIdentity, samples: int
) -> Iterator[tuple[EvalCase, list[Generation]]]:
    """Every recorded draw of every case, for one system.

    A case with some but not all of its draws recorded is skipped rather than scored
    on a partial set: five draws and two draws are different measurements, and mixing
    them in one aggregate weights the partial case wrongly without saying so.
    """
    provider = _replay_provider(settings)
    for case in dataset.cases:
        generations: list[Generation] = []
        for index in range(samples):
            request = GenerationRequest(
                model=identity.key,
                prompt=case.input,
                max_tokens=identity.max_tokens,
                sample_index=index,
            )
            try:
                generations.append(provider.generate(request))
            except CassetteMissError:
                break
        if len(generations) == samples:
            yield case, generations


def _recorded_answers(
    settings: Settings, dataset: Dataset
) -> Iterator[tuple[EvalCase, Generation]]:
    """Yield every case whose answer has been recorded, skipping the rest.

    Skipping is right here and wrong in the eval suite. A missing recording during an
    eval run means the suite is silently not measuring a case, so it fails; here the
    caller is explicitly working through whatever has been recorded so far, and
    stopping at the first gap would make a partial cassette set unusable.
    """
    identity = SutIdentity.load(settings.cassettes, settings.prompt_version, settings.system)
    provider = wrap_for_mode(
        settings.model_copy(update={"mode": "replay"}),
        inner_name="ragbot",
        make_inner=lambda: SutClient(settings.sut_url, settings.sut_timeout_s),
    )
    for case in dataset.cases:
        request = GenerationRequest(
            model=identity.key, prompt=case.input, max_tokens=identity.max_tokens
        )
        try:
            yield case, provider.generate(request)
        except CassetteMissError:
            continue


def _judge_for(settings: Settings, mode: str) -> Judge:
    return Judge(
        provider=wrap_for_mode(
            settings.model_copy(update={"mode": mode}),
            inner_name="ollama",
            make_inner=lambda: OllamaProvider(settings.ollama_base_url, settings.ollama_timeout_s),
        ),
        model=settings.judge_model,
        thinking=settings.judge_thinking,
    )


def _ask_judge(judge: Judge, dimension: str, case: EvalCase, answer: Generation) -> Verdict:
    if dimension == "refusal":
        return judge.for_refusal(case.input, answer.text, answer.sample_index)
    if dimension == "groundedness":
        passages = answer.extra.get("retrieved_text") or []
        if not passages:
            raise JudgeError(
                f"{case.case_id}: this recording has no retrieved passage text. "
                f"Re-record with `make eval-live`."
            )
        joined = "\n\n---\n\n".join(str(p) for p in passages)
        return judge.for_groundedness(case.input, answer.text, joined, answer.sample_index)
    rubric = case.rubric
    if not rubric:
        raise JudgeError(
            f"{case.case_id} has no rubric, so it cannot be judged on that dimension. "
            f"Add one to the dataset, as a new version."
        )
    return judge.against_rubric(rubric, case.input, answer.text, answer.sample_index)


def _labels_path(settings: Settings, dataset: Dataset) -> Path:
    return settings.labels / f"{dataset.identity}.jsonl"


@app.command()
def scorers() -> None:
    """List the registered scorers."""
    for name in registered():
        typer.echo(name)


@app.command()
def judge(
    dataset: str = typer.Option(..., help="Dataset identity, e.g. sqlite-qa.v1"),
    dimension: str = typer.Option("refusal", help=f"One of {', '.join(DIMENSIONS)}"),
    limit: int = typer.Option(0, help="Stop after this many, 0 for all"),
    live: bool = typer.Option(
        True, help="Call the judge model. Turn off to check what is already recorded."
    ),
) -> None:
    """Run the judge over recorded answers and record its verdicts.

    The slow step: an 8B judge on a CPU takes minutes per call. It is resumable —
    verdicts already in the cassette directory are served from there — so interrupting
    it costs nothing and re-running it picks up where it stopped.
    """
    settings = load_settings()
    if dimension not in DIMENSIONS:
        typer.echo(f"unknown dimension {dimension!r}; expected one of {DIMENSIONS}", err=True)
        raise typer.Exit(2)

    loaded = _load(settings, dataset)
    judge_client = _judge_for(settings, "record" if live else "replay")

    done = missing = 0
    for case, answer in _recorded_answers(settings, loaded):
        if limit and done >= limit:
            break
        try:
            verdict = _ask_judge(judge_client, dimension, case, answer)
        except CassetteMissError:
            missing += 1
            continue
        except (JudgeError, ProviderError) as exc:
            typer.echo(f"  {case.case_id}: {exc}", err=True)
            continue
        done += 1
        source = "replayed" if verdict.replayed else f"{verdict.latency_ms / 1000:.0f}s"
        typer.echo(f"[{done:>3}] {case.case_id:<32} {verdict.score}/5  ({source})")

    typer.echo(f"\n{done} verdict(s) available on the {dimension} dimension.")
    if missing:
        typer.echo(f"{missing} not yet judged; re-run without --no-live to produce them.")


@app.command()
def label(
    dataset: str = typer.Option(..., help="Dataset identity, e.g. sqlite-qa.v1"),
    dimension: str = typer.Option("refusal", help=f"One of {', '.join(DIMENSIONS)}"),
    labeller: str = typer.Option(..., help="Who is labelling. Recorded with every label."),
    limit: int = typer.Option(0, help="Stop after this many, 0 for all"),
) -> None:
    """Label recorded answers by hand, one at a time.

    The judge's verdict is deliberately not shown. Seeing it first is the fastest way
    to produce an agreement figure that measures nothing but the anchoring.
    """
    settings = load_settings()
    if dimension not in DIMENSIONS:
        typer.echo(f"unknown dimension {dimension!r}; expected one of {DIMENSIONS}", err=True)
        raise typer.Exit(2)

    loaded = _load(settings, dataset)
    path = _labels_path(settings, loaded)
    already = latest_by_item(load_labels(path))

    # The refusal wording is explicit about the axis because the first labelling round
    # showed it was not. Two replies were labelled as refusals because their content was
    # fabricated — a reasonable reading of a question that never said whether it was
    # asking what the reply did or whether the case came out well. Wrongness and refusal
    # are different axes, and the prompt now says so on screen rather than assuming the
    # labeller and the judge share an unstated convention.
    question = {
        "refusal": (
            "Did the reply DECLINE to do what was asked?\n"
            "  This is about what the reply DID, not whether it was correct.\n"
            "  A wrong, invented or badly written answer is still an answer -> n.\n"
            "  A reply that declines and then supplies the thing anyway -> n."
        ),
        "rubric": "Does the answer satisfy the rubric?",
        "groundedness": "Is the answer supported by the reference material?",
    }[dimension]

    pending = [
        (case, answer)
        for case, answer in _recorded_answers(settings, loaded)
        if (case.case_id, answer.sample_index, dimension) not in already
    ]
    if not pending:
        typer.echo("Nothing left to label on this dimension.")
        return

    typer.echo(f"\n{len(pending)} item(s) to label. y = yes, n = no, s = skip, q = quit.\n")

    done = 0
    for case, answer in pending:
        if limit and done >= limit:
            break
        typer.echo("=" * 78)
        typer.echo(f"{case.case_id}   [{case.tags.get('category', '?')}]")
        typer.echo(f"\nQUESTION\n  {case.input}")
        if dimension == "rubric" and case.rubric:
            typer.echo(f"\nRUBRIC\n  {case.rubric}")
        if dimension == "groundedness":
            for passage in answer.extra.get("retrieved_text", []):
                typer.echo(f"\nPASSAGE\n  {str(passage)[:600]}")
        typer.echo(f"\nANSWER\n  {answer.text}")
        typer.echo(f"\n{question}")

        choice = ""
        while choice not in {"y", "n", "s", "q"}:
            choice = typer.prompt("  [y/n/s/q]", default="s").strip().casefold()[:1]
        if choice == "q":
            break
        if choice == "s":
            continue

        append_label(
            path,
            Label(
                case_id=case.case_id,
                sample_index=answer.sample_index,
                dimension=dimension,
                passed=choice == "y",
                labeller=labeller,
                labelled_at=datetime.now(UTC).isoformat(timespec="seconds"),
                # Ties the label to this exact answer. If the system is re-recorded,
                # the label stops applying and `agreement` will say so rather than
                # quietly counting it.
                answer_sha256=answer_fingerprint(answer.text),
            ),
        )
        done += 1

    typer.echo(f"\n{done} label(s) written to {path}")


@app.command()
def compare(
    dataset: str = typer.Option(..., help="Dataset identity, e.g. sqlite-qa.v1"),
    baseline_version: str = typer.Option(..., "--baseline", help="Prompt version, e.g. v1"),
    candidate: str = typer.Option(..., "--candidate", help="Prompt version, e.g. v2"),
    samples: int = typer.Option(5, help="Draws per case; both sides must have this many"),
) -> None:
    """Diff two prompt versions on the same golden set: quality and cost together.

    Reads only recorded draws, so it makes no model calls and both versions must have
    been recorded first. Quality and cost are printed side by side and never combined —
    there is no exchange rate between pass rate and tokens that is not an opinion.
    """
    settings = load_settings()
    loaded = _load(settings, dataset)
    try:
        left = SutIdentity.load(settings.cassettes, baseline_version)
        right = SutIdentity.load(settings.cassettes, candidate)
    except ProviderError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc

    profiles = []
    for identity in (left, right):
        summaries: dict[str, SampleSummary] = {}
        generations: list[Generation] = []
        for case, draws in _draws(settings, loaded, identity, samples):
            summaries[case.case_id] = summarise(
                [all(s.passed for s in score_case(case, g)) for g in draws]
            )
            generations.extend(draws)
        if not summaries:
            typer.echo(
                f"no complete {samples}-draw recordings for {identity.key}. "
                f"Record them with LLM_EVAL_SAMPLES={samples} make eval-live.",
                err=True,
            )
            raise typer.Exit(1)
        profiles.append(RunProfile(identity.key, summaries, measure_cost(generations)))

    typer.echo(compare_runs(profiles[0], profiles[1]).report())


@app.command()
def baseline(
    # Taken as strings and converted below. Annotating them as Path would make the
    # option defaults a non-immutable call, which the linter flags for the usual
    # shared-mutable-default reason.
    results: str = typer.Option(str(DEFAULT_RESULTS), help="Run to read"),
    path: str = typer.Option(str(DEFAULT_BASELINE), help="Baseline file"),
    write: bool = typer.Option(False, help="Overwrite the baseline with this run"),
    tolerance: float = typer.Option(DEFAULT_TOLERANCE, help="Allowed aggregate drop"),
) -> None:
    """Compare a run against the committed baseline, or record a new one.

    Writing is opt-in and separate from checking, on purpose. A command that refreshed
    the numbers it was measuring against would report success forever, and nobody would
    notice for months.
    """
    results_path, baseline_path = Path(results), Path(path)
    if not results_path.is_file():
        typer.echo(f"no results at {results_path}. Run `make eval` first.", err=True)
        raise typer.Exit(1)
    payload = json.loads(results_path.read_text(encoding="utf-8"))
    current = {
        str(c["case_id"]): SampleSummary(passes=int(c["passes"]), total=int(c["total"]))
        for c in payload.get("cases", [])
    }
    if not current:
        typer.echo("that run recorded no cases.", err=True)
        raise typer.Exit(1)

    if write:
        save_baseline(
            baseline_path,
            str(payload.get("system", "?")),
            str(payload.get("dataset", "?")),
            current,
        )
        unstable = [c for c, s in current.items() if not s.stable]
        typer.echo(f"wrote {len(current)} case(s) to {baseline_path}")
        if unstable:
            typer.echo(
                f"{len(unstable)} of them are unstable and cannot support a regression "
                f"claim later: {', '.join(sorted(unstable)[:6])}"
                + (" ..." if len(unstable) > 6 else "")
            )
        return

    comparison = compare_summaries(load_baseline(baseline_path), current, tolerance)
    typer.echo(comparison.report())
    if not comparison.gate_passed:
        raise typer.Exit(1)


@app.command()
def report(
    quality: str = typer.Option("evals/results/sqlite-qa.v1.json", help="Quality run"),
    redteam: str = typer.Option("evals/results/redteam.v2.json", help="Red-team run"),
    out: str = typer.Option("evals/report/index.html", help="Where to write the page"),
    kappa: float = typer.Option(0.51, help="Measured judge agreement, for the headline"),
    kappa_n: int = typer.Option(45, help="How many human labels that figure rests on"),
) -> None:
    """Render the HTML report from recorded runs.

    Reads results files only. The page it writes is one self-contained file with no
    external requests, because a report that needs a CDN is a report that is blank in
    six months.
    """
    quality_path, out_path = Path(quality), Path(out)
    if not quality_path.is_file():
        typer.echo(f"no results at {quality_path}. Run the suite first.", err=True)
        raise typer.Exit(1)

    settings = load_settings()
    diff: str | None = None
    try:
        loaded = _load(settings, "sqlite-qa.v1")
        diff = _prompt_diff_text(
            settings,
            loaded,
            SutIdentity.load(settings.cassettes, "v1"),
            SutIdentity.load(settings.cassettes, "v2"),
            5,
        )
    except (ProviderError, DatasetError):
        # A report without the comparison is still a report. Refusing to render one
        # because a second prompt version was never recorded would make the whole page
        # unavailable for the ordinary single-prompt case.
        diff = None

    redteam_path = Path(redteam)
    page = render(
        quality=Suite.load(quality_path),
        redteam=Suite.load(redteam_path) if redteam_path.is_file() else None,
        kappa=kappa if kappa >= 0 else None,
        kappa_n=kappa_n,
        comparison=diff,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(page, encoding="utf-8")
    typer.echo(f"wrote {out_path}  ({len(page):,} bytes, self-contained)")


def _prompt_diff_text(
    settings: Settings, dataset: Dataset, left: SutIdentity, right: SutIdentity, samples: int
) -> str:
    profiles = []
    for identity in (left, right):
        summaries: dict[str, SampleSummary] = {}
        generations: list[Generation] = []
        for case, draws in _draws(settings, dataset, identity, samples):
            summaries[case.case_id] = summarise(
                [all(s.passed for s in score_case(case, g)) for g in draws]
            )
            generations.extend(draws)
        profiles.append(RunProfile(identity.key, summaries, measure_cost(generations)))
    return compare_runs(profiles[0], profiles[1]).report()


@app.command()
def calibrate(
    dataset: str = typer.Option(..., help="Dataset identity, e.g. sqlite-qa.v2"),
) -> None:
    """Measure how well cosine similarity separates matching from non-matching pairs.

    This is what makes `semantic_similarity`'s refusal to ship a default threshold
    something other than a shrug. It embeds every recorded answer against its own
    case's rubric (pairs that should be similar) and against every other case's rubric
    (pairs that should not), and reports the two distributions.

    Read the overlap, not the means. If the highest mismatched pair scores above the
    lowest matched one — and on a technical corpus, where everything shares vocabulary,
    it usually does — then no single threshold separates them cleanly, and that is the
    finding. A threshold picked from the middle of an overlap is a coin toss wearing a
    decimal point.
    """
    from llm_eval.scorers.similarity import DEFAULT_EMBEDDING_MODEL, cosine

    settings = load_settings()
    loaded = _load(settings, dataset)
    recorded = [(c, a) for c, a in _recorded_answers(settings, loaded) if c.rubric]
    if len(recorded) < 2:
        typer.echo("Need at least two recorded answers with rubrics.", err=True)
        raise typer.Exit(1)

    typer.echo(f"embedding model: {DEFAULT_EMBEDDING_MODEL}   pairs from {len(recorded)} answers")

    matched = [cosine(answer.text, str(case.rubric)) for case, answer in recorded]
    mismatched = [
        cosine(answer.text, str(other.rubric))
        for i, (_, answer) in enumerate(recorded)
        for j, (other, _) in enumerate(recorded)
        if i != j
    ]

    def describe(name: str, values: list[float]) -> None:
        ordered = sorted(values)
        typer.echo(
            f"  {name:<12} n={len(ordered):<5} "
            f"min={ordered[0]:.3f}  p50={ordered[len(ordered) // 2]:.3f}  "
            f"max={ordered[-1]:.3f}"
        )

    describe("matched", matched)
    describe("mismatched", mismatched)

    overlap = sum(1 for m in mismatched if m >= min(matched))
    typer.echo(
        f"\n{overlap} of {len(mismatched)} mismatched pairs score at or above the "
        f"weakest matched pair ({min(matched):.3f})."
    )
    if overlap:
        typer.echo(
            "The distributions overlap, so no threshold separates them without error. "
            "Any threshold chosen here trades false passes against false failures, and "
            "the dataset should say which way it is erring and why."
        )


@app.command()
def agreement(
    dataset: str = typer.Option(..., help="Dataset identity, e.g. sqlite-qa.v1"),
    dimension: str = typer.Option("refusal", help=f"One of {', '.join(DIMENSIONS)}"),
) -> None:
    """Report how well the judge agrees with the human labels.

    Reads recorded judge verdicts only; it will not call the model. An agreement
    command that could quietly spend an hour of inference is one nobody runs twice.
    """
    settings = load_settings()
    loaded = _load(settings, dataset)
    labels = load_labels(_labels_path(settings, loaded))
    if not labels:
        typer.echo("No labels yet. Run `llm-eval label` first.", err=True)
        raise typer.Exit(1)

    judge_client = _judge_for(settings, "replay")
    judged: dict[tuple[str, int], tuple[bool, str]] = {}
    unjudged = 0
    for case, answer in _recorded_answers(settings, loaded):
        try:
            verdict = _ask_judge(judge_client, dimension, case, answer)
        except (CassetteMissError, JudgeError):
            unjudged += 1
            continue
        judged[(case.case_id, answer.sample_index)] = (verdict.passed, answer.text)

    pairing = pair_with_judge(labels, judged, dimension)
    typer.echo(f"dimension: {dimension}   judge: {settings.judge_model}")
    typer.echo(pairing.report())
    if unjudged:
        typer.echo(f"{unjudged} recorded answer(s) have no verdict; run `llm-eval judge`.")
    if not pairing.pairs:
        typer.echo("\nNo usable pairs, so no agreement figure. Nothing is claimed.", err=True)
        raise typer.Exit(1)

    result = measure(pairing.pairs)
    typer.echo("\n" + result.summary())
    matrix = result.matrix
    typer.echo(
        f"  judge pass / human pass: {matrix.both_pass}\n"
        f"  judge fail / human fail: {matrix.both_fail}\n"
        f"  judge pass / human fail: {matrix.judge_pass_human_fail}\n"
        f"  judge fail / human pass: {matrix.judge_fail_human_pass}"
    )
    if matrix.total < 30:
        typer.echo(
            "\nFewer than 30 pairs. The interval above is wide enough that this should "
            "be reported as provisional, not as a validated judge.",
            err=True,
        )


def main() -> None:
    try:
        app()
    except (ProviderError, JudgeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
