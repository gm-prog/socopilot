#!/usr/bin/env bash
# The pinned base-versus-head reproduction of the one local failure.
#
# The claim this script supports:
#
#   `tests/test_openapi_health_contract.py::test_health_endpoints_have_one_typed_route_each`
#   fails in THIS sandbox, and it fails **identically** at the pinned
#   base commit 70f96ed and at the head of the pull request.  The
#   failure is therefore **not** caused by the pull request.
#
# The cause is the sandbox's FastAPI: the repository pins
# `fastapi>=0.115.0,<0.136.0` (backend/requirements.txt), and this
# sandbox has FastAPI 0.166.0 -- **outside** the pinned range.  The
# newer FastAPI keeps the routes of an included router behind a lazy
# `_IncludedRouter` object, so `app.routes` does not hold the
# `APIRoute` objects the test looks for.  The application itself
# carries a compatibility patch for exactly that class
# (backend/app/main.py); the *test* does not.
#
# The hosted CI installs the pinned requirements, and there the suite
# is green -- see the run of the head in EVIDENCE.md.
#
# Usage:  bash reproduce_base_vs_head.sh <output directory>

set -uo pipefail

OUT="${1:-/tmp/stageb/base-vs-head}"
REPO="${REPO:-/home/user/socopilot}"
BASE="70f96ed53ea680641152bad76cc86498d5b45db4"
VENV="${VENV:-/tmp/stageb-venv}"
TEST="tests/test_openapi_health_contract.py::test_health_endpoints_have_one_typed_route_each"

mkdir -p "$OUT"

# --- the environment --------------------------------------------------
{
  echo "the pinned requirement (backend/requirements.txt):"
  grep -n '^fastapi' "$REPO/backend/requirements.txt"
  echo
  echo "the version installed in this sandbox:"
  "$VENV/bin/python" -c "import fastapi, pydantic; print('fastapi', fastapi.__version__); print('pydantic', pydantic.VERSION)"
} > "$OUT/environment.txt" 2>&1

# --- the base commit --------------------------------------------------
WORKTREE="/tmp/stageb/base-tree"
if [ ! -d "$WORKTREE" ]; then
  git -C "$REPO" worktree add "$WORKTREE" "$BASE" >/dev/null 2>&1
fi
(
  cd "$WORKTREE/backend" || exit 1
  echo "the base commit: $(git rev-parse HEAD)"
  env -u TEST_DATABASE_URL -u TEST_DATABASE_URL_ASYNC -u DATABASE_URL \
    APP_ENV=test SECRET_KEY="ci-test-secret-key-0123456789abcdef" \
    "$VENV/bin/python" -m pytest -q "$TEST" 2>&1
  echo "pytest exit code: $?"
) > "$OUT/base.txt"

# --- the head ---------------------------------------------------------
(
  cd "$REPO/backend" || exit 1
  echo "the head: $(git rev-parse HEAD)"
  env -u TEST_DATABASE_URL -u TEST_DATABASE_URL_ASYNC -u DATABASE_URL \
    APP_ENV=test SECRET_KEY="ci-test-secret-key-0123456789abcdef" \
    "$VENV/bin/python" -m pytest -q "$TEST" 2>&1
  echo "pytest exit code: $?"
) > "$OUT/head.txt"

# --- the comparison ---------------------------------------------------
{
  echo "the assertion of the base:"
  grep -A 2 "AssertionError" "$OUT/base.txt" | head -3
  echo
  echo "the assertion of the head:"
  grep -A 2 "AssertionError" "$OUT/head.txt" | head -3
  echo
  if diff <(grep -A 2 "AssertionError" "$OUT/base.txt" | head -3) \
          <(grep -A 2 "AssertionError" "$OUT/head.txt" | head -3) >/dev/null; then
    echo "RESULT: the two failures are IDENTICAL -- the failure is not caused by the pull request."
  else
    echo "RESULT: the failures DIFFER -- this needs an investigation."
  fi
} > "$OUT/comparison.txt" 2>&1

cat "$OUT/comparison.txt"
