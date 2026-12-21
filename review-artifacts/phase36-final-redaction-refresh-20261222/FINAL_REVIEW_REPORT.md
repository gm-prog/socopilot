# SOCoPilot Phase 3.6 — Refreshed Redaction Review Report

- Review branch: `review/phase36-final-redaction-refresh-20261222`
- Base commit of this bundle: `708a03d889e7ce6da3e520344aca235ac9e12ab6`
- Report date: 2026-12-22
- Status of the four documentation-redaction worktrees: **uncommitted, unstaged, unpublished**
- Status of this bundle: review-only publication. It contains no source code, no environment file and no terminal log.

All sensitive values in this report and in the four diff artifacts are replaced with category markers. No account name, security identifier (SID), host path, machine identifier or inventory fingerprint is reproduced, wholly or in part.

---

## 1. Verified branch and HEAD pins (A–D)

| Worktree | Branch | Expected HEAD | Verified HEAD | Match | Staged | Untracked |
|---|---|---|---|---|---|---|
| A — Audit | `review/phase36-doc-redaction-20261221` | `b0b7c737839d77b20cb06b37d1841a8ddbba615e` | `b0b7c737839d77b20cb06b37d1841a8ddbba615e` | yes | 0 | 0 |
| B — Handoff | `review/phase36-handoff-redaction-20261221` | `3f96f4a68e4feff4790743ae42203a65fe40156c` | `3f96f4a68e4feff4790743ae42203a65fe40156c` | yes | 0 | 0 |
| C — Build v1 | `review/phase36-build-v1-redaction-20261221` | `bad505144aaf277247c53b9923597470bc5ee071` | `bad505144aaf277247c53b9923597470bc5ee071` | yes | 0 | 0 |
| D — Build v1 Fix | `review/phase36-build-v1-fix-redaction-20261221` | `32e55a2b34341fd59f199f0b929fd6c094e0f808` | `32e55a2b34341fd59f199f0b929fd6c094e0f808` | yes | 0 | 0 |

Modified-file counts match the expected counts: A 6, B 4, C 3, D 3. Nothing was staged, unstaged, restored, stashed or rewritten in this phase, except the single authorized edit in section 2.

The original Phase 3.6 worktree was not touched. Its HEAD is still `32e55a2b34341fd59f199f0b929fd6c094e0f808` and it still holds its 17 pre-existing dirty entries.

## 2. Exact modified-file lists

**A — 6 files**
- `README.md`
- `docker/docker-compose.yml`
- `review-artifacts/phase36-build-v1/REVIEW.md`
- `review-artifacts/phase36-recovery-audit-20261221/CORRECTIVE_PRIVACY_EXPOSURE_AUDIT.md`
- `review-artifacts/phase36-recovery-audit-20261221/PRIVACY_EXPOSURE_AUDIT.md`
- `review-artifacts/phase36-recovery-audit-20261221/PRIVACY_REMEDIATION_PLAN.md`

**B — 4 files**
- `README.md`
- `docker/docker-compose.yml`
- `review-artifacts/phase36-build-v1/REVIEW.md`
- `review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt`

**C — 3 files**
- `README.md`
- `docker/docker-compose.yml`
- `review-artifacts/phase36-build-v1/REVIEW.md`

**D — 3 files**
- `README.md`
- `docker/docker-compose.yml`
- `review-artifacts/phase36-build-v1/REVIEW.md`

`README.md` and `docker/docker-compose.yml` are byte-identical in all four worktrees after this phase (Compose md5 `59319e9a38bb9e54b85e5e9cbbddccb5`, README md5 `5490a9d6f62a2c61fda5e8475c344476`).

## 3. Worktree B — SID classification and result

Target: `review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt`.

| Classification | Distinct values | Occurrences | Action |
|---|---|---|---|
| Real host-derived user or capability SID (Windows local-account form) | 14 | 337 | all redacted |
| Demonstrably synthetic SID | 0 | 0 | none to retain |
| Generic well-known SID (system account, local-account group, local administrators group, and two integrity levels) | 5 | 27 | retained |
| Unknown or unverified SID after this phase | 0 | 0 | none |
| **Total SID-shaped occurrences before this phase** | **19** | **364** | |

