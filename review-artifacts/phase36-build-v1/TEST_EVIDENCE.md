# Phase 3.6 Test Evidence

## Correction candidate

Candidate worktree: `/home/samrat/socopilot-phase36-json-parser-escape-fix-worktree`
Candidate branch: `fix/phase36-json-parser-escape-fix-20261222`
Required base: `b315647e1205f771bb989d0bd6ee5098b8b7ff5f`

### Inherited baseline evidence (not run on this candidate)

The following results are retained from the earlier Antigravity baseline report (implementation commit `927dd33f8a09171773ca1bcbf1d6536cf5f308ac`, based on `823f4e13c15bc5fcf8550ce2e13280c3c61a5300`). They do not establish results for this correction candidate.

| Check | Command | Result |
|---|---|---|
| Package decode, hash, count, component comparison | `python3 test_summary.py` and local Python byte comparison | Reported PASS in inherited baseline evidence; not rerun for this candidate |
| `build.ps1` template vs generated launcher | Python placeholder-substitution comparison | Reported PASS in inherited baseline evidence; not rerun for this candidate |

### Checks performed on this correction candidate

| Check | Method | Result |
|---|---|---|
| Backslash source scan | Python 3 static scan of the canonical parser for literal single-quoted two-backslash character comparisons | PASS (none found) |
| Number grammar implementation scan | Python 3 static scan of the parser for `TryParse`/`invalid_number_value` | PASS (none found) |
| Parent JSONL control-flow check | Python 3 static source check from `Invoke-P36ParseParentJsonl` through `$parsedObjects` to protocol classifications and normal batch-failure reporting | PASS |
| Mixed-batch regression assertion source check | Python 3 static check that the protocol suite asserts no accepted records and retains parse errors for a mixed invalid batch | PASS (assertion present; suite not executed) |
| Whitespace/error check | `git diff --check` and `git diff --cached --check` | PASS (exit 0) |

The mixed valid/invalid batch regression was added to `tests/protocol-suite.ps1`; that suite has not been run on this candidate.

## Not established / pending

- Current candidate package rebuild and launcher equivalence have **not been established**.
- Windows PowerShell 5.1 x64 runtime validation, including `tests/protocol-suite.ps1` and `tests/validate.ps1`, has **not been performed**.
- Package integration is **pending OpenCode validation**.
- Deterministic PowerShell `build.ps1` rebuild, launcher tamper/old-version rejection, and production fail-closed Parent/Child launcher runs have not been performed on this candidate.

No candidate runtime or integration test is claimed as passed.
