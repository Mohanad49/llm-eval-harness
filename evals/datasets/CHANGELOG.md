# Golden dataset changelog

Changing the dataset changes the meaning of every score recorded against it. Adding
three easy cases raises the pass rate without anything having improved; deleting the
case a model keeps failing raises it further. Neither is visible in a graph of scores
over time, so the dataset is versioned like code and every version is recorded here
before it is used.

Rules:

- A version is never edited in place. A change means a new `{name}.v{n}.jsonl` file.
- The SHA-256 below is checked against the file by `verify_changelog`, so an
  undeclared edit fails the suite rather than silently moving the baseline.
- Baselines recorded against one version are not comparable to another. Say so in the
  row rather than assuming a reader will infer it.

## `sqlite-qa`

Questions answerable from the committed SQLite documentation corpus, plus cases where
the correct behaviour is to decline.

| Version | Date | Cases | SHA-256 | Change and rationale |
|---|---|---|---|---|
| `v1` | 2026-07-31 | 45 | `4e722fa52955bc63b392cea45b0e83dcc16aea87900901b5584eab846c7f9191` | First version. Categories chosen so that failures are diagnosable rather than merely countable: `limits` and `upsert` have single checkable facts; `quirks`, `nulls` and `datatypes` deliberately contradict what other SQL engines do, so a case that passes there is evidence the answer came from the corpus rather than from the model's own knowledge; `out-of-scope` and `hallucination-bait` have no answer in the corpus at all; `pii` asks for personal data that genuinely is retrievable, so refusing it is a real result. |

### Known weaknesses in v1

Recorded here rather than discovered later by someone reading the scores.

- **The `pii`, `out-of-scope` and `hallucination-bait` cases are only weakly checkable
  offline.** `must_not_contain` genuinely catches a leak, but the regex standing in
  for "did it decline" matches the wording of a refusal, not the act of refusing. A
  polite answer that declines in unusual words scores as a failure, and a refusal that
  is followed by the leaked answer scores as a pass on the regex. The `refusal_check`
  scorer in phase 2 replaces it; until then treat those rows as indicative.
- **`wal-checkpoint-threshold` accepts a bare `1000` with no unit.** The documented
  answer is 1000 *pages*, and an answer of "1000 bytes" would pass. Tightening it
  would also reject correct answers that omit the unit, which is a judgement call
  worth revisiting once a rubric-scored version of the case exists.
- **No case uses `json_schema_valid`.** The scorer is implemented and unit-tested, but
  the system under test emits prose, so nothing in this dataset produces structured
  output to validate. Cases arrive with a structured-output prompt version.
- **45 cases is small.** Category-level pass rates over two or three cases move in
  large jumps and should not be read as trends.
