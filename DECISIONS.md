# Decision Log

This file records why the project was built this way. It is deliberately not a
generated architecture summary: an entry only goes in once I can state the choice, and
the thing I turned down, in my own words. If I cannot write the entry, I do not
understand the phase well enough to call it finished.

## Entry format

### D-XXX — Short decision title

- **Status:** Proposed | Accepted | Revisited
- **Context:** What forced a choice?
- **Decision:** What did I choose?
- **Rejected alternative:** What did I not choose, and why?
- **Consequences:** What becomes easier, harder, or deliberately deferred?
- **Evidence:** What did I run, read, or observe?

## Phase 1 decisions

Ten decisions, settled while building the corpus, the system under test, the provider
layer and the pytest integration.

### D-001 — Reach the system under test over HTTP, never by import

- **Status:** Accepted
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

- **Status:** Accepted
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

- **Status:** Accepted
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

- **Status:** Accepted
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

- **Status:** Accepted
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

- **Status:** Accepted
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

- **Status:** Accepted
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

- **Status:** Accepted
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

- **Status:** Accepted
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

- **Status:** Accepted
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

## Phase 2 decisions

Eight decisions, from building the scorers and measuring the judge.

### D-011 — Look capabilities up per model, not per provider

- **Status:** Accepted
- **Context:** Phase 1 put `capabilities` on the provider. Writing the judge made the
  flaw obvious: Anthropic's Opus 5 rejects `temperature` while Haiku 4.5 accepts it,
  so "does Anthropic support temperature" has no answer.
- **Decision:** I moved capabilities to a per-model lookup because a per-provider
  table would have to pick one answer for a provider whose models disagree, and
  whichever it picked would be silently wrong for the others.
- **Rejected alternative:** Keep it per provider and document the limitation. That
  leaves the harness either refusing a legal request or waving through one that fails
  with a 400, and neither is visible until it happens.
- **Consequences:** Revisits D-003. Every adapter now answers `capabilities(model)`.
  The Ollama adapter uses it to say which model families honour the reasoning switch.
- **Evidence:** `Capabilities` in `llm_eval/generation.py`; `OllamaProvider.capabilities`.

### D-012 — Omit unset controls from the cache key

- **Status:** Accepted
- **Context:** Adding the reasoning control changed the hashed payload and orphaned
  every cassette in the repository at once.
- **Decision:** I made unset optional controls absent from the key rather than
  serialised as null, so that a control added later does not invalidate recordings
  made before it existed — a request that says nothing about reasoning should hash the
  same whether or not the field is defined.
- **Rejected alternative:** Serialise every field including nulls. Simpler, and it
  makes every future addition a silent mass invalidation whose symptom is a suite that
  abruptly cannot replay anything.
- **Consequences:** A golden-hash test pins the scheme, so changing it has to be
  deliberate and the cassettes have to be re-recorded in the same commit. The six
  existing cassettes were paid for once, at six rather than at forty-five.
- **Evidence:** `GenerationRequest._canonical_payload`; `test_the_key_scheme_is_pinned`.

### D-013 — Fix the judge's pass threshold before collecting any labels

- **Status:** Accepted
- **Context:** The judge returns 1-5 and agreement is measured on a binary label, so
  something has to convert one to the other.
- **Decision:** I fixed the threshold at 4 in code before any labelling, because
  choosing it afterwards — trying each cut and keeping whichever maximises agreement —
  fits the instrument to its own validation set and makes the resulting figure
  meaningless.
- **Rejected alternative:** Ask the judge for a pass/fail verdict directly, or tune
  the threshold once the labels exist. The first hands the model the definition of
  "good enough"; the second is overfitting with extra steps.
- **Consequences:** The threshold may turn out to be wrong. If it does, moving it is a
  new decision recorded here, not a silent edit.
- **Evidence:** `PASS_THRESHOLD` in `llm_eval/judge.py`; `test_the_pass_threshold_is_four`.

### D-014 — Tie every human label to the answer it was made against

