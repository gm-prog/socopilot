# Worktree A — Audit / documentation redaction — Sanitized Diff Review Rendering

| Field | Value |
|---|---|
| Branch | `review/phase36-doc-redaction-20261221` |
| Branch HEAD (diff base) | `b0b7c737839d77b20cb06b37d1841a8ddbba615e` |
| Changed files | 6 |
| Staged files | 0 |
| Untracked files | 0 |
| Rendering type | review rendering of the working-tree diff; **not** an applicable patch |
| Redacted lines in this rendering | 19 |
| Intended remote destination | `review/phase36-recovery-audit-20261221` |

Branch state: uncommitted and unpublished. This rendering exists only for review.

## Sanitization legend

Every added, removed and context line that contained host-specific data is replaced by a whole-line marker:

- `[REDACTED LINE: host identity]` — a user or machine account name.
- `[REDACTED LINE: host identity (domain-qualified account)]` — a domain-qualified account name.
- `[REDACTED LINE: host-specific SID]` — a user or capability security identifier.
- `[REDACTED LINE: host-derived SID component]` — a machine-derived SID component.
- `[REDACTED LINE: host-specific user profile path]` — an absolute path inside a user profile.
- `[REDACTED LINE: host-specific UNC path]` — a network or WSL path that named the host.
- `[REDACTED LINE: inventory fingerprint]` — a capability inventory or sorted SID-set digest.

Retained by design: the `<username>` and `<your-user>` placeholders already present in the working tree,
well-known Windows group and integrity SIDs, generic Windows system paths, ordinary file digests,
and the transcript structure and test results.

## Redaction summary for this artifact

| File | Redacted lines |
|---|---|
| `README.md` | 1 |
| `docker/docker-compose.yml` | 1 |
| `review-artifacts/phase36-build-v1/REVIEW.md` | 2 |
| `review-artifacts/phase36-recovery-audit-20261221/CORRECTIVE_PRIVACY_EXPOSURE_AUDIT.md` | 0 |
| `review-artifacts/phase36-recovery-audit-20261221/PRIVACY_EXPOSURE_AUDIT.md` | 2 |
| `review-artifacts/phase36-recovery-audit-20261221/PRIVACY_REMEDIATION_PLAN.md` | 13 |

| Category | Redacted lines |
|---|---|
| host identity | 7 |
| inventory fingerprint | 4 |
| host-specific SID | 4 |
| host-derived SID component | 2 |
| host-specific UNC path | 1 |
| host identity (domain-qualified account) | 1 |

## Diff

````diff
diff --git a/README.md b/README.md
index 804c971..f4b37a4 100644
--- a/README.md
+++ b/README.md
@@ -50,7 +50,7 @@ This repository is linked to GitHub:
 ### 1. Prepare environment
 
 ```powershell
-[REDACTED LINE: host identity]
+cd c:\Users\<username>\OneDrive\Documents\socopilot
 copy .env.example .env
 ```
 
@@ -73,6 +73,31 @@ Where to set it depends on how the backend runs:
   example `CORS_ORIGINS=["https://your-frontend.example.com"]`) or inject it
   into the containers explicitly through your deployment platform.
 
