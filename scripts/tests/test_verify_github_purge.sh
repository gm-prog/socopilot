#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# test_verify_github_purge.sh — offline regression tests for
# scripts/verify-github-purge.sh (the 2026-10-23 verdict policy:
#   4 EXPOSED > 2 BRANCH_REGRESSION > 3 SCAN_FAILURE > 5 INCONCLUSIVE >
#   1 CONTAINED_BUT_PURGE_INCOMPLETE > 0 FULLY_PURGED;
# confirmed findings are never dropped, mirrors must be non-shallow and
# completely enumerated, blob reachability is mirror-scoped, and the
# repository argument must exactly match a documented supported form).
#
# Design:
#   * NO network access. git and curl are shadowed by per-scenario shims that
#     serve fixtures from local files; the real commands never touch the
#     network. IT21 additionally builds REAL local git repositories (fully
#     offline) and lets the shim pass for-each-ref/rev-list through to the
#     real binary using the -C directory the verifier supplied, so the
#     mirror-scoping of the reachability check is exercised against actual
#     repositories (a clean caller repo + a dirty mirror).
#   * Unit tests source the verifier as a library (SOCOPILOT_PURGE_LIB_ONLY=1)
#     and exercise classify_verdict / derive_exposure / normalize_slug /
#     redact_url directly.
#   * Integration tests run the real script end-to-end against the shims and
#     assert verdict names, exit codes, credential isolation, redaction, and
#     temporary-directory cleanup.
#   * make_shims() uses QUOTED heredocs (<<'GITSHIM'): nothing in the template
#     can expand at generation time; the scenario path and the absolute real
#     Git binary (captured before any PATH shadowing) are injected afterwards
#     via sed on __SCEN__/__REALGIT__ placeholders. The GENERATED shim files
#     are re-inspected by check_generated_shims(), and token environment
#     variables are logged as presence flags (GH_TOKEN_SET/GITHUB_TOKEN_SET)
#     only — never as values (Fix 5).
#   * N1: the shim rev-parse arm can simulate FAILED shallow checks
#     (fixtures shallow-out / shallow-rc) so the verifier's exit-status
#     validation is regression-tested. N2: the real-Git rev-list passthrough
#     preserves the real exit status and stderr (handing over via exec when
#     no synthetic rewrite is needed) while staying disabled by default and
#     gated on the explicit real-git-passthrough scenario marker.
#
# Run:  bash scripts/tests/test_verify_github_purge.sh
# Exit: 0 when every test passes; 1 otherwise.
# ---------------------------------------------------------------------------
set -u

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
VERIFIER="$SCRIPT_DIR/../verify-github-purge.sh"
[ -f "$VERIFIER" ] || { echo "verifier not found: $VERIFIER"; exit 1; }

PASS=0; FAIL=0
TESTROOT="$(mktemp -d "${TMPDIR:-/tmp}/purge-tests.XXXXXX")"
trap 'rm -rf "$TESTROOT"' EXIT

