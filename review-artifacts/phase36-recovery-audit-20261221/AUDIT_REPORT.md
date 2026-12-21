# Phase 3.6 — Read-Only Recovery Audit Findings

- Date: 2026-12-21
- Repository: `gm-prog/socopilot`
- Audited worktree branch: `review/phase36-build-v1-fix`
- Audited HEAD: `32e55a2b34341fd59f199f0b929fd6c094e0f808`
- Audit mode: strictly read-only. This report was published afterward on a new review branch with user authorization.
- Post-audit repair update: 2026-12-21 — narrowly scoped Task 1 completed; see section 10.

## 1. Executive recovery verdict

The worktree matches the historical branch and HEAD pins and is intentionally dirty (8 modified tracked files, 9 untracked). The production sources contain the child-crash and strict-parser corrections, but the local `launcher.ps1` is stale, `SHA256SUMS` and `REVIEW.md` are stale, the latest `disp2` log ends with `319 passed, 1 failed` (stale transform-count assertion), and its process exit code is not recorded. The latest validation result is therefore not independently established.

Post-audit update (2026-12-21): Task 1 rebuilt and installed `launcher.ps1` from the current production inputs and regenerated `SHA256SUMS`. Blockers B1 and B10 are resolved. The remaining open blockers are B2–B9 and B11–B13. The worktree remains uncommitted, with the same 8 modified tracked files and 9 untracked files; only `launcher.ps1` and `SHA256SUMS` changed content during the repair.

## 2. Workspace identity and dirty-state inventory

| Item | Observed |
|---|---|
| Worktree | `/home/[redacted-user]/socopilot-phase36-fix-worktree` |
| Branch | `review/phase36-build-v1-fix` (matches pin) |
| HEAD | `32e55a2b34341fd59f199f0b929fd6c094e0f808` (matches pin) |
| Staged | 0 |
| Unstaged (tracked modified) | 8 |
| Untracked | 9 |
| Deleted / renamed | 0 / 0 |
| `git diff --check` | clean |

The dirty state was preserved unchanged during the audit. No branch switch or repair was performed.

Post-audit snapshot note: the inventory tables below record the audit-time (pre-repair) state. After Task 1 (section 10), the only content changes are `launcher.ps1` (now `e94d47a32ca36e5a84c45d253637e58da7b4220c233b84e819b4944fe9269449`, 46422 bytes) and `SHA256SUMS` (now `bf6ae9afd488589aba9d36d2854cb522019f145c79e70a1435a11a71916ca216`, 21 entries). All other hashes and the dirty-state counts remain unchanged.

### Modified tracked files (8)

| Path | Class | SHA-256 | Lines | Status | Differs from HEAD |
|---|---|---|---|---|---|
| `review-artifacts/phase36-build-v1/REVIEW.md` | documentation | `e8e1c49d25d6f08da663d2d78182a2eb0c059f46737a7999e0609e5309efaf19` | 241 | unstaged | yes |
| `review-artifacts/phase36-build-v1/SHA256SUMS` | evidence/hash list | `d551f6c7bd49a219943102fe672b945ffc75e036fd1869fa249f4ae9fb2899e0` | 21 | unstaged | yes |
| `review-artifacts/phase36-build-v1/child-source.ps1` | production | `f35f7ed7698f8cb7d19e0d9e743cdf0f262e4370fb6b1e1aa0c3527fe8fb064e` | 922 | unstaged | yes |
| `review-artifacts/phase36-build-v1/interop.cs` | production | `6f75071ffa9ab0e8923dfcda252c96fee51dfcd5586c3203e92dae6487b4d42a` | 281 | unstaged | yes |
| `review-artifacts/phase36-build-v1/launcher.ps1` | production/generated | `a795879d6d67fa8d00ecc8c2f65cdc54e17205bb6ed7e0a47f935073a8cbaa98` | 154 | unstaged | yes |
| `review-artifacts/phase36-build-v1/parent-source.ps1` | production | `73438b641a2699ff50cf51ac0ce42d9262b005cb307314fbbbe36b893390c180` | 1368 | unstaged | yes |
| `review-artifacts/phase36-build-v1/shared-capability-parser.ps1` | production | `3f1485c8700497888c35a96c368b86ce32f750cfd2e86d589648534066e35b8e` | 408 | unstaged | yes |
| `review-artifacts/phase36-build-v1/tests/validate.ps1` | test | `e7820de1a4ce4fa318be10c068ef00a3ff119739be58af6e168e187cff5c5a1d` | 429 | unstaged | yes |

### Untracked files (9)

| Path | Class | SHA-256 | Lines | Status | Baseline comparison |
|---|---|---|---|---|---|
| `review-artifacts/phase36-build-v1/json-strict-parser.ps1` | test-only standalone parser | `aeb85d7ac50a9f7abd27df10fd29f2ffe616bec4f05547b242b4c4643068af40` | 301 | untracked | not in HEAD |
| `review-artifacts/phase36-build-v1/synthetic-integration-evidence.json` | historical evidence | `e6806abd4fcebecec120b875e34d957aff1539ea445494b3d305d811ba9ed13d` | 101 | untracked | matches expected historical hash |
| `review-artifacts/phase36-build-v1/tests/fake-interop.cs` | test | `ecf5ddff9a94c1fce62064ad8029aa51aadeb96d37c631dff92d9c73b2c0d772` | 1161 | untracked | not in HEAD |
| `review-artifacts/phase36-build-v1/tests/fault-child-source.ps1` | test fixture | `ab5d2d10a33f927bbf8341571c3633fee20668331ba4ebc02fe510fc263eb776` | 112 | untracked | not in HEAD |
| `review-artifacts/phase36-build-v1/tests/integration-suite.ps1` | test | `2e7ef46eac633b3b573ef96d657da11324b81b76c916f810c63259b676e5c3` | 618 | untracked | not in HEAD |
| `review-artifacts/phase36-build-v1/tests/protocol-suite.ps1` | test | `4641da18bc527cbf7a12c01c20a3c813d94c766dfef2a5581dff3d51fd156632` | 305 | untracked | not in HEAD |
| `review-artifacts/phase36-build-v1/tests/synth-lib.ps1` | test helper | `8a754a215974cd017b27a7b7aa1203743a76a719b1ce2dc6c461a91484268b34` | 658 | untracked | not in HEAD |
| `review-artifacts/phase36-build-v1/tests/token-preflight-suite.ps1` | test | `0a08d6655b07910bcbe9f1b9523eaeb6bf84528648fb8af42f9c8826661de586` | 257 | untracked | not in HEAD |
| `review-artifacts/phase36-build-v1/verification-log.txt` | historical evidence | `adec49c8abbdf874eae63e1286209a235bf06f6cc87e0be24cd8e211d67670c5` | 336 | untracked | matches expected historical hash |

### Unchanged production/test files

