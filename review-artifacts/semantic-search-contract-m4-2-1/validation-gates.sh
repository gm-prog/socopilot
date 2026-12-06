#!/usr/bin/env bash
# M4.2.1 backend validation gates (semantic search embedding contract).
#
# Mirrors the backend job of .github/workflows/ci.yml: the release-gating
# suites run as SEPARATE steps against a disposable PostgreSQL, each with
# the schema migrated to head first.  Running them in one pytest process
# against one database interferes (the migration battery creates and drops
# its own databases), which is why CI does not do it either.
#
# Deviation from CI (documented in EVIDENCE.md): before every DB-backed
# step the public schema is dropped and recreated, then `alembic upgrade
# head` rebuilds it.  The repository's DB-backed suites drop every table
# at teardown (backend/tests/test_alert_workflow_db.py:89 and
# backend/tests/test_security_p0_db.py:92 use Base.metadata.drop_all),
# while alembic_version survives.  CI does not notice this, because its
# first `alembic upgrade head` runs in the enrichment step - after the
# suites that drop the tables - and therefore rebuilds the schema from
# scratch.  In a local sandbox the version table already exists, so the
# upgrade becomes a no-op and the following step sees an empty database.
# The reset makes every step independent and reproducible; it changes no
# product code.
#
# Usage: validation-gates.sh <label>
#   <label> is written into the log directory, e.g. "baseline" or "candidate".
set -uo pipefail

LABEL="${1:-run}"
LOGDIR="${LOGDIR:-/tmp/m421-gates/${LABEL}}"
mkdir -p "$LOGDIR"

PY=/tmp/m421-venv/bin/python

# The generic "postgresql://" scheme is used for TEST_DATABASE_URL exactly
# as in the CI enrichment step: the migration-parity test copies it into
# DATABASE_URL for a subprocess `alembic upgrade head`, and the settings
# upgrade a generic scheme to the async driver (backend/app/core/config.py,
# `database_url`).  A URL that already names a sync driver would not be
# upgraded and the async migration engine would refuse it.
export TEST_DATABASE_URL="postgresql://postgres@127.0.0.1:5433/postgres"
export TEST_DATABASE_URL_ASYNC="postgresql+asyncpg://postgres@127.0.0.1:5433/postgres"
export DATABASE_URL="postgresql+asyncpg://postgres@127.0.0.1:5433/postgres"
export ENRICHMENT_MIGRATION_TEST_SERVER_URL="postgresql://postgres@127.0.0.1:5433/postgres"
export SECRET_KEY=ci-test-secret-key-0123456789abcdef
export APP_ENV=test
export SOCOPILOT_ALLOW_GLOBAL_ENRICHMENT_TEST_CLEANUP=1

cd /home/user/socopilot/backend || exit 2

FAILED=0

run_step() {
  local name="$1"; shift
  echo "=============================================================="
  echo "STEP: ${name}"
  echo "CMD : $*"
  echo "=============================================================="
  "$@" >"${LOGDIR}/${name}.log" 2>&1
  local rc=$?
  echo "EXIT: ${rc}"
  tail -6 "${LOGDIR}/${name}.log"
  echo
  if [ $rc -ne 0 ]; then FAILED=1; fi
  return 0
}

# Drop the public schema and migrate it to head again.
reset_schema() {
  "$PY" - >"${LOGDIR}/schema-reset-${1}.log" 2>&1 <<'PYEOF'
import psycopg2
conn = psycopg2.connect("postgresql://postgres@127.0.0.1:5433/postgres")
conn.autocommit = True
cur = conn.cursor()
cur.execute("DROP SCHEMA public CASCADE")
cur.execute("CREATE SCHEMA public")
conn.close()
print("public schema dropped and recreated")
PYEOF
  local rc=$?
  if [ $rc -ne 0 ]; then
    echo "SCHEMA RESET FAILED (see ${LOGDIR}/schema-reset-${1}.log)"
    FAILED=1
    return 1
  fi
  "$PY" -m alembic upgrade head >"${LOGDIR}/alembic-${1}.log" 2>&1
  local rc2=$?
  if [ $rc2 -ne 0 ]; then
    echo "ALEMBIC UPGRADE FAILED (see ${LOGDIR}/alembic-${1}.log)"
    FAILED=1
    return 1
  fi
  return 0
}

# --- step 1: the full suite, exactly like the CI "Backend tests" step -----
# (no TEST_DATABASE_URL: the DB-backed modules are skipped in this step,
#  each of them has its own dedicated CI step below)
(
  unset TEST_DATABASE_URL TEST_DATABASE_URL_ASYNC DATABASE_URL ENRICHMENT_MIGRATION_TEST_SERVER_URL
  run_step "01-full-suite-no-db" "$PY" -m pytest -q
)

# --- step 2: OpenAPI freshness and determinism ---------------------------
run_step "02-openapi-check" "$PY" scripts/export_openapi.py --check
run_step "02b-openapi-determinism" bash -c \
  "$PY scripts/export_openapi.py --output /tmp/openapi-first.json && $PY scripts/export_openapi.py --output /tmp/openapi-second.json && cmp /tmp/openapi-first.json /tmp/openapi-second.json && echo 'deterministic'"

# --- step 3: P0 tenant isolation -----------------------------------------
reset_schema p0
run_step "03-p0-tenant-isolation" "$PY" -m pytest -q tests/test_security_p0_db.py -rs

# --- step 4: analyst alert workflow --------------------------------------
reset_schema workflow
run_step "04-alert-workflow" "$PY" -m pytest -q tests/test_alert_workflow_db.py tests/test_alert_workflow_concurrency.py -rs

# --- step 5: worker DB session lifecycle ---------------------------------
reset_schema worker
run_step "05-worker-db" "$PY" -m pytest -q tests/test_worker_db_config.py tests/test_worker_db_session_lifecycle.py

# --- step 6: enrichment recovery & migration battery ---------------------
reset_schema enrichment
run_step "06-enrichment-recovery-migration" "$PY" -m pytest -q tests/test_enrichment_recovery.py tests/test_enrichment_migration.py tests/test_model_migration_parity.py

# --- step 7: tenant semantic-search isolation ----------------------------
reset_schema tenantsearch
run_step "07-tenant-search-isolation" "$PY" -m pytest -q tests/test_tenant_search_isolation.py -rs

# --- step 8: the new embedding-contract suite (M4.2.1) -------------------
reset_schema contract
run_step "08-embedding-contract" "$PY" -m pytest -q tests/test_embedding_contract.py -rs

# --- step 9: the re-index strategy (M4.2.1) ------------------------------
reset_schema reindex
run_step "09-reindex-strategy" "$PY" -m pytest -q tests/test_embedding_reindex_db.py -rs

# --- step 10: the re-index command itself (dry run, writes nothing) -----
run_step "10-reindex-command-dry-run" "$PY" scripts/reindex_embeddings.py --dry-run

# --- step 11: the real-broker step of CI (informational) -----------------
# CI marks this step continue-on-error.  No Redis is reachable in this
# sandbox, so the suite is expected to skip; it is reported, never counted
# as a pass.
run_step "11-real-broker-informational" "$PY" -m pytest -q tests/test_enrichment_real_broker.py -rs

echo "=============================================================="
echo "GATE RESULT (${LABEL}): $([ $FAILED -eq 0 ] && echo ALL_STEPS_PASSED || echo A_STEP_FAILED)"
echo "=============================================================="
exit $FAILED
