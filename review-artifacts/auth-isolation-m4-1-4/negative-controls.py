#!/usr/bin/env python3
"""Negative controls for the M4.1.4 auth isolation gaps.

Every control removes exactly one guard from the implementation, runs the
targeted test that pins the guard down, and restores the files afterwards.
A control *passes* when the targeted test **fails**: that is the proof
that the test really detects the guard and that the guard is load-bearing.

The controls cover the three findings of M4.1.4:

* **A -- the request boundary**: an anonymous request must not replay a
  protected endpoint with the token that the origin-wide refresh cookie
  handed out.
* **B -- the ordering boundary**: the shared sequence counter is ordering
  metadata and must survive a session expiry, otherwise a tab that is
  loaded afterwards allocates a sequence that is older than the
  high-water mark of the tabs that are already running.
* **C -- the reconciliation boundary**: a stale asynchronous verification
  must not overwrite a newer cross-tab event, and a verified profile must
  not be applied when the canonical candidate was replaced meanwhile.

The script restores every modified file byte-for-byte, including when the
targeted run fails.

    python3 review-artifacts/auth-isolation-m4-1-4/negative-controls.py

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

BOUNDARIES_TEST = "src/auth-boundaries.test.tsx"


class Control:
    """One guard (or one guard chain) that a test has to detect."""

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
            source = path.read_text(encoding="utf-8")
            if source.count(old) != 1:
                raise SystemExit(
                    f"{self.identifier}: the mutation anchor is not unique in "
                    f"{path} ({source.count(old)} matches)"
                )
            path.write_text(source.replace(old, new, 1), encoding="utf-8")

    def restore(self, originals: dict[pathlib.Path, bytes]) -> None:
        for path, original in originals.items():
            path.write_bytes(original)


# ---------------------------------------------------------------------------
# The anchors
# ---------------------------------------------------------------------------

# A: the fail-closed guard of the anonymous request path.  Removing it
# restores the M4.1.3 behaviour: the anonymous caller replays the request
# with the token of the origin-wide refresh cookie.
ANONYMOUS_FAIL_CLOSED = (
    """  if (principal) {
    if (!tokenBelongsToPrincipal(outcome.token, principal)) {
      return response;
    }
    publishAccessToken(outcome.token, principal, operation);
  } else {
    return response;
  }
""",
    """  if (principal) {
    if (!tokenBelongsToPrincipal(outcome.token, principal)) {
      return response;
    }
    publishAccessToken(outcome.token, principal, operation);
  }
""",
)

# B: the retention of the ordering metadata on a session expiry.  Putting
# the sequence counter back into the removal list reproduces the counter
# reset that breaks the tabs that are already running.
ORDERING_METADATA_RETENTION = (
    """export const SOCOPILOT_AUTH_STORAGE_KEYS = [
  ACCESS_TOKEN_KEY,
  AUTH_BROADCAST_KEY,
] as const;""",
    """export const SOCOPILOT_AUTH_STORAGE_KEYS = [
  ACCESS_TOKEN_KEY,
  AUTH_BROADCAST_KEY,
  AUTH_SEQUENCE_KEY,
] as const;""",
)

# C1: the cross-tab epoch guard of the intent handler.  The local
# generation alone does not see that a newer cross-tab event replaced the
# intent.
INTENT_EPOCH_GUARD = (
    """          // The cross-tab epoch, not only the local generation: a newer
          // cross-tab event that arrived while the profile was loaded has
          // advanced the epoch, and this verification belongs to an event
          // that has been replaced.
          if (!isCrossTabOperationCurrent(operation)) return;""",
    """          // The cross-tab epoch, not only the local generation: a newer
          // cross-tab event that arrived while the profile was loaded has
          // advanced the epoch, and this verification belongs to an event
          // that has been replaced.
          if (!isAuthOperationCurrent(operation)) return;""",
)

# C2: the freshness of the candidate in the intent handler.  Without it the
# intent publishes a token that is no longer the canonical one.
INTENT_CANDIDATE_FRESHNESS = (
    """          if (getStoredAccessToken() !== candidate) {
            // The candidate was replaced while the profile was loaded. The
            // profile belongs to a token that is no longer the canonical
            // one, so it must not be published. The canonical token that
            // replaced it is verified instead, so that this tab does not
            // stay in the "loading" state.
            const current = getStoredAccessToken();
            if (!current) {
              applyAuthState(null, null, "unauthenticated", operation);
              return;
            }
            const currentProfile = await resolveProfile(current);
            if (!isCrossTabOperationCurrent(operation)) return;
            if (getStoredAccessToken() !== current) return;
            if (!currentProfile) {
              applyAuthState(null, null, "unauthenticated", operation);
              return;
            }
            applyAuthState(current, currentProfile, "authenticated", operation);
            return;
          }
""",
    "",
)

# C3: the freshness of the candidate in the login / token_update handler.
LOGIN_CANDIDATE_FRESHNESS = (
    """        if (getStoredAccessToken() !== candidate) {
          // The candidate was replaced while the profile was loaded. The
          // profile belongs to a token that is no longer the canonical one,
          // so it must not be published: the newer event reconciles this
          // tab instead.
          return;
        }
""",
    "",
)


CONTROLS: list[Control] = [
    Control(
        "NC-1",
        "an anonymous request does not replay a protected endpoint with an unverified token",
        [(AUTH_API, *ANONYMOUS_FAIL_CLOSED)],
        BOUNDARIES_TEST,
        "A: an anonymous request does not replay a protected endpoint with an unverified refreshed token",
    ),
    Control(
        "NC-2",
        "a session expiry keeps the ordering metadata of the origin",
        [(AUTH_API, *ORDERING_METADATA_RETENTION)],
        BOUNDARIES_TEST,
        "B1: the session expiry removes the credential and the broadcast state, but not the ordering metadata",
    ),
    Control(
        "NC-3",
        "a session expiry keeps the ordering metadata, so a newly loaded tab converges with the running tabs",
        [(AUTH_API, *ORDERING_METADATA_RETENTION)],
        BOUNDARIES_TEST,
        "B2: a tab that is loaded after a session expiry still converges with the running tabs",
    ),
    Control(
        "NC-4",
        "the cross-tab epoch guard of the intent handler",
        [(AUTH_CONTEXT, *INTENT_EPOCH_GUARD)],
        BOUNDARIES_TEST,
        "C4: an intent verification is rejected when a newer cross-tab event advanced the epoch",
    ),
    Control(
        "NC-5",
        "the freshness of the candidate in the intent handler",
        [(AUTH_CONTEXT, *INTENT_CANDIDATE_FRESHNESS)],
        BOUNDARIES_TEST,
        "C3: an intent whose candidate was replaced in the meantime verifies the canonical candidate instead",
    ),
    Control(
        "NC-6",
        "the freshness of the candidate in the login / token_update handler",
        [(AUTH_CONTEXT, *LOGIN_CANDIDATE_FRESHNESS)],
        BOUNDARIES_TEST,
        "C2: a verified profile is not applied when the canonical candidate was replaced in the meantime",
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
        originals = {path: path.read_bytes() for path in control.paths}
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