| Path | Class | SHA-256 | Lines |
|---|---|---|---|
| `review-artifacts/phase36-build-v1/build.ps1` | production build | `a418f9781b08982671864c25edb081972e5ddd4ee79da6b436452f0245f6aea7` | 269 |
| `review-artifacts/phase36-build-v1/manifest.json` | immutable manifest | `31c1caed62c515678a2f387ba93d6b5023bb8e62d57b2b990833167c2a5dc45e` | 1388 |
| `review-artifacts/phase36-build-v1/manifest.sha256` | manifest digest note | `932c9cc9872ff1c6ca09e2501d1a57125ea196d0d161036d7f9f28a5177d227b` | 12 |
| `review-artifacts/phase36-build-v1/tests/test-csharp.ps1` | test helper | `e625bcba80be6b77e6ed6ab125b2ea5bb51b3f3614b5fd8e2460303931044a91` | 7 |
| `review-artifacts/phase36-build-v1/test_summary.py` | auxiliary script | `524a0c12262bf304737207f63fb1b45dded1491f9043329e83f876fd42deb494` | 125 |

No root-level evidence copies exist. `review-artifacts/phase36-build-v1-repair/` does not exist.

## 3. Latest validation-run recovery

| Check | Result |
|---|---|
| `disp2` directory exists | yes (`.../p36/disp2`) |
| Copied package exists | yes (`.../p36/disp2/review-artifacts/phase36-build-v1`, full 21-file tree plus `tests/`) |
| `run.log` exists | yes |
| Size / mtime | 44298 bytes, 2026-12-21 13:11:19 UTC |
| SHA-256 | `a924a19f2e3edba41a6686770d3d621747f4d47141179409a4548964567b3eb0` |
| Encoding | UTF-16LE with BOM |
| Final summary | present: `=== Summary: 319 passed, 1 failed ===` |
| Failed test | `FAIL: Synthetic component substitutions exact-count recorded -- Transforms=22` |
| Genuine harness exit code | not recorded in the log; the prior OpenCode session result is not available as a file; no command exit status is retrievable |
| Completed execution evidence | Log reaches the final summary, but no process exit code is recorded |

Notes:
- `H_TRACE|...|exitCode=0` lines are child-invocation exit codes for synthetic batches (batch sizes 66, 48, 17, 13, 9, 1; total 154), not the harness exit code.
- The `disp2` evidence JSON `parentExitCode: 0` is the synthetic parent run inside H3, not the validation harness exit code.
- A high number of PASS lines and a final summary do not establish process completion.

Source identity of the `disp2` run vs current local worktree:

| File | Local worktree | `disp2` copy | Match |
|---|---|---|---|
| `interop.cs` | `6f7507...` | `6f7507...` | yes |
| `shared-capability-parser.ps1` | `3f1485...` | `3f1485...` | yes |
| `manifest.json` | `31c1ca...` | `31c1ca...` | yes |
| `parent-source.ps1` | `73438b...` | `73438b...` | yes |
| `child-source.ps1` | `f35f7e...` | `f35f7e...` | yes |
| `build.ps1` | `a418f9...` | `a418f9...` | yes |
| `json-strict-parser.ps1` | `aeb85d...` | `aeb85d...` | yes |
| all test files | current hashes | identical | yes |
| `launcher.ps1` | `a79587...` (stale payload) | `e94d47...` (regenerated during run) | no |
| `synthetic-integration-evidence.json` | `e6806a...` (historical) | `ce9773...` (run output) | no |

The local worktree and the `disp2` copy have identical production source components. The `disp2` `launcher.ps1` was rebuilt during the run; its embedded hash `a3e86f0a...` matches the package digest computed independently from the current local sources (181331 uncompressed bytes). So the run’s production source identity matches the current worktree for all production components. The local `launcher.ps1` does not match; see sections 6 and 7.

Child-crash correction:
- `parent-source.ps1` and `child-source.ps1` are identical in local and `disp2` (same SHA-256).
- In `child-source.ps1` the main loop (lines 889–903) calls `Invoke-TargetProcessInspection` with no surrounding `try/catch` that converts an exception into a success or completion; an unexpected exception propagates and terminates the child. The previous catch-to-completion pattern is absent.
- The remaining `catch` blocks in the child main flow handle parser load, preflight and capability inventory and emit `FAIL` then `exit 1` (lines 783–843). `tests/fault-child-source.ps1` is a separate test fixture, not the production child.
- Verdict: included (verified by source via identical file hash and code inspection), not inferred from timestamps.
- Test evidence: the `disp2` log records `PASS: I child crash rejected by parent` and `PASS: I child timeout killed and proven exited`; the harness exit code is still unconfirmed.

`LATEST DISPOSABLE VALIDATION RESULT: NOT INDEPENDENTLY ESTABLISHED`

Outcome classification: Unknown / not independently established — the log contains a complete final summary of `319 passed, 1 failed`, but no confirmed process exit code.

## 4. Production repair matrix A–G

### A. Strict JSON parser and protocol casing

| Aspect | Finding | Classification |
|---|---|---|
| Duplicate decoded names rejected before overwrite | `json-strict-parser.ps1:200-220`, embedded copies `parent-source.ps1:215-235`, `child-source.ps1:216-236`: `HashSet[string]` with `OrdinalIgnoreCase`; `Add($key)` fails before `$obj[$key] = $val` (line 220 in standalone) | VERIFIED BY SOURCE |
| Escaped names decoding to same string | Key is decoded by `JsonStrict-ParseString` then added to the set (standalone lines 216–217); `{"a":1,"\u0061":2}` rejected | VERIFIED BY SOURCE |
| Protocol key/value casing | `OrderedDictionary` uses `StringComparer::Ordinal` (standalone line 202); parent message types use `-ceq` (`parent-source.ps1:731-734`); statuses/reasons use `-cne`; `Test-StrictObjectShape` uses `-cnotcontains`/`-ccontains` at `parent-source.ps1:666-685` | VERIFIED BY SOURCE |
| `TYPE`/`Type` aliases cannot replace `type` | Ordinal dictionary lookup plus `-ceq` dispatch; protocol suite rejects wrong-case fields and lowercase/mixed message types | VERIFIED BY SOURCE |
| Required/optional/unknown fields | `Test-StrictObjectShape` enforces exact key count (`$keys.Count -ne $allowed.Count`); preflight/record/summary/completion use fixed shapes (`parent-source.ps1:749,780,819,839`) | VERIFIED BY SOURCE |
| Parent/Child/standalone parser parity | `diff` shows parent embedded == child embedded == `json-strict-parser.ps1` modulo header comment and trailing newline | VERIFIED BY SOURCE |
| Case-insensitive operators undermining policy | No `switch` in parser/protocol path; escape mnemonics use `-ceq`; hex uses `[0-9a-fA-F]` intentionally | VERIFIED BY SOURCE |

Remaining ambiguity: duplicate-key rejection uses `OrdinalIgnoreCase`, while lookup uses `Ordinal`. That is intentional (rejects case-variant aliases), but is stricter than RFC 8259, which only says names SHOULD be unique.

### B. JSON escapes, Unicode and grammar

