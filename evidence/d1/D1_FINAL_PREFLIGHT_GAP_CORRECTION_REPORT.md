# SOCoPilot D1 — Final Preflight Gap Correction

**Verdict: PASS for source-level correction and focused regression coverage.** The candidate was reconstructed at the exact requested baseline and the five-port collision gate was added before image pulls, API builds, or runtime startup. Focused tests pass. Docker runtime validation was not performed.

## Baseline and provenance

- Required baseline: `9b58754fbd864fd7ac2c3fa442322b8bd0e31925`.
- Published corrected candidate source: commit `42a02f02e0c47ee39afeb85b3d4db2a13b0c70f0`, specifically its evidence patch `evidence/d1/D1_CORRECTED_CANDIDATE.patch`.
- The published patch checksum was verified before reconstruction: `da8c1f0317250d224bff1cc5f1b8349cb020c77da09cf4059c7ee19ea2eb3e42`.
- A detached worktree was made at the exact baseline, the published patch applied, then only the two allowed candidate implementation paths were edited for this gap correction. The original published evidence and implementation source files were not altered.

## Correction

The previous code gathered the five port values into a set, losing evidence of duplicates. Preflight now first forms a service-to-port mapping for PostgreSQL, Redis, API, Prometheus and Grafana. `validate_distinct_host_ports` groups port owners and fails with a clear `preflight` error listing the colliding port and service names. It emits no environment values or credentials. Only after successful validation does the code construct the set used by the existing published-port comparison and occupancy check.

This occurs inside Compose-model preflight, which precedes the orchestration's external image pull, API build and startup phases. Collisions cannot be deferred to `docker compose up`.

## Changed-file scope

The final candidate remains the original four-file D1 implementation plus this gap correction. The gap-specific delta is limited to:

1. `scripts/smoke_monitoring.py`
2. `tests/test_stage_d1_infra.py`

The original dependency and Compose files were not changed by this correction. The full patch is against the exact baseline and therefore also carries the already-reviewed original D1 changes in the other two files.

Corrected full-candidate SHA-256 fingerprints:

| File | SHA-256 |
|---|---|
| `backend/requirements.txt` | `f37b9df9c721e4c9273d762a6099a2e7cbece057f75dca57b2e03cbeeaf31861` |
| `docker/docker-compose.yml` | `e13329e6991461a6e49a7c5d572352f52e0bf155b4b20b05162ff71be1286ea0` |
| `scripts/smoke_monitoring.py` | `1ec25347fc221a69c7eaddb9ad47c3d3ed830369d292da2c9774652550bbc027` |
| `tests/test_stage_d1_infra.py` | `38753cc5434e0c3b3a68e46cf276ffddb434414671cc52ad6ef02d4ee305b892` |

## Added regression coverage

- PostgreSQL and Redis sharing port 5432 fails at preflight.
- PostgreSQL colliding with API port 8000 fails at preflight.
- PostgreSQL colliding with Prometheus port 9090 fails at preflight.
- A valid set of distinct overrides is accepted.
- The collision tests exercise the run orchestration and assert pull, build, and startup phases are not reached after preflight failure.

## Verification

Environment: Python 3.11.2 with a temporary external test environment containing pytest, pytest-asyncio and PyYAML.

- **REPRODUCED:** `python -m pytest -q -rs tests/test_stage_d1_infra.py -p no:cacheprovider` — **249 passed, 4 skipped, 0 failed, 0 errors**.
- Skips: promql-parser unavailable; Prometheus endpoint not configured; PowerShell grammar unavailable for two tests.
- **REPRODUCED PASS:** `python -m compileall -q scripts/smoke_monitoring.py tests/test_stage_d1_infra.py`.
- **REPRODUCED PASS:** `git diff --check 9b58754fbd864fd7ac2c3fa442322b8bd0e31925 -- scripts/smoke_monitoring.py tests/test_stage_d1_infra.py`.
- **Not performed:** Docker Compose runtime/config validation, image pulls/builds, container startup, or local Docker/WSL/OpenCode interaction. No runtime claim is made.

## Updated patch artifact

`D1_FINAL_PREFLIGHT_GAP_CANDIDATE.patch` is the complete unified candidate patch against baseline `9b58754fbd864fd7ac2c3fa442322b8bd0e31925`.

- Size: 58,858 bytes.
- SHA-256: `cc64f645eb552ab2ba92218c6599a3f1dd9e1a63802b66bfe3cd2bc88b4a947c`.

The existing `D1_CORRECTED_CANDIDATE.patch` and its published evidence copy remain unchanged; their earlier checksum applies to the pre-collision-guard candidate only.

## Remaining limitations and disposition

The code-level correction and regression behavior are verified, but no Docker daemon was used. As required, no Docker runtime validation is claimed. The two updated artifacts are exported in this Arena workspace; they were not committed or pushed, and no PR was created or updated. This follows the assigned-branch restriction and avoids publishing an implementation update without authorization.

**Recommendation:** Ready for independent source review and subsequent authorized local OpenCode validation; not a Docker runtime certification.
