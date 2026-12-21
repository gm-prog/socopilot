# Private Configuration Trust Design

## Gate 1 — Read-only investigation and architecture design

This document proposes an architecture for moving host-specific values out of
the public source code. It does not implement anything. It contains no real
host-specific values, SIDs, paths, fingerprints, or private key material.

---

## 1. Threat model and trust boundaries

### 1.1 Assets

- Host identity (user/domain-qualified name).
- User SID.
- Capability SID set (141 distinct values in the inventory).
- Capability-inventory file location.
- Raw inventory fingerprint.
- Sorted inventory fingerprint.
- Manifest canonical hash (technical digest).

### 1.2 Actors

- Public reader of the repository (anyone on GitHub).
- Unprivileged local user on the host.
- Same-user process (attacker code running as the host user).
- Local administrator.
- Attacker with a modified executable or source tree.
- Attacker with physical access / offline disk access.

### 1.3 Trust boundaries

We distinguish five levels of protection. A design that only addresses the
lower levels must not be described as addressing the higher ones.

1. Accidental public disclosure prevention: keep values out of Git. Achieved by
   moving values to a local file. Does NOT protect against anyone who can read
   the local file.
2. Protection against unprivileged modification: file ACLs restrict write
   access to the owner/administrators. Protects against other unprivileged
   users on the same machine.
3. Protection against same-user modification: requires integrity protection
   that does not depend on the same user's credentials (e.g., a signature
   verified against a key the user cannot write). DPAPI alone does NOT provide
   this, because DPAPI keys are tied to the user profile and any process
   running as that user can call DPAPI unprotect.
4. Protection against local administrator modification: requires a key or
   trust anchor the administrator does not control (e.g., a hardware-backed
   key, a remote signing service, or an OS-protected secret). ACLs do not
   provide this, because an administrator can take ownership and change ACLs.
5. Protection against a maliciously modified executable or source tree:
   requires that the verification key or logic cannot be replaced by the
   attacker. If the attacker can modify the executable, no client-side check
   is trustworthy. This level needs code signing / OS-level enforcement and
   is out of scope for this design unless stated.

### 1.4 Non-goals

- This design does not protect against a malicious local administrator or a
  modified executable. It states this limitation explicitly.
- This design does not introduce a new runtime dependency.

---

## 2. Configuration categories (field names only)

The private configuration file holds the following fields. No values are shown.

Required fields:
- `expectedCallerIdentity` — user/domain-qualified identity string.
- `expectedUserSid` — user SID string.
- `expectedCapabilitySids` — array of capability SID strings.
- `capabilityInventoryPath` — local file system path to the capability inventory.
- `expectedRawInventoryHash` — 64-hex SHA-256 of the raw inventory file bytes.
- `expectedSortedInventoryHash` — 64-hex SHA-256 of the sorted SID set.

Additional runtime values (discovered during data-flow audit):
- `expectedIntegritySid` — well-known integrity SID (currently High). Could be
  kept as a constant since it is not host-specific, but including it in config
  allows central management.
- `expectedAdminGroupSids` — well-known admin group SIDs. Not host-specific;
  could remain constants.
- `manifestCanonicalHash` — technical digest of the manifest. Not host-specific;
  could remain a constant or move to config for central management.

Fields that remain constants (not host-specific, not secret):
- PowerShell 5.1 Desktop requirement.
- Approved manifest bands and counts.
- Excluded PID list.
- Structural counts (10, 129, 141) — these are inventory-derived but not
  identity; could move to config for flexibility.

---

## 3. Architecture alternatives

### 3.1 Alternative A — Local configuration file protected by Windows ACLs

Description: A JSON file outside the repository (e.g., under a fixed local
path) containing all host-specific values. Read access restricted to the
running user and administrators via NTFS ACLs.

- Who can create/modify: the owner and administrators (by ACL).
- Who can read: the owner and administrators.
- Parent/Child authentication: both read the same file path and compare values.
- Tampering detection: none beyond ACLs. An administrator or same-user
  process can edit the file undetected.