| Aspect | Finding | Classification |
|---|---|---|
| Escape grammar | `json-strict-parser.ps1:42-51`: only `\" \\ \/ \b \f \n \r \t \u` accepted via `-ceq`; other/uppercase mnemonics reject at line 77 | VERIFIED BY SOURCE |
| `\u` lowercase, hex case | `-ceq 'u'` line 51; hex regex `^[0-9a-fA-F]{4}$` line 55 | VERIFIED BY SOURCE |
| Invalid/truncated escapes | Truncated escape line 41; truncated unicode lines 53; invalid hex lines 55,64 | VERIFIED BY SOURCE |
| Unescaped controls | `[int][char]$ch -lt 0x20` rejected line 80 | VERIFIED BY SOURCE |
| Surrogate pairs | Escaped pair validated lines 56-70; raw high/low surrogate validated lines 81-93 | VERIFIED BY SOURCE |
| Unpaired-surrogate rejection policy | Rejected; this is an application strictness policy, not an RFC 8259 grammar requirement (RFC 8259 §8.2 discusses interoperability) | VERIFIED BY SOURCE |
| Number grammar | `JsonStrict-ParseNumber` lines 99-160: optional `-`, zero or nonzero integer, fraction/exponent; leading zero rejected lines 110-112; `TryParse` InvariantCulture | VERIFIED BY SOURCE |
| Trailing commas / trailing content | Object trailing comma line 234, array line 265; trailing content line 288 | VERIFIED BY SOURCE |
| Nesting limits | No explicit depth/size limit in `JsonStrict-ParseObject` (line 200) or `JsonStrict-ParseArray` (line 247); recursion is bounded only by PowerShell stack/input. | VERIFIED BY SOURCE (defect/ambiguity) |
| Parent/Child consistency | Identical embedded parser copies (diff clean) | VERIFIED BY SOURCE |

### C. Parent process, timeout and pipe liveness

All in `parent-source.ps1`:

- `Complete-TaskWithTimeout` lines 979-1005: null task handled; `Task.Wait($TimeoutMs)` bounded; catch around wait; explicitly rejects `IsCanceled`, `IsFaulted`, and any status other than `RanToCompletion`; `.Result` read only after positive completion (line 1000). VERIFIED BY SOURCE.
- `Complete-ProcessStreams` lines 1007-1022: drains stdout and stderr via `Complete-TaskWithTimeout` with bounded timeout each; returns composite reason. VERIFIED BY SOURCE.
- `Wait-BoundedProcessExit` lines 1032-1041: stopwatch loop with 50 ms polls and a final `HasExited` check. VERIFIED BY SOURCE.
- `Stop-BoundedProcess` lines 1043-1083: calls `Process.Kill()` (not the modern `Kill(Boolean)` overload), waits `WaitForExit($TimeoutMs)`, does not retry termination on failure, sleeps 200 ms and observes `HasExited`; returns `TerminationFailed`. VERIFIED BY SOURCE.
- Launch path lines 1258-1310: `ProcessStartInfo` with redirected stdout/stderr, stdin closed, `ReadToEndAsync` tasks, bounded wait `Wait-BoundedProcessExit` (`TIMEOUT_SECONDS*1000`), timeout path calls `Stop-BoundedProcess` and drains with `CHILD_STREAM_DRAIN_TIMEOUT_MS`; logs `tree_termination=not_attempted`; `WaitForExit($CHILD_EXIT_VERIFY_TIMEOUT_MS)` for exit verification; if exit not verified, fails with `process_exit_race`. VERIFIED BY SOURCE.
- No unbounded `WaitForExit()` or `.Wait()` anywhere; grep shows only `.Result` at line 1000. Comments explicitly state `Process.Kill()` is not a tree-kill API in PowerShell 5.1. VERIFIED BY SOURCE.
- Descendant retaining inherited pipe handles: the drain is bounded (2× `CHILD_STREAM_DRAIN_TIMEOUT_MS`) and reports failure rather than waiting forever. VERIFIED BY SOURCE.
- Residual ambiguity: timeout constants are 5000/2000/2000 ms plus the configured child timeout; no explicit test of a descendant holding a pipe or of failed termination exists.

### D. Standard-error classification

`Test-BenignStderr` at `parent-source.ps1:865-976`:

- Null/whitespace returns true (lines 867-870).
- Plain fallback: only exact standalone line(s) equal to `Preparing modules for first use.` are accepted; any embedded/extra line rejects (lines 872-881). VERIFIED BY SOURCE.
- Structural CLIXML: exact header `#< CLIXML` + newline; complete XML document; `DtdProcessing = Prohibit` (line 893), `XmlResolver = $null` on settings and document (lines 894, 898); malformed XML rejects (line 902). VERIFIED BY SOURCE.
- Root must be `Objs` in namespace `http://schemas.microsoft.com/powershell/2004/04`, with only declaration/whitespace siblings (lines 907-914); `Version` must be `1.1.0.1` and exact namespace attributes (lines 917-925). VERIFIED BY SOURCE.
- Every `Obj` must have `S="progress"` exactly (`-cne 'progress'`, line 946); `error` or other record types reject; only allowed tags (`TN,T,MS,I64,PR,AV,AI,Nil,PI,PC,SR,SD,S`) and `N`/`RefId` attributes are permitted (lines 951-971). Mixed progress+error output is rejected because any non-progress `Obj` fails. VERIFIED BY SOURCE.
- No tests reference `Test-BenignStderr`, CLIXML, DTD, roots, tags or attributes; only the `fatal stderr` protocol bool and empty stderr in integrations. So the classifier itself is NOT TESTED.

### E. Native token/SID buffer structure

Files: `interop.cs`, `parent-source.ps1`, `child-source.ps1`.

| Check | Finding | Classification |
|---|---|---|
| Pointer offset | `ConvertFrom-SingleSidBuffer` reads pointer at offset 0 (`parent-source.ps1:452`, `child-source.ps1:389`); correct because `TOKEN_USER` starts with `SID_AND_ATTRIBUTES.Sid` | VERIFIED BY SOURCE |
| Full structure minimum size | Only `$headerSize = [IntPtr]::Size` (`parent-source.ps1:448`, `child-source.ps1:385`) is validated as the header minimum. Native `TOKEN_USER` is `SID_AND_ATTRIBUTES` = pointer + DWORD `Attributes` padded: 16 bytes on x64, 8 on x86. The `Attributes` field is ignored. On x64 a crafted 16-byte buffer with SID starting at offset 8 (inside the native `Attributes` field) passes the checks because `sidOffset (8) -ge headerSize (8)`. | VERIFIED BY SOURCE (defect) |
| `TOKEN_USER` struct declaration | `interop.cs:251-255` declares `public IntPtr User;` only, missing `Attributes`; `SID_AND_ATTRIBUTES` declared separately at lines 262-266; `TOKEN_GROUPS_HEADER` at 277-280; no `TOKEN_PRIVILEGES` struct. Same incomplete `TOKEN_USER` in `tests/fake-interop.cs:39-42` | VERIFIED BY SOURCE |
| SID pointer/bounds validation | `interop.cs:112-148` `TryGetSidSizeInBuffer`: buffer non-zero, pointer >= base, offset, offset+8 <= len, revision 1, subAuth <= 15, size `8 + count*4`, `offset+size <= len` in 64-bit; `ReadPointer`/`TryReadInt32` bounded (lines 200-240) | VERIFIED BY SOURCE |
| SID array layout | `TryComputeSidArrayLayout` `interop.cs:168-198`: pointerSize 4/8, count 0..10000, header and stride aligned, checked `long` arithmetic | VERIFIED BY SOURCE |
| Entries/SID containment, overlap/aliasing | `ConvertFrom-SidArrayBuffer` `parent-source.ps1:469-527` / `child-source.ps1:406-464`: count limit, entriesEnd check, entry stride, `sidOffset >= entriesEnd`, per-entry `sidRanges` equality (`sid_aliasing`) and interval overlap (`sid_overlap`) checks | VERIFIED BY SOURCE |
| Privileges | `ConvertFrom-PrivilegeBuffer` `parent-source.ps1:529-552`: count limit 10000, stride 12, entriesEnd, 4-byte alignment, checked `long` | VERIFIED BY SOURCE |
| Every production path uses hardened helpers | Parent preflight uses `ConvertFrom-SingleSidBuffer` (integrity) and `ConvertFrom-SidArrayBuffer` (groups) at `parent-source.ps1:588-628`; child uses `ConvertFrom-SingleSidBuffer` (line 679) and `ConvertFrom-SidArrayBuffer` (lines 699,719); all SID pointers go through `TryGetSidSizeInBuffer` | VERIFIED BY SOURCE |
| Malformed fixtures reach production converter logic | E tests call production converter functions extracted from transformed child package (`tests/token-preflight-suite.ps1:40-90`) with fake interop; fixture `valid` TokenUser places SID at offset 8 on x64 (`tests/fake-interop.cs:814-816`), matching the weak header and not a native 16-byte `TOKEN_USER` | VERIFIED BY SOURCE |

