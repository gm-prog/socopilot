# Source Exposure and Count Reconciliation

## Gate 1 — Read-only investigation and architecture design

This document records the source-exposure inventory and the Worktree B SID/UNC
count reconciliation. It contains no real host-specific values, partial values,
hashes, SIDs, paths, or reconstructible fragments. All sensitive values are
represented by category placeholders only.

---

## 1. Verified source branch SHAs

All four required remote refs were fetched and verified before inspection. No
ref had moved.

| Branch | Expected HEAD | Verified HEAD | Status |
|---|---|---|---|
| `review/phase36-build-v1` | `bad505144aaf277247c53b9923597470bc5ee071` | `bad505144aaf277247c53b9923597470bc5ee071` | match |
| `review/phase36-build-v1-fix` | `32e55a2b34341fd59f199f0b929fd6c094e0f808` | `32e55a2b34341fd59f199f0b929fd6c094e0f808` | match |
| `review/phase36-handoff-artifact` | `3f96f4a68e4feff4790743ace42203a65fe40156c` | `3f96f4a68e4feff4790743ae42203a65fe40156c` | match |
| `review/phase36-recovery-audit-20261221` | `b0b7c737839d77b20cb06b37d1841a8ddbba615e` | `b0b7c737839d77b20cb06b37d1841a8ddbba615e` | match |

Latest sanitized review bundle (context only):
- Branch: `review/phase36-final-redaction-refresh-20261222`
- Commit: `444ef947c7cbc236aab5c78a63fefad10fa4a571` (base for this design)

`tests/synth-lib.ps1` was verified absent from all four remote trees. It exists
only in the original Phase 3.6 worktree (`socopilot-phase36-fix-worktree`) and
is a test-only helper with no host-specific values.

---

## 2. Four-branch source exposure matrix

Inspected files (tracked on all four branches):
- `review-artifacts/phase36-build-v1/child-source.ps1`
- `review-artifacts/phase36-build-v1/parent-source.ps1`
- `review-artifacts/phase36-build-v1/shared-capability-parser.ps1`
- `review-artifacts/phase36-build-v1/test_summary.py`

File identity across branches (MD5):
- `child-source.ps1`: build-v1 differs; fix/handoff/recovery-audit identical.
- `parent-source.ps1`: build-v1 differs; fix/handoff/recovery-audit identical.
- `shared-capability-parser.ps1`: build-v1 differs; fix/handoff/recovery-audit identical.
- `test_summary.py`: identical on all four branches.

Line counts:
- `child-source.ps1`: build-v1 557 lines; others 715 lines.
- `parent-source.ps1`: build-v1 585 lines; others 688 lines.
- `shared-capability-parser.ps1`: build-v1 63 lines; others 70 lines.
- `test_summary.py`: 125 lines on all branches.

### 2.1 child-source.ps1

Host-specific literals found (identical on fix/handoff/recovery-audit; build-v1
has the same literals at different line numbers):

| Branch | Line | Category | Role | Runtime required | Consumers |
|---|---|---|---|---|---|
| all four | 56 (fix:56, build-v1: varies) | Host-specific absolute path (capability inventory location) | Production logic | Yes | `Get-CapabilitySidInventory -Path` |
| all four | 82 | User/domain-qualified identity | Production logic (preflight) | Yes | `$identity.Name` comparison |
| all four | 83 | User SID | Production logic (preflight) | Yes | `$identity.User.Value` comparison |
| all four | 116 | Comment referencing integrity SID | Documentation (comment) | No | none |
| all four | 137 | Integrity SID (well-known High) | Production logic | Yes | integrity-level check |
| all four | 228, 229 | Well-known admin group SIDs | Production logic | Yes | group-membership check |
| all four | 297-299 | Capability SIDs (host-derived, 3 values) | Production logic | Yes | `$codexSids` comparison against token user/groups |

On build-v1 the same literals appear at lines 70, 103, 124, 195, 196, 247-249.
Categories present: 1 path, 1 user identity, 1 user SID, 3 capability SIDs,
1 integrity SID (well-known), 2 well-known admin group SIDs.

