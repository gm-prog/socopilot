#!/usr/bin/env python3
"""Negative controls for the M4.1.2 authentication sequencing remediation.

Every control removes exactly one guard from the implementation, runs the
targeted test that pins the guard down, and restores the file afterwards.
A control *passes* when the targeted test **fails**: that is the proof
that the test really detects the guard and that the guard is load-bearing.

Where a guard exists at two layers -- the check at the call site and the
central check in `applyAuthState()` -- the control removes the whole
chain, because the point of the control is to show that *some* layer
detects the defect, not to show which layer happens to be checked first.

The script is idempotent and reverts every mutation, even when the
targeted run fails.

    python3 review-artifacts/auth-sequencing-m4-1-2/negative-controls.py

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

SEQUENCING_TEST = "src/auth-sequencing.test.tsx"
AUTH_TEST = "src/api/auth.test.ts"


class Control:
    def __init__(
        self,
        identifier: str,
        guard: str,
        path: pathlib.Path,
        edits: list[tuple[str, str]],
        test_file: str,
        test_name: str,
    ) -> None:
        self.identifier = identifier
        self.guard = guard
        self.path = path
        self.edits = edits
        self.test_file = test_file
        self.test_name = test_name

    def apply(self) -> None:
        source = self.path.read_text()
        for old, new in self.edits:
            if source.count(old) != 1:
                raise SystemExit(
                    f"{self.identifier}: the mutation anchor is not unique in "
                    f"{self.path} ({source.count(old)} matches)"
                )
            source = source.replace(old, new, 1)
        self.path.write_text(source)

    def restore(self, original: str) -> None:
        self.path.write_text(original)


# The central guard of applyAuthState(): the identity of a superseded
# operation is never published.
APPLY_AUTH_STATE_GUARD = (
    """      if (operation && !isAuthOperationCurrent(operation)) {
        return;
      }

      stateRef.current = { token: nextToken, user: nextUser, status: nextStatus };""",
    """      stateRef.current = { token: nextToken, user: nextUser, status: nextStatus };""",
)

CONTROLS: list[Control] = [
    Control(
        "NC-1",
        "a superseded session restoration cannot publish an identity",
        AUTH_CONTEXT,
        [
            (
                """      const profile = await resolveProfile(storedToken);
      if (!isAuthOperationCurrent(operation)) return;
      if (profile) {
        if (getStoredAccessToken() !== storedToken) {
          // The canonical token was replaced while the profile was loaded:
          // the profile belongs to a token that is no longer the current
          // one. The refresh below establishes the current identity.
        } else {
          applyAuthState(storedToken, profile, "authenticated", operation);
          return;
        }
      }""",
                """      const profile = await resolveProfile(storedToken);
      if (profile) {
        applyAuthState(storedToken, profile, "authenticated", operation);
        return;
      }""",
            ),
            APPLY_AUTH_STATE_GUARD,
        ],
        SEQUENCING_TEST,
        "A: a restoration that resolves after a logout does not resurrect the session",
    ),
    Control(
        "NC-2",
        "a superseded login cannot publish a token, a principal or a state change",
        AUTH_CONTEXT,
        [
            (
                """    if (!isAuthOperationCurrent(operation)) {
      // A newer intent won while this login was in flight: this login must
      // not publish a token, a principal or a state change.
      return;
    }

    if (!profile) {""",
                """    if (!profile) {""",
            ),
            (
                """    if (!publishAccessToken(accessToken, operation, "login")) {
      return;
    }

    applyAuthState(accessToken, profile, "authenticated", operation);""",
                """    publishAccessToken(accessToken, operation, "login");

    applyAuthState(accessToken, profile, "authenticated", operation);""",
            ),
            APPLY_AUTH_STATE_GUARD,
        ],
        SEQUENCING_TEST,
        "C: when two logins overlap the newer one wins, even if the older response arrives last",
    ),
    Control(
        "NC-3",
        "login() publishes the access token only after the profile has been verified",
        AUTH_CONTEXT,
        [
            (
                """    const profile = await resolveProfile(accessToken);

    if (!isAuthOperationCurrent(operation)) {""",
                """    publishAccessToken(accessToken, operation, "login");

    const profile = await resolveProfile(accessToken);

    if (!isAuthOperationCurrent(operation)) {""",
            ),
        ],
        SEQUENCING_TEST,
        "K: a login publishes the access token only after the profile is verified",
    ),
    Control(
        "NC-4",
        "fetchWithAuth() binds the retry to the identity that issued the request",
        AUTH_API,
        [
            (
                """  if (identityChanged()) {
    // The request belongs to an identity that no longer exists.  Replaying
    // it with the current token would answer with somebody else's data.
    return response;
  }

  publishAccessToken(outcome.token, operation);""",
                """  publishAccessToken(outcome.token, operation);""",
            ),
        ],
        SEQUENCING_TEST,
        "F: a request of a superseded identity is not retried with a newer identity's token",
    ),
    Control(
        "NC-5",
        "a superseded cross-tab message cannot publish the token it carries",
        AUTH_CONTEXT,
        [
            (
                """        if (!isCrossTabOperationCurrent(operation)) return;""",
                """        if (!isAuthOperationCurrent(operation)) return;""",
            ),
        ],
        SEQUENCING_TEST,
        "G2: a superseded cross-tab message cannot publish an outdated token",
    ),
    Control(
        "NC-6",
        "the local logout closes the session without waiting for the server",
        AUTH_CONTEXT,
        [
            (
                """    revokeAccessToken(operation);
    applyAuthState(null, null, "unauthenticated", operation);

    try {
      await logoutRequest();
    } catch {
      // swallow network problems: the local session is already closed
    }""",
                """    try {
      await logoutRequest();
    } catch {
      // swallow network problems: the local session is already closed
    }

    revokeAccessToken(operation);
    applyAuthState(null, null, "unauthenticated", operation);""",
            ),
        ],
        SEQUENCING_TEST,
        "E: the local logout does not wait for the server request",
    ),
    Control(
        "NC-7",
        "refreshAccessToken() does not publish or clear the shared state itself",
        AUTH_API,
        [
            (
                """      return { token: accessToken, unauthorized: false };""",
                """      publishAccessToken(accessToken, captureAuthOperation("refresh"), "token_update");
      return { token: accessToken, unauthorized: false };""",
            ),
        ],
        SEQUENCING_TEST,
        "B: a refresh that resolves after a logout publishes no token and re-authenticates nobody",
    ),
    Control(
        "NC-8",
        "a same-tab message only adopts the token, it does not re-verify the identity",
        AUTH_CONTEXT,
        [
            (
                """        if (message.action === "logout" || message.action === "intent") return;
        applyTokenOnly(getStoredAccessToken(), captureAuthOperation("cross-tab"));
        return;""",
                """        if (message.action === "logout" || message.action === "intent") return;
        applyTokenOnly(getStoredAccessToken(), captureAuthOperation("cross-tab"));
        {
          const stored = getStoredAccessToken();
          if (stored) {
            void resolveProfile(stored);
          }
        }
        return;""",
            ),
        ],
        SEQUENCING_TEST,
        "J: a same-tab message does not re-verify the identity and carries no credential",
    ),
    Control(
        "NC-9",
        "a cross-tab message carries no credential",
        AUTH_API,
        [
            (
                """  const message: AuthBroadcastMessage = {
    action,
    sequence: nextAuthSequence(),
    origin: TAB_ORIGIN,
    timestamp: Date.now(),
  };""",
                """  const message: AuthBroadcastMessage = {
    action,
    sequence: nextAuthSequence(),
    origin: TAB_ORIGIN,
    timestamp: Date.now(),
    access_token: getStoredAccessToken(),
  } as AuthBroadcastMessage;""",
            ),
        ],
        AUTH_TEST,
        "broadcasts messages without any credential",
    ),
    Control(
        "NC-11",
        "a cross-tab identity change supersedes the in-flight work of the receiving tab",
        AUTH_CONTEXT,
        [
            (
                """          const changed = beginAuthOperation("cross-tab");
          applyAuthState(storedToken, profile, "authenticated", changed);""",
                """          applyAuthState(storedToken, profile, "authenticated", operation);""",
            ),
        ],
        SEQUENCING_TEST,
        "G3: a cross-tab identity change supersedes the in-flight work of this tab",
    ),
    Control(
        "NC-10",
        "a cross-tab message that is older than the newest one handled is dropped",
        AUTH_API,
        [
            (
                """    if (sequence < lastHandledSequence) return;
    lastHandledSequence = sequence;""",
                """    lastHandledSequence = sequence;""",
            ),
        ],
        AUTH_TEST,
        "drops a cross-tab message that is older than the newest one handled",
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
        original = control.path.read_text()
        print(f"\n=== {control.identifier}: {control.guard}")
        print(f"    target: {control.test_file} :: {control.test_name}")
        try:
            control.apply()
            passed, output = run_targeted(control.test_file, control.test_name)
        finally:
            control.restore(original)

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
