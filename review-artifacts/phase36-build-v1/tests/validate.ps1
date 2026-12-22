# tests/validate.ps1 - Safe validation harness for Phase 3.6
# Runs only source parsing, compilation, synthetic data, and harmless child processes.
# NEVER inspects real target PIDs.
# Target runtime: Windows PowerShell 5.1 Desktop x64, .NET Framework.

$ErrorActionPreference = 'Stop'
$buildDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Definition)
$testsDir = Join-Path $buildDir 'tests'
$validatePath = Join-Path $testsDir 'validate.ps1'

$script:Passed = 0
$script:Failed = 0

function Write-TestResult {
    param([string]$Name, [bool]$Ok, [string]$Detail = "")
    if ($Ok) {
        $script:Passed++
        Write-Output "PASS: $Name"
    } else {
        $script:Failed++
        Write-Output "FAIL: $Name -- $Detail"
    }
}

Write-Output "=== Phase 3.6 Safe Validation Harness ==="
Write-Output "Build dir: review-artifacts/phase36-build-v1"
Write-Output "Branch: review/phase36-build-v1-fix"
Write-Output "Base commit: 32e55a2b34341fd59f199f0b929fd6c094e0f808"
Write-Output ""

# Discover Windows PowerShell 5.1 - get runtime info
# When running under Windows PowerShell 5.1 directly:
$psExe = Join-Path $PSHOME 'powershell.exe'
if (-not (Test-Path -LiteralPath $psExe)) {
    Write-Output "FATAL: Cannot find Windows PowerShell 5.1 executable at $psExe"
    exit 1
}

