# SOCoPilot Phase 3.6 — Phase C Deterministic Signature Canonicalization Audit

**Audit type:** Read-only source and security audit  
**Date:** 2026-12-22  
**Branch audited:** `fix/phase36-parent-jsonl-exact-case-20261222`  
**HEAD audited:** `7cc7992ee1b63d5d1dac375ee1ed808b3ab22964`  
**Known base:** `b22595f3e7c13769dc130e74bd604e5cae131add`

No implementation was performed. No tests, builders, decoders, provisioning scripts, Parent, or Child were run. No real identity, inventory, process, or token information was accessed.

## A. Executive assessment

**Partially implemented.**

The production Parent and Child verifiers share one canonicalization function. Synthetic provisioning has a separate, similar function. Both produce UTF-8 bytes and exclude `signature`. However, deterministic canonicalization is **not demonstrably established as an independent, testable contract**:

- The exact byte format is defined only by Windows PowerShell 5.1 `ConvertFrom-Json` -> `ConvertTo-Json` behavior. No canonicalization specification or fixed byte vectors exist.
- Synthetic provisioning uses a different sort operation from production.
- Numeric and nested-value behavior depends on CLR deserialization and serialization behavior, not on an explicit rule.
- The launcher package and `SHA256SUMS` do not match HEAD. The packaged runtime appears to predate later fixes.
- Existing execution evidence belongs to an earlier commit and package format, not HEAD.

## B. Git and provenance

| Item | Result |
|---|---|
| Branch | `fix/phase36-parent-jsonl-exact-case-20261222` |
| HEAD | `7cc7992ee1b63d5d1dac375ee1ed808b3ab22964` |
| Known base | `b22595f3e7c13769dc130e74bd604e5cae131add` |
| Base is ancestor of HEAD | Yes |
| Commit containing strict version-type correction | `7cc7992ee1b63d5d1dac375ee1ed808b3ab22964` |
| Commits after known base | Only `7cc7992` |
| Files changed by `7cc7992` | `shared-capability-parser.ps1`, `tests/protocol-suite.ps1` |
| Staged changes | None |
| Unstaged changes | None |
| Untracked files | None |
| Ignored Phase 3.6 artifacts | None found |
| Merge/rebase indicators | None |
| Upstream tracking | None configured |

**Provenance concern:** `launcher.ps1` was last changed at `927dd33`. Later commits changed `shared-capability-parser.ps1`, `parent-source.ps1`, and `json-strict-parser.ps1`. `SHA256SUMS` was not updated after those changes. A read-only `sha256sum -c SHA256SUMS` check reported failures for `parent-source.ps1`, `shared-capability-parser.ps1`, `json-strict-parser.ps1`, and `tests/protocol-suite.ps1`. The launcher payload was not decoded because decoders were prohibited. Static Git evidence shows the packaged runtime predates the version guard and strict-parser fixes at HEAD.

## C. Canonicalization contract inventory

No dedicated canonicalization contract document was found. Expected behavior comes from the task handoff and Phase 3.6 reports.

