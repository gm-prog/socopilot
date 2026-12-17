# SOCoPilot D1 — Volume and Port Configuration Corrections

**Date:** 2026-12-17  
**Verdict: PASS** — corrections are isolated, focused regression tests pass, and the corrected candidate is ready for independent review and subsequent local validation. No Docker runtime is claimed.

## 1. Original candidate integrity

The original evidence patch was retrieved from evidence commit `b1c0ad3604b44167683272ebaa3a77f1aa5ee084`; its parent is the required baseline `9b58754fbd864fd7ac2c3fa442322b8bd0e31925`. Its SHA-256 was verified before edits:

`2561e206361ce8e3e643bdc5e2cb0cf4653d3655394fdaba07413e529995dc3e`

It applied to the exact detached baseline. All original candidate fingerprints matched the manifest before correction:

| Original file | Original candidate SHA-256 | Verified |
|---|---|---|
| `backend/requirements.txt` | `f37b9df9c721e4c9273d762a6099a2e7cbece057f75dca57b2e03cbeeaf31861` | PASS |
| `docker/docker-compose.yml` | `cd301f7197b0055fa8264d01bc0b84a5722d2068b6203e1f64c3e49014223e10` | PASS |
| `scripts/smoke_monitoring.py` | `bc4e856a5d8767ae9db72c330fcfd4b289d5b5d1ca25e975c40d7315ca4a8917` | PASS |
| `tests/test_stage_d1_infra.py` | `2d6865fcbadf4c56d8023b54e070b36b632b830207ce501f57e4bd7bc01c76b2` | PASS |

Original patch and artifacts were not modified. The corrected tree is a separate detached worktree rooted at the same baseline; the original four-file candidate is the starting point.

## 2. Finding A — image identity separated from runtime project identity

The original cause was a derived image name (`<project>-api:latest`) coupled to an explicit project name. Since cleanup intentionally retained volumes, later use of that same explicit project name could bind old `postgres_data`, `prometheus_data`, and `grafana_data` volumes.

The correction adds a Compose API `image` interpolation (`SOCOPILOT_API_IMAGE`) and CLI `--api-image`. The harness chooses an explicit image if supplied; otherwise it uses the generated runtime project's `<unique-project>-api:latest` name. It passes the selected image through the environment of every Compose subprocess, checks that the rendered API image agrees with the selection, and inspects the selected image in skip-build mode. Thus a prebuilt image can be reused with a newly generated project name, while normal build naming remains unique per run.

The project ownership preflight now checks Docker Compose project labels on containers, networks **and volumes**. Any such existing resource rejects the selected project before image pull/build/start. This catches retained volumes even if the previous containers and network were removed. It does not remove or reuse them. Existing named volumes are preserved by cleanup: `docker compose down --remove-orphans` is project-scoped and never includes `--volumes`/`-v`; no prune, image removal, or global cleanup was introduced. New Compose project identities scope new named volumes.

A selected `--api-image` is an explicit user choice. In skip mode it must exist locally or preflight fails before startup. In build mode Compose builds under that image reference. Runtime project name remains independently generated unless `--project-name` is explicitly selected; if that selected project has any labeled resource, preflight refuses to proceed.

## 3. Finding B — one authoritative effective port configuration

The harness now takes host port values from `docker compose config --format json`, i.e. the exact rendered model Compose will use. For PostgreSQL, Redis, and Grafana it parses and validates the rendered published ports, then derives expected published-port checks and the Grafana host URL from those values. Compose retains the original defaults: PostgreSQL 5432, Redis 6379, Grafana 3001; container ports (5432, 6379, 3000) are unchanged. API and Prometheus host mappings remain 8000 and 9090. API and Prometheus URLs remain fixed to those unchanged ports. Database and Redis container-to-container URLs remain `postgres:5432` and `redis:6379`.