- Missing/malformed: fail closed (operation stops).
- Rotation: manual file replacement.
- Provisioning: manual or scripted file creation.
- Compatibility: Windows PowerShell 5.1 x64, no new dependency.
- Trust level achieved: levels 1 and 2 only. Does NOT protect against
  same-user or administrator modification.

### 3.2 Alternative B — Configuration file with an independently verifiable digital signature

Description: A JSON configuration file (may be stored anywhere, including in
the repository as a signed blob) accompanied by a digital signature over a
canonical serialization. The public verification key is embedded in the
executable or a trusted location. The private signing key is held by a trusted
signing authority.

- Who can create/modify: only the holder of the private signing key.
- Who can read: anyone (if the config is public) or restricted by ACLs (if
  local). Confidentiality is separate from integrity.
- Parent/Child authentication: both verify the signature using the embedded
  public key before trusting any field.
- Tampering detection: signature verification fails on any modification.
- Missing/malformed: fail closed.
- Rotation: issue a new signed config; old config expires via an embedded
  validity window or key rotation.
- Provisioning: a trusted provisioning step signs the config.
- Compatibility: requires a signature verification implementation. Windows
  PowerShell 5.1 has access to .NET `RSACryptoServiceProvider` and
  `X509Certificates` in the framework, so no new dependency is needed if
  RSA + SHA-256 is used. Certificate infrastructure is NOT assumed to exist.
- Trust level achieved: levels 1, 2, 3 (if the signing key is not available to
  the same user). Level 4 only if the signing key is held outside the
  administrator's reach. Level 5 never (executable can be replaced).

### 3.3 Alternative C — DPAPI-protected configuration

Description: A configuration file whose contents are encrypted with Windows
DPAPI (user scope or machine scope). Stored locally.

- Who can create/modify: any process running as the user (DPAPI unprotect is
  available to the same user). Modification is possible if the attacker
  re-encrypts tampered content with DPAPI.
- Who can read: the user (and administrators with profile access).
- Parent/Child authentication: both call DPAPI unprotect and parse the result.
- Tampering detection: none. DPAPI provides confidentiality, not integrity.
  An attacker running as the same user can decrypt, modify, and re-encrypt.
- Missing/malformed: fail closed.
- Rotation: re-encrypt with DPAPI.
- Provisioning: manual or scripted encryption.
- Compatibility: Windows PowerShell 5.1 x64, .NET DPAPI available, no new
  dependency.
- Trust level achieved: levels 1 and 2 (confidentiality from other users). Does
  NOT achieve level 3 or above. DPAPI alone must not be treated as proof of
  integrity.

### 3.4 Alternative D — Trusted provisioning mechanism

Description: A provisioning step (run once, possibly interactively by an
administrator or a separate trusted process) creates the configuration file,
applies ACLs, and optionally signs it. The runtime only reads and verifies.

- Who can create/modify: only the provisioning process/actor.
- Who can read: as configured by the provisioning step.
- Parent/Child authentication: runtime verifies the provisioned artifact.
- Tampering detection: depends on whether signing is used (combine with B).
- Missing/malformed: fail closed.
- Rotation: re-run provisioning.
- Provisioning: explicit, documented, one-time or on-change.
- Compatibility: PowerShell 5.1 x64.
- Trust level achieved: depends on combination with A/B/C. Provisioning alone
  without signing achieves levels 1-2.

### 3.5 Comparison summary

| Criterion | A (ACL file) | B (signed) | C (DPAPI) | D (provisioning) |
|---|---|---|---|---|---|
| Prevents accidental disclosure | Yes | Yes | Yes | Yes |
| Protects vs unprivileged modification | Yes | Yes (via signature) | Partial (ACLs) | Yes (via ACLs) |
| Protects vs same-user modification | No | Yes (if key not user-accessible) | No | No (unless combined with B) |
| Protects vs administrator modification | No | Partial (if key external) | No | No |
| Protects vs modified executable | No | No | No | No |
| Integrity verification | None | Strong | None | None |
| Confidentiality | No | Optional (ACLs) | Yes | As configured |
| New dependency | None | None (.NET built-in) | None | None |
| Operational complexity | Low | Medium (key custody) | Low | Medium |