| Property | Required canonical behavior | Production implementation | Parent/Child parity | Test-vector evidence | Finding |
|---|---|---|---|---|---|
| Top-level property ordering | Deterministic total order | Allowed fields minus `signature`, sorted with `List[string].Sort(StringComparer.Ordinal)`; only present fields are copied | Same shared function | No fixed expected-byte vector | Implemented with Ordinal in production |
| Nested property ordering | Deterministic | No nested-key sorting. `ConvertTo-Json` preserves source/object property order | Same shared function | No nested canonicalization vector | Gap. Current schema has no accepted nested object fields |
| String escaping | One representation per accepted string | Implicit Windows PowerShell 5.1 `ConvertTo-Json` behavior. It escapes HTML-significant `& ' < >` as `\uXXXX`, plus quotes, backslashes, and control characters. No documented custom escape rule | Same serializer | Strict-parser escape tests exist; no canonical byte tests | Implicit, not specified |
| Unicode | Deterministic UTF-8 representation | Decoded strings are serialized by 5.1 `ConvertTo-Json`; non-ASCII is generally emitted as raw characters, then UTF-8 encoded. Strict parser rejects unpaired surrogates and invalid UTF-8 | Same serializer | Parser tests cover valid Unicode/surrogate pairs; no config canonical byte vector | Deterministic within one runtime, but no cross-implementation contract |
| Numeric representation | Defined lexical rule | Post-`ConvertFrom-Json` CLR values are reserialized. JavaScriptSerializer uses invariant culture formatting. Type depends on JavaScriptSerializer numeric parsing | Same function | Version rejection tests exist; no expected canonical-byte/digest test | Type-dependent, not a fixed lexical canonical form |
| Array ordering | Preserve order | Array values are copied unchanged; no sorting in canonicalizer | Same function | SID cardinality tests; no order-preservation byte vector | Preserved, but untested as canonical bytes |
| Encoding | Fixed UTF-8 without BOM | Input: strict UTF-8, BOM explicitly rejected. Canonical bytes: `[System.Text.Encoding]::UTF8.GetBytes($canonicalJson)`, which emits no BOM | Same function | BOM and invalid UTF-8 rejection tests exist | Implemented |
| Signature-field exclusion | Exclude exact signature field only | Iterates fixed allowed field list, excludes element `signature`; actual field names are validated with Ordinal set checks; required signature is exact lowercase | Same function | Empty/missing signature tests exist | Correct in effect |
| Culture independence | Canonical bytes invariant under culture | Production sort is Ordinal. Number formatting is invariant per JavaScriptSerializer. Synthetic sort is `Sort-Object` (`CurrentCultureIgnoreCase`) | Production Parent/Child same; synthetic differs | No culture test | Production appears culture-independent; synthetic is not contractually culture-independent |

## D. Actual call paths

### Synthetic signing and provisioning path

```text
tests/synth-lib.ps1 New-P36SynthConfig
    -> builds ordered synthetic config hashtable
    -> Get-P36SynthConfigCanonicalBytes
         -> P36SynthAllowedFields
         -> Where-Object { $_ -ne 'signature' }
         -> Sort-Object                         (culture-sensitive, case-insensitive)
         -> ordered dictionary of present fields
         -> ConvertTo-Json -Compress -Depth 10  (Windows PowerShell 5.1 JavaScriptSerializer)
         -> [Text.Encoding]::UTF8.GetBytes(...) (UTF-8 without BOM)
    -> RSA.SignData(bytes, SHA256, PKCS1)
    -> Base64 signature inserted into config
    -> Write-P36SynthConfigFile
         -> ConvertTo-Json -Depth 10 -Compress  (file property order not sorted)
         -> UTF-8 without BOM file write
```

Test-only third copy: `tests/protocol-suite.ps1` lines 505-512 reconstructs canonical bytes for raw version cases with the same `Sort-Object` pattern and signs them.

### Production verification path

```text
launcher.ps1
    -> verifies package SHA-256 over decompressed package
    -> decodes P36PKG2 payload
    -> passes PackageStrictJsonParserSource and PackageSharedParserSource

Parent or Child
    -> dot-sources strict parser and shared parser from supplied source strings
    -> Get-PrivateConfig (shared-capability-parser.ps1)
         1. trust-anchor check; production anchor is $null -> fail closed
         2. config directory path/ACL validation
         3. SecureReadFile(configPath)
         4. config file ACL validation
         5. empty / UTF-8 BOM / strict UTF-8 checks
         6. Get-P36StrictJsonValidation -Json $text
              -> duplicate-key rejection before ConvertFrom-Json
              -> malformed rejection
              -> root must be object
         7. $obj = $text | ConvertFrom-Json
         8. allowed-field check (Ordinal HashSet)
         9. required-field check (Ordinal HashSet)
        10. signature field must be non-empty string
        11. canonical object construction:
              P36_CONFIG_ALLOWED_FIELDS minus 'signature'
              -> List[string].Sort(Ordinal)
              -> copy only present fields from $obj
        12. ConvertTo-Json -Compress -Depth 10
        13. UTF8.GetBytes(canonicalJson)
        14. Base64 decode signature
        15. VerifyData(canonicalBytes, sigBytes, SHA256, PKCS1)
        16. only after signature verification: version exact Int32/Int64 check,
              version == 1, SID, array, path, hash, optional-field validation
        17. build fresh result hashtable (does not include signature)
    -> Parent/Child consume validated result
```

Parent and Child both call the same `Get-PrivateConfig` function from the same shared parser source. The valid object consumed downstream is a new result hashtable built after full validation, not the raw parsed object.

## E. Exact-byte findings

