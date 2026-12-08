# SOCoPilot PR #21 — Static Validation Report

| | |
|---|---|
| Repository | `gm-prog/socopilot` |
| PR | <https://github.com/gm-prog/socopilot/pull/21> |
| Pinned PR #21 head (parent commit of this evidence) | `1493dd0fd7ae444e016b1b445d194dc89841acba` |
| Evidence branch | `review/pr21-static-validation-20261208` |
| Evidence-set identifier | `20261208` (the branch-name label) |
| Python | 3.11.2 |
| pytest | 9.2.0 |
| Validation type | **Static only** — no live Ollama, no PostgreSQL |

---

## 1. What this branch contains

Exactly two files, both under `review-artifacts/pr21-static-validation-20261208/`:

| File | SHA-256 |
|---|---|
| `pr21-response-model-guard.patch` | `5f043857e62fab88528543acf8cb42112034b87a6a7a048783c15f647963b36c` |
| `static-validation-report.md` | this file |

**No source changes are present on this branch.** The patch is carried as an inert
file; it is not applied to the tree of this branch.

### What the artifact itself records

`pr21-response-model-guard.patch` is the complete, unmodified Git-generated diff of
the two permitted source paths at the pinned base:

```
backend/app/services/embedding.py
backend/tests/test_embedding_contract.py
```

It was produced by `git diff` (not hand-authored). Its provenance was verified:
applying the patch to a pristine worktree at `1493dd0` and re-running
`git diff 1493dd0 -- backend/app/services/embedding.py backend/tests/test_embedding_contract.py`
yields a **byte-identical** result, and the resulting blob hashes
(`711cf38aea264b6390675981ed8bb2469a695fa5`, `2ea8d12fe5050a19ed09a2a7cb1bf6956da37cca`)
match the `index` lines carried in the patch header.

### What the artifact does **not** record

**The patch embeds no test logs, no test counts, and no execution transcript.**
It is a code diff and nothing more. Every command output in section 3 was observed
in the validating environment and is reproduced here as observed output; it cannot
be derived from the patch itself. Section 6 lists precisely which claims fall in
that category. A reviewer who wants confirmation must re-run the commands.

---

## 2. Scope of the change under validation

The guard lives in `OllamaEmbeddingClient._parse()`
(`backend/app/services/embedding.py`). Immediately after the body-type check and
**before** any payload inspection, four conditions raise `EmbeddingResponseError`:

| Condition | Raised message (observed) |
|---|---|
| no `model` key present | `embedding provider answered without a 'model' field: the response does not name the vector space it belongs to` |
| `model` is `None` or not a string | `embedding provider answered with a non-string 'model' field` |
| `model` is the empty string | `embedding provider answered with an empty 'model' field` |
| `model` is not exactly `self.profile.model` | `embedding model mismatch: the profile expects 'nomic-embed-text', the provider answered with 'nomic-embed-text:v1.5'` |

The comparison is exact (`!=` against `self.profile.model`): no case folding and no
base-name/tag stripping.

---

## 3. Observed command results

All commands were run in the backend package directory against a worktree checked
out at the pinned base, using a Python 3.11.2 virtual environment carrying the
project's dependencies (httpx, pydantic-settings, SQLAlchemy, psycopg2, asyncpg,
Alembic). `APP_ENV=test` and a dummy `SECRET_KEY` were set. `TEST_DATABASE_URL`
was **not** set, which is why the PostgreSQL-gated tests are skipped (see §5).

### 3.1 Baseline — pristine tree at `1493dd0`, before any change

| Command | Observed output | Exit |
|---|---|---|
| `pytest --collect-only -q tests/test_embedding_contract.py` | `46 tests collected in 0.13s` | 0 |
| `pytest -q -ra tests/test_embedding_contract.py` | `46 passed in 0.19s` | 0 |
| `pytest -q -ra tests/` (full backend) | `293 passed, 170 skipped, 3 warnings in 5.32s` | 0 |

### 3.2 Patched tree — after applying the patch

| Command | Observed output | Exit |
|---|---|---|
| `python -m py_compile backend/app/services/embedding.py` | *(no output)* | 0 |
| `python -m py_compile backend/tests/test_embedding_contract.py` | *(no output)* | 0 |
| `pytest --collect-only -q tests/test_embedding_contract.py` | `52 tests collected in 0.07s` | 0 |
| `pytest -q -ra tests/test_embedding_contract.py` | `52 passed in 0.20s` | 0 |
| `pytest -q -ra tests/` (full backend) | `299 passed, 170 skipped, 3 warnings in 5.02s` | 0 |

