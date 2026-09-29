#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# verify-github-purge.sh — check whether the leaked blobs from the
# 2026-09-23 history purge are still reachable from GitHub.
#
# Context: two `git filter-repo` rewrites removed an expired JWT from every
# branch of gm-prog/socopilot. The branch refs are clean, but GitHub keeps
# immutable `refs/pull/<n>/head` snapshots that predate the rewrite, and only
# GitHub Support can remove them (ticket #4784750). This script tells you,
# in one command, whether that purge has landed.
#
# Usage:
#   ./scripts/verify-github-purge.sh                     # gm-prog/socopilot
#   ./scripts/verify-github-purge.sh <clone-url>         # any repo
#
# Exit codes:
#   0  fully purged  — no leaked blob reachable from ANY ref
#   1  partial       — branch refs clean, but refs/pull/* still serve the blobs
#   2  REGRESSION    — a leaked blob is reachable from a branch again (urgent)
#   3  the clone/fetch itself failed
# ---------------------------------------------------------------------------
set -uo pipefail

REPO="${1:-https://github.com/gm-prog/socopilot.git}"

# The four blobs that carried the leaked JWT (all purged from branches on
# 2026-09-23). Blob SHAs are content hashes, not secrets — safe to commit.
BLOBS=(
  b848f4c67b2635dcfd23b0107072eba560b7aeb4  # .soc_token
  37e1584a99e3e91989a4462842ff8b4eee95bb5d  # frontend/repomix-output.xml
  810cb38876477b74799de8b41970c077689aa86b  # repomix-output.xml
  bee9402d46abc32296fd645f84d1664bbbcdd137  # repomix-output.xml
)

if command -v tput >/dev/null 2>&1 && [ -t 1 ]; then
  RED=$(tput setaf 1); GREEN=$(tput setaf 2); YEL=$(tput setaf 3)
  BOLD=$(tput bold); RST=$(tput sgr0)
else
  RED=""; GREEN=""; YEL=""; BOLD=""; RST=""
fi

TMPDIR_RUN="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_RUN"' EXIT

echo "${BOLD}Cloning mirror of $REPO ...${RST}"
if ! git clone --mirror --quiet "$REPO" "$TMPDIR_RUN/mirror" 2>"$TMPDIR_RUN/clone.err"; then
  echo "${RED}Clone failed:${RST}"; cat "$TMPDIR_RUN/clone.err"; exit 3
fi
cd "$TMPDIR_RUN/mirror" || exit 3

if [ "$(git rev-parse --is-shallow-repository)" = "true" ]; then
  echo "${RED}Refusing to trust a shallow clone — results would be meaningless.${RST}"
  exit 3
fi

# reachable <ref> <blob-sha>  ->  0 if the blob is reachable from that ref
# NOTE: deliberately awk, not `grep -q`. grep -q exits on first match, the
# SIGPIPE that kills `git rev-list` upstream then trips `set -o pipefail` and
# makes a genuine hit report as a miss. awk drains the whole stream.
reachable() {
  git rev-list --objects "$1" 2>/dev/null \
    | awk -v want="$2" '$1 == want { found = 1 } END { exit !found }'
}

echo
echo "${BOLD}== 1. Branch refs (must be clean — this is what the rewrite fixed) ==${RST}"
branch_dirty=0
any_branch=0
while read -r ref; do
  any_branch=1
  n=$(git rev-list --count "$ref")
  hits=0
  for b in "${BLOBS[@]}"; do reachable "$ref" "$b" && hits=$((hits+1)); done
  if [ "$hits" -eq 0 ]; then
    printf '  %sCLEAN%s  %s (%s commits)\n' "$GREEN" "$RST" "${ref#refs/heads/}" "$n"
  else
    printf '  %sDIRTY%s  %s (%s commits) — %d leaked blob(s) reachable\n' \
      "$RED" "$RST" "${ref#refs/heads/}" "$n" "$hits"
    branch_dirty=1
  fi
done < <(git for-each-ref --format='%(refname)' refs/heads)

if [ "$any_branch" -eq 0 ]; then echo "  (no branches found)"; fi

echo
echo "${BOLD}== 2. Cached pull-request refs (only GitHub Support can clear these) ==${RST}"
mapfile -t pull_refs < <(git for-each-ref --format='%(refname)' refs/pull | sort -V)
pull_expose=0
if [ "${#pull_refs[@]}" -eq 0 ]; then
  echo "  ${GREEN}No refs/pull/* present — Support purge has landed.${RST}"
else
  echo "  ${YEL}${#pull_refs[@]} cached PR ref(s) still present:${RST}"
  for ref in "${pull_refs[@]}"; do
    hits=0
    for b in "${BLOBS[@]}"; do reachable "$ref" "$b" && hits=$((hits+1)); done
    sha=$(git rev-parse --short=7 "$ref")
    if [ "$hits" -eq 0 ]; then
      printf '    %s%s%s  %s — 0 leaked blobs (harmless)\n' "$GREEN" "$sha" "$RST" "$ref"
    else
      printf '    %s%s%s  %s — %s%d leaked blob(s) STILL PUBLICLY FETCHABLE%s\n' \
        "$RED" "$sha" "$RST" "$ref" "$RED" "$hits" "$RST"
      pull_expose=1
    fi
  done
fi

echo
echo "${BOLD}== 3. Live REST reachability (what an anonymous stranger can pull) ==${RST}"
SLUG=$(printf '%s' "$REPO" \
  | sed -E 's#(https://|git@)github\.com[:/]##; s#\.git$##')
for b in "${BLOBS[@]}"; do
  code=$(curl -s -o /dev/null -w '%{http_code}' \
    --max-time 20 "https://api.github.com/repos/$SLUG/git/blobs/$b" 2>/dev/null)
  case "$code" in
    200) printf '  %s200%s  blob %s — served over plain HTTPS (no auth needed)\n' \
           "$RED" "$RST" "${b:0:10}"; pull_expose=1 ;;
    404) printf '  %s404%s  blob %s — gone from the API\n' "$GREEN" "$RST" "${b:0:10}" ;;
    *)   printf '  %s%s%s  blob %s — unexpected HTTP status\n' "$YEL" "$code" "$RST" "${b:0:10}" ;;
  esac
done

echo
echo "${BOLD}=== VERDICT ===${RST}"
if [ "$branch_dirty" -ne 0 ]; then
  echo "${RED}REGRESSION: a leaked blob is reachable from a branch ref.${RST}"
  echo "The history rewrite has been undone or a stale branch was pushed."
  echo "Re-run: git filter-repo --strip-blobs-with-ids <file> --force, then force-push."
  exit 2
elif [ "$pull_expose" -ne 0 ]; then
  echo "${YEL}PARTIAL: branches are clean, but GitHub still serves the blobs via${RST}"
  echo "${YEL}refs/pull/* and/or the REST API. Waiting on Support ticket #4784750.${RST}"
  echo "Interim mitigation: make the repo private"
  echo "(Settings -> General -> Danger Zone -> Change repository visibility)."
  exit 1
else
  echo "${GREEN}FULLY PURGED: no leaked blob reachable from any ref, branch or PR.${RST}"
  echo "Next: rotate the JWT signing key on the real deployment per docs/SECURITY_RUNBOOK.md."
  exit 0
fi
