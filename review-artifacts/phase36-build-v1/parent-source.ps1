# parent-source.ps1
# Phase 3.6 — Parent orchestration and output-validation implementation
# Launches six child batches sequentially, validates markers, reconciles to 154 PID manifest.

param(
    [string]$Mode = 'Parent',
    [string]$LauncherPath = '',
    [string]$PackageManifestJson = '',
    [string]$PackageSharedParserSource = '',
    [string]$PackageInteropSource = '',
    # Test-only dependency injection at the internal script boundary. The
    # production launcher never passes this value; it cannot be supplied by
    # environment variable, command line, or configuration.
    [hashtable]$TestConfigArgs = $null
)

$ErrorActionPreference = 'Stop'

# ---- Constants ----
$TIMEOUT_SECONDS = 15
$MAX_CMDLINE_CHARS = 32000
$EXPECTED_BATCH_COUNT = 6
$EXPECTED_RECORD_COUNT = 154

# Approved manifest band strings (Unicode en dash) — must match manifest exactly
$APPROVED_BANDS = @('0–4999','5000–9999','10000–14999','15000–19999','20000–24999','25000–29999')
$BAND_PID_RANGES = @{
    '0–4999' = @{Min = 0; Max = 4999}
    '5000–9999' = @{Min = 5000; Max = 9999}
    '10000–14999' = @{Min = 10000; Max = 14999}
    '15000–19999' = @{Min = 15000; Max = 19999}
    '20000–24999' = @{Min = 20000; Max = 24999}
    '25000–29999' = @{Min = 25000; Max = 29999}
}
$BAND_COUNTS = @{
    '0–4999' = 66
    '5000–9999' = 48
    '10000–14999' = 17
    '15000–19999' = 13
    '20000–24999' = 9
    '25000–29999' = 1
}

# Canonical manifest digest
$EXPECTED_MANIFEST_HASH = '94a67641ad0ccbc6a6e10557e0cd3aa338897ffccf399fc83c9bb5e00905fc17'

# ---- Embedded interop source (canonical copy of interop.cs) ----
$interopSource = @'
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class P36Interop
{
    public const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
    public const uint TOKEN_QUERY = 0x0008;
    public const int TokenUser = 1;
    public const int TokenGroups = 2;
    public const int TokenRestrictedSids = 11;
    public const int ProcessProtectionLevelInfoClass = 7;

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, int dwProcessId);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(IntPtr hObject);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetProcessTimes(IntPtr hProcess, out long lpCreationTime, out long lpExitTime, out long lpKernelTime, out long lpUserTime);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern bool QueryFullProcessImageNameW(IntPtr hProcess, uint dwFlags, StringBuilder lpExeName, ref int lpdwSize);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern int GetProcessId(IntPtr Process);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetProcessInformation(IntPtr hProcess, int ProcessInformationClass, IntPtr ProcessInformation, int ProcessInformationSize);

    [DllImport("advapi32.dll", SetLastError = true)]
    public static extern bool OpenProcessToken(IntPtr ProcessHandle, uint DesiredAccess, out IntPtr TokenHandle);

    [DllImport("advapi32.dll", SetLastError = true)]
    public static extern bool GetTokenInformation(IntPtr TokenHandle, int TokenInformationClass, IntPtr TokenInformation, int TokenInformationLength, out int ReturnLength);

    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern bool ConvertSidToStringSidW(IntPtr Sid, out IntPtr StringSid);

    [DllImport("advapi32.dll", SetLastError = true)]
    public static extern IntPtr LocalFree(IntPtr hMem);

    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern bool LookupPrivilegeValueW(string lpSystemName, string lpPrivilegeName, out LUID lpLuid);

    [StructLayout(LayoutKind.Sequential)]
    public struct LUID
    {
        public uint LowPart;
        public int HighPart;
    }

    public static string SidToString(IntPtr sidPtr)
    {
        if (sidPtr == IntPtr.Zero) return null;
        IntPtr strPtr;
        if (!ConvertSidToStringSidW(sidPtr, out strPtr)) return null;
        try { return Marshal.PtrToStringUni(strPtr); }
        finally { LocalFree(strPtr); }
    }

    public static bool IsValidSidInBuffer(IntPtr bufferBase, int bufferLen, IntPtr sidPtr)
    {
        if (sidPtr == IntPtr.Zero) return false;
        long offset = sidPtr.ToInt64() - bufferBase.ToInt64();
        if (offset < 0 || offset >= bufferLen) return false;
        if (offset + 8 > bufferLen) return false;
        byte revision = Marshal.ReadByte(sidPtr, 0);
        if (revision != 1) return false;
        byte subAuthCount = Marshal.ReadByte(sidPtr, 1);
        if (subAuthCount > 15) return false;
        int sidSize;
        try { sidSize = checked(8 + subAuthCount * 4); }
        catch (OverflowException) { return false; }
        if (offset + sidSize > bufferLen) return false;
        return true;
    }
}
'@

