# child-source.ps1
# Phase 3.6 — Child inspection implementation
# Runs in Windows PowerShell 5.1, non-interactive, stdin closed.
# Inspects a single batch of fixed manifest PIDs.
# Read-only: no ACL, owner, group, or privilege changes.

param(
    [Parameter(Mandatory = $true)]
    [int]$BatchNumber,
    [string]$LauncherPath = '',
    [string]$PackageManifestJson = '',
    [string]$PackageStrictJsonParserSource = '',
    [string]$PackageSharedParserSource = '',
    # Test-only dependency injection at the internal script boundary. The
    # production launcher never passes this value; it cannot be supplied by
    # environment variable, command line, or configuration.
    [hashtable]$TestConfigArgs = $null
)

$ErrorActionPreference = 'Stop'

# ---- Load canonical strict JSON parser (authenticated package component) ----
if (-not $PackageStrictJsonParserSource) {
    $preflightObj = [ordered]@{
        type = "P36_CHILD_PREFLIGHT"
        batch = $BatchNumber
        status = "FAIL"
        reason = "strict_parser_missing"
    }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}
. ([scriptblock]::Create($PackageStrictJsonParserSource))

# ---- Load shared capability parser (authenticated package component) ----
if (-not $PackageSharedParserSource) {
    $preflightObj = [ordered]@{
        type = "P36_CHILD_PREFLIGHT"
        batch = $BatchNumber
        status = "FAIL"
        reason = "shared_parser_missing"
    }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}
. ([scriptblock]::Create($PackageSharedParserSource))

# Interop type P36Interop is already loaded by the launcher process.
# Do NOT recompile or call Add-Type here.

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
    $preflightObj = [ordered]@{
        type = "P36_CHILD_PREFLIGHT"
        batch = $BatchNumber
        status = "FAIL"
        reason = $script:P36_CONFIG_REASON
    }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}

# ---- Constants ----
$PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
$TOKEN_QUERY = 0x0008
$TOKEN_USER = 1
$TOKEN_GROUPS = 2
$TOKEN_RESTRICTED_SIDS = 11
$PROCESS_PROTECTION_LEVEL_INFO = 7

# ---- Load manifest from authenticated package ----
if (-not $PackageManifestJson) {
    $preflightObj = [ordered]@{
        type = "P36_CHILD_PREFLIGHT"
        batch = $BatchNumber
        status = "FAIL"
        reason = "manifest_missing"
    }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}
$manifest = $PackageManifestJson | ConvertFrom-Json
if ($manifest -isnot [array]) { $manifest = @($manifest) }

# ---- Capability SID inventory (independent verification) ----
$capSidPath = $privateConfig.capabilityInventoryPath
$capSidResult = Get-CapabilitySidInventory -Path $capSidPath -ExpectedRawHash $privateConfig.expectedRawInventoryHash -ExpectedSortedHash $privateConfig.expectedSortedInventoryHash
if ($null -eq $capSidResult) {
    $invReason = if ($script:P36_INVENTORY_REASON -and $script:P36_INVENTORY_REASON -ne 'OK') { $script:P36_INVENTORY_REASON } else { 'cap_sid_inventory_invalid' }
    $preflightObj = [ordered]@{
        type = "P36_CHILD_PREFLIGHT"
        batch = $BatchNumber
        status = "FAIL"
        reason = $invReason
    }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}
$capSids = $capSidResult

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
$expectedUser = $privateConfig.expectedCallerIdentity
$expectedSid = $privateConfig.expectedUserSid

if ($identity.Name -ne $expectedUser) {
    $preflightOk = $false
    $preflightReason = "unexpected_user"
}
if ($identity.User.Value -ne $expectedSid) {
    $preflightOk = $false
    $preflightReason = "unexpected_sid"
}

