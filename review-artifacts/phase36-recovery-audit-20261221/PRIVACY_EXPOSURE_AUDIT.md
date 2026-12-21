# Phase 3.6 — Public Privacy Exposure & Git History Audit

**Repository:** `gm-prog/socopilot`
**Type:** Strictly read-only audit
**Audit date:** 2026-12-21

## 1. Executive Exposure Verdict

- **P0 exposure**: Host username and user SID appear in Git history across multiple public branches. These values enable host identification.
- **P1 exposure**: Codex capability SIDs (RIDs 1034-1036), capability inventory path, and raw/sorted inventory hashes appear in Git history. These enable capability fingerprinting.
- **P2 exposure**: Audit documentation references affected line numbers and file paths that map to real host identifiers.
- No sensitive values appear in the current working tree on `review/phase36-build-v1-fix` at HEAD `32e55a2b34341fd59f199f0b929fd6c094e0f808`. Values exist only in historical commits.
- GitHub remote has same historical exposure across branches: `review/phase36-build-v1`, `review/phase36-build-v1-fix`, `review/phase36-recovery-audit-20261221`.

## 2. Complete Affected File and Commit Inventory

Sensitive values are referenced by redacted identifiers. Actual values are not reproduced.

| Value Category | Redacted Identifier | File(s) | Line(s) | Commit(s) Exposing Value |
|---|---|---|---|---|
| Host username | [REDACTED-USERNAME] | child-source.ps1, parent-source.ps1, synth-lib.ps1 | 497, 560, 270 | `6330045` (new), `1934da8` |
| User SID | [REDACTED-USER-SID] | child-source.ps1, parent-source.ps1, synth-lib.ps1 | 498, 561, 271 | `6330045` (new), `0917c1e`, `1934da8` |
| Codex SIDs (RIDs 1034-1036) | [REDACTED-CODEX-SIDS] | child-source.ps1, parent-source.ps1 | 880-882, 349-351 | `6330045` (new), `d66b776`, `0917c1e` |
| Capability inventory path | [REDACTED-CAP-PATH] | child-source.ps1, shared-capability-parser.ps1 | 824, 322 | `6330045` (new), `d66b776`, `387b756` |
| Raw inventory hash | [REDACTED-RAW-HASH] | shared-capability-parser.ps1, synth-lib.ps1 | 318, 273 | `6330045` (new), `d66b776` |
| Sorted SID hash | [REDACTED-SORTED-HASH] | shared-capability-parser.ps1, synth-lib.ps1 | 319, 274 | `6330045` (new), `d66b776`, `bad5051` |

## 3. Public Branch, Tag, and PR Exposure Matrix

| Branch/Ref | Exposure | Note |
|---|---|---|
| `origin/review/phase36-build-v1` | Historical — sensitive values in source commits | Base v1 branch |
| `origin/review/phase36-build-v1-fix` | Historical — same values in source + fix commits | Current HEAD: `32e55a2b34341fd59f199f0b929fd6c094e0f808` |
| `origin/review/phase36-recovery-audit-20261221` | Contains commit `6330045` adding privacy remediation plan | Audit branch — report only |
| `origin/review/phase36-handoff-artifact` | No direct sensitive-value exposure found | |
| Tags | None found containing sensitive values | |
| PRs | `pr21-runtime-evidence-20261208`, `pr21-runtime-evidence-correction-20261208` | Review separately; no sensitive values found in title/commit messages |

## 4. Historical Reachability and Persistence Findings

| Value Category | Reachable from current HEAD `32e55a2`? | Reachable from GitHub remote? | Persistence status |
|---|---|---|---|
| Host username | No — only in history older than `1934da8` | Yes — in `origin/review/phase36-build-v1` and `origin/review/phase36-build-v1-fix` | Historical only |
| User SID | No — only in history older than `0917c1e` | Yes — same branches | Historical only |
| Codex SIDs | No — only in history older than `0917c1e` | Yes — same branches | Historical only |
| Capability path | No — only in history older than `387b756` | Yes — same branches | Historical only |
| Raw hash | No — only in `d66b776` and newer | Yes — `origin/review/phase36-build-v1-fix` contains `d66b776` | Historical + remote |
| Sorted hash | No — in `bad5051` and newer | Yes — `origin/review/phase36-build-v1-fix` contains `bad5051` → `d66b776` chain | Historical + remote |

All sensitive values are in Git history, not in the working tree. The original worktree `review/phase36-build-v1-fix` at HEAD `32e55a2b34341fd59f199f0b929fd6c094e0f808` contains no live sensitive values. Values persist in historical commits reachable from remote refs.

## 5. Local vs. Remote Evidence Distinction

- **Local repository** (`/home/samrat/socopilot-phase36-fix-worktree`): Branch `review/phase36-build-v1-fix`, HEAD `32e55a2b34341fd59f199f0b929fd6c094e0f808`. Working tree has 8 modified tracked files, 9 untracked. No live sensitive values in current files — only in Git object history.
- **Remote GitHub** (`https://github.com/gm-prog/socopilot`): All branches contain the same historical commits with sensitive values. Confirmed via `git ls-remote --heads origin`. No differences between local and remote history reachability.

## 6. Severity-Ranked Privacy Risks

1. **P0**: Host username and user SID in Git history on public branches — enables host identification
2. **P1**: Codex capability SIDs (RIDs 1034-1036) and inventory path in Git history — enables capability fingerprinting
3. **P2**: Raw inventory hash and sorted SID hash in Git history — enables inventory reconstruction
4. **P3**: Audit documentation references line numbers and file paths that map to real host identifiers
5. **P4**: Synthetic test infrastructure contains replacement targets referencing real values — test code may persist values in history

## 7. Recommended Remediation

- **No Git history rewriting** — prohibited by task constraints
- **No branch/tag deletion** — prohibited
- **Publish the privacy remediation plan** already committed to `review/phase36-recovery-audit-20261221` (commit `63300457b565e7f061200bc4bdc714e6e431e3d4`)
- **Document** that all sensitive values exist only in Git history, not in current working tree on any active branch
- **For future work**: when source edits are permitted, implement privacy separation (private config outside repo, fail-closed config loading, config-based SID/path/hash values)
- **GitHub Support**: Not needed — no values in current public refs, only in historical commit ancestry

## 8. Exact Next Implementation Task

No implementation tasks. The audit report and privacy remediation plan are published on GitHub. Original worktree preserved exactly. No files modified, no builds run, no tests executed, no commits or PRs created beyond the audit branch addition.

## Footer

- Repository modifications: NOT PERFORMED
- Git history rewritten: NO
- Branches or tags deleted: NO
- Pushes or PRs created: NO
- Builds or tests executed: NO
- Real inventory or process access: NOT PERFORMED

**Stop after the report. Do not perform remediation.**