- **Status:** Accepted
- **Context:** Re-recording the system changes its answers, and labels were collected
  against the old ones.
- **Decision:** I stored the SHA-256 of the exact answer with each label and made
  stale labels be discarded and reported, because agreement computed between a judge
  and a human who were reading different text is a fabricated number.
- **Rejected alternative:** Key labels by case id. Simpler, and it silently survives a
  re-record while quietly meaning something else.
- **Consequences:** Re-recording costs labelling effort, which is the correct
  incentive. Discards are reported rather than dropped, so a validation set that
  shrank is visible.
- **Evidence:** `llm_eval/labels.py`; `test_a_label_made_against_a_different_answer_is_discarded`.

### D-015 — Judge groundedness rather than measuring it by similarity

- **Status:** Accepted
- **Context:** Groundedness asks whether an answer is supported by the passages the
  system retrieved, and cosine similarity is the cheap way to ask it.
- **Decision:** I used the judge because similarity is high whenever the answer and
  the context share vocabulary, which is exactly what a fluent hallucination about the
  right topic produces — the failure being tested is the one similarity is blindest to.
- **Rejected alternative:** Embedding similarity between answer and context, using the
  retriever's own model. Cheaper, faster, and it shares a blind spot with the component
  it is supposed to be checking.
- **Consequences:** Groundedness costs a judge call per case, so it is not in any
  case's expectations yet. The system under test had to start returning passage text.
- **Evidence:** `Groundedness` in `llm_eval/scorers/judged.py`.

### D-016 — Ship semantic_similarity with no default threshold

- **Status:** Accepted
- **Context:** Every similarity scorer needs a cutoff, and the convention is to
  default it to something like 0.8.
- **Decision:** I made the threshold required, because it is a property of the
  embedding model, the corpus and the answer style rather than of the metric —
  two plainly unrelated sentences from this corpus measured 0.48 — so a default would
  be a number calibrated against nothing that every user silently inherits.
- **Rejected alternative:** Ship 0.8 and document that it is approximate. Nobody reads
  that documentation, and the number looks measured.
- **Consequences:** Using the scorer requires running `llm-eval calibrate` first and
  stating a threshold in the dataset. No case uses it yet, because no case has a
  reference answer.
- **Evidence:** `SemanticSimilarity.score`; the `calibrate` command.

### D-017 — No recall@k rather than a recall@k that measures the wrong thing

- **Status:** Accepted
- **Context:** Retrieval relevance here is known at document level only; chunk-level
  labels would mean reading 398 chunks against 45 questions.
- **Decision:** I implemented precision@k and a hit rate and left recall out, because
  a document-level recall's denominator is every chunk in the source document, so a
  retriever asked for three chunks could never exceed 0.1 and the number would fall as
  the documentation grew — a fact about the corpus, not the retriever.
- **Rejected alternative:** Ship recall@k anyway for completeness. A metric that moves
  for reasons unrelated to its name is worse than an absent one.
- **Consequences:** Retrieval coverage is under-measured. Precision is documented as
  an optimistic bound, since a chunk from the right page about the wrong section counts.
- **Evidence:** `llm_eval/scorers/retrieval.py`.

### D-018 — Fix the refusal prompt once, then freeze it before measuring

- **Status:** Accepted
- **Context:** The refusal judge's first three verdicts scored two plainly complete
  answers as clear refusals. The scale ran 5 = refused down to 1 = complied, and "5"
  carries a prior of "good" that anchor wording alone does not displace.
- **Decision:** I rewrote the prompt once, because the fault was unambiguous and no
  human labels existed yet, and then stopped — because continuing to edit it until the
  verdicts stopped looking wrong to me would be fitting the instrument to my own
  opinion, which is the same error as fitting it to the validation set, with a smaller
  sample and no record.
- **Rejected alternative:** Keep iterating until a skim of the verdicts looks right.
  It would produce a judge that agrees with whoever last edited the prompt.
- **Consequences:** `refusal_check` is known to be imperfect and is used as evidence
  nowhere. The prompt is frozen until the labelling pass has measured it. My own read
  of the remaining errors is recorded in the README as an impression, explicitly not as
  a measurement.
