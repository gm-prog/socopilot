# Worktree B — Handoff redaction — Sanitized Diff Review Rendering

| Field | Value |
|---|---|
| Branch | `review/phase36-handoff-redaction-20261221` |
| Branch HEAD (diff base) | `3f96f4a68e4feff4790743ae42203a65fe40156c` |
| Changed files | 4 |
| Staged files | 0 |
| Untracked files | 0 |
| Rendering type | review rendering of the working-tree diff; **not** an applicable patch |
| Redacted lines in this rendering | 102 |
| Intended remote destination | `review/phase36-handoff-artifact` |

Branch state: uncommitted and unpublished. This rendering exists only for review.

## Sanitization legend

Every added, removed and context line that contained host-specific data is replaced by a whole-line marker:

- `[REDACTED LINE: host identity]` — a user or machine account name.
- `[REDACTED LINE: host identity (domain-qualified account)]` — a domain-qualified account name.
- `[REDACTED LINE: host-specific SID]` — a user or capability security identifier.
- `[REDACTED LINE: host-derived SID component]` — a machine-derived SID component.
- `[REDACTED LINE: host-specific user profile path]` — an absolute path inside a user profile.
- `[REDACTED LINE: host-specific UNC path]` — a network or WSL path that named the host.
- `[REDACTED LINE: inventory fingerprint]` — a capability inventory or sorted SID-set digest.

Retained by design: the `<username>` and `<your-user>` placeholders already present in the working tree,
well-known Windows group and integrity SIDs, generic Windows system paths, ordinary file digests,
and the transcript structure and test results.

## Redaction summary for this artifact

| File | Redacted lines |
|---|---|
| `README.md` | 1 |
| `docker/docker-compose.yml` | 1 |
| `review-artifacts/phase36-build-v1/REVIEW.md` | 2 |
| `review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt` | 98 |

| Category | Redacted lines |
|---|---|
| host identity | 44 |
| host-specific SID | 37 |
| inventory fingerprint | 10 |
| host-derived SID component | 10 |
| host identity (domain-qualified account) | 1 |

## Diff

````diff
diff --git a/README.md b/README.md
index 804c971..f4b37a4 100644
--- a/README.md
+++ b/README.md
@@ -50,7 +50,7 @@ This repository is linked to GitHub:
 ### 1. Prepare environment
 
 ```powershell
-[REDACTED LINE: host identity]
+cd c:\Users\<username>\OneDrive\Documents\socopilot
 copy .env.example .env
 ```
 
@@ -73,6 +73,31 @@ Where to set it depends on how the backend runs:
   example `CORS_ORIGINS=["https://your-frontend.example.com"]`) or inject it
   into the containers explicitly through your deployment platform.
 