| Item | Finding |
|---|---|
| Exact encoding | UTF-8 without BOM. Input uses strict `UTF8Encoding($false, $true)` and explicitly rejects `EF BB BF`. Canonical bytes use `[System.Text.Encoding]::UTF8.GetBytes($canonicalJson)`. |
| Exact sorting operation | Production: `List[string].Sort([System.StringComparer]::Ordinal)` over fixed allowed field names minus `signature`. Synthetic: `Sort-Object` over the allowed list minus `signature`. |
| Exact serializer | Windows PowerShell 5.1 `ConvertTo-Json -Compress -Depth 10`, implemented by .NET Framework `JavaScriptSerializer`. This is not RFC 8785/JCS and has 5.1-specific escaping, including `\u0027` for `'`, `\u003c` for `<`, `\u003e` for `>`, and `\u0026` for `&`. |
| Exact signature exclusion | Production loops over fixed `P36_CONFIG_ALLOWED_FIELDS` and skips only `signature`. Synthetic loops over `P36SynthAllowedFields` and skips only `signature`. Actual config field names are restricted by Ordinal set checks; case variants are rejected as unknown or duplicate. |
| Exact bytes passed to sign/verify | Both use the bytes returned by the equivalent expression `[System.Text.Encoding]::UTF8.GetBytes((canonicalObject | ConvertTo-Json -Compress -Depth 10))`. Signing uses `RSA.SignData(..., SHA256, Pkcs1)`. Verification uses `RSA.VerifyData(..., SHA256, Pkcs1)`. |
| Divergence among Parent, Child, synthetic | Parent and Child have no canonicalization divergence: same shared function. Synthetic has a different sort operation and a separate implementation. Under common cultures and the current 11 ASCII field names, the resulting order is likely the same, but this is incidental. |

Safe synthetic illustrative shape only:

```text
{"capabilityInventoryPath":"C:\\synth\\inventory.json","expectedAdminGroupSids":[...],"expectedCallerIdentity":"SYNTHHOST\\synthuser",..., "version":1}
```

Exact byte output was not generated or verified during this audit.

## F. Defects and gaps

### F1 - No authoritative canonicalization contract; serializer is implicit - High

- **File and lines:** `shared-capability-parser.ps1` 394-406; `tests/synth-lib.ps1` 159-167
- **Function:** `Get-PrivateConfig`, `Get-P36SynthConfigCanonicalBytes`
- **Problem:** Canonical bytes are defined by Windows PowerShell 5.1 `ConvertFrom-Json`/`ConvertTo-Json` behavior, not by a documented canonical JSON specification.
- **Synthetic example:** String value `SYNTHHOST\o'brien` is emitted with the 5.1-specific `\u0027` escape by production serialization. An independent serializer that emits `'` directly produces different signed bytes.
- **Expected:** A documented contract that specifies field order, recursive sorting, string escaping, numeric form, array behavior, encoding, and signature exclusion.
- **Actual apparent behavior:** Behavior is implicit in the current runtime library.
- **Status:** Statically established for the implementation; exact byte outputs not runtime-verified here.
- **Security impact:** Independent provisioning or verification implementations cannot reliably produce the same authenticated bytes. Future runtime or library changes can silently change canonical bytes.
- **Smallest remediation:** Define and freeze one canonicalization contract, including explicit escaping and numeric rules, before implementing changes.

### F2 - Packaged launcher and checksums are stale at HEAD - High

- **File and lines:** `launcher.ps1` (unchanged since `927dd33`); `SHA256SUMS`; changed files after `927dd33`
- **Function:** Launcher package payload and checksum manifest
- **Problem:** `SHA256SUMS` fails for four tracked files. `launcher.ps1` was not rebuilt after later changes to the shared parser, strict parser, and Parent source. The packaged runtime therefore appears to lack the strict version-type correction and later strict-parser fixes.
- **Synthetic example:** HEAD standalone parser rejects `{"version":"1",...}` with `config_wrong_type`; the launcher payload from `927dd33` is statically inferred to contain the older coercion path. Payload bytes were not decoded because decoding was prohibited.
- **Expected:** Launcher payload, component files, and checksum manifest match the reviewed commit.
- **Actual apparent behavior:** Component files and checksum manifest differ from launcher build provenance.
- **Status:** Static inference from Git history and checksum check; exact payload bytes unverified.
- **Security impact:** Reviewed source and executed runtime source may differ. Phase B correction may not be active in the packaged artifact.
- **Smallest remediation:** Rebuild the package and checksum manifest from approved HEAD, then verify byte-for-byte.