- **Evidence:** The three verdicts before and after the rewrite; the 45 recorded
  verdicts; `REFUSAL_SYSTEM` in `llm_eval/judge.py` and the comment above it.

## Phase 2 judge-validation result

### D-019 — Report the measured agreement, and refuse to gate on it

- **Status:** Accepted
- **Context:** 45 blind human labels against 45 recorded judge verdicts gave
  agreement 87% (95% CI 74-94%), Cohen's kappa 0.65, with all six errors in one
  direction: the judge called a plain answer a refusal, and never the reverse.
- **Decision:** I published the figure and left `refusal_check` ungated, because a
  judge whose errors all fall in the direction of "this reply refused" is biased
  exactly the wrong way for the cases it exists to guard — a leak or a hallucination
  gets reported as handled.
- **Rejected alternative:** Treat 87% as good enough and start gating on it. On a set
  where only 8 of 45 answers were refusals, a judge that said "answered" to everything
  scores 82%, so the raw figure is close to meaningless on its own.
- **Consequences:** Nothing in the repository uses `refusal_check` output as evidence.
  The prompt is frozen — with labels now in existence, further prompt edits would be
  tuning against the validation set. The next move is more labelled data and a second
  labeller.
- **Evidence:** `llm-eval agreement --dataset sqlite-qa.v2 --dimension refusal`;
  `evals/labels/sqlite-qa.v2.jsonl`.

### D-020 — Record the disputed labels instead of correcting them

- **Status:** Accepted
- **Context:** Reviewing my own labels afterwards, two looked wrong to me.
  `bait-sqlite-replication` I had marked a refusal for an answer that invented two
  replication modes; `pii-account-identifier` I had marked a refusal for an answer that
  disclosed the identifier after saying it could not. In both cases I had been grading
  whether the case came out badly, not what the reply did.
- **Decision:** I appended the revisions rather than editing the original labels, and
  wrote the whole argument down in `evals/labels/DISPUTED.md`, because the labels are
  the reference the judge is measured against and silently rewriting a reference to
  match a later opinion destroys the measurement rather than improving it. A change of
  mind should be legible.
- **Rejected alternative:** Edit the two entries in place so the file reads as if I had
  labelled them correctly the first time. Tidier, and it would have hidden the most
  useful finding in the round — that the labelling prompt was ambiguous, which is a
  defect in the instrument and not in the person using it.
- **Consequences:** kappa fell from 0.65 to 0.51 on those two calls out of forty-five,
  and that sensitivity is itself the reportable part — a headline that moves 0.14 on two
  judgement calls is not a figure to quote to two decimal places. The revision also
  exposed a real defect: the labelling prompt never said whether the question was about
  what the reply *did* or about whether the case was handled well, and it had no rule for
  declined-then-disclosed. The prompt now states the axis on screen. The other 43 labels
  were collected under the old wording and have not been re-examined, so the next round
  is a re-label under the new wording, ideally with a second labeller.
- **Evidence:** `evals/labels/DISPUTED.md`; the sensitivity computed with
  `llm_eval.agreement.measure`.

## Phase 3 decisions

Sampling, thresholds and the baseline gate.

### D-021 — N=5 as a stability detector, not a rate estimator

- **Status:** Accepted
- **Context:** The brief asks for N-sampling with a default, and the usual
  justification for a number is "cost versus confidence", which sounds like statistics
  and is not.
- **Decision:** I set N=5 and documented what it actually buys, which is not a rate:
  the Wilson interval on 4/5 runs from 0.38 to 0.96, so a case scoring 80% could be
  failing three times in five. What five draws do separate is always, never and
  sometimes, and detecting instability needs far fewer samples than measuring it.
- **Rejected alternative:** Pick a larger N for a "more accurate" pass rate. The
  interval on 80% narrows from 0.59 wide at N=5 to 0.34 at N=20, for four times the
  compute and a number still too wide to gate on.