# A: Get version info from $PSVersionTable
$psv = $PSVersionTable
$psMajor = $psv.PSVersion.Major
$psEd = $psv.PSEdition  # This is 'Desktop' for PS 5.1
$ps64 = [Environment]::Is64BitProcess
$netDir = [Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
$netOk = $netDir -match 'Framework'

Write-Output "Runtime: PS $psMajor, $psEd, x64=$ps64, .NET=$netDir"
Write-TestResult "Windows PowerShell major version 5" ($psMajor -eq 5) "Major=$psMajor"
Write-TestResult "Windows PowerShell edition Desktop" ($psEd -eq 'Desktop') "Edition=$psEd"
Write-TestResult "Windows PowerShell x64 process" $ps64 "Is64=$ps64"
Write-TestResult "Windows PowerShell .NET Framework" $netOk ".NET=$netDir"

# ---- Test Group A: Static parsing and compilation ----
Write-Output ""
Write-Output "--- Group A: Static parsing and compilation ---"

$parentPath = Join-Path $buildDir 'parent-source.ps1'
$childPath = Join-Path $buildDir 'child-source.ps1'
$sharedPath = Join-Path $buildDir 'shared-capability-parser.ps1'
$interopPath = Join-Path $buildDir 'interop.cs'
$launcherPath = Join-Path $buildDir 'launcher.ps1'
$manifestPath = Join-Path $buildDir 'manifest.json'

# A1: Parse parent
$parseOut1 = & $psExe -NoProfile -Command "`$t=`$null;`$e=`$null;[System.Management.Automation.Language.Parser]::ParseFile('$parentPath',[ref]`$t,[ref]`$e)|Out-Null;Write-Output `$e.Count" 2>&1
$peCount = [int]($parseOut1 | Select-Object -Last 1)
Write-TestResult "Parent source parses (PS 5.1)" ($peCount -eq 0) "Errors: $peCount"

# A2: Parse child
$parseOut2 = & $psExe -NoProfile -Command "`$t=`$null;`$e=`$null;[System.Management.Automation.Language.Parser]::ParseFile('$childPath',[ref]`$t,[ref]`$e)|Out-Null;Write-Output `$e.Count" 2>&1
$ceCount = [int]($parseOut2 | Select-Object -Last 1)
Write-TestResult "Child source parses (PS 5.1)" ($ceCount -eq 0) "Errors: $ceCount"

# A3: Parse shared
$parseOut3 = & $psExe -NoProfile -Command "`$t=`$null;`$e=`$null;[System.Management.Automation.Language.Parser]::ParseFile('$sharedPath',[ref]`$t,[ref]`$e)|Out-Null;Write-Output `$e.Count" 2>&1
$seCount = [int]($parseOut3 | Select-Object -Last 1)
Write-TestResult "Shared parser parses (PS 5.1)" ($seCount -eq 0) "Errors: $seCount"

# A4: Compile interop.cs
$compileOut = & $psExe -NoProfile -Command "try { Add-Type -TypeDefinition (Get-Content '$interopPath' -Raw) -Language CSharp -ErrorAction Stop; Write-Output 'OK' } catch { Write-Output 'FAIL' }" 2>&1
$compileOk = ($compileOut -join "") -eq 'OK'
Write-TestResult "interop.cs compiles (C#)" $compileOk "Result: $compileOut"

# A5: Parse validate.ps1 itself
$parseOut5 = & $psExe -NoProfile -Command "`$t=`$null;`$e=`$null;[System.Management.Automation.Language.Parser]::ParseFile('$validatePath',[ref]`$t,[ref]`$e)|Out-Null;Write-Output `$e.Count" 2>&1
$veCount = [int]($parseOut5 | Select-Object -Last 1)
Write-TestResult "validate.ps1 parses (PS 5.1)" ($veCount -eq 0) "Errors: $veCount"

# A6: Compile fake interop used only by synthetic tests
$fakeInteropPath = Join-Path $testsDir 'fake-interop.cs'
$fakeCompileOut = & $psExe -NoProfile -Command "try { Add-Type -TypeDefinition (Get-Content '$fakeInteropPath' -Raw) -Language CSharp -ErrorAction Stop; Write-Output 'OK' } catch { Write-Output 'FAIL' }" 2>&1
$fakeCompileOk = ($fakeCompileOut -join "") -eq 'OK'
Write-TestResult "tests/fake-interop.cs compiles (C#)" $fakeCompileOk "Result: $fakeCompileOut"

# ---- Test Group B setup: load the production shared parser ----
# Group B hardening tests run later via tests/trust-hardening-suite.ps1.
# No production trust anchor is configured; only synthetic in-memory keys are
# used by the test-only validation seam.
. $sharedPath


# ---- Test Group G: Package integrity ----
Write-Output ""
Write-Output "--- Group G: Package integrity ---"

# G1: Build succeeds
$buildOut = & $psExe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $buildDir 'build.ps1') 2>&1
$buildOk = ($buildOut -join "`n") -match 'Build complete'
Write-TestResult "Build succeeds" $buildOk "Result: $($buildOut -join ' ')"

# G2: Launcher parses
$lp = & $psExe -NoProfile -Command "`$t=`$null;`$e=`$null;[System.Management.Automation.Language.Parser]::ParseFile('$launcherPath',[ref]`$t,[ref]`$e)|Out-Null;Write-Output `$e.Count" 2>&1
$launcherErrors = [int]($lp | Select-Object -Last 1)
Write-TestResult "Launcher parses (PS 5.1)" ($launcherErrors -eq 0) "Errors: $launcherErrors"


# G4: Manifest digest
$md = & $psExe -NoProfile -Command "`$m = Get-Content '$manifestPath' -Raw -Encoding UTF8 | ConvertFrom-Json; `$fo = @('pid','imageLeaf','openErr','sourceComment','band','bandStartUtc','bandStartFileTime'); `$l = @(); foreach(`$r in (`$m | Sort-Object pid)){ `$o=[ordered]@{}; foreach(`$k in `$fo){ `$o[`$k]=`$r.`$k }; `$l += (ConvertTo-Json `$o -Compress) }; `$can = (`$l -join [char]10) + [char]10; `$b = [System.Text.Encoding]::UTF8.GetBytes(`$can); `$s = [System.Security.Cryptography.SHA256]::Create(); `$h = [System.BitConverter]::ToString(`$s.ComputeHash(`$b)).Replace('-','').ToLower(); Write-Output `$h" 2>&1
$manifestHash = ($md | Select-Object -Last 1).Trim()
$expectedHash = "94a67641ad0ccbc6a6e10557e0cd3aa338897ffccf399fc83c9bb5e00905fc17"
Write-TestResult "Manifest digest matches" ($manifestHash -eq $expectedHash) "Got: $manifestHash"