---

## 4. Recommended design

Recommendation: Combine Alternative B (digital signature over canonical JSON)
with Alternative D (trusted provisioning) and Alternative A (ACLs for
confidentiality). Specifically:

1. The configuration is a JSON file stored at a fixed local path outside the
   repository.
2. The file is signed (RSA + SHA-256) over a canonical serialization. The
   signature is stored alongside or embedded in the file (e.g., a
   `signature` field, or a separate `.sig` file).
3. The public verification key is embedded in the (package) source as a
   constant. The private signing key is held by the provisioning authority and
   is never shipped.
4. ACLs restrict read/write access to the owner and administrators, providing
   confidentiality for the host-specific values.
5. A provisioning step (Alternative D) creates and signs the file. Runtime
   code only reads and verifies.

Rationale:

- Alternative A alone fails level 3 (same-user modification). A same-user
  attacker could edit the JSON and the runtime would trust it.
- Alternative C (DPAPI) does not provide integrity and must not be presented
  as doing so.
- Alternative B provides integrity against same-user modification, provided
  the signing key is not available to that user. It does not protect against
  an administrator or a modified executable, and this limitation is stated.
- Alternative D provides a clear, repeatable provisioning path and separates
  creation (privileged) from consumption (unprivileged runtime).

If no signing key infrastructure can be established in the deployment
environment, the design degrades to Alternative A (ACLs only) with an explicit
statement that same-user and administrator tampering are not detected. The
task's stated rule applies: "If no trustworthy architecture can be established
from the available environment, state what provisioning or trust assumption is
missing." The missing assumption is: a trusted signing key (private key) held
by an authority that is not the runtime user and not a local administrator on
the target machine, plus a decision on where the public verification key lives
(embedded in the package vs. a separate trusted store).

### 4.1 Trusted signing authority

- The signing authority is the party that provisions the host. This could be
  the developer/administrator who knows the host's real values.
- Private-key custody: the private key is generated and stored by the
  provisioning authority, outside the target machine if possible (e.g., on a
  build/provisioning workstation or a hardware token). It is never shipped in
  the package or stored on the target machine.
- Public-key verification location: embedded as a constant in the (package)
  source code or in a trusted configuration embedded in the package. This
  mirrors the existing pattern of embedding `$EXPECTED_MANIFEST_HASH`.
