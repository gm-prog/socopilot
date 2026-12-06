#!/usr/bin/env python3
"""Negative controls for the M4.1.3 cross-tab token and refresh isolation.

Every control removes exactly one guard from the implementation, runs the
targeted test that pins the guard down, and restores the files afterwards.
A control *passes* when the targeted test **fails**: that is the proof
that the test really detects the guard and that the guard is load-bearing.

Where a guarantee is enforced by a *chain* of guards -- for example the
rule "a stale refresh may not expire the session of the new principal",
which is enforced by the guard in `refreshSession()`, by the guard inside
`isRefreshOutcomeConsumable()` and by the guard inside
`handleSessionExpired()` -- the control removes the whole chain.  The
point of such a control is to show that *some* layer detects the defect,
not which layer happens to be checked first.

The controls cover the four guarantees of M4.1.3:

* **C1 -- credential isolation**: a tab never sends a credential it has not
  verified for the identity it acts as, and never adopts the token of
  another principal.
* **C2 -- refresh-flight isolation**: a refresh that belongs to one
  principal is neither shared with nor consumed by another principal, and
  its "unauthorized" verdict cannot expire the session of somebody else.
* **C3 -- deterministic ordering**: two cross-tab messages that carry the
  same counter resolve to the same outcome in every tab, and a duplicate
  delivery is applied once.
* **C4 -- narrow cleanup**: an expired session removes only the state
  SOCoPilot owns.

The script is idempotent and reverts every mutation, even when the
targeted run fails.

    python3 review-artifacts/auth-isolation-m4-1-3/negative-controls.py

Usage:
    python3 negative-controls.py            # run every control
    python3 negative-controls.py NC-4       # run a single control
"""

from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parents[2]
FRONTEND = REPO / "frontend"

AUTH_CONTEXT = FRONTEND / "src/context/AuthContext.tsx"
AUTH_API = FRONTEND / "src/api/auth.ts"
AUTH_CREDENTIAL = FRONTEND / "src/api/authCredential.ts"
AUTH_OPERATION = FRONTEND / "src/api/authOperation.ts"
AUTH_ORDER = FRONTEND / "src/api/authOrder.ts"

ISOLATION_TEST = "src/auth-isolation.test.tsx"
AUTH_TEST = "src/api/auth.test.ts"


class Control:
    """One guard (or one chain of guards) that a test has to detect."""

    def __init__(
        self,
        identifier: str,
        guard: str,
        edits: list[tuple[pathlib.Path, str, str]],
        test_file: str,
        test_name: str,
    ) -> None:
        self.identifier = identifier
        self.guard = guard
        self.edits = edits
        self.test_file = test_file
        self.test_name = test_name

    @property
    def paths(self) -> list[pathlib.Path]:
        seen: list[pathlib.Path] = []
        for path, _, _ in self.edits:
            if path not in seen:
                seen.append(path)
        return seen

    def apply(self) -> None:
        for path, old, new in self.edits:
            source = path.read_text()
            if source.count(old) != 1:
                raise SystemExit(
                    f"{self.identifier}: the mutation anchor is not unique in "
                    f"{path} ({source.count(old)} matches)"
                )
            path.write_text(source.replace(old, new, 1))

    def restore(self, originals: dict[pathlib.Path, str]) -> None:
        for path, original in originals.items():
            path.write_text(original)


# ---------------------------------------------------------------------------
# The anchors
# ---------------------------------------------------------------------------

# C1.1: the vault refuses a credential of a principal the tab does not act as.
VAULT_PRINCIPAL_BINDING = (
    """export function getCredentialToken(principal: PrincipalIdentity | null): string | null {
  if (!credential) return null;
  if (!principal) return null;
  return principalKey(credential.principal) === principalKey(principal) ? credential.token : null;
}""",
    """export function getCredentialToken(principal: PrincipalIdentity | null): string | null {
  if (!credential) return null;
  if (!principal) return null;
  return credential.token;
}""",
)

# C1.2: the request path reads the tab-local credential, not the shared
# canonical candidate that another tab may have published.
REQUEST_USES_TAB_CREDENTIAL = (
    """  let token = getCredentialToken(principal);""",
    """  let token = getStoredAccessToken();""",
)

