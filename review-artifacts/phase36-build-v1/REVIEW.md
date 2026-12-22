# Phase 3.6 Review — JSON Validation and Package Integration Correction

Candidate implementation commit: `927dd33f8a09171773ca1bcbf1d6536cf5f308ac`
Parent: `823f4e13c15bc5fcf8550ce2e13280c3c61a5300`

## Package format

- Identifier: `P36PKG2`, version 2, six components in fixed order:
  1. `interop.cs`
  2. `json-strict-parser.ps1`
  3. `shared-capability-parser.ps1`
  4. `manifest.json`
  5. `parent-source.ps1`
  6. `child-source.ps1`
- SHA-256 is verified over the complete uncompressed package before any component becomes a script block.
- Launcher rejects wrong magic/version, wrong count, wrong names/order, duplicate names, truncated data, excessive lengths, invalid strict UTF-8, and trailing bytes.

## JSON validation

- One canonical validator: `json-strict-parser.ps1`, function `Get-P36StrictJsonValidation`.
- Result: `Status` (`valid`, `duplicate_key`, `malformed_json`), non-sensitive `Reason`, `RootKind`.
- All object scopes checked, decoded keys compared with ordinal case-insensitive equality, max container depth 64.
- `shared-capability-parser.ps1` keeps only a thin compatibility wrapper; it does not scan JSON.
- `parent-source.ps1` has no local duplicate-key scanner. It validates each JSONL line with the canonical parser before `ConvertFrom-Json` and rejects arrays, scalars, and unknown record types.

## Remaining work

- Windows PowerShell 5.1 x64 runtime validation is pending OpenCode.
- Independent source/security review is pending ChatGPT.
- Production trust anchor remains unconfigured; production fails closed (`config_trust_anchor_unconfigured`).
- Direct Parent JSONL integration tests and PowerShell deterministic rebuild/tamper tests are included in the suite but have not been executed locally.