- Signature format: RSA-SHA256 (PKCS#1 v1.5 or PSS). Use .NET
  `RSACryptoServiceProvider` / `RSA` with SHA-256. No new dependency.
- Canonical serialization: sorted JSON keys, no extra whitespace, UTF-8
  encoding, matching the existing strict JSON parsing behavior. The signature
  covers the canonical bytes of the configuration object (excluding the
  `signature` field itself).
- Expiration/rotation: include a `version` or `issuedAt` field. On rotation,
  provision a new signed file. Old files remain valid unless an expiration
  check is added (optional, recommended).

### 4.2 What the design does NOT invent

- No existing PKI or certificate infrastructure is assumed.
- No HSM or hardware-backed key is assumed. If available, it strengthens
  level 4.
- No remote signing service is assumed.

---

## 5. Configuration schema (field names only)

```json
{
  "version": 1,
  "issuedAt": "<ISO-8601 timestamp>",
  "expectedCallerIdentity": "<string>",
  "expectedUserSid": "<string>",
  "expectedCapabilitySids": ["<string>", "..."],
  "capabilityInventoryPath": "<string>",
  "expectedRawInventoryHash": "<64-hex>",
  "expectedSortedInventoryHash": "<64-hex>",
  "signature": "<base64 RSA-SHA256>"
}
```

Additional optional fields (field names only):
- `expectedIntegritySid`
- `expectedAdminGroupSids`
- `manifestCanonicalHash`

Validation rules for the schema are in section 7.

---

## 6. Provisioning and verification flow

### 6.1 Provisioning (trusted step, run once or on change)

1. Collect the host-specific values (identity, SID, capability SIDs, inventory
   path, inventory hashes).
2. Build the JSON object with the schema above.
3. Canonicalize (sorted keys, compact, UTF-8).
4. Sign with the private key (RSA-SHA256).
5. Write the file to the fixed local path.
6. Apply ACLs: grant read to the runtime user and administrators; deny write
   to everyone except the provisioning authority.
7. Record the provisioning event in a local log (without values).

### 6.2 Runtime verification (Parent and Child, identical)

1. Locate the configuration file at the fixed path.
2. Fail closed if missing, empty, unreadable, or wrong ACL/owner.
3. Read raw bytes; verify UTF-8 validity.
4. Parse JSON strictly (duplicate keys rejected, unknown fields rejected).
5. Verify the signature against the embedded public key over the canonical
   serialization.
6. Validate every field (types, formats, hashes, path constraints).
7. Only after all checks pass, use the values for preflight.
8. Missing or untrusted configuration stops the operation before any
   native process/token inspection.

Parent and Child must enforce the same trust and validation model. They load
the configuration independently (no passing of config values via command line
or environment variables) to avoid leakage and tampering in transit.

---

## 7. Fail-closed validation rules

Missing configuration:
- File not found -> fail closed, stop before token inspection.

Empty configuration:
- Zero-byte or whitespace-only file -> fail closed.

Invalid UTF-8:
- Decoding error -> fail closed.

Malformed JSON:
- Parse failure -> fail closed.

Duplicate JSON keys:
- Reject (existing strict parser behavior preserved).

Unknown or missing fields:
- Missing required field -> fail closed.
- Unknown field -> fail closed (strict schema).

Wrong types:
- Type mismatch -> fail closed.

Duplicate capability SIDs:
- If `expectedCapabilitySids` contains duplicates -> fail closed.

Invalid SID formats:
- Any SID not matching `^S-\d+-\d+(-\d+)+$` -> fail closed.

Invalid or unexpected inventory hashes:
- `expectedRawInventoryHash` / `expectedSortedInventoryHash` must be 64-hex.
  Mismatch with computed values at runtime -> fail closed.

Nonexistent inventory path:
- `capabilityInventoryPath` must exist and be a regular file -> fail closed.

Network or UNC path where local storage is required:
- If the inventory must be local, reject UNC paths (`\\server\share`) and
  network-mapped paths -> fail closed.

Reparse points or symbolic links:
- Reject reparse points / symlinks for the inventory path and the config file
  (to prevent redirection attacks) -> fail closed.

Incorrect owner or ACL:
- If the config file owner is not the expected owner, or ACLs are too permissive
  -> fail closed (Alternative A/C checks).

Invalid or missing signature:
- Signature verification failure -> fail closed (Alternative B).

Stale or mismatched configuration:
- Version mismatch or expired `issuedAt` (if expiration enabled) -> fail closed.

Parent/Child configuration disagreement:
- Each loads its own copy; if they differ, the checks fail independently.
  No cross-process config passing.

Additional fail-closed rules:
- Configuration loading must occur before any native process/token operation.
- No fallback to hard-coded values.
- No silent skip of checks.
- No acceptance of unverified configuration.

---

## 8. Logging and disclosure controls

- Never log the configuration values (identity, SID, paths, hashes).
- Never include them in exception messages, trace JSON, CLIXML, or child
  arguments.
- On failure, emit only a reason code (e.g., `config_missing`,
  `config_signature_invalid`, `config_acl_invalid`). Do not echo the live value
  in the reason string (fix the existing `unexpected_user_$($identity.Name)`
  pattern).
- Process command-line arguments must carry only batch number and capability
  inventory (compressed), as today. No config values.
- The restricted SID list in JSONL records (`restrictedList`) is a live
  process-token value, not a configured value. It is disclosed by design in
  the current protocol. If this is a concern, it should be hashed or omitted in
  a future protocol change (not required by this gate).
- Manifest and package integrity hashes (technical digests) are not sensitive
  and may appear in logs.

---

## 9. Synthetic regression-test plan

All public tests must use synthetic identities, SIDs, paths, and inventory
fingerprints generated independently of the real host. No real host inventory
or process tokens.

Test categories:

1. Valid synthetic configuration: a signed, ACL-correct config with synthetic
   values passes all checks.
2. Missing configuration: file absent -> fail closed before token inspection.
3. Empty configuration: zero bytes -> fail closed.
4. Malformed JSON: parse error -> fail closed.
5. Duplicate JSON keys: rejected.
6. Unknown/missing fields: rejected.
7. Wrong types: rejected.
8. Duplicate capability SIDs: rejected.
9. Invalid SID formats: rejected.
10. Wrong raw inventory fingerprint: rejected.
11. Wrong sorted fingerprint: rejected.
12. Nonexistent inventory path: rejected.
13. Network/UNC inventory path: rejected.
14. Reparse point / symlink path: rejected.
15. Wrong owner or ACL: rejected.
16. Invalid/missing signature: rejected.
17. Stale/mismatched configuration: rejected.
18. Parent/Child configuration mismatch: both fail independently.
19. Configuration loading before native operations: verify no OpenProcess/
    OpenProcessToken call occurs before config validation.
20. No sensitive values in logs/traces/exceptions/child args: scan output.
21. Launcher integration and package rebuild: signed config provisioned and
    verified end-to-end in a synthetic environment.
22. Regression compatibility with strict parser: duplicate-key detection
    preserved.

Files to cover:
- `child-source.ps1` (preflight, config loading).
- `parent-source.ps1` (preflight, config loading).
- `shared-capability-parser.ps1` (inventory path, hashes).
- `launcher.ps1` (package integrity, component loading).
- Synthetic test harness (new, using `tests/synth-lib.ps1` patterns).

---

## 10. Compatibility and migration risks

- Windows PowerShell 5.1 x64: all proposed verification uses built-in .NET
  (RSA, SHA-256, ACL APIs). No new dependency.
- Existing Parent/Child protocol: unchanged. Config is loaded locally by each
  side; no protocol change needed.
- Existing strict JSON parsing: preserved (duplicate-key detection).
- Existing identity/capability preflight guarantees: preserved; values move
  from constants to config but checks remain.
- Existing package integrity checks: preserved; manifest hash stays a
  technical digest.
- Launcher component validation: preserved.
- Fail-closed ordering: config validation added before token inspection.
- Synthetic test coverage: extended, not reduced.
- Migration risk: existing deployments have no config file. The first run
  after migration will fail closed until provisioning is performed. This is
  intended (fail closed) but must be documented in migration notes.
- Migration risk: if signing key is unavailable, design degrades to ACL-only
  (levels 1-2). Must be disclosed.

---

## 11. Unresolved assumptions and decisions requiring user approval

1. Signing key availability: Is there a trusted party willing to hold and
   protect a private signing key for the deployment environment? If not, the
   design degrades to ACL-only (Alternative A) and same-user tampering is not
   detected.
2. Public key location: Embed in package source (mirroring manifest hash) or
   in a separate trusted store? Embedding is simpler but requires a package
   rebuild to rotate.
3. Configuration file path: Fixed path vs. configurable? Fixed is simpler and
   matches the current inventory path pattern. Configurable adds flexibility
   but risks path injection.
4. Expiration: Should configs expire? Recommended but optional. If enabled,
   provisioning must be repeatable.
5. Whether to include the well-known SIDs (integrity, admin groups) in config
   or keep as constants. Recommendation: keep as constants (not host-specific).
6. Whether to hash or omit the restricted SID list in JSONL output. Not
   required by this gate; flagged for future protocol review.
7. Whether the capability structural counts (10, 129, 141) should be
   configurable or fixed. Recommendation: keep fixed (they are inventory
   invariants).

---

## 12. Summary

This design moves all host-specific values (identity, user SID, capability
SIDs, inventory path, inventory fingerprints) into a signed, locally stored
configuration file. Integrity is provided by RSA-SHA256 signature verification
against an embedded public key, with ACLs providing confidentiality. Parent
and Child load and verify independently, before any native token operation.
All validation is fail-closed. No new runtime dependency is introduced. The
design does not protect against a malicious administrator or a modified
executable, and this limitation is stated explicitly.