+### Ollama data directory
+
+The Compose file has no fixed host path for Ollama model data. Set
+`OLLAMA_DATA_DIR` in your local `.env` (created from `.env.example`) before
+you run the Compose stack:
+
+```dotenv
+OLLAMA_DATA_DIR=/absolute/path/to/ollama-data
+```
+
+- Use an absolute path to an existing Ollama data directory.
+- On Docker Desktop with WSL, use the WSL-mounted form of that directory,
+  for example `/mnt/c/Users/<your-user>/path/to/ollama-data`.
+- Compose stops with a clear error when the variable is missing or empty, so
+  it never mounts the wrong directory without a message.
+- The container path stays `/root/.ollama`.
+- Never commit the local `.env`.
+
+If you run Compose from the repository root, point Compose at the root
+directory and the root `.env`:
+
+```powershell
+docker compose --project-directory . --env-file .env -f docker/docker-compose.yml config
+```
+
 ### 2. Start the stack
 
 ```powershell
diff --git a/docker/docker-compose.yml b/docker/docker-compose.yml
index 2da59be..fe7da44 100644
--- a/docker/docker-compose.yml
+++ b/docker/docker-compose.yml
@@ -46,7 +46,7 @@ services:
     ports:
     - 127.0.0.1:11434:11434
     volumes:
-[REDACTED LINE: host identity]
+    - ${OLLAMA_DATA_DIR:?Set OLLAMA_DATA_DIR in your local .env file}:/root/.ollama
     restart: unless-stopped
 
   api:
diff --git a/review-artifacts/phase36-build-v1/REVIEW.md b/review-artifacts/phase36-build-v1/REVIEW.md
index a17037d..49b7fce 100644
--- a/review-artifacts/phase36-build-v1/REVIEW.md
+++ b/review-artifacts/phase36-build-v1/REVIEW.md
@@ -31,8 +31,8 @@ remain NOT RUN. No real target process, token, or host state was inspected.
 
 - Four-field schema: `workspace`, `readonly`, `workspace_by_cwd` (10 entries), `writable_root_by_path` (129 entries)
 - Validates exact keys, value types, cardinalities
-[REDACTED LINE: inventory fingerprint]
-[REDACTED LINE: inventory fingerprint]
+- Raw hash: `[REDACTED: inventory fingerprint]`
+- Sorted SID-set hash: `[REDACTED: inventory fingerprint]`
 - Ordinal string comparison for SID sorting
 - 141 unique SIDs
 
diff --git a/review-artifacts/phase36-recovery-audit-20261221/CORRECTIVE_PRIVACY_EXPOSURE_AUDIT.md b/review-artifacts/phase36-recovery-audit-20261221/CORRECTIVE_PRIVACY_EXPOSURE_AUDIT.md
index b9446d3..5de8e9d 100644
--- a/review-artifacts/phase36-recovery-audit-20261221/CORRECTIVE_PRIVACY_EXPOSURE_AUDIT.md
+++ b/review-artifacts/phase36-recovery-audit-20261221/CORRECTIVE_PRIVACY_EXPOSURE_AUDIT.md
@@ -1,124 +1,213 @@
-# SOCoPilot Phase 3.6 — Corrective Public Exposure Audit
+# SOCoPilot Phase 3.6 — Corrective Public Exposure Audit (Revised)
 
 **Repository:** `gm-prog/socopilot`
-**Mode:** Strictly read-only
+**Mode:** Read-only audit; documentation corrected
 **Owner:** OpenCode
 **Audit date:** 2026-12-21
+**Document status:** corrected revision. This version fixes report-quality defects in the first version of this corrective audit.
 
-## 1. Executive Corrected Exposure Verdict
+## 1. Verdict
 
-**Previous conclusions required correction:** Sensitive host-specific data exists in current public source files on active branches, not only in historical commits. The published privacy remediation plan contained actual host-specific data.
+Sensitive host-specific data is present in **current** public source files on all four inspected Phase 3.6 branches. It is not a history-only problem. One prior published document carried actual values. A second prior document carried partial operational disclosures but no actual values. One test helper file with the real values is local-only and was never published.
 
-**Current exposure summary (redacted):**
-- **P0:** Host username and user SID appear in current public source files on `review/phase36-build-v1-fix` and `review/phase36-build-v1` branches. These values are live in current working trees and enable host identification.
-- **P1:** Codex capability SIDs, capability inventory path, and raw/sorted inventory hashes appear in current public source files on `review/phase36-build-v1-fix` and `review/phase36-build-v1` branches.
-- **P2:** All sensitive values also appear in Git history across multiple branches (historical exposure).
-- **P3:** Published privacy documentation contained actual sensitive values, violating the redacted-identifier requirement.
-- **P4:** No sensitive values found on `review/phase36-handoff-artifact` branch except in the shared `review-artifacts/phase36-build-v1/` subtree.
+**This amendment is documentation redaction only.** It does not remove source-code exposure. It does not remove historical Git exposure. Redacting a document in a new commit does not erase the earlier version from Git history.
 
-**Key correction:** Sensitive values are present in current public source files across multiple branches. The privacy remediation plan published to GitHub contained actual host-specific data and should be replaced with a redacted version.
+## 2. Method and inspected commits
 
-## 2. Current Public-File Exposure Matrix (Redacted)
+Method:
 
-| Branch | File Type | Redacted Identifier | Exposure Type |
+1. Read live remote refs with `git ls-remote` before inspection.
+2. Fetch each branch into a remote-tracking ref, then read blobs by SHA, so content is bound to an exact commit rather than a working tree.
+3. For every candidate file, confirm existence at the exact ref with `git cat-file -e` before scanning.
+4. Scan each blob for each category, using exact-string matching for values and shape matching for categories without known values. Scanning emitted only path, line, category, and count.
+5. Confirm history reachability with pickaxe search over commit ranges per branch.
+
+Inspected commits (verified against live remote refs before inspection):
+
+| Branch | Inspected SHA |
+|---|---|
+| `review/phase36-build-v1` | `bad505144aaf277247c53b9923597470bc5ee071` |
+| `review/phase36-build-v1-fix` | `32e55a2b34341fd59f199f0b929fd6c094e0f808` |
+| `review/phase36-handoff-artifact` | `3f96f4a68e4feff4790743ace42203a65fe40156c` |
+| `review/phase36-recovery-audit-20261221` | `b0b7c737839d77b20cb06b37d1841a8ddbba615e` |
+
+All four live refs matched the expected pins at inspection time.
+
+Placeholders used instead of values: `[REDACTED: host identity]`, `[REDACTED: SID]`, `[REDACTED: host-specific path]`, `[REDACTED: inventory fingerprint]`.
+
+## 3. Severity scale (defined once, applied throughout)
+
+| Level | Definition |
+|---|---|
+| **Critical** | Directly identifies the host or the user account, or a value that is itself a credential. |
+| **High** | Enables capability fingerprinting or inventory reconstruction for the host. |
+| **Medium** | Partial operational disclosure that aids reconstruction only when combined with other data; or a published document that carries such fragments. |
+| **Low** | Metadata only, such as file names and line numbers, with limited standalone value. |
+| **Info** | Procedural or process note. No host data. |
+
+Every finding below cites one level from this table.
+
+## 4. Complete branch-by-branch exposure matrix
+
+Paths are relative to the repository root. Line ranges were verified at the SHA shown for each branch.
+
+### 4.1 `review/phase36-build-v1` @ `bad5051`
+
+| File | Lines | Category | Severity |
+|---|---|---|---|
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 49 | `[REDACTED: host-specific path]` | High |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 69 | `[REDACTED: host identity]` | Critical |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 70 | `[REDACTED: SID]` | Critical |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 247-249 | `[REDACTED: SID]` | High |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 44 | `[REDACTED: inventory fingerprint]` | High |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 45 | `[REDACTED: inventory fingerprint]` | High |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 49-51 | `[REDACTED: SID]` | High |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 177 | `[REDACTED: host identity]` | Critical |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 178 | `[REDACTED: SID]` | Critical |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 6 | `[REDACTED: host-specific path]` | High |
+
+Correction: the first version of this document listed only host identity and SIDs for this branch. It omitted the inventory path and both inventory fingerprints, which are present at the lines above. On this branch the fingerprints sit in the parent source, not in the parser.
+
+### 4.2 `review/phase36-build-v1-fix` @ `32e55a2`
+
+| File | Lines | Category | Severity |
+|---|---|---|---|
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 56 | `[REDACTED: host-specific path]` | High |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 82 | `[REDACTED: host identity]` | Critical |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 83 | `[REDACTED: SID]` | Critical |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 297-299 | `[REDACTED: SID]` | High |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 45-47 | `[REDACTED: SID]` | High |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 168 | `[REDACTED: host identity]` | Critical |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 169 | `[REDACTED: SID]` | Critical |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 6 | `[REDACTED: inventory fingerprint]` | High |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 7 | `[REDACTED: inventory fingerprint]` | High |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 10 | `[REDACTED: host-specific path]` | High |
+| `review-artifacts/phase36-build-v1/REVIEW.md` | 34-35 | `[REDACTED: inventory fingerprint]` | High |
+
+### 4.3 `review/phase36-handoff-artifact` @ `3f96f4a`
+
+| File | Lines | Category | Severity |
 |---|---|---|---|
-| `review/phase36-build-v1-fix` | Production source files | [REDACTED-USERNAME] | Current working tree |
-| `review/phase36-build-v1-fix` | Production source files | [REDACTED-USER-SID] | Current working tree |
-| `review/phase36-build-v1-fix` | Production source files | [REDACTED-CAP-PATH] | Current working tree |
-| `review/phase36-build-v1-fix` | Production source files | [REDACTED-CODEX-SIDS] | Current working tree |
-| `review/phase36-build-v1-fix` | Production source files | [REDACTED-RAW-HASH] | Current working tree |
-| `review/phase36-build-v1-fix` | Production source files | [REDACTED-SORTED-HASH] | Current working tree |
-| `review/phase36-build-v1` | Production source files | [REDACTED-USERNAME] | Current working tree |
-| `review/phase36-build-v1` | Production source files | [REDACTED-USER-SID] | Current working tree |
-| `review/phase36-build-v1` | Production source files | [REDACTED-CODEX-SIDS] | Current working tree |
-| `review/phase36-recovery-audit-20261221` | Audit documentation | [REDACTED-USERNAME] | Published document |
-| `review/phase36-recovery-audit-20261221` | Audit documentation | [REDACTED-USER-SID] | Published document |
-| `review/phase36-recovery-audit-20261221` | Audit documentation | [REDACTED-CODEX-SIDS] | Published document |
-| `review/phase36-recovery-audit-20261221` | Audit documentation | [REDACTED-RAW-HASH] | Published document |
-| `review/phase36-recovery-audit-20261221` | Audit documentation | [REDACTED-SORTED-HASH] | Published document |
-| Local only | Test infrastructure | [REDACTED-REPLACEMENT-TARGETS] | Local working tree only |
-
-## 3. Historical Commit and Reachability Matrix (Redacted)
-
-| Value Category | In current HEAD working tree? | Reachable from `review/phase36-build-v1-fix`? | Reachable from `review/phase36-build-v1`? | Reachable from `review/phase36-recovery-audit-20261221`? | On remote? |
-|---|---|---|---|---|---|
-| Host username | Yes — in source files | Yes — in source and fix commits | Yes — in source commits | Yes — in source and audit plan | Yes — all branches |
-| User SID | Yes — in source files | Yes — in source and fix commits | Yes — in source commits | Yes — in source and audit plan | Yes — all branches |
-| Codex SIDs | Yes — in source files | Yes — in source and fix commits | Yes — in source commits | Yes — in source and audit plan | Yes — all branches |
-| Capability path | Yes — in source files | Yes — in source and fix commits | Partially | Yes — in source and audit plan | Yes — all branches |
-| Raw hash | Yes — in source files | Yes — in later commits | Partially | Yes — in audit plan | Yes — all branches |
-| Sorted hash | Yes — in source files | Yes — in later commits | Yes — REVIEW.md | Yes — in audit plan | Yes — all branches |
-
-**Persistence:** All redacted value categories persist in Git history across all reviewed branches. Values are in both current working trees AND historical commits.
-
-## 4. Branch, Tag, and PR Exposure Matrix (Redacted)
-
-| Branch/Ref | Redacted values present? | Notes |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 56 | `[REDACTED: host-specific path]` | High |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 82 | `[REDACTED: host identity]` | Critical |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 83 | `[REDACTED: SID]` | Critical |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 297-299 | `[REDACTED: SID]` | High |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 45-47 | `[REDACTED: SID]` | High |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 168 | `[REDACTED: host identity]` | Critical |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 169 | `[REDACTED: SID]` | Critical |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 6 | `[REDACTED: inventory fingerprint]` | High |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 7 | `[REDACTED: inventory fingerprint]` | High |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 10 | `[REDACTED: host-specific path]` | High |
+| `review-artifacts/phase36-build-v1/REVIEW.md` | 34-35 | `[REDACTED: inventory fingerprint]` | High |
+| `review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt` | multiple | identity, SID, path, fingerprints | High |
+
+Correction: the first version of this document said this branch had "no sensitive values except in the shared subtree". The shared-subtree statement is right, but the branch also carries a verbatim transcript file with several categories. The earlier wording understated the branch.
+
+### 4.4 `review/phase36-recovery-audit-20261221` @ `b0b7c73`
+
+| File | Lines | Category | Severity |
+|---|---|---|---|
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 56 | path | High |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 82 | host identity | Critical |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 83 | SID | Critical |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 297-299 | SID | High |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 45-47 | SID | High |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 168 | host identity | Critical |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 169 | SID | Critical |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 6, 7 | inventory fingerprint | High |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 10 | host-specific path | High |
+| `review-artifacts/phase36-build-v1/REVIEW.md` | 34-35 | inventory fingerprint | High |
+| `review-artifacts/phase36-recovery-audit-20261221/PRIVACY_REMEDIATION_PLAN.md` | 10, 17, 18, 34, 42, 49 (prior version) | identity, SID, path, fingerprints | Critical |
+
+### 4.5 Local-only, never published
+
+| File | Status | Severity |
+|---|---|---|
+| `review-artifacts/phase36-build-v1/tests/synth-lib.ps1` | Local worktree only. Absent from all four inspected remote trees (`FILE-ABSENT-ON-REF` at every ref). Holds the real values as replacement-target literals. | Medium (local) |
+
+The first version of this document put this file in the public matrix. It is not a published artifact, so it is separated here.
+
+## 5. History reachability
+
+| Category | `review/phase36-build-v1` | `review/phase36-build-v1-fix` | `review/phase36-handoff-artifact` | `review/phase36-recovery-audit-20261221` |
+|---|---|---|---|---|
+| Host identity | `1934da8` | `1934da8` | `3f96f4a`, `1934da8` | `6330045`, `1934da8` |
+| User SID | `1934da8` | `1934da8` | `3f96f4a`, `1934da8` | `6330045`, `1934da8` |
+| Capability SIDs | `0917c1e`, `1934da8` | `0917c1e`, `1934da8` | `0917c1e`, `1934da8` | `0917c1e`, `1934da8` |
+| Inventory path | `3ee9630`, `387b756`, `0917c1e` | same | `3f96f4a` plus same | `6330045` plus same |
+| Raw fingerprint | `0917c1e` | `32e55a2`, `d66b776`, `0917c1e` | `3f96f4a`, `32e55a2`, `d66b776`, `0917c1e` | `6330045`, `32e55a2`, `d66b776`, `0917c1e` |
+| Sorted fingerprint | `bad5051`, `0917c1e`, `1934da8` | `32e55a2`, `d66b776`, `bad5051`, `0917c1e`, `1934da8` | `3f96f4a` plus full fix list | `6330045` plus full fix list |
+
+Every category is reachable from both current snapshots and history on every branch.
+
+## 6. Prior-document assessment (corrected)
+
+| Document | What exact inspection shows | Severity |
+|---|---|---|
+| `PRIVACY_REMEDIATION_PLAN.md` (prior version, added by `6330045`) | **Actual values.** It stated the host identity, user SID, three capability SIDs, the inventory path, and both inventory fingerprints in plain text, in headings and tables. | Critical |
+| `PRIVACY_EXPOSURE_AUDIT.md` (prior version) | **No actual values.** It used placeholder identifiers. It did disclose partial operational data: a numeric range of relative identifiers, file names, line numbers, and one commit SHA that maps values to files. | Medium |
+| `CORRECTIVE_PRIVACY_EXPOSURE_AUDIT.md` (prior version) | No actual values. It used placeholders. It had report-quality defects: an incomplete matrix, a wrong description of the second document, and inconsistent severity labels. | Low |
+
+Correction: the first version of this document claimed that `PRIVACY_EXPOSURE_AUDIT.md` carried a hostname, user identity, user SID, and both fingerprints as actual values. Exact inspection shows it did not. It carried placeholders plus partial operational pointers. Only the remediation plan carried actual values. This distinction matters: the risk from the second document is reconstruction risk, not direct disclosure.
+
+## 7. Exposure location summary
+
+| Location | Exposed? | Note |
 |---|---|---|
-| `review/phase36-build-v1-fix` (local) | YES — in source files | Current working tree has modified tracked files |
-| `review/phase36-build-v1` (local) | YES — in source files | Original v1 branch |
-| `origin/review/phase36-build-v1` (remote) | YES — confirmed via remote inspection | Same value categories as local fix branch |
-| `origin/review/phase36-build-v1-fix` (remote) | YES — confirmed via remote inspection | Same value categories as local fix branch |
-| `review/phase36-recovery-audit-20261221` (local+remote) | YES — in audit documentation | Contains redacted audit plan; source files also have values |
-| `review/phase36-handoff-artifact` (remote) | YES — in shared subtree | Contains source files with redacted values |
-| Tags | NONE | No tags in repository |
-| PRs | NO direct exposure | No PRs reference phase36 branches; phase36 work done on branches without PRs |
-| Local evidence branches | CONFIRMED LOCAL ONLY | `evidence/d1-final-runtime-audit-redacted-20261217` and `evidence/d1-local-candidate-patch-20261217` contain no confirmed sensitive values on remote |
+| Current public branch snapshots | Yes, all four branches | Source files in the shared build subtree |
+| Current public documentation | Yes, one prior document with actual values; one with partial pointers | Both are replaced by this revision in the current version only |
+| Reachable history | Yes, all four branches | Earlier blobs remain reachable |
+| Tags | None | No tags in the repository |
+| Pull requests | Not re-verified | Earlier inspection found no pull request targeting a Phase 3.6 branch. Unconfirmed. |
+| Local-only files | One test helper | Not published |
 
-## 5. Privacy-Plan Disclosure Assessment (Redacted)
+## 8. What this amendment does and does not do
 
-**PRIVACY_REMEDIATION_PLAN.md (published commit):**
-- Contains actual sensitive values: hostname, user identity, user SID, Codex capability SIDs, raw inventory hash, sorted SID-set hash, capability inventory file path
-- Violated the "redacted identifiers only" requirement upon publication
-- Requires replacement with version using [REDACTED] identifiers only
+Does:
 
-**PRIVACY_EXPOSURE_AUDIT.md (published commit):**
-- Contains actual sensitive values: hostname, user identity, user SID, raw inventory hash, sorted SID-set hash
-- Violated the "redacted identifiers only" requirement upon publication
-- Requires replacement with version using [REDACTED] identifiers only
+- Removes actual and reconstructible host-specific values from the current version of the three audit documents.
+- Corrects the wrong "historical only" conclusion.
+- Records verified line ranges and inspected SHAs.
 
-**Both published reports require replacement** with versions using [REDACTED] identifiers only. The fact that they previously contained actual values means they cannot be considered safe for public consumption.
+Does not:
 
-## 6. Corrections to the Previous Report (Redacted)
+- Remove values from source files. Source exposure remains open on all four branches.
+- Remove values from `REVIEW.md` or from the handoff transcript file. These are outside this task's scope and are reported, not changed.
+- Remove historical Git exposure. Earlier blobs stay reachable.
+- Change any source branch, tag, pull request, or historical commit.
 
-The previous audit report made these incorrect claims (all corrected with redacted identifiers):
+## 9. Findings outside the three-document scope
 
-1. Claim that sensitive information existed only in historical commits — **CORRECTED**: Values also present in current public source files on active branches
-2. Claim that the privacy plan was safe to publish — **CORRECTED**: Published plan contained actual host-specific data
-3. Claim that GitHub Support was unnecessary — **CORRECTED**: Reports themselves contained exposed values; future cached copies cannot be fully controlled
-4. Classification of affected branches was complete — **CORRECTED**: All four major branches inspected and confirmed to contain value categories
-5. Claim that local-only exposure was confirmed — **CORRECTED**: Source files on `review/phase36-build-v1-fix` are on remote; only `synth-lib.ps1` is truly local
+Recorded, not changed:
 
-## 7. Severity-Ranked Risks (Redacted)
+| Item | Branch | Lines | Category | Severity |
+|---|---|---|---|---|
+| `review-artifacts/phase36-build-v1/REVIEW.md` | `phase36-build-v1-fix`, `phase36-handoff-artifact`, `phase36-recovery-audit-20261221` | 34-35 | `[REDACTED: inventory fingerprint]` | High |
+| `review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt` | `phase36-handoff-artifact` only | multiple | identity, SID, path, fingerprints | High |
 
-1. **P0:** Host username and user SID in current public source files on `review/phase36-build-v1-fix` — enables host identification from public repo
-2. **P1:** All other sensitive value categories in current public source files — enables capability fingerprinting from public repo
-3. **P2:** Same value categories in Git history across branches — persistent historical exposure
-4. **P3:** Published privacy remediation plan contained actual sensitive values — document compromise; requires new redacted version
-5. **P4:** Published privacy exposure audit contained actual sensitive values — document compromise; requires new redacted version
-6. **P5:** Local test infrastructure containing replacement targets — local exposure only, not confirmed on remote
+Pre-existing and unrelated to Phase 3.6, recorded for completeness:
 
-## 8. Recommended Containment and Remediation Sequence (Redacted)
+| Item | Branches | Lines | Category | Severity |
+|---|---|---|---|---|
+| `README.md` | all inspected branches | 53 | `[REDACTED: host-specific path]` fragment | Medium |
+| `docker/docker-compose.yml` | all inspected branches | 49 | `[REDACTED: host-specific path]` fragment | Medium |
 
-1. **Immediate: Replace published reports with redacted versions** — Create new `PRIVACY_REMEDIATION_PLAN.md` and `PRIVACY_EXPOSURE_AUDIT.md` using [REDACTED] identifiers only; publish to GitHub; old reports remain as historical reference with noted issues
-2. **Short-term: Implement privacy separation in source** — When source edits are permitted, move all host-specific values to external private config; public source contains no real identifiers; fail-closed when config absent
-3. **Short-term: Update test infrastructure** — If test files are pushed to remote, replace real replacement targets with synthetic/config-based values
-4. **Medium-term: Create clean source revision** — If warranted, produce new source revision without sensitive values; note that history rewriting may not remove all cached copies
-5. **Long-term: Establish private/config separation pattern** — Move all host-specific values to external config outside repo; public source contains no real host identifiers; authentication/preflight remains strict
+## 10. Remaining risks
 
-## 9. Exact Next Implementation Task
+1. **Critical** — host identity and user SID in current public source on all four branches.
+2. **High** — capability SIDs, inventory path, and both fingerprints in current public source.
+3. **High** — the same categories reachable in history on all four branches.
+4. **High** — a public transcript file repeats several categories in prose.
+5. **Medium** — `REVIEW.md` publishes both inventory fingerprints.
+6. **Low** — earlier versions of the audit documents remain reachable in history.
+7. **Info** — the local-only test helper is not published.
 
-No implementation tasks per original read-only instruction. The corrective audit establishes the complete exposure picture. Original worktree preserved: branch `review/phase36-build-v1-fix`, HEAD `32e55a2b34341fd59f199f0b929fd6c094e0f808`, 8 modified tracked, 9 untracked, 0 staged.
+## 11. Decisions deferred to separate tasks
 
-## Footer (prohibitions compliance)
+1. Source remediation for the four production and test files.
+2. Treatment of `REVIEW.md` and the handoff transcript file.
+3. Whether the hosting provider must take part in history cleanup. This is not assessed here. No claim is made either way.
 
-- Repository modifications: NOT PERFORMED
-- Reports modified: NO (this is a new report; existing reports on GitHub retain their original content)
-- Git history rewritten: NO
-- Branches/tags/PRs deleted: NO
-- Pushes or commits: NO (original worktree and refs preserved; this is a new report addition)
-- Builds/tests: NOT PERFORMED
-- Real inventory/process access: NOT PERFORMED
-- Original dirty worktree preserved: CONFIRMED
+## 12. Worktree statement
 
-**Stop after the report. Do not perform remediation.**
+The original worktree was preserved. Branch `review/phase36-build-v1-fix`, HEAD `32e55a2b34341fd59f199f0b929fd6c094e0f808`, 8 modified tracked files, 9 untracked files, 0 staged. This audit and amendment ran in a separate worktree.
diff --git a/review-artifacts/phase36-recovery-audit-20261221/PRIVACY_EXPOSURE_AUDIT.md b/review-artifacts/phase36-recovery-audit-20261221/PRIVACY_EXPOSURE_AUDIT.md
index 839163e..b566920 100644
--- a/review-artifacts/phase36-recovery-audit-20261221/PRIVACY_EXPOSURE_AUDIT.md
+++ b/review-artifacts/phase36-recovery-audit-20261221/PRIVACY_EXPOSURE_AUDIT.md
@@ -1,87 +1,169 @@
-# Phase 3.6 — Public Privacy Exposure & Git History Audit
+# Phase 3.6 — Public Privacy Exposure & Git History Audit (Corrected Revision)
 
 **Repository:** `gm-prog/socopilot`
-**Type:** Strictly read-only audit
+**Type:** Read-only audit, documentation corrected
 **Audit date:** 2026-12-21
+**Document status:** **superseded conclusions marked and corrected.** The first version of this document reached a wrong overall conclusion. This revision keeps that history visible and states what was wrong.
 
-## 1. Executive Exposure Verdict
+## 0. Why this revision exists
 
-- **P0 exposure**: Host username and user SID appear in Git history across multiple public branches. These values enable host identification.
-- **P1 exposure**: Codex capability SIDs (RIDs 1034-1036), capability inventory path, and raw/sorted inventory hashes appear in Git history. These enable capability fingerprinting.
-- **P2 exposure**: Audit documentation references affected line numbers and file paths that map to real host identifiers.
-- No sensitive values appear in the current working tree on `review/phase36-build-v1-fix` at HEAD `32e55a2b34341fd59f199f0b929fd6c094e0f808`. Values exist only in historical commits.
-- GitHub remote has same historical exposure across branches: `review/phase36-build-v1`, `review/phase36-build-v1-fix`, `review/phase36-recovery-audit-20261221`.
+The first version of this document concluded that sensitive host data existed **only in historical commits**, and that the current working trees of the audited branches were free of live values. Exact inspection at fixed branch SHAs shows that conclusion was wrong. Current public source files on every inspected Phase 3.6 branch contain live host-specific values.
 
-## 2. Complete Affected File and Commit Inventory
+The following claims in the first version are wrong and must not be relied on:
 
-Sensitive values are referenced by redacted identifiers. Actual values are not reproduced.
+1. "No sensitive values appear in the current working tree" — wrong. Values are present in current tree blobs, not only in older commits.
+2. "All sensitive values are in Git history, not in the working tree" — wrong, for the same reason.
+3. "Historical only" persistence labels — wrong. The categories persist in both current snapshots and history.
+4. "`origin/review/phase36-handoff-artifact`: no direct sensitive-value exposure found" — wrong. That branch carries the same exposure in its shared build subtree, plus an extra header/transcript file.
+5. "GitHub Support: Not needed" — unsupported. History cleanup is a separate decision and is not assessed here.
+6. Cited line numbers do not match any inspected ref. The corrected line ranges appear in section 2.
+7. This document contained partial operational fragments: a numeric range of relative identifiers and file/line pointers. Those fragments are removed in this revision.
 
-| Value Category | Redacted Identifier | File(s) | Line(s) | Commit(s) Exposing Value |
-|---|---|---|---|---|
-| Host username | [REDACTED-USERNAME] | child-source.ps1, parent-source.ps1, synth-lib.ps1 | 497, 560, 270 | `6330045` (new), `1934da8` |
-| User SID | [REDACTED-USER-SID] | child-source.ps1, parent-source.ps1, synth-lib.ps1 | 498, 561, 271 | `6330045` (new), `0917c1e`, `1934da8` |
-| Codex SIDs (RIDs 1034-1036) | [REDACTED-CODEX-SIDS] | child-source.ps1, parent-source.ps1 | 880-882, 349-351 | `6330045` (new), `d66b776`, `0917c1e` |
-| Capability inventory path | [REDACTED-CAP-PATH] | child-source.ps1, shared-capability-parser.ps1 | 824, 322 | `6330045` (new), `d66b776`, `387b756` |
-| Raw inventory hash | [REDACTED-RAW-HASH] | shared-capability-parser.ps1, synth-lib.ps1 | 318, 273 | `6330045` (new), `d66b776` |
-| Sorted SID hash | [REDACTED-SORTED-HASH] | shared-capability-parser.ps1, synth-lib.ps1 | 319, 274 | `6330045` (new), `d66b776`, `bad5051` |
+This revision does not make the first version look accurate. The audit history is kept only to show what was recorded and then corrected.
 
-## 3. Public Branch, Tag, and PR Exposure Matrix
+## 1. Corrected exposure summary
 
-| Branch/Ref | Exposure | Note |
+Exposure must be separated into four distinct locations. A single label such as "historical only" hides the live problem.
+
+| Location | Meaning | Status after exact inspection |
+|---|---|---|
+| Current public branch snapshots | Live blobs on pushed branches | **Exposed.** Host identity, user SID, capability SIDs, inventory path, and inventory fingerprints are present in current source files on all four inspected branches. |
+| Reachable historical commits | Older commits still reachable from pushed refs | **Exposed.** The same categories appear in multiple commits on every inspected branch. |
+| Published documentation | Markdown documents pushed to the audit branch | **Exposed (prior version).** One prior document carried actual values; two prior documents carried partial operational fragments. This revision removes them from the current version only. |
+| Local-only files | Files that exist only in the local worktree | **Exposed locally.** One test helper file holds the real values as replacement targets and is absent from all inspected remote trees. |
+
+## 2. Branch-by-branch exposure matrix (corrected)
+
+Inspected commits:
+
+| Branch | Inspected SHA |
+|---|---|
+| `review/phase36-build-v1` | `bad505144aaf277247c53b9923597470bc5ee071` |
+| `review/phase36-build-v1-fix` | `32e55a2b34341fd59f199f0b929fd6c094e0f808` |
+| `review/phase36-handoff-artifact` | `3f96f4a68e4feff4790743ace42203a65fe40156c` |
+| `review/phase36-recovery-audit-20261221` | `b0b7c737839d77b20cb06b37d1841a8ddbba615e` |
+
+All paths below are relative to the repository root.
+
+### `review/phase36-build-v1` @ `bad5051`
+
+| File | Lines | Category |
+|---|---|---|
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 49 | `[REDACTED: host-specific path]` |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 69 | `[REDACTED: host identity]` |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 70 | `[REDACTED: SID]` |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 247-249 | `[REDACTED: SID]` |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 44 | `[REDACTED: inventory fingerprint]` |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 45 | `[REDACTED: inventory fingerprint]` |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 49-51 | `[REDACTED: SID]` |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 177 | `[REDACTED: host identity]` |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 178 | `[REDACTED: SID]` |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 6 | `[REDACTED: host-specific path]` |
+
+Notes: the capability inventory fingerprints appear in the parent source on this branch, not in the parser. The parser on this branch has no fingerprint constants.
+
+### `review/phase36-build-v1-fix` @ `32e55a2`
+
+| File | Lines | Category |
+|---|---|---|
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 56 | `[REDACTED: host-specific path]` |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 82 | `[REDACTED: host identity]` |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 83 | `[REDACTED: SID]` |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 297-299 | `[REDACTED: SID]` |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 45-47 | `[REDACTED: SID]` |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 168 | `[REDACTED: host identity]` |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 169 | `[REDACTED: SID]` |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 6 | `[REDACTED: inventory fingerprint]` |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 7 | `[REDACTED: inventory fingerprint]` |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 10 | `[REDACTED: host-specific path]` |
+| `review-artifacts/phase36-build-v1/REVIEW.md` | 34-35 | `[REDACTED: inventory fingerprint]` |
+
+Notes: on this branch the fingerprints moved from the parent source into the parser. `REVIEW.md` is a public Markdown document outside the three-document scope of the current redaction task.
+
+### `review/phase36-handoff-artifact` @ `3f96f4a`
+
+| File | Lines | Category |
 |---|---|---|
-| `origin/review/phase36-build-v1` | Historical — sensitive values in source commits | Base v1 branch |
-| `origin/review/phase36-build-v1-fix` | Historical — same values in source + fix commits | Current HEAD: `32e55a2b34341fd59f199f0b929fd6c094e0f808` |
-| `origin/review/phase36-recovery-audit-20261221` | Contains commit `6330045` adding privacy remediation plan | Audit branch — report only |
-| `origin/review/phase36-handoff-artifact` | No direct sensitive-value exposure found | |
-| Tags | None found containing sensitive values | |
-| PRs | `pr21-runtime-evidence-20261208`, `pr21-runtime-evidence-correction-20261208` | Review separately; no sensitive values found in title/commit messages |
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 56, 82, 83, 297-299 | path, host identity, SIDs |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 45-47, 168, 169 | SIDs, host identity |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 6, 7, 10 | fingerprints, path |
+| `review-artifacts/phase36-build-v1/REVIEW.md` | 34-35 | fingerprints |
+| `review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt` | multiple | host identity, SID, path, fingerprints |
+
+Notes: this branch has the largest current-tree footprint. It carries the shared build subtree plus a verbatim transcript file that contains several categories. That transcript file is absent from the audit branch.
+
+### `review/phase36-recovery-audit-20261221` @ `b0b7c73`
+
+| File | Lines | Category |
+|---|---|---|
+| `review-artifacts/phase36-build-v1/child-source.ps1` | 56, 82, 83, 297-299 | path, host identity, SIDs |
+| `review-artifacts/phase36-build-v1/parent-source.ps1` | 45-47, 168, 169 | SIDs, host identity |
+| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | 6, 7, 10 | fingerprints, path |
+| `review-artifacts/phase36-build-v1/REVIEW.md` | 34-35 | fingerprints |
+| `review-artifacts/phase36-recovery-audit-20261221/PRIVACY_REMEDIATION_PLAN.md` | 10, 17, 18, 34, 42, 49 | host identity, SID, path, fingerprints (prior version) |
+
+Notes: the audit branch inherits the same build subtree, so it also carries source exposure.
+
+### Local-only
+
+| File | Status |
+|---|---|
+| `review-artifacts/phase36-build-v1/tests/synth-lib.ps1` | Present in the local worktree only. Absent from all four inspected remote trees. Holds the real values as replacement targets. |
+
+## 3. Historical reachability
+
+For each branch, commits that add or remove any of the inspected values:
 
-## 4. Historical Reachability and Persistence Findings
+| Branch | Host identity | User SID | Capability SIDs | Inventory path | Raw fingerprint | Sorted fingerprint |
+|---|---|---|---|---|---|---|
+| `review/phase36-build-v1` | `1934da8` | `1934da8` | `0917c1e`, `1934da8` | `3ee9630`, `387b756`, `0917c1e` | `0917c1e` | `bad5051`, `0917c1e`, `1934da8` |
+| `review/phase36-build-v1-fix` | `1934da8` | `1934da8` | `0917c1e`, `1934da8` | same as above | `32e55a2`, `d66b776`, `0917c1e` | `32e55a2`, `d66b776`, `bad5051`, `0917c1e`, `1934da8` |
+| `review/phase36-handoff-artifact` | `3f96f4a`, `1934da8` | `3f96f4a`, `1934da8` | `0917c1e`, `1934da8` | `3f96f4a` plus same | `3f96f4a`, `32e55a2`, `d66b776`, `0917c1e` | `3f96f4a`, `32e55a2`, `d66b776`, `bad5051`, `0917c1e`, `1934da8` |
+| `review/phase36-recovery-audit-20261221` | `6330045`, `1934da8` | `6330045`, `1934da8` | `0917c1e`, `1934da8` | `6330045` plus same | `6330045`, `32e55a2`, `d66b776`, `0917c1e` | `6330045`, `32e55a2`, `d66b776`, `bad5051`, `0917c1e`, `1934da8` |
 
-| Value Category | Reachable from current HEAD `32e55a2`? | Reachable from GitHub remote? | Persistence status |
-|---|---|---|---|
-| Host username | No — only in history older than `1934da8` | Yes — in `origin/review/phase36-build-v1` and `origin/review/phase36-build-v1-fix` | Historical only |
-| User SID | No — only in history older than `0917c1e` | Yes — same branches | Historical only |
-| Codex SIDs | No — only in history older than `0917c1e` | Yes — same branches | Historical only |
-| Capability path | No — only in history older than `387b756` | Yes — same branches | Historical only |
-| Raw hash | No — only in `d66b776` and newer | Yes — `origin/review/phase36-build-v1-fix` contains `d66b776` | Historical + remote |
-| Sorted hash | No — in `bad5051` and newer | Yes — `origin/review/phase36-build-v1-fix` contains `bad5051` → `d66b776` chain | Historical + remote |
+Persistence: every category is reachable both from current snapshots and from history on all four branches. Commit `6330045` added the prior document that carried actual values.
 
-All sensitive values are in Git history, not in the working tree. The original worktree `review/phase36-build-v1-fix` at HEAD `32e55a2b34341fd59f199f0b929fd6c094e0f808` contains no live sensitive values. Values persist in historical commits reachable from remote refs.
+## 4. Other refs
 
-## 5. Local vs. Remote Evidence Distinction
+| Ref type | Result |
+|---|---|
+| Tags | None in the repository. |
+| Pull requests | Not re-verified in this documentation revision. Earlier inspection found no pull request that targets a Phase 3.6 branch. Treat as unconfirmed. |
 
-[REDACTED LINE: host identity]
-[REDACTED LINE: host-specific UNC path]
+## 5. Severity scale used in this document
 
-## 6. Severity-Ranked Privacy Risks
+- **Critical:** directly identifies the host or the user account.
+- **High:** enables capability fingerprinting or inventory reconstruction.
+- **Medium:** partial operational disclosure that helps reconstruction when combined with other data.
+- **Low:** metadata such as file names and line numbers, of limited standalone value.
+- **Info:** procedural note.
 
-1. **P0**: Host username and user SID in Git history on public branches — enables host identification
-2. **P1**: Codex capability SIDs (RIDs 1034-1036) and inventory path in Git history — enables capability fingerprinting
-3. **P2**: Raw inventory hash and sorted SID hash in Git history — enables inventory reconstruction
-4. **P3**: Audit documentation references line numbers and file paths that map to real host identifiers
-5. **P4**: Synthetic test infrastructure contains replacement targets referencing real values — test code may persist values in history
+## 6. Risks, ranked
 
-## 7. Recommended Remediation
+1. **Critical** — host identity and user SID sit in current public source files on all four branches.
+2. **High** — capability SIDs, inventory path, and both inventory fingerprints sit in current public source files.
+3. **High** — the same categories are reachable in history on all four branches.
+4. **Medium** — a public transcript file on the handoff branch repeats several categories in prose form.
+5. **Medium** — the prior version of the remediation plan carried actual values in a published document.
+6. **Low** — this revision removes the fragments but cannot remove earlier blobs.
+7. **Info** — the local-only test helper is not published.
 
-- **No Git history rewriting** — prohibited by task constraints
-- **No branch/tag deletion** — prohibited
-- **Publish the privacy remediation plan** already committed to `review/phase36-recovery-audit-20261221` (commit `63300457b565e7f061200bc4bdc714e6e431e3d4`)
-- **Document** that all sensitive values exist only in Git history, not in current working tree on any active branch
-- **For future work**: when source edits are permitted, implement privacy separation (private config outside repo, fail-closed config loading, config-based SID/path/hash values)
-- **GitHub Support**: Not needed — no values in current public refs, only in historical commit ancestry
+## 7. Corrections to the earlier report
 
-## 8. Exact Next Implementation Task
+| Earlier claim | Corrected finding |
+|---|---|
+| Values exist only in history | Values exist in current snapshots and in history |
+| Current working trees are clean | Current snapshot blobs are exposed on all four branches |
+| Handoff branch is clean | Handoff branch is the most exposed snapshot |
+| Requests to GitHub Support not needed | Not assessed here; recorded as a separate decision |
+| Line numbers 497, 560, 880, 824 and similar | Do not match any inspected ref; corrected ranges are in section 2 |
 
-No implementation tasks. The audit report and privacy remediation plan are published on GitHub. Original worktree preserved exactly. No files modified, no builds run, no tests executed, no commits or PRs created beyond the audit branch addition.
+## 8. Scope of this revision
 
-## Footer
+This is documentation redaction only. It corrects and redacts one document. It does not change source code, does not remove values from source files, does not remove values from the transcript file, does not redact `REVIEW.md`, and does not remove earlier versions from Git history. Deleting or redacting a document in a new commit does not erase the earlier version from history.
 
-- Repository modifications: NOT PERFORMED
-- Git history rewritten: NO
-- Branches or tags deleted: NO
-- Pushes or PRs created: NO
-- Builds or tests executed: NO
-- Real inventory or process access: NOT PERFORMED
+## 9. Next steps
 
-**Stop after the report. Do not perform remediation.**
+1. Decide, as a separate task, how to treat `REVIEW.md` and the handoff transcript file.
+2. Remediate the source files listed in section 2 under a separate task with its own review.
+3. Assess history cleanup, including whether a hosting provider must be involved, as its own decision with evidence.
diff --git a/review-artifacts/phase36-recovery-audit-20261221/PRIVACY_REMEDIATION_PLAN.md b/review-artifacts/phase36-recovery-audit-20261221/PRIVACY_REMEDIATION_PLAN.md
index e5fe3e7..b24e184 100644
--- a/review-artifacts/phase36-recovery-audit-20261221/PRIVACY_REMEDIATION_PLAN.md
+++ b/review-artifacts/phase36-recovery-audit-20261221/PRIVACY_REMEDIATION_PLAN.md
@@ -1,130 +1,140 @@
-# Phase 3.6 — Privacy Remediation Planning Report
+# Phase 3.6 — Privacy Remediation Planning Report (Redacted Revision)
 
 Date: 2026-12-21
-Repository: gm-prog/socopilot
-Audited worktree branch: review/phase36-build-v1-fix
-Audited HEAD: 32e55a2b34341fd59f199f0b929fd6c094e0f808
+Repository: `gm-prog/socopilot`
+Audited worktree branch: `review/phase36-build-v1-fix`
+Audited HEAD: `32e55a2b34341fd59f199f0b929fd6c094e0f808`
+Document status: **redacted revision.** This version replaces an earlier published version of this document that contained actual host-specific values. The replacement removes those values from the current version only. Earlier versions remain reachable in Git history.
 
-## 1. Sensitive-value occurrence inventory
+## 1. Exposure categories and verified locations
 
-[REDACTED LINE: host identity]
+This section records where each category of host-specific data appears. Values are not reproduced. Placeholders identify the category only.
 
-| File | Line | Classification | Behavior that depends on it | Can be replaced by config? | Synthetic replacement for public tests |
-|---|---|---|---|---|---|
-| child-source.ps1 | 497 | Production logic — Test-CallerPreflight | Compares identity.Name against this string; fails preflight if mismatch | Yes — read from private config | SYNTH\p36user |
-| parent-source.ps1 | 560 | Production logic — Test-CallerPreflight | Same as above | Yes — read from private config | SYNTH\p36user |
-| synth-lib.ps1 | 270 | Test helper — New-SyntheticComponentSet | prodIdentityName used as search string for exact-count replacement | N/A (test infrastructure) | N/A |
+Placeholder key:
 
-[REDACTED LINE: host-derived SID component]
+- `[REDACTED: host identity]` — domain-qualified user account name.
+- `[REDACTED: SID]` — Windows security identifier (user account or dedicated capability account).
+- `[REDACTED: host-specific path]` — absolute file path inside a specific user profile.
+- `[REDACTED: inventory fingerprint]` — SHA-256 fingerprint of a capability inventory file or of a sorted SID set.
 
-| File | Line | Classification | Behavior that depends on it | Can be replaced by config? | Synthetic replacement for public tests |
-|---|---|---|---|---|---|
-[REDACTED LINE: host-specific SID]
-[REDACTED LINE: host-specific SID]
-| synth-lib.ps1 | 271 | Test helper — New-SyntheticComponentSet | prodIdentitySid used as search string for exact-count replacement | N/A (test infrastructure) | N/A |
+### Category H1 — Host identity
 
-[REDACTED LINE: host-derived SID component]
+| Branch | File | Lines | Classification |
+|---|---|---|---|
+| `review/phase36-build-v1` | `review-artifacts/phase36-build-v1/child-source.ps1` | 69 | Production logic — caller preflight |
+| `review/phase36-build-v1` | `review-artifacts/phase36-build-v1/parent-source.ps1` | 177 | Production logic — caller preflight |
+| `review/phase36-build-v1-fix` | `review-artifacts/phase36-build-v1/child-source.ps1` | 82 | Production logic — caller preflight |
+| `review/phase36-build-v1-fix` | `review-artifacts/phase36-build-v1/parent-source.ps1` | 168 | Production logic — caller preflight |
 
-| File | Line | Classification | Behavior that depends on it | Can be replaced by config? | Synthetic replacement for public tests |
-|---|---|---|---|---|---|
-[REDACTED LINE: host-specific SID]
-[REDACTED LINE: host-specific SID]
-| synth-lib.ps1 | 276-278 | Test helper — New-SyntheticComponentSet | prodCodex array used for exact-count replacement | N/A (test infrastructure) | N/A |
+Behavior that depends on it: the preflight compares the live identity name against this value and fails when it does not match. It is a configuration value, not an algorithm constant, so it can move to private configuration without weakening the check.
 
-[REDACTED LINE: host identity]
+### Category H2 — User account SID
 
-| File | Line | Classification | Behavior that depends on it | Can be replaced by config? | Synthetic replacement for public tests |
-|---|---|---|---|---|---|
-[REDACTED LINE: host identity (domain-qualified account)]
-| shared-capability-parser.ps1 | 322 | Production logic — Get-CapabilitySidInventory param default | Default path used when caller omits Path | Yes — remove default; require explicit path; fail closed if absent | Synthetic temp file path |
-| synth-lib.ps1 | 272 | Test helper — New-SyntheticComponentSet | prodCapPath used for exact-count replacement | N/A (test infrastructure) | N/A |
+| Branch | File | Lines | Classification |
+|---|---|---|---|
+| `review/phase36-build-v1` | `child-source.ps1` | 70 | Production logic — caller preflight |
+| `review/phase36-build-v1` | `parent-source.ps1` | 178 | Production logic — caller preflight |
+| `review/phase36-build-v1-fix` | `child-source.ps1` | 83 | Production logic — caller preflight |
+| `review/phase36-build-v1-fix` | `parent-source.ps1` | 169 | Production logic — caller preflight |
 
-[REDACTED LINE: inventory fingerprint]
+Behavior: the preflight compares the live user SID against this value and fails when it does not match. Replaceable by private configuration.
 
-| File | Line | Classification | Behavior that depends on it | Can be replaced by config? | Synthetic replacement for public tests |
-|---|---|---|---|---|---|
-| shared-capability-parser.ps1 | 318 | Production logic — EXPECTED_CAP_RAW_HASH | Raw bytes of the inventory file are hashed and compared; mismatch returns null | Yes — read from private config; fail closed if absent | Synthetic inventory raw hash (computed at test time) |
-| synth-lib.ps1 | 273 | Test helper — New-SyntheticComponentSet | prodCapRawHash used for exact-count replacement | N/A (test infrastructure) | N/A |
+### Category H3 — Dedicated capability SIDs (three values)
 
-[REDACTED LINE: inventory fingerprint]
+| Branch | File | Lines | Classification |
+|---|---|---|---|
+| `review/phase36-build-v1` | `child-source.ps1` | 247-249 | Production logic — capability SID array |
+| `review/phase36-build-v1` | `parent-source.ps1` | 49-51 | Production logic — capability SID array |
+| `review/phase36-build-v1-fix` | `child-source.ps1` | 297-299 | Production logic — capability SID array |
+| `review/phase36-build-v1-fix` | `parent-source.ps1` | 45-47 | Production logic — capability SID array |
 
-| File | Line | Classification | Behavior that depends on it | Can be replaced by config? | Synthetic replacement for public tests |
-|---|---|---|---|---|---|
-| shared-capability-parser.ps1 | 319 | Production logic — EXPECTED_CAP_SORTED_HASH | Sorted-unique SID list is hashed and compared; mismatch returns null | Yes — read from private config; fail closed if absent | Synthetic inventory sorted hash (computed at test time) |
-| synth-lib.ps1 | 274 | Test helper — New-SyntheticComponentSet | prodCapSortedHash used for exact-count replacement | N/A (test infrastructure) | N/A |
+Behavior: the arrays are passed to target-process inspection and used to count SID matches in the inspected process tokens. They can come from private configuration or from the authenticated inventory.
 
-### Files with no sensitive data (no changes needed for privacy)
+### Category H4 — Capability inventory path
 
-| File | Reason |
-|---|---|
-| interop.cs | Native P/Invoke declarations; no host identity, paths, or hashes |
-| launcher.ps1 | Embedded package integrity hash is a package digest, not host data; must be rebuilt after source changes |
-| SHA256SUMS | File checksums; regenerated after build |
-| json-strict-parser.ps1 | Strict JSON parser; no host data |
-| tests/fake-interop.cs | Synthetic SIDs only (880000001/770000001 ranges) |
-| tests/fault-child-source.ps1 | Synthetic SIDs only (990000001 range) |
-| tests/integration-suite.ps1 | References cap_sid_inventory_invalid reason code only; no host data |
-| tests/protocol-suite.ps1 | No host data |
-| tests/token-preflight-suite.ps1 | Synthetic SIDs only (770000001/880000001 ranges) |
-
-## 2. Minimal privacy separation design
+| Branch | File | Lines | Classification |
+|---|---|---|---|
+| `review/phase36-build-v1` | `child-source.ps1` | 49 | Production logic — inventory path argument |
+| `review/phase36-build-v1` | `shared-capability-parser.ps1` | 6 | Production logic — parameter default |
+| `review/phase36-build-v1-fix` | `child-source.ps1` | 56 | Production logic — inventory path argument |
+| `review/phase36-build-v1-fix` | `shared-capability-parser.ps1` | 10 | Production logic — parameter default |
+
+Behavior: the path is read by the capability inventory loader. Replaceable by private configuration. The parser default should be removed so a missing path fails closed.
+
+### Category H5 — Raw inventory fingerprint
+
+| Branch | File | Lines | Classification |
+|---|---|---|---|
+| `review/phase36-build-v1` | `parent-source.ps1` | 44 | Production logic — expected raw hash |
+| `review/phase36-build-v1-fix` | `shared-capability-parser.ps1` | 6 | Production logic — expected raw hash constant |
+
+Behavior: the raw bytes of the inventory file are hashed and compared. A mismatch makes the inventory loader return null.
+
+### Category H6 — Sorted SID-set fingerprint
+
+| Branch | File | Lines | Classification |
+|---|---|---|---|
+| `review/phase36-build-v1` | `parent-source.ps1` | 45 | Production logic — expected sorted hash |
+| `review/phase36-build-v1-fix` | `shared-capability-parser.ps1` | 7 | Production logic — expected sorted hash constant |
+
+Behavior: the sorted unique SID list is hashed and compared. A mismatch makes the inventory loader return null.
+
+### Local-only exposure (not published)
+
+`review-artifacts/phase36-build-v1/tests/synth-lib.ps1` holds the same categories as search strings for exact-count replacement. This file is absent from all four inspected remote trees and exists only in the local worktree. It is not a published artifact.
+
+### Files verified free of host-specific data
+
+`interop.cs`, `json-strict-parser.ps1`, `launcher.ps1`, `SHA256SUMS`, `tests/fake-interop.cs`, `tests/fault-child-source.ps1`, `tests/integration-suite.ps1`, `tests/protocol-suite.ps1`, `tests/token-preflight-suite.ps1`, `manifest.json`, `manifest.sha256`. The package digest embedded in `launcher.ps1` is a build digest, not host data, but it must be rebuilt after source changes.
+
+## 2. Privacy separation design
 
 ### Principle
 
-Host-specific identity, SIDs, file path, and inventory hashes must come from a private local configuration outside the public repository. Public production source must contain no real host identifiers. Missing or malformed private configuration must fail closed. Authentication and caller preflight must not be weakened.
+Host-specific identity, SIDs, file path, and inventory fingerprints must come from private local configuration outside the public repository. Public production source must contain no real host identifiers. Missing or malformed private configuration must fail closed. Authentication and caller preflight must not be weakened.
 
 ### Private configuration
 
-- Location: Outside the repository. Suggested: an environment variable P36_PRIVATE_CONFIG pointing to a JSON file, or a well-known path such as %LOCALAPPDATA%\socopilot\p36-private-config.json. The exact path mechanism is an implementation decision.
-- Format: JSON with these fields:
-[REDACTED LINE: host identity]
-  - identitySid (string) — expected user SID
-  - codexSids (array of strings) — expected Codex capability SIDs
-  - capabilityInventoryPath (string) — path to the capability inventory file
-  - expectedCapRawHash (string) — expected raw SHA-256 of the inventory file
-  - expectedCapSortedHash (string) — expected sorted-unique SID SHA-256
-- Must not be placed in Git, the launcher payload, or public evidence.
-- Must not be committed, staged, or published.
+- Location: outside the repository. One mechanism must be chosen and used by both production and tests, for example an environment variable that points to a JSON file, or a well-known path under the local application data directory.
+- Fields: expected identity name, expected user SID, expected capability SIDs, capability inventory path, expected raw fingerprint, expected sorted fingerprint.
+- The file must not be placed in Git, in the launcher payload, or in published evidence. It must not be committed, staged, or published.
 
 ### Fail-closed rules
 
 | Condition | Behavior |
 |---|---|
-| Private config file missing | Test-CallerPreflight returns Ok = false, reason private_config_missing |
-| Private config malformed JSON | Test-CallerPreflight returns Ok = false, reason private_config_invalid |
-| Required field missing or empty | Test-CallerPreflight returns Ok = false, reason private_config_incomplete |
-| Capability inventory path missing | Get-CapabilitySidInventory returns null |
-| Expected hashes missing | Get-CapabilitySidInventory returns null |
-| Config path points to non-existent file | Get-CapabilitySidInventory returns null (already handled by Test-Path) |
+| Private config file missing | Preflight fails; reason code indicates missing configuration |
+| Private config malformed JSON | Preflight fails; reason code indicates invalid configuration |
+| Required field missing or empty | Preflight fails; reason code indicates incomplete configuration |
+| Inventory path missing | Inventory loader returns null |
+| Expected fingerprints missing | Inventory loader returns null |
+| Configured path points to a non-existent file | Inventory loader returns null (already handled by the existence check) |
 
-### Public production source changes
+### Configuration integrity and access control
 
-1. child-source.ps1 and parent-source.ps1 — Test-CallerPreflight:
-   - Replace the two hardcoded comparisons with reads from the private config.
-   - Add a config-loading step at the start of Test-CallerPreflight that reads and validates the private config. If missing or malformed, return fail-closed.
-   - The codexSids / CODEX_SIDS arrays must be populated from the private config (or derived from the authenticated inventory) instead of hardcoded.
+- Integrity: the configuration is a trust anchor. Its expected fingerprints bind the loader to one specific inventory file. If an attacker can edit the configuration, the bindings no longer hold, so configuration write access must be at least as restricted as the values it protects.
+- Access control: the file must be readable only by the account that runs the tool, enforced with operating-system ACLs. The parent directory must not be world-readable or world-writable.
+- Git hygiene: the configured location must be outside the repository tree, or excluded explicitly, so that no default path can capture it.
+- Fail-closed precedence: a configuration that is missing, unreadable, or invalid must never fall back to a built-in default value. There must be no default.
+- Change tracking: because the configuration is not version controlled, changes need an audit trail outside Git, for example a signed local record that names who changed which field and when.
 
-2. shared-capability-parser.ps1 — Get-CapabilitySidInventory:
-   - Remove the default value from the Path parameter. Require the caller to pass it.
-   - Remove the hardcoded EXPECTED_CAP_RAW_HASH and EXPECTED_CAP_SORTED_HASH constants.
-   - Accept the expected hashes as parameters (or read them from the private config passed in by the caller).
-   - Fail closed (return null) if any expected hash is missing or empty.
+### Public production source changes
 
-3. child-source.ps1 — capSidPath:
-   - Replace the hardcoded path with a read from the private config.
-   - If the config does not provide a path, fail closed.
+1. `child-source.ps1` and `parent-source.ps1` — caller preflight: replace the two hardcoded comparisons with reads from private configuration. Add a load-and-validate step at the start of preflight and return fail-closed on any error. Populate the capability SID arrays from configuration or from the authenticated inventory instead of hardcoding them.
+2. `shared-capability-parser.ps1` — inventory loader: remove the default value from the path parameter; require the caller to pass it. Remove the hardcoded expected fingerprints. Accept them as parameters or read them from the configuration object passed by the caller. Fail closed when they are missing.
+3. `child-source.ps1` — inventory path argument: replace the hardcoded path with a configuration read and fail closed when absent.
 
 ### Public test changes
 
-1. synth-lib.ps1 — New-SyntheticComponentSet:
-[REDACTED LINE: host identity]
-   - The replacement targets change from hardcoded literals to config-loading code patterns.
+1. `synth-lib.ps1`: the synthetic transform currently replaces real literals with synthetic values. After remediation the production source holds no such literals, so the transform must target the configuration-loading pattern instead, or inject synthetic configuration values. This is the largest test redesign.
+2. `tests/token-preflight-suite.ps1`: preflight failure tests must use synthetic configuration values. Use synthetic identities only, for example a reserved test domain and a reserved test SID range.
+3. `tests/integration-suite.ps1`: the inventory preflight test must use the config-based path and fingerprints.
 
-2. tests/token-preflight-suite.ps1:
-   - Tests that verify preflight failure (wrong user, wrong SID) must be updated to use the synthetic config values. The synthetic identity name and SID must be configured in the test's private config.
+### Parent/child consistency
 
-3. tests/integration-suite.ps1:
-   - The inventory preflight test (cap_sid_inventory_invalid) must be updated to work with the new config-based path and hash loading.
+- Both sides must resolve configuration through the same mechanism and the same field names. Divergent resolution would let one side pass while the other fails.
+- The capability SID set must be identical on both sides. If the parent derives SIDs from the inventory and the child does not, the two can disagree. Either both derive, or both read the same configured array.
+- Reason codes for configuration failures must match on both sides so tests and operators see one vocabulary.
 
 ## 3. File-by-file implementation plan
 
@@ -132,126 +142,117 @@ Host-specific identity, SIDs, file path, and inventory hashes must come from a p
 
 | File | Change summary | Interfaces affected |
 |---|---|---|
-| child-source.ps1 | Test-CallerPreflight: load private config; compare identity name/SID from config; populate codexSids from config. capSidPath: read from config. | Parent/Child interface unchanged (config is local). Launcher interface unchanged. |
-| parent-source.ps1 | Test-CallerPreflight: same as child. CODEX_SIDS: populate from config. | Same as above. |
-| shared-capability-parser.ps1 | Remove default Path. Remove hardcoded hash constants. Accept expected hashes as parameters or from a config object passed by caller. | Caller (child) must pass path and hashes. |
+| `child-source.ps1` | Preflight loads private config; compares identity and SID from config; populates capability SIDs from config. Inventory path read from config. | Parent/child interface unchanged. Launcher interface unchanged. |
+| `parent-source.ps1` | Same preflight change. Capability SID array from config. | Same. |
+| `shared-capability-parser.ps1` | Remove default path. Remove hardcoded fingerprints. Accept expected fingerprints as parameters. | Caller must pass path and fingerprints. |
 
 ### Test files
 
 | File | Change summary | Notes |
 |---|---|---|
-| synth-lib.ps1 | Redesign New-SyntheticComponentSet replacement targets to match new config-loading patterns. Add synthetic private config generation. | Major rework of replacement logic. |
-| tests/token-preflight-suite.ps1 | Update preflight tests to use synthetic config values. | Must configure synthetic identity in test setup. |
-| tests/integration-suite.ps1 | Update inventory preflight test for config-based path/hashes. | Minor update. |
-| tests/fake-interop.cs | No changes needed. | Synthetic SIDs already used. |
-| tests/fault-child-source.ps1 | No changes needed. | Synthetic SIDs already used. |
-| tests/protocol-suite.ps1 | No changes needed. | No host data. |
+| `tests/synth-lib.ps1` | Redesign replacement targets for the new configuration pattern; generate synthetic configuration per run. | Major rework. |
+| `tests/token-preflight-suite.ps1` | Use synthetic configuration values. | Synthetic identities only. |
+| `tests/integration-suite.ps1` | Use config-based path and fingerprints. | Minor update. |
+| `tests/fake-interop.cs` | No change. | Synthetic SIDs only. |
+| `tests/fault-child-source.ps1` | No change. | Synthetic SIDs only. |
+| `tests/protocol-suite.ps1` | No change. | No host data. |
 
-### Evidence / package files
+### Package files
 
 | File | Change summary |
 |---|---|
-| launcher.ps1 | Rebuild from updated production sources. New package hash and embedded digest. |
-| SHA256SUMS | Regenerate with new file hashes (launcher.ps1 changed; others unchanged). |
-| manifest.json | No change (immutable). |
-| manifest.sha256 | No change. |
+| `launcher.ps1` | Rebuild from updated production sources. New package bytes and new embedded digest. |
+| `SHA256SUMS` | Regenerate after the rebuild. |
+| `manifest.json` | No change (immutable input). |
+| `manifest.sha256` | No change. |
 
-### Files not in the 13-file list but affected
+### Files outside the publish list but affected
 
 | File | Change summary |
 |---|---|
-| build.ps1 | No source change needed; used to rebuild launcher. |
-| tests/validate.ps1 | Not in publish list; B2 transform count assertion still needs fixing separately. |
-
-## 4. Affected package hashes, launcher rebuild, and checksum changes
+| `build.ps1` | No source change; used for the rebuild. |
+| `tests/validate.ps1` | Not in the publish list; the transform count assertion still needs a separate fix. |
 
-### After implementation
+## 4. Package fingerprints, launcher rebuild, and checksums
 
-| Artifact | Expected change |
+| Artifact | Expected change after implementation |
 |---|---|
-| child-source.ps1 SHA-256 | Changes (source modified) |
-| parent-source.ps1 SHA-256 | Changes (source modified) |
-| shared-capability-parser.ps1 SHA-256 | Changes (source modified) |
-| interop.cs SHA-256 | No change |
-| manifest.json SHA-256 | No change (immutable) |
-| launcher.ps1 SHA-256 | Changes (rebuilt from modified sources) |
-| Embedded package digest | Changes (new package bytes) |
-| SHA256SUMS SHA-256 | Changes (launcher.ps1 entry updated) |
-| manifest.sha256 SHA-256 | No change |
+| `child-source.ps1` fingerprint | Changes |
+| `parent-source.ps1` fingerprint | Changes |
+| `shared-capability-parser.ps1` fingerprint | Changes |
+| `interop.cs` fingerprint | No change |
+| `manifest.json` fingerprint | No change |
+| `launcher.ps1` fingerprint | Changes |
+| Embedded package digest | Changes |
+| `SHA256SUMS` fingerprint | Changes |
+| `manifest.sha256` fingerprint | No change |
 
 ### Launcher rebuild steps
 
-1. Run build.ps1 -OutputFile launcher.ps1 under Windows PowerShell 5.1 with the 6 build inputs.
-2. New package will have 5 components (same set) but different bytes.
-3. New embedded digest and new launcher SHA-256.
-4. Independent verification must confirm: parse OK, hash match, exact component order/bytes, no trailing bytes.
-5. Regenerate SHA256SUMS: 21 entries, same paths and order, LF, no BOM.
-6. Run sha256sum -c SHA256SUMS — all 21 OK.
-7. Verify manifest.json and manifest.sha256 unchanged.
+1. Run the build script under Windows PowerShell 5.1 with the same six build inputs.
+2. The package keeps the same component set and order but has different bytes.
+3. Record the new embedded digest and the new launcher fingerprint.
+4. Independent verification must confirm: parse OK, fingerprint match, exact component order and bytes, no trailing bytes.
+5. Regenerate `SHA256SUMS` with the same 21 entries, same paths and order, LF endings, no BOM.
+6. Run the checksum verification over all 21 entries; every entry must pass.
+7. Confirm `manifest.json` and `manifest.sha256` are unchanged.
 
 ### Regression tests needed
 
 | Test area | What to verify |
 |---|---|
-| Private config missing | Preflight fails closed with private_config_missing |
-| Private config malformed | Preflight fails closed with private_config_invalid |
-| Private config incomplete | Preflight fails closed with private_config_incomplete |
-| Capability inventory path missing | Get-CapabilitySidInventory returns null |
-| Expected hashes missing | Get-CapabilitySidInventory returns null |
-| Correct private config | Preflight passes; inventory loads; hashes match |
-| Synthetic test suite | All synthetic transforms still pass with new source patterns |
-| Launcher integrity | New package hash matches; all 5 components byte-identical to source; no trailing bytes |
-| Checksum inventory | All 21 entries pass after regeneration |
+| Private config missing | Preflight fails closed with the missing-config reason |
+| Private config malformed | Preflight fails closed with the invalid-config reason |
+| Private config incomplete | Preflight fails closed with the incomplete-config reason |
+| Inventory path missing | Loader returns null |
+| Expected fingerprints missing | Loader returns null |
+| Correct private config | Preflight passes; inventory loads; fingerprints match |
+| Synthetic suite | All synthetic transforms pass with the new source patterns |
+| Launcher integrity | Package fingerprint matches; all components byte-identical to source; no trailing bytes |
+| Checksum inventory | All 21 entries pass |
 
 ## 5. Architectural risks
 
-1. Config indirection complexity: Moving from hardcoded values to config reads adds a new failure mode. The config-loading code must be simple and fail-closed. Any bug in config loading could either break all runs or silently bypass checks.
-
-2. Test framework redesign: The current synth-lib.ps1 uses exact-count string replacement to transform production source into synthetic test source. After remediation, production source will use config-loading patterns instead of hardcoded literals. The replacement targets change fundamentally. This is the largest implementation risk.
-
-3. Config file discovery: The mechanism for finding the private config (environment variable vs. well-known path) must be documented and consistent between production and test code. If tests and production use different discovery mechanisms, tests will not reflect production behavior.
-
-4. Fail-closed vs. operational usability: The tool will refuse to run without a properly configured private file. This is correct for security, but means first-time setup requires creating the config file manually. Clear documentation is needed.
-
-5. Config file security: The config contains host-identifying information (SIDs, paths, hashes). While not secrets in the cryptographic sense, it must be protected by OS-level ACLs and must never be committed to Git. A .gitignore entry or a config location outside the repo tree is essential.
-
-6. Codex SID derivation: Currently Codex SIDs are hardcoded in both parent and child. Two options: (a) read from private config, or (b) derive from the authenticated capability inventory. Option (b) is better because it links the SID set to the authenticated inventory, but it requires the inventory to be loaded before preflight in the child (which already happens). However, the parent does not load the inventory before preflight. This asymmetry must be resolved.
-
-7. Package size and launcher rebuild: Changing three production source files will change the package bytes and require a full launcher rebuild. The build must run on Windows PowerShell 5.1 with the exact same inputs. This is a manual process that cannot be automated in this Linux environment.
-
-8. Synthetic test identity consistency: The synthetic test framework must generate a consistent private config for each test run. If the config is generated dynamically, the hashes and SIDs must be computed at generation time and injected consistently into both the synthetic production source and the test assertions.
-
-9. Backward compatibility with existing tests: Tests like token-preflight-suite.ps1 and integration-suite.ps1 reference specific SIDs and reason codes. These must be updated to match the new config-based behavior. Any test that asserts on hardcoded preflight reason strings may need updates if reason strings change.
-
-10. No weakening of authentication: The config-based approach must preserve the same security properties: identity name check, SID check, elevation check, integrity level check, privilege check, group membership check. The only change is where the expected values come from (config instead of source code). The checks themselves must remain equally strict.
+1. Config indirection complexity: configuration reads add a failure mode. The loader must stay simple and fail closed. A bug can either block all runs or bypass checks.
+2. Test framework redesign: the synthetic transform depends on literal replacement. After remediation the targets change fundamentally. This is the largest implementation risk.
+3. Config discovery: production and tests must use one mechanism. Divergence makes tests unfaithful to production.
+4. Fail-closed versus usability: the tool will refuse to run without correct configuration. First-time setup must be documented.
+5. Config sensitivity: the configuration holds host-identifying data. It is not secret in the cryptographic sense, but it must still have ACL protection and must never enter Git.
+6. Capability SID derivation: reading from configuration is simpler; deriving from the authenticated inventory is stronger but requires the inventory before preflight on both sides. The asymmetry between parent and child must be resolved.
+7. Package rebuild: three production files change, so the package bytes change. The build must run on Windows PowerShell 5.1 with identical inputs, which cannot be done in this Linux environment.
+8. Synthetic identity consistency: generated configuration must produce SIDs and fingerprints computed at generation time and injected into both the synthetic source and the test assertions.
+9. Backward compatibility: tests that assert specific SIDs or reason strings need updates. Reason codes should be stable.
+10. No weakening of authentication: identity, SID, elevation, integrity level, privilege, and group checks must stay as strict as today. Only the source of expected values changes.
 
 ## 6. Summary of affected files
 
 ### Must change (privacy remediation)
-- child-source.ps1 (production)
-- parent-source.ps1 (production)
-- shared-capability-parser.ps1 (production)
-- synth-lib.ps1 (test infrastructure)
+- `child-source.ps1`
+- `parent-source.ps1`
+- `shared-capability-parser.ps1`
+- `tests/synth-lib.ps1`
 
 ### Must update (test assertions)
-- tests/token-preflight-suite.ps1
-- tests/integration-suite.ps1
+- `tests/token-preflight-suite.ps1`
+- `tests/integration-suite.ps1`
 
 ### Must rebuild (package integrity)
-- launcher.ps1 (rebuilt from updated sources)
-- SHA256SUMS (regenerated)
+- `launcher.ps1`
+- `SHA256SUMS`
 
 ### No change needed
-- interop.cs
-- json-strict-parser.ps1
-- tests/fake-interop.cs
-- tests/fault-child-source.ps1
-- tests/protocol-suite.ps1
-- manifest.json
-- manifest.sha256
-
-### Not in the 13-file publish list but relevant
-- build.ps1 (used for rebuild, no source change)
-- tests/validate.ps1 (B2 transform count assertion, separate issue)
-
-This report is strictly read-only. No files were edited, no builds were run, no tests were executed, and no Git operations were performed.
+- `interop.cs`
+- `json-strict-parser.ps1`
+- `tests/fake-interop.cs`
+- `tests/fault-child-source.ps1`
+- `tests/protocol-suite.ps1`
+- `manifest.json`
+- `manifest.sha256`
+
+### Outside the publish list but relevant
+- `build.ps1`
+- `tests/validate.ps1`
+
+## 7. Scope limits of this document
+
+This revision is documentation redaction only. It removes actual and reconstructible host-specific values from this document. It does not change source code, does not remove values from source files, and does not remove values from Git history. An earlier version of this document is still reachable in Git history.
````