# G5: Manifest has 154 records
$mc = & $psExe -NoProfile -Command "`$m = Get-Content '$manifestPath' -Raw -Encoding UTF8 | ConvertFrom-Json; Write-Output `$m.Count" 2>&1
$mcVal = [int]($mc | Select-Object -Last 1)
Write-TestResult "Manifest has 154 records" ($mcVal -eq 154) "Count: $mcVal"

# ---- Test Group H: Packaged synthetic integration (safe, no native calls) ----
Write-Output ""
Write-Output "--- Group H: Packaged synthetic integration ---"

# H1: Build a synthetic P36PKG1 package with a fake interop (no P/Invoke),
# synthetic shared parser, manifest, parent and child. Reuse the real launcher
# decode + integrity + dispatch code by substituting only payload and hash.
$synthWork = Join-Path $testsDir 'synth-work'
if (Test-Path -LiteralPath $synthWork) { Remove-Item -LiteralPath $synthWork -Recurse -Force }
New-Item -ItemType Directory -Path $synthWork | Out-Null

$fakeInterop = @'
public static class P36Interop {
    public static int Ping() { return 42; }
    public static int OpenProcess(int a, bool b, int c) { return 7; }
    public static bool CloseHandle(System.IntPtr h) { return true; }
    public static string GetCapabilityInventory() { return "synthetic"; }
}
'@
$fakeShared = 'function Get-FakeShared { return "shared-ok" }'
$fakeManifest = '{"synthetic":true,"count":0}'
$fakeParent = @'
param($LauncherPath,$PackageManifestJson,$PackageSharedParserSource)
. ([scriptblock]::Create("function Get-FakeShared { return 'shared-ok' }"))
$shared = Get-FakeShared
Write-Output ("SYNTH_PARENT_OK:" + ([P36Interop]::Ping()) + ":" + $shared)
exit 0
'@
$fakeChild = @'
param($BatchNumber,$LauncherPath,$PackageManifestJson,$PackageSharedParserSource)
Write-Output ("SYNTH_CHILD_OK:" + $BatchNumber)
exit 0
'@

$comp = [ordered]@{
  'interop.cs' = $fakeInterop
  'shared-capability-parser.ps1' = $fakeShared
  'manifest.json' = $fakeManifest
  'parent-source.ps1' = $fakeParent
  'child-source.ps1' = $fakeChild
}

$msPkg = New-Object System.IO.MemoryStream
$bw = New-Object System.IO.BinaryWriter($msPkg)
$bw.Write([System.Text.Encoding]::ASCII.GetBytes('P36PKG1'))
$bw.Write([byte]1)
$bw.Write([uint32]$comp.Count)
foreach ($name in $comp.Keys) {
  $nb = [System.Text.Encoding]::UTF8.GetBytes($name)
  $db = [System.Text.Encoding]::UTF8.GetBytes($comp[$name])
  $bw.Write([uint32]$nb.Length); $bw.Write($nb)
  $bw.Write([uint32]$db.Length); $bw.Write($db)
}
$bw.Flush()
$pkgBytes = $msPkg.ToArray()
$bw.Close()

$sha = [System.Security.Cryptography.SHA256]::Create()
$pkgHash = ([System.BitConverter]::ToString($sha.ComputeHash($pkgBytes))).Replace('-','').ToLower()

$msGz = New-Object System.IO.MemoryStream
$gz = New-Object System.IO.Compression.GZipStream($msGz, [System.IO.Compression.CompressionMode]::Compress)
$gz.Write($pkgBytes, 0, $pkgBytes.Length); $gz.Close()
$payloadB64 = [System.Convert]::ToBase64String($msGz.ToArray())

