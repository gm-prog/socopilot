#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# verify-github-purge.sh — defensible verification of the 2026-09-23 history
# purge and of anonymous access for EXACTLY ONE repository: gm-prog/socopilot.
#
# 2026-10-22 revision (supersedes the 2026-09-29 single-environment version):
#   * AUTHENTICATED ref inventory (operator's normal Git auth) is a separate,
#     explicitly labelled phase from ANONYMOUS probes (empty temp HOME, no
#     token variables, no git config, credential helpers and askpass disabled,
#     no interactive prompts, `curl -q` as the FIRST curl option so no default
#     curl config or .netrc is loaded).
#   * Every advertised ref is inventoried and scanned: refs/heads/*,
#     refs/tags/*, refs/pull/*, and any other namespace in the mirror.
#   * Verdicts come from an explicit precedence state machine
#     (classify_verdict) so an invalid control can never produce a confirmed
#     verdict and no finding is silently lost.
#   * Residual refs/pull/* are reported individually: refs WITHOUT leaked-blob
#     reachability are NOT purge failures; refs WITH reachability are never
#     called harmless.
#
# 2026-10-23 revision (supersedes the 2026-10-22 precedence):
#   * EXPOSED outranks BRANCH_REGRESSION: confirmed anonymous access means
#     the data is currently accessible — the most urgent demonstrated impact.
#     A confirmed regression is still never obscured by scan or control
#     failures, and confirmed findings are never dropped (see precedence).
#   * A ref whose reachability scan fails (git rev-list error) is reported as
#     UNSCANNED with UNKNOWN purge status — never as clean.
#   * A raw anonymous subject hit only counts as EXPOSED when the whole
#     control matrix behaved as documented; otherwise it is reported as
#     UNVALIDATED and can never yield exit 4.
#   * The mirror must be non-shallow and completely enumerated: shallow
#     mirrors and ref-enumeration failures are scan failures, never a clean
#     verdict, yet they never hide a confirmed higher-priority finding.
#   * The repository argument must EXACTLY match a documented supported form
#     (nothing is trimmed or stripped); the authenticated clone always uses
#     the fixed canonical URL and a rejected argument is never echoed.
#   * Reachability is TRI-STATE per blob (Fix 1): MATCH (confirmed positive —
#     kept even when rev-list failed afterwards), NO MATCH (complete scan),
#     or FAILED/UNKNOWN (rev-list or the membership analysis broke; never a
#     clean miss). A ref with a confirmed hit plus a later failure is
#     reported BOTH as DIRTY/STILL EXPOSING and as PARTIALLY SCANNED.
#   * A namespace is called CLEAN only when the mirror is known non-shallow
#     and every ref was successfully scanned; otherwise any "no hit" wording
#     is explicitly labelled UNVERIFIED (Fix 3).
#   * The shallow check itself must SUCCEED: the exit status of
#     `git rev-parse --is-shallow-repository` is validated, so a nonzero
#     exit or unrecognized output can never leave SHALLOW="no" (N1: the
#     completeness gate fails closed).
#   * A bare HTTP 301 on a subject metadata probe is NOT a proven hit:
#     redirects are neither followed nor verified, so it is reported
#     UNEXPECTED and makes the probes unusable instead of confirming
#     exposure (Fix 4).
#
# Exit codes:
#   0  FULLY_PURGED                    inventory completed with EVERY ref
#                                      scanned on a NON-SHALLOW mirror; none
#                                      of the leaked blobs is reachable from
#                                      ANY inspected ref; controls valid;
#                                      anonymous subject access DENIED on
#                                      every checked path.
#   1  CONTAINED_BUT_PURGE_INCOMPLETE  branches/tags clean; non-branch refs
#                                      (e.g. historical refs/pull/*) still
#                                      retain leaked-blob reachability;
#                                      validated anonymous checks deny access.
#                                      Requires a COMPLETE, non-shallow scan
#                                      and a conclusive anonymous phase: a
#                                      scan failure or inconclusive probes
#                                      outrank it, so "branches/tags clean"
#                                      is never claimed on partial evidence.
#   2  BRANCH_REGRESSION               a leaked blob is reachable from a
#                                      branch OR tag ref. Urgent. Second only
#                                      to validated anonymous exposure: it
#                                      outranks scan failures and invalid
#                                      controls, and is never obscured by
#                                      them.
#   3  SCAN_FAILURE                    authenticated clone/fetch, ref
#                                      enumeration, shallow-mirror check, or
#                                      reachability scan failed, or was
#                                      PARTIAL (some refs could not be
#                                      scanned). An incomplete inventory
#                                      cannot support a successful purge
#                                      claim; it never proves exposure by
#                                      itself, but it blocks a clean verdict.
#   4  EXPOSED                         controls valid; anonymous probes confirm
#                                      subject or leaked-blob access. The
#                                      HIGHEST-priority confirmed finding:
#                                      the data is currently accessible.
#                                      Reported even when the authenticated
#                                      inventory failed, was shallow, or was
#                                      partial; the run then explicitly
#                                      reports that purge completeness is
#                                      UNVERIFIED.
#   5  INCONCLUSIVE                    controls invalid/contradictory, or
#                                      anonymous probes unusable (transport
#                                      failure, unexpected status). No exposure
#                                      or containment conclusion is drawn. A
#                                      subject hit observed while controls are
#                                      invalid is reported as UNVALIDATED and
#                                      is never promoted to EXPOSED.
#  64  USAGE_ERROR                     arguments do not identify
#                                      gm-prog/socopilot (the embedded leaked
#                                      blob IDs belong to that repository only).
#
# Classification precedence (first match wins) — confirmed findings are never
# dropped: the exit code is the highest-priority condition, and EVERY confirmed
# finding is still printed in the "Confirmed findings" list so the exit code,
# the verdict, and the report always agree:
#   4 (validated anonymous exposure: controls valid AND access confirmed —
#      confirmed anonymous access means the data is currently accessible,
#      the most urgent demonstrated impact)
#   > 2 (confirmed branch/tag regression — an adverse repository-state
#      finding that must not be obscured by a separate verification failure)
#   > 3 (authenticated scan failed, shallow, or partial: an incomplete
#      inventory cannot support a successful purge claim; it does not prove
#      exposure, but it blocks a clean verdict)
#   > 5 (controls invalid, probes unusable, or unvalidated subject hits)
#   > 1 (contained but incomplete; requires a complete, non-shallow scan AND
#      a conclusive anonymous phase)
#   > 0 (fully purged: complete non-shallow inventory, valid controls, every
#      required check completed and clean)
# 64 (USAGE_ERROR) is decided before any probe runs. An outranked finding
# (e.g. a confirmed branch regression under a validated exposure) is still
# listed under "Confirmed findings" — hiding it would overstate the
# completeness of this run, never the reverse.
#
# Usage: ./scripts/verify-github-purge.sh [repo-url]
#        the argument must EXACTLY match one of the supported forms of the
#        single supported repository gm-prog/socopilot (see normalize_slug);
#        anything else is rejected with exit 64, never echoed, and never
#        forwarded to Git. The authenticated clone always uses the fixed
#        canonical URL, never the raw argument.
#
# Output safety: tokens, blob contents, response bodies, and credential-bearing
# URLs are never printed. Git stderr is filtered to classified diagnostic
# patterns with URL credentials redacted. REST probes print status code and
# byte length only.
# ---------------------------------------------------------------------------
set -u