Remaining defect: the `TOKEN_USER` header minimum and the incomplete struct declaration. Because the fake fixture uses the same 8-byte layout, current synthetic tests do not expose the gap.

### F. Runtime qualification

- Parent: `Get-RuntimeQualificationInfo` `parent-source.ps1:387-401`, `Test-RuntimeQualification` `parent-source.ps1:403-424`.
- Child: `Get-RuntimeQualificationInfo` `child-source.ps1:324-338`, `Test-RuntimeQualification` `child-source.ps1:340-362`.
- Enforced contract in both: PS major 5, minor 1, edition exactly `Desktop` (`-cne 'Desktop'`), `Is64BitProcess` true, `Is64BitOperatingSystem` true, CLR major 4 / minor 0 / build 30319, runtime directory matching `(?i)\\Framework64\\v4\.0\.30319\\?$`. Fail-closed reasons: `not_powershell_5.1_desktop`, `not_x64_process`, `not_x64_os`, `unexpected_clr_runtime`, `runtime_info_missing`, `runtime_qualification_exception`.
- Synthetic provider hook exists: `tests/synth-lib.ps1:221-248` `Set-SyntheticRuntimeProvider` replaces `Get-RuntimeQualificationInfo`; `tests/fake-interop.cs:196-204` exposes `rtPsMajor`, `rtPsMinor`, `rtPsEdition`, `rtProcess64`, `rtOs64`, `rtClrMajor/Minor/Build`, `rtRuntimeDir`.
- Negative runtime tests: none reference `Test-RuntimeQualification` or the `rt*` config values. Group F in `tests/token-preflight-suite.ps1:190-256` exercises `Test-CallerPreflight` (the child helper extracted by `tests/validate.ps1:324`) and covers identity/token/group/privilege failures, not runtime qualification. The parent preflight function is not unit-tested by Group F.
- Classification: enforcement VERIFIED BY SOURCE; negative runtime tests for Parent and Child NOT TESTED.

### G. Shared capability-inventory parser

`shared-capability-parser.ps1`:

- Raw-byte SHA-256 before decoding: lines 328-336 (`ComputeHash($rawBytes)`, compare `-cne`).
- Strict UTF-8: line 339 `New-Object System.Text.UTF8Encoding($false, $true)` — throws on invalid bytes.
- Strict duplicate-aware parse: line 343 `ConvertFrom-JsonStrict` (embedded copy).
- Exact top-level schema: lines 347-355 (`workspace, readonly, workspace_by_cwd, writable_root_by_path`, exact count, ordinal `Contains`, `-cnotcontains`).
- Object types and counts: lines 361-365 (`workspace`/`readonly` strings, dictionaries, counts 10 and 129); SID regex lines 367-369 and per-key checks 375-386.
- Uniqueness/sort/digest: `HashSet[string]` with `StringComparer::Ordinal` line 390; unique count 141 line 395; `Sort(Ordinal)` line 396; newline join line 397; SHA-256 line 400; compare `-cne` line 404.
- Fail closed: every failure returns `$null`; `catch` returns `$null` (lines 406-408); no partial inventory returned.
- Production callers: parent loads shared parser from authenticated package (`parent-source.ps1:355-365`) and calls `Get-CapabilitySidInventory` in preflight (`parent-source.ps1:1191-1195`); child loads it from `$PackageSharedParserSource` (`child-source.ps1:783-805`) and calls it at line 825 with explicit path.
- Classification for implementation and production use: VERIFIED BY SOURCE. Direct negative tests for the shared parser (hash mismatch, invalid UTF-8, duplicate/case-variant keys, wrong types, unknown keys, invalid/duplicate SIDs, count, sorted hash) are NOT TESTED; only static parse (Group A) and the integration “invalid synthetic inventory” tampered/missing cases exist.

## 5. Synthetic coverage matrix A–L

Actual harness group labels differ from the requested A–L. Mapping below uses actual entrypoints, source names and latest `disp2` log counts. All latest counts are from the `disp2` log whose source hashes match current production files, but the process exit code is unconfirmed.

