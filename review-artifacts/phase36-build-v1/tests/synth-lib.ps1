# tests/synth-lib.ps1 - Synthetic packaging and process helpers for Phase 3.6 tests.
# This file is test-only. It never calls real native interop or inspects host processes.
# All synthetic source transformations are exact-count checked and reported.

$ErrorActionPreference = 'Stop'

function Get-Sha256Hex {
    param([byte[]]$Bytes)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        return ([System.BitConverter]::ToString($sha.ComputeHash($Bytes))).Replace('-', '').ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
}

function Get-TextSha256Hex {
    param([string]$Text)
    return Get-Sha256Hex -Bytes ([System.Text.Encoding]::UTF8.GetBytes($Text))
}

function Read-Utf8Text {
    param([string]$Path)
    return [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
}

function Write-Utf8NoBom {
    param([string]$Path, [string]$Text)
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Text, $enc)
}

function Copy-FileBytes {
    param([string]$Source, [string]$Destination)
    [System.IO.File]::WriteAllBytes($Destination, [System.IO.File]::ReadAllBytes($Source))
}

function Replace-ExactCount {
    param(
        [string]$Text,
        [string]$Old,
        [string]$New,
        [int]$ExpectedCount,
        [string]$Label,
        $Transforms
    )
    if ([string]::IsNullOrEmpty($Old)) { throw "Transform '$Label' has empty search text" }
    $actual = 0
    $idx = 0
    while ($true) {
        $found = $Text.IndexOf($Old, $idx, [System.StringComparison]::Ordinal)
        if ($found -lt 0) { break }
        $actual++
        $idx = $found + $Old.Length
    }
    if ($actual -ne $ExpectedCount) {
        throw "Transform '$Label' expected $ExpectedCount occurrence(s), found $actual"
    }
    $result = $Text.Replace($Old, $New)
    if ($null -ne $Transforms) {
        [void]$Transforms.Add([ordered]@{ label = $Label; expected = $ExpectedCount; actual = $actual })
    }
    return $result
}

function Get-SubstringBetween {
    param([string]$Text, [string]$StartMarker, [string]$EndMarker, [string]$Label)
    $start = $Text.IndexOf($StartMarker, [System.StringComparison]::Ordinal)
    if ($start -lt 0) { throw "Marker '$StartMarker' not found for $Label" }
    $end = $Text.IndexOf($EndMarker, $start, [System.StringComparison]::Ordinal)
    if ($end -lt 0) { throw "End marker '$EndMarker' not found for $Label" }
    return $Text.Substring($start, $end - $start)
}

function New-SyntheticCapabilityInventory {
    param([string]$Path)
    $sids = New-Object System.Collections.Generic.List[string]
    for ($i = 0; $i -lt 141; $i++) {
        [void]$sids.Add("S-1-5-21-990000001-990000002-990000003-$((1001 + $i))")
    }
    $wsByCwd = [ordered]@{}
    for ($i = 0; $i -lt 10; $i++) {
        $wsByCwd["synthetic-cwd-$i"] = $sids[2 + $i]
    }
    $writable = [ordered]@{}
    for ($i = 0; $i -lt 129; $i++) {
        $writable["synthetic-root-$i"] = $sids[12 + $i]
    }
    $inventory = [ordered]@{
        workspace = $sids[0]
        readonly = $sids[1]
        workspace_by_cwd = $wsByCwd
        writable_root_by_path = $writable
    }
    $json = ConvertTo-Json -InputObject $inventory -Depth 8
    Write-Utf8NoBom -Path $Path -Text $json
    $rawBytes = [System.IO.File]::ReadAllBytes($Path)
    $rawHash = Get-Sha256Hex -Bytes $rawBytes

    $uniqueList = New-Object 'System.Collections.Generic.List[string]'
    foreach ($s in $sids) {
        if (-not $uniqueList.Contains($s)) { [void]$uniqueList.Add($s) }
    }
    $uniqueList.Sort([System.StringComparer]::Ordinal)
    $joined = ($uniqueList.ToArray() -join "`n")
    $sortedHash = Get-TextSha256Hex -Text $joined
    return [ordered]@{
        Path = $Path
        RawHash = $rawHash
        SortedHash = $sortedHash
        UniqueCount = $uniqueList.Count
        WorkspaceSid = $sids[0]
        ReadonlySid = $sids[1]
        SampleSid = $sids[0]
        AllSids = $sids.ToArray()
        SortedSids = $uniqueList.ToArray()
    }
}

