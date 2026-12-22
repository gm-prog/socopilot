# Phase 3.6 Review — Build v1 Fix

## Status

**Safe verification complete.** The validation harness ran clean under Windows
PowerShell 5.1 Desktop x64: **299 passed, 0 failed**. This includes the original
19 tests plus strict protocol, token-buffer, synthetic preflight, packaged
parent/child integration, failure-injection and production-package integrity
coverage.

All execution was synthetic. No real target process, target token, caller-token
preflight against the host, host capability inventory, or real census was read or
run. Production `parent-source.ps1` / `child-source.ps1` were **not executed on
the host**. The production launcher was run only with a deliberately tampered
payload and stale embedded digest to prove rejection happens before component
decode/dispatch; no production parent/child code was invoked.

## Base and runtime

- Branch: `review/phase36-build-v1-fix`
- Base/HEAD commit: `32e55a2b34341fd59f199f0b929fd6c094e0f808`
- Runtime: Windows PowerShell **5.1.26100.10248**, edition **Desktop**, process
  **x64**, CLR `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\`.
- `powershell.exe` is discovered dynamically from `$PSHOME`; WSL interop
  resolves `/mnt/c/WINDOWS/System32/WindowsPowerShell/v1.0/powershell.exe`.
- No commit, push, merge, rebase, reset or cleanup was performed.

## Implementation summary

### Package format (P36PKG1)

- Exact five components: `interop.cs`, `shared-capability-parser.ps1`,
  `manifest.json`, `parent-source.ps1`, `child-source.ps1`.
- Magic `P36PKG1` + version byte + `uint32` component count; per component:
  UTF-8 name length/name + data length/data.
- SHA-256 over the complete uncompressed package; gzip + base64 embedded in the
  launcher.
- Launcher rejects bad digest, bad count, duplicate/missing components and
  trailing bytes before script-block creation, compilation or dispatch.

### Launcher

- Decodes, decompresses and verifies the full-package digest first.
- Parses the container and validates the exact required component set.
- `Add-Type` of the authenticated `interop.cs`, dot-sources the authenticated
  shared parser, then dispatches Parent or Child.

### Parent

- Embedded strict duplicate-aware JSON parser and strict protocol validator.
- Loads the manifest through the authenticated embedded parser.
- Rejects blank lines, unknown message types, wrong JSON types, duplicate
  properties, missing/duplicate/unexpected PIDs, bad cardinality, inconsistent
  summary/completion counts, nonzero child exit and fatal stderr.
- Child stdout/stderr are drained asynchronously. Timeout handling uses
  `Process.Kill()` plus bounded retry and reports the child PID and whether it
  exited; `Process.Kill($true)` is not used.

### Child

- Embedded strict JSON parser; manifest loaded through it.
- First-error stop: one failure record, stopped summary, FAIL completion,
  nonzero exit, and no subsequent PIDs.
- Shared token-buffer parsers for `TokenUser`, `TokenGroups`,
  `TokenRestrictedSids` and `TokenPrivileges`; malformed buffers fail closed.
- Completion emits `status="FAIL"` when stopped, and exits 1 on failure.

### Synthetic test layer

- `tests/fake-interop.cs` implements the production `P36Interop` static surface
  with **no** `DllImport`, `extern`, P/Invoke, native process/token calls or real
  handles. Handles are synthetic IDs; token buffers are deterministic x64
  unmanaged layouts.
- Synthetic transformations replace only `WindowsIdentity.GetCurrent()`, the
  current-process-token preflight handle, the capability inventory path, and
  approved production identity/hash values. Every replacement is exact-count
  checked and recorded. Production files are hashed before and after the suite.
- The synthetic package is built by a copy of the real `build.ps1` and executed
  through the real launcher logic. Synthetic manifest PIDs are deterministic,
  disjoint from the production 154-PID manifest, and use the same six bands and
  counts.

## Test results (actual run)

Log: `verification-log.txt`. Machine-readable integration evidence:
`synthetic-integration-evidence.json`.

| Area | Tests | Result |
|------|-------|--------|
| Runtime identity + static parse/compile + strict parser + original package/synthetic tests | 19 | PASS |
| C — strict protocol schema matrix | 104 | PASS |
| D — failure-on-first-error per processing stage | 16 | PASS |
| E — token-buffer parsing valid/malformed fixtures | 71 | PASS |
| F — synthetic caller-preflight provider matrix | 49 | PASS |
| H — full packaged six-batch synthetic integration | 4 | PASS |
| I — failure injection / tamper / timeout / protocol faults | 26 | PASS |
| Additional package build, immutability and production integrity checks | 10 | PASS |
| **Total** | **299** | **0 failed** |

### C — protocol schema validation (104)

Valid preflight/record/summary/completion accepted. Every invalid case is
rejected by the actual extracted production `Test-ParentBatchOutput`: missing and
unknown properties for every message type; wrong JSON types; invalid status;
wrong batch; duplicate/missing messages; duplicate/missing/unexpected PIDs;
incorrect cardinality; inconsistent summary/completion; `"0"`, `0.0`, positive,
negative, null and boolean match counts; extra stdout; blank lines; malformed and
truncated JSON; duplicate JSON properties; nonzero exit; fatal stderr.

### D — first-error stop (16)

Each stage was exercised through the packaged synthetic parent/child:
process open, PID identity, creation time, image query/image mismatch,
protection query, token open, `TokenUser`, `TokenGroups`, `TokenRestrictedSids`,
token parsing, match calculation, token-handle close and process-handle close.
In every case the child emitted exactly one failure record, stopped immediately,
reported a stopped summary and FAIL completion, exited nonzero, and the parent
rejected batch 1 without launching later batches; overall completion was
`INCOMPLETE`.

### E — token parsing (71)

Valid and malformed `TokenUser`, `TokenGroups` (0/1/multi),
`TokenRestrictedSids` (0/multi) and `TokenPrivileges` fixtures. Malformed cases
include invalid pointers, SIDs outside the buffer, truncated headers/entries,
invalid counts, bad revision/sub-authority count, SID conversion failures,
returned length greater than allocation, unexpected sizing errors, failed second
queries, zero sizing and ambiguous zero-length results. Every malformed case
failed closed.

### F — synthetic preflight (49)

Valid synthetic identity/token accepted. Wrong user, wrong SID, token-open
failure, wrong elevation type, elevation query/length failures, wrong integrity
SID, malformed/truncated integrity structures, missing/disabled Administrators
groups, malformed group buffers, privilege missing/disabled/lookup/LUID
failures, malformed privilege buffers, sizing/query failures and token-close
failure were all rejected with the expected reason. No real current-process token
query was made.

### H — full packaged synthetic integration (4)

- Synthetic manifest: 154 records, band counts `66,48,17,13,9,1`, unique
  deterministic PIDs disjoint from the production manifest/exclusions.
- Synthetic package: exact five components in canonical order, embedded digest
  matches the uncompressed package, compressed payload round-trips.
- Parent completed six batches with 154 records and `status=OK`.
- Recorded child invocations used the discovered `powershell.exe`, the exact
  expected argument line, exit code 0, empty stderr and valid JSONL. Record
  counts and PID sets reconcile exactly; no extra traces.

| Batch | Expected records | Child exit | JSONL lines | stdout SHA-256 |
|-------|------------------|------------|-------------|----------------|
| 1 | 66 | 0 | 69 | `86bec1f061ad01e4040dff568b90d65782500584b040cefd6a5b8aa18d6ab74c` |
| 2 | 48 | 0 | 51 | `fffd19899326a22b56e2fd7b28867a3f2f3787e41a2314026838a1c404ccfe3f` |
| 3 | 17 | 0 | 20 | `e2a3c59a7a245c49a67c1a33e2ee8527f7e859e6b6e80972b9aca79d2bc4b28e` |
| 4 | 13 | 0 | 16 | `66c55b0f97386b0430445954408cd377a0304a4f8db4751ec5d026659a8bcd8c` |
| 5 | 9 | 0 | 12 | `b7eebcfc886966c7f8191e956f62bad7c5436f5a24f1277ee5eedb66bbc07c24` |
| 6 | 1 | 0 | 4 | `009e24e143872323895f0db3547d640f1bc7c3cfa260da14bccd90459fae6dcb` |

Synthetic manifest canonical hash:
`bb91e37d10b5d3e56fbc7f6de719a0583e3fd6c2d5f8152e319a01526c5b362d`.
Synthetic inventory raw/sorted hashes:
`1d16e20a94f36b072a3979cf9eb1458bb90f6910bf3ba3097b57f315a5bc1bcd` /
`fc7dbf75ff511b50951ebce959c0e60d93f5cad59daaf7caf8c8cc87f1f65b90`.
Synthetic package digest:
`8ce379699e74eaecca930693515e4a1f4a9ba6abb7c43f215c87b035d5a102c0`
(compressed 25068 bytes).

### I — failure injection (26)

Rejected before execution where applicable: wrong package digest, parser
tampering, tampered/missing synthetic inventory, parent preflight failure and
child preflight failure. Also verified: child crash, child timeout (parent reports
`child_exited=true` and the timed-out PID is gone), malformed/truncated/extra/
blank/duplicate-property JSON, missing/duplicate/unexpected PID, inconsistent or
missing summary, missing completion, failed token APIs, malformed token buffer,
positive restricted/codex SID match, token/process handle-close failure. Every
case produced parent rejection, nonzero exit, no `OK` completion, and no
successful batch completion.

## Production package verification

After the parser changes, the real `build.ps1` produced:

- Components: exact 5 in canonical order.
- Uncompressed package: 129999 bytes.
- SHA-256 (uncompressed, embedded in launcher):
  `394728aa681b1eb80123088df7081138b938a138b39a09c5462704d4081463da`.
- Compressed payload: 21333 bytes; SHA-256
  `3623528164178a6e2ecae20b5f0b2d894fac385f538c966e4550fa427b2878f4`.
- Embedded launcher digest equals the computed digest.
- Recompressing the uncompressed bytes reproduces the embedded base64 payload
  byte-for-byte.
- Two builds produce byte-for-byte identical `launcher.ps1`.
- A package whose embedded strict parser was corrupted, with the old digest
  retained, is rejected with `INTEGRITY FAILURE` before component execution.
- Packaged component bytes match the corresponding source files.

`manifest.json` is byte-for-byte unchanged: raw SHA-256
`31c1caed62c515678a2f387ba93d6b5023bb8e62d57b2b990833167c2a5dc45e`;
canonical digest
`94a67641ad0ccbc6a6e10557e0cd3aa338897ffccf399fc83c9bb5e00905fc17`
(154 records). The approved capability-inventory hashes in production source
remain `ba9c5413cafe5fee837d0e6d399c6bc0686c642afa57c8c36c2d026bdc905760`
(raw) and `f3025d21711eefd0a9edb3b03c2c642e40b536e2c7c9619504d518bf462dd7cb`
(sorted); the real inventory was not read or revalidated.

## NOT RUN (no authorization, not performed)

- Real target PID inspection or real process/token queries.
- Caller-token preflight or native token APIs against the current host process.
- Reading or hashing `C:\Users\deysa\.codex\cap_sid`.
- The real six-batch census.
- Production Parent/Child execution on the host.
- UAC elevation, privilege, ACL, registry or other host-state changes.

## Files changed

- `parent-source.ps1` — embedded strict parser, providers, hardened preflight,
  strict protocol validation, timeout kill safety.
- `child-source.ps1` — embedded strict parser, first-error stop, token-buffer
  parsing and preflight hardening.
- `launcher.ps1` — regenerated package payload/hash (build output).
- `tests/validate.ps1` — integrated groups C–F, H and I plus production package
  integrity/immutability checks.
- `tests/synth-lib.ps1`, `tests/protocol-suite.ps1`,
  `tests/token-preflight-suite.ps1`, `tests/integration-suite.ps1`,
  `tests/fault-child-source.ps1`, `tests/fake-interop.cs` — test-only synthetic
  infrastructure.
- `json-strict-parser.ps1` — test-only standalone parser used by the original
  strict-parser test; not referenced by production parent/child.
- `verification-log.txt`, `synthetic-integration-evidence.json` — saved results.
- `SHA256SUMS` — regenerated.
- `REVIEW.md` — this document.

## Commit

- Base: `32e55a2b34341fd59f199f0b929fd6c094e0f808`
- Branch: `review/phase36-build-v1-fix`
- No commit or push was made; all changes remain local and uncommitted.
