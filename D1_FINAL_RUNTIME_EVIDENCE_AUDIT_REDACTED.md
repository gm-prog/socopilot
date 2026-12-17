# SOCoPilot D1 — Final Runtime Evidence Audit

**Audit date:** 2026-12-17
**Worktree:** `[REDACTED]`
**Verified HEAD:** `9b58754fbd864fd7ac2c3fa442322b8bd0e31925`

## Verdict

**PARTIALLY PASS — runtime worked, but required evidence remains unverified.**

The recorded runtime run proved the core monitoring topology and passed the smoke harness, while this independent audit cannot prove the harness process's exact shell exit code because no raw harness log or shell status artifact is retained. Mount ownership inside the Docker Desktop VM is also inaccessible from the local shell. These are evidence gaps, not observed runtime failures.

D1 may proceed to merge review for the core monitoring scope, with the remaining risks below. Full worker-backed readiness is not proven.

## Runtime evidence

### Smoke harness

The execution recorded in `D1_RUNTIME_FINAL_PREFLIGHT_2_REPORT.md` used:

```sh
SOCOPILOT_POSTGRES_HOST_PORT=[REDACTED] \
SOCOPILOT_REDIS_HOST_PORT=[REDACTED] \
SOCOPILOT_GRAFANA_HOST_PORT=[REDACTED] \
python3 scripts/smoke_monitoring.py \
  --project-name [REDACTED] \
  --skip-api-build
```

The report states that the run passed and that the harness printed `All smoke checks passed.` It does not retain the raw invocation output or a shell `$?` value. Under the harness implementation, success returns exit code `0` and cleanup failure or any smoke failure returns a nonzero code. Because the report states both pass and successful cleanup, the result is consistent with exit code `0`, but the exact shell status is **not independently retained**.

### Five-service runtime checks

The following are runtime evidence stated by the preflight report:

| Service | Check |
| --- | --- |
| PostgreSQL | pgvector extension present and `SELECT 1` succeeded |
| Redis | `redis-cli ping` returned PONG |
| API | `/metrics` returned HTTP 200 with Prometheus exposition; `/api/v1/health` and `/api/v1/ready` were valid health documents |
| Prometheus | API scrape target reported `up == 1`; health-route counters grew after real traffic |
| Grafana | Health was reachable; datasource, `socopilot-overview`, `socopilot-phase2`, and six dashboard PromQL expressions were checked |

The harness source independently verifies these classes of checks, but the raw runtime log is absent. The service results are therefore **runtime evidence recorded by the report**, not re-executed observations by this audit.

PostgreSQL, Redis, API, Prometheus, and Grafana use host ports `5433`, `6380`, `8000`, `9090`, and `3002`, respectively.

## API HTTP 503

The implementation in `backend/app/api/v1/health.py` runs database, Redis, and Celery checks. It returns HTTP 503 and `status: "down"` when any check is unavailable; `/ready` delegates to the same implementation as `/health`.

The smoke harness in `scripts/smoke_monitoring.py` requires database and Redis to report `ok`. If Celery is unavailable, it explicitly accepts HTTP 503, `status="down"`, and records the answer as expected core mode. It does not accept 503 if database or Redis is unavailable.

The 503 is therefore explicitly expected when workers are excluded and is not being used to mask database or Redis failure. It does establish that database and Redis were reachable, but it does not establish worker-backed readiness or full application readiness.

## Retained volumes

Current read-only Docker inspection confirms all three retained volumes:

| Volume | Compose project label | Compose volume label | Scope |
| --- | --- | --- | --- |
| `[REDACTED]_grafana_data` | `[REDACTED]` | `grafana_data` | local |
| `[REDACTED]_postgres_data` | `[REDACTED]` | `postgres_data` | local |
| `[REDACTED]_prometheus_data` | `[REDACTED]` | `prometheus_data` | local |

No container or network remains for the D1 project. These labels and the absence of D1 consumers establish that the three volumes belong to the D1 Compose project and are not shared by another Compose project. The Docker Desktop mount paths were visible only as daemon paths, but the host shell cannot stat the paths or determine mount-directory UID/GID ownership. Mount ownership remains unverified; no volume was modified or deleted.

## Preservation and cleanup

Current inspection confirms:

- The Grafana container is running and healthy, with `127.0.0.1:3001 -> 3000/tcp`, Compose project `[REDACTED]`, service `grafana`.
- No container or network labeled `com.docker.compose.project=[REDACTED]` remains.
- Existing worker containers were not intentionally started or stopped.
- Existing Grafana, PostgreSQL, Redis, networks, other volumes, containers, and unrelated resources remain present.
- The smoke project cleanup was recorded as project-scoped and did not use `--volumes` or `--rmi`.

## Docker storage

Read-only `docker system df --format json` reported:

| Resource | Count | Size | Reclaimable |
| --- | ---: | ---: | --- |
| Images | 52 | 54.8 GB | 13.08 GB |
| Containers | 54 | 139.1 MB | 33.89 MB |
| Local volumes | 51 | 1.461 GB | 542.6 MB |
| Build cache | 123 | 21.16 GB | 972.4 MB |

Docker's reported root is `[REDACTED]` on the Docker Desktop VM, which is not mounted in the local shell. Free filesystem bytes inside that VM remain unverified.

## Remaining risks

- Raw harness exit status and raw per-check output are not retained.
- Mount ownership and Docker Desktop VM free capacity are inaccessible in this shell.
- Worker-backed readiness was deliberately excluded and is not proven.
- Existing restarting Celery/API containers remain independent runtime issues.
- The API ran with bind mounts from the dirty worktree, so runtime behavior may include local source modifications rather than only the prebuilt image content.

## Audit scope

This was read-only Docker and source/report inspection. No container, network, volume, image, source file, permission, or Git state was changed. The only changed file is this audit report.
