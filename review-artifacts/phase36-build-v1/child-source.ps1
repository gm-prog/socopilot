# child-source.ps1
# Phase 3.6 — Child inspection implementation
# Runs in Windows PowerShell 5.1, non-interactive, stdin closed.
# Inspects a single batch of fixed manifest PIDs.
# Read-only: no ACL, owner, group, or privilege changes.

param(
    [Parameter(Mandatory = $true)]
    [int]$BatchNumber
)

$ErrorActionPreference = 'Stop'

# ---- Constants ----
$PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
$TOKEN_QUERY = 0x0008
$TOKEN_USER = 1
$TOKEN_GROUPS = 2
$TOKEN_RESTRICTED_SIDS = 11
$PROCESS_PROTECTION_LEVEL_INFO = 7

# ---- Embedded C# interop ----
# The C# source is embedded here. In the final launcher, this is compiled
# in-memory via Add-Type. The interop.cs file contains the same declarations.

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
    public static extern bool LookupPrivilegeValueW(string lpSystemName, string lpPrivilegeName, out LUID lpLuid);

    [StructLayout(LayoutKind.Sequential)]
    public struct LUID
    {
        public uint LowPart;
        public int HighPart;
    }

    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern bool ConvertSidToStringSidW(IntPtr Sid, out IntPtr StringSid);

    [DllImport("advapi32.dll", SetLastError = true)]
    public static extern IntPtr LocalFree(IntPtr hMem);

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

Add-Type -TypeDefinition $interopSource -Language CSharp

# ---- Parse manifest ----
$scriptDir = if ($PSScriptRoot) { $PSScriptRoot } elseif ($MyInvocation.MyCommand.Path) { Split-Path -Parent $MyInvocation.MyCommand.Path } else { (Get-Location).Path }
$manifestPath = Join-Path $scriptDir 'manifest.json'
$manifest = Get-Content -Path $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$capSidPath = 'C:\Users\deysa\.codex\cap_sid'
$capSids = Get-Content -Path $capSidPath -Raw -Encoding UTF8 | ConvertFrom-Json

# Validate capability SID inventory
if ($capSids.Count -ne 141) {
    Write-Output "P36_CHILD_PREFLIGHT|batch=$BatchNumber|status=FAIL|reason=cap_sid_count_$($capSids.Count)"
    exit 1
}

$sortedCapSids = $capSids | Sort-Object
$capSidHashInput = ($sortedCapSids -join "`n")
$capSidHash = [System.BitConverter]::ToString(
    [System.Security.Cryptography.SHA256]::Create().ComputeHash(
        [System.Text.Encoding]::UTF8.GetBytes($capSidHashInput)
    )
).Replace("-", "").ToLower()
$expectedCapSidHash = "f3025d21711eefd0a9edb3b03c2c642e40b536e2c7c9619504d518bf462dd7cb"

if ($capSidHash -ne $expectedCapSidHash) {
    Write-Output "P36_CHILD_PREFLIGHT|batch=$BatchNumber|status=FAIL|reason=cap_sid_hash_mismatch"
    exit 1
}

# ---- Caller preflight ----
$preflightOk = $true
$preflightReason = "OK"

# Check PowerShell version
if ($PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSEdition -ne 'Desktop') {
    $preflightOk = $false
    $preflightReason = "not_powershell_5.1_desktop"
}

# Check identity
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$expectedUser = 'SAMRAT\deysa'
$expectedSid = 'S-1-5-21-2717640754-4013591676-3124004338-1001'

if ($identity.Name -ne $expectedUser) {
    $preflightOk = $false
    $preflightReason = "unexpected_user_$($identity.Name)"
}
if ($identity.User.Value -ne $expectedSid) {
    $preflightOk = $false
    $preflightReason = "unexpected_sid_$($identity.User.Value)"
}

# Check elevation
$principal = New-Object System.Security.Principal.WindowsPrincipal($identity)
$isAdmin = $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)

