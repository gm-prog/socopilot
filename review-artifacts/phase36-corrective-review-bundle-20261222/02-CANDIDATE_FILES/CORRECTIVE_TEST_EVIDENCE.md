# Corrective Test Evidence — Phase 3.6 Privacy Remediation

## Test suite summary
- Suite: `tests/protocol-suite.ps1` executed under Windows PowerShell 5.1.26100.10248
- Exit code: 0 (all assertions completed)
- Result: passed=72 failed=0 blocked=0
- Temp artifacts: cleaned up (no leftover p36synth_* / p36suite_* in Windows temp)

## Complete assertion list (all 72 passing)
1. interop.cs compiles under Windows PowerShell 5.1
2. Parse shared-capability-parser.ps1
3. Parse parent-source.ps1
4. Parse child-source.ps1
5. Parse launcher.ps1
6. Parent has no top-level config/native use before config load
7. Child has no top-level config/native use before config load
8. Parent has no dynamic identity/SID/PID reason interpolation
9. Child has no dynamic identity/SID reason interpolation
10. Child does not emit live SID values
11. Parent child arguments carry only launcher and batch
12. Valid signed config accepted
13. Valid config fields preserve synthetic values
14. Synthetic inventory parser returns 141 SIDs
15. Tampered signed config rejected
16. Config signed with wrong key rejected
17. Empty signature rejected
18. Missing signature field rejected
19. Unknown config field rejected
20. Missing required field rejected
21. Wrong config field type rejected
22. Duplicate capability SIDs rejected
23. Invalid SID format rejected
24. Invalid hash format rejected
25. Unsupported config version rejected
26. Malformed JSON rejected
27. Empty config rejected
28. Duplicate JSON key rejected
29. Duplicate-key detector accepts unique JSON
30. Duplicate-key detector rejects duplicate JSON
31. UTF-8 BOM rejected
32. Invalid UTF-8 rejected
33. Production trust anchor unconfigured fails closed
34. Unprotected/inherited config DACL rejected
35. Missing runtime ACE rejected (reason=config_open_failed)
36. Missing SYSTEM ACE rejected
37. Missing Administrators ACE rejected
38. Insufficient Administrators rights rejected
39. Excessive runtime write rights rejected
40. Insufficient runtime read rights rejected
41. Unexpected identity ACE rejected
42. Deny ACE rejected
43. ACL policy accepts canonical descriptor
44. ACL policy rejects unexpected owner
45. ACL policy rejects inherited ACE
46. ACL policy rejects duplicate identity ACE
47. ACL policy rejects missing runtime ACE
48. Directory junction redirection rejected
49. UNC configuration path rejected
50. Traversal configuration path rejected
51. Missing configuration file rejected
52. Non-fixed-volume configuration path rejected
53. Insecure inventory ACL rejected by config validation
54. Wrong raw inventory fingerprint rejected
55. Wrong sorted inventory fingerprint rejected
56. Launcher package decodes and hash matches
57. All embedded components match standalone files byte-for-byte
58. Rebuilt package matches embedded package bytes
59. Tampered launcher package rejected
60. Production Parent fails closed when trust anchor unconfigured
61. Production Child fails closed when trust anchor unconfigured
62. Launcher rejects invalid Parent BatchNumber
63. Manifest canonical digest matches expected value
64. Config inventory fingerprints differ from manifest canonical digest
65. Parent loads and validates config before consuming fields or native operations
66. Parent output does not emit synthetic configuration values
67. Parent invalid config stops before token operations
68. Parent failure output does not emit synthetic configuration values
69. Child independently validates config before token operations
70. Child output does not emit synthetic configuration values
71. Child invalid config stops before token operations
72. Child failure output does not emit synthetic configuration values

## Synthetic test library evidence
- `tests/synth-lib.ps1` provides: `New-P36SynthConfig`, case/key/inventory/ACL helpers, manifest hash helper
- Synthetic config generated with test-only RSA key; keys removed after test execution
- No live census or token enumeration performed
- Test-mode injection: `Get-PrivateConfig -TestMode -TestPublicKey -TestConfigPath`
- Internal script param `TestConfigArgs` on Parent/Child; launcher never passes it; no env/CLI/config override

## fake-interop.cs test evidence
- `tests/fake-interop.cs` provides `P36Interop` with call counters/`CallLog`
- File methods return allowed synthetic ACLs only
- Token stubs provide synthetic identity without exposing host-specific SIDs
- Compiles under Windows PowerShell 5.1 `Add-Type`

## Privacy scan of all outputs
- 383 tracked files scanned: CLEAN — no host identity, no username, no inventory fingerprints, no private key material
- Test output `/tmp/p36suite.out`: CLEAN — no leaked synthetic or host values
- No key-like files (pem/key/pfx/p12/cer) found in worktree
- Windows temp: no `p36synth_*`, `p36suite_*`, `p36cfgprobe_*`, `p36aclprobe_*` artifacts

## Package verification evidence
- Launcher package `launcher.ps1` decoded and verified:
  - Magic: `P36PKG1`
  - Version: 1
  - Component count: 5
  - Trailing bytes: 0 (well-formed)
  - SHA-256 matches expected: `918e13945f45056b72e116c24d283d744d23250591802a12c6c8b71b3a1cc066`
  - All 5 components match standalone files byte-for-byte
  - Rebuilt package matches embedded package bytes byte-for-byte
- `SHA256SUMS` regenerated for all modified files

## Rerun details
- Suite rerun after `interop.cs` access-denial fallback and `protocol-suite.ps1` junction fix (`New-Item -ItemType Junction`)
- All 72 assertions pass; 0 failures; 0 blocks
- Pre-fix run had 2 failures (config_open_failed reasons); both resolved after fixes

## Blocked / cannot-test items
- Positive production-owner (Administrators/SYSTEM) ACL acceptance on real NTFS not testable non-elevated (cannot set owner to Administrators without SeSecurityPrivilege).
- Deterministic TOCTOU race test not yet implemented; static evidence of handle-based same-open read + parent/child share-read locking documented in interop.cs.
- Some Windows checks remain blocked; exact list recorded above.

## Runtime environment
- Windows PowerShell 5.1.26100.10248 Desktop (x64)
- OS: Windows 10/11 NTFS via WSL 2
- Python 3 for package verification and privacy scan
- User: non-elevated (is_admin=False)
- No live token census performed