function New-SyntheticManifest {
    param(
        [string]$Path,
        [array]$ProductionManifest,
        [array]$ExcludedPids
    )
    $dash = [string][char]0x2013
    $bands = @("0${dash}4999","5000${dash}9999","10000${dash}14999","15000${dash}19999","20000${dash}24999","25000${dash}29999")
    $counts = @(66,48,17,13,9,1)
    $mins = @(0,5000,10000,15000,20000,25000)
    $maxs = @(4999,9999,14999,19999,24999,29999)

    $used = New-Object 'System.Collections.Generic.HashSet[int]'
    foreach ($r in $ProductionManifest) { [void]$used.Add([int]$r.pid) }
    foreach ($e in $ExcludedPids) { [void]$used.Add([int]$e) }
    [void]$used.Add(0)

    $records = New-Object System.Collections.Generic.List[object]
    for ($b = 0; $b -lt $bands.Count; $b++) {
        $selected = 0
        for ($candidate = $maxs[$b]; $candidate -ge $mins[$b] -and $selected -lt $counts[$b]; $candidate--) {
            if ($used.Contains($candidate)) { continue }
            [void]$used.Add($candidate)
            $rec = [ordered]@{
                pid = [int]$candidate
                imageLeaf = 'synth-p36-target.exe'
                openErr = 5
                sourceComment = 'SYNTHETIC_PHASE36_TEST_ONLY'
                band = $bands[$b]
                bandStartUtc = '2026-12-21T00:00:00.0000000Z'
                bandStartFileTime = [long]133000000000000000
            }
            [void]$records.Add($rec)
            $selected++
        }
        if ($selected -ne $counts[$b]) { throw "Could not select $($counts[$b]) synthetic PIDs for band $($bands[$b])" }
    }

    $recordArray = $records.ToArray()
    $json = ConvertTo-Json -InputObject $recordArray -Depth 6
    Write-Utf8NoBom -Path $Path -Text $json

    $fieldOrder = @('pid','imageLeaf','openErr','sourceComment','band','bandStartUtc','bandStartFileTime')
    $canonicalLines = New-Object System.Collections.Generic.List[string]
    foreach ($r in ($recordArray | Sort-Object -Property pid)) {
        $obj = [ordered]@{}
        foreach ($k in $fieldOrder) { $obj[$k] = $r[$k] }
        [void]$canonicalLines.Add((ConvertTo-Json -InputObject $obj -Compress))
    }
    $canonical = ($canonicalLines.ToArray() -join "`n") + "`n"
    $canonicalHash = Get-TextSha256Hex -Text $canonical

    $batchRecords = @{}
    for ($b = 0; $b -lt $bands.Count; $b++) {
        $batchRecords[($b + 1)] = @($recordArray | Where-Object { $_.band -eq $bands[$b] })
    }

    return [ordered]@{
        Path = $Path
        Records = $recordArray
        RecordsSorted = @($recordArray | Sort-Object -Property pid)
        CanonicalHash = $canonicalHash
        RawHash = Get-Sha256Hex -Bytes ([System.IO.File]::ReadAllBytes($Path))
        BatchRecords = $batchRecords
        Bands = $bands
        BandCounts = $counts
    }
}

function Add-SyntheticMatchFailureHook {
    param(
        [string]$Text,
        $Transforms
    )
    $paramLine = '    param([string]$TokenUserSid, [array]$GroupEntries, [array]$RestrictedEntries, [string[]]$CapSids, [string[]]$CodexSids)'
    $count = 0
    $idx = 0
    while ($true) {
        $found = $Text.IndexOf($paramLine, $idx, [System.StringComparison]::Ordinal)
        if ($found -lt 0) { break }
        $count++
        $idx = $found + $paramLine.Length
    }
    if ($count -ne 1) { throw "Match failure hook expected 1 param marker, found $count" }
    $lineEnd = $Text.IndexOf("`n", $idx)
    if ($lineEnd -lt 0) { throw 'Could not find newline after match function param' }
    $nl = if ($lineEnd -gt 0 -and $Text[$lineEnd - 1] -eq "`r") { "`r`n" } else { "`n" }
    $hook = "    if ([Environment]::GetEnvironmentVariable('P36_SYNTH_MATCH_FAIL') -eq '1') { throw 'SYNTHETIC_MATCH_FAILURE' }"
    $insertAt = $lineEnd + 1
    if ($null -ne $Transforms) {
        [void]$Transforms.Add([ordered]@{ label = 'child match injection hook'; expected = 1; actual = 1 })
    }
    return $Text.Substring(0, $insertAt) + $hook + $nl + $Text.Substring($insertAt)
}

function New-SyntheticNewline {
    param([string]$Text)
    if ($Text.Contains("`r`n")) { return "`r`n" }
    return "`n"
}