# Token elevation type (2 = Full)
$tokenElevType = 0
try {
    $tokHandle = [IntPtr]::Zero
    $opened = [P36Interop]::OpenProcessToken(
        [System.Diagnostics.Process]::GetCurrentProcess().Handle,
        $TOKEN_QUERY, [ref]$tokHandle
    )
    if ($opened -and $tokHandle -ne [IntPtr]::Zero) {
        # GetTokenInformation TokenElevationType (18)
        $buf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal(4)
        try {
            $ret = 0
            $ok = [P36Interop]::GetTokenInformation($tokHandle, 18, $buf, 4, [ref]$ret)
            if ($ok) {
                $tokenElevType = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, 0)
            }
        } finally {
            [System.Runtime.InteropServices.Marshal]::FreeHGlobal($buf)
            [P36Interop]::CloseHandle($tokHandle) | Out-Null
        }
    }
} catch {
    $preflightOk = $false
    $preflightReason = "token_query_failed"
}

if ($tokenElevType -ne 2) {
    $preflightOk = $false
    $preflightReason = "elevation_type_$tokenElevType"
}

# Check integrity level (S-1-16-12288 = High)
$integritySid = $null
try {
    $tokHandle = [IntPtr]::Zero
    $opened = [P36Interop]::OpenProcessToken(
        [System.Diagnostics.Process]::GetCurrentProcess().Handle,
        $TOKEN_QUERY, [ref]$tokHandle
    )
    if ($opened -and $tokHandle -ne [IntPtr]::Zero) {
        # GetTokenInformation TokenIntegrityLevel (25)
        $ret = 0
        [P36Interop]::GetTokenInformation($tokHandle, 25, [IntPtr]::Zero, 0, [ref]$ret) | Out-Null
        if ($ret -gt 0) {
            $buf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($ret)
            try {
                $ok = [P36Interop]::GetTokenInformation($tokHandle, 25, $buf, $ret, [ref]$ret)
                if ($ok -and $ret -gt 0) {
                    $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($buf, 0)
                    $integritySid = [P36Interop]::SidToString($sidPtr)
                }
            } finally {
                [System.Runtime.InteropServices.Marshal]::FreeHGlobal($buf)
            }
        }
        [P36Interop]::CloseHandle($tokHandle) | Out-Null
    }
} catch {
    $preflightOk = $false
    $preflightReason = "integrity_query_failed"
}

if ($integritySid -ne 'S-1-16-12288') {
    $preflightOk = $false
    $preflightReason = "integrity_$integritySid"
}

# Check SeDebugPrivilege present and enabled
$seDebugPresent = $false
$seDebugEnabled = $false
try {
    $tokHandle = [IntPtr]::Zero
    $opened = [P36Interop]::OpenProcessToken(
        [System.Diagnostics.Process]::GetCurrentProcess().Handle,
        $TOKEN_QUERY, [ref]$tokHandle
    )
    if ($opened -and $tokHandle -ne [IntPtr]::Zero) {
        $ret = 0
        [P36Interop]::GetTokenInformation($tokHandle, 3, [IntPtr]::Zero, 0, [ref]$ret) | Out-Null
        if ($ret -gt 0) {
            $buf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($ret)
            try {
                $ok = [P36Interop]::GetTokenInformation($tokHandle, 3, $buf, $ret, [ref]$ret)
                if ($ok -and $ret -gt 0) {
                    $privCount = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, 0)
                    # Lookup SeDebugPrivilege LUID
                    $luid = New-Object P36Interop+LUID
                    $lookupOk = [P36Interop]::LookupPrivilegeValueW($null, "SeDebugPrivilege", [ref]$luid)
                    if (-not $lookupOk) { throw "LookupPrivilegeValueW failed" }
                    # TOKEN_PRIVILEGES: Count at 0, then LUID_AND_ATTRIBUTES (16 bytes each on x64)
                    $stride = if ([IntPtr]::Size -eq 8) { 12 } else { 12 }
                    for ($i = 0; $i -lt $privCount; $i++) {
                        $off = 4 + $i * $stride
                        if ($off + $stride -gt $ret) { $stopped = $true; $stopReason = "TRUNCATED_PRIVILEGES"; break }
                        $lo = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, $off)
                        $hi = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, $off + 4)
                        $attrs = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, $off + 8)
                        if ($lo -eq $luid.LowPart -and $hi -eq $luid.HighPart) {
                            $seDebugPresent = $true
                            if ($attrs -band 0x00000002) {  # SE_PRIVILEGE_ENABLED
                                $seDebugEnabled = $true
                            }
                        }
                    }
                }
            } finally {
                [System.Runtime.InteropServices.Marshal]::FreeHGlobal($buf)
            }
        }
        [P36Interop]::CloseHandle($tokHandle) | Out-Null
    }
} catch {
    $preflightOk = $false
    $preflightReason = "privilege_query_failed"
}