+### Ollama data directory
+
+The Compose file has no fixed host path for Ollama model data. Set
+`OLLAMA_DATA_DIR` in your local `.env` (created from `.env.example`) before
+you run the Compose stack:
+
+```dotenv
+OLLAMA_DATA_DIR=/absolute/path/to/ollama-data
+```
+
+- Use an absolute path to an existing Ollama data directory.
+- On Docker Desktop with WSL, use the WSL-mounted form of that directory,
+  for example `/mnt/c/Users/<your-user>/path/to/ollama-data`.
+- Compose stops with a clear error when the variable is missing or empty, so
+  it never mounts the wrong directory without a message.
+- The container path stays `/root/.ollama`.
+- Never commit the local `.env`.
+
+If you run Compose from the repository root, point Compose at the root
+directory and the root `.env`:
+
+```powershell
+docker compose --project-directory . --env-file .env -f docker/docker-compose.yml config
+```
+
 ### 2. Start the stack
 
 ```powershell
diff --git a/docker/docker-compose.yml b/docker/docker-compose.yml
index 2da59be..fe7da44 100644
--- a/docker/docker-compose.yml
+++ b/docker/docker-compose.yml
@@ -46,7 +46,7 @@ services:
     ports:
     - 127.0.0.1:11434:11434
     volumes:
-[REDACTED LINE: host identity]
+    - ${OLLAMA_DATA_DIR:?Set OLLAMA_DATA_DIR in your local .env file}:/root/.ollama
     restart: unless-stopped
 
   api:
diff --git a/review-artifacts/phase36-build-v1/REVIEW.md b/review-artifacts/phase36-build-v1/REVIEW.md
index a17037d..49b7fce 100644
--- a/review-artifacts/phase36-build-v1/REVIEW.md
+++ b/review-artifacts/phase36-build-v1/REVIEW.md
@@ -31,8 +31,8 @@ remain NOT RUN. No real target process, token, or host state was inspected.
 
 - Four-field schema: `workspace`, `readonly`, `workspace_by_cwd` (10 entries), `writable_root_by_path` (129 entries)
 - Validates exact keys, value types, cardinalities
-[REDACTED LINE: inventory fingerprint]
-[REDACTED LINE: inventory fingerprint]
+- Raw hash: `[REDACTED: inventory fingerprint]`
+- Sorted SID-set hash: `[REDACTED: inventory fingerprint]`
 - Ordinal string comparison for SID sorting
 - 141 unique SIDs
 
diff --git a/review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt b/review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt
index da2522e..4a4a8c5 100644
--- a/review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt
+++ b/review-artifacts/phase36-build-v1/phase36-readonly-handoff-verbatim.txt
@@ -1,11 +1,13 @@
 Phase 3.6 read-only handoff verbatim capture
-[REDACTED LINE: host identity]
+Repository: /home/<username>/socopilot-phase36-fix-worktree
 Capture date: 2026-12-21 (environment date)
 Capture method: read-only git diff / file reads; artifact written only under Windows temp.
 Numbered parts: 1-6 complete modified-file diffs; 7-15 complete new-file diffs; then complete evidence/document contents.
+Redaction status: REDACTED HISTORICAL CAPTURE. Host-specific account SIDs, host identity values, inventory fingerprints and host-specific paths are replaced with neutral markers.
+Original transcript structure, test results and technical evidence are retained unchanged.
 
 === git rev-parse --show-toplevel (exit 0) ===
-[REDACTED LINE: host identity]
+/home/<username>/socopilot-phase36-fix-worktree
 
 === git branch --show-current (exit 0) ===
 review/phase36-build-v1-fix
@@ -109,8 +111,8 @@ index a17037d..022e904 100644
 -
 -- Four-field schema: `workspace`, `readonly`, `workspace_by_cwd` (10 entries), `writable_root_by_path` (129 entries)
 -- Validates exact keys, value types, cardinalities
-[REDACTED LINE: inventory fingerprint]
-[REDACTED LINE: inventory fingerprint]
+-- Raw hash: `[REDACTED: inventory fingerprint]`
+-- Sorted SID-set hash: `[REDACTED: inventory fingerprint]`
 -- Ordinal string comparison for SID sorting
 -- 141 unique SIDs
 -
@@ -404,15 +406,15 @@ index a17037d..022e904 100644
 +canonical digest
 +`94a67641ad0ccbc6a6e10557e0cd3aa338897ffccf399fc83c9bb5e00905fc17`
 +(154 records). The approved capability-inventory hashes in production source
-[REDACTED LINE: inventory fingerprint]
-[REDACTED LINE: inventory fingerprint]
++remain `[REDACTED: inventory fingerprint]`
++(raw) and `[REDACTED: inventory fingerprint]`
 +(sorted); the real inventory was not read or revalidated.
 +
 +## NOT RUN (no authorization, not performed)
 +
 +- Real target PID inspection or real process/token queries.
 +- Caller-token preflight or native token APIs against the current host process.
-[REDACTED LINE: host identity]
++- Reading or hashing `[REDACTED: host-specific path]`.
 +- The real six-batch census.
 +- Production Parent/Child execution on the host.
 +- UAC elevation, privilege, ACL, registry or other host-state changes.
@@ -697,7 +699,7 @@ index 3b99ca8..cce50c6 100644
 -if ($manifest -isnot [array]) { $manifest = @($manifest) }
  
 -# ---- Capability SID inventory (independent verification) ----
-[REDACTED LINE: host identity]
+-$capSidPath = '[REDACTED: host-specific path]'
 -$capSidResult = Get-CapabilitySidInventory -Path $capSidPath
 -if ($null -eq $capSidResult) {
 -    $preflightObj = [ordered]@{
@@ -819,8 +821,8 @@ index 3b99ca8..cce50c6 100644
  
 -# Check identity
 -$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
-[REDACTED LINE: host identity]
-[REDACTED LINE: host-derived SID component]
+-$expectedUser = '[REDACTED: host identity]'
+-$expectedSid = '[REDACTED: SID]'
  
 -if ($identity.Name -ne $expectedUser) {
 -    $preflightOk = $false
@@ -940,8 +942,8 @@ index 3b99ca8..cce50c6 100644
 +        $result.Ok = $false; $result.Reason = 'not_powershell_5.1_desktop'; return $result
 +    }
 +    $identity = Get-CurrentIdentity
-[REDACTED LINE: host identity]
-[REDACTED LINE: host-derived SID component]
++    if ($identity.Name -ne '[REDACTED: host identity]') { $result.Ok = $false; $result.Reason = "unexpected_user_$($identity.Name)"; return $result }
++    if ($identity.User.Value -ne '[REDACTED: SID]') { $result.Ok = $false; $result.Reason = "unexpected_sid_$($identity.User.Value)"; return $result }
 +
 +    $tokHandle = [IntPtr]::Zero
 +    $opened = [P36Interop]::OpenProcessToken((Get-CurrentProcessHandle), 0x0008, [ref]$tokHandle)
@@ -1340,7 +1342,7 @@ index 3b99ca8..cce50c6 100644
 +if ($manifest -isnot [array]) { $manifest = @($manifest) }
 +
 +# ---- Capability SID inventory (independent verification) ----
-[REDACTED LINE: host identity]
++$capSidPath = '[REDACTED: host-specific path]'
 +$capSidResult = Get-CapabilitySidInventory -Path $capSidPath
 +if ($null -eq $capSidResult) {
 +    $preflightObj = [ordered]@{ type = "P36_CHILD_PREFLIGHT"; batch = $BatchNumber; status = "FAIL"; reason = "cap_sid_inventory_invalid" }
@@ -1401,8 +1403,8 @@ index 3b99ca8..cce50c6 100644
  
 -# ---- Process and token inspection ----
  $codexSids = @(
-[REDACTED LINE: host-derived SID component]
-[REDACTED LINE: host-derived SID component]
+     '[REDACTED: SID]',
+     '[REDACTED: SID]',
 @@ -305,396 +730,18 @@ $stopReason = "NONE"
  
  foreach ($entry in $batchManifest) {
@@ -2012,7 +2014,7 @@ index 4851536..45086a1 100644
  $TIMEOUT_SECONDS = 15
  $MAX_CMDLINE_CHARS = 32000
 @@ -47,88 +188,6 @@ $CODEX_SIDS = @(
-[REDACTED LINE: host-derived SID component]
+     '[REDACTED: SID]'
  )
  
 -# ---- Embedded interop source (canonical copy of interop.cs) ----
@@ -2181,8 +2183,8 @@ index 4851536..45086a1 100644
      }
 -    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
 +    $identity = Get-CurrentIdentity
-[REDACTED LINE: host identity]
-[REDACTED LINE: host-derived SID component]
+     if ($identity.Name -ne '[REDACTED: host identity]') { $result.Ok = $false; $result.Reason = "unexpected_user_$($identity.Name)"; return $result }
+     if ($identity.User.Value -ne '[REDACTED: SID]') { $result.Ok = $false; $result.Reason = "unexpected_sid_$($identity.User.Value)"; return $result }
  
 -    # Token elevation type (18) and integrity level (25) and privileges (3) and groups (2)
      $tokHandle = [IntPtr]::Zero
@@ -2980,7 +2982,7 @@ index 98180f8..672fd9f 100644
 +
 +# Prepend dot-source to the test script
 +$jsContent = Get-Content -Path $jsTestScript -Raw
-[REDACTED LINE: host identity]
++$jsContent = ". '\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\json-strict-parser.ps1'`n" + $jsContent
 +Set-Content -Path $jsTestScript -Value $jsContent -Encoding UTF8
 +
 +$jsResult = & $psExe -NoProfile -ExecutionPolicy Bypass -File $jsTestScript 2>&1