$launcherText = Get-Content -LiteralPath $launcherPath -Raw
$mHash = [regex]::Match($launcherText, '\$expectedHash = "([0-9a-f]+)"')
$mPayload = [regex]::Match($launcherText, '\$payloadBase64 = "([^"]*)"')
$oldHash = $mHash.Groups[1].Value
$oldPayload = $mPayload.Groups[1].Value
$synthLauncher = $launcherText.Replace('$expectedHash = "' + $oldHash + '"', '$expectedHash = "' + $pkgHash + '"')
$synthLauncher = $synthLauncher.Replace('$payloadBase64 = "' + $oldPayload + '"', '$payloadBase64 = "' + $payloadB64 + '"')
$synthLauncherPath = Join-Path $synthWork 'synth-launcher.ps1'
Set-Content -LiteralPath $synthLauncherPath -Value $synthLauncher -Encoding UTF8

$noDllImport = -not (($fakeInterop -match 'DllImport') -or ($fakeInterop -match '\bextern\b'))
Write-TestResult "Synthetic interop has no P/Invoke" $noDllImport

# H2: Run the synthetic package in Parent mode. This exercises the real launcher
# decode, digest check, component parse, Add-Type of the fake interop and dispatch.
$spOut = @()
try { $spOut = & $psExe -NoProfile -ExecutionPolicy Bypass -File $synthLauncherPath -Mode Parent 2>&1 } catch { $spOut = @($_.Exception.Message) }
$spJoin = ($spOut -join "`n")
$spOk = ($spJoin -match 'SYNTH_PARENT_OK:42:shared-ok')
Write-TestResult "Synthetic package Parent dispatch" $spOk "Output: $spJoin"

# H3: Run the synthetic package in Child mode.
$scOut = @()
try { $scOut = & $psExe -NoProfile -ExecutionPolicy Bypass -File $synthLauncherPath -Mode Child -BatchNumber 3 2>&1 } catch { $scOut = @($_.Exception.Message) }
$scJoin = ($scOut -join "`n")
$scOk = ($scJoin -match 'SYNTH_CHILD_OK:3')
Write-TestResult "Synthetic package Child dispatch" $scOk "Output: $scJoin"

# H4: A corrupted synthetic package must be rejected before dispatch.
$badLauncher = $launcherText.Replace('$expectedHash = "' + $oldHash + '"', '$expectedHash = "' + ('0' * 64) + '"')
$badLauncher = $badLauncher.Replace('$payloadBase64 = "' + $oldPayload + '"', '$payloadBase64 = "' + $payloadB64 + '"')
$badLauncherPath = Join-Path $synthWork 'bad-launcher.ps1'
Set-Content -LiteralPath $badLauncherPath -Value $badLauncher -Encoding UTF8
$badOut = @()
$savedEAP = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try { $badOut = & $psExe -NoProfile -ExecutionPolicy Bypass -File $badLauncherPath -Mode Parent 2>&1 } catch { $badOut = @($_.Exception.Message) }
$ErrorActionPreference = $savedEAP
$badJoin = ($badOut -join "`n")
$badRejected = ($badJoin -match 'INTEGRITY FAILURE') -and -not ($badJoin -match 'SYNTH_PARENT_OK')
Write-TestResult "Corrupted synthetic package rejected" $badRejected "Output: $badJoin"

Remove-Item -LiteralPath $synthWork -Recurse -Force -ErrorAction SilentlyContinue

# H5: Build reproducibility - two builds produce identical launcher hash.
& $psExe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $buildDir 'build.ps1') | Out-Null
$hash1 = (Get-Content $launcherPath | Select-String 'expectedHash = ').Line
& $psExe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $buildDir 'build.ps1') | Out-Null
$hash2 = (Get-Content $launcherPath | Select-String 'expectedHash = ').Line
Write-TestResult "Build reproducible (hash)" ($hash1 -eq $hash2) "Hash1=$hash1 Hash2=$hash2"


# ---- Groups C-F: strict protocol, token parsing, synthetic preflight ----
Write-Output ""
Write-Output "--- Group C: Protocol schema validation ---"

