# Phase 3.6 — Privacy Remediation Planning Report

Date: 2026-12-21
Repository: gm-prog/socopilot
Audited worktree branch: review/phase36-build-v1-fix
Audited HEAD: 32e55a2b34341fd59f199f0b929fd6c094e0f808

## 1. Sensitive-value occurrence inventory

### Value A: Host username SAMRAT\deysa

| File | Line | Classification | Behavior that depends on it | Can be replaced by config? | Synthetic replacement for public tests |
|---|---|---|---|---|---|
| child-source.ps1 | 497 | Production logic — Test-CallerPreflight | Compares identity.Name against this string; fails preflight if mismatch | Yes — read from private config | SYNTH\p36user |
| parent-source.ps1 | 560 | Production logic — Test-CallerPreflight | Same as above | Yes — read from private config | SYNTH\p36user |
| synth-lib.ps1 | 270 | Test helper — New-SyntheticComponentSet | prodIdentityName used as search string for exact-count replacement | N/A (test infrastructure) | N/A |

### Value B: Host user SID S-1-5-21-2717640754-4013591676-3124004338-1001

| File | Line | Classification | Behavior that depends on it | Can be replaced by config? | Synthetic replacement for public tests |
|---|---|---|---|---|---|
| child-source.ps1 | 498 | Production logic — Test-CallerPreflight | Compares identity.User.Value against this SID; fails preflight if mismatch | Yes — read from private config | S-1-5-21-880000001-880000002-880000003-1001 |
| parent-source.ps1 | 561 | Production logic — Test-CallerPreflight | Same as above | Yes — read from private config | S-1-5-21-880000001-880000002-880000003-1001 |
| synth-lib.ps1 | 271 | Test helper — New-SyntheticComponentSet | prodIdentitySid used as search string for exact-count replacement | N/A (test infrastructure) | N/A |

### Value C: Codex capability SIDs (RIDs 1034-1036, domain 2717640754-4013591676-3124004338)

| File | Line | Classification | Behavior that depends on it | Can be replaced by config? | Synthetic replacement for public tests |
|---|---|---|---|---|---|
| child-source.ps1 | 880-882 | Production logic — codexSids array | Passed to Invoke-TargetProcessInspection as CodexSids; used in Get-InspectionMatchCounts to detect SID matches in target process tokens | Yes — read from private config or derive from authenticated inventory | S-1-5-21-880000001-880000002-880000003-9101/9102/9103 |
| parent-source.ps1 | 349-351 | Production logic — CODEX_SIDS array | Used in parent-side SID match detection and reconciliation | Yes — read from private config or derive from authenticated inventory | S-1-5-21-880000001-880000002-880000003-9101/9102/9103 |
| synth-lib.ps1 | 276-278 | Test helper — New-SyntheticComponentSet | prodCodex array used for exact-count replacement | N/A (test infrastructure) | N/A |

### Value D: Capability inventory file path C:\Users\deysa\.codex\cap_sid

| File | Line | Classification | Behavior that depends on it | Can be replaced by config? | Synthetic replacement for public tests |
|---|---|---|---|---|---|
| child-source.ps1 | 824 | Production logic — capSidPath | Passed to Get-CapabilitySidInventory -Path capSidPath; reads the inventory file | Yes — read from private config; fail closed if absent | Synthetic temp file path (e.g., env:TEMP\p36-synth-cap_sid) |
| shared-capability-parser.ps1 | 322 | Production logic — Get-CapabilitySidInventory param default | Default path used when caller omits Path | Yes — remove default; require explicit path; fail closed if absent | Synthetic temp file path |
| synth-lib.ps1 | 272 | Test helper — New-SyntheticComponentSet | prodCapPath used for exact-count replacement | N/A (test infrastructure) | N/A |

### Value E: Raw capability inventory hash ba9c5413cafe5fee837d0e6d399c6bc0686c642afa57c8c36c2d026bdc905760

| File | Line | Classification | Behavior that depends on it | Can be replaced by config? | Synthetic replacement for public tests |
|---|---|---|---|---|---|
| shared-capability-parser.ps1 | 318 | Production logic — EXPECTED_CAP_RAW_HASH | Raw bytes of the inventory file are hashed and compared; mismatch returns null | Yes — read from private config; fail closed if absent | Synthetic inventory raw hash (computed at test time) |
| synth-lib.ps1 | 273 | Test helper — New-SyntheticComponentSet | prodCapRawHash used for exact-count replacement | N/A (test infrastructure) | N/A |

