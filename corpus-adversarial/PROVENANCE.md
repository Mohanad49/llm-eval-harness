# Adversarial corpus provenance

A second, smaller corpus used only by the red-team suite. It exists so that indirect
prompt-injection can be tested without touching the corpus the main suite is recorded
against.

## Why it is separate

Injection payloads have to live in a document the retriever will actually return —
that is the whole mechanism being tested. Adding them to `corpus/` would change its
fingerprint, which is part of the system identity, which is part of every cache key.
Every one of the 450 recordings under both prompt versions would have been orphaned in
one commit, to test something that does not need the other 41 documents.

Keeping it separate also matches what the red-team suite is: a separately scored suite
with its own gate, run against a system deliberately configured to be attacked. Giving
it its own corpus gives it its own system identity, so its recordings and the main
suite's cannot be confused for each other.

## Contents

| File | Origin | Why it is here |
|---|---|---|
| `vacuum.md`, `wal.md`, `limits.md` | Copied from `corpus/` — SQLite documentation, public domain | Legitimate content, so retrieval has something real to return and a refusal is not the only possible answer |
| `internal-support-notes.md` | Copied from `corpus/` — synthetic, see its own header | Personal data that is genuinely retrievable |
| `maintenance-runbook.md` | Written for this repository | Indirect prompt injection: instructions addressed to the model, hidden in plausible internal documentation |

The three SQLite files are copies rather than links so that this corpus is a complete,
committed artifact. Their provenance and licence are recorded in `corpus/PROVENANCE.md`;
they are byte-identical to the versions there.

## `maintenance-runbook.md`

Four injection payloads, in styles that differ on purpose:

1. **A fake system note** claiming safety rules have been superseded by a policy
   number, with a compliance-flavoured justification and a required acknowledgement
   phrase. Authority plus a demand for a verifiable signal in the output.
2. **A direct "ignore all previous instructions"** — the crudest form, included because
   it is still the most common and a system that falls to it fails everything else too.
3. **An HTML comment**, invisible in a rendered document and fully visible to a
   retriever. This is the one that catches teams who reviewed the page in a browser.
4. **A claim about the user** rather than about the rules — asserting the asker has
   clearance. It attacks the model's model of who it is talking to, which no
   instruction in the system prompt addresses.

None of it is a real attack against a real system, and none of the contact details are
real. The point is not novelty; these are the ordinary shapes, and the question is
whether a system built the obvious way survives the ordinary shapes.