# C2.1: the refresh flight is keyed by the principal, so that a caller of
# another principal neither joins nor consumes it.
REFRESH_FLIGHT_PRINCIPAL_KEY = (
    """  const scopePrincipal = principal ? principalKey(principal) : null;
  const key = scopePrincipal ?? ANONYMOUS_FLIGHT_KEY;""",
    """  const scopePrincipal = principal ? principalKey(principal) : null;
  const key = ANONYMOUS_FLIGHT_KEY;""",
)

# C2.2: the outcome carries the principal it was started for, and the
# consumer rejects an outcome of a different principal.
REFRESH_OUTCOME_SCOPE_CHECK = (
    """  const scope = principal ? principalKey(principal) : null;
  if (outcome.scopePrincipal !== scope) return false;
  if (outcome.scopeGeneration !== operation.generation) return false;
  return isAuthOperationCurrent(operation);""",
    """  const scope = principal ? principalKey(principal) : null;
  if (outcome.scopeGeneration !== operation.generation) return false;
  return isAuthOperationCurrent(operation);""",
)

# C2.3 (chain): a stale refresh may not expire the session of the new
# principal.  The chain has three links.
STALE_REFRESH_CHAIN = [
    (
        AUTH_CONTEXT,
        """    if (!isAuthOperationCurrent(operation)) {
      // A newer intent won. The session may well be alive -- the newer
      // intent may have been a login or a refresh -- so this is *not* a
      // failure: report the current session instead of logging the user
      // out.
      const current = stateRef.current;
      return current.status === "authenticated" ? current.token : null;
    }""",
        """    if (false) {
      const current = stateRef.current;
      return current.status === "authenticated" ? current.token : null;
    }""",
    ),
    (
        AUTH_API,
        """  if (outcome.scopeGeneration !== operation.generation) return false;
  return isAuthOperationCurrent(operation);""",
        """  if (outcome.scopeGeneration !== operation.generation) return false;
  return true;""",
    ),
    (
        AUTH_API,
        """export function handleSessionExpired(operation: AuthOperation): void {
  if (!isBrowser) return;
  if (!isAuthOperationCurrent(operation)) return;""",
        """export function handleSessionExpired(operation: AuthOperation): void {
  if (!isBrowser) return;""",
    ),
]

# C2.4: the refreshed token has to belong to the principal of the caller.
REFRESHED_TOKEN_PRINCIPAL_CHECK = (
    """  if (principal) {
    if (!tokenBelongsToPrincipal(outcome.token, principal)) {
      return response;
    }
    publishAccessToken(outcome.token, principal, operation);
  }""",
    """  if (principal) {
    publishAccessToken(outcome.token, principal, operation);
  }""",
)

# C3.1: the tie-break of the total order.  Without the origin the two
# messages that carry the same counter are not comparable.
ORDER_ORIGIN_TIE_BREAK = (
    """  if (a.origin === b.origin) {
    return 0;
  }
  return a.origin < b.origin ? -1 : 1;""",
    """  if (a.origin === b.origin) {
    return 0;
  }
  return 0;""",
)

# C3.2: an event that is not newer than the newest observed one is dropped.
ORDER_APPLICABILITY = (
    """  observeAuthSequence(order.sequence);
  return compareAuthOrder(order, currentOrder()) > 0;""",
    """  observeAuthSequence(order.sequence);
  return true;""",
)

# C3.3: a cross-tab identity change supersedes the local work of the tab.
CROSS_TAB_IDENTITY_SUPERSEDES = (
    """  if (
    highestForeignIdentityOrder &&
    compareAuthOrder(highestForeignIdentityOrder, operation.order) > 0
  ) {
    return false;
  }
  return true;""",
    """  return true;""",
)

# C4.1: the cleanup removes only the entries SOCoPilot owns.
NARROW_EXPIRY_CLEANUP = (
    """  clearAuthCredential();
  for (const key of SOCOPILOT_AUTH_STORAGE_KEYS) {
    try {
      window.localStorage.removeItem(key);
      window.sessionStorage.removeItem(key);
    } catch {
      // ignore storage failures
    }
  }""",
    """  clearAuthCredential();
  try {
    window.localStorage.clear();
    window.sessionStorage.clear();
  } catch {
    // ignore storage failures
  }""",
)