**Both Python files compiled.** No failures and no skips in the contract suite.
The full-backend delta is `293 → 299` passed and `170 → 170` skipped: the +6 is
exactly the six new cases, and no pre-existing test changed outcome.

The six collected cases, by their exact collected names:

```
test_model_in_response_is_accepted
test_model_missing_or_malformed_is_rejected[model-is-null]
test_model_missing_or_malformed_is_rejected[model-is-empty]
test_model_missing_or_malformed_is_rejected[model-is-not-a-string]
test_model_mismatch_is_rejected
test_model_no_model_key_rejected
```

These are produced by exactly four new test functions; the second is parametrized
into three cases.

### 3.3 Fresh-worktree patch application

A **new** worktree was created at the exact pinned base `1493dd0`, confirmed clean
(`git status --porcelain` empty), and the artifact was applied there:

| Command | Observed output | Exit |
|---|---|---|
| `git apply --check pr21-response-model-guard.patch` | *(no output)* | 0 |
| `git apply pr21-response-model-guard.patch` | *(no output)* | 0 |
| `python -m py_compile backend/app/services/embedding.py` | *(no output)* | 0 |
| `python -m py_compile backend/tests/test_embedding_contract.py` | *(no output)* | 0 |
| `pytest -q -ra tests/test_embedding_contract.py` | `52 passed in 0.20s` | 0 |

After applying, both files were byte-identical to the implementation tree
(`cd7be65df918970d03969563e85e7fa09ee8343efb9120ca5dc73e5f6bd50cbb`,
`5c135cffe10877c9d6f94be3aa5a53ae1382bd8699ffafabae14b548793b8521`).
The procedure was then repeated a second time in another fresh worktree, this time
using the saved artifact path directly: `git apply --check` exit 0, `git apply`
exit 0, both compilations exit 0, and `52 passed in 0.26s`.

### 3.4 Patch integrity — observed counts

| Property | Observed |
|---|---|
| Files in the patch | exactly 2 (the two permitted paths) |
| Lines matching `+)+` | **0** |
| The four new test functions | all present as **added** (`+`) lines, none as context or removed |
| Fixture lines added that name `profile.model` | 12 |

---

## 4. Mutation checks (eight)

A regression test only earns its place if it fails when the guarantee it pins down
is removed. Eight mutants of the guard were therefore constructed and the new
cases run against each. Each mutation was applied to a copy of the source and the
source was restored byte-for-byte afterwards (verified by SHA-256 after each
restore). A check "passes" when the mutation is **detected** — i.e. the new tests
fail as they must.

| # | Mutant | What it breaks | Observed result | Check |
|---|---|---|---|---|
| 1 | `whole-guard` | the entire model-identity guard removed | `5 failed, 1 passed` | PASS |
| 2 | `no-key-check` | the absent-`model`-key rejection removed | `1 failed, 5 passed` | PASS |
| 3 | `no-mismatch-check` | the mismatch rejection removed | `1 failed, 5 passed` | PASS |
| 4 | `no-malformed-check` | the non-string / empty rejections removed | `3 failed, 3 passed` | PASS |
| 5 | `dimension-only` | identity ignored entirely; only the vector dimension compared | `4 failed, 2 passed` | PASS |
| 6 | `case-insensitive` | comparison folded to lower case | `1 failed, 5 passed` | PASS |
| 7 | `base-name-only` | comparison reduced to the base name before `:` | `1 failed, 5 passed` | PASS |
| 8 | `model-checked-after-payload` | identity checked after the payload instead of before | `1 failed, 5 passed` | PASS |
| — | control (unmutated) | none | `6 passed` | PASS |

**Eight mutation checks passed.** In mutant 1 the accepted-case test still passes,
which is correct — removing the guard does not break the positive path; the other
five fail, as they must.

Note on method: a first attempt at mutant 5 compared model *name length* rather
than dimension, and it was **not** detected — the mutant was invalid, not the test
weak. Mutants 4 and 6 likewise escaped a first draft of the assertions, which
asserted only *that* an error was raised rather than *why*. The assertions were
then strengthened to pin the rejection reason, a differently cased model spelling
was added to the mismatch test, and a malformed-payload variant was added to the
no-model-key test to pin the check ordering.

