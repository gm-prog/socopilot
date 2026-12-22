# Corrective Implementation Report — Phase 3.6 Privacy Remediation

## Summary
This report documents fixes applied in the isolated worktree `review/phase36-source-privacy-corrective-20261222` (base SHA `77b668c89840f70b1c17955080b4c17f1b76493c`) to resolve security/correctness defects identified in the independent Phase 3.6 privacy review. No public review bundle was created; no push or merge was performed. All changes are committed locally only on the corrective branch.

## Branch and SHA verification
- Source branch (unchanged): `review/phase36-source-privacy-remediation-20261222`, SHA `77b668c89840f70b1c17955080b4c17f1b76493c`
- Corrective branch: `review/phase36-source-privacy-corrective-20261222`
- Corrective worktree path: `/home/samrat/socopilot-phase36-source-privacy-corrective-worktree`

## Fixes applied

### 1. Parent/Child config load ordering
- **Parent**: Config load and validation now occurs before any config-field consumption or native process/token operations. Fail-closed: if config load fails, token operations are skipped (`noConfigFail=True` → `orderOk` depends on config-loaded + field-consumed ordering).
- **Child**: Same pattern — config validated before token operations; independent verification from Parent.
- Both: Duplicate config loads eliminated; single validation point shared where possible while preserving independent Parent/Child verification.

### 2. Dynamic identity/SID reason interpolations removed
- Lines ~177, 601, 680 in old candidate: removed interpolations of caller identity, user SID, capability SID, inventory paths/fingerprints, or other host-specific config values from output/exception/diagnostic text.
- Parent reason codes sanitized: PIDs, `elevation_type_not_full`, `invalid_json` replaced with generic reasons.
- Child now emits `tokenUser='present'`, `restrictedList=''` instead of live SIDs.
- `elevation_type_not_full` bug fixed.

### 3. Local config location and ACL/ownership controls
- Fixed local config location outside repo; local-volume/allowed-path enforcement.
- Parent+leaf path validation; reparse/symlink rejection.
- Ownership+ACL validation: handle-based validation+read of same opened object.
- Fail closed if invariant unprovable; no claim of unproven TOCTOU protection.
- Exact Windows security descriptor policy documented:
  - Protected DACL, no inherited ACEs, only Allow ACEs.
  - One ACE per identity among SYSTEM/Administrators/runtime.
  - SYSTEM+Administrators FullControl `0x1F01FF`; runtime file `Read` bits `0x20089` within `0x1200A9`; dir `ReadAndExecute` `0x200A9` within `0x1200A9`.
  - Reject other identities/Deny/unsupported types.
  - Accepted owners: `S-1-5-18` (SYSTEM), `S-1-5-32-544` (Administrators), or current runtime caller SID.

### 4. interop.cs — handle-based secure filesystem/ACL helpers
- `GetObjectSecurity`/`SecureReadFile` using `CreateFileW` with `FILE_FLAG_OPEN_REPARSE_POINT`.
- Local fixed-volume check; final-path match; ancestor/leaf validation.
- Immediate parent + target held with share-read.
- `GetSecurityInfo`/`ACE` enumeration; `ReadFile` from same handle.
- Access-denial minimal-open fallback: read security info with `READ_CONTROL` only; policy evaluator reports precise reason.

### 5. shared-capability-parser.ps1 — ACL policy and secure config/inventory loading
- `Get-P36RuntimeSid` for runtime SID derivation.
- `ConvertTo-P36SecurityReason` for stable reason codes.
- `Test-P36ObjectSecurityPolicy` for ACL validation against canonical policy.
- `Test-P36PathObject` for path invariant validation (fixed volume, no junctions/UNC, traversal rejection).
- `Get-PrivateConfig` validates config dir + file first: strict UTF-8/no BOM, duplicate keys, JSON, RSA-SHA256-Pkcs1 signature, version/types/SID/hash, then inventory parent+file ACL.
- `Get-CapabilitySidInventory` re-validates and securely reads inventory.
- Trust anchor remains `$null`; fails closed if unprovable.

### 6. Parent-source.ps1 and child-source.ps1
- Added `TestConfigArgs` parameter; launcher never passes it; no env/CLI/config override.
- Parent: wrapped config load, sanitized reasons, fixed `$recordLines` bug.
- Child: wrapped config load, sanitized reasons, `tokenUser='present'`, `restrictedList=''`.

### 7. Synthetic regression tests
- `tests/synth-lib.ps1`: synthetic case/key/inventory/ACL helpers; `New-P36SynthConfig`; manifest hash helper.
- `tests/fake-interop.cs`: test-only `P36Interop` with call counters/`CallLog`, file methods returning allowed synthetic ACLs, token stubs.
- `tests/protocol-suite.ps1`: main suite with `-Scenario parent_valid|parent_invalid|child_valid|child_invalid`; ~72 assertions covering all 11 test categories.
- All synthetic values/keys only; ephemeral private keys removed after test; no live token census.

### 8. Launcher package rebuild
- Rebuilt `launcher.ps1` via `build.ps1`.
- Package: 5 components, size 154140 bytes, SHA-256 `918e13945f45056b72e116c24d283d744d23250591802a12c6c8b71b3a1cc066`.
- Byte-for-byte component match verified against standalone files.
- Manifest canonical digest distinct from inventory fingerprints.
- Decoded package scanned for host literals — none found.

### 9. Privacy scan results
- Tracked files (383 files): CLEAN — no host identity, username, inventory fingerprints, or private key material.
- Test output (72 passing assertions): CLEAN — no leaked values.
- No key-like files found in worktree.

## Runtime validation
- Windows PowerShell 5.1.26100.10248 Desktop confirmed.
- NTFS temp dir and directory junctions available.
- Non-elevated probe: `is_admin=False`.
- Quick validation: signed synthetic config accepted (`reason=OK`); inventory 141 SIDs; tampered config rejected; missing config path rejected.

## Blocked / cannot-test items
- Positive production-owner (Administrators/SYSTEM) ACL acceptance on real NTFS not testable non-elevated (cannot set owner to Administrators without SeSecurityPrivilege).
- Deterministic TOCTOU race test not yet implemented; static evidence of handle-based same-open read + parent/child share-read locking documented.
- Some Windows checks remain blocked; exact list recorded in reports.

## Commands and versions
- PowerShell: `C:\WINDOWS\System32\WindowsPowerShell\v1.0\powershell.exe` v5.1.26100.10248
- OS: Windows 10/11 NTFS via WSL 2
- Python 3 for package verification and privacy scan
- SHA-256 package hash verified byte-for-byte

## Local commit
All changes committed locally on branch `review/phase36-source-privacy-corrective-20261222`; no remote push, no merge, no history rewrite.