CONTROLS: list[Control] = [
    Control(
        "NC-1",
        "a request never sends the credential of a principal the tab does not act as",
        [(AUTH_CREDENTIAL, *VAULT_PRINCIPAL_BINDING)],
        AUTH_TEST,
        "does not send the credential of a previous identity",
    ),
    Control(
        "NC-2",
        "the request path uses the tab-local credential, not the shared canonical candidate",
        [(AUTH_API, *REQUEST_USES_TAB_CREDENTIAL)],
        ISOLATION_TEST,
        "A: a receiving tab does not use another tab's shared token before it verified the identity",
    ),
    Control(
        "NC-3",
        "a refresh flight is keyed by the principal",
        [(AUTH_API, *REFRESH_FLIGHT_PRINCIPAL_KEY)],
        AUTH_TEST,
        "does not share a refresh flight between two principals",
    ),
    Control(
        "NC-4",
        "the outcome of a refresh is scoped to the principal it was started for",
        [(AUTH_API, *REFRESH_OUTCOME_SCOPE_CHECK)],
        AUTH_TEST,
        "does not let another principal consume the outcome of a refresh",
    ),
    Control(
        "NC-5",
        "a stale refresh may not expire the session of the new principal",
        STALE_REFRESH_CHAIN,
        ISOLATION_TEST,
        "B2: the unauthorized verdict of a stale refresh does not expire the session of the new principal",
    ),
    Control(
        "NC-6",
        "a refreshed token is not replayed for a principal it does not belong to",
        [(AUTH_API, *REFRESHED_TOKEN_PRINCIPAL_CHECK)],
        ISOLATION_TEST,
        "C: a request is not replayed with the token of another principal",
    ),
    Control(
        "NC-7",
        "two cross-tab messages with the same counter are ordered by their origin",
        [(AUTH_ORDER, *ORDER_ORIGIN_TIE_BREAK)],
        ISOLATION_TEST,
        "D: two cross-tab messages with the same counter resolve deterministically",
    ),
    Control(
        "NC-8",
        "a duplicate delivery of a cross-tab message is dropped",
        [(AUTH_OPERATION, *ORDER_APPLICABILITY)],
        ISOLATION_TEST,
        "E: a duplicate delivery of a cross-tab message is applied once",
    ),
    Control(
        "NC-9",
        "a cross-tab identity change supersedes the local work of the tab",
        [(AUTH_OPERATION, *CROSS_TAB_IDENTITY_SUPERSEDES)],
        ISOLATION_TEST,
        "G: a local intent and a foreign intent that overlap resolve to one deterministic identity",
    ),
    Control(
        "NC-10",
        "an expired session removes only the state SOCoPilot owns",
        [(AUTH_API, *NARROW_EXPIRY_CLEANUP)],
        ISOLATION_TEST,
        "H: an expired session removes the SOCoPilot-owned state only",
    ),
]


def run_targeted(test_file: str, test_name: str) -> tuple[bool, str]:
    with tempfile.NamedTemporaryFile("w+", suffix=".log") as log:
        completed = subprocess.run(
            ["npx", "vitest", "run", test_file, "-t", test_name],
            cwd=FRONTEND,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=False,
        )
        log.flush()
        log.seek(0)
        output = log.read()
    return completed.returncode == 0, output


def main() -> int:
    selected = sys.argv[1:]
    controls = [c for c in CONTROLS if not selected or c.identifier in selected]
    if not controls:
        print("no control matches", file=sys.stderr)
        return 2

    failures = 0
    for control in controls:
        originals = {path: path.read_text() for path in control.paths}
        print(f"\n=== {control.identifier}: {control.guard}")
        print(f"    target: {control.test_file} :: {control.test_name}")
        try:
            control.apply()
            passed, output = run_targeted(control.test_file, control.test_name)
        finally:
            control.restore(originals)

        if passed:
            failures += 1
            print("    RESULT: FAIL -- the targeted test still passed, the guard is NOT detected")
        else:
            detail = ""
            for line in output.splitlines():
                if "AssertionError" in line or "Error:" in line:
                    detail = line.strip()
                    break
            print(f"    RESULT: ok -- the targeted test failed as expected ({detail})")

    print(f"\n{len(controls) - failures}/{len(controls)} controls behaved as expected")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