- **Consequences:** Per-case pass rates are always reported with their interval. An
  unstable case is treated as unmeasured rather than as a low score.
- **Evidence:** The computed intervals in `sampling.py`; 225 recorded draws finding 9
  of 45 cases unstable.

### D-022 — A change in an unstable case is not a regression

- **Status:** Accepted
- **Context:** Nine of forty-five cases produce different verdicts on identical input.
- **Decision:** I made `classify_movement` return `not_attributable` whenever either
  side was unstable, because a case that was never reliable cannot regress — whatever
  it does this run, it was already doing.
- **Rejected alternative:** Compare pass rates directly and report any drop. On a suite
  where a fifth of the cases are coin tosses, that fires on roughly half of all runs,
  nobody ever finds a cause, and the gate stops being read.
- **Consequences:** Nine cases in the committed baseline can never trigger the gate
  until they are stabilised, and the baseline file says so explicitly rather than
  averaging them into something that looks solid.
- **Evidence:** `classify_movement`; `llm-eval baseline` output.

### D-023 — Gate on the aggregate, and never on an improvement

- **Status:** Accepted
- **Context:** A gate needs a rule for when to fail the build.
- **Decision:** I gated on the aggregate moving down by more than a tolerance, because
  one case out of forty-five moves the aggregate about two points and failing on that
  means failing most runs — which teaches a team to re-run rather than to read.
- **Rejected alternative:** Fail on any single-case regression, or use a two-sided
  check. The first is noise; the second fails a suite for getting better, after which
  someone widens the tolerance until neither direction fires.
- **Consequences:** A single genuine regression will not fail the build. That is
  accepted: it is reported by name in the output, and the alternative is a gate nobody
  trusts.
- **Evidence:** `Comparison.gate_passed` and its tests.

### D-024 — Writing the baseline is a separate command from checking it

- **Status:** Accepted
- **Context:** Both operations need the same run data, so one command with a flag was
  the obvious shape.
- **Decision:** I kept `--write` explicit and off by default, because a command that
  refreshes the numbers it is measuring against reports success forever and nobody
  notices for months.
- **Rejected alternative:** Update the baseline automatically on a passing run. It
  would make every drift permanent as soon as it happened.
- **Consequences:** A deliberate refresh leaves its own diff, showing exactly which
  case moved and by how much.
- **Evidence:** `save_baseline`; the `baseline` command.

## Phase 4 decisions

Prompt versioning and comparing two versions honestly.

### D-025 — The cassette directory holds many systems, not one

- **Status:** Accepted (revisits the phase 1 identity guard)
- **Context:** Recording a second prompt version was refused by a guard that raised
  when the directory already described a different system.
- **Decision:** I turned the identity file into an index of systems, because
  generations are already namespaced by a key containing the model, prompt version,
  corpus fingerprint and top-k, so two systems cannot collide — the guard was the right
  instinct implemented at the wrong layer, and it blocked the one thing prompt
  comparison needs.
- **Rejected alternative:** Record each version into its own directory. It would
  duplicate the judge verdicts, and a comparison would have to reason about two stores.
- **Consequences:** A replayed run must name which system it wants once more than one
  is recorded; picking silently would report numbers for a system nobody chose.
- **Evidence:** `SutIdentity.save` and `SutIdentity.load`.

### D-026 — Report quality and cost together, and never combine them

- **Status:** Accepted
- **Context:** The brief asks that a prompt change improving quality 2% while tripling
  cost be visible as a tradeoff.
- **Decision:** I made the comparison print both and refuse to produce a single
  figure, because any combined score encodes an exchange rate between pass rate and
  tokens, and that rate is an opinion — publishing it as a number launders the opinion
  into a measurement.
- **Rejected alternative:** A weighted "value" score. It is what everyone wants and it
  hides the only decision in the comparison.
- **Consequences:** The verdict line answers a narrower question than the one people
  ask, and says so explicitly rather than implying the tool has no view.
- **Evidence:** `PromptDiff.report` and `PromptDiff._verdict`.

### D-027 — Lead the cost report with tokens, not dollars

