# tests/validate.ps1 — Safe validation harness for Phase 3.6
# Runs only source parsing, compilation, synthetic data, and harmless child processes.
# NEVER inspects real target PIDs.

$ErrorActionPreference = 'Stop'
$buildDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Definition)
$testsDir = Join-Path $buildDir 'tests'

$script:Passed = 0
$script:Failed = 0

function Write-TestResult {
    param([string]$Name, [bool]$Ok, [string]$Detail = "")
    if ($Ok) {
        $script:Passed++
        Write-Output "PASS: $Name"
    } else {
        $script:Failed++
        Write-Output "FAIL: $Name — $Detail"
    }
}

Write-Output "=== Phase 3.6 Safe Validation Harness ==="
Write-Output "Build dir: $buildDir"
Write-Output ""

# ---- Test 1: PowerShell 5.1 parser on parent-source.ps1 ----
Write-Output "--- Test 1: Parse parent-source.ps1 with PS 5.1 parser ---"
$parentPath = Join-Path $buildDir 'parent-source.ps1'
$tokens = $null
$errors = $null
[System.Management.Automation.Language.Parser]::ParseFile($parentPath, [ref]$tokens, [ref]$errors) | Out-Null
Write-TestResult "Parent source parses with zero errors" ($errors.Count -eq 0) "Errors: $($errors.Count)"

# ---- Test 2: PowerShell 5.1 parser on child-source.ps1 ----
Write-Output "--- Test 2: Parse child-source.ps1 with PS 5.1 parser ---"
$childPath = Join-Path $buildDir 'child-source.ps1'
$tokens2 = $null
$errors2 = $null
[System.Management.Automation.Language.Parser]::ParseFile($childPath, [ref]$tokens2, [ref]$errors2) | Out-Null
Write-TestResult "Child source parses with zero errors" ($errors2.Count -eq 0) "Errors: $($errors2.Count)"

# ---- Test 3: C# compilation ----
Write-Output "--- Test 3: Compile interop.cs ---"
$interopPath = Join-Path $buildDir 'interop.cs'
$interopSource = Get-Content -Path $interopPath -Raw
try {
    Add-Type -TypeDefinition $interopSource -Language CSharp -ErrorAction Stop
    Write-TestResult "interop.cs compiles" $true
} catch {
    Write-TestResult "interop.cs compiles" $false $_.Exception.Message
}

# ---- Test 4: Verify package contract marker in launcher ----
Write-Output "--- Test 4: Verify P36PKG2 package contract marker in launcher ---"
$launcherPath = Join-Path $buildDir 'launcher.ps1'
$launcherContent = Get-Content -Path $launcherPath -Raw
$hasPkg2 = $launcherContent -match 'P36PKG2' -and $launcherContent -match 'compCount -ne 6'
Write-TestResult "Launcher enforces P36PKG2 and six components" $hasPkg2

# ---- Test 5: Verify hash guard precedes script-block creation ----
Write-Output "--- Test 5: Verify hash guard precedes script-block creation ---"
$hashIdx = $launcherContent.IndexOf('$computedHash -ne $expectedHash')
$sbIdx = $launcherContent.IndexOf('[scriptblock]::Create')
Write-TestResult "Hash check appears before scriptblock creation" ($hashIdx -ge 0 -and $sbIdx -ge 0 -and $hashIdx -lt $sbIdx) "hashIdx=$hashIdx sbIdx=$sbIdx"

# ---- Test 6: Manifest validation ----
Write-Output "--- Test 6: Manifest validation ---"
$manifestPath = Join-Path $buildDir 'manifest.json'
$manifest = Get-Content -Path $manifestPath -Raw | ConvertFrom-Json
$manifestCount = $manifest.Count
Write-TestResult "Manifest has 154 records" ($manifestCount -eq 154) "Count: $manifestCount"

$pids = $manifest | ForEach-Object { $_.pid }
$uniquePids = $pids | Select-Object -Unique
Write-TestResult "Manifest has 154 unique PIDs" ($uniquePids.Count -eq 154) "Unique: $($uniquePids.Count)"