| Req. group | Actual entrypoint / files | Test names and count | Enumerated/looped, wired | Code type / interop | Latest log evidence | Missing scenarios | Legacy label notes |
|---|---|---|---|---|---|---|---|
| A Static and package integrity | `tests/validate.ps1:53-87` (Group A), `153-177` (Group G), `383-429` (G2); plus baseline runtime at `40-50` | Group A: 5 named parse/compile checks; Group G: Build succeeds, Launcher parses, Manifest digest matches, Manifest has 154 records (4); G2: 6 named production package checks; baseline runtime 4 | Named, wired directly | Source parse, C# compile via `Add-Type`, build/launcher package checks | 5 + 4 + 6 (+4 baseline) PASS in log | No test for schema/count rejection of malformed manifest, no explicit SHA256SUMS check | Actual Group A/G/G2 labels |
| B Launcher and package dispatch | `tests/validate.ps1:179-294` (H2–H5), `tests/integration-suite.ps1` I cases, `tests/validate.ps1:413-421` | Synthetic package Parent dispatch, Synthetic package Child dispatch, Corrupted synthetic package rejected, Build reproducible (hash), I wrong package digest rejected before dispatch, I parser tampering rejected before execution, Production launcher rejects corrupted strict parser before execution | Named/looped, wired | Real launcher template + copied `build.ps1`, synthetic payload; actual launcher logic | All logged PASS in disp2 | Invalid component identity, missing component, malformed package magic/version/count/trailing bytes, wrong digest before dispatch are not individually tested in one matrix | `validate.ps1` labels H/G2 |
| C Parent/Child protocol | `tests/protocol-suite.ps1`, invoked at `tests/validate.ps1:318` | `C protocol accepts valid preflight/record/summary/completion`; 124 `C protocol rejects: ...` cases (125 total); generated from loops/data (`kinds`, match value lists, named `invokeInvalid` calls) | Data-driven, wired via `Invoke-GroupCProtocolTests` | Production `Test-ParentBatchOutput` + embedded parser extracted from parent | 125 PASS in disp2 | No direct Child embedded-parser parity; no explicit standalone-vs-embedded equality test | Actual Group C |
| D Child first-error stop | `tests/integration-suite.ps1:124-176`, invoked `tests/validate.ps1:341` | 16 `D first-error stop: <stage>` cases (process open through handle-close failures); `I child crash rejected by parent` at `tests/integration-suite.ps1:502-518` | Data-driven 16-case list, wired | Transformed production child via synthetic package + fake interop (no real APIs) | 16 D + I crash PASS in disp2 | No child test for malformed input beyond protocol fixture; child crash test is separate | Actual Group D |
| E Token/SID buffer parsing | `tests/token-preflight-suite.ps1:92-188`, invoked `validate.ps1:330` | 71 tests: TokenUser valid (1) + malformed (14); TokenGroups valid (3) + malformed (18); TokenRestrictedSids valid (3) + malformed (18); TokenPrivileges valid (3) + malformed (11) | Looped mode arrays + named specs, wired | Extracted production child converter functions (transformed source) + fake interop | 71 PASS in disp2 | Unreferenced fake modes: `sidPointsToHeader`, `sidPointerToEntries`, `sidAliasing`, `sidOverlap`, `sidMismatch`, `sizingUnexpected`; no full `TOKEN_USER` 16-byte/Attributes overlap case; no x86 layout case; `valid` TokenUser uses offset-8 header | Actual Group E |
| F Preflight and runtime qualification | `tests/token-preflight-suite.ps1:190-257`, invoked `validate.ps1:333` | 49 `F synthetic preflight: <case>` cases (valid identity/token + identity/token/elevation/integrity/group/privilege/close failures) | Data-driven 49-case list, wired | Child `Test-CallerPreflight` extracted from transformed child + fake interop | 49 PASS in disp2 | No runtime-qualification negative cases for Parent or Child (wrong PS version/edition, wrong process/OS arch, wrong CLR, wrong runtime dir, missing/null/malformed provider, provider exception); Parent preflight not unit-tested | Actual Group F |
| G Strict JSON, casing and escapes | `tests/validate.ps1:89-151` (inline script written to `tests/js-test-tmp.ps1`), `tests/protocol-suite.ps1:261-305` | Inline Group B: 11 `T` cases (valid, dup, trailing, types, escdup, trailcomma, nesteddup, null, emptyobj, leadzero, invesc) aggregated as `Strict JSON parser all tests pass`; protocol suite adds casing/escape cases | Inline 11 cases; protocol cases driven/looped | Standalone `json-strict-parser.ps1` (but see hardcoded path); production parent parser via protocol suite | `Group B: 1 PASS` aggregated; protocol 125 PASS | No tests for depth/nesting limit, uppercase hex digits, many number forms (exponent, negative, overflow), raw unpaired surrogate string, standalone/embedded parity; inline script hardcodes `\\wsl.localhost\Ubuntu\...` worktree path at `validate.ps1:142` | Actual Group B/C; requested G not a label |
| H Six-batch synthetic integration | `tests/integration-suite.ps1:179-382`, invoked `validate.ps1:348` | 5 H checks: synthetic manifest (154, bands, disjoint PIDs), synthetic package, packaged parent six-batch completion, recorded child invocations/exit codes/JSONL/PID sets; plus production build check in G2 | Named/assertion blocks, wired | Synthetic manifest/inventory, transformed production parent/child via real launcher + copied build; fake interop | 5 H PASS in disp2 (H_TRACE shows 6 batches, 154 records, unique PIDs, parent_exit=0) | No assertion that tests cannot call production `Test-ParentBatchOutput` replica; integration uses transformed production code as designed | Actual Group H |
| I Failure injection | `tests/integration-suite.ps1:384-618`, invoked `validate.ps1:350` | I: wrong package digest, parser tampering, invalid synthetic inventory (2 cases), parent preflight failure, child preflight failure, child crash, child timeout, 11 protocol fault cases, 7 target failure cases | Data-driven cases, wired | Real launcher/synthetic package; protocol fault uses `tests/fault-child-source.ps1` test-only replica; synthetic child for target failures | 49 PASS in D/H/I block in disp2 | No descendant-pipe-retention case; no failed-termination case; no stalled-read case | Actual Group I |
| J Timeout, termination and pipe liveness | `tests/integration-suite.ps1:520-543` (timeout) only | `I child timeout killed and proven exited`; no tests for `Complete-TaskWithTimeout`, `Complete-ProcessStreams`, `Wait-BoundedProcessExit`, `Stop-BoundedProcess` | Named single case, wired via I | Real parent timeout path against synthetic child | 1 PASS in disp2 | Completed/faulted/canceled/null/incomplete tasks; stalled stdout/stderr; large stdout/stderr; descendant retaining pipe; failed termination; termination returning while child alive; no unsafe retry; exact timeout duration and final status | Requested J not an actual label |
| K Structural stderr classification | None dedicated; only `StderrFatal` boolean in `tests/protocol-suite.ps1:257-258` and empty stderr checks in integration | `C protocol rejects: fatal stderr` (bool input, not `Test-BenignStderr`) | Named single protocol case | Does not call `Test-BenignStderr` | 1 protocol PASS in disp2 | All K cases: valid progress-only CLIXML, mixed progress/error, embedded benign substrings, malformed XML, DTD, wrong root, unknown tags, unexpected attributes, unknown record types, empty/whitespace, standalone benign message, benign mixed with unrelated content | Requested K not an actual label |
| L Shared capability-inventory parser | `tests/validate.ps1:73-77` (static parse), `tests/integration-suite.ps1:445-472` (invalid synthetic inventory) | Shared parser parses (PS 5.1); I invalid synthetic inventory: tampered bytes, missing file | Named, wired | Production shared parser loaded via synthetic package transform | 1 static PASS + 2 I inventory PASS in disp2 | Direct cases: invalid UTF-8, exact duplicate properties, wrong object/array/scalar types, unknown keys, case-variant keys, invalid SIDs, duplicate SIDs, incorrect record count, incorrect canonical sorted SID hash, ordinal sorting/determinism | Requested L not an actual label |

Evidence notes:
- Historical `verification-log.txt` records `=== Summary: 299 passed, 0 failed ===` (336 lines, historical hash `adec49...`) and matches the expected historical hash. It is historical, not evidence that the current worktree passed.
- The `disp2` log is newer and records `319 passed, 1 failed`; it is not promoted to a confirmed completed run because no exit code exists.
- Counts in source and counts in the log differ where tests are data-driven; source includes generated cases and helper functions that are not tests.

## 6. Package and immutable-evidence integrity