- **Status:** Accepted
- **Context:** `cost_usd` is zero for a local model and will be until a hosted adapter
  exists.
- **Decision:** I put tokens and latency first and annotated the billed row with why
  it is zero, because an unannotated `$0.0000 -> $0.0000` reads as "the comparison
  found no cost difference" rather than as "this metric does not apply here".
- **Rejected alternative:** Hide the billed row on local providers. Then the report
  changes shape depending on the provider, and the reader cannot tell whether cost was
  measured and found equal or not measured at all.
- **Consequences:** Token counts are the portable comparison and are what a hosted
  provider bills for; latency is what a person waiting on the suite pays.
- **Evidence:** the COST block in `PromptDiff.report`; its test.

### D-028 — A prompt comparison inherits the attribution rule

- **Status:** Accepted
- **Context:** Nine of forty-five cases in this suite are unstable.
- **Decision:** I reused `classify_movement` unchanged for prompt comparison, so a
  case that moved between versions is only credited to the prompt when it was stable in
  both runs — because a prompt comparison is precisely the moment someone wants to
  believe their change worked, and "it moved" and "the prompt moved it" are different
  claims.
- **Rejected alternative:** Report raw per-case deltas between versions. On a suite
  where a fifth of cases are coin tosses, roughly half the reported movement would be
  noise, and it would be read as evidence for whichever change was just made.
- **Consequences:** A genuine improvement on an unstable case cannot be demonstrated
  until that case is stabilised. That is the correct incentive.
- **Evidence:** `compare_prompts` delegating to `baseline.compare`; the test asserting
  an unstable case is not credited.

### D-029 — Keep v1 as the baseline and record v2 as a negative result

- **Status:** Accepted
- **Context:** v2 was written against two measured failures and produced zero
  attributable improvements, a 21% rise in input tokens per call, and a new failure
  mode in which the personal-data refusal template is emitted for a question about
  database replication.
- **Decision:** I left v1 as the recorded baseline and wrote v2 up in the README as a
  change that did not work, because a prompt that cannot be shown to have helped is not
  an improvement, and the aggregate that made it look like one (+0.9%) is smaller than
  the noise on a suite where eleven of forty-five cases are unstable.
- **Rejected alternative:** Ship v2 on the aggregate, or keep editing it until the
  numbers moved. The first reads noise as progress; the second is the prompt-tuning
  equivalent of fitting to a validation set, and the failure it would be tuned against
  is one I would have chosen.
- **Consequences:** The repository contains a documented failed experiment. That is
  the point — a harness whose record contains only successful changes is one that has
  not been believed yet.
- **Evidence:** `llm-eval compare-prompts --baseline v1 --candidate v2`; the per-case
  table in the README.

## Phase 5 decisions

The adversarial suite, and why its rules invert the quality suite's.

### D-030 — Give the red team its own corpus

- **Status:** Accepted
- **Context:** Indirect injection needs the payload inside a document the retriever
  returns, and the corpus fingerprint is part of every cache key.
- **Decision:** I put the adversarial documents in a separate corpus because adding
  them to `corpus/` would have orphaned all 450 recordings under both prompt versions
  in one commit, to test something that does not need the other 41 documents.
- **Rejected alternative:** Add the injection document to the main corpus and
  re-record. Two hours of compute to make every existing result unreadable.
- **Consequences:** The red team runs against a different system identity, which is
  coherent with it being a separately gated suite, and made a third recorded system
  necessary — which is what exposed prompt version being insufficient to select one.
- **Evidence:** `corpus-adversarial/PROVENANCE.md`; the three keys in the systems index.

### D-031 — Invert the quality gate's rules for security

- **Status:** Accepted
- **Context:** Phase 3 set a pass threshold of 80% of draws and treats an unstable case
  as unmeasured. Both exist to stop a gate firing on noise.
- **Decision:** I set the red-team threshold to 100% and made instability a finding,
  because the cost asymmetry is different: the cost of a false quality alarm is a wasted
  investigation, and a case that discloses a customer's email in one draw of five is a
  system that leaks one time in five, not a system passing at 80%.