ok()  { PASS=$((PASS + 1)); echo "ok   - $1"; }
bad() { FAIL=$((FAIL + 1)); echo "FAIL - $1"; if [ $# -gt 1 ]; then printf '%s\n' "${@:2}" | sed 's/^/       /'; fi; }
assert_eq()      { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "expected: [$3]  got: [$2]"; fi; }
assert_contains(){ if printf '%s' "$2" | grep -qF -- "$3"; then ok "$1"; else bad "$1" "missing substring: [$3]"; fi; }
assert_not_contains(){ if printf '%s' "$2" | grep -qF -- "$3"; then bad "$1" "forbidden substring present: [$3]"; else ok "$1"; fi; }

BLOB=b848f4c67b2635dcfd23b0107072eba560b7aeb4   # the real leaked blob id (content hash only)
SENTINEL="ghp_SENTINEL123"

# Capture the ABSOLUTE real Git binary BEFORE anything can shadow PATH. The
# generated shims embed this exact path for the local-repository passthrough;
# resolving git from inside a shim would find the shim itself and recurse.
REAL_GIT_BIN="$(command -v git)"
if [ -z "$REAL_GIT_BIN" ] || [ ! -x "$REAL_GIT_BIN" ]; then
  echo "real git binary not found or not executable"; exit 1
fi
case "$REAL_GIT_BIN" in
  /*) : ;;
  *) echo "real git path is not absolute: $REAL_GIT_BIN"; exit 1 ;;
esac

# ===========================================================================
echo "== unit: sourced library (classify_verdict / normalize_slug / redact_url) =="
# ===========================================================================
SOCOPILOT_PURGE_LIB_ONLY=1 . "$VERIFIER"

run_classify() { # scan regression incomplete controls exposed probes
  SCAN_OK="$1"; REGRESSION="$2"; INCOMPLETE="$3"; CONTROLS_VALID="$4"; EXPOSED="$5"; PROBES_UNUSABLE="$6"
  classify_verdict
}
tc() { # <desc> <expected_code> <expected_name> <six flags>
  local desc="$1" ecode="$2" ename="$3"; shift 3
  run_classify "$@"
  if [ "$VERDICT_CODE" = "$ecode" ] && [ "$VERDICT_NAME" = "$ename" ]; then
    ok "classify: $desc -> $ecode $ename"
  else
    bad "classify: $desc" "expected: $ecode $ename  got: $VERDICT_CODE $VERDICT_NAME"
  fi
}

tc "all green"                        0 FULLY_PURGED                    yes no no yes no no
tc "residual pull refs, anon denied"  1 CONTAINED_BUT_PURGE_INCOMPLETE  yes no yes yes no no
tc "branch regression"                2 BRANCH_REGRESSION               yes yes no  yes no no
tc "tag regression"                   2 BRANCH_REGRESSION               yes yes no  yes no no
tc "scan failure"                     3 SCAN_FAILURE                    no  no  no  no  no no
tc "validated exposure"               4 EXPOSED                         yes no  no  yes yes no
tc "probes unusable (transport)"      5 INCONCLUSIVE                    yes no  no  yes no  yes
tc "invalid controls"                 5 INCONCLUSIVE                    yes no  no  no  no  no
tc "precedence: exposure over regression (2026-10-23 policy)" 4 EXPOSED yes yes no  yes yes no
tc "precedence: exposure over regression + scan failure" 4 EXPOSED     no  yes yes yes yes yes
tc "precedence: regression survives scan failure (no exposure)" 2 BRANCH_REGRESSION no  yes yes yes no  no
tc "precedence: regression survives invalid controls" 2 BRANCH_REGRESSION yes yes no  no  no  no
tc "precedence: exposure survives scan failure" 4 EXPOSED               no  no  no  yes yes no
tc "precedence: exposure survives unusable probes" 4 EXPOSED            yes no  no  yes yes yes
tc "precedence: scan failure over probes unusable" 3 SCAN_FAILURE       no  no  no  yes no  yes
tc "precedence: scan failure over invalid controls" 3 SCAN_FAILURE      no  no  no  no  no  no
tc "invalid controls mask exposure (no false EXPOSED)" 5 INCONCLUSIVE yes no no no yes no
tc "invalid controls mask regression-free incomplete (no false CONTAINED)" 5 INCONCLUSIVE yes no yes no no no
tc "probes unusable mask incomplete (no false CONTAINED)" 5 INCONCLUSIVE yes no yes yes no yes
tc "exposure outranks incomplete"     4 EXPOSED                         yes no  yes yes yes no

# derive_exposure: a raw anonymous subject hit is only a VALIDATED exposure
# when the control matrix behaved as documented.
SUBJECT_HIT="yes"; CONTROLS_VALID="yes"; derive_exposure
assert_eq "derive: hit + valid controls -> EXPOSED"      "$EXPOSED" "yes"
SUBJECT_HIT="yes"; CONTROLS_VALID="no"; derive_exposure
assert_eq "derive: hit + invalid controls -> never EXPOSED" "$EXPOSED" "no"
SUBJECT_HIT="no"; CONTROLS_VALID="yes"; derive_exposure
assert_eq "derive: no hit -> no EXPOSED"                 "$EXPOSED" "no"

# normalize_slug — strict full-input allowlist (Fix 2). A supported form
# prints the slug and returns 0; ANY other input prints nothing and returns 1
# (the old implementation accepted credentialed URLs, any host, and query
# strings — those are asserted rejected below).
ns() { normalize_slug "$1"; }
nsv() { SLUG_OUT=$(ns "$1"); NSRC=$?; }
nsv 'gm-prog/socopilot'
assert_eq "slug ok: bare slug"            "$SLUG_OUT|$NSRC" "gm-prog/socopilot|0"
nsv 'gm-prog/socopilot.git'
assert_eq "slug ok: bare slug with .git"  "$SLUG_OUT|$NSRC" "gm-prog/socopilot|0"
nsv 'https://github.com/gm-prog/socopilot'
assert_eq "slug ok: https without .git"   "$SLUG_OUT|$NSRC" "gm-prog/socopilot|0"
nsv 'https://github.com/gm-prog/socopilot.git'
assert_eq "slug ok: https with .git"      "$SLUG_OUT|$NSRC" "gm-prog/socopilot|0"
nsv 'git@github.com:gm-prog/socopilot'
assert_eq "slug ok: scp form without .git" "$SLUG_OUT|$NSRC" "gm-prog/socopilot|0"
nsv 'git@github.com:gm-prog/socopilot.git'
assert_eq "slug ok: scp form with .git"   "$SLUG_OUT|$NSRC" "gm-prog/socopilot|0"
reject() { nsv "$1"; if [ "$NSRC" -eq 0 ] || [ -n "$SLUG_OUT" ]; then bad "slug reject: $2" "rc!=0 AND empty output required" "rc=$NSRC out=[$SLUG_OUT]"; else ok "slug reject: $2"; fi; }
reject 'https://user:secret@github.com/gm-prog/socopilot.git' 'userinfo'
reject 'https://attacker.example/fake/gm-prog/socopilot.git' 'wrong host'
reject 'https://github.com.evil.example/gm-prog/socopilot.git' 'host suffix'
reject 'https://github.com@attacker.example/gm-prog/socopilot.git' 'userinfo host trick'
reject 'https://github.com/other-owner/socopilot.git' 'wrong owner'
reject 'https://github.com/gm-prog/other-repo.git' 'wrong repo'
reject 'https://github.com/fake/gm-prog/socopilot.git' 'extra path component'
reject 'https://github.com/gm-prog/socopilot.git?next=attacker.example' 'query string'
reject 'https://github.com/gm-prog/socopilot.git#fragment' 'fragment'
reject 'http://github.com/gm-prog/socopilot.git' 'http scheme'
reject 'file:///gm-prog/socopilot' 'file scheme'
reject 'ssh://git@github.com/gm-prog/socopilot.git' 'ssh url form'
reject 'https://github.com:443/gm-prog/socopilot.git' 'explicit port'
reject 'https://github.com/gm-prog/socopilot/' 'trailing slash extra component'
reject 'https://github.com/gm-prog/socopilot/../gm-prog/socopilot' 'traversal'
reject 'GM-PROG/SOCOPILOT' 'wrong case'
reject ' gm-prog/socopilot' 'leading whitespace'
reject 'gm-prog/socopilot ' 'trailing whitespace'
reject "$(printf 'gm-prog/socopilot\t')" 'control character'
reject 'https://github.com/gm-prog/socopilot.git%00' 'malformed escape'
reject 'gm-prog/socopilot.git?next=attacker.example' 'query on bare slug'
reject 'octocat/Hello-World' 'other repository'
reject 'not a repo url' 'garbage'
reject '' 'empty argument'

# redact_url
RU=$(printf '%s' "fatal: https://user:pass@github.com/x/y.git not found" | redact_url)
assert_not_contains "redact_url masks user:pass" "$RU" "user:pass"
assert_contains   "redact_url keeps the host"    "$RU" "github.com/x/y.git"

# reachable() — TRI-STATE outcomes (Fix 1), exercised with fake git/awk
# binaries on PATH: deterministic and fully offline. A confirmed hit must
# survive a rev-list failure; a failed scan is UNKNOWN, never a clean miss;
# an awk/analysis failure (exit >1) is UNKNOWN, never a clean miss.
echo "== unit: reachable() tri-state (match / nomatch / failed) =="
UTD="$TESTROOT/reachable-ut"; mkdir -p "$UTD"
printf '#!/usr/bin/env bash\ncat "${FAKE_GIT_OUT:-/dev/null}"\nexit "${FAKE_GIT_RC:-0}"\n' > "$UTD/git"
chmod +x "$UTD/git"
printf '%s .soc_token\n' "$BLOB" > "$UTD/match-out"
: > "$UTD/empty-out"
PATH="$UTD:$PATH" FAKE_GIT_OUT="$UTD/match-out" FAKE_GIT_RC=1 reachable /nonexistent-mirror refs/heads/main "$BLOB"; UTRC=$?
assert_eq "reachable: confirmed hit survives rev-list failure" "$REACH_RESULT|$UTRC" "match|0"
PATH="$UTD:$PATH" FAKE_GIT_OUT="$UTD/empty-out" FAKE_GIT_RC=1 reachable /nonexistent-mirror refs/heads/main "$BLOB"; UTRC=$?
assert_eq "reachable: rev-list failure without a hit is failed/unknown" "$REACH_RESULT|$UTRC" "failed|1"
PATH="$UTD:$PATH" FAKE_GIT_OUT="$UTD/empty-out" FAKE_GIT_RC=0 reachable /nonexistent-mirror refs/heads/main "$BLOB"; UTRC=$?
assert_eq "reachable: complete clean scan is nomatch" "$REACH_RESULT|$UTRC" "nomatch|1"
printf '#!/usr/bin/env bash\nexit 77\n' > "$UTD/awk"; chmod +x "$UTD/awk"
PATH="$UTD:$PATH" FAKE_GIT_OUT="$UTD/match-out" FAKE_GIT_RC=0 reachable /nonexistent-mirror refs/heads/main "$BLOB"; UTRC=$?
assert_eq "reachable: awk analysis failure is failed/unknown, never a miss" "$REACH_RESULT|$UTRC" "failed|1"

# ===========================================================================
echo "== integration: real script end-to-end against offline git/curl shims =="
# ===========================================================================

make_shims() { # <scendir>  — writes scenario-local git/curl shims
  # QUOTED heredocs (<<'GITSHIM') keep EVERY dollar sign, backtick, and
  # command substitution in the template literal; the only dynamic values are
  # injected afterwards via sed on the __SCEN__ / __REALGIT__ placeholders.
  # REALGIT is the absolute real Git binary captured at suite start (before
  # any PATH shadowing), so the local-repository passthrough can never
  # recurse into the shim itself.
  local s="$1" gitshim curlshim
  mkdir -p "$s/shims"
  gitshim="$s/shims/git"; curlshim="$s/shims/curl"

  cat > "$gitshim" <<'GITSHIM'
#!/usr/bin/env bash
# offline git shim (never contacts the network; real-git passthrough only for
# local fixture repositories, using the absolute binary captured at suite start)
SCEN="__SCEN__"
LOG="$SCEN/git.log"
{ printf 'ARGV='; printf '%q ' "$@"; printf '\nHOME=%s\nGH_TOKEN_SET=%s\nGITHUB_TOKEN_SET=%s\n' "${HOME:-}" "$([ -n "${GH_TOKEN:-}" ] && echo yes || echo no)" "$([ -n "${GITHUB_TOKEN:-}" ] && echo yes || echo no)"; } >> "$LOG"
case "$1 $2 $3" in
  "clone --mirror --quiet")
    if [ -f "$SCEN/clone-fails" ]; then
      printf 'fatal: unable to access '"'"'https://deploy-token:ghp_SENTINEL123@github.com/gm-prog/socopilot.git/'"'"': could not read from remote repository\n' >&2
      exit 128
    fi
    if [ -f "$SCEN/mirror-fixture-marker" ]; then
      cp -a "$SCEN/mirror-fixture" "$5" && touch "$5/CLONED"; exit 0
    fi
    mkdir -p "$5" && touch "$5/CLONED"; exit 0 ;;
esac
# strip leading -C <dir> and -c <key>=<value> pairs before dispatch,
# remembering the -C directory so real-git passthrough stays scoped to it
CDIR=""
while true; do
  case "${1:-}" in
    -C) CDIR="$2"; shift 2 ;;
    -c) shift 2 ;;
    *) break ;;
  esac
done
# real-git passthrough is gated on the scenario marker; when active it uses
# the ABSOLUTE real binary captured at suite start (never "git" from PATH,
# which inside the shim would resolve to the shim itself and recurse)
REALGIT=""
[ -f "$SCEN/real-git-passthrough" ] && REALGIT="__REALGIT__"
case "${1:-}" in
  for-each-ref)
    if [ -f "$SCEN/refenum-fails" ]; then
      head -n 2 "$SCEN/refs.txt"
      echo "refs/truncated/partial 0000000000000000000000000000000000000000"
      echo "fatal: partial enumeration" >&2
      exit 1
    fi
    if [ -n "$REALGIT" ]; then
      if [ -n "$CDIR" ]; then exec "$REALGIT" -C "$CDIR" "$@"; fi
      exec "$REALGIT" "$@"
    fi
    cat "$SCEN/refs.txt"; exit 0 ;;
  rev-list)
    if [ -n "$REALGIT" ]; then
      SYNTH=""
      [ -f "$SCEN/synthoid" ] && SYNTH="$(cat "$SCEN/synthoid")"
      if [ -n "$SYNTH" ]; then
        # the synthetic rewrite needs stdout captured, but the REAL exit
        # status and stderr are still preserved faithfully (N2)
        if [ -n "$CDIR" ]; then
          "$REALGIT" -C "$CDIR" "$@" > "$SCEN/passthru.out" 2> "$SCEN/passthru.err"
        else
          "$REALGIT" "$@" > "$SCEN/passthru.out" 2> "$SCEN/passthru.err"
        fi
        RLRC=$?
        sed "s/^$SYNTH /b848f4c67b2635dcfd23b0107072eba560b7aeb4 /" "$SCEN/passthru.out"
        cat "$SCEN/passthru.err" >&2
        rm -f "$SCEN/passthru.out" "$SCEN/passthru.err"
        exit "$RLRC"
      fi
      # no synthetic rewrite pending: hand over completely — stdout, stderr,
      # and the real exit status pass through unmodified via exec (N2)
      if [ -n "$CDIR" ]; then exec "$REALGIT" -C "$CDIR" "$@"; fi
      exec "$REALGIT" "$@"
    fi
    shift                     # rev-list
    [ "${1:-}" = "--objects" ] && shift
    if [ -f "$SCEN/emit-then-fail" ] && awk -v r="$1" '$1 == r { found = 1 } END { exit !found }' "$SCEN/emit-then-fail"; then
      # simulated PARTIAL scan (Fix 1): the leaked blob line is emitted, then
      # rev-list exits nonzero — the verifier must keep the confirmed hit.
      printf '%s .soc_token\n' "b848f4c67b2635dcfd23b0107072eba560b7aeb4"
      printf 'fatal: bad object %s\n' "$1" >&2
      exit 128
    fi
    if [ -f "$SCEN/revlist-fail" ] && awk -v r="$1" '$1 == r { found = 1 } END { exit !found }' "$SCEN/revlist-fail"; then
      printf 'fatal: bad object %s\n' "$1" >&2
      exit 128
    fi
    f="$SCEN/objects/$(printf '%s' "$1" | tr '/' '_')"
    [ -f "$f" ] && cat "$f"
    exit 0 ;;
  rev-parse)
    # the verifier only asks for --is-shallow-repository here (Fix 3).
    # N1 fixtures: shallow-out overrides stdout verbatim and shallow-rc
    # forces a nonzero exit — each alone leaves the verifier fail-closed.
    if [ -f "$SCEN/shallow-out" ]; then
      cat "$SCEN/shallow-out"
    elif [ -f "$SCEN/shallow" ]; then
      echo true
    else
      echo false
    fi
    if [ -f "$SCEN/shallow-rc" ]; then
      exit "$(cat "$SCEN/shallow-rc")"
    fi
    exit 0 ;;
  ls-remote)
    [ "$2" != "credential.helper=" ] || { echo "ISOLATION-VIOLATION: unexpected argv" >> "$LOG"; exit 97; }
    [ -z "$HOME" ] && echo "ISOLATION-VIOLATION: HOME empty" >> "$LOG"
    case "$HOME" in
      */anon-home) : ;;
      *) echo "ISOLATION-VIOLATION: HOME is not the script anon-home" >> "$LOG" ;;
    esac
    [ -n "${GH_TOKEN:-}" ] && echo "ISOLATION-VIOLATION: GH_TOKEN inherited" >> "$LOG"
    [ -n "${GITHUB_TOKEN:-}" ] && echo "ISOLATION-VIOLATION: GITHUB_TOKEN inherited" >> "$LOG"
    url="$2"
    res="$(awk -v u="$url" '$1 == u {print $2; exit}' "$SCEN/lsremote.map" 2>/dev/null)"
    case "$res" in
      ok)        exit 0 ;;
      denied)    printf 'fatal: Repository not found.\n' >&2; exit 128 ;;
      transport) printf 'fatal: Could not resolve host: github.com\n' >&2; exit 128 ;;
      *)         printf 'unrecognized outcome SENTINEL-JWT-BODY\n' >&2; exit 1 ;;
    esac ;;
  *) echo "unexpected git invocation" >> "$LOG"; exit 97 ;;
