# Independent Review Guide — Phase 3.6 Corrective Candidate

## Candidate Identification
- Branch: `review/phase36-source-privacy-corrective-20261222`
- Base SHA: `77b668c89840f70b1c17955080b4c17f1b76493c`
- Candidate SHA: `577ea88af0b54358921de4915ea3f4eaa7cae408`
- Parent SHA: `77b668c89840f70b1c17955080b4c17f1b76493c` (matches expected base)
- Working tree: clean (0 uncommitted changes)
- Commit structure: single commit on top of base

## 1. Private configuration loading and strict validation

**File:** `review-artifacts/phase36-build-v1/shared-capability-parser.ps1`

**Key functions:**
- `Get-PrivateConfig` — validates config dir + file, then loads and validates all fields
- `Get-P36RuntimeSid` — derives runtime caller SID
- `ConvertTo-P36SecurityReason` — maps internal errors to stable reason codes
- `Test-P36ObjectSecurityPolicy` — validates ACL against canonical policy
- `Test-P36PathObject` — validates path invariants (fixed volume, no junctions, no UNC, no traversal)

**Validation sequence:**
1. Config directory path: fixed local volume, no reparse, no UNC, no traversal
2. Config file path: same invariants
3. Strict UTF-8/no BOM: reads raw bytes, rejects BOM, validates UTF-8 decode
4. Duplicate key detection: scans JSON text for duplicate keys before parsing
5. JSON parse: strict parsing with field type checking
6. Required/allowed fields: rejects unknown fields, missing required fields, wrong types
7. RSA-SHA256-Pkcs1 signature verification
8. Version check, SID format, hash format validation
9. Inventory parent+file ACL validation

**Test-mode injection:** `Get-PrivateConfig -TestMode -TestPublicKey -TestConfigPath` — test-only; launcher never passes these; no env/CLI/config override.

## 2. RSA signature verification, signed-byte representation, and key handling

**File:** `review-artifacts/phase36-build-v1/shared-capability-parser.ps1`

**Key functions:**
- `Test-P36ConfigSignature` (or equivalent) — RSA-SHA256-Pkcs1 verification
- Signed-byte representation: canonical JSON bytes (UTF-8, no BOM, sorted keys)
- Key handling: `RSACryptoServiceProvider` (Windows PowerShell 5.1 compatible)
- Trust anchor: `$null` by default — fails closed if unconfigured
- Test mode: `-TestPublicKey` provides test-only public key; production path uses `$null` trust anchor → fail closed

**Security properties:**
- Signature covers the entire config payload (all fields)
- Pkcs1 padding (RSA-SHA256-Pkcs1)
- Empty signature rejected
- Wrong key rejected
- Tampered content rejected
- No production private key exists in the repository

## 3. ACL and ownership policy

**File:** `review-artifacts/phase36-build-v1/shared-capability-parser.ps1`, `interop.cs`

**Exact policy:**
- Protected DACL: no inherited ACEs
- Only Allow ACEs (no Deny ACEs, no unsupported types)
- Exactly one ACE per identity among: SYSTEM (`S-1-5-18`), Administrators (`S-1-5-32-544`), runtime caller SID
- SYSTEM + Administrators: FullControl `0x1F01FF`
- Runtime (file): Read bits `0x20089` within mask `0x1200A9`
- Runtime (directory): ReadAndExecute `0x200A9` within mask `0x1200A9`
- Reject: other identities, Deny ACEs, unsupported ACE types, inherited ACEs, duplicate identity ACEs, missing required ACEs

**Allowed owners:** `S-1-5-18` (SYSTEM), `S-1-5-32-544` (Administrators), or current runtime caller SID.

**Real NTFS test coverage:** ACL tests exercise actual Windows ACL APIs via `interop.cs` `GetObjectSecurity`/`SecureReadFile`. Policy logic tests (ACL policy unit tests) use synthetic descriptor objects.

## 4. Reparse-point and file-replacement defenses

**File:** `review-artifacts/phase36-build-v1/interop.cs`

**Functions:** `SecureReadFile`, `P36OpenAncestorsAndTarget`, `P36FillSecurity`