Evidence for the classification:

- The 14 account SIDs share three host triples: one dominant triple (326 occurrences) and two minor triples (6 and 5 occurrences). All three triples are Windows local-account triples, that is, they are derived from the real machine. The minor triples are not synthetic test values: they sit in production identity check code and test token data inside the same capture, and their RIDs continue a real sequence. The rule "do not assume an SID is synthetic because it is in a test section" therefore applied and all 337 were redacted.
- The redaction replaced each account SID with `[REDACTED: account SID]` on 37 affected lines.
- The 27 retained occurrences are genuinely well-known constants (system account, local-account group, administrators group, integrity levels). They are identical on every Windows host and identify nobody.

Note on the earlier figure: the earlier scan reported 336 full-SID occurrences. A rescan of the same pre-edit working tree with a slightly wider pattern found 337 account SIDs. The difference is one occurrence at a pattern boundary, not a new value. The earlier scan also did not count the 27 well-known occurrences, which is why the total is 364 here.

After this phase the file contains no account SID, no SID prefix triple, no RID sequence and no host identity value.

## 4. Worktree B — UNC path findings and result

| Finding | Count | Action |
|---|---|---|
| Lines containing `wsl.localhost` before this phase | 31 | inspected |
| Account component in a UNC path (real account name) | 0 | none present |
| Host-specific UNC path after this phase | 0 | none remaining |
| Generic WSL alias path retained (`\\wsl.localhost\<generic distro>\home\<username>\...`) | 17 occurrences | retained |
| Redacted path lines inside the diff rendering | 1 | replaced with markers |

Result:

- Every UNC path in the file already used a generic distro name and the `<username>` placeholder for the account component. No account or machine identifier could be reconstructed from them, so the generic pattern was kept as technical evidence that the Windows-side launcher addressed the Linux paths through the WSL UNC form.
- Lines that contained a real Windows profile path in the removed (base) content are replaced in the diff artifact with `[REDACTED LINE: host-specific UNC path]` or `[REDACTED LINE: host-specific user profile path]` markers.
- Windows system paths such as the PowerShell executable location were kept. They are identical on every Windows installation.
- The file is now explicitly labelled at the top as a **redacted historical capture**, with a one-sentence statement of what is replaced. The transcript structure, command output, test results and record counts are unchanged.

## 5. Portable Compose configuration and validation (A–D)

Configuration in all four worktrees:

- The Ollama volume source is the required-variable form `${OLLAMA_DATA_DIR:?Set OLLAMA_DATA_DIR in your local .env file}`.
- The container destination is unchanged: `/root/.ollama`.
- The real data directory exists only in each local, Git-ignored `.env`. `git check-ignore` confirms the ignore rule in all four worktrees, and no `.env` appears in `git status`.
- `.gitignore` and `.env.example` are unchanged in all four worktrees.
- Exactly one line of `docker/docker-compose.yml` differs from the committed base. Service names, ports, environment, restart policy, dependencies and all other volumes are unchanged. The stack still has 10 services.

Non-mutating validation command (used for each worktree, resolved values not printed):

```
docker compose --project-directory <worktree> --env-file <worktree>/.env \
  -f <worktree>/docker/docker-compose.yml config --quiet
```

| Worktree | `config --quiet` | Resolved Ollama source | Source is absolute and an existing directory | Destination | Services |
|---|---|---|---|---|---|
| A | pass (exit 0) | bind | yes | `/root/.ollama` | 10 |
| B | pass (exit 0) | bind | yes | `/root/.ollama` | 10 |
| C | pass (exit 0) | bind | yes | `/root/.ollama` | 10 |
| D | pass (exit 0) | bind | yes | `/root/.ollama` | 10 |

Failure-mode validation, run in all four worktrees with the variable unset and again with the variable set to an empty value:

```
error while interpolating services.ollama.volumes.[]: required variable
OLLAMA_DATA_DIR is missing a value: Set OLLAMA_DATA_DIR in your local .env file
```

The command fails clearly in both cases. No container, image, build, pull, model operation or migration was started. No `docker/.env` was created.