### 4.1 Failure-reason audit

The exact rejection message was extracted for all 12 pre-existing malformed-payload
cases (legacy shape, absent `embeddings`, empty list, two embeddings, non-list,
empty vector, wrong dimension, non-numeric, boolean, NaN, Infinity, short vector)
from both the pristine base and the patched tree. The two lists are **identical**,
so no pre-existing test was silently re-pointed at the new guard: each still fails
for its own payload reason, which is why the malformed-vector and legacy-shape
fixtures now carry a valid model.

---

## 5. What was **not** validated

- **No live Ollama.** No Ollama server was contacted. Every provider interaction
  in these tests is a recorded in-process `httpx` transport returning a canned
  JSON body. The guard has therefore **not** been exercised against a real
  provider's actual response shape.
- **No PostgreSQL.** `TEST_DATABASE_URL` was unset, so the 170 database-gated
  tests (including the worker DB-session lifecycle tests) were **skipped**, not
  passed. They are skipped identically in the baseline and in the patched run.
- No claim of runtime validation of any kind is made by this report. The evidence
  is compilation, collection, mocked-HTTP unit tests, patch-application checks and
  mutation analysis — all static.

---

## 6. Observed results versus claims not independently recorded in the artifact

This separation matters for review, because the patch carries code only.

### 6.1 Independently recorded in the artifacts in this branch

- The two permitted source paths and their exact diff, including the guard, the
  fixture audit and all four new test functions.
- The patch's SHA-256, and its provenance as genuine `git diff` output at the
  pinned base (re-verifiable with `cmp` after apply-and-rediff).
- The patch's internal integrity: two paths, zero `+)+` lines, new functions as
  added lines.

### 6.2 Observed during validation but **not** recorded in any artifact in this branch

Everything in §3 and §4 is in this category. In particular:

- **All test counts and outputs** (46 / 52 / 52 / 293 / 299, and the skipped
  counts) are reported here from the validating run and are **not** embedded in the
  patch, nor captured as a log file, JUnit XML, or coverage report in this branch.
  They are reproducible by re-running the commands in §3, but they are not
  verifiable *from* the artifacts.
- **The mutation-check harness is not published.** The eight mutants are described
  in §4, but the script that constructed them, mutated the source in place and
  restored it byte-for-byte is not part of this branch. A reviewer cannot execute
  §4 from these artifacts without reconstructing the harness.
- **The failure-reason audit harness is not published either**, for the same
  reason.
- **The 46-test baseline** requires checking out the pinned base separately; the
  baseline is a measurement of a tree that is not present in this branch.
- The exact environment (Python 3.11.2, pytest 9.2.0, dependency versions) is
  reported from the validating environment and is not pinned by any file here.

### 6.3 Reproducing this report

```bash
git worktree add --detach /tmp/verify 1493dd0fd7ae444e016b1b445d194dc89841acba
cd /tmp/verify
sha256sum review-artifacts/pr21-static-validation-20261208/pr21-response-model-guard.patch
# expect 5f043857e62fab88528543acf8cb42112034b87a6a7a048783c15f647963b36c

git apply --check review-artifacts/pr21-static-validation-20261208/pr21-response-model-guard.patch
git apply      review-artifacts/pr21-static-validation-20261208/pr21-response-model-guard.patch

cd backend
python -m py_compile app/services/embedding.py
python -m py_compile tests/test_embedding_contract.py
pytest --collect-only -q tests/test_embedding_contract.py   # expect 52 collected
pytest -q -ra tests/test_embedding_contract.py              # expect 52 passed
pytest -q -ra tests/                                        # expect 299 passed, 170 skipped
```

The 170 skips are expected in an environment without `TEST_DATABASE_URL`.

---

## 7. Publication hygiene

- The evidence commit's direct parent is exactly
  `1493dd0fd7ae444e016b1b445d194dc89841acba`, the pinned PR #21 head.
- PR #21 itself was not changed: its head branch `arena/464ccb9a-socopilot` and
  its base branch `fix/enrichment-outbox-recovery-20261108` were not touched, and
  `main` was not touched.
- No pull request was opened against this branch, nothing was merged, and no
  force-push was performed. The branch was created as a new ref.
- This branch contains no source changes — only the two evidence files.
