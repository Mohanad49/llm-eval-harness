# Decision Log

This file records why the project was built this way. It is deliberately not a
generated architecture summary. Mohanad must write or explicitly approve each entry in
his own words before the corresponding phase is complete.

## Entry format

### D-XXX — Short decision title

- **Status:** Proposed | Accepted | Revisited
- **Context:** What forced a choice?
- **Decision:** What did I choose?
- **Rejected alternative:** What did I not choose, and why?
- **Consequences:** What becomes easier, harder, or deliberately deferred?
- **Evidence:** What did I run, read, or observe?

## Phase 1 decisions

**Status: awaiting approval.** The nine **Decision** statements below are drafted and
must be rewritten or explicitly approved by Mohanad in his own words before Phase 1 is
complete. Nothing else in this file is a claim about the project's quality.

### D-001 — Reach the system under test over HTTP, never by import

- **Status:** Proposed
- **Context:** The harness and the system it measures live in the same repository, so
  importing the service's functions would have been the path of least resistance.
- **Decision:** I made the harness call the service over HTTP because a harness that
  imports its subject is a unit-test suite for one Python package, not something that
  could be pointed at a service written in anything else.
- **Rejected alternative:** Import `ragbot` and call its functions directly. Faster,
  and it would have made the whole project untransferable to any real system under
  test.
- **Consequences:** The service has to be running for a live or recording run, and
  configuration has to be exposed through an endpoint rather than read from an object.
  In exchange, replacing the implementation behind `/ask` touches nothing in the
  harness.
- **Evidence:** `llm_eval/sut.py` holds the only knowledge of the service, and it is
  an HTTP client plus a config fetch.

### D-002 — Model the system under test as a provider

- **Status:** Proposed
- **Context:** Both the service and a raw model are expensive, non-deterministic calls
  that turn an input into text, and both need caching, recording and replay.
- **Decision:** I gave the system-under-test client the same `Provider` interface as
  the model adapters because otherwise the store, the cache and the record/replay
  wrappers would have had to be written twice.
- **Rejected alternative:** A separate caching mechanism for system-under-test calls.
  It would have had to grow the same cache-key, replay-miss and never-overwrite rules
  independently, and the second copy is the one that drifts.
- **Consequences:** A few fields on `GenerationRequest` are unused for the service.
  The retrieved chunk ids ride in `Generation.extra` rather than in a typed field.
- **Evidence:** `SutClient` implements `Provider`; `wrap_for_mode` wraps it unchanged.

### D-003 — An unsupported determinism control is an error, not a no-op

- **Status:** Proposed
- **Context:** The standard advice for reproducibility is to set temperature to 0 and
  fix the seed. Anthropic's current models reject `temperature`, `top_p` and `top_k`
  with an HTTP 400, so that advice cannot be followed against them at all.
- **Decision:** I made `Provider` declare its capabilities and raise when a request
  asks for a control it does not support, because an adapter that quietly dropped the
  argument would leave an eval reporting a pinned temperature it never set.
- **Rejected alternative:** Accept the parameter everywhere and let each adapter
  ignore what it cannot use. That fails silently, in the one direction nobody checks.
- **Consequences:** Every adapter has to state what it accepts. A case that asks the
  system under test to pin a temperature fails loudly rather than running unpinned.
- **Evidence:** The capability table in `README.md`; `check_supported` in
  `llm_eval/generation.py`; the cache wrapper deliberately keeps the inner provider's
  capabilities so a cached run cannot launder an unsupported control.

### D-004 — Establish reproducibility by recording, not by asking

- **Status:** Proposed
- **Context:** No provider promises that the same request returns the same text, and
  on this hardware a full pass over the dataset is measured in hours.
- **Decision:** I made recorded generations the default source for an eval run,
  because the only reliable way to get the same answer twice is to keep the first one.
- **Rejected alternative:** Call the model on every run with temperature 0 and a fixed
  seed, and treat that as reproducible. It is not reproducible, and it is slow.
- **Consequences:** Cassettes are committed evidence, so they are never overwritten —
  re-recording means deleting a file, which shows up in the diff. CI runs the suite
  with no model available.
- **Evidence:** `llm_eval/cache.py`; `evals/cassettes/`; the `replay` default in
  `llm_eval/config.py`.

### D-005 — A replay miss fails the run

- **Status:** Proposed
- **Context:** A replayed run needs some behaviour when a case has no recording.
- **Decision:** I made a missing cassette an error rather than a fallback to the live
  model, because the fallback turns a missing recording into a slow test on a machine
  that has a model and into a green run that evaluated nothing on CI, which does not.