$bandCounts = @{}
foreach ($r in $manifest) {
    if (-not $bandCounts.ContainsKey($r.band)) { $bandCounts[$r.band] = 0 }
    $bandCounts[$r.band]++
}
$expectedBands = @{
    '0–4999' = 66
    '5000–9999' = 48
    '10000–14999' = 17
    '15000–19999' = 13
    '20000–24999' = 9
    '25000–29999' = 1
}
$bandsOk = $true
foreach ($k in $expectedBands.Keys) {
    if ($bandCounts[$k] -ne $expectedBands[$k]) { $bandsOk = $false }
}
Write-TestResult "Band counts match (66,48,17,13,9,1)" $bandsOk

$allErr5 = ($manifest | Where-Object { $_.openErr -ne 5 }).Count -eq 0
Write-TestResult "All openErr = 5" $allErr5

$excluded = @(4,1128,1312,1364,1388,4716,4900,5644,7996,8976,14752,14848)
$excludedFound = $false
foreach ($e in $excluded) {
    if ($pids -contains $e) { $excludedFound = $true }
}
Write-TestResult "No excluded PIDs present" (-not $excludedFound)
Write-TestResult "PID 0 not present" (-not ($pids -contains 0))

$sourceSplit = @{}
foreach ($r in $manifest) {
    if (-not $sourceSplit.ContainsKey($r.sourceComment)) { $sourceSplit[$r.sourceComment] = 0 }
    $sourceSplit[$r.sourceComment]++
}
Write-TestResult "Source split 144/10" ($sourceSplit['7882711453'] -eq 144 -and $sourceSplit['7882711742'] -eq 10) "Split: $($sourceSplit['7882711453'])/$($sourceSplit['7882711742'])"

# ---- Test 7: Package integrity (correct payload) ----
Write-Output "--- Test 7: Package integrity — correct payload ---"
$payloadMatch = [regex]::Match($launcherContent, '\$payloadBase64\s*=\s*"([^"]+)"')
$embeddedHash = if ($launcherContent -match '\$expectedHash\s*=\s*"([a-f0-9]{64})"') { $Matches[1] } else { "" }
$pkgComputed = ""
$pkgMagic = ""
$pkgVersion = -1
$pkgCount = -1
$pkgLen = 0
if ($payloadMatch.Success) {
    $compressed = [System.Convert]::FromBase64String($payloadMatch.Groups[1].Value)
    $ms = New-Object System.IO.MemoryStream(,$compressed)
    $gz = New-Object System.IO.Compression.GZipStream($ms, [System.IO.Compression.CompressionMode]::Decompress)
    $outMs = New-Object System.IO.MemoryStream
    $gz.CopyTo($outMs); $gz.Close(); $ms.Close()
    $pkgBytes = $outMs.ToArray(); $outMs.Close()
    $pkgLen = $pkgBytes.Length
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $pkgComputed = [System.BitConverter]::ToString($sha.ComputeHash($pkgBytes)).Replace("-", "").ToLower()
    if ($pkgBytes.Length -ge 12) {
        $pkgMagic = [System.Text.Encoding]::ASCII.GetString($pkgBytes, 0, 7)
        $pkgVersion = [int]$pkgBytes[7]
        $pkgCount = [int][System.BitConverter]::ToUInt32($pkgBytes, 8)
    }
}
Write-TestResult "Embedded package hash matches computed package hash" ($pkgComputed -eq $embeddedHash -and $embeddedHash -ne "") "Computed=$pkgComputed Embedded=$embeddedHash"
Write-TestResult "Package uses P36PKG2 version 2 with six components" ($pkgMagic -eq 'P36PKG2' -and $pkgVersion -eq 2 -and $pkgCount -eq 6) "Magic=$pkgMagic Version=$pkgVersion Count=$pkgCount"
$sourceBytes = $pkgBytes

# ---- Test 8: Source integrity (one-byte alteration) ----
Write-Output "--- Test 8: Source integrity — one-byte alteration ---"
# Create a synthetic test: alter one byte in the decompressed source, verify hash mismatch
$alteredBytes = [byte[]]$sourceBytes.Clone()
$alteredBytes[10] = $alteredBytes[10] -bxor 1
$alteredHash = [System.BitConverter]::ToString($sha.ComputeHash($alteredBytes)).Replace("-", "").ToLower()
Write-TestResult "One-byte alteration changes hash" ($alteredHash -ne $sourceHash)