# Check elevation type (2 = Full)
$tokenElevType = 0
$tokHandle = [IntPtr]::Zero
$opened = [P36Interop]::OpenProcessToken([System.Diagnostics.Process]::GetCurrentProcess().Handle, $TOKEN_QUERY, [ref]$tokHandle)
if ($opened -and $tokHandle -ne [IntPtr]::Zero) {
    $buf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal(4)
    try {
        $ret = 0
        $ok = [P36Interop]::GetTokenInformation($tokHandle, 18, $buf, 4, [ref]$ret)
        if ($ok -and $ret -ge 4) {
            $tokenElevType = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, 0)
        }
    } finally {
        [System.Runtime.InteropServices.Marshal]::FreeHGlobal($buf)
    }
    [P36Interop]::CloseHandle($tokHandle) | Out-Null
}
if ($tokenElevType -ne 2) {
    $preflightOk = $false
    $preflightReason = "elevation_type_not_full"
}

# Check integrity level (S-1-16-12288 = High)
$integritySid = $null
$tokHandle = [IntPtr]::Zero
$opened = [P36Interop]::OpenProcessToken([System.Diagnostics.Process]::GetCurrentProcess().Handle, $TOKEN_QUERY, [ref]$tokHandle)
if ($opened -and $tokHandle -ne [IntPtr]::Zero) {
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
if ($integritySid -ne 'S-1-16-12288') {
    $preflightOk = $false
    $preflightReason = "integrity_mismatch"
}

# Check SeDebugPrivilege present and enabled
$seDebugPresent = $false
$seDebugEnabled = $false
$tokHandle = [IntPtr]::Zero
$opened = [P36Interop]::OpenProcessToken([System.Diagnostics.Process]::GetCurrentProcess().Handle, $TOKEN_QUERY, [ref]$tokHandle)
if ($opened -and $tokHandle -ne [IntPtr]::Zero) {
    $ret = 0
    [P36Interop]::GetTokenInformation($tokHandle, 3, [IntPtr]::Zero, 0, [ref]$ret) | Out-Null
    if ($ret -gt 0) {
        $buf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($ret)
        try {
            $ok = [P36Interop]::GetTokenInformation($tokHandle, 3, $buf, $ret, [ref]$ret)
            if ($ok -and $ret -gt 0) {
                $privCount = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, 0)
                $luid = New-Object P36Interop+LUID
                $lookupOk = [P36Interop]::LookupPrivilegeValueW($null, "SeDebugPrivilege", [ref]$luid)
                if ($lookupOk) {
                    $stride = 12
                    for ($i = 0; $i -lt $privCount; $i++) {
                        $off = 4 + $i * $stride
                        # Validate entry bounds
                        if ($off + $stride -gt $ret) {
                            $seDebugPresent = $false
                            $seDebugEnabled = $false
                            break
                        }
                        $lo = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, $off)
                        $hi = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, $off + 4)
                        $attrs = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, $off + 8)
                        if ($lo -eq $luid.LowPart -and $hi -eq $luid.HighPart) {
                            $seDebugPresent = $true
                            if ($attrs -band 0x00000002) { $seDebugEnabled = $true }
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
if (-not $seDebugPresent -or -not $seDebugEnabled) {
    $preflightOk = $false
    $preflightReason = "se_debug_not_present_or_enabled"
}

# Check admin groups
$adminSidsOk = $false
$localAdminAliasOk = $false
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
                    # Validate complete entry bounds
                    if ($entryOff + $stride -gt $ret) {
                        $preflightOk = $false
                        $preflightReason = "truncated_group_entry"
                        break
                    }
                    $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($buf, $entryOff)
                    # Validate SID pointer and structure
                    if (-not [P36Interop]::IsValidSidInBuffer($buf, $ret, $sidPtr)) {
                        $preflightOk = $false
                        $preflightReason = "invalid_sid_pointer"
                        break
                    }
                    $sidStr = [P36Interop]::SidToString($sidPtr)
                    if ($null -eq $sidStr) {
                        $preflightOk = $false
                        $preflightReason = "sid_conversion_failed"
                        break
                    }
                    $attrs = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf, $entryOff + [IntPtr]::Size)
                    $enabled = ($attrs -band 0x00000004) -ne 0
                    if ($sidStr -eq 'S-1-5-32-544' -and $enabled) { $adminSidsOk = $true }
                    if ($sidStr -eq 'S-1-5-114' -and $enabled) { $localAdminAliasOk = $true }
                }
            }
        } finally {
            [System.Runtime.InteropServices.Marshal]::FreeHGlobal($buf)
        }
    }
    [P36Interop]::CloseHandle($tokHandle) | Out-Null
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
$preflightObj = [ordered]@{
    type = "P36_CHILD_PREFLIGHT"
    batch = $BatchNumber
    status = $preflightStatus
    reason = $preflightReason
}
Write-Output ($preflightObj | ConvertTo-Json -Compress)