if (-not $seDebugPresent -or -not $seDebugEnabled) {
    $preflightOk = $false
    $preflightReason = "se_debug_not_present_or_enabled"
}

# Verify BUILTIN Administrators SID S-1-5-32-544 and Local Administrators alias S-1-5-114 are enabled
$adminSidsOk = $false
$localAdminAliasOk = $false
try {
    $tokHandle = [IntPtr]::Zero
    $opened = [P36Interop]::OpenProcessToken([System.Diagnostics.Process]::GetCurrentProcess().Handle, $TOKEN_QUERY, [ref]$tokHandle)
    if ($opened -and $tokHandle -ne [IntPtr]::Zero) {
        $ret = 0
        [P36Interop]::GetTokenInformation($tokHandle, 2, [IntPtr]::Zero, 0, [ref]$ret) | Out-Null
        if ($ret -gt 0) {
            $buf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($ret)
            try {
                $ok = [P36Interop]::GetTokenInformation($tokHandle, 2, $buf, $ret, [ref]$ret)
                if ($ok -and $ret -gt 0) {
                    $groupCount = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, 0)
                    $offset = if ([IntPtr]::Size -eq 8) { 8 } else { 4 }
                    $stride = if ([IntPtr]::Size -eq 8) { 16 } else { 8 }
                    for ($g = 0; $g -lt $groupCount; $g++) {
                        $entryOff = $offset + $g * $stride
                        if ($entryOff + [IntPtr]::Size -gt $ret) { break }
                        $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($buf, $entryOff)
                        if ([P36Interop]::IsValidSidInBuffer($buf, $ret, $sidPtr)) {
                            $sidStr = [P36Interop]::SidToString($sidPtr)
                            $attrs = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, $entryOff + [IntPtr]::Size)
                            $enabled = ($attrs -band 0x00000004) -ne 0
                            if ($sidStr -eq 'S-1-5-32-544' -and $enabled) { $adminSidsOk = $true }
                            if ($sidStr -eq 'S-1-5-114' -and $enabled) { $localAdminAliasOk = $true }
                        }
                    }
                }
            } finally {
                [System.Runtime.InteropServices.Marshal]::FreeHGlobal($buf)
            }
        }
        [P36Interop]::CloseHandle($tokHandle) | Out-Null
    }
} catch {
    $preflightOk = $false
    $preflightReason = "admin_group_query_failed"
}

if (-not $adminSidsOk) {
    $preflightOk = $false
    $preflightReason = "builtin_administrators_not_enabled"
}
if (-not $localAdminAliasOk) {
    $preflightOk = $false
    $preflightReason = "local_administrators_alias_not_enabled"
}

# Emit preflight marker
$preflightStatus = if ($preflightOk) { "OK" } else { "FAIL" }
Write-Output "P36_CHILD_PREFLIGHT|batch=$BatchNumber|status=$preflightStatus|reason=$preflightReason"

if (-not $preflightOk) {
    exit 1
}

# ---- Process and token inspection ----
# Dedicated Codex identity SIDs
$codexSids = @(
    'S-1-5-21-2717640754-4013591676-3124004338-1034',
    'S-1-5-21-2717640754-4013591676-3124004338-1035',
    'S-1-5-21-2717640754-4013591676-3124004338-1036'
)

$recordCount = 0
$stopped = $false
$stopReason = "NONE"

