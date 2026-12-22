# Phase 3.6 Review — Build v1 Fix

## Status

**BLOCKED** — Synthetic validation complete for source parsing, compilation, manifest validation,
package integrity, and launcher dispatch. Items requiring real target process or token APIs
remain NOT RUN. No real target process, token, or host state was inspected.

## Implementation Summary

### Package Format (P36PKG1)

- 5 components in fixed order: `interop.cs`, `shared-capability-parser.ps1`, `manifest.json`,
  `parent-source.ps1`, `child-source.ps1`
- Magic bytes: `P36PKG1` (7 bytes) + version (1 byte) + component count (uint32 LE)
- Per component: name length (uint32 LE) + name (UTF-8) + data length (uint32 LE) + data bytes
- SHA-256 computed over complete uncompressed package bytes
- GZip compression, base64 embedding in launcher
- Launcher rejects any component mismatch, missing component, or trailing bytes before script-block creation

### Launcher (`launcher.ps1`)

- Integrity guard: decodes base64, decompresses GZip, computes SHA-256 over complete uncompressed package
- Compares computed hash to embedded expected hash; aborts on mismatch
- Parses P36PKG1 container; validates all 5 required components exist exactly once
- Loads shared parser and compiles interop C# type
- Dispatches Parent mode (BatchNumber=0) or Child mode (BatchNumber=1-6)
- Passes authenticated package components to child via parameters

### Shared Capability Parser (`shared-capability-parser.ps1`)

- Four-field schema: `workspace`, `readonly`, `workspace_by_cwd` (10 entries), `writable_root_by_path` (129 entries)
- Validates exact keys, value types, cardinalities
- Raw hash: host-specific inventory fingerprint, provided only by the signed local configuration (value not stored in source)
- Sorted SID-set hash: host-specific inventory fingerprint, provided only by the signed local configuration (value not stored in source)
- Ordinal string comparison for SID sorting
- 141 unique SIDs

### Parent (`parent-source.ps1`)

- Requires authenticated parser source from launcher; no fallback
- Caller preflight: user SID, elevation type 2, integrity SID `S-1-16-12288`,
  admin groups enabled, `SeDebugPrivilege` present and enabled
- All handles closed in try/finally; cleanup failure invalidates result
- COMPLETE status enforcement: every record must have `status=COMPLETE` with all required fields
- Rejects any non-COMPLETE status; marks census INCOMPLETE
- JSON Lines output protocol with duplicate-key rejection at top level
- Strict cardinality: 1 preflight, 1 summary, 1 completion, expected record count per batch
- Stop-on-first-failure: no continue paths after errors
- Child invocation via launcher in Child mode with explicit parameters

### Child (`child-source.ps1`)

- Requires authenticated parser source from launcher; interop already loaded by launcher
- All-or-nothing token parsing: TokenUser, TokenGroups, TokenRestrictedSids
- Uses actual returned length from second GetTokenInformation call
- Preserves allocated capacity separately
- Fully validates each SID_AND_ATTRIBUTES entry
- Rejects entire token record on any malformed entry
- x64 structure layouts: 12-byte LUID_AND_ATTRIBUTES, 16-byte SID_AND_ATTRIBUTES stride,
  8-byte/16-byte TOKEN_GROUPS strides
- Caller preflight identical to parent
- Handle cleanup in try/finally; cleanup failure invalidates result
- JSON Lines output with duplicate-key rejection

### Interop (`interop.cs`)

- P/Invoke declarations for process/token APIs
- Safe buffer-parsing helpers
- LocalFree correctly declared in kernel32.dll

### Manifest

- 154 records, canonical SHA-256: `94a67641ad0ccbc6a6e10557e0cd3aa338897ffccf399fc83c9bb5e00905fc17`
- Band counts: 66, 48, 17, 13, 9, 1
- 12 excluded PIDs, no PID 0
- Source split: 144/10

## Test Results

### Verified (synthetic, no real target access)

| Test | Result |
|------|--------|
| PowerShell 5.1 parser: parent-source.ps1 | PASS (0 errors) |
| PowerShell 5.1 parser: child-source.ps1 | PASS (0 errors) |
| PowerShell 5.1 parser: launcher.ps1 | PASS (0 errors) |
| C# interop.cs compilation | PASS |
| Manifest: 154 records, 154 unique PIDs | PASS |
| Manifest band counts | PASS |
| Manifest canonical digest | PASS (94a67641...) |
| Shared parser: 141 SIDs, raw hash | PASS |
| Shared parser: sorted hash | PASS |
| Launcher integrity: tampered hash rejected | PASS |
| Launcher dispatch: Parent mode | PASS (preflight check executes) |
| Launcher dispatch: Child mode | PASS (preflight JSON emitted) |
| SHA256SUMS: all 11 files | PASS |
| Build reproducibility: identical package bytes | PASS |
| LUID stride: 12 bytes | PASS |

### NOT RUN (requires real target or elevated context)

- Full census execution against real target PIDs
- Real process/token API calls (OpenProcess, GetTokenInformation, etc.)
- Child batch processing with real target data
- Caller preflight with elevation type 2 (current environment: type 3)
- End-to-end parent/child integration with real data
- Failure-injection tests against live package

## Known Limitations

- Current environment runs as elevation type 3 (not 2), so preflight will reject
- S-1-5-114 group not enabled in current environment
- Test harness (tests/validate.ps1) uses legacy pipe-format markers; JSON Lines
  protocol validation not yet covered by automated tests
- No real target process or token was inspected during this work

## Files Changed

- `interop.cs` — Fixed LocalFree DLL import (advapi32 → kernel32)
- `shared-capability-parser.ps1` — Ordinal SID sorting, corrected raw hash constant
- `build.ps1` — P36PKG1 format, 5 components, trailing bytes check
- `launcher.ps1` — Integrity guard, 5-component validation, mode dispatch
- `parent-source.ps1` — Authenticated parser, COMPLETE enforcement, JSON Lines, stop-on-first-failure
- `child-source.ps1` — Removed duplicate interop compilation, all-or-nothing token parsing,
  strict preflight, handle cleanup
- `SHA256SUMS` — Regenerated
- `REVIEW.md` — This document

## Commit

- Base: `d66b77688f7ad05429139e91a2bfdf8d59f6a2c2`
- Branch: `review/phase36-build-v1-fix`