function Set-SyntheticRuntimeProvider {
    param([string]$Text, [string]$Newline, $Transforms, [string]$Label)
    $startMarker = 'function Get-RuntimeQualificationInfo {'
    $endMarker = 'function Test-RuntimeQualification {'
    $start = $Text.IndexOf($startMarker, [System.StringComparison]::Ordinal)
    if ($start -lt 0) { throw "Runtime provider marker not found for $Label" }
    $end = $Text.IndexOf($endMarker, $start, [System.StringComparison]::Ordinal)
    if ($end -lt 0) { throw "Runtime end marker not found for $Label" }
    $oldBlock = $Text.Substring($start, $end - $start)
    $newBlock = 'function Get-RuntimeQualificationInfo {' + $Newline +
        '    return [P36Interop]::GetSyntheticRuntimeInfo()' + $Newline +
        '}' + $Newline + $Newline
    $occurrences = 0
    $idx = 0
    while ($true) {
        $found = $Text.IndexOf($oldBlock, $idx, [System.StringComparison]::Ordinal)
        if ($found -lt 0) { break }
        $occurrences++
        $idx = $found + $oldBlock.Length
    }
    if ($occurrences -ne 1) { throw "Runtime provider transform '$Label' expected 1 occurrence, found $occurrences" }
    $result = $Text.Replace($oldBlock, $newBlock)
    if ($null -ne $Transforms) {
        [void]$Transforms.Add([ordered]@{ label = $Label; expected = 1; actual = $occurrences })
    }
    return $result
}

function ConvertTo-P36PsSingleQuotedLiteral {
    param([string]$Value)
    return "'" + $Value.Replace("'", "''") + "'"
}

function Get-P36UtcTimestampText {
    param([DateTime]$Value)
    $utc = $Value.ToUniversalTime()
    return $utc.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture)
}

function New-P36SyntheticConfigFields {
    param(
        [string]$IdentityName,
        [string]$IdentitySid,
        [string[]]$CodexSids,
        [string]$InventoryPath,
        [string]$InventoryRawHash,
        [string]$InventorySortedHash,
        [string]$ManifestCanonicalHash,
        [DateTime]$NowUtc,
        [int]$IssuedOffsetSeconds = -60,
        [int]$ExpiresOffsetSeconds = 3600
    )
    $fields = [ordered]@{
        version = 1
        issuedAt = Get-P36UtcTimestampText -Value $NowUtc.AddSeconds($IssuedOffsetSeconds)
        expiresAt = Get-P36UtcTimestampText -Value $NowUtc.AddSeconds($ExpiresOffsetSeconds)
        expectedCallerIdentity = $IdentityName
        expectedUserSid = $IdentitySid
        expectedCapabilitySids = [string[]]$CodexSids
        capabilityInventoryPath = $InventoryPath
        expectedRawInventoryHash = $InventoryRawHash
        expectedSortedInventoryHash = $InventorySortedHash
        manifestCanonicalHash = $ManifestCanonicalHash
        expectedIntegritySid = 'S-1-16-12288'
        expectedAdminGroupSids = [string[]]@('S-1-5-32-544','S-1-5-114')
    }
    return $fields
}