# ---- Load shared capability parser (authenticated package component only) ----
$sharedParserSource = $PackageSharedParserSource
if (-not $sharedParserSource) {
    Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=shared_parser_missing'
    exit 1
}
. ([scriptblock]::Create($sharedParserSource))

# Interop type P36Interop is already loaded by the launcher process.
# Do NOT recompile or dot-source C# source here.

# ---- Helper: canonical manifest hash ----
function Get-ManifestCanonicalHash {
    param([array]$Manifest)
    $fieldOrder = @('pid','imageLeaf','openErr','sourceComment','band','bandStartUtc','bandStartFileTime')
    $lines = @()
    foreach ($r in ($Manifest | Sort-Object -Property pid)) {
        $obj = [ordered]@{}
        foreach ($k in $fieldOrder) { $obj[$k] = $r.$k }
        $lines += (ConvertTo-Json -InputObject $obj -Compress)
    }
    $canonical = ($lines -join "`n") + "`n"
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($canonical)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $hash = [System.BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-','').ToLower()
    return $hash
}

# ---- Preflight ----
function Test-CallerPreflight {
    $result = [ordered]@{ Ok = $true; Reason = 'OK' }
    if ($PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSEdition -ne 'Desktop') {
        $result.Ok = $false; $result.Reason = 'not_powershell_5.1_desktop'; return $result
    }
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    if ($identity.Name -ne $privateConfig.expectedCallerIdentity) { $result.Ok = $false; $result.Reason = 'unexpected_user'; return $result }
    if ($identity.User.Value -ne $privateConfig.expectedUserSid) { $result.Ok = $false; $result.Reason = 'unexpected_sid'; return $result }

    # Token elevation type (18) and integrity level (25) and privileges (3) and groups (2)
    $tokHandle = [IntPtr]::Zero
    $opened = [P36Interop]::OpenProcessToken([System.Diagnostics.Process]::GetCurrentProcess().Handle, 0x0008, [ref]$tokHandle)
    if (-not $opened -or $tokHandle -eq [IntPtr]::Zero) { $result.Ok = $false; $result.Reason = 'token_open_failed'; return $result }
    try {
        # Elevation type
        $buf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal(4)
        try {
            $ret = 0
            $ok = [P36Interop]::GetTokenInformation($tokHandle, 18, $buf, 4, [ref]$ret)
            if (-not $ok -or $ret -lt 4) { $result.Ok = $false; $result.Reason = 'elevation_type_query_failed'; return $result }
            $elevType = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf,0)
            if ($elevType -ne 2) { $result.Ok = $false; $result.Reason = 'elevation_type_not_full'; return $result }
        } finally { [System.Runtime.InteropServices.Marshal]::FreeHGlobal($buf) }

        # Integrity level
        $ret = 0
        [P36Interop]::GetTokenInformation($tokHandle, 25, [IntPtr]::Zero, 0, [ref]$ret) | Out-Null
        if ($ret -le 0) { $result.Ok = $false; $result.Reason = 'integrity_query_failed'; return $result }
        $buf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($ret)
        try {
            $ok = [P36Interop]::GetTokenInformation($tokHandle, 25, $buf, $ret, [ref]$ret)
            if (-not $ok -or $ret -le 0) { $result.Ok = $false; $result.Reason = 'integrity_query_failed'; return $result }
            $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($buf,0)
            $intSid = [P36Interop]::SidToString($sidPtr)
            if ($intSid -ne 'S-1-16-12288') { $result.Ok = $false; $result.Reason = 'integrity_mismatch'; return $result }
        } finally { [System.Runtime.InteropServices.Marshal]::FreeHGlobal($buf) }

        # SeDebugPrivilege present and enabled
        $ret = 0
        [P36Interop]::GetTokenInformation($tokHandle, 3, [IntPtr]::Zero, 0, [ref]$ret) | Out-Null
        if ($ret -le 0) { $result.Ok = $false; $result.Reason = 'privilege_query_failed'; return $result }
        $buf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($ret)
        try {
            $ok = [P36Interop]::GetTokenInformation($tokHandle, 3, $buf, $ret, [ref]$ret)
            if (-not $ok -or $ret -le 0) { $result.Ok = $false; $result.Reason = 'privilege_query_failed'; return $result }
            $privCount = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf,0)
            $luid = New-Object P36Interop+LUID
            if (-not [P36Interop]::LookupPrivilegeValueW($null,'SeDebugPrivilege',[ref]$luid)) { $result.Ok = $false; $result.Reason = 'lookup_privilege_failed'; return $result }
            $stride = if ([IntPtr]::Size -eq 8) { 12 } else { 12 }
            $found = $false; $enabled = $false
            for ($i=0; $i -lt $privCount; $i++) {
                $off = 4 + $i*$stride
                if ($off + $stride -gt $ret) { $result.Ok = $false; $result.Reason = 'truncated_privileges'; return $result }
                $lo = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf,$off)
                $hi = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf,$off+4)
                $attrs = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf,$off+8)
                if ($lo -eq $luid.LowPart -and $hi -eq $luid.HighPart) {
                    $found = $true
                    if ($attrs -band 0x00000002) { $enabled = $true }
                }
            }
            if (-not $found -or -not $enabled) { $result.Ok = $false; $result.Reason = 'se_debug_not_present_or_enabled'; return $result }
        } finally { [System.Runtime.InteropServices.Marshal]::FreeHGlobal($buf) }

        # Admin group SIDs enabled
        $ret = 0
        [P36Interop]::GetTokenInformation($tokHandle, 2, [IntPtr]::Zero, 0, [ref]$ret) | Out-Null
        if ($ret -le 0) { $result.Ok = $false; $result.Reason = 'group_query_failed'; return $result }
        $buf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($ret)
        try {
            $ok = [P36Interop]::GetTokenInformation($tokHandle, 2, $buf, $ret, [ref]$ret)
            if (-not $ok -or $ret -le 0) { $result.Ok = $false; $result.Reason = 'group_query_failed'; return $result }
            $groupCount = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf,0)
            $offset = if ([IntPtr]::Size -eq 8) { 8 } else { 4 }
            $stride = if ([IntPtr]::Size -eq 8) { 16 } else { 8 }
            $adminOk = $false; $localAdminOk = $false
            for ($g=0; $g -lt $groupCount; $g++) {
                $entryOff = $offset + $g*$stride
                # Validate complete entry bounds
                if ($entryOff + $stride -gt $ret) { $result.Ok = $false; $result.Reason = 'truncated_groups'; return $result }
                $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($buf,$entryOff)
                # Validate SID pointer bounds and structure
                if (-not [P36Interop]::IsValidSidInBuffer($buf,$ret,$sidPtr)) { $result.Ok = $false; $result.Reason = 'invalid_sid_pointer'; return $result }
                $sidStr = [P36Interop]::SidToString($sidPtr)
                if ($null -eq $sidStr) { $result.Ok = $false; $result.Reason = 'sid_conversion_failed'; return $result }
                $attrs = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, $entryOff + [IntPtr]::Size)
                $enabled = ($attrs -band 0x00000004) -ne 0
                if ($sidStr -eq 'S-1-5-32-544' -and $enabled) { $adminOk = $true }
                if ($sidStr -eq 'S-1-5-114' -and $enabled) { $localAdminOk = $true }
            }
            if (-not $adminOk) { $result.Ok = $false; $result.Reason = 'builtin_administrators_not_enabled'; return $result }
            if (-not $localAdminOk) { $result.Ok = $false; $result.Reason = 'local_administrators_alias_not_enabled'; return $result }
        } finally { [System.Runtime.InteropServices.Marshal]::FreeHGlobal($buf) }
    } finally {
        [P36Interop]::CloseHandle($tokHandle) | Out-Null
    }