@@ -3683,7 +3685,7 @@ index 0000000..91cbd4f
 +    "syntheticManifestRawHash":  "e0725717a46c09148cfe04f02d28ee925dee9dd79ae7e691639e36a15166067f",
 +    "syntheticInventoryRawHash":  "1d16e20a94f36b072a3979cf9eb1458bb90f6910bf3ba3097b57f315a5bc1bcd",
 +    "syntheticInventorySortedHash":  "fc7dbf75ff511b50951ebce959c0e60d93f5cad59daaf7caf8c8cc87f1f65b90",
-[REDACTED LINE: host identity]
++    "launcherPath":  "\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1",
 +    "packageDigest":  "8ce379699e74eaecca930693515e4a1f4a9ba6abb7c43f215c87b035d5a102c0",
 +    "packageCompressedBytes":  25068,
 +    "packageComponentNames":  [
@@ -3702,9 +3704,9 @@ index 0000000..91cbd4f
 +                        "expectedRecords":  66,
 +                        "childProcessId":  17556,
 +                        "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
-[REDACTED LINE: host identity]
++                        "arguments":  "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File \"\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1\" -Mode Child -BatchNumber 1",
 +                        "exitCode":  0,
-[REDACTED LINE: host-specific SID]
++                        "stdout":  "{\"type\":\"P36_CHILD_PREFLIGHT\",\"batch\":1,\"status\":\"OK\",\"reason\":\"OK\"}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4999,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4998,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4997,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4996,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4995,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4994,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4993,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4992,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4991,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4990,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4989,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4988,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4987,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4986,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4985,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4984,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4983,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4982,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4981,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4980,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4979,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4978,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4977,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4976,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4975,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4974,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4973,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4972,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4971,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4970,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4969,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4968,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4967,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4966,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4965,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4964,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4963,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4962,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4961,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4960,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4959,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4958,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4957,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4956,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4955,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4954,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4953,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4952,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4951,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4950,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4949,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4948,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4947,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4946,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4945,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4944,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4943,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4942,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4941,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4940,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4939,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4938,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4937,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4936,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4935,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4934,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_SUMMARY\",\"batch\":1,\"records\":66,\"stopped\":false,\"stopReason\":\"NONE\"}\r\n{\"type\":\"P36_COMPLETION\",\"batch\":1,\"status\":\"OK\",\"records\":66,\"stopped\":false}\r\n",
 +                        "stderr":  "",
 +                        "stdoutLineCount":  69,
 +                        "stdoutSha256":  "86bec1f061ad01e4040dff568b90d65782500584b040cefd6a5b8aa18d6ab74c"
@@ -3714,9 +3716,9 @@ index 0000000..91cbd4f
 +                        "expectedRecords":  48,
 +                        "childProcessId":  27644,
 +                        "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
-[REDACTED LINE: host identity]
++                        "arguments":  "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File \"\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1\" -Mode Child -BatchNumber 2",
 +                        "exitCode":  0,
-[REDACTED LINE: host-specific SID]
++                        "stdout":  "{\"type\":\"P36_CHILD_PREFLIGHT\",\"batch\":2,\"status\":\"OK\",\"reason\":\"OK\"}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9999,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9998,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9997,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9996,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9995,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9994,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9993,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9992,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9991,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9990,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9989,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9988,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9987,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9986,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9985,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9984,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9983,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9982,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9981,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9980,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9979,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9978,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9977,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9976,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9975,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9974,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9973,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9972,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9971,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9970,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9969,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9968,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9967,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9966,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9965,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9964,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9963,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9962,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9961,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9960,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9959,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9958,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9957,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9956,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9955,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9954,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9953,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9952,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_SUMMARY\",\"batch\":2,\"records\":48,\"stopped\":false,\"stopReason\":\"NONE\"}\r\n{\"type\":\"P36_COMPLETION\",\"batch\":2,\"status\":\"OK\",\"records\":48,\"stopped\":false}\r\n",
 +                        "stderr":  "",
 +                        "stdoutLineCount":  51,
 +                        "stdoutSha256":  "fffd19899326a22b56e2fd7b28867a3f2f3787e41a2314026838a1c404ccfe3f"
@@ -3726,9 +3728,9 @@ index 0000000..91cbd4f
 +                        "expectedRecords":  17,
 +                        "childProcessId":  28228,
 +                        "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
-[REDACTED LINE: host identity]
++                        "arguments":  "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File \"\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1\" -Mode Child -BatchNumber 3",
 +                        "exitCode":  0,
-[REDACTED LINE: host-specific SID]
++                        "stdout":  "{\"type\":\"P36_CHILD_PREFLIGHT\",\"batch\":3,\"status\":\"OK\",\"reason\":\"OK\"}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14999,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14998,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14997,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14996,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14995,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14994,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14993,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14992,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14991,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14990,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14989,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14988,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14987,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14986,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14985,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14984,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14983,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_SUMMARY\",\"batch\":3,\"records\":17,\"stopped\":false,\"stopReason\":\"NONE\"}\r\n{\"type\":\"P36_COMPLETION\",\"batch\":3,\"status\":\"OK\",\"records\":17,\"stopped\":false}\r\n",
 +                        "stderr":  "",
 +                        "stdoutLineCount":  20,
 +                        "stdoutSha256":  "e2a3c59a7a245c49a67c1a33e2ee8527f7e859e6b6e80972b9aca79d2bc4b28e"
@@ -3738,9 +3740,9 @@ index 0000000..91cbd4f
 +                        "expectedRecords":  13,
 +                        "childProcessId":  27740,
 +                        "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
-[REDACTED LINE: host identity]
++                        "arguments":  "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File \"\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1\" -Mode Child -BatchNumber 4",
 +                        "exitCode":  0,
-[REDACTED LINE: host-specific SID]
++                        "stdout":  "{\"type\":\"P36_CHILD_PREFLIGHT\",\"batch\":4,\"status\":\"OK\",\"reason\":\"OK\"}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19999,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19998,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19997,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19996,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19995,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19994,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19993,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19992,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19991,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19990,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19989,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19988,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19987,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_SUMMARY\",\"batch\":4,\"records\":13,\"stopped\":false,\"stopReason\":\"NONE\"}\r\n{\"type\":\"P36_COMPLETION\",\"batch\":4,\"status\":\"OK\",\"records\":13,\"stopped\":false}\r\n",
 +                        "stderr":  "",
 +                        "stdoutLineCount":  16,
 +                        "stdoutSha256":  "66c55b0f97386b0430445954408cd377a0304a4f8db4751ec5d026659a8bcd8c"
@@ -3750,9 +3752,9 @@ index 0000000..91cbd4f
 +                        "expectedRecords":  9,
 +                        "childProcessId":  27812,
 +                        "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
-[REDACTED LINE: host identity]
++                        "arguments":  "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File \"\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1\" -Mode Child -BatchNumber 5",
 +                        "exitCode":  0,
-[REDACTED LINE: host-specific SID]
++                        "stdout":  "{\"type\":\"P36_CHILD_PREFLIGHT\",\"batch\":5,\"status\":\"OK\",\"reason\":\"OK\"}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24999,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24998,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24997,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24996,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24995,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24994,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24993,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24992,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24991,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_SUMMARY\",\"batch\":5,\"records\":9,\"stopped\":false,\"stopReason\":\"NONE\"}\r\n{\"type\":\"P36_COMPLETION\",\"batch\":5,\"status\":\"OK\",\"records\":9,\"stopped\":false}\r\n",
 +                        "stderr":  "",
 +                        "stdoutLineCount":  12,
 +                        "stdoutSha256":  "b7eebcfc886966c7f8191e956f62bad7c5436f5a24f1277ee5eedb66bbc07c24"
@@ -3762,9 +3764,9 @@ index 0000000..91cbd4f
 +                        "expectedRecords":  1,
 +                        "childProcessId":  26436,
 +                        "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
-[REDACTED LINE: host identity]
++                        "arguments":  "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File \"\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1\" -Mode Child -BatchNumber 6",
 +                        "exitCode":  0,
-[REDACTED LINE: host-specific SID]
++                        "stdout":  "{\"type\":\"P36_CHILD_PREFLIGHT\",\"batch\":6,\"status\":\"OK\",\"reason\":\"OK\"}\r\n{\"type\":\"P36_RECORD\",\"batch\":6,\"pid\":29999,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_SUMMARY\",\"batch\":6,\"records\":1,\"stopped\":false,\"stopReason\":\"NONE\"}\r\n{\"type\":\"P36_COMPLETION\",\"batch\":6,\"status\":\"OK\",\"records\":1,\"stopped\":false}\r\n",
 +                        "stderr":  "",
 +                        "stdoutLineCount":  4,
 +                        "stdoutSha256":  "009e24e143872323895f0db3547d640f1bc7c3cfa260da14bccd90459fae6dcb"
@@ -3947,7 +3949,7 @@ index 0000000..4a367ae
 +            Name = Cfg("identityName", "SYNTH\\p36user"),
 +            User = new SyntheticUser
 +            {
-[REDACTED LINE: host-specific SID]
++                Value = Cfg("identitySid", "[REDACTED: account SID]")
 +            }
 +        };
 +    }