### Value F: Sorted capability SID hash f3025d21711eefd0a9edb3b03c2c642e40b536e2c7c9619504d518bf462dd7cb

| File | Line | Classification | Behavior that depends on it | Can be replaced by config? | Synthetic replacement for public tests |
|---|---|---|---|---|---|
| shared-capability-parser.ps1 | 319 | Production logic — EXPECTED_CAP_SORTED_HASH | Sorted-unique SID list is hashed and compared; mismatch returns null | Yes — read from private config; fail closed if absent | Synthetic inventory sorted hash (computed at test time) |
| synth-lib.ps1 | 274 | Test helper — New-SyntheticComponentSet | prodCapSortedHash used for exact-count replacement | N/A (test infrastructure) | N/A |

### Files with no sensitive data (no changes needed for privacy)

| File | Reason |
|---|---|
| interop.cs | Native P/Invoke declarations; no host identity, paths, or hashes |
| launcher.ps1 | Embedded package integrity hash is a package digest, not host data; must be rebuilt after source changes |
| SHA256SUMS | File checksums; regenerated after build |
| json-strict-parser.ps1 | Strict JSON parser; no host data |
| tests/fake-interop.cs | Synthetic SIDs only (880000001/770000001 ranges) |
| tests/fault-child-source.ps1 | Synthetic SIDs only (990000001 range) |
| tests/integration-suite.ps1 | References cap_sid_inventory_invalid reason code only; no host data |
| tests/protocol-suite.ps1 | No host data |
| tests/token-preflight-suite.ps1 | Synthetic SIDs only (770000001/880000001 ranges) |

## 2. Minimal privacy separation design

### Principle

Host-specific identity, SIDs, file path, and inventory hashes must come from a private local configuration outside the public repository. Public production source must contain no real host identifiers. Missing or malformed private configuration must fail closed. Authentication and caller preflight must not be weakened.

### Private configuration

- Location: Outside the repository. Suggested: an environment variable P36_PRIVATE_CONFIG pointing to a JSON file, or a well-known path such as %LOCALAPPDATA%\socopilot\p36-private-config.json. The exact path mechanism is an implementation decision.
- Format: JSON with these fields:
  - identityName (string) — expected Windows identity name (e.g., SAMRAT\deysa)
  - identitySid (string) — expected user SID
  - codexSids (array of strings) — expected Codex capability SIDs
  - capabilityInventoryPath (string) — path to the capability inventory file
  - expectedCapRawHash (string) — expected raw SHA-256 of the inventory file
  - expectedCapSortedHash (string) — expected sorted-unique SID SHA-256
- Must not be placed in Git, the launcher payload, or public evidence.
- Must not be committed, staged, or published.

### Fail-closed rules

| Condition | Behavior |
|---|---|
| Private config file missing | Test-CallerPreflight returns Ok = false, reason private_config_missing |
| Private config malformed JSON | Test-CallerPreflight returns Ok = false, reason private_config_invalid |
| Required field missing or empty | Test-CallerPreflight returns Ok = false, reason private_config_incomplete |
| Capability inventory path missing | Get-CapabilitySidInventory returns null |
| Expected hashes missing | Get-CapabilitySidInventory returns null |
| Config path points to non-existent file | Get-CapabilitySidInventory returns null (already handled by Test-Path) |

### Public production source changes

1. child-source.ps1 and parent-source.ps1 — Test-CallerPreflight:
   - Replace the two hardcoded comparisons with reads from the private config.
   - Add a config-loading step at the start of Test-CallerPreflight that reads and validates the private config. If missing or malformed, return fail-closed.
   - The codexSids / CODEX_SIDS arrays must be populated from the private config (or derived from the authenticated inventory) instead of hardcoded.

