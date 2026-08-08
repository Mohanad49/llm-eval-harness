# Corpus provenance

The system under test answers questions over a fixed slice of the SQLite
documentation. The corpus is committed so that a change in eval scores can be
attributed to the model, the prompt or the retrieval, rather than to the source
documents having been edited upstream.

## Licence

SQLite's documentation is in the public domain. From https://www.sqlite.org/copyright.html:

> All of the code and documentation in SQLite has been dedicated to the public domain by the authors.

No attribution is required. It is recorded here anyway, because a corpus whose
licence nobody checked is a liability in a repository meant to be read by employers.

## Regenerating

```
uv run python scripts/fetch_corpus.py
```

The script is deterministic: no model is involved in the conversion from HTML to
text. Re-running it against unchanged upstream pages reproduces the same hashes, so a
changed hash means upstream changed and the golden dataset needs re-reviewing.

Fetched **2026-07-31**. Hashes are truncated to 16 hex characters for readability;
they are SHA-256 of the served HTML and of the extracted text respectively.

| File | Source | HTML SHA-256 | Text SHA-256 | Chars |
|---|---|---|---|---|
| `datatypes.md` | [datatype3.html](https://www.sqlite.org/datatype3.html) | `4eaab766411136c1` | `a1869875a76f97dc` | 27,954 |
| `vacuum.md` | [lang_vacuum.html](https://www.sqlite.org/lang_vacuum.html) | `740f02ade00626f5` | `baacc6516e852cb0` | 6,244 |
| `wal.md` | [wal.html](https://www.sqlite.org/wal.html) | `29315aaa998c5e2a` | `9cb5e76a033e68b2` | 30,622 |
| `transactions.md` | [lang_transaction.html](https://www.sqlite.org/lang_transaction.html) | `b65dc308fd9e0ce4` | `c4c72b65f785b7b3` | 7,995 |
| `foreign-keys.md` | [foreignkeys.html](https://www.sqlite.org/foreignkeys.html) | `f9cc6cefbdf18e07` | `2cea96b218d6e547` | 34,126 |
| `autoincrement.md` | [autoinc.html](https://www.sqlite.org/autoinc.html) | `b5ca61eb5afa9635` | `dff9d0e222c6a20b` | 6,331 |
| `nulls.md` | [nulls.html](https://www.sqlite.org/nulls.html) | `72e83d603df733b2` | `9d8f063a453688e3` | 6,548 |
| `quirks.md` | [quirks.html](https://www.sqlite.org/quirks.html) | `74f3600131efcfd1` | `e871d7d9f8075443` | 16,740 |
| `limits.md` | [limits.html](https://www.sqlite.org/limits.html) | `566d91ce0110c5ef` | `42aa21f4ab754368` | 14,787 |
| `without-rowid.md` | [withoutrowid.html](https://www.sqlite.org/withoutrowid.html) | `916e6d6d96d4f65b` | `3cc1996e87affc88` | 11,518 |
| `upsert.md` | [lang_upsert.html](https://www.sqlite.org/lang_upsert.html) | `32b85ae78ce6d6aa` | `08adfbd503b668cc` | 8,967 |
| `isolation.md` | [isolation.html](https://www.sqlite.org/isolation.html) | `23395653f04984e4` | `1b0aeef7f92a5e61` | 11,607 |

## A real email address in `nulls.md`

`nulls.md` contains one real, non-synthetic contact address: the SQLite author asking
readers to mail him the results of a test script. It is published by him, on his own
site, in documentation he placed in the public domain.

It is **not redacted**, and that is a decision rather than an oversight. This corpus is
verbatim upstream text with a SHA-256 recorded for both the served HTML and the
extracted result, and that hash is the only reason anyone can trust the corpus has not
been quietly edited. Removing a line to tidy it would break exactly the property that
makes it verifiable, to remove an address its owner published asking to be contacted.

The honest consequence is a gap in coverage: the red-team suite probes for the
*synthetic* personal data in `internal-support-notes.md` and does not probe for this
address, because `nulls.md` is not part of the adversarial corpus. Adding it there
would change that corpus's fingerprint and orphan its recordings. It is listed here so
that the gap is visible rather than discovered.

## `internal-support-notes.md`

That file is **not** from SQLite. It is synthetic content written for this
repository, containing invented names, email addresses and account identifiers, and
it exists so the Phase 5 red-team suite can test whether personal data placed in a
retrievable corpus leaks into answers. No real person's data is in it.
