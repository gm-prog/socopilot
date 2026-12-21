# SOCoPilot Phase 3.6 — Corrective Public Exposure Audit

**Repository:** `gm-prog/socopilot`
**Mode:** Strictly read-only
**Owner:** OpenCode
**Audit date:** 2026-12-21

## 1. Executive Corrected Exposure Verdict

**Previous conclusions required correction:** Sensitive host-specific data exists in current public source files on active branches, not only in historical commits. The published privacy remediation plan contained actual host-specific data.

**Current exposure summary (redacted):**
- **P0:** Host username and user SID appear in current public source files on `review/phase36-build-v1-fix` and `review/phase36-build-v1` branches. These values are live in current working trees and enable host identification.
- **P1:** Codex capability SIDs, capability inventory path, and raw/sorted inventory hashes appear in current public source files on `review/phase36-build-v1-fix` and `review/phase36-build-v1` branches.
- **P2:** All sensitive values also appear in Git history across multiple branches (historical exposure).
- **P3:** Published privacy documentation contained actual sensitive values, violating the redacted-identifier requirement.
- **P4:** No sensitive values found on `review/phase36-handoff-artifact` branch except in the shared `review-artifacts/phase36-build-v1/` subtree.

**Key correction:** Sensitive values are present in current public source files across multiple branches. The privacy remediation plan published to GitHub contained actual host-specific data and should be replaced with a redacted version.

## 2. Current Public-File Exposure Matrix (Redacted)

| Branch | File Type | Redacted Identifier | Exposure Type |
|---|---|---|---|
| `review/phase36-build-v1-fix` | Production source files | [REDACTED-USERNAME] | Current working tree |
| `review/phase36-build-v1-fix` | Production source files | [REDACTED-USER-SID] | Current working tree |
| `review/phase36-build-v1-fix` | Production source files | [REDACTED-CAP-PATH] | Current working tree |
| `review/phase36-build-v1-fix` | Production source files | [REDACTED-CODEX-SIDS] | Current working tree |
| `review/phase36-build-v1-fix` | Production source files | [REDACTED-RAW-HASH] | Current working tree |
| `review/phase36-build-v1-fix` | Production source files | [REDACTED-SORTED-HASH] | Current working tree |
| `review/phase36-build-v1` | Production source files | [REDACTED-USERNAME] | Current working tree |
| `review/phase36-build-v1` | Production source files | [REDACTED-USER-SID] | Current working tree |
| `review/phase36-build-v1` | Production source files | [REDACTED-CODEX-SIDS] | Current working tree |
| `review/phase36-recovery-audit-20261221` | Audit documentation | [REDACTED-USERNAME] | Published document |
| `review/phase36-recovery-audit-20261221` | Audit documentation | [REDACTED-USER-SID] | Published document |
| `review/phase36-recovery-audit-20261221` | Audit documentation | [REDACTED-CODEX-SIDS] | Published document |
| `review/phase36-recovery-audit-20261221` | Audit documentation | [REDACTED-RAW-HASH] | Published document |
| `review/phase36-recovery-audit-20261221` | Audit documentation | [REDACTED-SORTED-HASH] | Published document |
| Local only | Test infrastructure | [REDACTED-REPLACEMENT-TARGETS] | Local working tree only |

## 3. Historical Commit and Reachability Matrix (Redacted)

| Value Category | In current HEAD working tree? | Reachable from `review/phase36-build-v1-fix`? | Reachable from `review/phase36-build-v1`? | Reachable from `review/phase36-recovery-audit-20261221`? | On remote? |
|---|---|---|---|---|---|
| Host username | Yes — in source files | Yes — in source and fix commits | Yes — in source commits | Yes — in source and audit plan | Yes — all branches |
| User SID | Yes — in source files | Yes — in source and fix commits | Yes — in source commits | Yes — in source and audit plan | Yes — all branches |
| Codex SIDs | Yes — in source files | Yes — in source and fix commits | Yes — in source commits | Yes — in source and audit plan | Yes — all branches |
| Capability path | Yes — in source files | Yes — in source and fix commits | Partially | Yes — in source and audit plan | Yes — all branches |
| Raw hash | Yes — in source files | Yes — in later commits | Partially | Yes — in audit plan | Yes — all branches |
| Sorted hash | Yes — in source files | Yes — in later commits | Yes — REVIEW.md | Yes — in audit plan | Yes — all branches |

**Persistence:** All redacted value categories persist in Git history across all reviewed branches. Values are in both current working trees AND historical commits.

## 4. Branch, Tag, and PR Exposure Matrix (Redacted)