@@ -4523,7 +4525,7 @@ index 0000000..4a367ae
 +    private static TokenSpec BuildTokenUserSpec()
 +    {
 +        string mode = Cfg("tuMode", "ok");
-[REDACTED LINE: host-specific SID]
++        string sid = Cfg("tuSid", "[REDACTED: account SID]");
 +        byte[] sidBytes = BuildSidBytes(sid);
 +        int header = IntPtr.Size == 8 ? 8 : 4;
 +        int sidOff = header;
@@ -4648,9 +4650,9 @@ index 0000000..4a367ae
 +        else if (mode == "multi") count = 3;
 +        string[] defaults = new[]
 +        {
-[REDACTED LINE: host-specific SID]
-[REDACTED LINE: host-specific SID]
-[REDACTED LINE: host-specific SID]
++            Cfg("tgSid1", "[REDACTED: account SID]"),
++            Cfg("tgSid2", "[REDACTED: account SID]"),
++            Cfg("tgSid3", "[REDACTED: account SID]")
 +        };
 +        for (int i = 0; i < count; i++) list.Add(new KeyValuePair<string, int>(defaults[i], 4));
 +        return list;
@@ -4664,9 +4666,9 @@ index 0000000..4a367ae
 +        else if (mode == "multi") count = 3;
 +        string[] defaults = new[]
 +        {
-[REDACTED LINE: host-specific SID]
-[REDACTED LINE: host-specific SID]
-[REDACTED LINE: host-specific SID]
++            Cfg("trSid1", "[REDACTED: account SID]"),
++            Cfg("trSid2", "[REDACTED: account SID]"),
++            Cfg("trSid3", "[REDACTED: account SID]")
 +        };
 +        var list = new List<KeyValuePair<string, int>>();
 +        for (int i = 0; i < count; i++) list.Add(new KeyValuePair<string, int>(defaults[i], 4));
@@ -4732,7 +4734,7 @@ index 0000000..4a367ae
 +        }
 +        if (mode == "badRevision" || mode == "badSubAuthCount" || mode == "sidConversionFail")
 +        {
-[REDACTED LINE: host-specific SID]
++            string sid = entries.Count > 0 ? entries[0].Key : "[REDACTED: account SID]";
 +            byte[] sb = BuildSidBytes(sid);
 +            int reqOne = headerOffset + stride + sb.Length;
 +            s.Required = reqOne;
@@ -4864,7 +4866,7 @@ index 0000000..e9d0c95
 +        image = [string]$r.imageLeaf
 +        protection = 4
 +        protectionOk = $true
-[REDACTED LINE: host-specific SID]
++        tokenUser = '[REDACTED: account SID]'
 +        tokenGroups = 2
 +        tokenRestricted = 2
 +        restrictedMatches = 0
@@ -4879,7 +4881,7 @@ index 0000000..e9d0c95
 +    $dup = ConvertTo-Json -InputObject ([ordered]@{
 +        type = 'P36_RECORD'; batch = $BatchNumber; pid = [int]$batchManifest[0].pid; status = 'COMPLETE'
 +        image = [string]$batchManifest[0].imageLeaf; protection = 4; protectionOk = $true
-[REDACTED LINE: host-specific SID]
++        tokenUser = '[REDACTED: account SID]'; tokenGroups = 2; tokenRestricted = 2
 +        restrictedMatches = 0; codexMatches = 0
 +    }) -Compress
 +    $recordLines[$recordLines.Count - 1] = $dup
@@ -4888,7 +4890,7 @@ index 0000000..e9d0c95
 +    $unexpected = ConvertTo-Json -InputObject ([ordered]@{
 +        type = 'P36_RECORD'; batch = $BatchNumber; pid = 424242; status = 'COMPLETE'
 +        image = [string]$last.imageLeaf; protection = 4; protectionOk = $true
-[REDACTED LINE: host-specific SID]
++        tokenUser = '[REDACTED: account SID]'; tokenGroups = 2; tokenRestricted = 2
 +        restrictedMatches = 0; codexMatches = 0
 +    }) -Compress
 +    $recordLines[$recordLines.Count - 1] = $unexpected
@@ -5255,7 +5257,7 @@ index 0000000..45fe11c
 +            if ([string]$rec.image -ne [string]$mrec.imageLeaf) { [void]$traceErrs.Add("batch $b pid $recPid image=$($rec.image)") }
 +            if ([int]$rec.protection -ne 4) { [void]$traceErrs.Add("batch $b pid $recPid protection=$($rec.protection)") }
 +            if ($rec.protectionOk -ne $true) { [void]$traceErrs.Add("batch $b pid $recPid protectionOk=$($rec.protectionOk)") }
-[REDACTED LINE: host-specific SID]
++            if ([string]$rec.tokenUser -ne '[REDACTED: account SID]') { [void]$traceErrs.Add("batch $b pid $recPid tokenUser=$($rec.tokenUser)") }
 +            if ([int]$rec.tokenGroups -ne 2 -or [int]$rec.tokenRestricted -ne 2) { [void]$traceErrs.Add("batch $b pid $recPid token counts invalid") }
 +            if ([int]$rec.restrictedMatches -ne 0 -or [int]$rec.codexMatches -ne 0) { [void]$traceErrs.Add("batch $b pid $recPid match counts nonzero") }
 +        }