| Item | Observed | Classification |
|---|---|---|
| `manifest.json` raw SHA-256 | `31c1caed62c515678a2f387ba93d6b5023bb8e62d57b2b990833167c2a5dc45e` (matches expected; also equals HEAD) | VERIFIED |
| `manifest.sha256` canonical digest | `94a67641ad0ccbc6a6e10557e0cd3aa338897ffccf399fc83c9bb5e00905fc17` | VERIFIED |
| Manifest records / bands | 154 unique PIDs; bands 66, 48, 17, 13, 9, 1 | VERIFIED BY SOURCE (computed) |
| Immutable manifest unchanged | worktree == HEAD == expected | VERIFIED |
| `verification-log.txt` | `adec49c8abbdf874eae63e1286209a235bf06f6cc87e0be24cd8e211d67670c5` = expected historical | VERIFIED |
| `synthetic-integration-evidence.json` | `e6806abd4fcebecec120b875e34d957aff1539ea445494b3d305d811ba9ed13d` = expected historical | VERIFIED |
| `SHA256SUMS` | 21 entries; `sha256sum -c` reports 8 mismatches: `child-source.ps1`, `interop.cs`, `json-strict-parser.ps1`, `parent-source.ps1`, `shared-capability-parser.ps1`, `tests/fake-interop.cs`, `tests/protocol-suite.ps1`, `tests/synth-lib.ps1` | RESOLVED in Task 1 (was stale) |
| `REVIEW.md` | Matches `SHA256SUMS`, but describes the older 299-pass run and 129999-byte package `394728aa...`; claims timeout “bounded retry” although `Stop-BoundedProcess` explicitly does not retry (`parent-source.ps1:1070-1076`) and claims a current production package digest that no longer matches current sources. It is stale relative to current source. | VERIFIED (stale) |
| `launcher.ps1` | Local `launcher.ps1` embeds expected hash `394728aa681b1eb80123088df7081138b938a138b39a09c5462704d4081463da` and payload digest `394728aa...` (129999 bytes). Current sources build to `a3e86f0ac54f93d0ef452d64889d754b3b6e6d4ac1ab84d52689e3b786dcb8d5` (181331 bytes). Local launcher is stale and would execute older components. `disp2` launcher was rebuilt during its run to `a3e86f0a...`. | RESOLVED in Task 1 (was defect) |
| `disp2` copy vs local source | matches local production/test sources except `launcher.ps1` and regenerated `synthetic-integration-evidence.json` | VERIFIED |
| `review-artifacts/phase36-build-v1-repair/` | does not exist | VERIFIED |
| Root-level evidence copies | none | VERIFIED |
| Historical evidence as current proof | `REVIEW.md` and `verification-log.txt` are historical; they must not be counted as the latest execution result | VERIFIED |

The manifest hash proves byte integrity only. It does not prove functional correctness.

Post-audit update (Task 1): the stale `launcher.ps1` and stale `SHA256SUMS` findings above are resolved. Installed `launcher.ps1` SHA-256 is `e94d47a32ca36e5a84c45d253637e58da7b4220c233b84e819b4944fe9269449`; it embeds package digest `a3e86f0ac54f93d0ef452d64889d754b3b6e6d4ac1ab84d52689e3b786dcb8d5` (181331 bytes), independently verified against current inputs. Regenerated `SHA256SUMS` SHA-256 is `bf6ae9afd488589aba9d36d2854cb522019f145c79e70a1435a11a71916ca216` and all 21 checksums report `OK`. `REVIEW.md` remains stale (B11). See section 10.

## 7. Prioritized blockers