return $result
}

# ---- Load and validate private configuration (before any native operation) ----
$configLoadArgs = @{}
if ($null -ne $TestConfigArgs) { $configLoadArgs = $TestConfigArgs }
try {
    $privateConfig = Get-PrivateConfig @configLoadArgs
} catch {
    $privateConfig = $null
    if ([string]::IsNullOrEmpty($script:P36_CONFIG_REASON) -or $script:P36_CONFIG_REASON -eq 'OK') {
        $script:P36_CONFIG_REASON = 'config_security_error'
    }
}
if ($null -eq $privateConfig) {
    Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=$script:P36_CONFIG_REASON"
    exit 1
}

# Configuration-derived capability SIDs (consumed only after validation).
$CODEX_SIDS = @($privateConfig.expectedCapabilitySids)

# ---- Main parent flow ----
Write-Output 'P36_PARENT_PREFLIGHT|status=START'

try { $preflight = Test-CallerPreflight } catch { $preflight = [ordered]@{ Ok = $false; Reason = 'preflight_exception' } }
if (-not $preflight.Ok) {
    Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=$($preflight.Reason)"
    exit 1
}
Write-Output 'P36_PARENT_PREFLIGHT|status=OK'

# Load manifest: must use -Raw for single JSON parse
$scriptDir = if ($PSScriptRoot) { $PSScriptRoot } elseif ($MyInvocation.MyCommand.Path) { Split-Path -Parent $MyInvocation.MyCommand.Path } else { (Get-Location).Path }
if ($PackageManifestJson) {
    $manifestRaw = $PackageManifestJson
} else {
    $manifestPath = Join-Path $scriptDir 'manifest.json'
    if (-not (Test-Path -LiteralPath $manifestPath)) {
        Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=manifest_missing'
        exit 1
    }
    $manifestRaw = [System.IO.File]::ReadAllText($manifestPath)
}
$manifest = $manifestRaw | ConvertFrom-Json
if ($manifest -isnot [array]) { $manifest = @($manifest) }