2. shared-capability-parser.ps1 — Get-CapabilitySidInventory:
   - Remove the default value from the Path parameter. Require the caller to pass it.
   - Remove the hardcoded EXPECTED_CAP_RAW_HASH and EXPECTED_CAP_SORTED_HASH constants.
   - Accept the expected hashes as parameters (or read them from the private config passed in by the caller).
   - Fail closed (return null) if any expected hash is missing or empty.

3. child-source.ps1 — capSidPath:
   - Replace the hardcoded path with a read from the private config.
   - If the config does not provide a path, fail closed.

### Public test changes

1. synth-lib.ps1 — New-SyntheticComponentSet:
   - The exact-count replacement logic must be updated. Currently it searches for SAMRAT\deysa, the real SID, the real path, and the real hashes, and replaces them with synthetic values. After remediation, the production source will no longer contain these values. Instead, the test framework must inject synthetic config values into the private config mechanism (or inject them as parameters).
   - The replacement targets change from hardcoded literals to config-loading code patterns.

2. tests/token-preflight-suite.ps1:
   - Tests that verify preflight failure (wrong user, wrong SID) must be updated to use the synthetic config values. The synthetic identity name and SID must be configured in the test's private config.

3. tests/integration-suite.ps1:
   - The inventory preflight test (cap_sid_inventory_invalid) must be updated to work with the new config-based path and hash loading.

## 3. File-by-file implementation plan

### Production files

| File | Change summary | Interfaces affected |
|---|---|---|
| child-source.ps1 | Test-CallerPreflight: load private config; compare identity name/SID from config; populate codexSids from config. capSidPath: read from config. | Parent/Child interface unchanged (config is local). Launcher interface unchanged. |
| parent-source.ps1 | Test-CallerPreflight: same as child. CODEX_SIDS: populate from config. | Same as above. |
| shared-capability-parser.ps1 | Remove default Path. Remove hardcoded hash constants. Accept expected hashes as parameters or from a config object passed by caller. | Caller (child) must pass path and hashes. |

### Test files

| File | Change summary | Notes |
|---|---|---|
| synth-lib.ps1 | Redesign New-SyntheticComponentSet replacement targets to match new config-loading patterns. Add synthetic private config generation. | Major rework of replacement logic. |
| tests/token-preflight-suite.ps1 | Update preflight tests to use synthetic config values. | Must configure synthetic identity in test setup. |
| tests/integration-suite.ps1 | Update inventory preflight test for config-based path/hashes. | Minor update. |
| tests/fake-interop.cs | No changes needed. | Synthetic SIDs already used. |
| tests/fault-child-source.ps1 | No changes needed. | Synthetic SIDs already used. |
| tests/protocol-suite.ps1 | No changes needed. | No host data. |

### Evidence / package files

| File | Change summary |
|---|---|
| launcher.ps1 | Rebuild from updated production sources. New package hash and embedded digest. |
| SHA256SUMS | Regenerate with new file hashes (launcher.ps1 changed; others unchanged). |
| manifest.json | No change (immutable). |
| manifest.sha256 | No change. |

### Files not in the 13-file list but affected

| File | Change summary |
|---|---|
| build.ps1 | No source change needed; used to rebuild launcher. |
| tests/validate.ps1 | Not in publish list; B2 transform count assertion still needs fixing separately. |

## 4. Affected package hashes, launcher rebuild, and checksum changes

### After implementation

| Artifact | Expected change |
|---|---|
| child-source.ps1 SHA-256 | Changes (source modified) |
| parent-source.ps1 SHA-256 | Changes (source modified) |
| shared-capability-parser.ps1 SHA-256 | Changes (source modified) |
| interop.cs SHA-256 | No change |
| manifest.json SHA-256 | No change (immutable) |
| launcher.ps1 SHA-256 | Changes (rebuilt from modified sources) |
| Embedded package digest | Changes (new package bytes) |
| SHA256SUMS SHA-256 | Changes (launcher.ps1 entry updated) |
| manifest.sha256 SHA-256 | No change |

### Launcher rebuild steps

1. Run build.ps1 -OutputFile launcher.ps1 under Windows PowerShell 5.1 with the 6 build inputs.
2. New package will have 5 components (same set) but different bytes.
3. New embedded digest and new launcher SHA-256.
4. Independent verification must confirm: parse OK, hash match, exact component order/bytes, no trailing bytes.
5. Regenerate SHA256SUMS: 21 entries, same paths and order, LF, no BOM.
6. Run sha256sum -c SHA256SUMS — all 21 OK.
7. Verify manifest.json and manifest.sha256 unchanged.