RED=""; GREEN=""; YEL=""; BOLD=""; RST=""
if command -v tput >/dev/null 2>&1 && [ -t 1 ]; then
  RED=$(tput setaf 1); GREEN=$(tput setaf 2); YEL=$(tput setaf 3)
  BOLD=$(tput bold); RST=$(tput sgr0)
fi

# The four leaked blob object IDs belong to gm-prog/socopilot only.
# (Blob SHAs are content hashes, not secrets — safe to keep in the repo.)
BLOBS=(
  b848f4c67b2635dcfd23b0107072eba560b7aeb4  # .soc_token
  37e1584a99e3e91989a4462842ff8b4eee95bb5d  # frontend/repomix-output.xml
  810cb38876477b74799de8b41970c077689aa86b  # repomix-output.xml
  bee9402d46abc32296fd645f84d1664bbbcdd137  # repomix-output.xml
)
ALLOWED_SLUG="gm-prog/socopilot"
# The ONLY URL ever handed to an authenticated Git process (Fix 2).
CANONICAL_URL="https://github.com/gm-prog/socopilot.git"
DEFAULT_URL="$CANONICAL_URL"
# Anonymous controls (documented expectations, asserted before any verdict):
CTRL_PUBLIC_GIT="https://github.com/octocat/Hello-World.git"    # must SUCCEED
CTRL_PRIVATE_GIT="https://github.com/github/private-www.git"    # must be DENIED
CTRL_PUBLIC_REST="https://api.github.com/repos/octocat/Hello-World"   # 200
CTRL_PRIVATE_REST="https://api.github.com/repos/github/private-www"   # 404

# ---------------------------------------------------------------------------
# findings (globals consumed by classify_verdict)
# ---------------------------------------------------------------------------
SCAN_OK="no"            # authenticated inventory completed, EVERY ref scanned
SCAN_PARTIAL="no"       # inventory listed but >=1 ref could not be scanned
REGRESSION="no"         # leaked blob reachable from a branch OR tag ref
INCOMPLETE="no"         # leaked blob reachable from a non-branch/tag ref
CONTROLS_VALID="no"     # all anonymous controls behaved as documented
SUBJECT_HIT="no"        # raw anonymous subject/blob access observed
EXPOSED="no"            # VALIDATED exposure: SUBJECT_HIT + CONTROLS_VALID
PROBES_UNUSABLE="no"    # anonymous probes failed (transport/unexpected)
REACH_RESULT="failed"   # last reachable(): match|nomatch|failed (tri-state, Fix 1)
INVENTORY_COMPLETE="no" # mirror non-shallow AND every ref scanned (Fix 3)
SHALLOW="no"            # yes|no|unknown: mirror shallow status (Fix 3)
REF_ENUM_FAILED="no"    # for-each-ref failed; partial output discarded (Fix 3)
UNSCANNED_COUNT=0       # refs whose reachability could not be determined
UNSCANNED_REFS=""       # printable text describing the unscanned refs
REF_TOTAL=0; BRANCH_HITS=0; TAG_HITS=0; PULL_HITS=0; OTHER_HITS=0
VERDICT_CODE=0
VERDICT_NAME="FULLY_PURGED"