function ConvertTo-P36SyntheticSignedConfig {
    param(
        $Fields,
        [System.Security.Cryptography.RSA]$SigningKey
    )
    $canonical = ConvertTo-P36CanonicalConfigJson -Config $Fields
    $canonicalBytes = Get-P36CanonicalUtf8Bytes -Text $canonical
    $sigBytes = $SigningKey.SignData($canonicalBytes, [System.Security.Cryptography.HashAlgorithmName]::SHA256, [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
    $sigB64 = [Convert]::ToBase64String($sigBytes)
    $json = $canonical.Substring(0, $canonical.Length - 1) + ',"signature":' + (ConvertTo-P36CanonicalJsonString -Value $sigB64) + '}'
    $bytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($json)
    return [ordered]@{
        CanonicalJson = $canonical
        CanonicalBytes = $canonicalBytes
        Signature = $sigB64
        Json = $json
        Bytes = $bytes
    }
}

function New-SyntheticComponentSet {
    param(
        [string]$ProductionBuildDir,
        [string]$TestsDir,
        [string]$RootDir,
        [string]$SyntheticInventoryPath,
        [string]$SyntheticInventoryRawHash,
        [string]$SyntheticInventorySortedHash,
        [string]$SyntheticManifestHash,
        [string]$IdentityName = 'SYNTH\p36user',
        [string]$IdentitySid = 'S-1-5-21-880000001-880000002-880000003-1001'
    )
    $componentDir = Join-Path $RootDir 'components'
    $traceDir = Join-Path $RootDir 'trace'
    $configPath = Join-Path $RootDir 'private-config.json'
    if (Test-Path -LiteralPath $componentDir) { Remove-Item -LiteralPath $componentDir -Recurse -Force }
    if (Test-Path -LiteralPath $traceDir) { Remove-Item -LiteralPath $traceDir -Recurse -Force }
    New-Item -ItemType Directory -Path $componentDir -Force | Out-Null
    New-Item -ItemType Directory -Path $traceDir -Force | Out-Null

    $transforms = New-Object 'System.Collections.Generic.List[object]'
    $synthCodex = @(
        'S-1-5-21-880000001-880000002-880000003-9101',
        'S-1-5-21-880000001-880000002-880000003-9102',
        'S-1-5-21-880000001-880000002-880000003-9103'
    )

    # Synthetic signing key. Private key is used only in-memory to sign the
    # synthetic configuration; only the public XML is transformed into the test
    # copy of the shared parser. Production trust anchor stays unconfigured.
    $rsa = New-Object System.Security.Cryptography.RSACryptoServiceProvider(2048)
    $rsa.PersistKeyInCsp = $false
    $publicXml = $rsa.ToXmlString($false)

    $nowUtc = [DateTime]::UtcNow
    $configFields = New-P36SyntheticConfigFields -IdentityName $IdentityName -IdentitySid $IdentitySid -CodexSids $synthCodex -InventoryPath $SyntheticInventoryPath -InventoryRawHash $SyntheticInventoryRawHash -InventorySortedHash $SyntheticInventorySortedHash -ManifestCanonicalHash $SyntheticManifestHash -NowUtc $nowUtc
    $signedConfig = ConvertTo-P36SyntheticSignedConfig -Fields $configFields -SigningKey $rsa
    [System.IO.File]::WriteAllBytes($configPath, [byte[]]$signedConfig.Bytes)
    $validationKey = New-P36RsaFromPublicKeyXml -Xml $publicXml
    try {
        $validatedConfig = Get-P36PrivateConfigFromBytes -Bytes ([System.IO.File]::ReadAllBytes($configPath)) -VerifyKey $validationKey -NowUtc ([DateTime]::UtcNow)
    } finally {
        $validationKey.Dispose()
    }
    if (-not $validatedConfig.Ok) { throw "Synthetic configuration did not validate: $($validatedConfig.Reason)" }

    # Shared capability parser copy: inject test-only public key and config path.
    $sharedText = Read-Utf8Text -Path (Join-Path $ProductionBuildDir 'shared-capability-parser.ps1')
    $sharedText = Replace-ExactCount -Text $sharedText -Old '$script:P36_PRODUCTION_PUBLIC_KEY_XML = $null' -New ('$script:P36_PRODUCTION_PUBLIC_KEY_XML = ' + (ConvertTo-P36PsSingleQuotedLiteral -Value $publicXml)) -ExpectedCount 1 -Label 'shared test trust anchor' -Transforms $transforms
    $sharedText = Replace-ExactCount -Text $sharedText -Old ('$script:P36_CONFIG_PATH = ''C:\ProgramData\SOCopilot\private-config.json''') -New ('$script:P36_CONFIG_PATH = ' + (ConvertTo-P36PsSingleQuotedLiteral -Value $configPath)) -ExpectedCount 1 -Label 'shared synthetic config path' -Transforms $transforms
    Write-Utf8NoBom -Path (Join-Path $componentDir 'shared-capability-parser.ps1') -Text $sharedText

    # Parent copy
    $parentText = Read-Utf8Text -Path (Join-Path $ProductionBuildDir 'parent-source.ps1')
    $nlParent = New-SyntheticNewline -Text $parentText
    $parentOldProviders = "function Get-Win32LastError { return [System.Runtime.InteropServices.Marshal]::GetLastWin32Error() }" + $nlParent +
        "function Get-CurrentProcessHandle { return [System.Diagnostics.Process]::GetCurrentProcess().Handle }" + $nlParent +
        "function Get-CurrentIdentity { return [System.Security.Principal.WindowsIdentity]::GetCurrent() }"
    $parentNewProviders = "function Get-Win32LastError { return [P36Interop]::GetSyntheticLastWin32Error() }" + $nlParent +
        "function Get-CurrentProcessHandle { return [P36Interop]::GetSyntheticCurrentProcessHandle() }" + $nlParent +
        "function Get-CurrentIdentity { return [P36Interop]::GetSyntheticCurrentIdentity() }"
    $parentText = Replace-ExactCount -Text $parentText -Old $parentOldProviders -New $parentNewProviders -ExpectedCount 1 -Label 'parent native providers' -Transforms $transforms
    $parentText = Set-SyntheticRuntimeProvider -Text $parentText -Newline $nlParent -Transforms $transforms -Label 'parent runtime qualification provider'
    $parentStartOld = "        `$proc = [System.Diagnostics.Process]::Start(`$psi)"
    $parentStartNew = "        `$synthSavedScenario = `$null" + $nlParent +
        "        if (`$env:P36_SYNTH_CHILD_SCENARIO) {" + $nlParent +
        "            `$synthSavedScenario = `$env:P36_SYNTH_SCENARIO" + $nlParent +
        "            `$env:P36_SYNTH_SCENARIO = `$env:P36_SYNTH_CHILD_SCENARIO" + $nlParent +
        "        }" + $nlParent +
        "        `$proc = [System.Diagnostics.Process]::Start(`$psi)" + $nlParent +
        "        `$synthChildPid = `$proc.Id" + $nlParent +
        "        if (`$env:P36_SYNTH_CHILD_SCENARIO) {" + $nlParent +
        "            `$env:P36_SYNTH_SCENARIO = `$synthSavedScenario" + $nlParent +
        "        }"
    $parentText = Replace-ExactCount -Text $parentText -Old $parentStartOld -New $parentStartNew -ExpectedCount 1 -Label 'parent child-scenario and trace pid hook' -Transforms $transforms
    $parentTraceOld = "    `$exitCode = `$proc.ExitCode"
    $parentTraceNew = "    `$exitCode = `$proc.ExitCode" + $nlParent +
        "    if (`$env:P36_SYNTH_TRACE_DIR) {" + $nlParent +
        "        `$traceDir = `$env:P36_SYNTH_TRACE_DIR" + $nlParent +
        "        `$traceObj = [ordered]@{ batch = `$batchNum; pid = `$synthChildPid; fileName = `$psExe; arguments = `$arguments; exitCode = `$exitCode; stdout = `$stdout; stderr = `$stderr }" + $nlParent +
        "        `$traceJson = ConvertTo-Json -InputObject `$traceObj -Compress -Depth 5" + $nlParent +
        "        [System.IO.File]::WriteAllText((Join-Path `$traceDir `"child-batch-`$batchNum.json`"), `$traceJson, (New-Object System.Text.UTF8Encoding(`$false)))" + $nlParent +
        "    }"
    $parentText = Replace-ExactCount -Text $parentText -Old $parentTraceOld -New $parentTraceNew -ExpectedCount 1 -Label 'parent trace invocation/exit' -Transforms $transforms
    Write-Utf8NoBom -Path (Join-Path $componentDir 'parent-source.ps1') -Text $parentText

    # Child copy
    $childText = Read-Utf8Text -Path (Join-Path $ProductionBuildDir 'child-source.ps1')
    $nlChild = New-SyntheticNewline -Text $childText
    $childOldProviders = "function Get-Win32LastError { return [System.Runtime.InteropServices.Marshal]::GetLastWin32Error() }" + $nlChild +
        "function Get-CurrentProcessHandle { return [System.Diagnostics.Process]::GetCurrentProcess().Handle }" + $nlChild +
        "function Get-CurrentIdentity { return [System.Security.Principal.WindowsIdentity]::GetCurrent() }"
    $childNewProviders = "function Get-Win32LastError { return [P36Interop]::GetSyntheticLastWin32Error() }" + $nlChild +
        "function Get-CurrentProcessHandle { return [P36Interop]::GetSyntheticCurrentProcessHandle() }" + $nlChild +
        "function Get-CurrentIdentity { return [P36Interop]::GetSyntheticCurrentIdentity() }"
    $childText = Replace-ExactCount -Text $childText -Old $childOldProviders -New $childNewProviders -ExpectedCount 1 -Label 'child native providers' -Transforms $transforms
    $childText = Set-SyntheticRuntimeProvider -Text $childText -Newline $nlChild -Transforms $transforms -Label 'child runtime qualification provider'
    $childText = Add-SyntheticMatchFailureHook -Text $childText -Transforms $transforms
    Write-Utf8NoBom -Path (Join-Path $componentDir 'child-source.ps1') -Text $childText

    # Remaining production package structure: real build.ps1 + fake interop + synthetic manifest
    Copy-FileBytes -Source (Join-Path $ProductionBuildDir 'build.ps1') -Destination (Join-Path $componentDir 'build.ps1')
    Copy-FileBytes -Source (Join-Path $TestsDir 'fake-interop.cs') -Destination (Join-Path $componentDir 'interop.cs')
    Copy-FileBytes -Source (Join-Path $RootDir 'manifest.json') -Destination (Join-Path $componentDir 'manifest.json')

    return [ordered]@{
        RootDir = $RootDir
        ComponentDir = $componentDir
        TraceDir = $traceDir
        LauncherPath = (Join-Path $componentDir 'launcher.ps1')
        InventoryPath = $SyntheticInventoryPath
        ConfigPath = $configPath
        ConfigBytes = [byte[]]$signedConfig.Bytes
        Config = $validatedConfig.Config
        SigningKey = $rsa
        PublicKeyXml = $publicXml
        IdentityName = $IdentityName
        IdentitySid = $IdentitySid
        Transforms = $transforms.ToArray()
        CodexSids = $synthCodex
    }
}

function New-FaultComponentSet {
    param(
        [string]$SyntheticComponentDir,
        [string]$RootDir,
        [string]$FaultChildSource
    )
    $faultDir = Join-Path $RootDir 'fault-components'
    if (Test-Path -LiteralPath $faultDir) { Remove-Item -LiteralPath $faultDir -Recurse -Force }
    New-Item -ItemType Directory -Path $faultDir -Force | Out-Null
    foreach ($name in @('build.ps1','interop.cs','shared-capability-parser.ps1','manifest.json','parent-source.ps1')) {
        Copy-FileBytes -Source (Join-Path $SyntheticComponentDir $name) -Destination (Join-Path $faultDir $name)
    }
    Write-Utf8NoBom -Path (Join-Path $faultDir 'child-source.ps1') -Text $FaultChildSource
    return [ordered]@{
        ComponentDir = $faultDir
        LauncherPath = (Join-Path $faultDir 'launcher.ps1')
    }
}

function Invoke-BuildScript {
    param([string]$PowerShellExe, [string]$ComponentDir, [string]$OutputFile = 'launcher.ps1')
    $buildScript = Join-Path $ComponentDir 'build.ps1'
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $PowerShellExe
    $psi.Arguments = "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$buildScript`" -OutputFile `"$OutputFile`""
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.RedirectStandardInput = $true
    $psi.CreateNoWindow = $true
    $psi.WorkingDirectory = $ComponentDir
    $proc = [System.Diagnostics.Process]::Start($psi)
    try { $proc.StandardInput.Close() } catch { }
    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
    $stderrTask = $proc.StandardError.ReadToEndAsync()
    $finished = $proc.WaitForExit(60000)
    if (-not $finished) {
        try { $proc.Kill() } catch { }
        [void]$proc.WaitForExit(5000)
    }
    $exitCode = if ($finished) { $proc.ExitCode } else { -1 }
    $outText = ''
    $errText = ''
    if ($stdoutTask.Wait(5000) -and $stdoutTask.Status -eq [System.Threading.Tasks.TaskStatus]::RanToCompletion) { $outText = [string]$stdoutTask.Result }
    if ($stderrTask.Wait(5000) -and $stderrTask.Status -eq [System.Threading.Tasks.TaskStatus]::RanToCompletion) { $errText = [string]$stderrTask.Result }
    return [ordered]@{ ExitCode = $exitCode; StdOut = $outText; StdErr = $errText; Completed = $finished; StreamsCompleted = ($stdoutTask.Status -eq [System.Threading.Tasks.TaskStatus]::RanToCompletion -and $stderrTask.Status -eq [System.Threading.Tasks.TaskStatus]::RanToCompletion) }
}

function Invoke-CapturedProcess {
    param(
        [string]$PowerShellExe,
        [string]$Arguments,
        [int]$TimeoutSeconds = 60,
        [string]$WorkingDirectory = ''
    )
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $PowerShellExe
    $psi.Arguments = $Arguments
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.RedirectStandardInput = $true
    $psi.CreateNoWindow = $true
    if ($WorkingDirectory) { $psi.WorkingDirectory = $WorkingDirectory }
    $proc = [System.Diagnostics.Process]::Start($psi)
    $pidValue = $proc.Id
    $proc.StandardInput.Close()
    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
    $stderrTask = $proc.StandardError.ReadToEndAsync()
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $exited = $false
    while ($sw.Elapsed.TotalSeconds -lt $TimeoutSeconds) {
        if ($proc.HasExited) { $exited = $true; break }
        Start-Sleep -Milliseconds 50
    }
    $timedOut = $false
    $killRequested = $false
    $exitedAfterKill = $false
    $terminationFailed = $false
    $streamsOk = $true
    if (-not $exited) {
        $timedOut = $true
        try { $proc.Kill(); $killRequested = $true } catch { $killRequested = $false }
        if ($killRequested) {
            $exitedAfterKill = $proc.WaitForExit(5000)
            if (-not $exitedAfterKill) { try { $exitedAfterKill = $proc.HasExited } catch { $exitedAfterKill = $false } }
        }
        if (-not $exitedAfterKill) { $terminationFailed = $true }
    } else {
        [void]$proc.WaitForExit(5000)
    }
    $outText = ''
    $errText = ''
    if ($stdoutTask.Wait(2000) -and $stdoutTask.Status -eq [System.Threading.Tasks.TaskStatus]::RanToCompletion) { $outText = [string]$stdoutTask.Result } else { $streamsOk = $false }
    if ($stderrTask.Wait(2000) -and $stderrTask.Status -eq [System.Threading.Tasks.TaskStatus]::RanToCompletion) { $errText = [string]$stderrTask.Result } else { $streamsOk = $false }
    $exitCode = -1
    if ($exited) {
        try { [void]$proc.WaitForExit(2000); $exitCode = $proc.ExitCode } catch { $exitCode = -1 }
    }
    return [ordered]@{
        Pid = $pidValue
        ExitCode = $exitCode
        StdOut = $outText
        StdErr = $errText
        TimedOut = $timedOut
        KillRequested = $killRequested
        ExitedAfterKill = $exitedAfterKill
        TerminationFailed = $terminationFailed
        StreamsOk = $streamsOk
    }
}

function Get-JsonLinesParsed {
    param([string]$Text)
    $lines = New-Object System.Collections.Generic.List[string]
    $trimmedEnd = if ($Text.EndsWith("`r`n")) { $Text.Substring(0, $Text.Length - 2) } elseif ($Text.EndsWith("`n")) { $Text.Substring(0, $Text.Length - 1) } else { $Text }
    if ($trimmedEnd.Length -eq 0) { return @() }
    foreach ($line in ($trimmedEnd -split "`r?`n")) {
        if ($line.Trim().Length -gt 0) { [void]$lines.Add($line) }
    }
    $objs = New-Object System.Collections.Generic.List[object]
    foreach ($line in $lines) {
        [void]$objs.Add(($line | ConvertFrom-Json))
    }
    return $objs.ToArray()
}

function Get-ParentValidationFunctionsText {
    param([string]$ParentPath)
    $text = Read-Utf8Text -Path $ParentPath
    $parserPart = Get-SubstringBetween -Text $text -StartMarker '# ---- Strict JSON parser (embedded) ----' -EndMarker '# ---- Constants ----' -Label 'parent parser section'
    $validationPart = Get-SubstringBetween -Text $text -StartMarker '# ---- Strict protocol validation helpers ----' -EndMarker '# ---- Main parent flow ----' -Label 'parent validation section'
    return $parserPart + "`n" + $validationPart
}

function Get-ChildFunctionText {
    param([string]$ChildPath)
    $text = Read-Utf8Text -Path $ChildPath
    return Get-SubstringBetween -Text $text -StartMarker '# ---- Native runtime provider helpers' -EndMarker '# ---- Load shared capability parser (authenticated package component) ----' -Label 'child helper section'
}

function Get-PackageContainerInfo {
    param([string]$LauncherPath)
    $launcherText = Read-Utf8Text -Path $LauncherPath
    $mHash = [regex]::Match($launcherText, '\$expectedHash = "([0-9a-f]{64})"')
    $mPayload = [regex]::Match($launcherText, '\$payloadBase64 = "([^"]*)"')
    if (-not $mHash.Success -or -not $mPayload.Success) { throw 'Could not parse launcher embedded hash/payload' }
    $compressed = [System.Convert]::FromBase64String($mPayload.Groups[1].Value)
    $ms = New-Object System.IO.MemoryStream(,$compressed)
    $gz = New-Object System.IO.Compression.GZipStream($ms, [System.IO.Compression.CompressionMode]::Decompress)
    $outMs = New-Object System.IO.MemoryStream
    $gz.CopyTo($outMs)
    $gz.Close()
    $ms.Close()
    $packageBytes = $outMs.ToArray()
    $outMs.Close()
    $computed = Get-Sha256Hex -Bytes $packageBytes
    return [ordered]@{
        LauncherText = $launcherText
        ExpectedHash = $mHash.Groups[1].Value
        PayloadBase64 = $mPayload.Groups[1].Value
        CompressedBytes = $compressed
        PackageBytes = $packageBytes
        ComputedHash = $computed
    }
}

function Read-P36PackageComponents {
    param([byte[]]$Bytes)
    $ms = New-Object System.IO.MemoryStream(,$Bytes)
    $br = New-Object System.IO.BinaryReader($ms, [System.Text.Encoding]::UTF8)
    try {
        $magic = [System.Text.Encoding]::ASCII.GetString($br.ReadBytes(7))
        $version = $br.ReadByte()
        $count = [int]$br.ReadUInt32()
        $names = New-Object 'System.Collections.Generic.List[string]'
        $data = [ordered]@{}
        for ($i = 0; $i -lt $count; $i++) {
            $nameLen = [int]$br.ReadUInt32()
            if ($nameLen -le 0 -or $nameLen -gt 256) { throw "Invalid component name length $nameLen" }
            $name = [System.Text.Encoding]::UTF8.GetString($br.ReadBytes($nameLen))
            $dataLen = [int]$br.ReadUInt32()
            if ($dataLen -lt 0) { throw "Invalid component data length $dataLen" }
            $comp = $br.ReadBytes($dataLen)
            if ($comp.Length -ne $dataLen) { throw "Truncated component data for $name" }
            if ($data.Contains($name)) { throw "Duplicate component $name" }
            [void]$names.Add($name)
            $data[$name] = $comp
        }
        if ($ms.Position -ne $ms.Length) { throw 'Trailing bytes in P36PKG1 package' }
        return [ordered]@{
            Magic = $magic
            Version = $version
            Count = $count
            Names = $names.ToArray()
            Components = $data
        }
    } finally {
        $br.Close()
        $ms.Close()
    }
}

function New-P36PackageBytes {
    param($Components)
    $ms = New-Object System.IO.MemoryStream
    $bw = New-Object System.IO.BinaryWriter($ms, [System.Text.Encoding]::UTF8)
    try {
        $bw.Write([System.Text.Encoding]::ASCII.GetBytes('P36PKG1'))
        $bw.Write([byte]1)
        $bw.Write([uint32]$Components.Count)
        foreach ($name in @($Components.Keys)) {
            $nameBytes = [System.Text.Encoding]::UTF8.GetBytes([string]$name)
            $dataBytes = [byte[]]$Components[$name]
            $bw.Write([uint32]$nameBytes.Length)
            $bw.Write($nameBytes)
            $bw.Write([uint32]$dataBytes.Length)
            $bw.Write($dataBytes)
        }
        $bw.Flush()
        $bytes = $ms.ToArray()
    } finally {
        $bw.Close()
        $ms.Close()
    }
    return ,$bytes
}

function Compress-P36PackageBase64 {
    param([byte[]]$PackageBytes)
    $ms = New-Object System.IO.MemoryStream
    $gz = New-Object System.IO.Compression.GZipStream($ms, [System.IO.Compression.CompressionMode]::Compress)
    $gz.Write($PackageBytes, 0, $PackageBytes.Length)
    $gz.Close()
    $compressed = $ms.ToArray()
    $ms.Close()
    return [System.Convert]::ToBase64String($compressed)
}

function New-P36LauncherTextFromPackage {
    param(
        [string]$TemplateLauncherPath,
        [byte[]]$PackageBytes,
        [string]$ExpectedHashOverride = ''
    )
    $template = Read-Utf8Text -Path $TemplateLauncherPath
    $info = Get-PackageContainerInfo -LauncherPath $TemplateLauncherPath
    $b64 = Compress-P36PackageBase64 -PackageBytes $PackageBytes
    $hash = if ($ExpectedHashOverride) { $ExpectedHashOverride } else { Get-Sha256Hex -Bytes $PackageBytes }
    $launcher = Replace-ExactCount -Text $template -Old $info.PayloadBase64 -New $b64 -ExpectedCount 1 -Label 'launcher payload replacement' -Transforms $null
    $launcher = Replace-ExactCount -Text $launcher -Old $info.ExpectedHash -New $hash -ExpectedCount 1 -Label 'launcher hash replacement' -Transforms $null
    return $launcher
}

function Get-ParentRuntimeHelperText {
    param([string]$ParentPath)
    $text = Read-Utf8Text -Path $ParentPath
    return Get-SubstringBetween -Text $text -StartMarker '# ---- Native runtime provider helpers' -EndMarker '# ---- Strict protocol validation helpers ----' -Label 'parent runtime helper section'
}

function Get-ParentStderrProcessText {
    param([string]$ParentPath)
    $text = Read-Utf8Text -Path $ParentPath
    return Get-SubstringBetween -Text $text -StartMarker '# ---- Strict stderr classification ----' -EndMarker '# ---- Main parent flow ----' -Label 'parent stderr/process helper section'
}

function Get-EmbeddedParserText {
    param([string]$Path, [string]$StartMarker, [string]$EndMarker)
    $text = Read-Utf8Text -Path $Path
    return Get-SubstringBetween -Text $text -StartMarker $StartMarker -EndMarker $EndMarker -Label "embedded parser in $Path"
}

function Get-ChildRuntimeHelperText {
    param([string]$ChildPath)
    $text = Read-Utf8Text -Path $ChildPath
    return Get-SubstringBetween -Text $text -StartMarker '# ---- Native runtime provider helpers' -EndMarker '# ---- Load shared capability parser (authenticated package component) ----' -Label 'child runtime helper section'
}

function Get-ParentPreflightFunctionsText {
    param([string]$ParentPath)
    $text = Read-Utf8Text -Path $ParentPath
    return Get-SubstringBetween -Text $text -StartMarker '# ---- Native runtime provider helpers' -EndMarker '# ---- Strict protocol validation helpers ----' -Label 'parent preflight/token helper section'
}

function Get-ChildPreflightFunctionsText {
    param([string]$ChildPath)
    return Get-ChildFunctionText -ChildPath $ChildPath
}