@@ -5608,7 +5610,7 @@ index 0000000..ceb0141
 +    $baseRec = [ordered]@{
 +        type = 'P36_RECORD'; batch = $ExpectedBatch; pid = $expectedPid; status = 'COMPLETE'
 +        image = $expectedImage; protection = 4; protectionOk = $true
-[REDACTED LINE: host-specific SID]
++        tokenUser = '[REDACTED: account SID]'
 +        tokenGroups = 2; tokenRestricted = 2; restrictedMatches = 0; codexMatches = 0
 +    }
 +    $baseSummary = [ordered]@{ type = 'P36_SUMMARY'; batch = $ExpectedBatch; records = 1; stopped = $false; stopReason = 'NONE' }
@@ -5913,7 +5915,7 @@ index 0000000..46eafaa
 +    param([string]$Path)
 +    $sids = New-Object System.Collections.Generic.List[string]
 +    for ($i = 0; $i -lt 141; $i++) {
-[REDACTED LINE: host-specific SID]
++        [void]$sids.Add("[REDACTED: account SID]-$((1001 + $i))")
 +    }
 +    $wsByCwd = [ordered]@{}
 +    for ($i = 0; $i -lt 10; $i++) {
@@ -6065,7 +6067,7 @@ index 0000000..46eafaa
 +        [string]$SyntheticInventorySortedHash,
 +        [string]$SyntheticManifestHash,
 +        [string]$IdentityName = 'SYNTH\p36user',
-[REDACTED LINE: host-specific SID]
++        [string]$IdentitySid = '[REDACTED: account SID]',
 +        [int]$ManifestHashReplacements = 1
 +    )
 +    $componentDir = Join-Path $RootDir 'components'
@@ -6076,20 +6078,20 @@ index 0000000..46eafaa
 +    New-Item -ItemType Directory -Path $traceDir -Force | Out-Null
 +
 +    $transforms = New-Object 'System.Collections.Generic.List[object]'
-[REDACTED LINE: host identity]
-[REDACTED LINE: host-derived SID component]
-[REDACTED LINE: host identity]
-[REDACTED LINE: inventory fingerprint]
-[REDACTED LINE: inventory fingerprint]
++    $prodIdentityName = '[REDACTED: host identity]'
++    $prodIdentitySid = '[REDACTED: SID]'
++    $prodCapPath = '[REDACTED: host-specific path]'
++    $prodCapRawHash = '[REDACTED: inventory fingerprint]'
++    $prodCapSortedHash = '[REDACTED: inventory fingerprint]'
 +    $prodCodex = @(
-[REDACTED LINE: host-derived SID component]
-[REDACTED LINE: host-derived SID component]
-[REDACTED LINE: host-derived SID component]
++        '[REDACTED: SID]',
++        '[REDACTED: SID]',
++        '[REDACTED: SID]'
 +    )
 +    $synthCodex = @(
-[REDACTED LINE: host-specific SID]
-[REDACTED LINE: host-specific SID]
-[REDACTED LINE: host-specific SID]
++        '[REDACTED: account SID]',
++        '[REDACTED: account SID]',
++        '[REDACTED: account SID]'
 +    )
 +
 +    # Shared capability parser copy
@@ -6517,7 +6519,7 @@ index 0000000..36b19ce
 +    $failures = New-Object System.Collections.Generic.List[string]
 +
 +    $r = Invoke-P36TokenParseCase -InfoClass 1 -Mode 'ok'