# ---- Batch isolation ----
$bandByBatch = @{
    1 = '0–4999'
    2 = '5000–9999'
    3 = '10000–14999'
    4 = '15000–19999'
    5 = '20000–24999'
    6 = '25000–29999'
}
$allowedBand = $bandByBatch[$BatchNumber]
if (-not $allowedBand) {
    Write-Output "P36_CHILD_PREFLIGHT|batch=$BatchNumber|status=FAIL|reason=invalid_batch_number"
    exit 1
}

# Validate manifest has no duplicates
$allPids = @($manifest | ForEach-Object { $_.pid })
$uniquePids = @($allPids | Select-Object -Unique)
if ($allPids.Count -ne $uniquePids.Count) {
    Write-Output "P36_CHILD_PREFLIGHT|batch=$BatchNumber|status=FAIL|reason=duplicate_pid_in_manifest"
    exit 1
}

# Filter to this batch only
$batchManifest = @($manifest | Where-Object { $_.band -eq $allowedBand })
if ($batchManifest.Count -eq 0) {
    Write-Output "P36_CHILD_PREFLIGHT|batch=$BatchNumber|status=FAIL|reason=empty_batch"
    exit 1
}

# Validate each batch record belongs to correct band and PID range
foreach ($entry in $batchManifest) {
    if ($entry.band -ne $allowedBand) {
        Write-Output "P36_CHILD_PREFLIGHT|batch=$BatchNumber|status=FAIL|reason=wrong_band_for_pid_$($entry.pid)"
        exit 1
    }
}

