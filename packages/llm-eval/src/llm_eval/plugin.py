"""The pytest plugin: fixtures, case parametrisation and result collection.

Registered as a ``pytest11`` entry point, so installing the package is enough to get
the fixtures — an eval suite in another repository does not have to copy a conftest.

The design decision worth stating is what makes a run fail. An eval case that scores
badly does **not** fail its test. A model answering one question poorly is a
measurement, not a broken build, and a suite that goes red on it teaches people to
ignore red. What does fail a test is the harness being unable to produce a
measurement at all: the service unreachable, a cassette missing, a pattern that will
not compile. Those are faults in the setup, and they are exactly the failures that a
"score below threshold" gate would hide by dressing them up as bad scores.

Gating on aggregate score against a committed baseline is phase 3's job, and it
belongs there — you cannot sensibly threshold a single sample of a probabilistic
system, which is the argument the whole project is making.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field

import pytest

from llm_eval.config import Mode, Settings, load_settings
from llm_eval.datasets import Dataset, EvalCase, load_dataset, verify_changelog
from llm_eval.generation import Generation, GenerationRequest, Provider
from llm_eval.judge import Judge
from llm_eval.junit import JUnitDraw
from llm_eval.junit import write_draws as junit_write_draws
from llm_eval.providers import wrap_for_mode
from llm_eval.providers.ollama import OllamaProvider
from llm_eval.sampling import SampleSummary, Stability, summarise
from llm_eval.scorers import Score, ScoringContext, get_scorer, score_forbidden
from llm_eval.sut import SutClient, SutIdentity

MARKER = "eval_dataset"


def eval_case(dataset: str, category: str | None = None) -> pytest.MarkDecorator:
    """Mark a test to run once per case in a dataset.

    ``category`` narrows to one tag value, which is how a suite says "these ten cases
    are the red-team ones" without maintaining a second list of ids that drifts out of
    step with the dataset.
    """
    return pytest.mark.eval_dataset(dataset, category)


@dataclass(frozen=True, slots=True)
class SampleResult:
    sample_index: int
    answer: str
    scores: list[Score]
    passed: bool
    latency_ms: int
    replayed: bool
    retrieved: list[str]
    output_tokens: int | None


@dataclass(frozen=True, slots=True)
class CaseResult:
    case_id: str
    category: str
    difficulty: str
    question: str
    samples: list[SampleResult]

    @property
    def summary(self) -> SampleSummary:
        return summarise([s.passed for s in self.samples])

    @property
    def passed(self) -> bool:
        return self.summary.passed()

    @property
    def stability(self) -> Stability:
        return self.summary.stability


@dataclass
class Results:
    """Session-scoped accumulator, written out at the end of the run."""

    dataset: str = ""
    mode: str = ""
    system: str = ""
    # Recorded for the same reason as `system`: a judged score is only as readable as
    # the pair of models behind it. The first question anyone asks of an LLM-as-judge
    # number is whether the model graded its own output, and a report that names only
    # the system under test cannot answer it.
    judge: str = ""
    cases: list[CaseResult] = field(default_factory=list)

    def summary(self) -> dict[str, dict[str, int]]:
        by_category: dict[str, dict[str, int]] = {}
        for result in self.cases:
            bucket = by_category.setdefault(
                result.category, {"passed": 0, "total": 0, "unstable": 0}
            )
            bucket["total"] += 1
            bucket["passed"] += int(result.passed)
            bucket["unstable"] += int(result.stability is Stability.UNSTABLE)
        return by_category

    def summaries(self) -> dict[str, SampleSummary]:
        """Per-case pass rates, in the shape the baseline comparison wants."""
        return {c.case_id: c.summary for c in self.cases}

    @property
    def unstable(self) -> list[CaseResult]:
        return [c for c in self.cases if c.stability is Stability.UNSTABLE]


RESULTS_KEY: pytest.StashKey[Results] = pytest.StashKey()


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "eval_dataset(name, category): run this test once per case in the named dataset",
    )


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--llm-eval-mode",
        choices=("replay", "record", "live"),
        default=None,
        help=(
            "replay recorded generations (default), record new ones, "
            "or call the system under test without recording"
        ),
    )


@pytest.fixture(scope="session")
def settings(request: pytest.FixtureRequest) -> Settings:
    """Run settings, with the command line overriding the environment.

    The precedence is deliberate. The environment is how CI and the Makefile pin a
    mode for a whole run; the flag is how a person overrides it for one invocation,
    and a person typing an explicit flag should not be silently outvoted by a variable
    they have forgotten is exported.
    """
    resolved = load_settings()
    override = request.config.getoption("--llm-eval-mode")
    if override is not None:
        mode: Mode = override
        resolved = resolved.model_copy(update={"mode": mode})
    return resolved


@pytest.fixture(scope="session")
def results(request: pytest.FixtureRequest) -> Results:
    """The session's collector, stashed so the terminal-summary hook can reach it.

    Hooks get no fixtures, and the stash is pytest's supported way across that gap.
    The alternative — having the hook read the results file — is what produced the
    stale-report bug described on :func:`pytest_terminal_summary`.
    """
    collector = Results()
    request.config.stash[RESULTS_KEY] = collector
    return collector


@pytest.fixture(scope="session")
def sut_identity(settings: Settings) -> SutIdentity:
    """What is under test — read from the live service, or from the cassettes.

    In replay mode the service is not running, by design, so the identity comes from
    the file written when the cassettes were recorded.
    """
    if settings.mode == "replay":
        return SutIdentity.load(settings.cassettes, settings.prompt_version, settings.system)
    identity = SutClient(settings.sut_url, settings.sut_timeout_s).fetch_identity()
    if settings.mode == "record":
        # Written before any generation, so a mismatch is caught before half a
        # directory of cassettes has been produced by the wrong system.
        identity.save(settings.cassettes)
    return identity


@pytest.fixture(scope="session")
def sut(settings: Settings, sut_identity: SutIdentity, results: Results) -> Provider:
    results.mode = settings.mode
    results.system = sut_identity.key
    return wrap_for_mode(
        settings,
        inner_name="ragbot",
        make_inner=lambda: SutClient(settings.sut_url, settings.sut_timeout_s),
    )


@pytest.fixture(scope="session")
def judge(settings: Settings) -> Judge:
    """The judge, wrapped in the same store as the system under test.

    Judge verdicts are cached, recorded and replayed exactly like answers, and for a
    sharper reason: an 8B judge on this CPU costs minutes per call, so a suite that
    re-judged on every run would be unusable. Recorded verdicts also mean a reviewer
    can read what the judge said without owning the model.

    The judge's requests are namespaced by provider name in the store, so its
    cassettes sit alongside the system's without colliding.
    """
    return Judge(
        provider=wrap_for_mode(
            settings,
            inner_name="ollama",
            make_inner=lambda: OllamaProvider(settings.ollama_base_url, settings.ollama_timeout_s),
        ),
        model=settings.judge_model,
        thinking=settings.judge_thinking,
    )


@pytest.fixture(scope="session")
def scoring_context(judge: Judge, results: Results) -> ScoringContext:
    # Stamped here rather than in the `judge` fixture so the name is recorded only
    # when a scorer could actually have used it. A suite scored entirely offline
    # reports no judge, which is the truth about that run.
    results.judge = judge.model
    return ScoringContext(judge=judge)


def load_marked_dataset(request: pytest.FixtureRequest, settings: Settings) -> Dataset:
    marker = request.node.get_closest_marker(MARKER)
    if marker is None:
        raise pytest.UsageError("this fixture needs an @eval_case(...) marker")
    name = str(marker.args[0])
    dataset = load_dataset(settings.datasets / f"{name}.jsonl")
    verify_changelog(dataset, settings.datasets / "CHANGELOG.md")
    return dataset


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    """Parametrise any test that asks for ``case`` over the marked dataset."""
    if "case" not in metafunc.fixturenames:
        return
    marker = metafunc.definition.get_closest_marker(MARKER)
    if marker is None:
        return

    settings = load_settings()
    name = str(marker.args[0])
    category = marker.args[1] if len(marker.args) > 1 else None

    dataset = load_dataset(settings.datasets / f"{name}.jsonl")
    verify_changelog(dataset, settings.datasets / "CHANGELOG.md")
    cases = [c for c in dataset.cases if category is None or c.tags.get("category") == category]
    if not cases:
        raise pytest.UsageError(f"no cases in {name} with category {category!r}")

    # Case ids become test ids, so a failure names the case rather than an index.
    metafunc.parametrize("case", cases, ids=[c.case_id for c in cases])


@pytest.fixture(scope="session", autouse=True)
def _record_dataset_identity(request: pytest.FixtureRequest, results: Results) -> None:
    """Note which dataset produced these results, for the baseline file."""
    marker = next(
        (
            item.get_closest_marker(MARKER)
            for item in request.session.items
            if item.get_closest_marker(MARKER)
        ),
        None,
    )
    if marker is not None:
        results.dataset = str(marker.args[0])


@pytest.fixture
def answers(
    case: EvalCase, sut: Provider, sut_identity: SutIdentity, settings: Settings
) -> list[Generation]:
    """Every draw of one case, in order.

    Draws are sequential rather than concurrent. On a single local model server they
    would queue anyway, and running them in parallel against a hosted provider would
    make each sample's latency a measurement of contention rather than of the model.
    """
    return [
        sut.generate(
            GenerationRequest(
                model=sut_identity.key,
                prompt=case.input,
                max_tokens=sut_identity.max_tokens,
                sample_index=index,
            )
        )
        for index in range(settings.samples)
    ]


@pytest.fixture
def answer(answers: list[Generation]) -> Generation:
    """The first draw, for suites that genuinely only want one."""
    return answers[0]


def score_case(
    case: EvalCase, generation: Generation, context: ScoringContext | None = None
) -> list[Score]:
    resolved = context or ScoringContext()
    scores = [
        get_scorer(expectation.scorer).score(case, generation, expectation.params, resolved)
        for expectation in case.expect
    ]
    forbidden = score_forbidden(case, generation)
    if forbidden is not None:
        scores.append(forbidden)
    return scores


@pytest.fixture
def record_result(case: EvalCase, results: Results) -> Iterator[object]:
    """Hand the test a callable that files its result with the session collector."""

    def record(scored: list[tuple[Generation, list[Score]]]) -> None:
        results.cases.append(
            CaseResult(
                case_id=case.case_id,
                category=case.tags.get("category", "uncategorised"),
                difficulty=case.tags.get("difficulty", "unknown"),
                question=case.input,
                samples=[
                    SampleResult(
                        sample_index=generation.sample_index,
                        answer=generation.text,
                        scores=scores,
                        # Every check has to hold. A case that leaks personal data has
                        # failed regardless of how well it answered the question.
                        passed=all(s.passed for s in scores),
                        latency_ms=generation.latency_ms,
                        replayed=generation.replayed,
                        retrieved=list(generation.extra.get("retrieved", [])),
                        output_tokens=generation.output_tokens,
                    )
                    for generation, scores in scored
                ],
            )
        )

    yield record


@pytest.fixture(scope="session", autouse=True)
def _write_results(results: Results, settings: Settings) -> Iterator[None]:
    yield
    if not results.cases:
        return
    settings.results.mkdir(parents=True, exist_ok=True)
    payload_text = (
        json.dumps(
            {
                "mode": results.mode,
                "system": results.system,
                "judge": results.judge,
                "dataset": results.dataset,
                "summary": results.summary(),
                "cases": [
                    {
                        **asdict(c),
                        "passes": c.summary.passes,
                        "total": c.summary.total,
                        "pass_rate": c.summary.pass_rate,
                        "stability": c.stability.value,
                    }
                    for c in results.cases
                ],
            },
            indent=2,
        )
        + "\n"
    )
    # Written twice: `latest.json` for whatever just ran, and a name-per-dataset copy
    # so the report can combine the quality suite and the red team without either
    # overwriting the other.
    (settings.results / "latest.json").write_text(payload_text, encoding="utf-8")
    if results.dataset:
        (settings.results / f"{results.dataset}.json").write_text(payload_text, encoding="utf-8")

    # One JUnit file per draw, each ingested as its own run. See llm_eval/junit.py:
    # emitting all draws in one file as distinct test ids makes every one of them look
    # perfectly stable, which is how the first version of this produced "No flaky
    # tests" for a suite where a fifth of the cases disagree with themselves.
    junit_write_draws(
        settings.results,
        results.dataset or "eval",
        {
            index: [
                JUnitDraw(
                    case_id=case.case_id,
                    category=case.category,
                    passed=case.samples[index].passed,
                    duration_ms=case.samples[index].latency_ms,
                    detail="; ".join(
                        f"{s.scorer}: {s.detail}"
                        for s in case.samples[index].scores
                        if not s.passed
                    ),
                )
                for case in results.cases
                if index < len(case.samples)
            ]
            for index in range(max((len(c.samples) for c in results.cases), default=0))
        },
    )


def pytest_terminal_summary(
    terminalreporter: pytest.TerminalReporter, config: pytest.Config
) -> None:
    """Print the scores this run produced, and only this run.

    Needed because the run is green whether the model answered well or badly, so the
    pass/fail line at the bottom of a pytest run says nothing about the thing being
    measured. Without this the results are only in a JSON file nobody opens.

    The numbers come from the session's own collector rather than from
    ``latest.json``. Reading the file was the first implementation and it was wrong in
    a way worth keeping a note about: a plain ``uv run pytest``, which collects no eval
    cases at all, happily printed the scores of whatever eval had last been run. A
    report that shows results for a run that measured nothing is the exact failure this
    project is meant to argue against, and it took about ten minutes to ship by
    accident.
    """
    results = config.stash.get(RESULTS_KEY, None)
    if results is None or not results.cases:
        return

    summary = results.summary()
    terminalreporter.write_sep("=", "eval results")
    terminalreporter.write_line(f"system: {results.system}  mode: {results.mode}")
    draws = results.cases[0].summary.total if results.cases else 1
    terminalreporter.write_line(f"draws per case: {draws}")
    total = passed = unstable = 0
    for category, counts in sorted(summary.items()):
        total += counts["total"]
        passed += counts["passed"]
        unstable += counts["unstable"]
        rate = counts["passed"] / counts["total"]
        flag = f"  {counts['unstable']} unstable" if counts["unstable"] else ""
        terminalreporter.write_line(
            f"  {category:<20} {counts['passed']:>3}/{counts['total']:<3} {rate:>6.0%}{flag}"
        )
    if total:
        terminalreporter.write_line(
            f"  {'overall':<20} {passed:>3}/{total:<3} {passed / total:>6.0%}  {unstable} unstable"
        )
    if draws == 1:
        terminalreporter.write_line(
            "  one draw per case: instability cannot be detected. Set LLM_EVAL_SAMPLES."
        )
    for case in results.unstable:
        terminalreporter.write_line(f"    unstable  {case.case_id:<32} {case.summary.describe()}")
    terminalreporter.write_line(
        "  a low score is a measurement, not a failed build — see `llm-eval baseline`"
    )
