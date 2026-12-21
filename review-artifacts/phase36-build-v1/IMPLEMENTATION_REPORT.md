# Phase 3.6 Source Privacy Remediation — Implementation Candidate Report

## Candidate SHA
- Base SHA: 32e55a2b34341fd59f199f0b929fd6c094e0f808
- Candidate commit: (to be recorded after commit)

## 1. Trust boundary

### Production trust anchor
- The production public verification key is **UNCONFIGURED**.
- `$script:P36_PRODUCTION_PUBLIC_KEY` is `$null`.
- Runtime fails closed with `config_trust_anchor_unconfigured`.
- This is an intentional safe state, not a completed deployment.

### Configuration location
- Fixed local path: `C:\ProgramData\SOCopilot\private-config.json`
- No environment variable or command-line redirection is permitted.
- Both Parent and Child load the configuration independently from this fixed path.

### Trust model
- RSA-SHA256 (PKCS#1 v1.5) signature over canonical JSON bytes.
- Strict UTF-8 encoding without BOM.
- Signature stored separately (in the `signature` field of the JSON object).
- Canonical serialization: sorted keys, compact, excluding the signature field.
- Public key embedded as a constant in the shared parser (currently null/unconfigured).

### What is NOT protected
- Malicious local administrator (can take ownership, change ACLs).
- Modified executable or source tree (attacker can replace verification key).
- Same-user process (if signing key were available to that user).

## 2. Field mapping

| Config field | Source literal replaced | File |
|---|---|---|
| `expectedCallerIdentity` | (host identity string) | child, parent |
| `expectedUserSid` | (host user SID) | child, parent |
| `expectedCapabilitySids` | 3 Codex capability SIDs | child, parent |
| `capabilityInventoryPath` | (host inventory path) | shared parser |
| `expectedRawInventoryHash` | (raw inventory fingerprint) | shared parser |
| `expectedSortedInventoryHash` | (sorted inventory fingerprint) | shared parser |
| `expectedIntegritySid` | Optional (kept as constant) | — |
| `expectedAdminGroupSids` | Optional (kept as constant) | — |
| `manifestCanonicalHash` | Kept as constant | parent |

### Constants retained (not host-specific)
- PowerShell 5.1 Desktop requirement
- Approved manifest bands and counts
- Excluded PID list
- Structural counts (10, 129, 141)
- Well-known integrity SID (S-1-16-12288)
- Well-known admin group SIDs (S-1-5-32-544, S-1-5-114)
- Manifest canonical hash (technical digest)

## 3. Code changes

### shared-capability-parser.ps1
- Added `Get-PrivateConfig` function: loads, validates, and verifies signed configuration.
- Added `Test-NoDuplicateJsonKeys` function: strict duplicate-key detection.
- Modified `Get-CapabilitySidInventory` to accept path and hash parameters from config.
- Removed hardcoded inventory path and hash constants.
- Added production public key constant (unconfigured → fail closed).

### child-source.ps1
- Added config loading before any native process/token operation.
- Replaced hardcoded `$expectedUser` and `$expectedSid` with config values.
- Replaced hardcoded `$capSidPath` with config value.
- Replaced hardcoded `$codexSids` with config value.
- Replaced diagnostic reason codes: `unexpected_user_$($identity.Name)` → `unexpected_user`, `unexpected_sid_$($identity.User.Value)` → `unexpected_sid`, `integrity_$integritySid` → `integrity_mismatch`.

### parent-source.ps1
- Added config loading before `Test-CallerPreflight`.
- Replaced hardcoded identity/SID checks with config values.
- Replaced `$CODEX_SIDS` with config value.
- Replaced diagnostic reason codes similarly.
- Updated `Get-CapabilitySidInventory` call to pass config path and hashes.

### launcher.ps1
- Rebuilt embedded payload from updated component files.
- Updated package SHA-256 hash.
- Verified package decodes, component count (5), and all components match standalone sources.

### test_summary.py
- Replaced hardcoded local worktree path with repository-relative path.

## 4. Package rebuild
- Package format: P36PKG1 (unchanged)
- Component count: 5 (unchanged)
- Components: interop.cs, shared-capability-parser.ps1, manifest.json, parent-source.ps1, child-source.ps1
- New package SHA-256: 492343c3f75e79987f8d0dbec792bbd6597178c5b133e399c10212b4b0e21eb0
- Verified: payload decodes, hash matches, all 5 components present, all match standalone sources, no trailing bytes.

## 5. Validation rules implemented
- Missing config → fail closed (config_missing)
- Empty/whitespace-only → fail closed (config_empty)
- Invalid UTF-8 → fail closed (config_invalid_encoding)
- Malformed JSON → fail closed (config_malformed_json)
- Duplicate JSON keys → fail closed (config_duplicate_key)
- Unknown fields → fail closed (config_unknown_field)
- Missing required fields → fail closed (config_missing_field)
- Wrong types → fail closed (config_wrong_type)
- Duplicate capability SIDs → fail closed (config_duplicate_sid)
- Invalid SID format → fail closed (config_invalid_sid)
- Invalid/malformed hashes → fail closed (config_invalid_hash)
- Nonexistent inventory path → fail closed (config_path_not_found)
- UNC/network path → fail closed (config_disallowed_path)
- Traversal path → fail closed (config_disallowed_path)
- Reparse point → fail closed (config_reparse_point)
- Invalid/missing signature → fail closed (config_signature_invalid / config_invalid_signature)
- Unsupported schema version → fail closed (config_unsupported_version)
- Production trust anchor unconfigured → fail closed (config_trust_anchor_unconfigured)

## 6. Diagnostic disclosure fixes
- `unexpected_user_$($identity.Name)` → `unexpected_user` (no live value)
- `unexpected_sid_$($identity.User.Value)` → `unexpected_sid` (no live value)
- `integrity_$integritySid` → `integrity_mismatch` (no live value)

## 7. Compatibility
- Windows PowerShell 5.1 x64: all verification uses built-in .NET (RSA, SHA-256, ACL APIs). No new dependency.
- Existing Parent/Child protocol: unchanged.
- Existing strict JSON parsing: preserved (duplicate-key detection).
- Existing package integrity checks: preserved.
- Fail-closed ordering: config validation added before token inspection.

## 8. Limitations
- Production signing authority is NOT established. Runtime fails closed.
- No production private key was generated.
- Test keys (ephemeral, synthetic) are used only in isolated test environments and are never committed.
- Design degrades to ACL-only (levels 1-2) if no signing key is available.
- Does not protect against malicious administrator or modified executable.
- Migration risk: existing deployments have no config file; first run fails closed until provisioning.
- The restricted SID list in JSONL output remains a live process-token value (documented separately).

## 9. Remaining public exposure
- Other three published branches still contain source copies with host-specific values.
- Older commits remain publicly reachable.
- No history rewrite authorized in this task.
- Remaining work: remediate other public branch tips, decide on history rewriting separately.
