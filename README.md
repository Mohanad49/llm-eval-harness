# LLM Evaluation & Prompt-Regression Harness

A pytest-native harness for evaluating LLM-powered features. It exists because
`assertEqual` does not work on a probabilistic system: the same prompt and the same
model can produce a different answer on the next call, so a single pass or fail says
almost nothing. This project treats an eval as a measurement with a distribution
rather than as a binary assertion.

The harness is the deliverable. A small retrieval-augmented question answering
service (`ragbot`) is included only so there is something real, and deliberately
imperfect, to measure.

## Delivery status

| Phase | Deliverable | Status |
|---|---|---|
| 1 | Corpus, system under test, provider layer, versioned golden dataset, pytest integration | In progress |
| 2 | Scorers: exact, normalised, regex guardrail, JSON-schema; then semantic similarity, LLM-as-judge, groundedness, retrieval@k | Partial — the four offline scorers only |
| 3 | N-sampling, per-case thresholds, variance reporting, reproducibility controls | Planned |
| 4 | Prompt versioning, baseline comparison, cost and latency deltas | Planned |
| 5 | Adversarial and red-team suite | Planned |
| 6 | HTML report, JUnit XML for TestPulse ingestion, CI gating | Planned |

There are no evaluation results, judge-agreement figures, or regression numbers in
this repository yet. Nothing below is a claim about model quality.

### Provider support

| Provider | Status |
|---|---|
| Ollama (local) | Implemented and exercised |
| Replay (recorded cassettes) | Implemented and exercised |
| Anthropic | Planned — the interface is designed for it; the adapter is unwritten and unverified |
| OpenAI | Planned — as above |

Anthropic and OpenAI adapters are not stubbed in. An adapter that has never made a
request is not evidence that the harness is provider-agnostic, and shipping one would
imply coverage that does not exist.

## Reproducibility across providers

The usual advice for controlling non-determinism is "set temperature to 0 and fix the
seed." That advice no longer applies uniformly, which is why this harness models
determinism as a per-provider capability rather than as a parameter every provider
takes:

| Provider | `temperature` | `seed` | Structured output |
|---|---|---|---|
| Ollama | Accepted | Accepted | JSON Schema via `format` |
| OpenAI | Accepted | Accepted (best effort) | JSON Schema |
| Anthropic (Opus 5, Sonnet 5, Opus 4.7/4.8, Fable 5) | **Rejected — HTTP 400** | Not offered | JSON Schema via `output_config.format` |

Anthropic removed `temperature`, `top_p` and `top_k` from its current models: sending
any of them fails the request outright. A harness that assumes a temperature argument
is therefore not portable, and "set temperature to 0 for reproducibility" is not
advice that can be followed on those models at all.

Setting temperature to 0 never guaranteed identical output anywhere, so the harness
does not treat any configuration as a substitute for measurement. Reproducibility is
established by recording generations, not by requesting them.

## Running it

```
make install     Sync the workspace
make validate    Lint, type check and unit tests
make sut         Run the system under test on :8099
make eval        Run the eval suite from recorded cassettes
make eval-live   Run the eval suite against a live model and record cassettes
```

`make validate` makes no model calls. `make eval` makes no model calls either — it
replays recorded generations, which is what keeps the suite usable in CI and on a
laptop. Only `make eval-live` talks to a model.

## Documentation

- `DECISIONS.md` — why the project is built this way, written or approved by Mohanad
- `corpus/PROVENANCE.md` — where the corpus came from and under what licence
- `evals/datasets/CHANGELOG.md` — every change to the golden dataset, and why