| ID | Priority | Blocker | Evidence (paths/lines) | Impact | Closure demonstration |
|---|---|---|---|---|---|
| B1 (RESOLVED) | P0 | RESOLVED in Task 1 (2026-12-21). Local `launcher.ps1` embeds a stale payload and hash, not current production sources | `review-artifacts/phase36-build-v1/launcher.ps1:22` expected hash `394728aa...`; computed current package digest `a3e86f0a...` (181331 bytes) from current `interop.cs`, `shared-capability-parser.ps1`, `manifest.json`, `parent-source.ps1`, `child-source.ps1`. Local payload decomposes to 129999 bytes (`394728aa...`). | Anyone running the worktree launcher would execute the older parent/child package, not the audited source. | Rebuild `launcher.ps1` with `build.ps1`; confirm local `launcher.ps1` expected hash equals the computed package digest; update `SHA256SUMS`. |
| B2 | P1 | Harness has a stale, failing transform-count assertion | `tests/validate.ps1:322`: `($synthSet.Transforms.Count -eq 20)`; actual transforms=22; `disp2` log line 163: `FAIL: Synthetic component substitutions exact-count recorded -- Transforms=22`; transforms built in `tests/synth-lib.ps1:288-350` (3 shared + 10 parent + 9 child = 22). | The suite cannot pass as written; the latest run records 1 failed test. | Update expected count to the actual transform count (22) or derive it explicitly; rerun with a recorded harness exit code. |
| B3 | P1 | `TOKEN_USER` full-structure size is not validated; incomplete struct declaration | `parent-source.ps1:448-459` / `child-source.ps1:385-396`: `$headerSize = [IntPtr]::Size`, `$sidOffset -lt $headerSize`; `interop.cs:251-255` `TOKEN_USER { public IntPtr User; }`; native `TOKEN_USER` is `SID_AND_ATTRIBUTES` (pointer + DWORD Attributes padded to 16 bytes x64). Fixture `tests/fake-interop.cs:814-816` uses 8-byte header. | A malformed/truncated native buffer where the SID starts at offset 8 on x64 (overlapping the native Attributes field) is accepted. Hardening contract in `interop.cs` comments is not met. | Validate full `TOKEN_USER` size (`IntPtr.Size + 4` rounded to pointer alignment; 16 on x64 / 8 on x86) and reject `sidOffset < full size`; correct struct declaration; add a synthetic case where SID points at offset 8 and expect `sid_overlaps_header`. |
| B4 | P1 | No runtime-qualification negative tests for Parent or Child | `parent-source.ps1:387-424`, `child-source.ps1:324-362` implement checks; `tests/synth-lib.ps1:221-248` and `tests/fake-interop.cs:196-204` expose hooks; grep shows zero test references to `Test-RuntimeQualification` or `rt*` values. | Fail-closed runtime behavior is source-verified but untested; the harder negative cases (wrong edition/arch/CLR/dir/provider exception) could regress silently. | Add a synthetic runtime matrix covering wrong PS version/edition, wrong process/OS x64 flags, wrong CLR family, wrong runtime directory, missing/null/malformed provider values, provider exception, for both Parent and Child qualification functions, asserting reason strings. |
| B5 | P1 | Significant requested token/SID malformed scenarios exist in fake interop but are not wired into tests | `tests/fake-interop.cs` has modes `sidPointsToHeader`, `sidPointerToEntries`, `sidAliasing`, `sidOverlap`; `tests/token-preflight-suite.ps1:101-102,129-131,180` mode lists omit them. No x86/`TryComputeSidArrayLayout` 4-byte test. | Pointer-into-header, pointer-into-entries, aliasing and overlap checks in `parent-source.ps1:507-521` / `child-source.ps1:444-458` lack execution evidence. | Add those modes to the E malformed lists and assert the expected reason (`sid_overlaps_header_or_entries`, `sid_aliasing`, `sid_overlap`, `sid_overlaps_header`), plus an explicit layout test for pointer sizes 4 and 8. |
| B6 | P1 | Structural stderr classifier has no tests | `parent-source.ps1:865-976`; grep shows no test references `Test-BenignStderr`, CLIXML, DTD, `Objs`, or `Preparing modules`. Protocol suite only passes `StderrFatal` boolean. | Acceptance of progress CLIXML and rejection of mixed/DTD/wrong-root content is unverified. | Add table-driven K tests calling production `Test-BenignStderr` with valid progress-only CLIXML, mixed progress+error, embedded benign substring, malformed XML, DTD, wrong root, unknown tag, unexpected attribute, unknown record type, empty/whitespace, standalone benign, and benign mixed with unrelated content. |
| B7 | P1 | Timeout/pipe helper edge cases are untested | `parent-source.ps1:979-1083`; only `I child timeout killed and proven exited` (`tests/integration-suite.ps1:520-543`) and child crash are present; grep finds no tests for `Complete-TaskWithTimeout`, `Complete-ProcessStreams`, `Wait-BoundedProcessExit`, `Stop-BoundedProcess`, faulted/canceled/null tasks, stalled reads, large streams, descendant pipe retention or failed termination. | Bounded task/stream behavior is source-verified but not regression-tested; edge cases could hang or misclassify. | Add synthetic J tests for completed/faulted/canceled/null/incomplete tasks, stalled stdout/stderr reads, large stdout/stderr, descendant retaining inherited pipe, failed termination, and termination returning while the direct child is alive. |
| B8 | P1 | Group B strict-parser test hardcodes a WSL worktree path and sources the worktree copy, not the package under test | `tests/validate.ps1:142`: `. '\\wsl.localhost\Ubuntu\home\[redacted-user]\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\json-strict-parser.ps1'`. | When the harness runs from a copied directory (`disp2`), Group B still reads the worktree test file; on another machine/distro the path fails. This weakens test isolation and portability. | Source `json-strict-parser.ps1` from `$buildDir` (or embed the test text), remove the absolute path, and rerun Group B in a disposable copy. |
| B9 | P1 | Shared capability parser negative coverage is missing | `shared-capability-parser.ps1:321-408`; tests only static parse and tampered/missing synthetic inventory (`tests/validate.ps1:73-77`, `tests/integration-suite.ps1:445-472`). | Hash mismatch, invalid UTF-8, duplicate/case-variant keys, wrong types, unknown keys, invalid/duplicate SIDs, count and canonical sorted hash rejection are unverified. | Add Group L tests using synthetic fixture bytes for each failure; assert `$null` and no partial inventory; include valid synthetic fixture for positive control. |
| B10 (RESOLVED) | P2 | RESOLVED in Task 1 (2026-12-21). Audit finding: `SHA256SUMS` was stale for 8 files | `review-artifacts/phase36-build-v1/SHA256SUMS`; `sha256sum -c` reports mismatches listed in section 6. It also lists the stale `launcher.ps1` as valid. | Integrity manifest does not describe the current dirty tree. | Regenerate `SHA256SUMS` after all source and launcher changes stabilize. |
| B11 | P2 | `REVIEW.md` is stale and contains inaccurate statements about current source | `REVIEW.md`: says 299 passed/0 failed, package 129999 bytes `394728aa...`, “Timeout handling uses Process.Kill() plus bounded retry”; actual code has no retry (`parent-source.ps1:1070-1076`) and current package is 181331 bytes `a3e86f0a...`. | Reviewers may mistake historical results for current state and may be misled about termination behavior. | Update `REVIEW.md` from the current source and latest confirmed run; keep historical evidence clearly labeled historical. |
| B12 | P2 | JSON parser has no explicit nesting/depth bound | `json-strict-parser.ps1:200-276`, parent `215-291`, child `216-292`; no depth counter. | Deeply nested input can exhaust the PowerShell stack; no intentional bound exists. | Add an explicit depth limit with a defined error and a synthetic test for exceeding it. |
| B13 | P2 | Latest `disp2` run lacks a retrievable exit code; no prior audit result existed in this session | `disp2/run.log` ends with summary; no exit-status line; prior session result not available as a file. | The final outcome cannot be claimed as a completed successful or failed run. | Future disposable runs should capture and store the harness process exit code with the log and source hashes. |

## 8. Recommended next task

Post-audit update (2026-12-21): item 2 below (rebuild `launcher.ps1`, regenerate `SHA256SUMS`) is now complete under Task 1. Updating `REVIEW.md` (B11) remains open.

Next narrowly scoped implementation task:
1. Repair the harness assertion at `tests/validate.ps1:322` to expect the actual 22 recorded synthetic transforms (or compute the expected value from the transform definitions), and remove the hardcoded WSL path at `tests/validate.ps1:142` by sourcing the parser relative to `$buildDir`. Add a focused assertion that the transform labels/count match the definitions.
2. Update `REVIEW.md` with clearly labeled historical vs current evidence.

Verification assignment:
- Run the harness in a fresh disposable copy and capture the exact process exit code and log; require the exit code to be recorded alongside source hashes.
- Address B3 (`TOKEN_USER` full-structure size) and B4–B9 coverage in the next narrowly scoped follow-up, each with bounded synthetic regression tests.

Not started. Recommended only.

## 9. Audit limitations and reviewer status

- No previous audit report for this session was available to reuse; all evidence above was collected fresh with read-only inspections. Earlier handoff figures (6 modified files, ~9 untracked, 299/319 runs) were not assumed and were re-established.
- The `disp2` harness exit code is not recorded and the prior OpenCode session result is not available as a file. The run outcome is therefore classified as Unknown / not independently established even though a complete summary line exists.
- `disp2` copied source files match current production source hashes for all production components; the `disp2` launcher was regenerated during its run. Post-audit Task 1 subsequently rebuilt the local `launcher.ps1` from the same current inputs and verified it independently (section 10).
- Tests were not executed, no scripts were run, the real host inventory was not accessed, no real processes or tokens were inspected, and no six-batch census was performed.
- Task 1 repair (section 10) performed static parsing and independent package-container verification only. It did not execute the launcher in Parent or Child mode, did not run the repository validation harness, and did not validate actual Parent/Child execution, real Windows process/token/SID APIs, real host identity or privileges, full test-harness results, Groups B–L closure, the `disp2` harness exit code, or production readiness.
- Verification roles not yet completed against the same exact revision: ChatGPT independent source/specification challenge, Arena GitHub-side review, CodeRabbit automated review, and user final authorization. No reviewer is claimed to have reviewed this revision.
- The audit created transient decode/temp files outside the repository using shell redirection; they were removed. No repository file, log, script or directory was created, edited, moved or deleted during the audit. This report was published afterward on a new review branch with user authorization.
- A limitation of the synthetic layer: `tests/fake-interop.cs` and the frozen historical evidence contain hashes/results from earlier revisions; they must not be counted as execution evidence for the current tree unless tied to matching current source hashes and a confirmed exit code.
- Redaction note for this public artifact: host username, host-specific path segments, real user SID values and real capability-inventory hashes were removed. Code paths, line numbers, synthetic fixture values and non-sensitive evidence hashes are retained.

Repository modifications during the audit: NOT PERFORMED.
Tests/scripts executed during the audit: NOT PERFORMED.
Real host inventory access: NOT PERFORMED.
Real process/token inspection: NOT PERFORMED.
Real six-batch census: NOT PERFORMED.
Commit/push/PR/merge during the audit: NOT PERFORMED.