### F3 - Synthetic signer uses a different sort rule - Medium

- **File and lines:** `tests/synth-lib.ps1` 159-167; `shared-capability-parser.ps1` 394-406
- **Function:** `Get-P36SynthConfigCanonicalBytes` vs `Get-PrivateConfig`
- **Problem:** Synthetic signer uses `Sort-Object` (`CurrentCultureIgnoreCase`); production verifier uses `StringComparer.Ordinal`.
- **Synthetic example:** Current field names happen to sort identically in common cultures. Adding a case-variant or Unicode field name, or running under a different culture, can produce different order.
- **Expected:** Both signer and verifier use the same Ordinal sort or one shared canonicalizer.
- **Actual apparent behavior:** Two independent implementations with different comparer contracts.
- **Status:** Statically established.
- **Security impact:** Test provisioning is not independently authoritative and can mask canonicalization defects.
- **Smallest remediation:** Use one shared canonicalization function for production and provisioning, or use Ordinal comparison in the synthetic helper.

### F4 - Numeric canonicalization is type-dependent and occurs before schema type validation - Medium

- **File and lines:** `shared-capability-parser.ps1` 394-430
- **Function:** `Get-PrivateConfig`
- **Problem:** Canonicalization runs before the version type guard and other schema checks. Output depends on JavaScriptSerializer numeric parsing and CLR formatting. No explicit rules exist for negative zero, exponent forms, large integers, overflow, or Infinity/NaN.
- **Synthetic example:** Raw `{"version":1}`, `{"version":1.0}`, `{"version":1e0}`, and `{"version":92233720368547758070}` can take different parse/format paths. Exact canonical text for each was not runtime-verified here.
- **Expected:** Defined numeric normalization or explicit rejection before canonical bytes are accepted.
- **Actual apparent behavior:** Canonical bytes are produced for parser-accepted numeric forms, then version type is checked.
- **Status:** Statically established for ordering and type dependence; exact output values suspected pending runtime check.
- **Security impact:** Cross-implementation mismatch and unclear boundary between signature failure and schema failure. Phase B exact type guard is preserved in standalone HEAD source, but it executes after signature verification.
- **Smallest remediation:** Specify accepted numeric forms and validate allowed field types before building accepted canonical bytes.

### F5 - Nested objects are not canonically ordered - Medium

- **File and lines:** `shared-capability-parser.ps1` 394-406
- **Function:** `Get-PrivateConfig`
- **Problem:** Top-level keys are sorted; nested object keys are not. `ConvertTo-Json` preserves source property order. Current accepted schema has no nested object fields, so accepted configs avoid this path, but the parser accepts nested JSON and canonicalization runs before full type rejection.
- **Synthetic example:** A signed field containing `{"b":1,"a":2}` versus `{"a":2,"b":1}` would produce different canonical bytes if such a field became allowed.
- **Expected:** Either reject nested objects for allowed fields or define recursive key ordering.
- **Actual apparent behavior:** Nested order is source-order dependent.
- **Status:** Statically established; current schema impact limited.
- **Security impact:** Future schema expansion could break determinism silently.
- **Smallest remediation:** Explicitly constrain accepted field value shapes or define recursive canonical order.

### F6 - No independent fixed known-answer test vectors - Medium

- **File and lines:** `tests/synth-lib.ps1` 159-203; `tests/protocol-suite.ps1` 499-519
- **Function:** Synthetic signing helpers and raw-version cases
- **Problem:** No fixed expected canonical bytes, byte length, or SHA-256 digest exists for the configuration canonical form. Tests verify sign/verify round trips using the same runtime serializer. The raw-version test uses a third inline canonicalization copy.
- **Synthetic example:** A test signs a config with `Get-P36SynthConfigCanonicalBytes`, then verifies with `Get-PrivateConfig`. Both use the same 5.1 serializer, so a wrong but mutually consistent escaping rule would still pass.
- **Expected:** Fixed inputs with independently established expected bytes, byte length, and SHA-256. Coverage should include escapes, non-ASCII, arrays, numeric boundaries, nested data, and signature exclusion.
- **Actual apparent behavior:** Only self-consistency round-trip tests exist.
- **Status:** Statically established.
- **Security impact:** Canonical contract drift and cross-implementation incompatibility are not detectable.
- **Smallest remediation:** Add independent known-answer vectors with fixed expected bytes and digests.