. (Join-Path $testsDir 'synth-lib.ps1')
. (Join-Path $testsDir 'protocol-suite.ps1')
. (Join-Path $testsDir 'token-preflight-suite.ps1')
. (Join-Path $testsDir 'integration-suite.ps1')
. (Join-Path $testsDir 'trust-hardening-suite.ps1')

$newWork = Join-Path ([System.IO.Path]::GetTempPath()) ('p36-phase36-work-' + $PID)
if (Test-Path -LiteralPath $newWork) { Remove-Item -LiteralPath $newWork -Recurse -Force }
New-Item -ItemType Directory -Path $newWork -Force | Out-Null

Write-Output ""
Write-Output "--- Group B: Configuration trust hardening ---"
Invoke-GroupBTrustTests -BuildDir $buildDir -TestsDir $testsDir -WorkDir (Join-Path $newWork 'trust')

$prodManifest = ConvertFrom-Json -InputObject (Read-Utf8Text -Path $manifestPath)
$excludedPids = @(4,1128,1312,1364,1388,4716,4900,5644,7996,8976,14752,14848)
$synthManifest = New-SyntheticManifest -Path (Join-Path $newWork 'manifest.json') -ProductionManifest $prodManifest -ExcludedPids $excludedPids
$synthInv = New-SyntheticCapabilityInventory -Path (Join-Path $newWork 'cap_sid.json')
Write-Output ("Synthetic manifest: records=154 canonical=" + $synthManifest.CanonicalHash + " raw=" + $synthManifest.RawHash)
Write-Output ("Synthetic inventory: unique=" + $synthInv.UniqueCount + " raw=" + $synthInv.RawHash + " sorted=" + $synthInv.SortedHash)

$parentFunctionsText = Get-ParentValidationFunctionsText -ParentPath $parentPath
. ([scriptblock]::Create($parentFunctionsText))
$oneRecord = @($synthManifest.Records[0])
Invoke-GroupCProtocolTests -ExpectedBatch 1 -ExpectedRecords $oneRecord

$synthSet = New-SyntheticComponentSet -ProductionBuildDir $buildDir -TestsDir $testsDir -RootDir $newWork -SyntheticInventoryPath $synthInv.Path -SyntheticInventoryRawHash $synthInv.RawHash -SyntheticInventorySortedHash $synthInv.SortedHash -SyntheticManifestHash $synthManifest.CanonicalHash
Write-TestResult "Synthetic component substitutions exact-count recorded" ($synthSet.Transforms.Count -eq 9) ("Transforms=" + $synthSet.Transforms.Count)

$childFunctionsText = Get-ChildFunctionText -ChildPath (Join-Path $synthSet.ComponentDir 'child-source.ps1')
. ([scriptblock]::Create($childFunctionsText))
Initialize-P36FakeInterop -FakeInteropPath (Join-Path $testsDir 'fake-interop.cs')

Write-Output ""
Write-Output "--- Group E: Token buffer parsing ---"
Invoke-GroupETests

Write-Output ""
Write-Output "--- Group F: Synthetic preflight matrix ---"
Invoke-GroupFTests -Config $synthSet.Config
foreach ($envName in @('P36_SYNTH_SCENARIO','P36_SYNTH_CHILD_SCENARIO','P36_SYNTH_TRACE_DIR','P36_PROTOCOL_FAULT','P36_SYNTH_MATCH_FAIL','P36_SYNTH_CALL_TRACE')) {
    [Environment]::SetEnvironmentVariable($envName, '', 'Process')
}

Write-Output ""
Write-Output "--- Groups D/H/I: Packaged synthetic integration and failure injection ---"
$synthBuild = Invoke-BuildScript -PowerShellExe $psExe -ComponentDir $synthSet.ComponentDir
Write-TestResult "Synthetic package build via copied real build.ps1" ($synthBuild.ExitCode -eq 0 -and ($synthBuild.StdOut + $synthBuild.StdErr) -match 'Build complete') ("Exit=" + $synthBuild.ExitCode + " Out=" + ($synthBuild.StdOut -replace "`r?`n", ' '))

