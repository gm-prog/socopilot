diff --git a/README.md b/README.md
index 804c971..6b86ab5 100644
--- a/README.md
+++ b/README.md
@@ -50,7 +50,7 @@ This repository is linked to GitHub:
 ### 1. Prepare environment
 
 ```powershell
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 copy .env.example .env
 ```
 
diff --git a/docker/docker-compose.yml b/docker/docker-compose.yml
index 2da59be..22acedb 100644
--- a/docker/docker-compose.yml
+++ b/docker/docker-compose.yml
@@ -46,7 +46,7 @@ services:
     ports:
     - 127.0.0.1:11434:11434
     volumes:
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
     restart: unless-stopped
 
   api:
diff --git a/review-artifacts/phase36-build-v1/REVIEW.md b/review-artifacts/phase36-build-v1/REVIEW.md
index a17037d..49b7fce 100644
--- a/review-artifacts/phase36-build-v1/REVIEW.md
+++ b/review-artifacts/phase36-build-v1/REVIEW.md
@@ -31,8 +31,8 @@ remain NOT RUN. No real target process, token, or host state was inspected.
 
 - Four-field schema: `workspace`, `readonly`, `workspace_by_cwd` (10 entries), `writable_root_by_path` (129 entries)
 - Validates exact keys, value types, cardinalities
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 - Ordinal string comparison for SID sorting
 - 141 unique SIDs
 
diff --git a/review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt b/review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt
index da2522e..7c1b4e7 100644
--- a/review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt
+++ b/review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt
@@ -1,11 +1,11 @@
 Phase 3.6 read-only handoff verbatim capture
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 Capture date: 2026-12-21 (environment date)
 Capture method: read-only git diff / file reads; artifact written only under Windows temp.
 Numbered parts: 1-6 complete modified-file diffs; 7-15 complete new-file diffs; then complete evidence/document contents.
 
 === git rev-parse --show-toplevel (exit 0) ===
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 
 === git branch --show-current (exit 0) ===
 review/phase36-build-v1-fix
@@ -109,8 +109,8 @@ index a17037d..022e904 100644
 -
 -- Four-field schema: `workspace`, `readonly`, `workspace_by_cwd` (10 entries), `writable_root_by_path` (129 entries)
 -- Validates exact keys, value types, cardinalities
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 -- Ordinal string comparison for SID sorting
 -- 141 unique SIDs
 -
@@ -404,15 +404,15 @@ index a17037d..022e904 100644
 +canonical digest
 +`94a67641ad0ccbc6a6e10557e0cd3aa338897ffccf399fc83c9bb5e00905fc17`
 +(154 records). The approved capability-inventory hashes in production source
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +(sorted); the real inventory was not read or revalidated.
 +
 +## NOT RUN (no authorization, not performed)
 +
 +- Real target PID inspection or real process/token queries.
 +- Caller-token preflight or native token APIs against the current host process.
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +- The real six-batch census.
 +- Production Parent/Child execution on the host.
 +- UAC elevation, privilege, ACL, registry or other host-state changes.