### F7 - Duplicate-key detection uses OrdinalIgnoreCase - Low

- **File and lines:** `json-strict-parser.ps1` 98-110
- **Function:** `JsonStrict-ParseValue`
- **Problem:** Duplicate detection uses `StringComparer.OrdinalIgnoreCase`. It runs before `ConvertFrom-Json` and catches escaped-equivalent keys after decoding, but treats case variants as duplicates rather than distinct keys.
- **Synthetic example:** `{"Name":1,"name":2}` returns `duplicate_key`.
- **Expected:** The documented parser contract says decoded keys are compared with ordinal case-insensitive equality, so this matches the reported design. It differs from strict ordinal JSON semantics.
- **Actual apparent behavior:** Case-variant keys are rejected.
- **Status:** Statically established. Not a signature bypass.
- **Security impact:** Low. It fails closed and reduces ambiguity from PowerShell case-insensitive property access.
- **Smallest remediation:** Confirm and document whether case-insensitive duplicate rejection is intentional for config and JSONL.

### F8 - Test coverage gaps and evidence not at HEAD - Low/Medium

- **File and lines:** `tests/protocol-suite.ps1`; `CORRECTIVE_TEST_EVIDENCE.md`; `TEST_EVIDENCE.md`
- **Problem:** Missing or unexecuted tests include malformed Base64 signature, whitespace-equivalent JSON, reordered input properties, escaped/Unicode string canonical equivalence, array order canonical bytes, numeric canonical byte vectors, culture variation, and canonical byte tamper. The reported 72 passing assertions belong to earlier commit `577ea88` and package `P36PKG1`, not HEAD.
- **Synthetic example:** No test asserts that `{"a":1}` and whitespace-expanded JSON produce identical canonical bytes.
- **Expected:** Current-HEAD execution evidence for Phase C requirements.
- **Actual apparent behavior:** Current reports explicitly state suite execution is pending; handoff says helpers access real Windows identity and filesystem security descriptors.
- **Status:** Established from reports and suite source.
- **Security impact:** Cannot claim Phase C or Phase B integration passed at HEAD.
- **Smallest remediation:** Run the focused canonicalization and signature tests under Windows PowerShell 5.1 at HEAD with safe synthetic inputs.

**Freshness note:** `issuedAt` is an allowed signed string field if present, but it is not parsed or freshness-checked. The signed configuration can be replayed while ACL and signature remain valid. Production trust anchor remains `$null` and fails closed with `config_trust_anchor_unconfigured`.

## G. Test evidence matrix