**Defenses:**
- `CreateFileW` with `FILE_FLAG_OPEN_REPARSE_POINT` — opens reparse points without following them
- Final path match: verifies the opened handle's final path matches the expected path
- Ancestor chain validation: validates each ancestor directory (fixed volume, no reparse, no UNC, no traversal)
- Immediate parent held with share-read during target open
- Target held with share-read during read
- `ReadFile` from the same handle that was validated (no TOCTOU re-open)

**Residual TOCTOU limitation:** The code opens the immediate parent and target with share-read and performs validation+read on the same handle. However, a concurrent replacement between the initial path traversal and the `CreateFileW` call is not fully eliminated — the access-denial fallback path (using `READ_CONTROL` only) is diagnostic and does not provide security guarantees. The code does not claim full TOCTOU protection.

## 5. Parent and Child configuration initialization ordering

**Files:** `parent-source.ps1`, `child-source.ps1`

**Parent ordering:**
1. Config load + validation (before any field access or native ops)
2. Only after successful config load: access `$privateConfig` fields
3. Only after field access: native process/token operations

**Child ordering:** Same pattern — config validated before token operations.

**Evidence:** AST-based static checks confirm no top-level config/native use before config load. Dynamic scenario tests confirm:
- Parent valid config: config loaded (status=START present), no config failure, field consumed (reason=unexpected_user), ordering verified
- Parent invalid config: config failure reason emitted, token calls = 0
- Child valid config: config loaded, token operations occur
- Child invalid config: config failure reason emitted, token calls = 0

## 6. Native API call ordering

**Parent:** `Test-CallerPreflight` — checks identity/SID before calling `OpenProcessToken`. If identity mismatch, returns `unexpected_user` before any native token call.
**Child:** `Test-CallerPreflight` — checks identity/SID, then proceeds to `OpenProcessToken` for elevation/integrity/privilege/groups even on identity mismatch (so token calls > 0).

**Native API sequence in Child (after config validation):**
1. `OpenProcessToken` (for elevation type, integrity level, privileges, groups)
2. Token information queries

**No native API call occurs before successful config validation.** Verified by scenario tests with `OpenProcessToken` call counter.

## 7. Stable diagnostic reason codes and output sanitization

**File:** `review-artifacts/phase36-build-v1/shared-capability-parser.ps1`

**Reason codes (stable, no interpolation):**
- `config_path_not_found`, `config_open_failed`, `config_acl_*`, `config_signature_invalid`
- `unexpected_user`, `unexpected_sid`, `token_open_failed`, `elevation_type_not_full`
- `invalid_json`, `config_validation_failed`

**Sanitization:**
- Parent: PIDs, `elevation_type_not_full`, `invalid_json` replaced with generic reasons
- Child: `tokenUser='present'` instead of live SID; `restrictedList=''` instead of live SIDs
- No caller identity, user SID, capability SID, inventory paths, or fingerprints in any output/exception/diagnostic

**Verification:** Static AST checks + dynamic output scanning for synthetic value leakage.

## 8. Shared inventory parsing and separation of capability SIDs from 141-entry inventory

**File:** `review-artifacts/phase36-build-v1/shared-capability-parser.ps1`

- `Get-CapabilitySidInventory` — securely reads and validates inventory
- Three capability SIDs are identified separately from the 141-entry inventory
- Inventory fingerprint (raw hash + sorted SID-set hash) verified against config
- Wrong raw fingerprint rejected; wrong sorted fingerprint rejected
- Inventory ACL validated before reading
- No live inventory census performed in tests (synthetic fixture only)

## 9. Launcher package rebuild and component integrity

**File:** `review-artifacts/phase36-build-v1/launcher.ps1`, `build.ps1`