@@ -697,7 +697,7 @@ index 3b99ca8..cce50c6 100644
 -if ($manifest -isnot [array]) { $manifest = @($manifest) }
  
 -# ---- Capability SID inventory (independent verification) ----
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 -$capSidResult = Get-CapabilitySidInventory -Path $capSidPath
 -if ($null -eq $capSidResult) {
 -    $preflightObj = [ordered]@{
@@ -819,8 +819,8 @@ index 3b99ca8..cce50c6 100644
  
 -# Check identity
 -$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
  
 -if ($identity.Name -ne $expectedUser) {
 -    $preflightOk = $false
@@ -940,8 +940,8 @@ index 3b99ca8..cce50c6 100644
 +        $result.Ok = $false; $result.Reason = 'not_powershell_5.1_desktop'; return $result
 +    }
 +    $identity = Get-CurrentIdentity
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +
 +    $tokHandle = [IntPtr]::Zero
 +    $opened = [P36Interop]::OpenProcessToken((Get-CurrentProcessHandle), 0x0008, [ref]$tokHandle)
@@ -1340,7 +1340,7 @@ index 3b99ca8..cce50c6 100644
 +if ($manifest -isnot [array]) { $manifest = @($manifest) }
 +
 +# ---- Capability SID inventory (independent verification) ----
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +$capSidResult = Get-CapabilitySidInventory -Path $capSidPath
 +if ($null -eq $capSidResult) {
[REDACTED: host-specific content removed for public review]
@@ -1401,8 +1401,8 @@ index 3b99ca8..cce50c6 100644
  
 -# ---- Process and token inspection ----
  $codexSids = @(
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 @@ -305,396 +730,18 @@ $stopReason = "NONE"
  
  foreach ($entry in $batchManifest) {
@@ -2012,7 +2012,7 @@ index 4851536..45086a1 100644
  $TIMEOUT_SECONDS = 15
  $MAX_CMDLINE_CHARS = 32000
 @@ -47,88 +188,6 @@ $CODEX_SIDS = @(
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
  )
  
 -# ---- Embedded interop source (canonical copy of interop.cs) ----
@@ -2181,8 +2181,8 @@ index 4851536..45086a1 100644
      }
 -    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
 +    $identity = Get-CurrentIdentity
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
  
 -    # Token elevation type (18) and integrity level (25) and privileges (3) and groups (2)
      $tokHandle = [IntPtr]::Zero
@@ -2980,7 +2980,7 @@ index 98180f8..672fd9f 100644
 +
 +# Prepend dot-source to the test script
 +$jsContent = Get-Content -Path $jsTestScript -Raw
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +Set-Content -Path $jsTestScript -Value $jsContent -Encoding UTF8
 +
 +$jsResult = & $psExe -NoProfile -ExecutionPolicy Bypass -File $jsTestScript 2>&1
@@ -3683,7 +3683,7 @@ index 0000000..91cbd4f
 +    "syntheticManifestRawHash":  "e0725717a46c09148cfe04f02d28ee925dee9dd79ae7e691639e36a15166067f",
 +    "syntheticInventoryRawHash":  "1d16e20a94f36b072a3979cf9eb1458bb90f6910bf3ba3097b57f315a5bc1bcd",
 +    "syntheticInventorySortedHash":  "fc7dbf75ff511b50951ebce959c0e60d93f5cad59daaf7caf8c8cc87f1f65b90",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +    "packageDigest":  "8ce379699e74eaecca930693515e4a1f4a9ba6abb7c43f215c87b035d5a102c0",
 +    "packageCompressedBytes":  25068,
 +    "packageComponentNames":  [
@@ -3702,7 +3702,7 @@ index 0000000..91cbd4f
 +                        "expectedRecords":  66,
 +                        "childProcessId":  17556,
 +                        "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +                        "exitCode":  0,
[REDACTED: host-specific content removed for public review]
 +                        "stderr":  "",
@@ -3714,7 +3714,7 @@ index 0000000..91cbd4f
 +                        "expectedRecords":  48,
 +                        "childProcessId":  27644,
 +                        "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +                        "exitCode":  0,
[REDACTED: host-specific content removed for public review]
 +                        "stderr":  "",
@@ -3726,7 +3726,7 @@ index 0000000..91cbd4f
 +                        "expectedRecords":  17,
 +                        "childProcessId":  28228,
 +                        "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +                        "exitCode":  0,
[REDACTED: host-specific content removed for public review]
 +                        "stderr":  "",
@@ -3738,7 +3738,7 @@ index 0000000..91cbd4f
 +                        "expectedRecords":  13,
 +                        "childProcessId":  27740,
 +                        "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +                        "exitCode":  0,
[REDACTED: host-specific content removed for public review]
 +                        "stderr":  "",
@@ -3750,7 +3750,7 @@ index 0000000..91cbd4f
 +                        "expectedRecords":  9,
 +                        "childProcessId":  27812,
 +                        "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +                        "exitCode":  0,
[REDACTED: host-specific content removed for public review]
 +                        "stderr":  "",
@@ -3762,7 +3762,7 @@ index 0000000..91cbd4f
 +                        "expectedRecords":  1,
 +                        "childProcessId":  26436,
 +                        "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +                        "exitCode":  0,
[REDACTED: host-specific content removed for public review]
 +                        "stderr":  "",
@@ -6076,15 +6076,15 @@ index 0000000..46eafaa
 +    New-Item -ItemType Directory -Path $traceDir -Force | Out-Null
 +
 +    $transforms = New-Object 'System.Collections.Generic.List[object]'
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +    $prodCodex = @(
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +    )
 +    $synthCodex = @(
[REDACTED: host-specific content removed for public review]
@@ -6689,7 +6689,7 @@ index 0000000..e62fb05
 +++ b/review-artifacts/phase36-build-v1/verification-log.txt
 @@ -0,0 +1,336 @@
 +=== Phase 3.6 Safe Validation Harness ===
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +Branch: review/phase36-build-v1-fix
 +Base commit: 32e55a2b34341fd59f199f0b929fd6c094e0f808
 +
@@ -6976,15 +6976,15 @@ index 0000000..e62fb05
 +PASS: H synthetic manifest: 154 records, band counts, disjoint synthetic PIDs
 +PASS: H synthetic package: exact 5 components, digest, compressed bytes
 +PASS: H packaged parent six-batch completion and reconciliation
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +PASS: H recorded child invocations, exit codes, JSONL outputs and PID sets
 +H_RECONCILIATION|batches=6|total_records=154|unique_pids=154|parent_exit=0|status=OK
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 +PASS: I wrong package digest rejected before dispatch
 +PASS: I parser tampering rejected before execution
 +PASS: I invalid synthetic inventory: tampered bytes
@@ -7027,7 +7027,7 @@ index 0000000..e62fb05
 
 === COMPLETE FILE CONTENT: verification-log.txt (bytes=20972, sha256=adec49c8abbdf874eae63e1286209a235bf06f6cc87e0be24cd8e211d67670c5) ===
 === Phase 3.6 Safe Validation Harness ===
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 Branch: review/phase36-build-v1-fix
 Base commit: 32e55a2b34341fd59f199f0b929fd6c094e0f808
 
@@ -7314,15 +7314,15 @@ PASS: D first-error stop: process handle close failure
 PASS: H synthetic manifest: 154 records, band counts, disjoint synthetic PIDs
 PASS: H synthetic package: exact 5 components, digest, compressed bytes
 PASS: H packaged parent six-batch completion and reconciliation
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 PASS: H recorded child invocations, exit codes, JSONL outputs and PID sets
 H_RECONCILIATION|batches=6|total_records=154|unique_pids=154|parent_exit=0|status=OK
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 PASS: I wrong package digest rejected before dispatch
 PASS: I parser tampering rejected before execution
 PASS: I invalid synthetic inventory: tampered bytes
@@ -7375,7 +7375,7 @@ PASS: Production launcher rejects corrupted strict parser before execution
     "syntheticManifestRawHash":  "e0725717a46c09148cfe04f02d28ee925dee9dd79ae7e691639e36a15166067f",
     "syntheticInventoryRawHash":  "1d16e20a94f36b072a3979cf9eb1458bb90f6910bf3ba3097b57f315a5bc1bcd",
     "syntheticInventorySortedHash":  "fc7dbf75ff511b50951ebce959c0e60d93f5cad59daaf7caf8c8cc87f1f65b90",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
     "packageDigest":  "8ce379699e74eaecca930693515e4a1f4a9ba6abb7c43f215c87b035d5a102c0",
     "packageCompressedBytes":  25068,
     "packageComponentNames":  [
@@ -7394,7 +7394,7 @@ PASS: Production launcher rejects corrupted strict parser before execution
                         "expectedRecords":  66,
                         "childProcessId":  17556,
                         "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
                         "exitCode":  0,
[REDACTED: host-specific content removed for public review]
                         "stderr":  "",
@@ -7406,7 +7406,7 @@ PASS: Production launcher rejects corrupted strict parser before execution
                         "expectedRecords":  48,
                         "childProcessId":  27644,
                         "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
                         "exitCode":  0,
[REDACTED: host-specific content removed for public review]
                         "stderr":  "",
@@ -7418,7 +7418,7 @@ PASS: Production launcher rejects corrupted strict parser before execution
                         "expectedRecords":  17,
                         "childProcessId":  28228,
                         "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
                         "exitCode":  0,
[REDACTED: host-specific content removed for public review]
                         "stderr":  "",
@@ -7430,7 +7430,7 @@ PASS: Production launcher rejects corrupted strict parser before execution
                         "expectedRecords":  13,
                         "childProcessId":  27740,
                         "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
                         "exitCode":  0,
[REDACTED: host-specific content removed for public review]
                         "stderr":  "",
@@ -7442,7 +7442,7 @@ PASS: Production launcher rejects corrupted strict parser before execution
                         "expectedRecords":  9,
                         "childProcessId":  27812,
                         "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
                         "exitCode":  0,
[REDACTED: host-specific content removed for public review]
                         "stderr":  "",
@@ -7454,7 +7454,7 @@ PASS: Production launcher rejects corrupted strict parser before execution
                         "expectedRecords":  1,
                         "childProcessId":  26436,
                         "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
                         "exitCode":  0,
[REDACTED: host-specific content removed for public review]
                         "stderr":  "",
@@ -7671,15 +7671,15 @@ After the parser changes, the real `build.ps1` produced:
 canonical digest
 `94a67641ad0ccbc6a6e10557e0cd3aa338897ffccf399fc83c9bb5e00905fc17`
 (154 records). The approved capability-inventory hashes in production source
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 (sorted); the real inventory was not read or revalidated.
 
 ## NOT RUN (no authorization, not performed)
 
 - Real target PID inspection or real process/token queries.
 - Caller-token preflight or native token APIs against the current host process.
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 - The real six-batch census.
 - Production Parent/Child execution on the host.
 - UAC elevation, privilege, ACL, registry or other host-state changes.