esac
GITSHIM
  sed -i "s|__SCEN__|$s|; s|__REALGIT__|$REAL_GIT_BIN|" "$gitshim"

  cat > "$curlshim" <<'CURLSHIM'
#!/usr/bin/env bash
# offline curl shim: serves status codes from a fixture map; bodies never exist
SCEN="__SCEN__"
LOG="$SCEN/curl.log"
{ printf 'ARGV='; printf '%q ' "$@"; printf '\nHOME=%s\nGH_TOKEN_SET=%s\nGITHUB_TOKEN_SET=%s\n' "${HOME:-}" "$([ -n "${GH_TOKEN:-}" ] && echo yes || echo no)" "$([ -n "${GITHUB_TOKEN:-}" ] && echo yes || echo no)"; } >> "$LOG"
[ "$1" = "-q" ] || echo "ISOLATION-VIOLATION: first curl arg is not -q" >> "$LOG"
case "$HOME" in
  */anon-home) : ;;
  *) echo "ISOLATION-VIOLATION: curl HOME not isolated" >> "$LOG" ;;
esac
[ -n "${GH_TOKEN:-}" ] && echo "ISOLATION-VIOLATION: curl saw GH_TOKEN" >> "$LOG"
url="${@: -1}"
code="$(awk -v u="$url" '$1 == u {print $2; exit}' "$SCEN/curl.map" 2>/dev/null)"
printf '%s 690\n' "${code:-000}"
exit 0
CURLSHIM
  sed -i "s|__SCEN__|$s|" "$curlshim"
  chmod +x "$gitshim" "$curlshim"
}

# refs fixture: branches/tags/pull/other; object fixtures per dirty ref.
fresh_scenario() { # <name>
  local s="$TESTROOT/$1"
  rm -rf "$s"; mkdir -p "$s/objects"
  make_shims "$s"
  : > "$s/lsremote.map"; : > "$s/curl.map"
  cat > "$s/refs.txt" <<'REFS'
refs/heads/main 1111111111111111111111111111111111111111
refs/tags/v1.0 2222222222222222222222222222222222222222
refs/pull/1/head 3333333333333333333333333333333333333333
refs/pull/9/head 95e2cd593cef74bf4435e0f43b37c820e7de912f
refs/pull/9/merge 4444444444444444444444444444444444444444
refs/notes/commits 5555555555555555555555555555555555555555
REFS
  printf '%s %s\n' "$BLOB" ".soc_token" > "$s/objects/dummy"
  SCEN="$s"
  printf '%s' "$s"
}

mark_dirty() { # <scendir> <refname>
  printf '%s %s\n' "$BLOB" ".soc_token" > "$1/objects/$(printf '%s' "$2" | tr '/' '_')"
}
set_map() { # <scendir> <file:lsremote|curl> <url> <value>  (replaces any exact prior entry)
  local f="$1/$2.map"
  if [ -f "$f" ]; then awk -v u="$3" '$1 != u' "$f" > "$f.tmp"; mv "$f.tmp" "$f"; fi
  printf '%s %s\n' "$3" "$4" >> "$f"
}
default_anon_ok() { # <scendir> — controls behave; subject denied everywhere
  set_map "$1" lsremote "https://github.com/octocat/Hello-World.git" ok
  set_map "$1" lsremote "https://github.com/github/private-www.git" denied
  set_map "$1" lsremote "https://github.com/gm-prog/socopilot.git" denied
  set_map "$1" curl "https://api.github.com/repos/octocat/Hello-World" 200
  set_map "$1" curl "https://api.github.com/repos/github/private-www" 404
  set_map "$1" curl "https://api.github.com/repos/gm-prog/socopilot-nonexistent-probe" 404
  set_map "$1" curl "https://api.github.com/repos/gm-prog/socopilot" 404
  set_map "$1" curl "https://api.github.com/repos/gm-prog/socopilot/git/blobs/b848f4c67b2635dcfd23b0107072eba560b7aeb4" 404
  set_map "$1" curl "https://api.github.com/repos/gm-prog/socopilot/git/blobs/37e1584a99e3e91989a4462842ff8b4eee95bb5d" 404
  set_map "$1" curl "https://api.github.com/repos/gm-prog/socopilot/git/blobs/810cb38876477b74799de8b41970c077689aa86b" 404
  set_map "$1" curl "https://api.github.com/repos/gm-prog/socopilot/git/blobs/bee9402d46abc32296fd645f84d1664bbbcdd137" 404
}

run_verifier() { # <scendir> [url-arg]
  local s="$1"; shift
  OUT=$(cd / && PATH="$s/shims:$PATH" TMPDIR="$s" \
        bash "$VERIFIER" "$@" 2>&1)
  RC=$?
}
run_verifier_cwd() { # <rundir> <scendir> [url-arg] — runs the verifier with CWD inside a local repo (IT21)
  local d="$1" s="$2"; shift 2
  OUT=$(cd "$d" && PATH="$s/shims:$PATH" TMPDIR="$s" \
        bash "$VERIFIER" "$@" 2>&1)
  RC=$?
}