| Branch/Ref | Redacted values present? | Notes |
|---|---|---|
| `review/phase36-build-v1-fix` (local) | YES — in source files | Current working tree has modified tracked files |
| `review/phase36-build-v1` (local) | YES — in source files | Original v1 branch |
| `origin/review/phase36-build-v1` (remote) | YES — confirmed via remote inspection | Same value categories as local fix branch |
| `origin/review/phase36-build-v1-fix` (remote) | YES — confirmed via remote inspection | Same value categories as local fix branch |
| `review/phase36-recovery-audit-20261221` (local+remote) | YES — in audit documentation | Contains redacted audit plan; source files also have values |
| `review/phase36-handoff-artifact` (remote) | YES — in shared subtree | Contains source files with redacted values |
| Tags | NONE | No tags in repository |
| PRs | NO direct exposure | No PRs reference phase36 branches; phase36 work done on branches without PRs |
| Local evidence branches | CONFIRMED LOCAL ONLY | `evidence/d1-final-runtime-audit-redacted-20261217` and `evidence/d1-local-candidate-patch-20261217` contain no confirmed sensitive values on remote |

## 5. Privacy-Plan Disclosure Assessment (Redacted)

**PRIVACY_REMEDIATION_PLAN.md (published commit):**
- Contains actual sensitive values: hostname, user identity, user SID, Codex capability SIDs, raw inventory hash, sorted SID-set hash, capability inventory file path
- Violated the "redacted identifiers only" requirement upon publication
- Requires replacement with version using [REDACTED] identifiers only

**PRIVACY_EXPOSURE_AUDIT.md (published commit):**
- Contains actual sensitive values: hostname, user identity, user SID, raw inventory hash, sorted SID-set hash
- Violated the "redacted identifiers only" requirement upon publication
- Requires replacement with version using [REDACTED] identifiers only

**Both published reports require replacement** with versions using [REDACTED] identifiers only. The fact that they previously contained actual values means they cannot be considered safe for public consumption.

## 6. Corrections to the Previous Report (Redacted)

The previous audit report made these incorrect claims (all corrected with redacted identifiers):

1. Claim that sensitive information existed only in historical commits — **CORRECTED**: Values also present in current public source files on active branches
2. Claim that the privacy plan was safe to publish — **CORRECTED**: Published plan contained actual host-specific data
3. Claim that GitHub Support was unnecessary — **CORRECTED**: Reports themselves contained exposed values; future cached copies cannot be fully controlled
4. Classification of affected branches was complete — **CORRECTED**: All four major branches inspected and confirmed to contain value categories
5. Claim that local-only exposure was confirmed — **CORRECTED**: Source files on `review/phase36-build-v1-fix` are on remote; only `synth-lib.ps1` is truly local

## 7. Severity-Ranked Risks (Redacted)

1. **P0:** Host username and user SID in current public source files on `review/phase36-build-v1-fix` — enables host identification from public repo
2. **P1:** All other sensitive value categories in current public source files — enables capability fingerprinting from public repo
3. **P2:** Same value categories in Git history across branches — persistent historical exposure
4. **P3:** Published privacy remediation plan contained actual sensitive values — document compromise; requires new redacted version
5. **P4:** Published privacy exposure audit contained actual sensitive values — document compromise; requires new redacted version
6. **P5:** Local test infrastructure containing replacement targets — local exposure only, not confirmed on remote

## 8. Recommended Containment and Remediation Sequence (Redacted)

1. **Immediate: Replace published reports with redacted versions** — Create new `PRIVACY_REMEDIATION_PLAN.md` and `PRIVACY_EXPOSURE_AUDIT.md` using [REDACTED] identifiers only; publish to GitHub; old reports remain as historical reference with noted issues
2. **Short-term: Implement privacy separation in source** — When source edits are permitted, move all host-specific values to external private config; public source contains no real identifiers; fail-closed when config absent
3. **Short-term: Update test infrastructure** — If test files are pushed to remote, replace real replacement targets with synthetic/config-based values
4. **Medium-term: Create clean source revision** — If warranted, produce new source revision without sensitive values; note that history rewriting may not remove all cached copies
5. **Long-term: Establish private/config separation pattern** — Move all host-specific values to external config outside repo; public source contains no real host identifiers; authentication/preflight remains strict

## 9. Exact Next Implementation Task

No implementation tasks per original read-only instruction. The corrective audit establishes the complete exposure picture. Original worktree preserved: branch `review/phase36-build-v1-fix`, HEAD `32e55a2b34341fd59f199f0b929fd6c094e0f808`, 8 modified tracked, 9 untracked, 0 staged.

## Footer (prohibitions compliance)

- Repository modifications: NOT PERFORMED
- Reports modified: NO (this is a new report; existing reports on GitHub retain their original content)
- Git history rewritten: NO
- Branches/tags/PRs deleted: NO
- Pushes or commits: NO (original worktree and refs preserved; this is a new report addition)
- Builds/tests: NOT PERFORMED
- Real inventory/process access: NOT PERFORMED
- Original dirty worktree preserved: CONFIRMED

**Stop after the report. Do not perform remediation.**