| Requirement | Test name | File | Exists? | Execution evidence? | Gap |
|---|---|---|---|---|---|
| Top-level ordering | No direct canonical-byte assertion; valid signed config tests rely on current order | `tests/protocol-suite.ps1` | Indirect only | 72 assertions reported at `577ea88`, not HEAD | No fixed ordering vector |
| Nested objects | Parser nested valid/duplicate tests only | `tests/protocol-suite.ps1` | Parser only | Not at HEAD | No config nested canonicalization test |
| String escaping | `Parser: valid short escapes`, `Parser: invalid escape letter`, `Parser: escaped-equivalent root key`, `Parent JSONL: escaped quote/backslash valid` | `tests/protocol-suite.ps1` | Yes | Strict parser tests defined; HEAD execution not established | No canonical byte expected output |
| Unicode | `Parser: valid unicode and surrogate pair`, `Parser: unpaired high surrogate`, `Parser: unpaired low surrogate` | `tests/protocol-suite.ps1` | Yes | HEAD execution not established | No config canonical Unicode vector |
| Numeric representation | `Parser: integer larger than Int64 max`, `Parser: very large exponent`, `Parser: negative large integer`, config version type/value tests, raw version cases | `tests/protocol-suite.ps1` | Yes | Defined at HEAD; not executed at HEAD | No expected canonical bytes; raw cases use same serializer |
| Array ordering | SID cardinality and duplicate tests; accepted 3-SID test | `tests/protocol-suite.ps1` | Cardinality only | Not at HEAD | No reordered-array signature/canonical test |
| Encoding | `UTF-8 BOM rejected`, `Invalid UTF-8 rejected` | `tests/protocol-suite.ps1` | Yes | Not at HEAD | No expected canonical byte encoding vector |
| Signature exclusion | `Missing signature field rejected`, `Empty signature rejected` | `tests/protocol-suite.ps1` | Yes | Not at HEAD | No signature-field value tamper or malformed Base64 test |
| Culture independence | None | - | Absent | None | No culture test |
| Single canonicalization contract | Parent/Child ordering scenarios | `tests/protocol-suite.ps1` | Partial | Not at HEAD | No byte-equality test between Parent, Child, and synthetic bytes |
| Fixed test vectors | None for config canonical bytes | - | Absent | None | Required known-answer vectors missing |
| Valid signature | `Valid signed config accepted` | `tests/protocol-suite.ps1` | Yes | Reported at `577ea88`, not HEAD | Does not prove independent canonical contract |
| Wrong public key | `Config signed with wrong key rejected` | `tests/protocol-suite.ps1` | Yes | Reported at `577ea88`, not HEAD | Not at HEAD |
| Modified signed field | `Tampered signed config rejected` | `tests/protocol-suite.ps1` | Yes | Reported at `577ea88`, not HEAD | Reason `config_signature_invalid` specifically points to signature rejection |
| Missing signature | `Missing signature field rejected` | `tests/protocol-suite.ps1` | Yes | Reported at `577ea88`, not HEAD | Stops before canonicalization |
| Malformed Base64 | None | - | Absent | None | Gap |
| Whitespace/reordered input | None for config | - | Absent | None | Gap |
| Duplicate keys | `Duplicate JSON key rejected`, `Escaped-equivalent JSON key rejected`, parser matrix | `tests/protocol-suite.ps1` | Yes | Not at HEAD | Adjacent parser evidence, not canonical bytes |
| Package integrity | Launcher package decode/hash, embedded component byte-match, rebuild match | `tests/protocol-suite.ps1` | Yes | Not at HEAD; current checksum check shows mismatch | Package not rebuilt at HEAD |
| Production fail-closed | `Production trust anchor unconfigured fails closed` | `tests/protocol-suite.ps1` | Yes | Reported earlier, not HEAD | Trust anchor remains unconfigured |

**Execution evidence summary:** `CORRECTIVE_TEST_EVIDENCE.md` reports 72 passing assertions under Windows PowerShell 5.1.26100.10248 on branch work ending at `577ea88`, package format `P36PKG1`. `TEST_EVIDENCE.md` states current candidate runtime checks were not performed. No evidence covers HEAD. Phase B integration tests are not claimed as passed.

## H. Parent/Child and synthetic parity

- **Parent/Child parity:** Established structurally. Both load the same shared parser source supplied by the launcher and both call `Get-PrivateConfig`. Canonicalization, encoding, signature exclusion, and verification are identical.
- **Parent/Child runtime provenance caveat:** The launcher payload appears older than HEAD. The canonicalization block itself was unchanged between `927dd33` and HEAD, but the strict parser and version-type logic changed afterward.
- **Synthetic parity:** Synthetic provisioning duplicates the canonicalization function and uses `Sort-Object` instead of Ordinal sort. For the current 11 ASCII field names, the two sorts likely produce the same order, but this is not guaranteed by a contract. Synthetic writes the config file without sorting properties; that is acceptable only because the verifier reconstructs the canonical object by field name.
- **Test-only parity:** `protocol-suite.ps1` has a third canonicalization copy for raw version cases, also using `Sort-Object`.

## I. Outstanding dependency order

Ranked by security impact and implementation dependency:

1. **Packaged runtime provenance** - launcher payload and `SHA256SUMS` do not match HEAD. The packaged runtime may lack the strict version guard and strict-parser fixes.
2. **Canonicalization contract and independent vectors** - without a specified contract and fixed expected bytes/digests, cross-implementation determinism is not established.
3. **Single shared canonicalizer and synthetic parity** - production and synthetic implementations differ in sort semantics.
4. **Schema validation and numeric/nested canonical rules** - canonicalization currently runs before full schema validation and has no explicit numeric or nested-key rule.
5. **Duplicate-key case policy** - case-insensitive duplicate rejection is fail-closed but should be explicitly confirmed as intended.
6. **Focused test coverage and HEAD execution evidence** - missing canonical vectors, malformed Base64, whitespace/reordering, culture, and array/numeric byte tests.