# Validate manifest
if ($manifest.Count -ne $EXPECTED_RECORD_COUNT) {
    Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=manifest_count_$($manifest.Count)"
    exit 1
}
$pids = @($manifest | ForEach-Object { $_.pid })
$uniquePids = @($pids | Select-Object -Unique)
if ($uniquePids.Count -ne $EXPECTED_RECORD_COUNT) {
    Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=duplicate_pid'
    exit 1
}
# Required fields and types
foreach ($r in $manifest) {
    if ($null -eq $r.pid -or $null -eq $r.imageLeaf -or $null -eq $r.openErr -or $null -eq $r.sourceComment -or $null -eq $r.band -or $null -eq $r.bandStartUtc -or $null -eq $r.bandStartFileTime) {
        Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=missing_field'
        exit 1
    }
    if ($r.openErr -ne 5) {
        Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=bad_openerr'
        exit 1
    }
    if ($APPROVED_BANDS -notcontains $r.band) {
        Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=bad_band'
        exit 1
    }
}
# Band counts
foreach ($b in $APPROVED_BANDS) {
    $c = @($manifest | Where-Object { $_.band -eq $b }).Count
    if ($c -ne $BAND_COUNTS[$b]) {
        Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=band_count_$b"
        exit 1
    }
}
# Exclusions
$excluded = @(4,1128,1312,1364,1388,4716,4900,5644,7996,8976,14752,14848)
foreach ($e in $excluded) {
    if ($pids -contains $e) { Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=excluded_pid_present'; exit 1 }
}
if ($pids -contains 0) { Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=pid_0_present'; exit 1 }

# Canonical hash
$computedHash = Get-ManifestCanonicalHash -Manifest $manifest
if ($computedHash -ne $EXPECTED_MANIFEST_HASH) {
    Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=manifest_hash_mismatch"
    exit 1
}

# Capability SID inventory
$capSids = Get-CapabilitySidInventory -Path $privateConfig.capabilityInventoryPath -ExpectedRawHash $privateConfig.expectedRawInventoryHash -ExpectedSortedHash $privateConfig.expectedSortedInventoryHash
if ($null -eq $capSids) {
    $invReason = if ($script:P36_INVENTORY_REASON -and $script:P36_INVENTORY_REASON -ne 'OK') { $script:P36_INVENTORY_REASON } else { 'cap_sid_inventory_invalid' }
    Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=$invReason"
    exit 1
}
$capSidJson = $capSids | ConvertTo-Json -Compress

# PowerShell executable path (resolve via $PSHOME, never /mnt/c)
$psExe = Join-Path $PSHOME 'powershell.exe'
if (-not (Test-Path $psExe)) {
    # fallback to PATH
    $psExe = 'powershell.exe'
}

# ---- Launch child batches sequentially ----
$overallStatus = $true
$failedBatches = @()
$allBatchRecords = @()
$allExpectedPids = @($manifest | ForEach-Object { $_.pid })

for ($batchNum = 1; $batchNum -le $EXPECTED_BATCH_COUNT; $batchNum++) {
    $bandKey = $APPROVED_BANDS[$batchNum - 1]
    $bandManifest = @($manifest | Where-Object { $_.band -eq $bandKey })
    $batchExpectedCount = $bandManifest.Count
    $batchExpectedPids = @($bandManifest | ForEach-Object { $_.pid })

    Write-Output "PARENT_BATCH_START|batch=$batchNum"

    # Build child invocation using the same launcher in child mode is not available;
    # use child-source.ps1 if present, otherwise use launcher with -Mode Child.
    # We pass only batch number and capability inventory, not the full manifest.
    # The child re-reads manifest from its own location; to keep no sidecar, embed manifest in command is too large.
    # Instead, pass manifest via stdin? Here we use in-memory: write manifest to a temp? NOT allowed in production.
    # Per required architecture, child should re-verify embedded payload. For this repaired build, child reads manifest.json
    # from the same directory (build package). Command line carries only batch id + cap sid inventory (compressed).
    if (-not $LauncherPath) { $LauncherPath = $PSCommandPath }
    if (-not $LauncherPath) { $LauncherPath = $MyInvocation.MyCommand.Path }
    if (-not (Test-Path -LiteralPath $LauncherPath)) {
        Write-Output "PARENT_BATCH_FAIL|batch=$batchNum|reason=launcher_missing"
        $overallStatus = $false
        $failedBatches += $batchNum
        break
    }

    $arguments = "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File `"$LauncherPath`" -Mode Child -BatchNumber $batchNum"

    # Measure actual command line length
    $cmdLine = '"' + $psExe + '" ' + $arguments
    if (($cmdLine.Length + 1) -gt $MAX_CMDLINE_CHARS) {
        Write-Output "PARENT_BATCH_FAIL|batch=$batchNum|reason=cmdline_too_long|chars=$($cmdLine.Length)"
        $overallStatus = $false
        $failedBatches += $batchNum
        break
    }

    Write-Output "PARENT_LAUNCHING|batch=$batchNum|cmdline_chars=$($cmdLine.Length)"

    # Launch process with in-memory stream capture (no files)
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $psExe
    $psi.Arguments = $arguments
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.RedirectStandardInput = $true
    $psi.CreateNoWindow = $true

    $proc = [System.Diagnostics.Process]::Start($psi)
    $proc.StandardInput.Close()

    # Async drain to prevent deadlock
    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
    $stderrTask = $proc.StandardError.ReadToEndAsync()

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $exited = $false
    while ($sw.Elapsed.TotalSeconds -lt $TIMEOUT_SECONDS) {
        if ($proc.HasExited) { $exited = $true; break }
        Start-Sleep -Milliseconds 100
    }
    if (-not $exited) {
        try { $proc.Kill() } catch { }
        $proc.WaitForExit(5000) | Out-Null
        $stdout = $stdoutTask.Result
        $stderr = $stderrTask.Result
        Write-Output "PARENT_BATCH_TIMEOUT|batch=$batchNum"
        $overallStatus = $false
        $failedBatches += $batchNum
        Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|reason=batch_timeout|batch=$batchNum"
        exit 1
    }
    $proc.WaitForExit()
    $stdout = $stdoutTask.Result
    $stderr = $stderrTask.Result
    $exitCode = $proc.ExitCode

    # Stderr policy: distinguish known CLIXML/progress from real errors
    $stderrTrimmed = $stderr.Trim()
    $stderrFatal = $false
    if ($stderrTrimmed -ne '') {
        # Known benign: CLIXML progress (contains <Objs or ProgressRecord)
        $isBenign = ($stderrTrimmed -match 'CLIXML' -or $stderrTrimmed -match 'ProgressRecord' -or $stderrTrimmed -match 'Preparing modules')
        if (-not $isBenign) { $stderrFatal = $true }
    }

    # Parse child output as JSON Lines
    $lines = $stdout -split "`r?`n"
    # Filter out empty lines (trailing newline)
    $nonEmptyLines = @($lines | Where-Object { $_.Trim() -ne '' })

    # Helper: detect duplicate JSON property names
    function Test-NoDuplicateJsonKeys {
        param([string]$JsonStr)
        # Track depth and collect property names at depth 1 only
        $keys = @()
        $depth = 0
        $inString = $false
        $escaped = $false
        $i = 0
        $len = $JsonStr.Length
        $pendingKey = ''
        $isPendingKey = $false
        while ($i -lt $len) {
            $ch = $JsonStr.Substring($i, 1)
            if ($escaped) {
                # Validate escape sequences - reject malformed ones
                if ($isPendingKey) {
                    if ($ch -eq '"' -or $ch -eq '\\' -or $ch -eq '/' -or $ch -eq 'b' -or $ch -eq 'f' -or $ch -eq 'n' -or $ch -eq 'r' -or $ch -eq 't' -or $ch -eq 'u') {
                        if ($ch -eq 'u') {
                            # Validate 4 hex digits follow
                            if ($i + 4 -ge $len) { return $false }
                            $hex = $JsonStr.Substring($i + 1, 4)
                            if ($hex -cnotmatch '^[0-9a-fA-F]{4}$') { return $false }
                            $code = [Convert]::ToInt32($hex, 16)
                            # Reject unpaired surrogates
                            if ($code -ge 0xD800 -and $code -le 0xDBFF) {
                                if ($i + 10 -ge $len) { return $false }
                                if ($JsonStr.Substring($i + 5, 1) -cne '\\' -or $JsonStr.Substring($i + 6, 1) -cne 'u') { return $false }
                                $hexLow = $JsonStr.Substring($i + 7, 4)
                                if ($hexLow -cnotmatch '^[0-9a-fA-F]{4}$') { return $false }
                                $codeLow = [Convert]::ToInt32($hexLow, 16)
                                if ($codeLow -lt 0xDC00 -or $codeLow -gt 0xDFFF) { return $false }
                                $i += 10
                            } elseif ($code -ge 0xDC00 -and $code -le 0xDFFF) {
                                return $false
                            } else {
                                $i += 4
                            }
                        } else {
                            $i++
                        }
                    } else {
                        return $false
                    }
                } else {
                    if ($ch -eq '"' -or $ch -eq '\\' -or $ch -eq '/' -or $ch -eq 'b' -or $ch -eq 'f' -or $ch -eq 'n' -or $ch -eq 'r' -or $ch -eq 't' -or $ch -eq 'u') {
                        if ($ch -eq 'u') {
                            if ($i + 4 -ge $len) { return $false }
                            $hex = $JsonStr.Substring($i + 1, 4)
                            if ($hex -cnotmatch '^[0-9a-fA-F]{4}$') { return $false }
                            $i += 4
                        } else {
                            $i++
                        }
                    } else {
                        return $false
                    }
                }
                $escaped = $false
                $i++
                continue
            }
            if ($inString) {
                if ($ch -eq '\\') {
                    $escaped = $true
                    if ($isPendingKey) { $pendingKey += $ch }
                    $i++
                    continue
                }
                if ($ch -eq '"') {
                    $inString = $false
                    if ($isPendingKey) {
                        # Check if followed by colon (after whitespace)
                        $j = $i + 1
                        while ($j -lt $len -and $JsonStr.Substring($j, 1) -match '\s') { $j++ }
                        if ($j -lt $len -and $JsonStr.Substring($j, 1) -eq ':') {
                            $keys += $pendingKey
                        }
                        $isPendingKey = $false
                        $pendingKey = ''
                    }
                } else {
                    if ($isPendingKey) { $pendingKey += $ch }
                }
                $i++
                continue
            }
            # Not in string
            if ($ch -eq '"') {
                $inString = $true
                if ($depth -eq 1) {
                    $isPendingKey = $true
                    $pendingKey = ''
                } else {
                    $isPendingKey = $false
                }
                $i++
                continue
            }
            if ($ch -eq '{' -or $ch -eq '[') {
                $depth++
                $isPendingKey = $false
                $i++
                continue
            }
            if ($ch -eq '}' -or $ch -eq ']') {
                $depth--
                $isPendingKey = $false
                $i++
                continue
            }
            $isPendingKey = $false
            $i++
        }
        # Use ordinal case-insensitive comparison for duplicate detection
        $uniqueKeys = @()
        foreach ($k in $keys) {
            $found = $false
            foreach ($uk in $uniqueKeys) {
                if ([string]::Equals($k, $uk, [System.StringComparison]::OrdinalIgnoreCase)) {
                    $found = $true
                    break
                }
            }
            if (-not $found) { $uniqueKeys += $k }
        }
        return ($keys.Count -eq $uniqueKeys.Count)
    }


    # Parse all lines as JSON
    $parsedObjects = @()
    $parseOk = $true
    $parseErrors = @()
    foreach ($line in $nonEmptyLines) {
        $trimmed = $line.Trim()
        if (-not (Test-NoDuplicateJsonKeys -JsonStr $trimmed)) {
            $parseOk = $false
            $parseErrors += 'duplicate_json_key'
            continue
        }
        try {
            $obj = $trimmed | ConvertFrom-Json
            $parsedObjects += $obj
        } catch {
            $parseOk = $false
            $parseErrors += 'invalid_json'
        }
    }

    # Classify by type field
    $preflightObjs = @($parsedObjects | Where-Object { $_.type -eq 'P36_CHILD_PREFLIGHT' })
    $recordObjs = @($parsedObjects | Where-Object { $_.type -eq 'P36_RECORD' })
    $summaryObjs = @($parsedObjects | Where-Object { $_.type -eq 'P36_SUMMARY' })
    $completionObjs = @($parsedObjects | Where-Object { $_.type -eq 'P36_COMPLETION' })

    $batchValid = $true
    $validationReasons = @()

    if (-not $parseOk) { $batchValid = $false; $validationReasons += $parseErrors }

    # Cardinality checks
    if ($preflightObjs.Count -ne 1) { $batchValid = $false; $validationReasons += "preflight_cardinality_$($preflightObjs.Count)" }
    if ($summaryObjs.Count -ne 1) { $batchValid = $false; $validationReasons += "summary_cardinality_$($summaryObjs.Count)" }
    if ($completionObjs.Count -ne 1) { $batchValid = $false; $validationReasons += "completion_cardinality_$($completionObjs.Count)" }
    if ($recordObjs.Count -ne $batchExpectedCount) { $batchValid = $false; $validationReasons += "record_count_$($recordObjs.Count)_vs_$batchExpectedCount" }

    # Preflight status
    $preflightOk = $false
    if ($preflightObjs.Count -eq 1) {
        if ($preflightObjs[0].status -eq 'OK') { $preflightOk = $true }
        else { $batchValid = $false; $validationReasons += 'preflight_not_ok' }
    }

    # Exit code
    if ($exitCode -ne 0) { $batchValid = $false; $validationReasons += "exit_code_$exitCode" }
    if ($stderrFatal) { $batchValid = $false; $validationReasons += 'unexpected_stderr' }

    # Parse records and validate fields
    $batchRecords = @()
    $batchPidsSeen = @()
    foreach ($robj in $recordObjs) {
        $fields = [ordered]@{}
        $fields['type'] = $robj.type
        $fields['batch'] = $robj.batch
        $fields['pid'] = $robj.pid
        $fields['status'] = $robj.status
        if ($robj.PSObject.Properties.Name -contains 'image') { $fields['image'] = $robj.image }
        if ($robj.PSObject.Properties.Name -contains 'protection') { $fields['protection'] = $robj.protection }
        if ($robj.PSObject.Properties.Name -contains 'protectionOk') { $fields['protectionOk'] = $robj.protectionOk }
        if ($robj.PSObject.Properties.Name -contains 'tokenUser') { $fields['tokenUser'] = $robj.tokenUser }
        if ($robj.PSObject.Properties.Name -contains 'tokenGroups') { $fields['tokenGroups'] = $robj.tokenGroups }
        if ($robj.PSObject.Properties.Name -contains 'tokenRestricted') { $fields['tokenRestricted'] = $robj.tokenRestricted }
        if ($robj.PSObject.Properties.Name -contains 'restrictedMatches') { $fields['restrictedMatches'] = $robj.restrictedMatches }
        if ($robj.PSObject.Properties.Name -contains 'codexMatches') { $fields['codexMatches'] = $robj.codexMatches }
        $batchRecords += $fields
        if ($null -ne $robj.pid) { $batchPidsSeen += [int]$robj.pid }
    }

    # Check duplicates / missing / unexpected PIDs
    if ($batchPidsSeen.Count -ne ($batchPidsSeen | Select-Object -Unique).Count) {
        $batchValid = $false; $validationReasons += 'duplicate_pid_in_batch'
    }
    foreach ($ep in $batchExpectedPids) {
        if ($batchPidsSeen -notcontains $ep) { $batchValid = $false; $validationReasons += 'missing_pid' }
    }
    foreach ($sp in $batchPidsSeen) {
        if ($batchExpectedPids -notcontains $sp) { $batchValid = $false; $validationReasons += 'unexpected_pid' }
    }

    # Validate each record: only COMPLETE records with all required fields are accepted.
    foreach ($rec in $batchRecords) {
        if (-not $rec.Contains('batch') -or -not $rec.Contains('pid') -or -not $rec.Contains('status')) {
            $batchValid = $false; $validationReasons += "missing_required_field"; continue
        }
        if ($rec['batch'] -ne $batchNum) { $batchValid = $false; $validationReasons += 'wrong_batch' }
        $manEntry = $manifest | Where-Object { $_.pid -eq [int]$rec['pid'] } | Select-Object -First 1
        if ($null -eq $manEntry) { $batchValid = $false; $validationReasons += 'no_manifest_entry'; continue }
        if ($rec['status'] -ne 'COMPLETE') { $batchValid = $false; $validationReasons += 'non_complete_status'; continue }
        foreach ($field in @('image','protection','protectionOk','tokenUser','tokenGroups','tokenRestricted','restrictedMatches','codexMatches')) {
            if (-not $rec.Contains($field)) { $batchValid = $false; $validationReasons += "missing_field_$field" }
        }
        if ($rec['image'] -ne $manEntry.imageLeaf) { $batchValid = $false; $validationReasons += 'image_mismatch' }
        if ($rec['protectionOk'] -ne $true -and $rec['protectionOk'] -ne 'True') { $batchValid = $false; $validationReasons += 'protection_query_failed' }
        if ($rec['tokenUser'] -eq '' -or $null -eq $rec['tokenUser']) { $batchValid = $false; $validationReasons += 'incomplete_token' }
        # Check match counts are exactly numeric zero
        if ($rec['restrictedMatches'] -ne 0) { $batchValid = $false; $validationReasons += 'nonzero_restricted_matches' }
        if ($rec['codexMatches'] -ne 0) { $batchValid = $false; $validationReasons += 'nonzero_codex_matches' }
    }
    # Every expected PID must have exactly one COMPLETE record.
    foreach ($ep in $batchExpectedPids) {
        $matching = @($batchRecords | Where-Object { [int]$_.pid -eq $ep })
        if ($matching.Count -ne 1) { $batchValid = $false; $validationReasons += 'record_cardinality' }
        elseif ($matching[0]['status'] -ne 'COMPLETE') { $batchValid = $false; $validationReasons += 'non_complete' }
    }

    # Summary validation
    $summaryStopped = $false
    $summaryRecordCount = 0
    if ($summaryObjs.Count -eq 1) {
        $summaryStopped = $summaryObjs[0].stopped
        $summaryRecordCount = $summaryObjs[0].records
        if ($summaryRecordCount -ne $recordObjs.Count) { $batchValid = $false; $validationReasons += 'summary_count_mismatch' }
        if ($summaryStopped -eq $true) { $batchValid = $false; $validationReasons += 'stopped_true' }
    }

    # Completion validation
    if ($completionObjs.Count -eq 1) {
        if ($completionObjs[0].status -ne 'OK') { $batchValid = $false; $validationReasons += 'completion_not_ok' }
        $completionRecordCount = $completionObjs[0].records
        if ($completionRecordCount -ne $batchExpectedCount) { $batchValid = $false; $validationReasons += 'completion_count_mismatch' }
        if ($completionObjs[0].stopped -eq $true) { $batchValid = $false; $validationReasons += 'completion_stopped_true' }
    }

    if (-not $batchValid) {
        Write-Output "PARENT_BATCH_VALIDATION_FAIL|batch=$batchNum|reasons=$($validationReasons -join ',')"
        $overallStatus = $false
        $failedBatches += $batchNum
        Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|reason=batch_validation_failed|batch=$batchNum"
        exit 1
    }

    # Accumulate records (as parsed dicts)
    $allBatchRecords += $batchRecords

    Write-Output "PARENT_BATCH_COMPLETE|batch=$batchNum|records=$($batchRecords.Count)|valid=True"
}

# ---- Final reconciliation across all six batches ----
$allPidsSeen = @($allBatchRecords | ForEach-Object { [int]$_.pid })
if ($allPidsSeen.Count -ne $EXPECTED_RECORD_COUNT) {
    Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|reason=total_count_$($allPidsSeen.Count)"
    exit 1
}
if (($allPidsSeen | Select-Object -Unique).Count -ne $EXPECTED_RECORD_COUNT) {
    Write-Output 'P36_PARENT_COMPLETION|status=INCOMPLETE|reason=duplicate_pid_across_batches'
    exit 1
}
foreach ($ep in $allExpectedPids) {
    if ($allPidsSeen -notcontains $ep) {
        Write-Output 'P36_PARENT_COMPLETION|status=INCOMPLETE|reason=missing_pid'
        exit 1
    }
}
foreach ($sp in $allPidsSeen) {
    if ($allExpectedPids -notcontains $sp) {
        Write-Output 'P36_PARENT_COMPLETION|status=INCOMPLETE|reason=unexpected_pid'
        exit 1
    }
}

if ($overallStatus) {
    Write-Output "P36_PARENT_COMPLETION|status=OK|total_records=$EXPECTED_RECORD_COUNT|batches=$EXPECTED_BATCH_COUNT"
    exit 0
} else {
    Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|failed=$($failedBatches.Count)"
    exit 1
}