## 6. Sensitive-value scan results across all changed documents

Scans applied to all 16 changed files: exact match, case-insensitive match, normalized match, partial match and pattern match for account names, domain-qualified identities, SIDs, Windows/Linux/WSL/UNC host paths and inventory fingerprints.

| Worktree | Changed files | Host identity hits | Account SID hits | Host path hits | Inventory fingerprint hits |
|---|---|---|---|---|---|
| A | 6 | 0 | 0 | 0 | 0 |
| B | 4 | 0 | 0 | 0 | 0 |
| C | 3 | 0 | 0 | 0 | 0 |
| D | 3 | 0 | 0 | 0 | 0 |

Remaining matches after the scan are all safe by construction and were reviewed line by line:

- Generic README example `/mnt/c/Users/<your-user>/path/to/ollama-data`.
- Generic `<username>` placeholder in the README example path.
- Well-known Windows group and integrity SIDs (system account, local-account group, local administrators group, medium and high integrity levels).
- Generic WSL alias path with `<username>`.

`REVIEW.md` fingerprint matrix, reconfirmed against each committed base:

- A: both sensitive fingerprints absent; placeholders retained.
- B: both sensitive fingerprints absent; placeholders retained.
- C: both absent; the base of C never contained them, so no placeholders were added.
- D: both sensitive fingerprints absent; placeholders retained.

The committed base of the four branches still contains the real host profile name, real host SIDs and real host paths. That is the exposure these branches repair. It remains visible on the published remote branches until a publication is authorized.

## 7. Legitimate digest preservation

- The two inventory fingerprints (raw capability inventory file, sorted SID set) are replaced with `[REDACTED: inventory fingerprint]` in A, B and D, and are absent from C. They are not reproduced in this bundle.
- Ordinary file and package digests are retained where they are present in the base and unchanged: 4 manifest digests in C's `REVIEW.md`, 119 ordinary file digests in B's handoff capture. A scan confirms the two inventory fingerprints are not among them.
- The parent-payload digest is treated as an ordinary digest. It is not an inventory fingerprint and stays as it is in the base.
- No digest is reproduced in this report.

## 8. Sanitized diff-review conclusions (every changed file)

The four diff artifacts are review renderings, not applicable patches. Every added, removed and context line that contained host-specific data is replaced by a whole-line marker. Line counts per artifact:

| Worktree | Artifact | Redacted lines | Files represented |
|---|---|---|---|
| A | `WORKTREE_A_SANITIZED_DIFF.md` | 19 | 6 |
| B | `WORKTREE_B_SANITIZED_DIFF.md` | 102 | 4 |
| C | `WORKTREE_C_SANITIZED_DIFF.md` | 11 | 3 |
| D | `WORKTREE_D_SANITIZED_DIFF.md` | 4 | 3 |

Per file:

- `README.md` (A–D): removes the real host profile name from the `cd` example and uses the `<username>` placeholder; adds the "Ollama data directory" section with generic examples, the WSL-mounted note, the clear-failure note, the unchanged `/root/.ollama` destination, the "never commit the local `.env`" rule and the explicit Compose command. One removed line is redacted in each artifact (host identity). No unrelated change.
- `docker/docker-compose.yml` (A–D): one removed line (host-specific path) and one added line (required-variable interpolation). Destination unchanged. No unrelated change.
- `review-artifacts/phase36-build-v1/REVIEW.md` (A, B, D): two removed fingerprint lines, two added placeholder lines. In A, B and D the two inventory fingerprints are gone and the placeholders stay. In C the same file replaces eight real user-profile paths in the file table with `<username>` and keeps the four ordinary manifest digests; the base of C had no fingerprint lines.
- `CORRECTIVE_PRIVACY_EXPOSURE_AUDIT.md` (A): rewritten as a category-based audit. Real SIDs, identities and paths are replaced by category placeholders; 36 placeholder markers; no raw value remains; technical findings retained.
- `PRIVACY_EXPOSURE_AUDIT.md` (A): same treatment, 21 placeholder markers, one redacted removed line (host identity); no raw value remains.
- `PRIVACY_REMEDIATION_PLAN.md` (A): rewritten as a redacted revision with a placeholder key. The removed inventory tables that listed real values are replaced with location tables. 13 removed/replaced lines are redacted in the artifact; 4 placeholder markers remain in the current file. The document states that earlier published versions still exist in Git history.
- `phase36-readonly-handoff-verbatim.txt` (B): 337 account SIDs replaced, 1 host-specific path line redacted in the artifact, header now states the redacted-capture status, transcript body otherwise unchanged. The two inventory fingerprints are absent.