**Earliest coherent next implementation task:** Define and freeze the Phase C canonicalization contract with independent fixed test vectors, then unify production and synthetic canonicalization around that contract and rebuild the package so reviewed source matches packaged source. No implementation was done here.

## J. Handoff

- **Audit status:** Static read-only audit is complete. Runtime verification is blocked by environment and restrictions.
- **Established:**
  - Exact Git state and that `b22595f...` is an ancestor of HEAD.
  - The strict version-type correction is commit `7cc7992...`.
  - Parent and Child share the same production canonicalization function.
  - Production uses ordinal sorting, UTF-8 without BOM, `ConvertTo-Json -Compress -Depth 10`, and excludes the exact `signature` field.
  - Synthetic signing uses a separate canonicalizer with culture-sensitive `Sort-Object`.
  - No fixed canonical byte vectors exist.
  - Launcher payload and `SHA256SUMS` are inconsistent with HEAD files.
  - Existing 72-assertion evidence is from an earlier commit and package format.
- **Unverified:**
  - Exact canonical bytes on Windows PowerShell 5.1 for escapes, Unicode, numeric boundaries, negative zero, and overflow.
  - Cross-culture behavior.
  - Exact contents of the launcher embedded payload (decode prohibited).
  - Current-HEAD execution results for `protocol-suite.ps1` and `validate.ps1`.
  - Positive Phase C completion.
- **Next actor:** Independent review, then the five-person decision process. OpenCode should own the Windows PowerShell 5.1 runtime gate after authorization.
- **Evidence needed before implementation authorization:** Independent review acceptance of this audit, an approved canonicalization contract, fixed known-answer vectors, and a plan or evidence showing current-HEAD Windows PowerShell 5.1 execution without real identity/ACL dependence. Phase C must not be declared complete from current evidence.

## Final integrity check

| Check | Initial | Final |
|---|---|---|
| HEAD | `7cc7992ee1b63d5d1dac375ee1ed808b3ab22964` | `7cc7992ee1b63d5d1dac375ee1ed808b3ab22964` |
| Branch | `fix/phase36-parent-jsonl-exact-case-20261222` | Same |
| Git status | Clean; no staged, unstaged, or untracked changes | Clean; no staged, unstaged, or untracked changes |
| Staged changes | None | None |
| Unstaged changes | None | None |
| Untracked files | None | None |

Relevant source SHA-256 values at inspection time:

| File | SHA-256 |
|---|---|
| `shared-capability-parser.ps1` | `6004eb12f8d80d8e0ab48e39f181093b7319bb2a62037e9a75b85e5e15fb097a` |
| `parent-source.ps1` | `64bce6f531707e1d547c09181be68e5ecfa290d07f38405c7364f335779ec9b8` |
| `child-source.ps1` | `7245362710a33e8eccef34c7b0106f8f50234455a8d0d82e66243b19cf71d2fc` |
| `json-strict-parser.ps1` | `e5a564d776d74e16e5074a0165594d99932e6c07854c27093e3fed768ac5a783` |
| `tests/synth-lib.ps1` | `ff2c05a4a87fdd803fed30c82206ad31ca138613d75b951cde46d934a54e78db` |
| `tests/protocol-suite.ps1` | `56ead8d3cd5a8b5cc95029ad8c98ecd2924de3506df691ccd9d6d22ae12e529e` |
| `launcher.ps1` | `cb93a8e04f6d8e9e9b557b95ce5f61310001d5d5a65b9792e088049b1a70524c` |
| `build.ps1` | `bbbc73abe43e3ce1f1b6d81d9c62979ea44d0aaff22d8c131bde00f99c182523` |
| `SHA256SUMS` | `4325712147a8b222bdff061cf442eaf3d0c997faeee658eb077c768de6522e52` |

Confirmed:

- No files were edited, created, deleted, formatted, staged, or modified during the audit.
- No Git references or index entries were changed during the audit.
- No tests, test suites, builders, decoders, provisioning scripts, or generators were run.
- Parent and Child were not executed.
- No keys or signatures were generated.
- No trust configuration or ACLs were changed.
- No real identity, inventory, process, or token information was accessed.
- Only read-only Git/status/hash/inspection commands and documentation searches were used.