foreach ($entry in $batchManifest) {
    if ($stopped) { break }
    if ($stopped) { break }

    $targetPid = $entry.pid
    $expectedImage = $entry.imageLeaf
    $bandStartFileTime = $entry.bandStartFileTime

    # Open process
    $hProcess = [P36Interop]::OpenProcess($PROCESS_QUERY_LIMITED_INFORMATION, $false, $targetPid)
    if ($hProcess -eq [IntPtr]::Zero) {
        $err = [System.Runtime.InteropServices.Marshal]::GetLastWin32Error()
        Write-Output "P36_RECORD|batch=$BatchNumber|pid=$targetPid|status=PROCESS_OPEN_FAILED|error=$err"
        $recordCount++
        continue
    }

    try {
        # Verify PID
        $actualPid = [P36Interop]::GetProcessId($hProcess)
        if ($actualPid -ne $targetPid) {
            Write-Output "P36_RECORD|batch=$BatchNumber|pid=$targetPid|status=PID_MISMATCH|actual=$actualPid"
            $recordCount++
            continue
        }

        # Get process times
        $creationTime = 0; $exitTime = 0; $kernelTime = 0; $userTime = 0
        $timesOk = [P36Interop]::GetProcessTimes($hProcess, [ref]$creationTime, [ref]$exitTime, [ref]$kernelTime, [ref]$userTime)
        if (-not $timesOk) {
            Write-Output "P36_RECORD|batch=$BatchNumber|pid=$targetPid|status=PROCESS_TIMES_FAILED"
            $recordCount++
            continue
        }

        # Check creation time not later than band start
        if ($creationTime -gt $bandStartFileTime) {
            Write-Output "P36_RECORD|batch=$BatchNumber|pid=$targetPid|status=CREATION_TIME_AFTER_BAND_START|creation=$creationTime|bandStart=$bandStartFileTime"
            $recordCount++
            continue
        }

        # Query full process image name
        $sb = New-Object System.Text.StringBuilder(1024)
        $size = 1024
        $imageOk = [P36Interop]::QueryFullProcessImageNameW($hProcess, 0, $sb, [ref]$size)
        $imageLeaf = ""
        if ($imageOk) {
            $fullPath = $sb.ToString()
            $imageLeaf = [System.IO.Path]::GetFileName($fullPath)
        } else {
            $imageLeaf = ""
        }

        # Compare image leaf (case-insensitive)
        if ($imageLeaf -ine $expectedImage) {
            Write-Output "P36_RECORD|batch=$BatchNumber|pid=$targetPid|status=IMAGE_MISMATCH|expected=$expectedImage|actual=$imageLeaf"
            $recordCount++
            continue
        }

        # Query process protection level (class 7)
        $protBuf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal(4)
        $protValue = 0
        $protOk = $false
        try {
            $protOk = [P36Interop]::GetProcessInformation($hProcess, $PROCESS_PROTECTION_LEVEL_INFO, $protBuf, 4)
            if ($protOk) {
                $protValue = [System.Runtime.InteropServices.Marshal]::ReadInt32($protBuf, 0)
            }
        } finally {
            [System.Runtime.InteropServices.Marshal]::FreeHGlobal($protBuf)
        }

        # Open process token
        $hToken = [IntPtr]::Zero
        $tokenOpened = [P36Interop]::OpenProcessToken($hProcess, $TOKEN_QUERY, [ref]$hToken)
        if (-not $tokenOpened -or $hToken -eq [IntPtr]::Zero) {
            $err = [System.Runtime.InteropServices.Marshal]::GetLastWin32Error()
            Write-Output "P36_RECORD|batch=$BatchNumber|pid=$targetPid|status=TOKEN_OPEN_FAILED|error=$err|protection=$protValue|protectionOk=$protOk"
            $recordCount++
            continue
        }

        try {
            $tuOk = $false
            $tgOk = $false
            $trOk = $false
            # Query TokenUser (1)
            $tokenUserSid = $null
            $tuRet = 0
            [P36Interop]::GetTokenInformation($hToken, $TOKEN_USER, [IntPtr]::Zero, 0, [ref]$tuRet) | Out-Null
            if ($tuRet -gt 0) {
                $tuBuf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($tuRet)
                try {
                    $tuOk = [P36Interop]::GetTokenInformation($hToken, $TOKEN_USER, $tuBuf, $tuRet, [ref]$tuRet)
                    if ($tuOk -and $tuRet -gt 0) {
                        $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($tuBuf, 0)
                        if ([P36Interop]::IsValidSidInBuffer($tuBuf, $tuRet, $sidPtr)) {
                            $tokenUserSid = [P36Interop]::SidToString($sidPtr)
                        }
                    }
                } finally {
                    [System.Runtime.InteropServices.Marshal]::FreeHGlobal($tuBuf)
                }
            }

            # Query TokenGroups (2)
            $tokenGroupSids = @()
            $tgRet = 0
            [P36Interop]::GetTokenInformation($hToken, $TOKEN_GROUPS, [IntPtr]::Zero, 0, [ref]$tgRet) | Out-Null
            if ($tgRet -gt 0) {
                $tgBuf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($tgRet)
                try {
                    $tgOk = [P36Interop]::GetTokenInformation($hToken, $TOKEN_GROUPS, $tgBuf, $tgRet, [ref]$tgRet)
                    if ($tgOk -and $tgRet -gt 0) {
                        $groupCount = [System.Runtime.InteropServices.Marshal]::ReadInt32($tgBuf, 0)
                        $offset = if ([IntPtr]::Size -eq 8) { 8 } else { 4 }
                        $stride = if ([IntPtr]::Size -eq 8) { 16 } else { 8 }
                        for ($g = 0; $g -lt $groupCount; $g++) {
                            $entryOff = $offset + $g * $stride
                            if ($entryOff + [IntPtr]::Size -gt $tgRet) { $stopped = $true; $stopReason = "TRUNCATED_TOKEN_GROUPS"; break }
                            $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($tgBuf, $entryOff)
                            if ([P36Interop]::IsValidSidInBuffer($tgBuf, $tgRet, $sidPtr)) {
                                $sidStr = [P36Interop]::SidToString($sidPtr)
                                if ($sidStr) { $tokenGroupSids += $sidStr }
                            }
                        }
                    }
                } finally {
                    [System.Runtime.InteropServices.Marshal]::FreeHGlobal($tgBuf)
                }
            }

            # Query TokenRestrictedSids (11)
            $restrictedSids = @()
            $trRet = 0
            [P36Interop]::GetTokenInformation($hToken, $TOKEN_RESTRICTED_SIDS, [IntPtr]::Zero, 0, [ref]$trRet) | Out-Null
            if ($trRet -gt 0) {
                $trBuf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($trRet)
                try {
                    $trOk = [P36Interop]::GetTokenInformation($hToken, $TOKEN_RESTRICTED_SIDS, $trBuf, $trRet, [ref]$trRet)
                    if ($trOk -and $trRet -gt 0) {
                        $rcount = [System.Runtime.InteropServices.Marshal]::ReadInt32($trBuf, 0)
                        $roffset = if ([IntPtr]::Size -eq 8) { 8 } else { 4 }
                        $rstride = if ([IntPtr]::Size -eq 8) { 16 } else { 8 }
                        for ($r = 0; $r -lt $rcount; $r++) {
                            $rentryOff = $roffset + $r * $rstride
                            if ($rentryOff + [IntPtr]::Size -gt $trRet) { $stopped = $true; $stopReason = "TRUNCATED_TOKEN_RESTRICTED"; break }
                            $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($trBuf, $rentryOff)
                            if ([P36Interop]::IsValidSidInBuffer($trBuf, $trRet, $sidPtr)) {
                                $sidStr = [P36Interop]::SidToString($sidPtr)
                                if ($sidStr) { $restrictedSids += $sidStr }
                            }
                        }
                    }
                } finally {
                    [System.Runtime.InteropServices.Marshal]::FreeHGlobal($trBuf)
                }
            }

            # Compare restricted SIDs against capability inventory
            $restrictedMatchCount = 0
            foreach ($rsid in $restrictedSids) {
                if ($capSids -contains $rsid) {
                    $restrictedMatchCount++
                }
            }

            # Compare TokenUser and TokenGroups against Codex identities
            $codexMatchCount = 0
            if ($tokenUserSid -and ($codexSids -contains $tokenUserSid)) {
                $codexMatchCount++
            }
            foreach ($gsid in $tokenGroupSids) {
                if ($codexSids -contains $gsid) {
                    $codexMatchCount++
                }
            }

            # Emit record - only COMPLETE if all token queries succeeded and validated
            $restrictedList = $restrictedSids -join ';'
            $groupList = $tokenGroupSids -join ';'
            $tokenDataValid = ($tuOk -and $tgOk -and $trOk -and $null -ne $tokenUserSid)
            if ($tokenDataValid) {
                Write-Output "P36_RECORD|batch=$BatchNumber|pid=$targetPid|status=COMPLETE|image=$imageLeaf|protection=$protValue|protectionOk=$protOk|tokenUser=$tokenUserSid|tokenGroups=$($tokenGroupSids.Count)|tokenRestricted=$($restrictedSids.Count)|restrictedMatches=$restrictedMatchCount|codexMatches=$codexMatchCount|restrictedList=$restrictedList"
            } else {
                Write-Output "P36_RECORD|batch=$BatchNumber|pid=$targetPid|status=INCOMPLETE_TOKEN_DATA|image=$imageLeaf|protection=$protValue|protectionOk=$protOk|tokenUser=$tokenUserSid|tokenGroups=$($tokenGroupSids.Count)|tokenRestricted=$($restrictedSids.Count)|tuOk=$tuOk|tgOk=$tgOk|trOk=$trOk"
                $stopped = $true
                $stopReason = "INCOMPLETE_TOKEN_DATA"
            }

            # Stop if any match found
            if ($restrictedMatchCount -gt 0 -or $codexMatchCount -gt 0) {
                $stopped = $true
                $stopReason = "SID_MATCH_DETECTED"
            }

        } finally {
            $closeTokenOk = [P36Interop]::CloseHandle($hToken)
            if (-not $closeTokenOk) {
                $stopped = $true
                $stopReason = "TOKEN_HANDLE_CLOSE_FAILED"
            }
        }

    } finally {
        $closeProcOk = [P36Interop]::CloseHandle($hProcess)
        if (-not $closeProcOk) {
            $stopped = $true
            $stopReason = "PROCESS_HANDLE_CLOSE_FAILED"
        }
    }

    $recordCount++
}

# Emit summary and completion markers
Write-Output "P36_SUMMARY|batch=$BatchNumber|records=$recordCount|stopped=$stopped|stopReason=$stopReason"
Write-Output "P36_CHILD_DONE|batch=$BatchNumber|status=OK|records=$recordCount|stopped=$stopped"

exit 0