**Precedence:** Docker Compose's resolved model is authoritative. Compose itself resolves `--env-file` values and shell-exported variables; exported shell variables take precedence over values from the specified env file. The harness does not independently parse dotenv syntax or require a second manually synchronized port list. A shell-only override, env-file-only override, or a shell override of an env-file value is reflected by the rendered model and subsequently used by preflight and host URLs. Compose rendering/port validation occurs before any pull/build/start mutation. Invalid values are rejected by Compose interpolation or the port validator before those mutations; the existing early validation of invalid exported values remains in place. Configuration diagnostics suppress the rendered model, so secrets are not printed.

## 4. Changed files and corrected fingerprints

Only these four implementation files differ from the original baseline candidate:

| File | Corrected SHA-256 |
|---|---|
| `backend/requirements.txt` | `f37b9df9c721e4c9273d762a6099a2e7cbece057f75dca57b2e03cbeeaf31861` |
| `docker/docker-compose.yml` | `e13329e6991461a6e49a7c5d572352f52e0bf155b4b20b05162ff71be1286ea0` |
| `scripts/smoke_monitoring.py` | `bb83c0a4f986a1ce3a45bfb8c21820b4c6ab4804985c840b5bd95a69c3e4aa2f` |
| `tests/test_stage_d1_infra.py` | `249cbce5059d4cacc911df65084e6d848f8c287f9284ae8122a85cee8218ab33` |

**Corrected patch SHA-256:** `da8c1f0317250d224bff1cc5f1b8349cb020c77da09cf4059c7ee19ea2eb3e42`  
**Complete unified diff:** [`D1_CORRECTED_CANDIDATE.patch`](D1_CORRECTED_CANDIDATE.patch), generated against baseline `9b58754fbd864fd7ac2c3fa442322b8bd0e31925`.

The original patch checksum remains unchanged and refers only to the original evidence patch; it must not be confused with the corrected patch checksum above.

## 5. Tests and static checks

A fresh environment outside the candidate repository was created with Python 3.11.2. Installed only test tooling (`pytest`, `pytest-asyncio`, `PyYAML`); no repository dependency declaration or lockfile was changed.

Command:

```text
python -m pytest -q -rs tests/test_stage_d1_infra.py -p no:cacheprovider
```

**REPRODUCED: 245 passed, 4 skipped, 0 failed, 0 errors.** Skips: missing `promql-parser`; no configured Prometheus endpoint; no PowerShell grammar for two parser tests. Four new regression tests cover stale-volume rejection, cleanup preserving volumes, explicitly selected API image independence from project identity, selected image environment propagation, and Compose-rendered port authority. Existing missing-image checks continue to fail closed. Existing deployment/health/timeout coverage remains in the same focused suite.

Also **REPRODUCED PASS**:

```text
python -m compileall -q scripts/smoke_monitoring.py tests/test_stage_d1_infra.py
git diff --check 9b58754fbd864fd7ac2c3fa442322b8bd0e31925 -- backend/requirements.txt docker/docker-compose.yml scripts/smoke_monitoring.py tests/test_stage_d1_infra.py
```

## 6. Regression review and limitations

- **CONFIRMED by source/tests:** project ownership includes volume labels; stale selected projects fail preflight; selected API image is applied to Compose build/runtime and inspected for reuse; no volume deletion occurs; host-port validation uses the Compose-rendered model; internal URLs remain on container service ports.
- **REPRODUCED:** focused tests and static checks above.
- **BLOCKED / not attempted by design:** Docker Compose config execution and all Docker runtime actions. The environment has no Docker executable/daemon access for this task. No images were pulled/built, no containers started/stopped, no volumes modified, and no local WSL/OpenCode or user Docker resource was accessed.
- This correction preserves D1's separated external image pull, API build, and build-free startup phases; the prebuilt API image reuse architecture remains, now decoupled from runtime project naming. It does not resolve the separate worker remediation item, prove worker-backed readiness, or claim full SOCoPilot production readiness.
- No remote publication, PR update, or merge occurred. Per the session's fixed-branch constraint, no new branch was created or switched to; the corrected candidate was validated in the detached temporary baseline worktree. The report and patch are deliverables in the current Arena workspace.

## 7. Recommendation

**PASS.** The corrected implementation is ready for ChatGPT's independent review and subsequent local OpenCode validation. This is not a Docker runtime certification; local validation should be performed by the authorized local operator after the independent review.