# ---------------------------------------------------------------------------
# helpers — also exercised directly by the offline tests, which source this
# file with SOCOPILOT_PURGE_LIB_ONLY=1 (production execution is unchanged)
# ---------------------------------------------------------------------------

# Mask user:pass@ (any user-info) inside URLs that are about to be printed.
redact_url() {
  sed -E 's#((https?|git|ssh|git\+ssh|git\+https)://)[^/@[:space:]]+@#\1[REDACTED]@#g'
}

# STRICT allowlist validation of the repository argument (Fix 2). The ENTIRE
# input must exactly equal one of the supported forms of the ONLY repository
# this checker can verify (gm-prog/socopilot); nothing is trimmed, unescaped,
# or stripped before comparison, so userinfo, query strings, fragments, ports,
# alternative schemes/hosts, extra path components, traversal, wrong case,
# whitespace, and control characters are all rejected as a whole. Prints
# "gm-prog/socopilot" and returns 0 ONLY on an exact match; prints nothing
# (the input is never echoed) and returns 1 otherwise.
# Supported forms (exact, case-sensitive):
#   gm-prog/socopilot
#   gm-prog/socopilot.git
#   https://github.com/gm-prog/socopilot
#   https://github.com/gm-prog/socopilot.git
#   git@github.com:gm-prog/socopilot
#   git@github.com:gm-prog/socopilot.git
normalize_slug() {
  local f
  for f in \
    "gm-prog/socopilot" \
    "gm-prog/socopilot.git" \
    "https://github.com/gm-prog/socopilot" \
    "https://github.com/gm-prog/socopilot.git" \
    "git@github.com:gm-prog/socopilot" \
    "git@github.com:gm-prog/socopilot.git"; do
    [ "$1" = "$f" ] && { printf '%s' "$ALLOWED_SLUG"; return 0; }
  done
  return 1
}

# TRI-STATE reachability test (Fix 1). Every decision executes against the
# MIRROR (`git -C`), never the caller's working directory. Outcomes:
#   REACH_RESULT="match"   — the leaked blob appeared in rev-list output: a
#                            CONFIRMED POSITIVE that survives even if rev-list
#                            exited nonzero afterwards (partial-output proof).
#   REACH_RESULT="nomatch" — rev-list completed successfully and the blob is
#                            absent: the ONLY outcome that may count as clean.
#   REACH_RESULT="failed"  — the scan is INCOMPLETE (rev-list failed without a
#                            match, or the membership analysis itself broke):
#                            UNKNOWN, never a clean miss.
# The awk membership step exits 0 on match, 1 on no-match, and >1 only when
# the analysis itself fails — an awk error is classified as "failed", never
# as a negative. Output is fully drained (no grep -q SIGPIPE ambiguity).
reachable() {
  REACH_RESULT="failed"
  local rcs
  git -C "$1" rev-list --objects "$2" 2>/dev/null \
    | awk -v want="$3" '$1 == want { found = 1 } END { if (found) exit 0; else exit 1 }'
  rcs=("${PIPESTATUS[@]}")
  if [ "${rcs[1]}" -eq 0 ]; then
    REACH_RESULT="match"          # confirmed positive wins over a later failure
    return 0
  fi
  if [ "${rcs[1]}" -gt 1 ]; then
    REACH_RESULT="failed"         # membership analysis broke: UNKNOWN
    return 1
  fi
  if [ "${rcs[0]}" -eq 0 ]; then
    REACH_RESULT="nomatch"        # complete scan, genuinely clean for this blob
  else
    REACH_RESULT="failed"         # incomplete scan without a match: UNKNOWN
  fi
  return 1
}