$prodTracked = @('build.ps1','parent-source.ps1','child-source.ps1','shared-capability-parser.ps1','interop.cs','manifest.json','launcher.ps1','json-strict-parser.ps1')
$prodBefore = @{}
foreach ($f in $prodTracked) {
    $prodBefore[$f] = Get-Sha256Hex -Bytes ([System.IO.File]::ReadAllBytes((Join-Path $buildDir $f)))
}

Invoke-GroupDTests -PowerShellExe $psExe -WorkDir $newWork -SyntheticSet $synthSet -SyntheticManifest $synthManifest

$evidencePath = Join-Path $buildDir 'synthetic-integration-evidence.json'
Invoke-GroupHTests -PowerShellExe $psExe -WorkDir $newWork -TestsDir $testsDir -EvidencePath $evidencePath -SyntheticSet $synthSet -SyntheticManifest $synthManifest -SyntheticInventory $synthInv -ProductionManifest $prodManifest -ExcludedPids $excludedPids

Invoke-GroupITests -PowerShellExe $psExe -WorkDir $newWork -TestsDir $testsDir -SyntheticSet $synthSet -SyntheticManifest $synthManifest -SyntheticInventory $synthInv -ExcludedPids $excludedPids

Write-Output ""
Write-Output "--- Group J: Configuration trust integration (Parent/Child) ---"
Invoke-GroupJTrustIntegrationTests -PowerShellExe $psExe -SyntheticSet $synthSet -WorkDir $newWork

$immutableErrs = New-Object 'System.Collections.Generic.List[string]'
foreach ($f in $prodTracked) {
    $after = Get-Sha256Hex -Bytes ([System.IO.File]::ReadAllBytes((Join-Path $buildDir $f)))
    if ($after -ne $prodBefore[$f]) { [void]$immutableErrs.Add("$f changed $($prodBefore[$f]) -> $after") }
}
Write-TestResult "Production files unchanged by synthetic test suite" ($immutableErrs.Count -eq 0) ($immutableErrs -join '; ')
$manifestRawNow = Get-Sha256Hex -Bytes ([System.IO.File]::ReadAllBytes($manifestPath))
Write-TestResult "Manifest.json byte-exact unchanged (raw SHA-256 31c1caed...)" ($manifestRawNow -eq '31c1caed62c515678a2f387ba93d6b5023bb8e62d57b2b990833167c2a5dc45e' -and $prodBefore['manifest.json'] -eq '31c1caed62c515678a2f387ba93d6b5023bb8e62d57b2b990833167c2a5dc45e') "Raw=$manifestRawNow"