Exposure risk: `$preflightReason = "unexpected_user_$($identity.Name)"` and
`"unexpected_sid_$($identity.User.Value)"` echo the live identity/SID into the
JSONL preflight output on failure. This is a disclosure path.

### 2.2 parent-source.ps1

| Branch | Line | Category | Role | Runtime required | Consumers |
|---|---|---|---|---|---|
| all four (fix) | 41 | Technical digest (manifest canonical hash) | Production logic (integrity) | Yes | `Get-ManifestCanonicalHash` comparison |
| all four (fix) | 45-47 | Capability SIDs (host-derived, 3 values) | Production logic | Yes | `$CODEX_SIDS` array |
| all four (fix) | 169 | User/domain-qualified identity | Production logic (preflight) | Yes | `$identity.Name` comparison |
| all four (fix) | 169 | User SID | Production logic (preflight) | Yes | `$identity.User.Value` comparison |
| all four (fix) | 196 | Integrity SID (well-known High) | Production logic | Yes | integrity-level check |
| all four (fix) | 249, 250 | Well-known admin group SIDs | Production logic | Yes | group-membership check |
| build-v1 | 49-51 | Capability SIDs (host-derived, 3 values) | Production logic | Yes | `$CODEX_SIDS` |
| build-v1 | 178 | User identity + User SID | Production logic | Yes | preflight |
| build-v1 | 205 | Integrity SID | Production logic | Yes | integrity check |
| build-v1 | 255, 256 | Well-known admin group SIDs | Production logic | Yes | group check |

On build-v1 the manifest hash appears at line 41 as well (same value).

Exposure risk: `$result.Reason = "unexpected_user_$($identity.Name)"` and
`"unexpected_sid_$($identity.User.Value)"` echo live identity/SID into the
reason string, which is emitted in `P36_PARENT_PREFLIGHT|status=FAIL|reason=...`.
Also `integrity_$intSid` echoes the integrity SID.

### 2.3 shared-capability-parser.ps1

| Branch | Line | Category | Role | Runtime required | Consumers |
|---|---|---|---|---|---|
| all four (fix) | 6 | Inventory fingerprint (raw hash) | Production logic (integrity) | Yes | `Get-CapabilitySidInventory` raw-hash check |
| all four (fix) | 7 | Inventory fingerprint (sorted hash) | Production logic (integrity) | Yes | sorted-hash check |
| all four (fix) | 10 | Host-specific absolute path (default param) | Production logic | Yes (default) | `Get-CapabilitySidInventory -Path` |
| build-v1 | 6, 7 | Inventory fingerprints (same values) | Production logic | Yes | same |
| build-v1 | 10 | Host-specific absolute path (same value) | Production logic | Yes | same |

The parser also hard-codes structural counts (10 workspace_by_cwd, 129
writable_root_by_path, 141 unique SIDs) and the expected key set. These counts
are not host-specific identities but are inventory-derived constants.

### 2.4 test_summary.py

| Branch | Line | Category | Role | Runtime required | Consumers |
|---|---|---|---|---|---|
| all four | 4 | Host-specific absolute path (local worktree) | Test/diagnostic fixture | No | `buildDir` variable |

This is a local worktree path containing a host user name. It is a diagnostic
script, not production code, but it is tracked in the public repository and
exposes the host user name and local directory layout.

No SIDs, identity strings, or inventory fingerprints appear in this file.

### 2.5 Exposure summary by category

| Category | Files | Branches | Count of distinct values |
|---|---|---|---|
| User/domain-qualified identity | child, parent | all four | 1 |
| User SID | child, parent | all four | 1 |
| Capability SIDs (host-derived) | child, parent, shared-parser (indirect) | all four | 3 |
| Capability-inventory path (host-specific absolute) | child, shared-parser | all four | 1 |
| Raw inventory fingerprint | shared-parser | all four | 1 |
| Sorted inventory fingerprint | shared-parser | all four | 1 |
| Manifest canonical hash (technical digest) | parent | all four | 1 |
| Well-known SIDs (integrity High, admin groups) | child, parent | all four | 3 (not host-specific) |
| Host-specific absolute path (test_summary worktree) | test_summary.py | all four | 1 |