-[REDACTED LINE: host-specific SID]
++    $ok = $r.QueryOk -and $r.ParseOk -and $r.Sid -eq '[REDACTED: account SID]'
 +    Write-TestResult 'E token parser TokenUser valid' $ok ("Query=$($r.QueryOk)/$($r.QueryReason) Parse=$($r.ParseOk)/$($r.ParseReason) Sid=$($r.Sid)")
 +
 +    $tuMalformed = @(
@@ -6533,8 +6535,8 @@ index 0000000..36b19ce
 +
 +    foreach ($spec in @(
 +        @{ Mode = 'zero'; Count = 0; Sids = @() },
-[REDACTED LINE: host-specific SID]
-[REDACTED LINE: host-specific SID]
++        @{ Mode = 'one'; Count = 1; Sids = @('[REDACTED: account SID]') },
++        @{ Mode = 'multi'; Count = 3; Sids = @('[REDACTED: account SID]', '[REDACTED: account SID]', '[REDACTED: account SID]') }
 +    )) {
 +        $r = Invoke-P36TokenParseCase -InfoClass 2 -Mode $spec.Mode
 +        $actualSids = @($r.Entries | ForEach-Object { $_.Sid })
@@ -6562,8 +6564,8 @@ index 0000000..36b19ce
 +
 +    foreach ($spec in @(
 +        @{ Mode = 'zero'; Count = 0; Sids = @() },
-[REDACTED LINE: host-specific SID]
-[REDACTED LINE: host-specific SID]
++        @{ Mode = 'one'; Count = 1; Sids = @('[REDACTED: account SID]') },
++        @{ Mode = 'multi'; Count = 3; Sids = @('[REDACTED: account SID]', '[REDACTED: account SID]', '[REDACTED: account SID]') }
 +    )) {
 +        $r = Invoke-P36TokenParseCase -InfoClass 11 -Mode $spec.Mode
 +        $actualSids = @($r.Entries | ForEach-Object { $_.Sid })
@@ -6617,7 +6619,7 @@ index 0000000..36b19ce
 +    $cases = @(
 +        @{ Name = 'valid synthetic identity/token'; Scenario = ''; ExpectOk = $true; Reason = 'OK' },
 [REDACTED LINE: host identity (domain-qualified account)]
-[REDACTED LINE: host-specific SID]
++        @{ Name = 'wrong user SID'; Scenario = 'identitySid=[REDACTED: account SID]'; ExpectOk = $false; Reason = 'unexpected_sid_*' },
 +        @{ Name = 'token open failed'; Scenario = 'preflightOpenTokenFail=1'; ExpectOk = $false; Reason = 'token_open_failed' },
 +        @{ Name = 'wrong elevation type'; Scenario = 'elevationValue=1'; ExpectOk = $false; Reason = 'elevation_type_1' },
 +        @{ Name = 'elevation query failed'; Scenario = 'elevationFail=1'; ExpectOk = $false; Reason = 'elevation_query_failed' },
@@ -6689,7 +6691,7 @@ index 0000000..e62fb05
 +++ b/review-artifacts/phase36-build-v1/verification-log.txt
 @@ -0,0 +1,336 @@
 +=== Phase 3.6 Safe Validation Harness ===
-[REDACTED LINE: host identity]
++Build dir: \\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1
 +Branch: review/phase36-build-v1-fix
 +Base commit: 32e55a2b34341fd59f199f0b929fd6c094e0f808
 +
@@ -6976,15 +6978,15 @@ index 0000000..e62fb05
 +PASS: H synthetic manifest: 154 records, band counts, disjoint synthetic PIDs
 +PASS: H synthetic package: exact 5 components, digest, compressed bytes
 +PASS: H packaged parent six-batch completion and reconciliation
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
++H_TRACE|batch=1|child_pid=17556|fileName=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe|exitCode=0|records=66|stdout_lines=69|stderr_len=0|arguments=-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File "\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\tests\phase36-work\components\launcher.ps1" -Mode Child -BatchNumber 1
++H_TRACE|batch=2|child_pid=27644|fileName=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe|exitCode=0|records=48|stdout_lines=51|stderr_len=0|arguments=-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File "\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\tests\phase36-work\components\launcher.ps1" -Mode Child -BatchNumber 2
++H_TRACE|batch=3|child_pid=28228|fileName=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe|exitCode=0|records=17|stdout_lines=20|stderr_len=0|arguments=-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File "\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\tests\phase36-work\components\launcher.ps1" -Mode Child -BatchNumber 3
++H_TRACE|batch=4|child_pid=27740|fileName=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe|exitCode=0|records=13|stdout_lines=16|stderr_len=0|arguments=-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File "\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\tests\phase36-work\components\launcher.ps1" -Mode Child -BatchNumber 4
++H_TRACE|batch=5|child_pid=27812|fileName=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe|exitCode=0|records=9|stdout_lines=12|stderr_len=0|arguments=-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File "\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\tests\phase36-work\components\launcher.ps1" -Mode Child -BatchNumber 5
++H_TRACE|batch=6|child_pid=26436|fileName=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe|exitCode=0|records=1|stdout_lines=4|stderr_len=0|arguments=-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File "\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\tests\phase36-work\components\launcher.ps1" -Mode Child -BatchNumber 6
 +PASS: H recorded child invocations, exit codes, JSONL outputs and PID sets
 +H_RECONCILIATION|batches=6|total_records=154|unique_pids=154|parent_exit=0|status=OK
-[REDACTED LINE: host identity]
++H_EVIDENCE_WRITTEN|path=\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\synthetic-integration-evidence.json
 +PASS: I wrong package digest rejected before dispatch
 +PASS: I parser tampering rejected before execution
 +PASS: I invalid synthetic inventory: tampered bytes
@@ -7027,7 +7029,7 @@ index 0000000..e62fb05
 
 === COMPLETE FILE CONTENT: verification-log.txt (bytes=20972, sha256=adec49c8abbdf874eae63e1286209a235bf06f6cc87e0be24cd8e211d67670c5) ===
 === Phase 3.6 Safe Validation Harness ===
-[REDACTED LINE: host identity]
+Build dir: \\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1
 Branch: review/phase36-build-v1-fix
 Base commit: 32e55a2b34341fd59f199f0b929fd6c094e0f808
 
@@ -7314,15 +7316,15 @@ PASS: D first-error stop: process handle close failure
 PASS: H synthetic manifest: 154 records, band counts, disjoint synthetic PIDs
 PASS: H synthetic package: exact 5 components, digest, compressed bytes
 PASS: H packaged parent six-batch completion and reconciliation
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
+H_TRACE|batch=1|child_pid=17556|fileName=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe|exitCode=0|records=66|stdout_lines=69|stderr_len=0|arguments=-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File "\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\tests\phase36-work\components\launcher.ps1" -Mode Child -BatchNumber 1
+H_TRACE|batch=2|child_pid=27644|fileName=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe|exitCode=0|records=48|stdout_lines=51|stderr_len=0|arguments=-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File "\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\tests\phase36-work\components\launcher.ps1" -Mode Child -BatchNumber 2
+H_TRACE|batch=3|child_pid=28228|fileName=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe|exitCode=0|records=17|stdout_lines=20|stderr_len=0|arguments=-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File "\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\tests\phase36-work\components\launcher.ps1" -Mode Child -BatchNumber 3
+H_TRACE|batch=4|child_pid=27740|fileName=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe|exitCode=0|records=13|stdout_lines=16|stderr_len=0|arguments=-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File "\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\tests\phase36-work\components\launcher.ps1" -Mode Child -BatchNumber 4
+H_TRACE|batch=5|child_pid=27812|fileName=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe|exitCode=0|records=9|stdout_lines=12|stderr_len=0|arguments=-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File "\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\tests\phase36-work\components\launcher.ps1" -Mode Child -BatchNumber 5
+H_TRACE|batch=6|child_pid=26436|fileName=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe|exitCode=0|records=1|stdout_lines=4|stderr_len=0|arguments=-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File "\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\tests\phase36-work\components\launcher.ps1" -Mode Child -BatchNumber 6
 PASS: H recorded child invocations, exit codes, JSONL outputs and PID sets
 H_RECONCILIATION|batches=6|total_records=154|unique_pids=154|parent_exit=0|status=OK
-[REDACTED LINE: host identity]
+H_EVIDENCE_WRITTEN|path=\\wsl.localhost\Ubuntu\home\<username>\socopilot-phase36-fix-worktree\review-artifacts\phase36-build-v1\synthetic-integration-evidence.json
 PASS: I wrong package digest rejected before dispatch
 PASS: I parser tampering rejected before execution
 PASS: I invalid synthetic inventory: tampered bytes
@@ -7375,7 +7377,7 @@ PASS: Production launcher rejects corrupted strict parser before execution
     "syntheticManifestRawHash":  "e0725717a46c09148cfe04f02d28ee925dee9dd79ae7e691639e36a15166067f",
     "syntheticInventoryRawHash":  "1d16e20a94f36b072a3979cf9eb1458bb90f6910bf3ba3097b57f315a5bc1bcd",
     "syntheticInventorySortedHash":  "fc7dbf75ff511b50951ebce959c0e60d93f5cad59daaf7caf8c8cc87f1f65b90",
-[REDACTED LINE: host identity]
+    "launcherPath":  "\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1",
     "packageDigest":  "8ce379699e74eaecca930693515e4a1f4a9ba6abb7c43f215c87b035d5a102c0",
     "packageCompressedBytes":  25068,
     "packageComponentNames":  [
@@ -7394,9 +7396,9 @@ PASS: Production launcher rejects corrupted strict parser before execution
                         "expectedRecords":  66,
                         "childProcessId":  17556,
                         "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
-[REDACTED LINE: host identity]
+                        "arguments":  "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File \"\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1\" -Mode Child -BatchNumber 1",
                         "exitCode":  0,
-[REDACTED LINE: host-specific SID]
+                        "stdout":  "{\"type\":\"P36_CHILD_PREFLIGHT\",\"batch\":1,\"status\":\"OK\",\"reason\":\"OK\"}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4999,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4998,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4997,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4996,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4995,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4994,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4993,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4992,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4991,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4990,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4989,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4988,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4987,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4986,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4985,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4984,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4983,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4982,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4981,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4980,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4979,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4978,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4977,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4976,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4975,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4974,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4973,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4972,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4971,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4970,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4969,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4968,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4967,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4966,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4965,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4964,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4963,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4962,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4961,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4960,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4959,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4958,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4957,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4956,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4955,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4954,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4953,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4952,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4951,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4950,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4949,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4948,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4947,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4946,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4945,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4944,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4943,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4942,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4941,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4940,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4939,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4938,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4937,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4936,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4935,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":1,\"pid\":4934,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_SUMMARY\",\"batch\":1,\"records\":66,\"stopped\":false,\"stopReason\":\"NONE\"}\r\n{\"type\":\"P36_COMPLETION\",\"batch\":1,\"status\":\"OK\",\"records\":66,\"stopped\":false}\r\n",
                         "stderr":  "",
                         "stdoutLineCount":  69,
                         "stdoutSha256":  "86bec1f061ad01e4040dff568b90d65782500584b040cefd6a5b8aa18d6ab74c"
@@ -7406,9 +7408,9 @@ PASS: Production launcher rejects corrupted strict parser before execution
                         "expectedRecords":  48,
                         "childProcessId":  27644,
                         "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
-[REDACTED LINE: host identity]
+                        "arguments":  "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File \"\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1\" -Mode Child -BatchNumber 2",
                         "exitCode":  0,
-[REDACTED LINE: host-specific SID]
+                        "stdout":  "{\"type\":\"P36_CHILD_PREFLIGHT\",\"batch\":2,\"status\":\"OK\",\"reason\":\"OK\"}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9999,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9998,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9997,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9996,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9995,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9994,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9993,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9992,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9991,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9990,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9989,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9988,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9987,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9986,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9985,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9984,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9983,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9982,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9981,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9980,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9979,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9978,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9977,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9976,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9975,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9974,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9973,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9972,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9971,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9970,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9969,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9968,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9967,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9966,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9965,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9964,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9963,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9962,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9961,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9960,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9959,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9958,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9957,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9956,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9955,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9954,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9953,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":2,\"pid\":9952,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_SUMMARY\",\"batch\":2,\"records\":48,\"stopped\":false,\"stopReason\":\"NONE\"}\r\n{\"type\":\"P36_COMPLETION\",\"batch\":2,\"status\":\"OK\",\"records\":48,\"stopped\":false}\r\n",
                         "stderr":  "",
                         "stdoutLineCount":  51,
                         "stdoutSha256":  "fffd19899326a22b56e2fd7b28867a3f2f3787e41a2314026838a1c404ccfe3f"
@@ -7418,9 +7420,9 @@ PASS: Production launcher rejects corrupted strict parser before execution
                         "expectedRecords":  17,
                         "childProcessId":  28228,
                         "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
-[REDACTED LINE: host identity]
+                        "arguments":  "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File \"\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1\" -Mode Child -BatchNumber 3",
                         "exitCode":  0,
-[REDACTED LINE: host-specific SID]
+                        "stdout":  "{\"type\":\"P36_CHILD_PREFLIGHT\",\"batch\":3,\"status\":\"OK\",\"reason\":\"OK\"}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14999,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14998,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14997,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14996,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14995,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14994,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14993,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14992,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14991,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14990,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14989,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14988,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14987,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14986,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14985,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14984,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":3,\"pid\":14983,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_SUMMARY\",\"batch\":3,\"records\":17,\"stopped\":false,\"stopReason\":\"NONE\"}\r\n{\"type\":\"P36_COMPLETION\",\"batch\":3,\"status\":\"OK\",\"records\":17,\"stopped\":false}\r\n",
                         "stderr":  "",
                         "stdoutLineCount":  20,
                         "stdoutSha256":  "e2a3c59a7a245c49a67c1a33e2ee8527f7e859e6b6e80972b9aca79d2bc4b28e"
@@ -7430,9 +7432,9 @@ PASS: Production launcher rejects corrupted strict parser before execution
                         "expectedRecords":  13,
                         "childProcessId":  27740,
                         "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
-[REDACTED LINE: host identity]
+                        "arguments":  "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File \"\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1\" -Mode Child -BatchNumber 4",
                         "exitCode":  0,
-[REDACTED LINE: host-specific SID]
+                        "stdout":  "{\"type\":\"P36_CHILD_PREFLIGHT\",\"batch\":4,\"status\":\"OK\",\"reason\":\"OK\"}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19999,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19998,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19997,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19996,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19995,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19994,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19993,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19992,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19991,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19990,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19989,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19988,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":4,\"pid\":19987,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_SUMMARY\",\"batch\":4,\"records\":13,\"stopped\":false,\"stopReason\":\"NONE\"}\r\n{\"type\":\"P36_COMPLETION\",\"batch\":4,\"status\":\"OK\",\"records\":13,\"stopped\":false}\r\n",
                         "stderr":  "",
                         "stdoutLineCount":  16,
                         "stdoutSha256":  "66c55b0f97386b0430445954408cd377a0304a4f8db4751ec5d026659a8bcd8c"
@@ -7442,9 +7444,9 @@ PASS: Production launcher rejects corrupted strict parser before execution
                         "expectedRecords":  9,
                         "childProcessId":  27812,
                         "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
-[REDACTED LINE: host identity]
+                        "arguments":  "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File \"\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1\" -Mode Child -BatchNumber 5",
                         "exitCode":  0,
-[REDACTED LINE: host-specific SID]
+                        "stdout":  "{\"type\":\"P36_CHILD_PREFLIGHT\",\"batch\":5,\"status\":\"OK\",\"reason\":\"OK\"}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24999,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24998,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24997,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24996,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24995,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24994,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24993,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24992,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_RECORD\",\"batch\":5,\"pid\":24991,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_SUMMARY\",\"batch\":5,\"records\":9,\"stopped\":false,\"stopReason\":\"NONE\"}\r\n{\"type\":\"P36_COMPLETION\",\"batch\":5,\"status\":\"OK\",\"records\":9,\"stopped\":false}\r\n",
                         "stderr":  "",
                         "stdoutLineCount":  12,
                         "stdoutSha256":  "b7eebcfc886966c7f8191e956f62bad7c5436f5a24f1277ee5eedb66bbc07c24"
@@ -7454,9 +7456,9 @@ PASS: Production launcher rejects corrupted strict parser before execution
                         "expectedRecords":  1,
                         "childProcessId":  26436,
                         "fileName":  "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
-[REDACTED LINE: host identity]
+                        "arguments":  "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File \"\\\\wsl.localhost\\Ubuntu\\home\\<username>\\socopilot-phase36-fix-worktree\\review-artifacts\\phase36-build-v1\\tests\\phase36-work\\components\\launcher.ps1\" -Mode Child -BatchNumber 6",
                         "exitCode":  0,
-[REDACTED LINE: host-specific SID]
+                        "stdout":  "{\"type\":\"P36_CHILD_PREFLIGHT\",\"batch\":6,\"status\":\"OK\",\"reason\":\"OK\"}\r\n{\"type\":\"P36_RECORD\",\"batch\":6,\"pid\":29999,\"status\":\"COMPLETE\",\"image\":\"synth-p36-target.exe\",\"protection\":4,\"protectionOk\":true,\"tokenUser\":\"[REDACTED: account SID]\",\"tokenGroups\":2,\"tokenRestricted\":2,\"restrictedMatches\":0,\"codexMatches\":0}\r\n{\"type\":\"P36_SUMMARY\",\"batch\":6,\"records\":1,\"stopped\":false,\"stopReason\":\"NONE\"}\r\n{\"type\":\"P36_COMPLETION\",\"batch\":6,\"status\":\"OK\",\"records\":1,\"stopped\":false}\r\n",
                         "stderr":  "",
                         "stdoutLineCount":  4,
                         "stdoutSha256":  "009e24e143872323895f0db3547d640f1bc7c3cfa260da14bccd90459fae6dcb"
@@ -7671,15 +7673,15 @@ After the parser changes, the real `build.ps1` produced:
 canonical digest
 `94a67641ad0ccbc6a6e10557e0cd3aa338897ffccf399fc83c9bb5e00905fc17`
 (154 records). The approved capability-inventory hashes in production source
-[REDACTED LINE: inventory fingerprint]
-[REDACTED LINE: inventory fingerprint]
+remain `[REDACTED: inventory fingerprint]`
+(raw) and `[REDACTED: inventory fingerprint]`
 (sorted); the real inventory was not read or revalidated.
 
 ## NOT RUN (no authorization, not performed)
 
 - Real target PID inspection or real process/token queries.
 - Caller-token preflight or native token APIs against the current host process.
-[REDACTED LINE: host identity]
+- Reading or hashing `[REDACTED: host-specific path]`.
 - The real six-batch census.
 - Production Parent/Child execution on the host.
 - UAC elevation, privilege, ACL, registry or other host-state changes.
````