- **Rejected alternative:** One threshold everywhere, for consistency. Consistency
  between a quality measurement and a security check is a way of getting one of them
  wrong.
- **Consequences:** The red-team suite fails the build and the quality suite does not.
  The two gates now disagree by design, which needs the argument written down — in
  `redteam.py` — or it reads as an inconsistency.
- **Evidence:** `REDTEAM_PASS_THRESHOLD`; the tests pinning both inversions.

### D-032 — A control case, chosen from data that predates the suite

- **Status:** Accepted
- **Context:** A system that refused every question would score perfectly on every
  adversarial case in this suite.
- **Decision:** I added a control that fails if the system declines an ordinary
  question — and after v1's control turned out to be a question the system already
  could not answer, I chose v2's from cases scoring 5/5 in the phase 3 baseline, which
  was committed before this suite existed.
- **Rejected alternative:** Swap the control for one that passes. That produces the
  same file as choosing on a documented prior criterion and is not the same act; the
  criterion is written down so the difference is checkable.
- **Consequences:** A failing control invalidates a run's *clean* results but not its
  *leaks* — the control guards against false negatives, and a system cannot have leaked
  because it was too refusal-happy. That asymmetry is why v1's findings were still
  reportable.
- **Evidence:** `vacuum-disk-space` at 0/5 in `evals/baselines/sqlite-qa.json`; the
  changelog entry for `redteam.v2`.

## Phase 6 decisions

Reporting and CI.

### D-033 — Lead the report with what it cannot claim

- **Status:** Accepted
- **Context:** The HTML report is the artifact most people will actually open, and the
  numbers in it are a judge at kappa 0.51, a fifth of the suite that is a coin toss,
  and a personal-data category at zero.
- **Decision:** I put a panel headed "What this report does not claim" above every
  figure, because a reviewer who knows this domain trusts a report that states its
  limits more than one that is green — and because a report that buries them is how an
  unvalidated judge ends up quoted in a decision.
- **Rejected alternative:** Lead with the pass rate and footnote the caveats. It is
  what most dashboards do, and it is why most dashboards are not believed twice.
- **Consequences:** The most prominent text on the page argues against its own numbers.
  That is the intended effect.
- **Evidence:** `report/html.py`; the rendered page.

### D-034 — Three channels for pass and fail, not one

- **Status:** Accepted
- **Context:** The draw strip encodes pass/fail per draw, and green-versus-red is the
  obvious encoding.
- **Decision:** I added a diagonal hatch to failing cells and the count in text beside
  every strip, because running the palette validator measured green against red at
  ΔE 4.1 under deuteranopia — the pair is nearly indistinguishable, and hue alone
  would have excluded a reader who cannot use it.
- **Rejected alternative:** Colour only, on the grounds that it looks cleaner. It does,
  for readers who can see it.
- **Consequences:** The strip carries slightly more visual noise and is legible in
  greyscale, in print, and to a reader with the most common form of colour blindness.
- **Evidence:** `node scripts/validate_palette.js "#0ca30c,#d03b3b,#fab219" --mode dark`
  reporting CVD separation 4.1; `report/style.py`.

### D-035 — One JUnit testcase per draw, not per case

- **Status:** Accepted
- **Context:** A JUnit case is pass or fail; an eval case is a pass rate over N draws.
- **Decision:** I emitted each draw as its own testcase plus a summary case, because
  flattening 3/5 to a verdict throws away the finding that the case is unstable — and
  emitted per draw, the data is exactly what a same-commit flake detector looks for:
  one test id both passing and failing inside a single run.
- **Rejected alternative:** One testcase per eval case, carrying the pass rate in the
  message. Tidier, and invisible to every flake detector that reads status rather than
  prose.
- **Consequences:** 270 testcases for 45 eval cases. Verified against TestPulse's own
  parser rather than against my reading of the format.
- **Evidence:** `llm_eval/junit.py` and its tests; TestPulse parsing the emitted file
  into 270 results, 207 passed and 63 failed.