Important distinction: the manifest canonical hash (`EXPECTED_MANIFEST_HASH`) is
a technical digest protecting package integrity. It is not an inventory
fingerprint. The two capability hashes (`EXPECTED_CAP_RAW_HASH`,
`EXPECTED_CAP_SORTED_HASH`) are inventory fingerprints because they bind to the
host's capability SID set.

---

## 3. Worktree B SID/UNC count reconciliation

Worktree B is `/home/<username>/socopilot-phase36-handoff-redaction-worktree`
(branch `review/phase36-handoff-redaction-20261221`, HEAD
`3f96f4a68e4feff4790743ae42203a65fe40156c`). The file under redaction is
`review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt`
(the transcript).

### 3.1 SID counts by baseline

| Baseline | SID-shaped occurrences | Distinct SID values | Host-derived (account) occurrences | Host-derived distinct | Generic well-known occurrences | Generic distinct | Redacted markers present |
|---|---|---|---|---|---|---|---|
| 1. Original public transcript (origin handoff-artifact) | 374 | 23 | 347 (10 real-host + 337 synthetic-triple) | 18 | 27 | 5 | 0 |
| 2. Previous local redaction state (before latest pass) | 364 | 19 | 337 (synthetic-triple only) | 14 | 27 | 5 | 10 `[REDACTED: SID]` |
| 3. Latest local transcript (current worktree B) | 27 | 5 | 0 | 0 | 27 | 5 | 10 `[REDACTED: SID]` + 337 `[REDACTED: account SID]` |
| 4. Sanitized diff rendering (published bundle) | 347 markers shown | n/a (diff view) | 347 markers | n/a | 27 retained (context) | n/a | 10 + 337 + 4 host identity + 5 path + 10 inventory fingerprint |

Reconciliation notes:

- Baseline 1 total 374 = 10 real-host RID occurrences + 337 synthetic-triple
  occurrences + 27 generic well-known occurrences. Distinct 23 = 4 real-host
  RIDs + 14 synthetic-triple RIDs + 5 generic well-known values.
- Baseline 2 already had the 10 real-host account SIDs redacted (to
  `[REDACTED: SID]`) in an earlier pass, leaving 364 SID-shaped occurrences
  (337 synthetic-triple + 27 generic). This matches the earlier report of
  "364 SID-shaped occurrences across 19 distinct values".
- Baseline 3 removed the remaining 337 synthetic-triple occurrences (to
  `[REDACTED: account SID]`). The 10 real-host markers and 27 generic SIDs
  remain. Result: 27 SID-shaped occurrences, all generic. This matches the
  reported "337 host-derived account SID occurrences removed" and "27 generic
  well-known SID occurrences retained".
- The 3 synthetic triples (326 + 6 + 5 = 337 occurrences, 14 distinct RIDs)
  are the "host-derived account SIDs" removed in the latest pass. They use
  three distinct domain prefixes that represent host captures.
- Baseline 4 (sanitized diff) renders 347 SID markers total (10 + 337),
  matching baselines 1-3 removals. It also shows 10 inventory-fingerprint
  markers, whereas baseline 3 shows 8. The difference of 2 is because the diff
  rendering includes fingerprints that appear on changed lines in both the
  before and after versions; the after-state file itself contains 8
  `[REDACTED: inventory fingerprint]` markers. Both counts are correct for
  their respective scopes.

### 3.2 UNC path counts by baseline