Write-Output ""
Write-Output "--- Group G2: Production package integrity and reproducibility ---"
$prodLauncherBytes = [System.IO.File]::ReadAllBytes($launcherPath)
$prodInfo = Get-PackageContainerInfo -LauncherPath $launcherPath
$prodComps = Read-P36PackageComponents -Bytes $prodInfo.PackageBytes
$expectedProdNames = @('interop.cs','shared-capability-parser.ps1','manifest.json','parent-source.ps1','child-source.ps1')
$pkgSetOk = ($prodComps.Count -eq 5) -and (($prodComps.Names -join ',') -eq ($expectedProdNames -join ',')) -and ($prodComps.Magic -eq 'P36PKG1') -and ($prodComps.Version -eq 1)
Write-TestResult "Production package has exact 5 components in canonical order" $pkgSetOk ("Count=" + $prodComps.Count + " Names=" + ($prodComps.Names -join ','))
$pkgBoundaryOk = $false
$pkgBoundaryDetail = ''
try {
    $bMs = New-Object System.IO.MemoryStream(,$prodInfo.PackageBytes)
    $bBr = New-Object System.IO.BinaryReader($bMs, [System.Text.Encoding]::UTF8)
    try {
        $bMagic = [System.Text.Encoding]::ASCII.GetString($bBr.ReadBytes(7))
        $bVersion = $bBr.ReadByte()
        $bCount = [int]$bBr.ReadUInt32()
        $bOffsets = New-Object 'System.Collections.Generic.List[string]'
        $bOk = ($bMagic -ceq 'P36PKG1') -and ($bVersion -eq 1) -and ($bCount -eq 5)
        for ($bi = 0; $bi -lt $bCount; $bi++) {
            $bStart = $bMs.Position
            $bNameLen = [int]$bBr.ReadUInt32()
            if ($bNameLen -le 0 -or ($bMs.Position + $bNameLen) -gt $bMs.Length) { $bOk = $false; break }
            $bName = [System.Text.Encoding]::UTF8.GetString($bBr.ReadBytes($bNameLen))
            if ($bName -cne [string]$expectedProdNames[$bi]) { $bOk = $false }
            $bDataLenField = $bMs.Position
            $bDataLen = [int]$bBr.ReadUInt32()
            if ($bDataLen -le 0 -or ($bMs.Position + $bDataLen) -gt $bMs.Length) { $bOk = $false; break }
            $bData = $bBr.ReadBytes($bDataLen)
            if ($bData.Length -ne $bDataLen) { $bOk = $false }
            [void]$bOffsets.Add("$bName@$bStart+$bNameLen+4+$bDataLen=$($bMs.Position)")
        }
        if ($bMs.Position -ne $bMs.Length) { $bOk = $false }
        $pkgBoundaryOk = $bOk
        $pkgBoundaryDetail = "Magic=$bMagic Version=$bVersion Count=$bCount End=$($bMs.Position)/$($bMs.Length)"
    } finally {
        $bBr.Close(); $bMs.Close()
    }
} catch {
    $pkgBoundaryDetail = "exception: $($_.Exception.Message)"
}
Write-TestResult "Production package header, lengths, boundaries and no trailing bytes" $pkgBoundaryOk $pkgBoundaryDetail
$digestOk = ($prodInfo.ComputedHash -eq $prodInfo.ExpectedHash)
Write-TestResult "Production package uncompressed digest matches launcher embedded hash" $digestOk ("Computed=" + $prodInfo.ComputedHash + " Embedded=" + $prodInfo.ExpectedHash)
$compMatchErrs = New-Object 'System.Collections.Generic.List[string]'
foreach ($name in $expectedProdNames) {
    $srcBytes = [System.IO.File]::ReadAllBytes((Join-Path $buildDir $name))
    $pkgBytes = [byte[]]$prodComps.Components[$name]
    if ((Get-Sha256Hex -Bytes $srcBytes) -ne (Get-Sha256Hex -Bytes $pkgBytes)) { [void]$compMatchErrs.Add($name) }
}
Write-TestResult "Production package components byte-match source files" ($compMatchErrs.Count -eq 0) ($compMatchErrs -join ',')
$recompressedB64 = Compress-P36PackageBase64 -PackageBytes $prodInfo.PackageBytes
$compressedOk = ($recompressedB64 -eq $prodInfo.PayloadBase64) -and ($prodInfo.CompressedBytes.Length -gt 0)
$compressedSha = Get-Sha256Hex -Bytes ([byte[]]$prodInfo.CompressedBytes)
Write-Output ("Production package: uncompressed_bytes=" + $prodInfo.PackageBytes.Length + " compressed_bytes=" + $prodInfo.CompressedBytes.Length + " compressed_sha256=" + $compressedSha + " digest=" + $prodInfo.ExpectedHash)
Write-TestResult "Production launcher compressed payload round-trips byte-for-byte" $compressedOk ("RecompressedLen=" + [System.Convert]::FromBase64String($recompressedB64).Length + " EmbeddedLen=" + $prodInfo.CompressedBytes.Length)