if (-not $preflightOk) {
    exit 1
}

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
    $preflightObj = [ordered]@{
        type = "P36_CHILD_PREFLIGHT"
        batch = $BatchNumber
        status = "FAIL"
        reason = "invalid_batch_number"
    }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}

# Filter to this batch only
$batchManifest = @($manifest | Where-Object { $_.band -eq $allowedBand })
if ($batchManifest.Count -eq 0) {
    $preflightObj = [ordered]@{
        type = "P36_CHILD_PREFLIGHT"
        batch = $BatchNumber
        status = "FAIL"
        reason = "empty_batch"
    }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}

# ---- Process and token inspection ----
$codexSids = $privateConfig.expectedCapabilitySids

$recordCount = 0
$stopped = $false
$stopReason = "NONE"

foreach ($entry in $batchManifest) {
    if ($stopped) { break }

    $targetPid = $entry.pid
    $expectedImage = $entry.imageLeaf
    $bandStartFileTime = $entry.bandStartFileTime

    # Open process
    $hProcess = [P36Interop]::OpenProcess($PROCESS_QUERY_LIMITED_INFORMATION, $false, $targetPid)
    if ($hProcess -eq [IntPtr]::Zero) {
        $err = [System.Runtime.InteropServices.Marshal]::GetLastWin32Error()
        $recordObj = [ordered]@{ type = "P36_RECORD"; batch = $BatchNumber; pid = $targetPid; status = "PROCESS_OPEN_FAILED"; error = $err }
        Write-Output ($recordObj | ConvertTo-Json -Compress)
        $recordCount++
        $stopped = $true
        $stopReason = "PROCESS_OPEN_FAILED"
        break
    }

    try {
        # Verify PID
        $actualPid = [P36Interop]::GetProcessId($hProcess)
        if ($actualPid -ne $targetPid) {
            $recordObj = [ordered]@{ type = "P36_RECORD"; batch = $BatchNumber; pid = $targetPid; status = "PID_MISMATCH"; actual = $actualPid }
            Write-Output ($recordObj | ConvertTo-Json -Compress)
            $recordCount++
            $stopped = $true
            $stopReason = "PID_MISMATCH"
            break
        }

        # Get process times
        $creationTime = 0; $exitTime = 0; $kernelTime = 0; $userTime = 0
        $timesOk = [P36Interop]::GetProcessTimes($hProcess, [ref]$creationTime, [ref]$exitTime, [ref]$kernelTime, [ref]$userTime)
        if (-not $timesOk) {
            $recordObj = [ordered]@{ type = "P36_RECORD"; batch = $BatchNumber; pid = $targetPid; status = "PROCESS_TIMES_FAILED" }
            Write-Output ($recordObj | ConvertTo-Json -Compress)
            $recordCount++
            $stopped = $true
            $stopReason = "PROCESS_TIMES_FAILED"
            break
        }

        # Check creation time not later than band start
        if ($creationTime -gt $bandStartFileTime) {
            $recordObj = [ordered]@{ type = "P36_RECORD"; batch = $BatchNumber; pid = $targetPid; status = "CREATION_TIME_AFTER_BAND_START"; creation = $creationTime; bandStart = $bandStartFileTime }
            Write-Output ($recordObj | ConvertTo-Json -Compress)
            $recordCount++
            $stopped = $true
            $stopReason = "CREATION_TIME_AFTER_BAND_START"
            break
        }

        # Query full process image name
        $sb = New-Object System.Text.StringBuilder(1024)
        $size = 1024
        $imageOk = [P36Interop]::QueryFullProcessImageNameW($hProcess, 0, $sb, [ref]$size)
        $imageLeaf = ""
        if ($imageOk) {
            $fullPath = $sb.ToString()
            $imageLeaf = [System.IO.Path]::GetFileName($fullPath)
        }

        # Compare image leaf (case-insensitive)
        if ($imageLeaf -ine $expectedImage) {
            $recordObj = [ordered]@{ type = "P36_RECORD"; batch = $BatchNumber; pid = $targetPid; status = "IMAGE_MISMATCH"; expected = $expectedImage; actual = $imageLeaf }
            Write-Output ($recordObj | ConvertTo-Json -Compress)
            $recordCount++
            $stopped = $true
            $stopReason = "IMAGE_MISMATCH"
            break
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
            $recordObj = [ordered]@{ type = "P36_RECORD"; batch = $BatchNumber; pid = $targetPid; status = "TOKEN_OPEN_FAILED"; error = $err; protection = $protValue; protectionOk = $protOk }
            Write-Output ($recordObj | ConvertTo-Json -Compress)
            $recordCount++
            $stopped = $true
            $stopReason = "TOKEN_OPEN_FAILED"
            break
        }

        try {
            $tuOk = $false
            $tgOk = $false
            $trOk = $false
            $tokenDataValid = $true

            # Query TokenUser (1) — all-or-nothing
            $tokenUserSid = $null
            $tuCapacity = 0
            $tuReturned = 0
            $tuFirstOk = [P36Interop]::GetTokenInformation($hToken, $TOKEN_USER, [IntPtr]::Zero, 0, [ref]$tuCapacity)
            if (-not $tuFirstOk -and $tuCapacity -le 0) {
                $tokenDataValid = $false
            } elseif ($tuCapacity -le 0) {
                $tokenDataValid = $false
            } else {
                $tuBuf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($tuCapacity)
                try {
                    $tuOk = [P36Interop]::GetTokenInformation($hToken, $TOKEN_USER, $tuBuf, $tuCapacity, [ref]$tuReturned)
                    if (-not $tuOk -or $tuReturned -le 0 -or $tuReturned -gt $tuCapacity) {
                        $tokenDataValid = $false
                    } else {
                        # Validate header: TOKEN_USER has one IntPtr at offset 0
                        if ($tuReturned -lt [IntPtr]::Size) {
                            $tokenDataValid = $false
                        } else {
                            $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($tuBuf, 0)
                            if (-not [P36Interop]::IsValidSidInBuffer($tuBuf, $tuReturned, $sidPtr)) {
                                $tokenDataValid = $false
                            } else {
                                $tokenUserSid = [P36Interop]::SidToString($sidPtr)
                                if ($null -eq $tokenUserSid) {
                                    $tokenDataValid = $false
                                }
                            }
                        }
                    }
                } finally {
                    [System.Runtime.InteropServices.Marshal]::FreeHGlobal($tuBuf)
                }
            }

            # Query TokenGroups (2) — all-or-nothing
            $tokenGroupSids = @()
            $tgCapacity = 0
            $tgReturned = 0
            $tgFirstOk = [P36Interop]::GetTokenInformation($hToken, $TOKEN_GROUPS, [IntPtr]::Zero, 0, [ref]$tgCapacity)
            if (-not $tgFirstOk -and $tgCapacity -le 0) {
                $tokenDataValid = $false
            } elseif ($tgCapacity -le 0) {
                $tokenDataValid = $false
            } else {
                $tgBuf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($tgCapacity)
                try {
                    $tgOk = [P36Interop]::GetTokenInformation($hToken, $TOKEN_GROUPS, $tgBuf, $tgCapacity, [ref]$tgReturned)
                    if (-not $tgOk -or $tgReturned -le 0 -or $tgReturned -gt $tgCapacity) {
                        $tokenDataValid = $false
                    } else {
                        # Validate header: GroupCount at offset 0
                        if ($tgReturned -lt 4) {
                            $tokenDataValid = $false
                        } else {
                            $groupCount = [System.Runtime.InteropServices.Marshal]::ReadInt32($tgBuf, 0)
                            if ($groupCount -lt 0 -or $groupCount -gt 10000) {
                                $tokenDataValid = $false
                            } else {
                                $offset = if ([IntPtr]::Size -eq 8) { 8 } else { 4 }
                                $stride = if ([IntPtr]::Size -eq 8) { 16 } else { 8 }
                                $expectedSize = $offset + $groupCount * $stride
                                if ($expectedSize -gt $tgReturned) {
                                    $tokenDataValid = $false
                                } else {
                                    for ($g = 0; $g -lt $groupCount; $g++) {
                                        $entryOff = $offset + $g * $stride
                                        # Validate full entry bounds
                                        if ($entryOff + $stride -gt $tgReturned) {
                                            $tokenDataValid = $false
                                            break
                                        }
                                        $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($tgBuf, $entryOff)
                                        $attrs = [System.Runtime.InteropServices.Marshal]::ReadInt32($tgBuf, $entryOff + [IntPtr]::Size)
                                        # Validate complete SID_AND_ATTRIBUTES entry
                                        if (-not [P36Interop]::IsValidSidInBuffer($tgBuf, $tgReturned, $sidPtr)) {
                                            $tokenDataValid = $false
                                            break
                                        }
                                        $sidStr = [P36Interop]::SidToString($sidPtr)
                                        if ($null -eq $sidStr) {
                                            $tokenDataValid = $false
                                            break
                                        }
                                        $tokenGroupSids += $sidStr
                                    }
                                }
                            }
                        }
                    }
                } finally {
                    [System.Runtime.InteropServices.Marshal]::FreeHGlobal($tgBuf)
                }
            }

            # Query TokenRestrictedSids (11) — all-or-nothing
            $restrictedSids = @()
            $trCapacity = 0
            $trReturned = 0
            $trFirstOk = [P36Interop]::GetTokenInformation($hToken, $TOKEN_RESTRICTED_SIDS, [IntPtr]::Zero, 0, [ref]$trCapacity)
            $trFirstErr = [System.Runtime.InteropServices.Marshal]::GetLastWin32Error()
            $trOk = $false
            if ($trCapacity -le 0) {
                # Zero or negative capacity: cannot validate structure, fail closed
                $tokenDataValid = $false
            } elseif ($trFirstOk) {
                # API returned TRUE with capacity > 0 — unusual but treat as sizing response
                $trBuf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($trCapacity)
                try {
                    $trOk = [P36Interop]::GetTokenInformation($hToken, $TOKEN_RESTRICTED_SIDS, $trBuf, $trCapacity, [ref]$trReturned)
                    if (-not $trOk -or $trReturned -le 0 -or $trReturned -gt $trCapacity) {
                        $tokenDataValid = $false
                    } elseif ($trReturned -lt 4) {
                        $tokenDataValid = $false
                    } else {
                        $rcount = [System.Runtime.InteropServices.Marshal]::ReadInt32($trBuf, 0)
                        if ($rcount -lt 0 -or $rcount -gt 10000) {
                            $tokenDataValid = $false
                        } else {
                            $roffset = if ([IntPtr]::Size -eq 8) { 8 } else { 4 }
                            $rstride = if ([IntPtr]::Size -eq 8) { 16 } else { 8 }
                            $expectedSize = $roffset + $rcount * $rstride
                            if ($expectedSize -gt $trReturned) {
                                $tokenDataValid = $false
                            } else {
                                for ($r = 0; $r -lt $rcount; $r++) {
                                    $rentryOff = $roffset + $r * $rstride
                                    if ($rentryOff + $rstride -gt $trReturned) {
                                        $tokenDataValid = $false
                                        break
                                    }
                                    $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($trBuf, $rentryOff)
                                    $attrs = [System.Runtime.InteropServices.Marshal]::ReadInt32($trBuf, $rentryOff + [IntPtr]::Size)
                                    if (-not [P36Interop]::IsValidSidInBuffer($trBuf, $trReturned, $sidPtr)) {
                                        $tokenDataValid = $false
                                        break
                                    }
                                    $sidStr = [P36Interop]::SidToString($sidPtr)
                                    if ($null -eq $sidStr) {
                                        $tokenDataValid = $false
                                        break
                                    }
                                    $restrictedSids += $sidStr
                                }
                            }
                        }
                    }
                } finally {
                    [System.Runtime.InteropServices.Marshal]::FreeHGlobal($trBuf)
                }
            } else {
                # Normal sizing response (first call returned FALSE): allocate and retrieve
                $trBuf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($trCapacity)
                try {
                    $trOk = [P36Interop]::GetTokenInformation($hToken, $TOKEN_RESTRICTED_SIDS, $trBuf, $trCapacity, [ref]$trReturned)
                    if (-not $trOk) {
                        $tokenDataValid = $false
                    } elseif ($trReturned -le 0 -or $trReturned -gt $trCapacity) {
                        $tokenDataValid = $false
                    } elseif ($trReturned -lt 4) {
                        $tokenDataValid = $false
                    } else {
                        $rcount = [System.Runtime.InteropServices.Marshal]::ReadInt32($trBuf, 0)
                        if ($rcount -lt 0 -or $rcount -gt 10000) {
                            $tokenDataValid = $false
                        } else {
                            $roffset = if ([IntPtr]::Size -eq 8) { 8 } else { 4 }
                            $rstride = if ([IntPtr]::Size -eq 8) { 16 } else { 8 }
                            $expectedSize = $roffset + $rcount * $rstride
                            if ($expectedSize -gt $trReturned) {
                                $tokenDataValid = $false
                            } else {
                                for ($r = 0; $r -lt $rcount; $r++) {
                                    $rentryOff = $roffset + $r * $rstride
                                    if ($rentryOff + $rstride -gt $trReturned) {
                                        $tokenDataValid = $false
                                        break
                                    }
                                    $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($trBuf, $rentryOff)
                                    $attrs = [System.Runtime.InteropServices.Marshal]::ReadInt32($trBuf, $rentryOff + [IntPtr]::Size)
                                    if (-not [P36Interop]::IsValidSidInBuffer($trBuf, $trReturned, $sidPtr)) {
                                        $tokenDataValid = $false
                                        break
                                    }
                                    $sidStr = [P36Interop]::SidToString($sidPtr)
                                    if ($null -eq $sidStr) {
                                        $tokenDataValid = $false
                                        break
                                    }
                                    $restrictedSids += $sidStr
                                }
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

            # Emit record. Live SID values are NOT emitted; only a non-sensitive
            # presence indicator and match/count integers are reported.
            $tokenUserIndicator = if ($null -ne $tokenUserSid -and $tokenUserSid -ne '') { 'present' } else { '' }

            if ($tokenDataValid -and $null -ne $tokenUserSid) {
                $recordObj = [ordered]@{
                    type = "P36_RECORD"
                    batch = $BatchNumber
                    pid = $targetPid
                    status = "COMPLETE"
                    image = $imageLeaf
                    protection = $protValue
                    protectionOk = $protOk
                    tokenUser = $tokenUserIndicator
                    tokenGroups = $tokenGroupSids.Count
                    tokenRestricted = $restrictedSids.Count
                    restrictedMatches = $restrictedMatchCount
                    codexMatches = $codexMatchCount
                    restrictedList = ''
                }
                Write-Output ($recordObj | ConvertTo-Json -Compress)
            } else {
                $recordObj = [ordered]@{
                    type = "P36_RECORD"
                    batch = $BatchNumber
                    pid = $targetPid
                    status = "INCOMPLETE_TOKEN_DATA"
                    image = $imageLeaf
                    protection = $protValue
                    protectionOk = $protOk
                    tokenUser = $tokenUserIndicator
                    tokenGroups = $tokenGroupSids.Count
                    tokenRestricted = $restrictedSids.Count
                    tuOk = $tuOk
                    tgOk = $tgOk
                    trOk = $trOk
                }
                Write-Output ($recordObj | ConvertTo-Json -Compress)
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
$summaryObj = [ordered]@{
    type = "P36_SUMMARY"
    batch = $BatchNumber
    records = $recordCount
    stopped = $stopped
    stopReason = $stopReason
}
Write-Output ($summaryObj | ConvertTo-Json -Compress)
$completionObj = [ordered]@{
    type = "P36_COMPLETION"
    batch = $BatchNumber
    status = "OK"
    records = $recordCount
    stopped = $stopped
}
Write-Output ($completionObj | ConvertTo-Json -Compress)

exit 0
