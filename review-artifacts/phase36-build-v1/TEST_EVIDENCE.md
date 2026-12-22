# Phase 3.6 Test Evidence

Candidate implementation commit: `927dd33f8a09171773ca1bcbf1d6536cf5f308ac`
Base: `823f4e13c15bc5fcf8550ce2e13280c3c61a5300`

## Run by Antigravity (Linux, Python 3.14.4)

| Check | Command | Result |
|---|---|---|
| Package decode, hash, count, component comparison | `python3 test_summary.py` and local Python byte comparison | PASS |
| `build.ps1` template vs generated launcher | Python placeholder-substitution comparison | PASS |
| Whitespace/error check | `git diff --check` | PASS (exit 0) |

These checks do not substitute for Windows PowerShell 5.1 runtime validation.

## NOT RUN / BLOCKED locally

- Windows PowerShell 5.1 x64 parser/runtime suites (`tests/protocol-suite.ps1`, `tests/validate.ps1`) — no Windows PowerShell 5.1 runtime in this Linux environment.
- PowerShell `build.ps1` deterministic rebuild and launcher tamper/old-version rejection — pending OpenCode.
- Production fail-closed Parent/Child launcher runs — pending OpenCode.

No claim is made that the full synthetic suite passed.