$prodLauncherHashBefore = Get-Sha256Hex -Bytes ([byte[]]$prodLauncherBytes)
$prodRebuildOut = & $psExe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $buildDir 'build.ps1') 2>&1
$prodLauncherBytesAfter = [System.IO.File]::ReadAllBytes($launcherPath)
$prodLauncherHashAfter = Get-Sha256Hex -Bytes ([byte[]]$prodLauncherBytesAfter)
$prodRebuildOk = (($prodRebuildOut -join "`n") -match 'Build complete') -and ($prodLauncherHashBefore -eq $prodLauncherHashAfter)
Write-TestResult "Production build byte-for-byte reproducible (full launcher bytes)" $prodRebuildOk ("Before=" + $prodLauncherHashBefore + " After=" + $prodLauncherHashAfter)

$tamperProdErrs = New-Object 'System.Collections.Generic.List[string]'
try {
    $prodCompData = [ordered]@{}
    foreach ($name in $expectedProdNames) { $prodCompData[$name] = $prodComps.Components[$name] }
    $prodParentText = [System.Text.Encoding]::UTF8.GetString([byte[]]$prodCompData['parent-source.ps1'])
    $tamperedProdParent = Replace-ExactCount -Text $prodParentText -Old 'throw "JSON_PARSE_ERROR: $Msg at position $script:JsonStrictPos"' -New 'return' -ExpectedCount 1 -Label 'tampered production strict parser' -Transforms $null
    $prodCompData['parent-source.ps1'] = [System.Text.Encoding]::UTF8.GetBytes($tamperedProdParent)
    $tamperedProdPkg = New-P36PackageBytes -Components $prodCompData
    if ((Get-Sha256Hex -Bytes $tamperedProdPkg) -eq $prodInfo.ExpectedHash) { throw 'tamper did not change package digest' }
    $tamperedProdLauncherText = New-P36LauncherTextFromPackage -TemplateLauncherPath $launcherPath -PackageBytes $tamperedProdPkg -ExpectedHashOverride $prodInfo.ExpectedHash
    $tamperedProdLauncherPath = Join-Path $newWork 'prod-launcher-tampered-parser.ps1'
    Write-Utf8NoBom -Path $tamperedProdLauncherPath -Text $tamperedProdLauncherText
    $tamperedProdInfo = Get-PackageContainerInfo -LauncherPath $tamperedProdLauncherPath
    if ($tamperedProdInfo.ComputedHash -eq $tamperedProdInfo.ExpectedHash) { throw 'safety check: tampered package digest matched embedded hash' }
    $prodTamperTrace = Join-Path $newWork 'trace-prod-tamper'
    New-Item -ItemType Directory -Path $prodTamperTrace -Force | Out-Null
    $prodTamperRun = Invoke-SyntheticLauncherProcess -PowerShellExe $psExe -LauncherPath $tamperedProdLauncherPath -Mode Parent -Scenario '' -TraceDir $prodTamperTrace -TimeoutSeconds 40
    $prodTamperCombined = $prodTamperRun.StdOut + "`n" + $prodTamperRun.StdErr
    if ($prodTamperRun.TimedOut) { [void]$tamperProdErrs.Add('timed out') }
    if ($prodTamperRun.ExitCode -eq 0) { [void]$tamperProdErrs.Add('exit=0') }
    if (-not $prodTamperCombined.Contains('INTEGRITY FAILURE')) { [void]$tamperProdErrs.Add('missing INTEGRITY FAILURE') }
    if ($prodTamperCombined.Contains('P36_PARENT_PREFLIGHT')) { [void]$tamperProdErrs.Add('tampered parent executed') }
    if (@(Get-ChildItem -LiteralPath $prodTamperTrace -File).Count -ne 0) { [void]$tamperProdErrs.Add('trace written after rejection') }
} catch {
    [void]$tamperProdErrs.Add("exception: $($_.Exception.Message)")
}
Write-TestResult "Production launcher rejects corrupted strict parser before execution" ($tamperProdErrs.Count -eq 0) ($tamperProdErrs -join '; ')

if (Test-Path -LiteralPath $newWork) { Remove-Item -LiteralPath $newWork -Recurse -Force -ErrorAction SilentlyContinue }

# ---- Summary ----
Write-Output ""
Write-Output "=== Summary: $($script:Passed) passed, $($script:Failed) failed ==="
if ($script:Failed -gt 0) { exit 1 }
exit 0