- Package format: `P36PKG1` (magic 7 bytes, version 1 byte, component count 4 bytes, then components)
- Each component: 4-byte name length, name, 4-byte data length, data
- SHA-256 embedded in launcher; verified at load time
- 5 components: interop.cs, shared-capability-parser.ps1, manifest.json, parent-source.ps1, child-source.ps1
- Package size: 154,140 bytes; SHA-256: `918e13945f45056b72e116c24d283d744d23250591802a12c6c8b71b3a1cc066`
- All components match standalone files byte-for-byte (verified)
- Tampered package rejected (test #59)

## 10. Synthetic test instrumentation and negative test cases

**Files:** `tests/synth-lib.ps1`, `tests/fake-interop.cs`, `tests/protocol-suite.ps1`

**Synthetic test library (`synth-lib.ps1`):**
- `New-P36SynthConfig` — generates synthetic config with test-only RSA key
- Case/key/inventory/ACL helpers
- Manifest hash helper
- Ephemeral private keys removed after test

**Fake interop (`fake-interop.cs`):**
- `P36Interop` with call counters/`CallLog`
- File methods return allowed synthetic ACLs
- Token stubs provide synthetic identity without exposing host SIDs
- Compiles under Windows PowerShell 5.1 `Add-Type`

**Protocol suite (`protocol-suite.ps1`):**
- Main suite + `-Scenario parent_valid|parent_invalid|child_valid|child_invalid`
- ~72 assertions covering all 11 test categories
- Test-mode injection: `Get-PrivateConfig -TestMode -TestPublicKey -TestConfigPath`
- Internal `TestConfigArgs` param on Parent/Child; launcher never passes it
- No env/CLI/config override

**Negative test cases:** tampered config, wrong key, empty signature, missing field, unknown field, wrong type, duplicate SIDs, invalid SID, invalid hash, unsupported version, malformed JSON, empty config, duplicate key, BOM, invalid UTF-8, unprotected DACL, missing ACEs, insufficient rights, unexpected identity, deny ACE, junction redirection, UNC path, traversal path, missing file, non-fixed volume, wrong fingerprint, tampered package, production fail-closed, invalid batch number.

## 11. Parent/Child protocol compatibility

**Files:** `parent-source.ps1`, `child-source.ps1`

- JSON Lines protocol for Parent-Child communication
- Parent spawns Child with launcher path and batch number
- Child validates config independently before token operations
- Both use shared capability parser for consistent validation
- Parent and Child each verify config signature independently
- No shared state between Parent and Child except config file (read-only)

## Critical output-contract review

### Changes investigated
- `tokenUser='present'` (was: live SID string)
- `restrictedList=''` (was: comma-separated live SIDs)

### Analysis

1. **Parent consumption of these fields:**
   - Parent reads `tokenUser` and `restrictedList` from Child's output
   - Parent validates `tokenUser` is present (non-empty) — does not parse or use the SID value
   - Parent validates `restrictedList` format but does not use individual SIDs for security decisions
   - The security-relevant checks (token-to-capability comparison) occur internally in Child

2. **Child still performs token-to-capability comparisons internally:**
   - Child's `Test-CallerPreflight` compares the current token's user SID against `expectedUserSid` from config
   - Child compares token groups against capability SIDs internally
   - These comparisons are NOT dependent on the output values
   - The output values were diagnostic only

3. **Was restricted-SID output only diagnostic?**
   - Yes. The `restrictedList` output was diagnostic evidence, not a security decision input
   - The security decision (allow/deny) is made internally by Child based on direct token inspection
   - Parent does not use `restrictedList` SIDs for any authorization decision

4. **Downstream consumers:**
   - Reports may reference these fields for audit purposes
   - No downstream security decision depends on the actual SID values
   - The sanitized values (`'present'`, `''`) preserve the presence/absence signal

5. **Test coverage:**
   - Tests verify that Child does not emit live SID values (test #10)
   - Tests verify that Parent output does not leak synthetic values (tests #66, #68)
   - Tests verify that Child output does not leak synthetic values (tests #70, #72)
   - Tests do NOT exercise the internal token-to-capability comparison logic with real tokens (platform limitation: non-elevated test user)

### Conclusion on semantic safety
- The output-contract change is **semantically safe** for security purposes: all security-relevant checks are performed internally by Child using direct token inspection, and the output fields were diagnostic only.
- **Residual uncertainty:** The internal token-to-capability comparison logic has not been exercised with real tokens in the test environment (non-elevated test user). The tests verify output sanitization but not the internal comparison logic. This is a platform limitation, not a code defect.

## Unresolved risks
1. **ACL positive path for Administrators/SYSTEM ownership:** Not testable non-elevated; policy logic tested with synthetic descriptors.
2. **TOCTOU race:** Handle-based same-open read reduces window but does not eliminate all races; no deterministic race test.
3. **Trust anchor:** Remains `$null` (fail closed); production activation requires separate step.
4. **Token-to-capability comparison:** Not exercised with real tokens in test environment.
5. **Elevation/integrity/privilege checks:** Require elevated test user; not exercised in current environment.