| Baseline | Host-specific UNC/profile paths | Generic WSL alias paths retained | Other generic paths |
|---|---|---|---|
| 1. Original public transcript | 5 distinct host-specific WSL paths (31 line occurrences, containing a host user name and worktree path) | 0 (not yet distinguished) | Windows system paths, `\\Synthetic\` |
| 2. Previous local redaction state | 5 host-specific path markers | 17 generic WSL alias paths retained | Windows system paths, `\\Synthetic\` |
| 3. Latest local transcript | 5 `[REDACTED: host-specific path]` markers | 17 generic WSL alias paths retained | Windows system paths, `\\Synthetic\` |
| 4. Sanitized diff rendering | 5 `[REDACTED: host-specific path]` markers | 17 retained (context) | Windows system paths, `\\Synthetic\` |

UNC path reconciliation notes:

- The 5 host-specific paths are `\\wsl.localhost\Ubuntu\home\<host-user>\...`
  variants (single- and double-backslash forms) pointing at a local worktree.
  All 31 line occurrences collapse to 5 distinct path strings.
- The 17 retained generic WSL alias paths are `\\wsl.localhost\Ubuntu\home\`
  without a user or worktree segment. They contain no host identity.
- The redaction added an explicit "redacted historical capture" label to the
  transcript. The remaining 64-hex occurrences (126 in baseline 3 vs 134 in
  baseline 1) are technical digests retained by design; 8 inventory fingerprints
  were redacted.

### 3.3 Other redactions in Worktree B

| Marker | Baseline 3 count | Description |
|---|---|---|
| `[REDACTED: host identity]` | 4 | Host user/domain-qualified identity strings |
| `[REDACTED: inventory fingerprint]` | 8 | Host capability-inventory fingerprints (64-hex) |

---

## 4. Production vs test data-flow classification

### 4.1 Production logic (runtime-required host-specific values)

- `child-source.ps1`: `$expectedUser`, `$expectedSid`, `$capSidPath`, `$codexSids`,
  integrity SID check, admin group SID checks. All are compared against the
  live process token or read from a local inventory file. Runtime-required.
- `parent-source.ps1`: `$CODEX_SIDS`, identity/SID checks, integrity SID check,
  admin group checks, `$EXPECTED_MANIFEST_HASH` (technical digest). Runtime-required.
- `shared-capability-parser.ps1`: `EXPECTED_CAP_RAW_HASH`, `EXPECTED_CAP_SORTED_HASH`,
  default `$Path`, structural counts. Runtime-required.

### 4.2 Test / diagnostic

- `test_summary.py`: `buildDir` local worktree path. Diagnostic only; not
  runtime-required.

### 4.3 Documentation / comments

- Inline comments referencing SIDs (e.g., `# Check integrity level ([WELL-KNOWN-SID] = High)`).
  Not runtime-required; documentation role.

### 4.4 Disclosure paths identified

- Child: `$preflightReason = "unexpected_user_$($identity.Name)"` and
  `"unexpected_sid_$($identity.User.Value)"` echo live values into JSONL output.
- Parent: `"unexpected_user_$($identity.Name)"`, `"unexpected_sid_$($identity.User.Value)"`,
  `"integrity_$intSid"` echo live values into the preflight reason string.
- Both: process command-line arguments carry only batch number and capability
  inventory (compressed), not full manifest. Manifest is read from the package
  directory. No host identity is passed on the command line by design.
- Parent launches child with `StandardInput` closed; no inherited handles
  carrying identity beyond the process token (inherent to Windows).
- Trace/JSONL output includes `tokenUser`, `tokenGroups`, `tokenRestricted`,
  `restrictedList` (restricted SID list) per record. These are live process
  token SIDs, not the expected host identity, but they are host-derived runtime
  values disclosed in output.

---

## 5. Current public exposure summary

The public repository (all four branches) exposes the following host-specific
values in source code:

1. A Windows user/domain-qualified identity (`[HOST-USER]`) in child and parent.
2. A user SID (`[HOST-SID]`) in child and parent.
3. Three capability SIDs (`[CAPABILITY-SID]` x3) in child and parent.
4. A capability-inventory file path (`[HOST-PATH]`) in child and shared parser.
5. Two inventory fingerprints (`[INVENTORY-FINGERPRINT]` x2) in shared parser.
6. A local worktree path containing a host user name in `test_summary.py`.
7. Well-known SIDs (integrity High, admin groups) — not host-specific, retained.

No remediation has been applied. This is Gate 1 (design only).

---

## 6. Local-only exposure distinction

- `.env` files (Git-ignored) hold the real `OLLAMA_DATA_DIR` path. These are
  local-only and not committed. Verified with `git check-ignore`.
- The four documentation-redaction worktrees contain uncommitted Compose/README
  changes. These are local-only.
- `test_summary.py`'s `buildDir` path is committed and therefore public.
- The host-specific values in child/parent/shared-parser are committed and
  therefore public.

---

## 7. Values not printed

No actual SID values, host names, domain names, user names, paths, or hash
values appear in this document. All are represented by category placeholders.