No file shows an unrelated change, and no file loses a technical result that the base recorded, except the values themselves.

## 9. Remaining source-code and historical exposure

Still exposed, unchanged by this phase and out of its authorized scope:

1. **Tracked source and test files on all four branches.** Four tracked files still contain host identity: `review-artifacts/phase36-build-v1/child-source.ps1`, `parent-source.ps1`, `shared-capability-parser.ps1`, `test_summary.py` — 15 lines in total across the four files. The documentation redaction does not touch them. Publishing any of the four branches without a source redaction still exposes a real account name, one or more real SIDs and real profile paths in those files.
2. **Git history.** The real values exist in earlier commits of the published review branches `review/phase36-recovery-audit-20261221`, `review/phase36-handoff-artifact`, `review/phase36-build-v1` and `review/phase36-build-v1-fix`. A new commit removes them from the branch tip only. History rewriting is out of scope and is not proposed here.
3. **Unrelated untracked artefacts in the original Phase 3.6 worktree.** They were not opened, copied or modified.

## 10. Publication plans and readiness decisions

The four corrected publication plans use the existing remote destination branches. Every one is a normal fast-forward from the current remote tip. Each plan stages only the files listed in section 2, commits with a docs/security message, verifies the parent equals the current remote tip and verifies the remote tip again immediately before the push.

| Worktree | Remote destination branch | Current remote tip | Files | Parent check | Push type |
|---|---|---|---|---|---|
| A | `review/phase36-recovery-audit-20261221` | `b0b7c737839d77b20cb06b37d1841a8ddbba615e` | 6 | parent must equal remote tip | fast-forward |
| B | `review/phase36-handoff-artifact` | `3f96f4a68e4feff4790743ae42203a65fe40156c` | 4 | parent must equal remote tip | fast-forward |
| C | `review/phase36-build-v1` | `bad505144aaf277247c53b9923597470bc5ee071` | 3 | parent must equal remote tip | fast-forward |
| D | `review/phase36-build-v1-fix` | `32e55a2b34341fd59f199f0b929fd6c094e0f808` | 3 | parent must equal remote tip | fast-forward |

Readiness decisions, split by question:

| Worktree | Documentation redaction | Branch publication |
|---|---|---|
| A | READY — 6 files clean, Compose valid, placeholders in place | **BLOCKED** — 15 lines of host identity remain in four tracked source/test files; history also retains values |
| B | READY — 4 files clean, 337 account SIDs and all host-specific paths removed, Compose valid | **BLOCKED** — same source/test exposure |
| C | READY — 3 files clean, Compose valid | **BLOCKED** — same source/test exposure |
| D | READY — 3 files clean, Compose valid | **BLOCKED** — same source/test exposure |

No branch is claimed ready for publication. A source-code redaction phase and a decision on history are needed first.

## 11. Bundle contents

This bundle contains exactly five files:

1. `FINAL_REVIEW_REPORT.md`
2. `WORKTREE_A_SANITIZED_DIFF.md`
3. `WORKTREE_B_SANITIZED_DIFF.md`
4. `WORKTREE_C_SANITIZED_DIFF.md`
5. `WORKTREE_D_SANITIZED_DIFF.md`

It contains no raw diff, no environment file, no terminal log and no local worktree path.

## 12. What this bundle does not prove

- It does not prove that the four documentation branches are safe to publish, for the reason in section 9.
- It does not remove values from Git history.
- It records Compose configuration validation only. No stack was started, built, pulled or migrated.
- It was not reviewed by a second person.

Stop point: local validation and this review bundle only. No documentation-redaction branch was committed or pushed. Independent review and explicit authorization are required before any further publication.