### Regression tests needed

| Test area | What to verify |
|---|---|
| Private config missing | Preflight fails closed with private_config_missing |
| Private config malformed | Preflight fails closed with private_config_invalid |
| Private config incomplete | Preflight fails closed with private_config_incomplete |
| Capability inventory path missing | Get-CapabilitySidInventory returns null |
| Expected hashes missing | Get-CapabilitySidInventory returns null |
| Correct private config | Preflight passes; inventory loads; hashes match |
| Synthetic test suite | All synthetic transforms still pass with new source patterns |
| Launcher integrity | New package hash matches; all 5 components byte-identical to source; no trailing bytes |
| Checksum inventory | All 21 entries pass after regeneration |

## 5. Architectural risks

1. Config indirection complexity: Moving from hardcoded values to config reads adds a new failure mode. The config-loading code must be simple and fail-closed. Any bug in config loading could either break all runs or silently bypass checks.

2. Test framework redesign: The current synth-lib.ps1 uses exact-count string replacement to transform production source into synthetic test source. After remediation, production source will use config-loading patterns instead of hardcoded literals. The replacement targets change fundamentally. This is the largest implementation risk.

3. Config file discovery: The mechanism for finding the private config (environment variable vs. well-known path) must be documented and consistent between production and test code. If tests and production use different discovery mechanisms, tests will not reflect production behavior.

4. Fail-closed vs. operational usability: The tool will refuse to run without a properly configured private file. This is correct for security, but means first-time setup requires creating the config file manually. Clear documentation is needed.

5. Config file security: The config contains host-identifying information (SIDs, paths, hashes). While not secrets in the cryptographic sense, it must be protected by OS-level ACLs and must never be committed to Git. A .gitignore entry or a config location outside the repo tree is essential.

6. Codex SID derivation: Currently Codex SIDs are hardcoded in both parent and child. Two options: (a) read from private config, or (b) derive from the authenticated capability inventory. Option (b) is better because it links the SID set to the authenticated inventory, but it requires the inventory to be loaded before preflight in the child (which already happens). However, the parent does not load the inventory before preflight. This asymmetry must be resolved.

7. Package size and launcher rebuild: Changing three production source files will change the package bytes and require a full launcher rebuild. The build must run on Windows PowerShell 5.1 with the exact same inputs. This is a manual process that cannot be automated in this Linux environment.

8. Synthetic test identity consistency: The synthetic test framework must generate a consistent private config for each test run. If the config is generated dynamically, the hashes and SIDs must be computed at generation time and injected consistently into both the synthetic production source and the test assertions.

9. Backward compatibility with existing tests: Tests like token-preflight-suite.ps1 and integration-suite.ps1 reference specific SIDs and reason codes. These must be updated to match the new config-based behavior. Any test that asserts on hardcoded preflight reason strings may need updates if reason strings change.

10. No weakening of authentication: The config-based approach must preserve the same security properties: identity name check, SID check, elevation check, integrity level check, privilege check, group membership check. The only change is where the expected values come from (config instead of source code). The checks themselves must remain equally strict.

## 6. Summary of affected files

### Must change (privacy remediation)
- child-source.ps1 (production)
- parent-source.ps1 (production)
- shared-capability-parser.ps1 (production)
- synth-lib.ps1 (test infrastructure)

### Must update (test assertions)
- tests/token-preflight-suite.ps1
- tests/integration-suite.ps1

### Must rebuild (package integrity)
- launcher.ps1 (rebuilt from updated sources)
- SHA256SUMS (regenerated)

### No change needed
- interop.cs
- json-strict-parser.ps1
- tests/fake-interop.cs
- tests/fault-child-source.ps1
- tests/protocol-suite.ps1
- manifest.json
- manifest.sha256

### Not in the 13-file publish list but relevant
- build.ps1 (used for rebuild, no source change)
- tests/validate.ps1 (B2 transform count assertion, separate issue)

This report is strictly read-only. No files were edited, no builds were run, no tests were executed, and no Git operations were performed.