## 10. Post-audit update — Task 1 repair completed (2026-12-21)

Scope: narrowly scoped repair of the stale launcher and checksum inventory. The audit sections above remain the historical record of the pre-repair worktree.

### Outcome

- Decision: `COMPLETED — launcher and checksum inventory verified`.
- Blockers resolved: **B1** (stale `launcher.ps1`) and **B10** (stale `SHA256SUMS`).
- Files changed relative to the pre-repair snapshot: only `review-artifacts/phase36-build-v1/launcher.ps1` and `review-artifacts/phase36-build-v1/SHA256SUMS`.
- Repository root, branch (`review/phase36-build-v1-fix`) and HEAD (`32e55a2b34341fd59f199f0b929fd6c094e0f808`) unchanged.
- Worktree structure unchanged: 8 modified tracked files, 9 untracked files, 0 staged, 0 deleted, 0 renamed. `git diff --check` remains clean. No files were staged.
- All 15 other dirty files remain byte-identical. No temporary files remain in the repository. File permissions and ownership stayed unchanged.
- Task 1 source changes were not committed, pushed, merged, or turned into a pull request. Only this report update was published on the audit branch.

### Artifact values after repair

| Item | Before | After |
|---|---|---|
| `launcher.ps1` SHA-256 | `a795879d6d67fa8d00ecc8c2f65cdc54e17205bb6ed7e0a47f935073a8cbaa98` | `e94d47a32ca36e5a84c45d253637e58da7b4220c233b84e819b4944fe9269449` (46422 bytes) |
| `launcher.ps1` embedded package digest | `394728aa681b1eb80123088df7081138b938a138b39a09c5462704d4081463da` (129999 bytes) | `a3e86f0ac54f93d0ef452d64889d754b3b6e6d4ac1ab84d52689e3b786dcb8d5` (181331 bytes) |
| `SHA256SUMS` SHA-256 | `d551f6c7bd49a219943102fe672b945ffc75e036fd1869fa249f4ae9fb2899e0` | `bf6ae9afd488589aba9d36d2854cb522019f145c79e70a1435a11a71916ca216` (21 entries) |
| `manifest.json` raw SHA-256 | `31c1caed62c515678a2f387ba93d6b5023bb8e62d57b2b990833167c2a5dc45e` | unchanged `31c1caed62c515678a2f387ba93d6b5023bb8e62d57b2b990833167c2a5dc45e` |
| `manifest.sha256` SHA-256 | `932c9cc9872ff1c6ca09e2501d1a57125ea196d0d161036d7f9f28a5177d227b` | unchanged `932c9cc9872ff1c6ca09e2501d1a57125ea196d0d161036d7f9f28a5177d227b` |

### Build and independent verification

- The existing builder ran in an isolated Windows temp staging directory outside the Git worktree (path resolved dynamically and not published).
- Runtime: Windows PowerShell 5.1.26100.10248, Desktop edition, 64-bit process and OS, CLR 4.0.30319.42000, runtime directory `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\`.
- Staged inputs: exactly the six build inputs (`build.ps1`, `interop.cs`, `shared-capability-parser.ps1`, `manifest.json`, `parent-source.ps1`, `child-source.ps1`); their staged SHA-256 values matched the preflight snapshot.
- Builder invocation: `build.ps1 -OutputFile launcher.ps1` under Windows PowerShell 5.1 with `-NoProfile -NonInteractive`.
- Builder process exit code: `0`.
- Builder output: 5 components, package size 181331 bytes, package SHA-256 `a3e86f0a...`, compressed 30565 bytes, Base64 40756 chars.
- Independent verification under Windows PowerShell 5.1:
  - `System.Management.Automation.Language.Parser.ParseFile`: 0 parse errors (802 tokens, `ScriptBlockAst`).
  - Exactly one valid `$expectedHash` assignment and one valid `$payloadBase64` assignment; no duplicates or malformed matches.
  - Base64 decode and .NET GZip decompression: OK; decompressed package is 181331 bytes.
  - Computed package SHA-256 `a3e86f0ac54f93d0ef452d64889d754b3b6e6d4ac1ab84d52689e3b786dcb8d5` equals the embedded digest and the expected target digest.
  - Container magic `P36PKG1`, version `1`, component count `5`.
  - No duplicate, missing, or unexpected components; zero trailing bytes.
  - The launcher was not executed. No `Add-Type`, no `interop.cs` compilation, no production process/token/SID API calls, and no payload code execution occurred.

| Order | Component | Bytes | SHA-256 | Byte-equal to staged input |
|---:|---|---:|---|---|
| 1 | `interop.cs` | 9967 | `6f75071ffa9ab0e8923dfcda252c96fee51dfcd5586c3203e92dae6487b4d42a` | True |
| 2 | `shared-capability-parser.ps1` | 19177 | `3f1485c8700497888c35a96c368b86ce32f750cfd2e86d589648534066e35b8e` | True |
| 3 | `manifest.json` | 36339 | `31c1caed62c515678a2f387ba93d6b5023bb8e62d57b2b990833167c2a5dc45e` | True |
| 4 | `parent-source.ps1` | 67752 | `73438b641a2699ff50cf51ac0ce42d9262b005cb307314fbbbe36b893390c180` | True |
| 5 | `child-source.ps1` | 47960 | `f35f7ed7698f8cb7d19e0d9e743cdf0f262e4370fb6b1e1aa0c3527fe8fb064e` | True |

### Checksum inventory and immutable manifest

- `SHA256SUMS` was validated before editing: 21 entries, all relative paths, no traversal, no duplicates, no absolute paths, all listed files present, `launcher.ps1` listed exactly once, and `SHA256SUMS` does not hash itself.
- Paths and ordering were preserved; format, encoding, line endings, and trailing newline were preserved.
- `sha256sum -c SHA256SUMS` from the package directory: exit `0`, 21 `OK`, 0 failures.
- Manifest values unchanged before and after: raw SHA-256 `31c1caed...`, canonical digest `94a67641ad0ccbc6a6e10557e0cd3aa338897ffccf399fc83c9bb5e00905fc17`, 154 records, batch sizes 66, 48, 17, 13, 9, 1.
- `manifest.json` and `manifest.sha256` were not modified.

### Remaining blockers and limitations

Remaining open audit blockers: B2–B9 and B11–B13. This repair did not address them:

- B2 (P1): stale transform-count assertion at `tests/validate.ps1:322` (expects 20; actual 22).
- B3 (P1): `TOKEN_USER` full-structure validation and struct declaration.
- B4–B9 (P1): missing runtime-provider, token/SID mode, structural stderr, timeout/pipe edge-case, hardcoded-path, and shared capability-parser negative tests.
- B11 (P2): `REVIEW.md` remains stale.
- B12 (P2): JSON parser has no explicit nesting/depth bound.
- B13 (P2): `disp2` harness exit code is not recorded.

Task 1 did not validate actual Parent/Child execution, real Windows process/token/SID APIs, real host identity or privileges, the full test harness, Groups B–L closure, the `disp2` harness exit code, or production readiness. Real process/token inspection and the real six-batch census were not performed.