# Scan one mirror directory for the four leaked blobs across EVERY ref.
# Sets: REF_TOTAL, BRANCH_TOTAL/TAG_TOTAL/PULL_TOTAL/OTHER_TOTAL,
#       BRANCH_HITS/TAG_HITS/PULL_HITS/OTHER_HITS, *_DIRTY_REFS text,
#       PULL_CLEAN_COUNT (refs/pull refs with 0 leaked blobs),
#       UNSCANNED_COUNT/UNSCANNED_REFS (refs whose scan failed: status
#       UNKNOWN, never reported as clean).
# Returns non-zero when the ref inventory is empty (scan failure).
# Argument 1 is the MIRROR directory (passed through to reachable() so every
# membership test stays explicitly mirror-scoped); argument 2 is the PATH of
# the reference-list file produced by the exit-status-checked for-each-ref
# call in Phase 1 (Fix 3). Apart from the reachable() calls below — which
# target $mirror via `git -C` — this function never runs Git, so it can
# never enumerate or scan the caller's repository.
scan_mirror() {
  local mirror="$1" reflist="$2" ref obj kind hits ref_unknown
  REF_TOTAL=0; BRANCH_TOTAL=0; TAG_TOTAL=0; PULL_TOTAL=0; OTHER_TOTAL=0
  BRANCH_HITS=0; TAG_HITS=0; PULL_HITS=0; OTHER_HITS=0
  BRANCH_DIRTY_REFS=""; TAG_DIRTY_REFS=""; PULL_DIRTY_REFS=""; OTHER_DIRTY_REFS=""
  PULL_CLEAN_COUNT=0
  UNSCANNED_COUNT=0; UNSCANNED_REFS=""
  while read -r ref obj; do
    [ -n "$ref" ] || continue
    REF_TOTAL=$((REF_TOTAL + 1))
    case "$ref" in
      refs/heads/*) kind=branch ;;
      refs/tags/*)  kind=tag ;;
      refs/pull/*)  kind=pull ;;
      *)            kind=other ;;
    esac
    case "$kind" in branch) BRANCH_TOTAL=$((BRANCH_TOTAL + 1)) ;;
                    tag)    TAG_TOTAL=$((TAG_TOTAL + 1)) ;;
                    pull)   PULL_TOTAL=$((PULL_TOTAL + 1)) ;;
                    other)  OTHER_TOTAL=$((OTHER_TOTAL + 1)) ;; esac
    hits=0; ref_unknown="no"
    for b in "${BLOBS[@]}"; do
      if reachable "$mirror" "$ref" "$b"; then
        hits=$((hits + 1))    # confirmed positive — retained even if a later
                              # probe of this ref fails (Fix 1)
      fi
      if [ "$REACH_RESULT" = "failed" ]; then
        ref_unknown="yes"     # incomplete scan: this ref's status is UNKNOWN
      fi
    done
    if [ "$hits" -gt 0 ]; then
      case "$kind" in
        branch) BRANCH_HITS=$((BRANCH_HITS + 1))
                BRANCH_DIRTY_REFS="$BRANCH_DIRTY_REFS  DIRTY           $ref — $hits leaked blob(s)\n" ;;
        tag)    TAG_HITS=$((TAG_HITS + 1))
                TAG_DIRTY_REFS="$TAG_DIRTY_REFS  DIRTY           $ref — $hits leaked blob(s)\n" ;;
        pull)   PULL_HITS=$((PULL_HITS + 1))
                PULL_DIRTY_REFS="$PULL_DIRTY_REFS  STILL EXPOSING  $ref — $hits leaked blob(s)\n" ;;
        other)  OTHER_HITS=$((OTHER_HITS + 1))
                OTHER_DIRTY_REFS="$OTHER_DIRTY_REFS  STILL EXPOSING  $ref — $hits leaked blob(s)\n" ;;
      esac
    elif [ "$kind" = "pull" ] && [ "$ref_unknown" = "no" ]; then
      PULL_CLEAN_COUNT=$((PULL_CLEAN_COUNT + 1))  # only fully-scanned clean pulls count
    fi
    if [ "$ref_unknown" = "yes" ]; then
      # A ref may need BOTH records: its confirmed hits are never dropped and
      # its unscanned remainder is reported as UNKNOWN (Fix 1).
      UNSCANNED_COUNT=$((UNSCANNED_COUNT + 1))
      if [ "$hits" -gt 0 ]; then
        UNSCANNED_REFS="$UNSCANNED_REFS  PARTIALLY SCANNED $ref — $hits confirmed hit(s) retained; remainder UNKNOWN (rev-list failed)\n"
      else
        UNSCANNED_REFS="$UNSCANNED_REFS  UNSCANNED       $ref — rev-list failed; purge status UNKNOWN\n"
      fi
    fi
  done < "$reflist"
  [ "$REF_TOTAL" -gt 0 ]
}

# Print only classified, redacted diagnostic lines from a git stderr file.
# Raw stderr is withheld: a classified filter cannot leak arbitrary content.
emit_err_summary() {
  local lines
  lines=$(grep -E 'fatal:|error:|warning:|Could not|Permission|not found' "$1" 2>/dev/null \
            | redact_url | head -5)
  if [ -n "$lines" ]; then
    printf '%s\n' "$lines"
  else
    echo "  (no classified detail; raw stderr withheld)"
  fi
}

next_action() {
  case "$1" in
    0) echo "Purge verified complete for every inspected ref and anonymous access is denied with valid controls. Record this output in the incident file; no Support purge action is pending on this evidence." ;;
    1) echo "Keep Support ticket #4784750 open: the surviving refs listed above still retain the leaked blobs. Ask Support to remove them and re-run this script after every response." ;;
    2) echo "STOP pushes to the repository. Preserve this output and the affected ref, identify the introducing commit, and remediate only via an owner-approved history-rewrite plan. Do NOT blind force-push." ;;
    3) echo "Repair the authenticated clone/ref inventory for this environment (credentials, network) and re-run; refs listed as UNSCANNED have unknown purge status. No purge claim is possible from this run." ;;
    4) echo "Confirmed anonymous exposure with valid controls: escalate immediately with GitHub Support (ticket #4784750), attaching this sanitized output, and include the private-flag-but-anonymously-readable anomaly." ;;
    5) echo "Do not draw exposure or containment conclusions from this run. Fix the failing control/probe environment (see the per-probe results above) and re-run." ;;
  esac
}

# An anonymous subject hit is a VALIDATED exposure only when the whole
# control matrix behaved as documented. Unvalidated hits stay visible in the
# report but can never set EXPOSED, never yield exit 4, and are never phrased
# as a validated claim.
derive_exposure() {
  EXPOSED="no"
  if [ "$SUBJECT_HIT" = "yes" ] && [ "$CONTROLS_VALID" = "yes" ]; then
    EXPOSED="yes"
  fi
}

# Classify the run from the finding flags. Precedence is documented in the
# header and is itself under offline test.
classify_verdict() {
  # 4 > 2 > 3 > 5 > 1 > 0 (see header): confirmed anonymous access outranks
  # everything because the data is currently accessible; a confirmed
  # regression must not be obscured by a separate verification failure; a
  # failed/shallow/partial scan blocks any clean verdict. The exit-4 arm
  # re-asserts CONTROLS_VALID so a mis-set flag alone can never produce a
  # "validated" verdict.
  if [ "$EXPOSED" = "yes" ] && [ "$CONTROLS_VALID" = "yes" ]; then
    VERDICT_CODE=4; VERDICT_NAME="EXPOSED"
  elif [ "$REGRESSION" = "yes" ]; then
    VERDICT_CODE=2; VERDICT_NAME="BRANCH_REGRESSION"
  elif [ "$SCAN_OK" != "yes" ]; then
    VERDICT_CODE=3; VERDICT_NAME="SCAN_FAILURE"
  elif [ "$CONTROLS_VALID" != "yes" ]; then
    VERDICT_CODE=5; VERDICT_NAME="INCONCLUSIVE"
  elif [ "$PROBES_UNUSABLE" = "yes" ]; then
    VERDICT_CODE=5; VERDICT_NAME="INCONCLUSIVE"
  elif [ "$INCOMPLETE" = "yes" ]; then
    VERDICT_CODE=1; VERDICT_NAME="CONTAINED_BUT_PURGE_INCOMPLETE"
  else
    VERDICT_CODE=0; VERDICT_NAME="FULLY_PURGED"
  fi
}

# ---------------------------------------------------------------------------
# main (skipped when the offline tests source this file as a library)
# ---------------------------------------------------------------------------
if [ "${SOCOPILOT_PURGE_LIB_ONLY:-0}" != "1" ]; then

  ARG_URL="${1:-$DEFAULT_URL}"
  # Strict full-input validation (Fix 2): the raw argument is never echoed,
  # never logged, and never passed to Git — only the canonical URL is.
  if ! normalize_slug "$ARG_URL" >/dev/null; then
    echo "USAGE_ERROR: this checker embeds the leaked blob IDs of ${ALLOWED_SLUG} and verifies ONLY that repository." >&2
    echo "The repository argument did not exactly match one of the supported forms (see normalize_slug above); it is intentionally not echoed." >&2
    exit 64
  fi

  if ! TMPROOT="$(mktemp -d "${TMPDIR:-/tmp}/purge-verify.XXXXXX" 2>/dev/null)" || [ -z "${TMPROOT:-}" ]; then
    echo "SCAN_FAILURE: cannot create a private temporary directory for the mirror inventory." >&2
    exit 3
  fi
  # Cleanup removes ONLY this invocation's own temporary directory.
  trap 'rm -rf "$TMPROOT"' EXIT

  echo "${BOLD}== Phase 1: AUTHENTICATED ref inventory (${ALLOWED_SLUG}) ==${RST}"
  echo "Auth method: your normal Git authentication (env/credential helper)."
  echo "The anonymous probes below run separately and inherit none of it."
  echo "Authenticated clone destination: $CANONICAL_URL (the validated canonical URL — never the raw argument)."
  SHALLOW="no"            # yes|no|unknown — mirror completeness gate (Fix 3)
  REF_ENUM_FAILED="no"
  MIRROR="$TMPROOT/mirror"
  if ! GIT_TERMINAL_PROMPT=0 git clone --mirror --quiet "$CANONICAL_URL" "$MIRROR" \
       2> "$TMPROOT/clone.err"; then
    echo "${RED}REF INVENTORY FAILED (mirror clone).${RST} Classified detail:"
    emit_err_summary "$TMPROOT/clone.err" | sed 's/^/  /'
    SCAN_OK="no"
  else
    # Shallow-mirror gate (Fix 3, hardened by N1): a shallow, undeterminable,
    # or FAILED shallow check can never support a complete inventory. The
    # command's exit status is checked — its stdout alone is never proof
    # that the check succeeded. Positives found later still stand (a
    # reachable blob IS reachable), but completeness is unverified, so
    # SCAN_OK is forced back to "no" below regardless of the scan result.
    SHALLOW_RC=0
    SHALLOW_OUT="$(git -C "$MIRROR" rev-parse --is-shallow-repository 2>/dev/null)" || SHALLOW_RC=$?
    if [ "$SHALLOW_RC" -ne 0 ] || { [ "$SHALLOW_OUT" != "false" ] && [ "$SHALLOW_OUT" != "true" ]; }; then
      SHALLOW="unknown"   # N1: nonzero exit or unrecognized output -> fail closed
      echo "${YEL}SHALLOW STATUS UNKNOWN: the shallow check failed (exit $SHALLOW_RC) or returned unrecognized output — inventory completeness cannot be established.${RST}"
    elif [ "$SHALLOW_OUT" = "false" ]; then
      SHALLOW="no"
    else
      SHALLOW="yes"
      echo "${YEL}SHALLOW MIRROR: the clone is shallow — inventory completeness CANNOT be established from it.${RST}"
    fi
    # Ref enumeration goes through a private per-invocation temp file so the
    # producer's exit status is checked BEFORE any row is trusted (Fix 3);
    # a partial list is never treated as a complete inventory and is not
    # scanned at all.
    REF_LIST="$(mktemp "$TMPROOT/reflist.XXXXXXXX")"
    if ! git -C "$MIRROR" for-each-ref --format='%(refname) %(objectname)' > "$REF_LIST"; then
      echo "${RED}REF ENUMERATION FAILED (for-each-ref exited nonzero; the partial output is discarded, not scanned).${RST}"
      REF_ENUM_FAILED="yes"
    elif ! scan_mirror "$MIRROR" "$REF_LIST"; then
      echo "${RED}REF INVENTORY FAILED (empty or unreadable ref list).${RST}"
    fi
    rm -f "$REF_LIST"
    if [ "$REF_ENUM_FAILED" = "no" ] && [ "$REF_TOTAL" -gt 0 ]; then
      # Completeness is decided BEFORE any per-namespace CLEAN line is printed
      # (Fix 3): a namespace may be called CLEAN only when the mirror is known
      # non-shallow AND every ref was successfully scanned; otherwise any
      # "no hit" wording is explicitly labelled UNVERIFIED.
      INVENTORY_COMPLETE="yes"
      if [ "$UNSCANNED_COUNT" -gt 0 ] || [ "$SHALLOW" != "no" ]; then
        INVENTORY_COMPLETE="no"
      fi
      SCAN_OK="no"
      [ "$INVENTORY_COMPLETE" = "yes" ] && SCAN_OK="yes"
      echo "Refs inventoried: $REF_TOTAL  (branches: $BRANCH_TOTAL, tags: $TAG_TOTAL, refs/pull: $PULL_TOTAL, other namespaces: $OTHER_TOTAL)"
      echo
      echo "  -- branches/tags (must be clean):"
      [ -n "$BRANCH_DIRTY_REFS" ] && printf '%b' "$BRANCH_DIRTY_REFS"
      [ -n "$TAG_DIRTY_REFS" ] && printf '%b' "$TAG_DIRTY_REFS"
      if [ "$BRANCH_HITS" -eq 0 ] && [ "$TAG_HITS" -eq 0 ]; then
        if [ "$INVENTORY_COMPLETE" = "yes" ]; then
          echo "${GREEN}  CLEAN: no leaked blob is reachable from any branch or tag ref.${RST}"
        else
          echo "${YEL}  NO BRANCH/TAG HIT among successfully scanned refs — overall branch/tag cleanliness is UNVERIFIED (incomplete inventory).${RST}"
        fi
      fi
      echo "  -- non-branch refs (removal is a GitHub Support matter):"
      [ -n "$PULL_DIRTY_REFS" ] && printf '%b' "$PULL_DIRTY_REFS"
      [ -n "$OTHER_DIRTY_REFS" ] && printf '%b' "$OTHER_DIRTY_REFS"
      if [ "$PULL_HITS" -eq 0 ] && [ "$OTHER_HITS" -eq 0 ]; then
        if [ "$INVENTORY_COMPLETE" = "yes" ]; then
          echo "${GREEN}  CLEAN: no leaked blob is reachable from refs/pull/* or other namespaces.${RST}"
        else
          echo "${YEL}  NO NON-BRANCH HIT among successfully scanned refs — overall non-branch cleanliness is UNVERIFIED (incomplete inventory).${RST}"
        fi
      fi
      [ "$PULL_CLEAN_COUNT" -gt 0 ] && echo "  (info) $PULL_CLEAN_COUNT refs/pull/* ref(s) carry 0 leaked blobs — their existence is NOT a purge failure."
      if [ "$BRANCH_HITS" -gt 0 ] || [ "$TAG_HITS" -gt 0 ]; then
        REGRESSION="yes"
      fi
      if [ "$PULL_HITS" -gt 0 ] || [ "$OTHER_HITS" -gt 0 ]; then
        INCOMPLETE="yes"
      fi
      if [ "$UNSCANNED_COUNT" -gt 0 ]; then
        SCAN_PARTIAL="yes"
        echo "${YEL}  REF SCAN INCOMPLETE: $UNSCANNED_COUNT ref(s) could not be completely scanned:${RST}"
        printf '%b' "$UNSCANNED_REFS"
      fi
    else
      SCAN_OK="no"
    fi
  fi

  echo
  echo "${BOLD}== Phase 2: ANONYMOUS probes (isolated: empty HOME, no tokens/config/helpers) ==${RST}"
  ANON_HOME="$TMPROOT/anon-home"
  mkdir -m 700 "$ANON_HOME"

  # Minimal allowlisted environment for every anonymous probe: HOME is a
  # private empty temp dir; env -i means no GH_TOKEN/GITHUB_TOKEN or other
  # variables exist at all; git system/global config is disabled; askpass
  # helpers are inert; SSH runs in BatchMode; interactive prompting is off.
  # Proxy variables are inherited ONLY if the operator set them; they are
  # never printed. Callers additionally pass `-c credential.helper=`.
  anonrun() {
    local -a proxy_env=()
    [ -n "${HTTPS_PROXY:-}" ] && proxy_env+=("HTTPS_PROXY=$HTTPS_PROXY")
    [ -n "${https_proxy:-}" ] && proxy_env+=("https_proxy=$https_proxy")
    [ -n "${HTTP_PROXY:-}"  ] && proxy_env+=("HTTP_PROXY=$HTTP_PROXY")
    [ -n "${http_proxy:-}"  ] && proxy_env+=("http_proxy=$http_proxy")
    [ -n "${NO_PROXY:-}"    ] && proxy_env+=("NO_PROXY=$NO_PROXY")
    env -i PATH="$PATH" HOME="$ANON_HOME" TERM=dumb \
      GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null \
      GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/true SSH_ASKPASS=/bin/true \
      GIT_SSH_COMMAND="ssh -oBatchMode=yes" \
      ${proxy_env[@]+"${proxy_env[@]}"} "$@"
  }

  # Anonymous git probe: prints DENIED|TRANSPORT|UNEXPECTED|SUCCEEDED.
  # The stderr file is used for classification only and is never printed.
  anon_git_probe() {
    local err="$TMPROOT/git-probe.err"
    if anonrun git -c credential.helper= ls-remote "$1" >/dev/null 2>"$err"; then
      echo "SUCCEEDED"
      return 0
    fi
    if grep -qE 'Repository not found|Authentication failed|Permission|not found|Could not read from remote' "$err"; then
      echo "DENIED"
    elif grep -qE 'Could not resolve|timed out|Failed to connect|Connection refused|SSL' "$err"; then
      echo "TRANSPORT"
    else
      echo "UNEXPECTED"
    fi
    return 1
  }

  # Anonymous curl probe: prints "<http_code> <bytes>". `-q` is the FIRST
  # option so curl skips its default config file (and thus any configured
  # .netrc); the empty HOME gives defence in depth. Bodies go to /dev/null.
  # Redirects are deliberately NOT followed (-L is never passed), so a bare
  # 301 can never be promoted into proven access (Fix 4).
  anon_curl() {
    anonrun curl -q -sS -o /dev/null -w '%{http_code} %{size_download}' \
      --connect-timeout 10 --max-time 20 "$1" || true
  }

  rest_classify() {
    case "$1" in
      200) echo "SUCCEEDED" ;;
      401|403|404) echo "DENIED" ;;
      000) echo "TRANSPORT" ;;
      301) echo "UNEXPECTED" ;;  # bare redirect: body discarded, destination never verified (Fix 4)
      *) echo "UNEXPECTED" ;;
    esac
  }

  echo "-- anonymous git probes"
  R=$(anon_git_probe "$CTRL_PUBLIC_GIT")
  echo "  known-public control (octocat/Hello-World): $R   (required: SUCCEEDED)"
  CTRL_PUBLIC_GIT_OK="no"
  if [ "$R" = "SUCCEEDED" ]; then CTRL_PUBLIC_GIT_OK="yes"; else PROBES_UNUSABLE="yes"; fi

  R=$(anon_git_probe "$CTRL_PRIVATE_GIT")
  echo "  known-private control (github/private-www): $R   (required: DENIED)"
  CTRL_PRIVATE_GIT_OK="no"
  if [ "$R" = "DENIED" ]; then
    CTRL_PRIVATE_GIT_OK="yes"
  else
    # A private control that SUCCEEDS (or errors) invalidates the comparison;
    # it must never set an exposure flag (mandatory rule 1).
    PROBES_UNUSABLE="yes"
  fi

  R=$(anon_git_probe "https://github.com/${ALLOWED_SLUG}.git")
  echo "  subject anonymous git read:                 $R   (required for 0/1: DENIED)"
  if [ "$R" = "SUCCEEDED" ]; then
    SUBJECT_HIT="yes"
  elif [ "$R" = "TRANSPORT" ] || [ "$R" = "UNEXPECTED" ]; then
    PROBES_UNUSABLE="yes"
  fi

  echo "-- anonymous REST probes (status + byte length only; bodies never read)"
  C1=$(anon_curl "$CTRL_PUBLIC_REST");      K1=${C1%% *}
  echo "  known-public metadata:  ${K1:-none} [$(rest_classify "$K1")]   (required: 200)"
  [ "$K1" = "200" ] || PROBES_UNUSABLE="yes"

  C2=$(anon_curl "$CTRL_PRIVATE_REST");     K2=${C2%% *}
  echo "  known-private metadata: ${K2:-none} [$(rest_classify "$K2")]   (required: 404)"
  [ "$K2" = "404" ] || PROBES_UNUSABLE="yes"

  C3=$(anon_curl "https://api.github.com/repos/${ALLOWED_SLUG}-nonexistent-probe"); K3=${C3%% *}
  echo "  nonexistent metadata:   ${K3:-none} [$(rest_classify "$K3")]   (required: 404)"

  C4=$(anon_curl "https://api.github.com/repos/${ALLOWED_SLUG}"); K4=${C4%% *}
  echo "  SUBJECT metadata:       ${K4:-none} [$(rest_classify "$K4")]   (required for 0/1: 404)"
  if [ "$K4" = "200" ]; then
    SUBJECT_HIT="yes"
  elif [ "$K4" = "301" ]; then
    # A bare redirect proves nothing: bodies are discarded and the destination
    # is never followed or verified, so 301 must NOT confirm exposure (Fix 4).
    PROBES_UNUSABLE="yes"
  elif [ "$K4" != "404" ] && [ "$K4" != "401" ] && [ "$K4" != "403" ]; then
    PROBES_UNUSABLE="yes"
  fi

  for b in "${BLOBS[@]}"; do
    CB=$(anon_curl "https://api.github.com/repos/${ALLOWED_SLUG}/git/blobs/$b")
    KB=${CB%% *}; BYTES=${CB##* }
    echo "  SUBJECT leaked blob ${b:0:10}: ${KB:-none} (${BYTES:-?} B) [$(rest_classify "$KB")]   (required for 0/1: 404)"
    if [ "$KB" = "200" ]; then
      SUBJECT_HIT="yes"
    elif [ "$KB" != "404" ] && [ "$KB" != "401" ] && [ "$KB" != "403" ]; then
      PROBES_UNUSABLE="yes"   # includes a bare 301: redirects are never verified (Fix 4)
    fi
  done

  if [ "$CTRL_PUBLIC_GIT_OK" = "yes" ] && [ "$CTRL_PRIVATE_GIT_OK" = "yes" ] \
     && [ "$K1" = "200" ] && [ "$K2" = "404" ] && [ "$K3" = "404" ]; then
    CONTROLS_VALID="yes"
  else
    CONTROLS_VALID="no"
  fi

  # A raw subject hit counts as exposure ONLY against a behaving control
  # matrix; otherwise it is reported as UNVALIDATED (see derive_exposure).
  derive_exposure

  classify_verdict
  echo
  echo "${BOLD}=== VERDICT: $VERDICT_NAME (exit $VERDICT_CODE) ===${RST}"
  echo "Confirmed findings (all of them, regardless of exit code):"
  FINDING_ANY="no"
  if [ "$EXPOSED" = "yes" ]; then
    echo "  - EXPOSED: validated anonymous access (controls valid)"
    FINDING_ANY="yes"
  fi
  if [ "$REGRESSION" = "yes" ]; then
    echo "  - BRANCH/TAG REGRESSION: $((BRANCH_HITS + TAG_HITS)) branch/tag ref(s) reach leaked blobs"
    FINDING_ANY="yes"
  fi
  if [ "$SUBJECT_HIT" = "yes" ] && [ "$EXPOSED" != "yes" ]; then
    echo "  - UNVALIDATED anonymous subject hit: controls invalid — NOT claimed as exposure"
    FINDING_ANY="yes"
  fi
  if [ "$INCOMPLETE" = "yes" ]; then
    echo "  - PURGE INCOMPLETE: $((PULL_HITS + OTHER_HITS)) non-branch ref(s) still retain leaked blobs"
    FINDING_ANY="yes"
  fi
  if [ "$SCAN_OK" != "yes" ]; then
    if [ "$SCAN_PARTIAL" = "yes" ]; then
      echo "  - SCAN PARTIAL: $UNSCANNED_COUNT ref(s) unscanned — purge completeness is UNVERIFIED"
    elif [ "$SHALLOW" != "no" ] && [ "$REF_ENUM_FAILED" = "no" ] && [ "$REF_TOTAL" -gt 0 ]; then
      echo "  - INVENTORY INCOMPLETE: mirror is shallow or shallow status undetermined — purge completeness is UNVERIFIED"
    else
      echo "  - AUTHENTICATED INVENTORY FAILED — purge completeness is UNVERIFIED"
    fi
    FINDING_ANY="yes"
  fi
  if [ "$SHALLOW" != "no" ]; then
    echo "  - SHALLOW/UNDETERMINED MIRROR: inventory completeness UNVERIFIED — purge completeness is UNVERIFIED"
    FINDING_ANY="yes"
  fi
  if [ "$REF_ENUM_FAILED" = "yes" ]; then
    echo "  - REF ENUMERATION FAILED — purge completeness is UNVERIFIED"
    FINDING_ANY="yes"
  fi
  if [ "$CONTROLS_VALID" != "yes" ]; then
    echo "  - anonymous controls invalid (see per-probe lines)"
    FINDING_ANY="yes"
  elif [ "$PROBES_UNUSABLE" = "yes" ]; then
    echo "  - anonymous probes unusable (see per-probe lines)"
    FINDING_ANY="yes"
  fi
  [ "$FINDING_ANY" = "no" ] && echo "  - none"
  echo "Authenticated inventory completed : $SCAN_OK"
  if [ "$SCAN_OK" != "yes" ] && [ "$SHALLOW" != "no" ]; then
    echo "Inventory completeness reason     : mirror is shallow or shallow status undetermined"
  fi
  if [ "$SCAN_OK" != "yes" ] && [ "$REF_ENUM_FAILED" = "yes" ]; then
    echo "Inventory completeness reason     : ref enumeration failed"
  fi
  if [ "$SCAN_PARTIAL" = "yes" ]; then
    echo "Refs unscanned (status UNKNOWN)   : $UNSCANNED_COUNT"
  fi
  if [ "$SCAN_OK" = "yes" ]; then
    echo "Branch/tag refs clean             : $([ "$REGRESSION" = yes ] && echo NO || echo yes)"
    echo "Non-branch refs retaining blobs   : $INCOMPLETE"
  fi
  echo "Anonymous controls validated      : $CONTROLS_VALID"
  if [ "$EXPOSED" = "yes" ]; then
    echo "Anonymous subject access          : SUCCEEDED (validated exposure)"
  elif [ "$SUBJECT_HIT" = "yes" ]; then
    echo "Anonymous subject access          : SUCCEEDED but UNVALIDATED (controls invalid) — not claimed as exposure"
  else
    echo "Anonymous subject access          : DENIED or inconclusive (see per-probe lines)"
  fi
  echo "Next action:"
  next_action "$VERDICT_CODE" | sed 's/^/  /'
  exit "$VERDICT_CODE"
fi