# Generated-shim correctness (Fix 2 / Fix 5): these assertions inspect the
# GENERATED files (not the template), so a quoting regression in make_shims
# can never pass silently. AWK programs must contain literal $1/$2 field
# references, the scenario path must appear only on the SCEN= assignment,
# REALGIT must be the captured absolute real binary (never the shim), no
# backticks may survive, and token variables must be logged as presence
# flags only — never as values.
check_generated_shims() { # <scendir>
  local s="$1" g="$1/shims/git" c="$1/shims/curl"
  if bash -n "$g" && bash -n "$c"; then ok "shim: generated git+curl scripts pass bash -n"; else bad "shim: generated scripts fail bash -n"; fi
  assert_eq "shim: literal awk field ref for revlist fixtures" "$(grep -Fc '$1 == r' "$g")" 2
  assert_eq "shim: literal awk map program in git shim" "$(grep -Fc '$1 == u {print $2; exit}' "$g")" 1
  assert_eq "shim: literal awk map program in curl shim" "$(grep -Fc '$1 == u {print $2; exit}' "$c")" 1
  assert_eq "shim: scenario path only on the SCEN= line (git)" "$(grep -Fc "$s" "$g")" 1
  assert_eq "shim: scenario path only on the SCEN= line (curl)" "$(grep -Fc "$s" "$c")" 1
  assert_contains "shim: REALGIT is the captured real binary" "$(grep -F 'REALGIT=' "$g")" "REALGIT=\"$REAL_GIT_BIN\""
  if [ "$REAL_GIT_BIN" = "$g" ]; then
    bad "shim: REALGIT would recurse into the shim"
  else
    ok "shim: REALGIT is not the scenario shim"
  fi
  case "$REAL_GIT_BIN" in
    "$s"/*) bad "shim: REALGIT inside the scenario/shims dir" ;;
    *) ok "shim: REALGIT outside the scenario/shims dir" ;;
  esac
  assert_eq "shim: no backticks in generated git shim" "$(grep -cF '`' "$g")" 0
  if grep -qF 'GH_TOKEN=%s' "$g" || grep -qF 'GITHUB_TOKEN=%s' "$g" || grep -qF 'GH_TOKEN=%s' "$c" || grep -qF 'GITHUB_TOKEN=%s' "$c"; then
    bad "shim: token VALUE logging present"
  else
    ok "shim: no token values are logged (presence flags only)"
  fi
  assert_eq "shim: GH_TOKEN_SET presence flag logged (git)" "$(grep -Fc 'GH_TOKEN_SET=' "$g")" 1
  assert_eq "shim: GITHUB_TOKEN_SET presence flag logged (curl)" "$(grep -Fc 'GITHUB_TOKEN_SET=' "$c")" 1
}

REAL_HOME="$HOME"

# --- IT1: everything clean + controls valid -> FULLY_PURGED, exit 0 --------
S=$(fresh_scenario it1-full-green); default_anon_ok "$S"
check_generated_shims "$S"
run_verifier "$S"
assert_eq "IT1 exit" "$RC" 0
assert_contains "IT1 verdict" "$OUT" "VERDICT: FULLY_PURGED"
assert_contains "IT1 clean pull refs are not failures" "$OUT" "NOT a purge failure"
assert_contains "IT1 inventories other namespaces" "$OUT" "other namespaces: 1"
assert_not_contains "IT1 no credential in output" "$OUT" "$SENTINEL"
assert_not_contains "IT1 isolation: git probes isolated" "$(cat "$S/git.log")" "ISOLATION-VIOLATION"
assert_not_contains "IT1 isolation: curl probes isolated" "$(cat "$S/curl.log")" "ISOLATION-VIOLATION"
assert_contains "IT1 git anon args disable credential helper" "$(cat "$S/git.log")" "credential.helper="
assert_contains "IT1 clone argv is the canonical URL" "$(head -n 1 "$S/git.log")" "clone --mirror --quiet https://github.com/gm-prog/socopilot.git"
if ls "$S" 2>/dev/null | grep -q '^purge-verify\.'; then bad "IT1 temp dir cleaned"; else ok "IT1 temp dir cleaned"; fi

# --- IT2: residual dirty pull refs, anon denied -> exit 1 -------------------
S=$(fresh_scenario it2-contained); default_anon_ok "$S"
mark_dirty "$S" refs/pull/1/head; mark_dirty "$S" refs/pull/2/head
run_verifier "$S"
assert_eq "IT2 exit" "$RC" 1
assert_contains "IT2 verdict" "$OUT" "VERDICT: CONTAINED_BUT_PURGE_INCOMPLETE"
assert_contains "IT2 names the exposing ref" "$OUT" "refs/pull/1/head"
assert_contains "IT2 still-exposing wording" "$OUT" "STILL EXPOSING"

# --- IT3: pure branch regression -> exit 2, no blind force-push -------------
S=$(fresh_scenario it3-regression); default_anon_ok "$S"
mark_dirty "$S" refs/heads/main
run_verifier "$S"
assert_eq "IT3 exit (pure regression)" "$RC" 2
assert_contains "IT3 verdict" "$OUT" "VERDICT: BRANCH_REGRESSION"
assert_contains "IT3 safe remediation wording" "$OUT" "Do NOT blind force-push"
assert_contains "IT3 names the dirty branch" "$OUT" "refs/heads/main"

# --- IT4: tag-only regression -> exit 2 -------------------------------------
S=$(fresh_scenario it4-tag-regression); default_anon_ok "$S"
mark_dirty "$S" refs/tags/v1.0
run_verifier "$S"
assert_eq "IT4 exit" "$RC" 2
assert_contains "IT4 verdict" "$OUT" "VERDICT: BRANCH_REGRESSION"
assert_contains "IT4 names the dirty tag" "$OUT" "refs/tags/v1.0"

# --- IT5: clone failure -> SCAN_FAILURE exit 3, redacted, probes still run --
S=$(fresh_scenario it5-clone-fail); default_anon_ok "$S"; touch "$S/clone-fails"
run_verifier "$S"
assert_eq "IT5 exit" "$RC" 3
assert_contains "IT5 verdict" "$OUT" "VERDICT: SCAN_FAILURE"
assert_not_contains "IT5 redacts the credential" "$OUT" "$SENTINEL"
assert_contains "IT5 redaction marker present" "$OUT" "[REDACTED]"
assert_contains "IT5 anonymous phase still executed" "$OUT" "Phase 2"

# --- IT6: empty ref inventory is a scan failure, never "clean" --------------
S=$(fresh_scenario it6-empty-refs); default_anon_ok "$S"; : > "$S/refs.txt"
run_verifier "$S"
assert_eq "IT6 exit" "$RC" 3
assert_contains "IT6 verdict" "$OUT" "VERDICT: SCAN_FAILURE"

# --- IT7: validated exposure -> exit 4 ---------------------------------------
S=$(fresh_scenario it7-exposed); default_anon_ok "$S"
set_map "$S" curl "https://api.github.com/repos/gm-prog/socopilot" 200
set_map "$S" curl "https://api.github.com/repos/gm-prog/socopilot/git/blobs/$BLOB" 200
run_verifier "$S"
assert_eq "IT7 exit" "$RC" 4
assert_contains "IT7 verdict" "$OUT" "VERDICT: EXPOSED"
assert_contains "IT7 reports blob status/length only" "$OUT" "200 (690 B)"
assert_not_contains "IT7 no blob body in output" "$OUT" "SENTINEL-JWT-BODY"

# --- IT8: private git control succeeds -> INCONCLUSIVE, never STILL PUBLIC --
S=$(fresh_scenario it8-bad-private-control); default_anon_ok "$S"
set_map "$S" lsremote "https://github.com/github/private-www.git" ok
run_verifier "$S"
assert_eq "IT8 exit" "$RC" 5
assert_contains "IT8 verdict" "$OUT" "VERDICT: INCONCLUSIVE"
assert_not_contains "IT8 no false STILL PUBLIC" "$OUT" "STILL PUBLIC"
assert_not_contains "IT8 no false FULLY_PURGED" "$OUT" "FULLY_PURGED"

# --- IT9: public git control unreachable -> INCONCLUSIVE ---------------------
S=$(fresh_scenario it9-bad-public-control); default_anon_ok "$S"
set_map "$S" lsremote "https://github.com/octocat/Hello-World.git" transport
run_verifier "$S"
assert_eq "IT9 exit" "$RC" 5
assert_contains "IT9 verdict" "$OUT" "VERDICT: INCONCLUSIVE"

# --- IT10: nonexistent control returns 200 -> INCONCLUSIVE ------------------
S=$(fresh_scenario it10-bad-nonexistent-control); default_anon_ok "$S"
set_map "$S" curl "https://api.github.com/repos/gm-prog/socopilot-nonexistent-probe" 200
run_verifier "$S"
assert_eq "IT10 exit" "$RC" 5
assert_contains "IT10 verdict" "$OUT" "VERDICT: INCONCLUSIVE"

# --- IT11: blob endpoint transport failure (000) -> INCONCLUSIVE -------------
S=$(fresh_scenario it11-blob-transport); default_anon_ok "$S"
set_map "$S" curl "https://api.github.com/repos/gm-prog/socopilot/git/blobs/$BLOB" 000
run_verifier "$S"
assert_eq "IT11 exit" "$RC" 5
assert_contains "IT11 verdict" "$OUT" "VERDICT: INCONCLUSIVE"
assert_not_contains "IT11 no false EXPOSED" "$OUT" "VERDICT: EXPOSED"

# --- IT12: unexpected git outcome on subject -> INCONCLUSIVE -----------------
S=$(fresh_scenario it12-subject-unexpected); default_anon_ok "$S"
set_map "$S" lsremote "https://github.com/gm-prog/socopilot.git" unexpected
run_verifier "$S"
assert_eq "IT12 exit" "$RC" 5
assert_contains "IT12 verdict" "$OUT" "VERDICT: INCONCLUSIVE"
assert_not_contains "IT12 raw stderr withheld" "$OUT" "SENTINEL-JWT-BODY"

# --- IT13: wrong repository -> USAGE_ERROR 64, no probes at all --------------
S=$(fresh_scenario it13-wrong-repo); default_anon_ok "$S"
run_verifier "$S" "https://github.com/octocat/Hello-World.git"
assert_eq "IT13 exit" "$RC" 64
assert_contains "IT13 usage error named" "$OUT" "USAGE_ERROR"
assert_not_contains "IT13 rejected argument not echoed" "$OUT" "octocat/Hello-World"
if grep -q "clone" "$S/git.log" 2>/dev/null; then bad "IT13 no git calls for wrong repo"; else ok "IT13 no git calls for wrong repo"; fi

# --- IT14: other-namespace dirty ref counts as incomplete (exit 1) -----------
S=$(fresh_scenario it14-other-ns); default_anon_ok "$S"
mark_dirty "$S" refs/notes/commits
run_verifier "$S"
assert_eq "IT14 exit" "$RC" 1
assert_contains "IT14 verdict" "$OUT" "VERDICT: CONTAINED_BUT_PURGE_INCOMPLETE"
assert_contains "IT14 names the other-namespace ref" "$OUT" "refs/notes/commits"

# --- IT15: confirmed branch regression + a ref that cannot be scanned --------
# Policy A1: the confirmed regression keeps the exit verdict; the inventory
# failure is reported as an additional finding, never silently dropped.
S=$(fresh_scenario it15-regression-plus-partial); default_anon_ok "$S"
mark_dirty "$S" refs/heads/main
printf '%s\n' "refs/pull/1/head" > "$S/revlist-fail"
run_verifier "$S"
assert_eq "IT15 exit (regression beats partial scan)" "$RC" 2
assert_contains "IT15 verdict" "$OUT" "VERDICT: BRANCH_REGRESSION"
assert_contains "IT15 regression finding printed" "$OUT" "BRANCH/TAG REGRESSION"
assert_contains "IT15 unscanned ref named" "$OUT" "refs/pull/1/head"
assert_contains "IT15 scan marked partial" "$OUT" "REF SCAN INCOMPLETE"
assert_contains "IT15 completeness marked unverified" "$OUT" "purge completeness is UNVERIFIED"
assert_contains "IT15 unscanned count line" "$OUT" "Refs unscanned"
assert_not_contains "IT15 no FULLY_PURGED claim" "$OUT" "FULLY_PURGED"

# --- IT16: validated exposure + FAILED authenticated inventory ----------------
# Policy A2: the confirmed exposure keeps the exit verdict; the run explicitly
# reports that purge completeness remains unverified.
S=$(fresh_scenario it16-exposed-plus-clone-fail); default_anon_ok "$S"
touch "$S/clone-fails"
set_map "$S" curl "https://api.github.com/repos/gm-prog/socopilot/git/blobs/$BLOB" 200
run_verifier "$S"
assert_eq "IT16 exit (exposure beats scan failure)" "$RC" 4
assert_contains "IT16 verdict" "$OUT" "VERDICT: EXPOSED"
assert_contains "IT16 exposure finding printed" "$OUT" "EXPOSED: validated anonymous access"
assert_contains "IT16 names the phase-1 failure" "$OUT" "REF INVENTORY FAILED"
assert_contains "IT16 completeness marked unverified" "$OUT" "purge completeness is UNVERIFIED"
assert_not_contains "IT16 no FULLY_PURGED claim" "$OUT" "FULLY_PURGED"

# --- IT17: confirmed regression AND validated exposure ------------------------
# 2026-10-23 policy: EXPOSED outranks BRANCH_REGRESSION (confirmed anonymous
# access means the data is currently accessible — the most urgent demonstrated
# impact); the regression finding must STILL be printed.
S=$(fresh_scenario it17-regression-and-exposed); default_anon_ok "$S"
mark_dirty "$S" refs/heads/main
set_map "$S" curl "https://api.github.com/repos/gm-prog/socopilot/git/blobs/$BLOB" 200
run_verifier "$S"
assert_eq "IT17 exit (exposure outranks regression)" "$RC" 4
assert_contains "IT17 verdict" "$OUT" "VERDICT: EXPOSED"
assert_contains "IT17 regression finding still printed" "$OUT" "BRANCH/TAG REGRESSION"
assert_contains "IT17 exposure finding printed" "$OUT" "EXPOSED: validated anonymous access"
assert_contains "IT17 validated subject line" "$OUT" "SUCCEEDED (validated exposure)"
assert_contains "IT17 exposure next action" "$OUT" "escalate immediately"
assert_not_contains "IT17 no FULLY_PURGED claim" "$OUT" "FULLY_PURGED"

# --- IT18: confirmed regression + invalid anonymous controls ------------------
# Policy A4: the regression is not hidden behind INCONCLUSIVE; the invalid
# controls are reported as an additional finding.
S=$(fresh_scenario it18-regression-invalid-controls); default_anon_ok "$S"
mark_dirty "$S" refs/heads/main
set_map "$S" lsremote "https://github.com/github/private-www.git" ok
run_verifier "$S"
assert_eq "IT18 exit (regression beats invalid controls)" "$RC" 2
assert_contains "IT18 verdict" "$OUT" "VERDICT: BRANCH_REGRESSION"
assert_contains "IT18 regression finding printed" "$OUT" "BRANCH/TAG REGRESSION"
assert_contains "IT18 invalid-control finding printed" "$OUT" "anonymous controls invalid"
assert_not_contains "IT18 no INCONCLUSIVE verdict" "$OUT" "VERDICT: INCONCLUSIVE"

# --- IT19: invalid controls + a bare HTTP 200 on the subject blob -------------
# Policy A5: without a behaving control matrix a 200 alone is NEVER a
# validated anonymous exposure — INCONCLUSIVE, hit reported as UNVALIDATED.
S=$(fresh_scenario it19-unvalidated-hit); default_anon_ok "$S"
set_map "$S" curl "https://api.github.com/repos/github/private-www" 200
set_map "$S" curl "https://api.github.com/repos/gm-prog/socopilot/git/blobs/$BLOB" 200
run_verifier "$S"
assert_eq "IT19 exit" "$RC" 5
assert_contains "IT19 verdict" "$OUT" "VERDICT: INCONCLUSIVE"
assert_not_contains "IT19 no EXPOSED verdict" "$OUT" "VERDICT: EXPOSED"
assert_not_contains "IT19 no validated-exposure claim" "$OUT" "validated exposure"
assert_contains "IT19 hit reported as unvalidated" "$OUT" "UNVALIDATED"
assert_not_contains "IT19 no false STILL PUBLIC" "$OUT" "STILL PUBLIC"

# --- IT20: partial scan + confirmed dirty pull refs ---------------------------
# Documented policy: CONTAINED_BUT_PURGE_INCOMPLETE (1) requires a COMPLETE
# scan — an unscanned ref could be a dirty branch, so "branches/tags clean"
# must not be claimable on partial evidence. The confirmed dirty pull ref is
# still printed under the SCAN_FAILURE verdict.
S=$(fresh_scenario it20-partial-plus-dirty-pull); default_anon_ok "$S"
mark_dirty "$S" refs/pull/1/head
printf '%s\n' "refs/pull/9/merge" > "$S/revlist-fail"
run_verifier "$S"
assert_eq "IT20 exit (incomplete scan outranks incomplete purge)" "$RC" 3
assert_contains "IT20 verdict" "$OUT" "VERDICT: SCAN_FAILURE"
assert_contains "IT20 dirty pull ref still printed" "$OUT" "STILL EXPOSING"
assert_contains "IT20 unscanned ref named" "$OUT" "refs/pull/9/merge"
assert_contains "IT20 completeness marked unverified" "$OUT" "purge completeness is UNVERIFIED"
assert_not_contains "IT20 no CONTAINED verdict" "$OUT" "VERDICT: CONTAINED_BUT_PURGE_INCOMPLETE"

# --- IT21 (Fix 1): mirror-only leak; membership check must be mirror-scoped --
# REAL local git repositories (fully offline): the caller repo is CLEAN, the
# mirror carries a SYNTHETIC leaked blob reachable ONLY from
# refs/pull/123/head. The shim passes for-each-ref/rev-list through to the
# real git binary using the -C directory the verifier actually supplied; the
# synthetic OID is translated to the documented leaked-blob ID because the
# checker only searches for the four documented IDs. Under the pre-fix
# implementation (rev-list WITHOUT -C, executed in the caller's CWD) this
# scenario returned FULLY_PURGED — see the turn-17 report for the
# demonstration snippet run against the same fixtures.
S=$(fresh_scenario it21-mirror-only-leak)
touch "$S/real-git-passthrough" "$S/mirror-fixture-marker"
git init -q -b main "$S/caller"
git -C "$S/caller" -c user.name=t -c user.email=t@example.com commit -q --allow-empty -m caller
# main gets a clean empty base commit; the leak lives ONLY on an orphan
# commit referenced by refs/pull/123/head, so a correct run must report
# CONTAINED_BUT_PURGE_INCOMPLETE (verdict 1), not a branch regression.
git init -q -b main "$S/mirror-fixture"
git -C "$S/mirror-fixture" -c user.name=t -c user.email=t@example.com commit -q --allow-empty -m base
git -C "$S/mirror-fixture" checkout -q --orphan leaktmp
printf 'SYNTHETIC-FIX1-LEAK-PAYLOAD-NOT-A-REAL-SECRET\n' > "$S/mirror-fixture/leak.txt"
git -C "$S/mirror-fixture" add leak.txt
git -C "$S/mirror-fixture" -c user.name=t -c user.email=t@example.com commit -q -m leak
SYNTH=$(git -C "$S/mirror-fixture" rev-parse HEAD:leak.txt)
printf '%s\n' "$SYNTH" > "$S/synthoid"
git -C "$S/mirror-fixture" update-ref refs/pull/123/head HEAD
git -C "$S/mirror-fixture" checkout -q main
git -C "$S/mirror-fixture" branch -q -D leaktmp
default_anon_ok "$S"
run_verifier_cwd "$S/caller" "$S"
assert_eq "IT21 exit (mirror-only leak detected)" "$RC" 1
assert_contains "IT21 verdict" "$OUT" "VERDICT: CONTAINED_BUT_PURGE_INCOMPLETE"
assert_contains "IT21 names the mirror-only dirty ref" "$OUT" "refs/pull/123/head"
assert_contains "IT21 still-exposing wording" "$OUT" "STILL EXPOSING"
assert_not_contains "IT21 no clean verdict" "$OUT" "VERDICT: FULLY_PURGED"

# --- IT22 (Fix 2): userinfo argument rejected; never echoed, never cloned ----
S=$(fresh_scenario it22-userinfo-rejected); default_anon_ok "$S"
run_verifier "$S" "https://user:secret@github.com/gm-prog/socopilot.git"
assert_eq "IT22 exit" "$RC" 64
assert_contains "IT22 usage error named" "$OUT" "USAGE_ERROR"
assert_not_contains "IT22 secret absent from output" "$OUT" "secret"
if grep -q "clone" "$S/git.log" 2>/dev/null; then bad "IT22 no clone for rejected input"; else ok "IT22 no clone for rejected input"; fi

# --- IT23 (Fix 2): supported alternate form; clone gets ONLY the canonical URL
S=$(fresh_scenario it23-canonical-clone); default_anon_ok "$S"
run_verifier "$S" "git@github.com:gm-prog/socopilot.git"
assert_eq "IT23 exit" "$RC" 0
assert_contains "IT23 verdict" "$OUT" "VERDICT: FULLY_PURGED"
CLONEARGV=$(head -n 1 "$S/git.log")
assert_contains "IT23 clone argv is the canonical URL" "$CLONEARGV" "clone --mirror --quiet https://github.com/gm-prog/socopilot.git"
assert_not_contains "IT23 raw argv form not forwarded" "$CLONEARGV" "git@github.com:"

# --- IT24 (Fix 3): shallow mirror -> SCAN_FAILURE, never clean ---------------
S=$(fresh_scenario it24-shallow); default_anon_ok "$S"; touch "$S/shallow"
run_verifier "$S"
assert_eq "IT24 exit" "$RC" 3
assert_contains "IT24 verdict" "$OUT" "VERDICT: SCAN_FAILURE"
assert_contains "IT24 shallow finding" "$OUT" "SHALLOW MIRROR"
assert_contains "IT24 completeness unverified" "$OUT" "purge completeness is UNVERIFIED"
assert_contains "IT24 next action" "$OUT" "Repair the authenticated clone/ref inventory"
assert_not_contains "IT24 no clean verdict" "$OUT" "FULLY_PURGED"
assert_not_contains "IT24 no unqualified clean claim" "$OUT" "CLEAN:"

# --- IT25 (Fix 3): shallow mirror + confirmed exposure -> EXPOSED still wins --
S=$(fresh_scenario it25-shallow-exposed); default_anon_ok "$S"; touch "$S/shallow"
set_map "$S" curl "https://api.github.com/repos/gm-prog/socopilot/git/blobs/$BLOB" 200
run_verifier "$S"
assert_eq "IT25 exit (exposure over shallow scan)" "$RC" 4
assert_contains "IT25 verdict" "$OUT" "VERDICT: EXPOSED"
assert_contains "IT25 exposure finding printed" "$OUT" "EXPOSED: validated anonymous access"
assert_contains "IT25 shallow finding also printed" "$OUT" "SHALLOW MIRROR"
assert_contains "IT25 completeness unverified" "$OUT" "purge completeness is UNVERIFIED"
assert_not_contains "IT25 no clean verdict" "$OUT" "FULLY_PURGED"

# --- IT26 (Fix 3): for-each-ref partial rows + nonzero exit -> scan failure ---
S=$(fresh_scenario it26-refenum-fails); default_anon_ok "$S"; touch "$S/refenum-fails"
run_verifier "$S"
assert_eq "IT26 exit" "$RC" 3
assert_contains "IT26 verdict" "$OUT" "VERDICT: SCAN_FAILURE"
assert_contains "IT26 enumeration failure named" "$OUT" "REF ENUMERATION FAILED"
assert_not_contains "IT26 partial rows never summarized as inventory" "$OUT" "Refs inventoried"
assert_not_contains "IT26 no clean verdict" "$OUT" "FULLY_PURGED"
assert_not_contains "IT26 no unqualified clean claim" "$OUT" "CLEAN:"

# --- IT27 (Fix 3): shallow mirror + confirmed regression -> regression wins ---
S=$(fresh_scenario it27-shallow-regression); default_anon_ok "$S"; touch "$S/shallow"
mark_dirty "$S" refs/heads/main
run_verifier "$S"
assert_eq "IT27 exit (regression over shallow scan)" "$RC" 2
assert_contains "IT27 verdict" "$OUT" "VERDICT: BRANCH_REGRESSION"
assert_contains "IT27 regression finding printed" "$OUT" "BRANCH/TAG REGRESSION"
assert_contains "IT27 shallow finding also printed" "$OUT" "SHALLOW MIRROR"
assert_not_contains "IT27 no clean verdict" "$OUT" "FULLY_PURGED"

# --- IT28 (Fix 5): scan failure + inconclusive controls -> scan failure wins --
S=$(fresh_scenario it28-scanfail-invalid-controls); default_anon_ok "$S"
touch "$S/clone-fails"
set_map "$S" lsremote "https://github.com/github/private-www.git" ok
run_verifier "$S"
assert_eq "IT28 exit (scan failure over invalid controls)" "$RC" 3
assert_contains "IT28 verdict" "$OUT" "VERDICT: SCAN_FAILURE"
assert_contains "IT28 inventory failure printed" "$OUT" "AUTHENTICATED INVENTORY FAILED"
assert_contains "IT28 invalid controls also printed" "$OUT" "anonymous controls invalid"
assert_not_contains "IT28 no clean verdict" "$OUT" "FULLY_PURGED"

# --- IT29 (Fix 3): unusable TMPDIR -> deterministic SCAN_FAILURE, no scans ----
S=$(fresh_scenario it29-tmpdir-failure); default_anon_ok "$S"
mkdir "$S/nodir" && chmod 500 "$S/nodir"
OUT=$(cd / && PATH="$S/shims:$PATH" TMPDIR="$S/nodir" bash "$VERIFIER" 2>&1)
RC=$?
chmod 700 "$S/nodir"
assert_eq "IT29 exit" "$RC" 3
assert_contains "IT29 message" "$OUT" "cannot create a private temporary directory"

# --- IT30 (Fix 5): exposure + regression + partial scan -> 4, three findings --
S=$(fresh_scenario it30-triple); default_anon_ok "$S"
mark_dirty "$S" refs/heads/main
printf '%s\n' "refs/pull/9/merge" > "$S/revlist-fail"
set_map "$S" curl "https://api.github.com/repos/gm-prog/socopilot/git/blobs/$BLOB" 200
run_verifier "$S"
assert_eq "IT30 exit (exposure over regression over partial scan)" "$RC" 4
assert_contains "IT30 verdict" "$OUT" "VERDICT: EXPOSED"
assert_contains "IT30 exposure finding" "$OUT" "EXPOSED: validated anonymous access"
assert_contains "IT30 regression finding still printed" "$OUT" "BRANCH/TAG REGRESSION"
assert_contains "IT30 partial-scan finding still printed" "$OUT" "SCAN PARTIAL"
assert_contains "IT30 exposure next action" "$OUT" "escalate immediately"
assert_not_contains "IT30 no clean verdict" "$OUT" "FULLY_PURGED"
assert_not_contains "IT30 no unqualified clean claim" "$OUT" "CLEAN:"

# --- IT31 (Fix 1): rev-list emits the leaked blob then fails -> hit retained
# The partial scan must keep the confirmed branch hit (regression verdict)
# AND mark the ref/scan incomplete; no unqualified clean claim may appear.
S=$(fresh_scenario it31-emit-then-fail); default_anon_ok "$S"
printf '%s\n' "refs/heads/main" > "$S/emit-then-fail"
run_verifier "$S"
assert_eq "IT31 exit (confirmed hit survives failed rev-list)" "$RC" 2
assert_contains "IT31 verdict" "$OUT" "VERDICT: BRANCH_REGRESSION"
assert_contains "IT31 dirty branch still recorded" "$OUT" "DIRTY           refs/heads/main"
assert_contains "IT31 ref also marked partially scanned" "$OUT" "PARTIALLY SCANNED refs/heads/main"
assert_contains "IT31 partial marked" "$OUT" "REF SCAN INCOMPLETE"
assert_contains "IT31 completeness unverified" "$OUT" "purge completeness is UNVERIFIED"
assert_not_contains "IT31 no unqualified clean claim" "$OUT" "CLEAN:"

# --- IT32 (Fix 5): environment tokens are never logged, only presence flags --
S=$(fresh_scenario it32-token-logging); default_anon_ok "$S"
OUT=$(cd / && PATH="$S/shims:$PATH" TMPDIR="$S" \
      GH_TOKEN='SOCOPILOT-FAKE-TOKEN-SENTINEL-one' GITHUB_TOKEN='SOCOPILOT-FAKE-TOKEN-SENTINEL-two' \
      bash "$VERIFIER" 2>&1)
RC=$?
assert_eq "IT32 exit" "$RC" 0
assert_contains "IT32 verdict" "$OUT" "VERDICT: FULLY_PURGED"
assert_not_contains "IT32 sentinel absent from output" "$OUT" "SOCOPILOT-FAKE-TOKEN-SENTINEL"
assert_not_contains "IT32 sentinel absent from git log" "$(cat "$S/git.log")" "SOCOPILOT-FAKE-TOKEN-SENTINEL"
assert_not_contains "IT32 sentinel absent from curl log" "$(cat "$S/curl.log")" "SOCOPILOT-FAKE-TOKEN-SENTINEL"
assert_contains "IT32 authenticated phase saw tokens (presence only)" "$(cat "$S/git.log")" "GH_TOKEN_SET=yes"
assert_contains "IT32 anon git probes isolated (no token)" "$(cat "$S/git.log")" "GH_TOKEN_SET=no"
assert_contains "IT32 anon curl probes isolated (no token)" "$(cat "$S/curl.log")" "GH_TOKEN_SET=no"

# --- IT33 (Fix 3): unscanned branch ref, no hits -> no clean claim, exit 3 ---
S=$(fresh_scenario it33-unscanned-branch-nohit); default_anon_ok "$S"
printf '%s\n' "refs/heads/main" > "$S/revlist-fail"
run_verifier "$S"
assert_eq "IT33 exit (unscanned branch ref blocks clean)" "$RC" 3
assert_contains "IT33 verdict" "$OUT" "VERDICT: SCAN_FAILURE"
assert_contains "IT33 unscanned ref named" "$OUT" "refs/heads/main"
assert_contains "IT33 branch cleanliness unverified" "$OUT" "branch/tag cleanliness is UNVERIFIED"
assert_not_contains "IT33 no unqualified clean claim" "$OUT" "CLEAN:"
assert_not_contains "IT33 no FULLY_PURGED" "$OUT" "FULLY_PURGED"

# --- IT34 (Fix 4): bare 301 on subject metadata is NOT a validated hit -------
S=$(fresh_scenario it34-redirect-301); default_anon_ok "$S"
set_map "$S" curl "https://api.github.com/repos/gm-prog/socopilot" 301
run_verifier "$S"
assert_eq "IT34 exit (redirect is inconclusive, not exposure)" "$RC" 5
assert_contains "IT34 verdict" "$OUT" "VERDICT: INCONCLUSIVE"
assert_not_contains "IT34 no EXPOSED verdict" "$OUT" "VERDICT: EXPOSED"
assert_not_contains "IT34 no validated-exposure wording" "$OUT" "validated exposure"
assert_contains "IT34 redirect classified UNEXPECTED" "$OUT" "UNEXPECTED"
assert_contains "IT34 probes reported unusable" "$OUT" "anonymous probes unusable"

# --- N1-TEST-1 (N1): shallow check prints "false" but exits 9 -> fail closed -
S=$(fresh_scenario n1-false-nonzero); default_anon_ok "$S"
printf 'false\n' > "$S/shallow-out"; printf '9\n' > "$S/shallow-rc"
run_verifier "$S"
assert_eq "N1-TEST-1 exit (failed shallow check blocks clean)" "$RC" 3
assert_contains "N1-TEST-1 verdict" "$OUT" "VERDICT: SCAN_FAILURE"
assert_contains "N1-TEST-1 unknown classification" "$OUT" "SHALLOW STATUS UNKNOWN"
assert_contains "N1-TEST-1 completeness finding" "$OUT" "INVENTORY INCOMPLETE: mirror is shallow or shallow status undetermined"
assert_not_contains "N1-TEST-1 no CLEAN claim" "$OUT" "CLEAN:"
assert_not_contains "N1-TEST-1 no FULLY_PURGED" "$OUT" "FULLY_PURGED"

# --- N1-TEST-2 (N1): malformed shallow output with exit 0 -> unknown --------
S=$(fresh_scenario n1-malformed); default_anon_ok "$S"
printf 'BANANA\n' > "$S/shallow-out"
run_verifier "$S"
assert_eq "N1-TEST-2 exit (malformed shallow output blocks clean)" "$RC" 3
assert_contains "N1-TEST-2 verdict" "$OUT" "VERDICT: SCAN_FAILURE"
assert_contains "N1-TEST-2 unknown classification" "$OUT" "SHALLOW STATUS UNKNOWN"
assert_not_contains "N1-TEST-2 no CLEAN claim" "$OUT" "CLEAN:"
assert_not_contains "N1-TEST-2 no FULLY_PURGED" "$OUT" "FULLY_PURGED"

# --- N1-TEST-3 (N1): empty shallow output + nonzero exit -> unknown ---------
S=$(fresh_scenario n1-empty-rc1); default_anon_ok "$S"
: > "$S/shallow-out"; printf '1\n' > "$S/shallow-rc"
run_verifier "$S"
assert_eq "N1-TEST-3 exit (empty + failed shallow check blocks clean)" "$RC" 3
assert_contains "N1-TEST-3 verdict" "$OUT" "VERDICT: SCAN_FAILURE"
assert_contains "N1-TEST-3 unknown classification" "$OUT" "SHALLOW STATUS UNKNOWN"
assert_not_contains "N1-TEST-3 no CLEAN claim" "$OUT" "CLEAN:"
assert_not_contains "N1-TEST-3 no FULLY_PURGED" "$OUT" "FULLY_PURGED"

# --- N1-TEST-4 (N1): fail-closed does NOT suppress a confirmed hit ----------
S=$(fresh_scenario n1-hit-precedence); default_anon_ok "$S"
printf 'BANANA\n' > "$S/shallow-out"
printf 'b848f4c67b2635dcfd23b0107072eba560b7aeb4 .soc_token\n' > "$S/objects/refs_heads_main"
run_verifier "$S"
assert_eq "N1-TEST-4 exit (confirmed regression outranks failed shallow check)" "$RC" 2
assert_contains "N1-TEST-4 verdict" "$OUT" "VERDICT: BRANCH_REGRESSION"
assert_contains "N1-TEST-4 hit retained" "$OUT" "DIRTY           refs/heads/main"
assert_contains "N1-TEST-4 unknown also reported" "$OUT" "SHALLOW STATUS UNKNOWN"
assert_not_contains "N1-TEST-4 no CLEAN claim" "$OUT" "CLEAN:"

# --- N2-TEST: real-git rev-list passthrough preserves rc, stderr, stdout ----
S=$(fresh_scenario n2-passthru-fidelity); default_anon_ok "$S"
touch "$S/real-git-passthrough"
FIX="$S/realrepo"
git init -q -b main "$FIX"
git -C "$FIX" -c user.name=t -c user.email=t@example.com commit -q --allow-empty -m base
BADID=0123456789abcdef0123456789abcdef01234567
DOUT=$(git -C "$FIX" rev-list --objects "$BADID" 2> "$S/direct.err"); DRC=$?
SOUT=$(cd / && PATH="$S/shims:$PATH" git -C "$FIX" rev-list --objects "$BADID" 2> "$S/shim.err"); SRC=$?
if [ "$DRC" -ne 0 ]; then ok "N2-TEST direct real git fails on invalid object (rc=$DRC)"; else bad "N2-TEST fixture broken: direct real git succeeded"; fi
assert_eq "N2-TEST shim preserves real exit status" "$SRC" "$DRC"
assert_eq "N2-TEST shim preserves real stderr" "$(cat "$S/shim.err")" "$(cat "$S/direct.err")"
assert_eq "N2-TEST shim preserves real stdout" "$SOUT" "$DOUT"
# passthrough stays OFF without the marker: the shim answers from its map
S2=$(fresh_scenario n2-marker-absent); default_anon_ok "$S2"
MOUT=$(cd / && PATH="$S2/shims:$PATH" git -C "$FIX" for-each-ref --format='%(refname) %(objectname)')
assert_contains "N2-TEST marker absent -> shim fixture map answers" "$MOUT" "refs/tags/v1.0 2222222222222222222222222222222222222222"
assert_not_contains "N2-TEST marker absent -> real repo not consulted" "$MOUT" "$(git -C "$FIX" rev-parse refs/heads/main)"
# synthetic object-ID rewrite still works on the successful passthrough path
S3=$(fresh_scenario n2-synthoid); default_anon_ok "$S3"
touch "$S3/real-git-passthrough"
FIX3="$S3/repo"
git init -q -b main "$FIX3"
printf 'synthetic-n2-payload\n' > "$FIX3/f.txt"
git -C "$FIX3" add f.txt
git -C "$FIX3" -c user.name=t -c user.email=t@example.com commit -q -m n2
SYNTH=$(git -C "$FIX3" rev-parse HEAD:f.txt)
printf '%s\n' "$SYNTH" > "$S3/synthoid"
LOUT=$(cd / && PATH="$S3/shims:$PATH" git -C "$FIX3" rev-list --objects refs/heads/main); LRC=$?
assert_eq "N2-TEST synthoid passthrough rc" "$LRC" 0
assert_contains "N2-TEST synthoid rewrite on success path" "$LOUT" "b848f4c67b2635dcfd23b0107072eba560b7aeb4 f.txt"
assert_contains "N2-TEST synthoid passthrough returns real objects" "$LOUT" "$(git -C "$FIX3" rev-parse refs/heads/main)"

# ===========================================================================
echo "== docs guard: runbook payload hygiene (Fix 4) =="
# ===========================================================================
DOC_RUNBOOK="$SCRIPT_DIR/../../docs/SECURITY_RUNBOOK.md"
DOC_TICKET="$SCRIPT_DIR/../../docs/GITHUB_SUPPORT_TICKET.md"
[ -f "$DOC_RUNBOOK" ] || { echo "runbook not found: $DOC_RUNBOOK"; exit 1; }
[ -f "$DOC_TICKET" ] || { echo "ticket not found: $DOC_TICKET"; exit 1; }
RB=$(cat "$DOC_RUNBOOK"); TK=$(cat "$DOC_TICKET")
assert_not_contains "runbook: no predictable payload path" "$RB" "/tmp/login-payload.json"
assert_not_contains "ticket: no payload path at all" "$TK" "login-payload.json"
assert_contains "runbook: umask set before any file creation" "$RB" "umask 077"
assert_contains "runbook: private dir via mktemp" "$RB" 'mktemp -d "${TMPDIR:-/tmp}/socopilot-login'
assert_contains "runbook: scoped cleanup trap on EXIT" "$RB" "trap cleanup_payload EXIT"
assert_contains "runbook: INT exits through cleanup" "$RB" "trap 'exit 130' INT"
assert_contains "runbook: placeholders, not real credentials" "$RB" '<throwaway-password>'
dgline() { grep -nF -- "$1" "$DOC_RUNBOOK" | head -1 | cut -d: -f1; }
L_UMASK=$(dgline '  umask 077')   # the indented code line inside the subshell, not the prose mention
L_MKTMP=$(dgline 'mktemp -d "${TMPDIR:-/tmp}/socopilot-login')
L_ASSIGN=$(dgline 'payload_file="$payload_dir/login-payload.json"')
L_WRITE=$(dgline "printf '%s\n' '{\"tenant_name\"")
L_CHMOD=$(dgline 'chmod 600 "$payload_file"')
L_CURL=$(dgline '--data-binary "@$payload_file"')
if [ -n "$L_UMASK" ] && [ -n "$L_MKTMP" ] && [ -n "$L_ASSIGN" ] && [ -n "$L_WRITE" ] && [ -n "$L_CHMOD" ] && [ -n "$L_CURL" ] \
   && [ "$L_UMASK" -lt "$L_MKTMP" ] && [ "$L_MKTMP" -lt "$L_ASSIGN" ] && [ "$L_ASSIGN" -lt "$L_WRITE" ] \
   && [ "$L_WRITE" -lt "$L_CHMOD" ] && [ "$L_CHMOD" -lt "$L_CURL" ]; then
  ok "runbook: umask -> mktemp -> assign -> write -> chmod 600 -> curl ordering"
else
  bad "runbook: payload ordering" "umask=$L_UMASK mktemp=$L_MKTMP assign=$L_ASSIGN write=$L_WRITE chmod=$L_CHMOD curl=$L_CURL"
fi

# Fix 6: the whole payload lifecycle must live inside a subshell (traps can
# never outlive it), creation and chmod 600 must be failure-guarded, and the
# cleanup lifecycle must sit inside the subshell boundary.
assert_contains "runbook: payload creation is failure-guarded" "$RB" '> "$payload_file" \'
assert_contains "runbook: cleanup-on-failure guard present" "$RB" '|| { cleanup_payload; exit 1; }'
assert_contains "runbook: chmod 600 is failure-guarded" "$RB" 'chmod 600 "$payload_file" ||'
RB_MARKER=$(dgline 'payload lifecycle is scoped to this subshell')
RB_OPEN=$((RB_MARKER + 1))
RB_OPEN_LINE=$(sed -n "${RB_OPEN}p" "$DOC_RUNBOOK")
assert_eq "runbook: payload block opens a subshell" "$RB_OPEN_LINE" "("
RB_CLOSE=$(awk -v o="$RB_MARKER" 'NR > o && /^\)$/ {print NR; exit}' "$DOC_RUNBOOK")
L_TRAP=$(dgline 'trap cleanup_payload EXIT')
L_LASTCURL=$(dgline 'http://localhost:8000/api/v1/auth/login')
if [ -n "$RB_MARKER" ] && [ -n "$RB_CLOSE" ] && [ "$RB_OPEN" -lt "$L_UMASK" ] && [ "$L_TRAP" -gt "$RB_OPEN" ] \
   && [ -n "$L_LASTCURL" ] && [ "$L_LASTCURL" -lt "$RB_CLOSE" ]; then
  ok "runbook: traps and both curl sequences live inside the subshell boundary"
else
  bad "runbook: subshell/cleanup boundary" "marker=$RB_MARKER open=$RB_OPEN umask=$L_UMASK trap=$L_TRAP lastcurl=$L_LASTCURL close=$RB_CLOSE"
fi

# Fix 7: the ticket cross-reference must point at runbook section 4 (not 8).
assert_contains "ticket: precedence note points to runbook §4" "$TK" "docs/SECURITY_RUNBOOK.md §4"
assert_not_contains "ticket: stale §8 cross-reference is gone" "$TK" "SECURITY_RUNBOOK.md §8"

# Fix 6 offline dry-run: execute the extracted snippet with a curl stub on
# PATH (no network possible); prove lifecycle, argv hygiene, and cleanup.
STUBDIR="$TESTROOT/curl-stub"; mkdir -p "$STUBDIR" "$TESTROOT/snippet-tmp"
cat > "$STUBDIR/curl" <<'STUB'
#!/usr/bin/env bash
{ printf 'ARGV='; printf '%q ' "$@"; printf '\n'; } >> "$CURL_STUB_LOG"
printf '401 '
STUB
chmod +x "$STUBDIR/curl"
sed -n "${RB_OPEN},${RB_CLOSE}p" "$DOC_RUNBOOK" > "$TESTROOT/snippet.sh"
CURL_STUB_LOG="$TESTROOT/curl-stub.log"; export CURL_STUB_LOG; : > "$CURL_STUB_LOG"
SNIP_OUT=$(cd "$TESTROOT" && PATH="$STUBDIR:$PATH" TMPDIR="$TESTROOT/snippet-tmp" bash "$TESTROOT/snippet.sh" 2>&1)
SNIP_RC=$?
assert_eq "runbook snippet dry-run exit" "$SNIP_RC" 0
assert_contains "runbook snippet: proxied login via stub" "$(cat "$CURL_STUB_LOG")" "http://localhost:3000/api/v1/auth/login"
assert_contains "runbook snippet: direct login via stub" "$(cat "$CURL_STUB_LOG")" "http://localhost:8000/api/v1/auth/login"
assert_contains "runbook snippet: payload passed via --data-binary" "$(cat "$CURL_STUB_LOG")" "--data-binary"
assert_not_contains "runbook snippet: JSON never in curl argv" "$(cat "$CURL_STUB_LOG")" "tenant_name"
assert_not_contains "runbook snippet: placeholder password never in argv" "$(cat "$CURL_STUB_LOG")" "<throwaway-password>"
if [ -z "$(ls -A "$TESTROOT/snippet-tmp" 2>/dev/null)" ]; then
  ok "runbook snippet: private dir cleaned up on exit"
else
  bad "runbook snippet: private dir cleaned up on exit" "leftovers: $(ls -A "$TESTROOT/snippet-tmp" | tr '\n' ' ')"
fi

# ===========================================================================
echo
echo "== results: $PASS passed, $FAIL failed =="
[ "$FAIL" -eq 0 ] || exit 1
exit 0