- **Rejected alternative:** Fall through to the live provider on a miss. Convenient,
  and it makes the suite quietly stop measuring anything.
- **Consequences:** Adding a case to the dataset breaks the replayed suite until the
  case is recorded and committed. That is the intended pressure.
- **Evidence:** `ReplayProvider` raises `CassetteMissError` naming the command that
  fixes it.

### D-006 — Pin a local embedding model rather than call a provider

- **Status:** Proposed
- **Context:** Semantic similarity and retrieval metrics need embeddings, and
  Anthropic has no embeddings endpoint at all.
- **Decision:** I pinned a small local model by name because the embedding model is
  part of the definition of every similarity number this project reports, and a
  provider that updates its model would move my scores with no prompt, model or corpus
  having changed.
- **Rejected alternative:** A hosted embeddings API. Less setup, and it makes a
  calibrated threshold hostage to something I do not control and cannot pin.
- **Consequences:** Retrieval is deterministic and free, and runs in CI with no key. A
  ~130 MB download on first use, and the pinned model is now something a future
  version bump has to treat as a dataset-level change.
- **Evidence:** `ragbot/retrieval.py`; the model name is reported by `/config` and
  recorded in the cassette identity file.

### D-007 — Version the dataset by content hash and make the changelog load-bearing

- **Status:** Proposed
- **Context:** Changing the dataset changes the meaning of every score recorded against
  it, and none of that shows up in a graph of scores over time.
- **Decision:** I put the dataset version in the filename, recorded its SHA-256 in
  `CHANGELOG.md`, and made the suite check one against the other, because a changelog
  nothing verifies is a habit, and habits lapse exactly when someone wants a number to
  move.
- **Rejected alternative:** A changelog kept by convention. It costs nothing and
  proves nothing.
- **Consequences:** Editing a dataset without declaring it fails the suite. A genuine
  edit requires a new version and a written reason.
- **Evidence:** `verify_changelog`, and the test that pins the failure it exists to
  catch.

### D-008 — A bad score does not fail the build

- **Status:** Proposed
- **Context:** pytest's model is pass or fail, and an eval case produces a
  measurement.
- **Decision:** I made eval cases record their scores and fail only when no
  measurement could be produced — service unreachable, cassette missing, pattern that
  will not compile — because a suite that goes red when a model answers one question
  poorly teaches a team to ignore red.
- **Rejected alternative:** Assert a per-case threshold. It cannot be justified on a
  single sample of a probabilistic system, and it hides setup faults by dressing them
  up as bad scores.
- **Consequences:** The run is green regardless of how the model did, so the scores
  are printed in the terminal summary and written to a results file rather than being
  read off the pytest exit code. Aggregate gating against a committed baseline is
  Phase 3.
- **Evidence:** `pytest_terminal_summary` in `llm_eval/plugin.py`; the eval suite
  asserts only that an answer came back and that a scorer ran.

### D-009 — Ship only the provider adapter that has been exercised

- **Status:** Proposed
- **Context:** The brief asks for a provider-agnostic harness with Anthropic and
  OpenAI adapters. I have credentials for neither.
- **Decision:** I implemented the Ollama adapter and left the other two unwritten,
  because an adapter that has never issued a request is not evidence that anything is
  provider-agnostic.
- **Rejected alternative:** Write both adapters from the documentation and leave them
  untested. It would look more complete and would claim coverage that does not exist.
- **Consequences:** The README's provider table says which adapters are real. The
  interface was designed against Anthropic's constraints (see D-003) even though no
  Anthropic code exists, so writing that adapter should not force a redesign.
- **Evidence:** `llm_eval/providers/` contains `ollama` and the store wrappers, and
  nothing else.

### D-010 — Leave the system under test non-deterministic on purpose

- **Status:** Proposed
- **Context:** The service could have been pinned to temperature 0 with a fixed seed.
- **Decision:** I left it at the model's default sampling because a subject that
  returns the same string every time has no variance to measure, and the pass rate
  across N samples, the variance flags and the distinction between "the model got
  worse" and "the model was never reliable here" would all be trivially zero.
- **Rejected alternative:** Pin the sampling for tidier-looking runs. It would make
  every number the harness exists to produce meaningless.
- **Consequences:** Two live runs of the same case give different answers, which is
  what the cassettes are for.
- **Evidence:** The comment on `ragbot/settings.py`; `temperature` and `seed` are
  unset in `/config`.