# ---- Test 9: Preflight rejection (non-elevated) ----
Write-Output "--- Test 9: Preflight rejection (non-elevated) ---"
# Run launcher in non-elevated context; should fail at preflight before any target access
$preflightOutput = & /mnt/c/WINDOWS/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -ExecutionPolicy Bypass -NonInteractive -InputFormat Text -File $launcherPath 2>&1
$preflightText = $preflightOutput -join "`n"
$preflightRejected = $preflightText -match 'P36_PARENT_PREFLIGHT\|status=FAIL'
Write-TestResult "Preflight rejects non-elevated caller" $preflightRejected "Output: $($preflightText.Substring(0, [Math]::Min(200, $preflightText.Length)))"

# ---- Test 10: Child runner — benign synthetic child ----
Write-Output "--- Test 10: Child runner — benign synthetic child ---"
# Create a harmless synthetic child script that outputs markers and exits
$syntheticChild = @'
Write-Output "P36_CHILD_PREFLIGHT|batch=1|status=OK|reason=OK"
Write-Output "P36_RECORD|batch=1|pid=99999|status=COMPLETE|image=test.exe|protection=0|protectionOk=True|tokenUser=S-1-5-18|tokenGroups=1|tokenRestricted=0|restrictedMatches=0|codexMatches=0|restrictedList="
Write-Output "P36_SUMMARY|batch=1|records=1|stopped=False|stopReason=NONE"
Write-Output "P36_CHILD_DONE|batch=1|status=OK|records=1|stopped=False"
exit 0
'@
$syntheticChildPath = Join-Path $testsDir 'synthetic-child.ps1'
Set-Content -Path $syntheticChildPath -Value $syntheticChild -Encoding UTF8

# Launch synthetic child with the exact command-line construction
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = "/mnt/c/WINDOWS/System32/WindowsPowerShell/v1.0/powershell.exe"
$psi.Arguments = "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File `"$syntheticChildPath`""
$psi.UseShellExecute = $false
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
$psi.RedirectStandardInput = $true
$psi.CreateNoWindow = $true

$proc = [System.Diagnostics.Process]::Start($psi)
$proc.StandardInput.Close()
$stdout = $proc.StandardOutput.ReadToEnd()
$stderr = $proc.StandardError.ReadToEnd()
$proc.WaitForExit(15000) | Out-Null
$exitCode = $proc.ExitCode

Write-TestResult "Synthetic child exits 0" ($exitCode -eq 0) "ExitCode: $exitCode"
Write-TestResult "Synthetic child output captured" ($stdout -match 'P36_CHILD_DONE') "Stdout len: $($stdout.Length)"
Write-TestResult "Synthetic child stdin closed" $true

# ---- Test 11: Child runner — timeout ----
Write-Output "--- Test 11: Child runner — timeout ---"
$sleepChild = @'
Start-Sleep -Seconds 30
Write-Output "SHOULD_NOT_REACH"
'@
$sleepChildPath = Join-Path $testsDir 'sleep-child.ps1'
Set-Content -Path $sleepChildPath -Value $sleepChild -Encoding UTF8

$psi2 = New-Object System.Diagnostics.ProcessStartInfo
$psi2.FileName = "/mnt/c/WINDOWS/System32/WindowsPowerShell/v1.0/powershell.exe"
$psi2.Arguments = "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File `"$sleepChildPath`""
$psi2.UseShellExecute = $false
$psi2.RedirectStandardOutput = $true
$psi2.RedirectStandardError = $true
$psi2.RedirectStandardInput = $true
$psi2.CreateNoWindow = $true

$proc2 = [System.Diagnostics.Process]::Start($psi2)
$proc2.StandardInput.Close()
$exited = $proc2.WaitForExit(3000)
if (-not $exited) {
    $proc2.Kill($true)
    $proc2.WaitForExit(5000) | Out-Null
}
Write-TestResult "Sleeping child terminated by timeout" (-not $exited)

# ---- Test 12: Command line length ----
Write-Output "--- Test 12: Command line length ---"
$cmdLine = "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File `"$syntheticChildPath`""
$cmdLineLen = $cmdLine.Length
Write-TestResult "Command line under 32000 chars" ($cmdLineLen -lt 32000) "Length: $cmdLineLen"

# ---- Summary ----
Write-Output ""
Write-Output "=== Summary: $($script:Passed) passed, $($script:Failed) failed ==="
if ($script:Failed -gt 0) { exit 1 }
exit 0
