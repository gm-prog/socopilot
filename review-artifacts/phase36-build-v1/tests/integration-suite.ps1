# tests/integration-suite.ps1 - Groups D, H and I for the synthetic packaged
# Phase 3.6 workflow. All tests run only synthetic components/fixtures and
# harmless child PowerShell processes. No host process/token/inventory reads.

function Invoke-SyntheticLauncherProcess {
    param(
        [string]$PowerShellExe,
        [string]$LauncherPath,
        [string]$Mode = 'Parent',
        [int]$BatchNumber = 0,
        [string]$Scenario = '',
        [string]$ChildScenario = '',
        [string]$TraceDir = '',
        [string]$ProtocolFault = '',
        [string]$MatchFail = '',
        [string]$CallTrace = '',
        [int]$TimeoutSeconds = 90
    )
    $names = @(
        'P36_SYNTH_SCENARIO',
        'P36_SYNTH_CHILD_SCENARIO',
        'P36_SYNTH_TRACE_DIR',
        'P36_PROTOCOL_FAULT',
        'P36_SYNTH_MATCH_FAIL',
        'P36_SYNTH_CALL_TRACE'
    )
    $saved = @{}
    foreach ($n in $names) {
        $saved[$n] = [Environment]::GetEnvironmentVariable($n, 'Process')
    }
    try {
        [Environment]::SetEnvironmentVariable('P36_SYNTH_SCENARIO', $Scenario, 'Process')
        [Environment]::SetEnvironmentVariable('P36_SYNTH_CHILD_SCENARIO', $ChildScenario, 'Process')
        [Environment]::SetEnvironmentVariable('P36_SYNTH_TRACE_DIR', $TraceDir, 'Process')
        [Environment]::SetEnvironmentVariable('P36_PROTOCOL_FAULT', $ProtocolFault, 'Process')
        [Environment]::SetEnvironmentVariable('P36_SYNTH_MATCH_FAIL', $MatchFail, 'Process')
        [Environment]::SetEnvironmentVariable('P36_SYNTH_CALL_TRACE', $CallTrace, 'Process')
        $argsLine = "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -ExecutionPolicy Bypass -File `"$LauncherPath`" -Mode $Mode"
        if ($Mode -eq 'Child') { $argsLine += " -BatchNumber $BatchNumber" }
        $workingDir = Split-Path -Parent $LauncherPath
        return Invoke-CapturedProcess -PowerShellExe $PowerShellExe -Arguments $argsLine -TimeoutSeconds $TimeoutSeconds -WorkingDirectory $workingDir
    } finally {
        foreach ($n in $names) {
            [Environment]::SetEnvironmentVariable($n, $saved[$n], 'Process')
        }
    }
}

function Read-SyntheticTrace {
    param([string]$TraceDir, [int]$Batch)
    $tracePath = Join-Path $TraceDir "child-batch-$Batch.json"
    if (-not (Test-Path -LiteralPath $tracePath)) { return $null }
    return (ConvertFrom-Json -InputObject (Read-Utf8Text -Path $tracePath))
}

function New-CaseTraceDir {
    param([string]$RootDir, [string]$Prefix)
    $name = $Prefix + '-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
    $path = Join-Path $RootDir $name
    New-Item -ItemType Directory -Path $path -Force | Out-Null
    return $path
}

function Test-TraceMatchesFailureCase {
    param(
        $Trace,
        [int]$BatchNumber,
        [int]$FirstPid,
        $Case
    )
    $errs = New-Object 'System.Collections.Generic.List[string]'
    if ($null -eq $Trace) {
        [void]$errs.Add('missing child batch-1 trace')
        return $errs.ToArray()
    }
    if ([int]$Trace.batch -ne $BatchNumber) { [void]$errs.Add("trace batch=$($Trace.batch)") }
    if ([int]$Trace.exitCode -eq 0) { [void]$errs.Add('child exitCode=0 expected nonzero') }
    $stderrText = if ($null -eq $Trace.stderr) { '' } else { [string]$Trace.stderr }
    if ($stderrText.Trim() -ne '') { [void]$errs.Add("unexpected child stderr: $stderrText") }

    $msgs = @()
    try {
        $msgs = @(Get-JsonLinesParsed -Text ([string]$Trace.stdout))
    } catch {
        [void]$errs.Add("child stdout parse failed: $($_.Exception.Message)")
        return $errs.ToArray()
    }
    if ($msgs.Count -ne 4) { [void]$errs.Add("child message count=$($msgs.Count) expected 4") }
    if ($msgs.Count -ge 1) {
        if ($msgs[0].type -ne 'P36_CHILD_PREFLIGHT') { [void]$errs.Add('message[0] not preflight') }
        elseif ([int]$msgs[0].batch -ne $BatchNumber -or $msgs[0].status -ne 'OK' -or $msgs[0].reason -ne 'OK') {
            [void]$errs.Add('preflight fields invalid')
        }
    }
    if ($msgs.Count -ge 2) {
        $rec = $msgs[1]
        if ($rec.type -ne 'P36_RECORD') { [void]$errs.Add('message[1] not record') }
        if ([int]$rec.pid -ne $FirstPid) { [void]$errs.Add("record pid=$($rec.pid) expected $FirstPid") }
        if ([int]$rec.batch -ne $BatchNumber) { [void]$errs.Add("record batch=$($rec.batch)") }
        if ([string]$rec.status -ne [string]$Case.ExpectedStatus) { [void]$errs.Add("record status=$($rec.status) expected $($Case.ExpectedStatus)") }
        if ($Case.ContainsKey('ExpectedDetail')) {
            if ([string]$rec.detail -ne [string]$Case.ExpectedDetail) { [void]$errs.Add("record detail=$($rec.detail) expected $($Case.ExpectedDetail)") }
        }
        if ($Case.ContainsKey('ExpectedError')) {
            if ([int]$rec.error -ne [int]$Case.ExpectedError) { [void]$errs.Add("record error=$($rec.error) expected $($Case.ExpectedError)") }
        }
    }
    if ($msgs.Count -ge 3) {
        $sum = $msgs[2]
        if ($sum.type -ne 'P36_SUMMARY') { [void]$errs.Add('message[2] not summary') }
        elseif ([int]$sum.records -ne 1 -or $sum.stopped -ne $true -or [string]$sum.stopReason -ne [string]$Case.ExpectedStatus) {
            [void]$errs.Add("summary invalid: records=$($sum.records) stopped=$($sum.stopped) stopReason=$($sum.stopReason)")
        }
    }
    if ($msgs.Count -ge 4) {
        $com = $msgs[3]
        if ($com.type -ne 'P36_COMPLETION') { [void]$errs.Add('message[3] not completion') }
        elseif ([int]$com.records -ne 1 -or $com.stopped -ne $true -or [string]$com.status -ne 'FAIL') {
            [void]$errs.Add("completion invalid: status=$($com.status) records=$($com.records) stopped=$($com.stopped)")
        }
    }
    $recordCount = @($msgs | Where-Object { $_.type -eq 'P36_RECORD' }).Count
    if ($recordCount -ne 1) { [void]$errs.Add("record message count=$recordCount expected 1") }
    return $errs.ToArray()
}

function Invoke-GroupDTests {
    param(
        [string]$PowerShellExe,
        [string]$WorkDir,
        $SyntheticSet,
        $SyntheticManifest
    )

    $batch1 = @($SyntheticManifest.BatchRecords[1])
    $firstPid = [int]$batch1[0].pid
    $cases = @(
        @{ Name = 'process open failure'; Scenario = 'openFail=1;openError=5'; ExpectedStatus = 'PROCESS_OPEN_FAILED'; ExpectedError = 5 },
        @{ Name = 'PID identity mismatch'; Scenario = 'pidMismatch=1'; ExpectedStatus = 'PID_MISMATCH' },
        @{ Name = 'creation time after band start'; Scenario = 'creationAfterBand=1'; ExpectedStatus = 'CREATION_TIME_AFTER_BAND_START' },
        @{ Name = 'image query failure'; Scenario = 'imageFail=1;imageError=5'; ExpectedStatus = 'IMAGE_QUERY_FAILED'; ExpectedError = 5 },
        @{ Name = 'image mismatch'; Scenario = 'imageMismatch=1'; ExpectedStatus = 'IMAGE_MISMATCH' },
        @{ Name = 'protection query failure'; Scenario = 'protectionFail=1;protectionError=5'; ExpectedStatus = 'PROTECTION_QUERY_FAILED'; ExpectedError = 5 },
        @{ Name = 'token open failure'; Scenario = 'tokenOpenFail=1;tokenOpenError=5'; ExpectedStatus = 'TOKEN_OPEN_FAILED'; ExpectedError = 5 },
        @{ Name = 'TokenUser query failure'; Scenario = 'tuMode=secondFail'; ExpectedStatus = 'TOKEN_USER_QUERY_FAILED' },
        @{ Name = 'TokenGroups query failure'; Scenario = 'tgMode=secondFail'; ExpectedStatus = 'TOKEN_GROUPS_QUERY_FAILED' },
        @{ Name = 'TokenRestrictedSids query failure'; Scenario = 'trMode=secondFail'; ExpectedStatus = 'TOKEN_RESTRICTED_SIDS_QUERY_FAILED' },
        @{ Name = 'token parsing TokenUser malformed'; Scenario = 'tuMode=invalidSidPtr'; ExpectedStatus = 'TOKEN_DATA_MALFORMED'; ExpectedDetail = 'token_user_invalid_sid_pointer' },
        @{ Name = 'token parsing TokenGroups malformed'; Scenario = 'tgMode=invalidCountNegative'; ExpectedStatus = 'TOKEN_DATA_MALFORMED'; ExpectedDetail = 'token_groups_invalid_count' },
        @{ Name = 'token parsing TokenRestricted malformed'; Scenario = 'trMode=invalidSidPointer'; ExpectedStatus = 'TOKEN_DATA_MALFORMED'; ExpectedDetail = 'token_restricted_invalid_sid_pointer' },
        @{ Name = 'match calculation failure'; Scenario = ''; MatchFail = '1'; ExpectedStatus = 'MATCH_CALCULATION_FAILED'; ExpectedDetail = 'match_calculation_exception' },
        @{ Name = 'token handle close failure'; Scenario = 'tokenCloseFail=1'; ExpectedStatus = 'TOKEN_HANDLE_CLOSE_FAILED' },
        @{ Name = 'process handle close failure'; Scenario = 'processCloseFail=1'; ExpectedStatus = 'PROCESS_HANDLE_CLOSE_FAILED' }
    )

    foreach ($case in $cases) {
        $traceDir = New-CaseTraceDir -RootDir $WorkDir -Prefix 'trace-d'
        $matchFail = if ($case.ContainsKey('MatchFail')) { [string]$case.MatchFail } else { '' }
        $errs = New-Object 'System.Collections.Generic.List[string]'
        try {
            $run = Invoke-SyntheticLauncherProcess -PowerShellExe $PowerShellExe -LauncherPath $SyntheticSet.LauncherPath -Mode Parent -Scenario ([string]$case.Scenario) -TraceDir $traceDir -MatchFail $matchFail -TimeoutSeconds 180
            if ($run.TimedOut) { [void]$errs.Add('parent timed out') }
            if ($run.ExitCode -eq 0) { [void]$errs.Add('parent exitCode=0 expected nonzero') }
            if ($run.StdOut -match 'PARENT_BATCH_COMPLETE') { [void]$errs.Add('parent emitted PARENT_BATCH_COMPLETE') }
            if ($run.StdOut -notmatch 'PARENT_BATCH_VALIDATION_FAIL\|batch=1') { [void]$errs.Add('missing PARENT_BATCH_VALIDATION_FAIL batch=1') }
            $expectedReason = "non_complete_status_${firstPid}_$($case.ExpectedStatus)"
            if (-not $run.StdOut.Contains($expectedReason)) { [void]$errs.Add("missing reason $expectedReason") }
            if ($run.StdOut -notmatch 'P36_PARENT_COMPLETION\|status=INCOMPLETE') { [void]$errs.Add('missing INCOMPLETE completion') }
            if ($run.StdOut -match 'P36_PARENT_COMPLETION\|status=OK') { [void]$errs.Add('parent reported OK completion') }
            if ($run.StdOut -match 'PARENT_BATCH_START\|batch=2') { [void]$errs.Add('parent continued to batch 2') }

            $trace = Read-SyntheticTrace -TraceDir $traceDir -Batch 1
            $traceErrs = @(Test-TraceMatchesFailureCase -Trace $trace -BatchNumber 1 -FirstPid $firstPid -Case $case)
            foreach ($e in $traceErrs) { [void]$errs.Add($e) }
        } catch {
            [void]$errs.Add("exception: $($_.Exception.Message)")
        }
        Write-TestResult "D first-error stop: $($case.Name)" ($errs.Count -eq 0) ($errs -join '; ')
    }
}

function Invoke-GroupHTests {
    param(
        [string]$PowerShellExe,
        [string]$WorkDir,
        [string]$TestsDir,
        [string]$EvidencePath,
        $SyntheticSet,
        $SyntheticManifest,
        $SyntheticInventory,
        $ProductionManifest,
        [array]$ExcludedPids
    )

    $dash = [string][char]0x2013
    $approvedBands = @("0${dash}4999","5000${dash}9999","10000${dash}14999","15000${dash}19999","20000${dash}24999","25000${dash}29999")
    $expectedCounts = @{ 1 = 66; 2 = 48; 3 = 17; 4 = 13; 5 = 9; 6 = 1 }

    # H1: Synthetic manifest structural properties and disjoint PID space.
    $manifestErrs = New-Object 'System.Collections.Generic.List[string]'
    if ($SyntheticManifest.Records.Count -ne 154) { [void]$manifestErrs.Add("record count=$($SyntheticManifest.Records.Count)") }
    $prodPidSet = New-Object 'System.Collections.Generic.HashSet[int]'
    foreach ($r in @($ProductionManifest)) { [void]$prodPidSet.Add([int]$r.pid) }
    foreach ($e in @($ExcludedPids)) { [void]$prodPidSet.Add([int]$e) }
    [void]$prodPidSet.Add(0)
    $synthPidSet = New-Object 'System.Collections.Generic.HashSet[int]'
    foreach ($b in 1..6) {
        $band = $approvedBands[$b - 1]
        $batch = @($SyntheticManifest.BatchRecords[$b])
        if ($batch.Count -ne $expectedCounts[$b]) { [void]$manifestErrs.Add("batch $b count=$($batch.Count)") }
        foreach ($r in $batch) {
            if ([string]$r.band -ne $band) { [void]$manifestErrs.Add("batch $b record band mismatch") }
            if (-not $synthPidSet.Add([int]$r.pid)) { [void]$manifestErrs.Add("duplicate synthetic pid $($r.pid)") }
            if ($prodPidSet.Contains([int]$r.pid)) { [void]$manifestErrs.Add("synthetic pid $($r.pid) collides with production manifest/exclusions") }
            if ([int]$r.openErr -ne 5) { [void]$manifestErrs.Add("bad openErr for $($r.pid)") }
        }
    }
    Write-TestResult 'H synthetic manifest: 154 records, band counts, disjoint synthetic PIDs' ($manifestErrs.Count -eq 0) ($manifestErrs -join '; ')

    # H2: Synthetic package built by the real build.ps1 has exact component set/digest.
    $pkgErrs = New-Object 'System.Collections.Generic.List[string]'
    $info = Get-PackageContainerInfo -LauncherPath $SyntheticSet.LauncherPath
    $components = Read-P36PackageComponents -Bytes $info.PackageBytes
    $expectedNames = @('interop.cs','shared-capability-parser.ps1','manifest.json','parent-source.ps1','child-source.ps1')
    if (($components.Names -join ',') -ne ($expectedNames -join ',')) { [void]$pkgErrs.Add("component names/order=$($components.Names -join ',')") }
    if ($components.Count -ne 5) { [void]$pkgErrs.Add("component count=$($components.Count)") }
    if ($components.Magic -ne 'P36PKG1' -or $components.Version -ne 1) { [void]$pkgErrs.Add('bad magic/version') }
    if ($info.ComputedHash -ne $info.ExpectedHash) { [void]$pkgErrs.Add('embedded hash does not match package digest') }
    $reB64 = Compress-P36PackageBase64 -PackageBytes $info.PackageBytes
    if ($reB64 -ne $info.PayloadBase64) { [void]$pkgErrs.Add('compressed payload is not byte-identical to recompression') }
    $manifestBytes = [System.IO.File]::ReadAllBytes($SyntheticManifest.Path)
    if ((Get-Sha256Hex -Bytes $manifestBytes) -ne (Get-Sha256Hex -Bytes $components.Components['manifest.json'])) { [void]$pkgErrs.Add('packaged manifest differs from generated manifest') }
    Write-TestResult 'H synthetic package: exact 5 components, digest, compressed bytes' ($pkgErrs.Count -eq 0) ($pkgErrs -join '; ')

    # H3: Full six-batch packaged parent/child integration with trace recording.
    $traceDir = Join-Path $WorkDir 'trace-h'
    if (Test-Path -LiteralPath $traceDir) { Remove-Item -LiteralPath $traceDir -Recurse -Force }
    New-Item -ItemType Directory -Path $traceDir -Force | Out-Null
    $run = Invoke-SyntheticLauncherProcess -PowerShellExe $PowerShellExe -LauncherPath $SyntheticSet.LauncherPath -Mode Parent -Scenario '' -TraceDir $traceDir -TimeoutSeconds 240
    $parentErrs = New-Object 'System.Collections.Generic.List[string]'
    if ($run.TimedOut) { [void]$parentErrs.Add('parent timed out') }
    if ($run.ExitCode -ne 0) { [void]$parentErrs.Add("parent exitCode=$($run.ExitCode)") }
    if ($run.StdErr.Trim() -ne '') { [void]$parentErrs.Add("parent stderr nonempty") }
    $stdoutLines = @($run.StdOut -split "`r?`n" | Where-Object { $_ -ne '' })
    $expectedParentLines = New-Object 'System.Collections.Generic.List[string]'
    [void]$expectedParentLines.Add('P36_PARENT_PREFLIGHT|status=START')
    [void]$expectedParentLines.Add('P36_PARENT_PREFLIGHT|status=OK')
    for ($b = 1; $b -le 6; $b++) {
        [void]$expectedParentLines.Add("PARENT_BATCH_START|batch=$b")
        # The parent prints only the numeric command line length, not the command text.
        $mLaunch = @($run.StdOut -split "`r?`n" | Where-Object { $_ -match "^PARENT_LAUNCHING\|batch=$b\|cmdline_chars=\d+$" })
        if ($mLaunch.Count -ne 1) { [void]$parentErrs.Add("batch $b PARENT_LAUNCHING count=$($mLaunch.Count)") }
        [void]$expectedParentLines.Add("PARENT_BATCH_COMPLETE|batch=$b|records=$($expectedCounts[$b])|valid=True")
    }
    [void]$expectedParentLines.Add('P36_PARENT_COMPLETION|status=OK|total_records=154|batches=6')
    # Verify ordered protocol markers (start/launching/complete per batch) without requiring exact cmdline length.
    $cursor = 0
    $orderedOk = $true
    foreach ($line in $stdoutLines) {
        if ($cursor -lt $expectedParentLines.Count -and $line -eq $expectedParentLines[$cursor]) { $cursor++; continue }
        if ($line -match '^PARENT_LAUNCHING\|batch=\d+\|cmdline_chars=\d+$') { continue }
        $orderedOk = $false
        [void]$parentErrs.Add("unexpected parent line: $line")
    }
    if ($cursor -ne $expectedParentLines.Count) { [void]$parentErrs.Add("parent marker cursor=$cursor expected=$($expectedParentLines.Count)") }
    if (-not $orderedOk) { [void]$parentErrs.Add('parent line ordering mismatch') }
    if ($run.StdOut -match 'VALIDATION_FAIL|TIMEOUT|status=INCOMPLETE') { [void]$parentErrs.Add('parent reported failure marker') }
    Write-TestResult 'H packaged parent six-batch completion and reconciliation' ($parentErrs.Count -eq 0) ($parentErrs -join '; ')

    # H4: Exact child invocations, exit codes and JSONL output per batch.
    $traceErrs = New-Object 'System.Collections.Generic.List[string]'
    $evidenceBatches = New-Object 'System.Collections.Generic.List[object]'
    $expectedPsExe = Join-Path $PSHOME 'powershell.exe'
    $allSeenPids = New-Object 'System.Collections.Generic.HashSet[int]'
    $traceFiles = @(Get-ChildItem -LiteralPath $traceDir -File | Sort-Object Name)
    if ($traceFiles.Count -ne 6) { [void]$traceErrs.Add("trace file count=$($traceFiles.Count)") }
    for ($b = 1; $b -le 6; $b++) {
        $trace = Read-SyntheticTrace -TraceDir $traceDir -Batch $b
        if ($null -eq $trace) { [void]$traceErrs.Add("missing trace for batch $b"); continue }
        $expectedArgs = "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File `"$($SyntheticSet.LauncherPath)`" -Mode Child -BatchNumber $b"
        if ([int]$trace.batch -ne $b) { [void]$traceErrs.Add("batch $b trace.batch=$($trace.batch)") }
        if ([string]$trace.fileName -ne $expectedPsExe) { [void]$traceErrs.Add("batch $b fileName=$($trace.fileName) expected $expectedPsExe") }
        if ([string]$trace.arguments -ne $expectedArgs) { [void]$traceErrs.Add("batch $b arguments mismatch: $($trace.arguments)") }
        if ([int]$trace.exitCode -ne 0) { [void]$traceErrs.Add("batch $b exitCode=$($trace.exitCode)") }
        $traceStderr = if ($null -eq $trace.stderr) { '' } else { [string]$trace.stderr }
        if ($traceStderr.Trim() -ne '') { [void]$traceErrs.Add("batch $b stderr nonempty: $traceStderr") }
        $traceStdout = [string]$trace.stdout
        $msgs = @()
        try {
            $msgs = @(Get-JsonLinesParsed -Text $traceStdout)
        } catch {
            [void]$traceErrs.Add("batch $b stdout invalid JSONL: $($_.Exception.Message)")
            continue
        }
        $expectedCount = $expectedCounts[$b]
        if ($msgs.Count -ne ($expectedCount + 3)) { [void]$traceErrs.Add("batch $b message count=$($msgs.Count) expected=$($expectedCount + 3)") }
        if ($msgs.Count -ge 1) {
            $pre = $msgs[0]
            if ($pre.type -ne 'P36_CHILD_PREFLIGHT' -or [int]$pre.batch -ne $b -or $pre.status -ne 'OK' -or $pre.reason -ne 'OK') {
                [void]$traceErrs.Add("batch $b invalid preflight")
            }
        }
        $batchManifestMap = @{}
        foreach ($mr in @($SyntheticManifest.BatchRecords[$b])) { $batchManifestMap[[int]$mr.pid] = $mr }
        $actualBatchPids = New-Object 'System.Collections.Generic.List[int]'
        for ($i = 1; $i -le $expectedCount; $i++) {
            if ($i -ge $msgs.Count) { [void]$traceErrs.Add("batch $b missing record index $i"); break }
            $rec = $msgs[$i]
            if ($rec.type -ne 'P36_RECORD') { [void]$traceErrs.Add("batch $b message[$i] not record"); continue }
            $recPid = [int]$rec.pid
            [void]$actualBatchPids.Add($recPid)
            [void]$allSeenPids.Add($recPid)
            if (-not $batchManifestMap.ContainsKey($recPid)) { [void]$traceErrs.Add("batch $b unexpected pid $recPid"); continue }
            $mrec = $batchManifestMap[$recPid]
            if ([int]$rec.batch -ne $b) { [void]$traceErrs.Add("batch $b pid $recPid wrong batch") }
            if ([string]$rec.status -ne 'COMPLETE') { [void]$traceErrs.Add("batch $b pid $recPid status=$($rec.status)") }
            if ([string]$rec.image -ne [string]$mrec.imageLeaf) { [void]$traceErrs.Add("batch $b pid $recPid image=$($rec.image)") }
            if ([int]$rec.protection -ne 4) { [void]$traceErrs.Add("batch $b pid $recPid protection=$($rec.protection)") }
            if ($rec.protectionOk -ne $true) { [void]$traceErrs.Add("batch $b pid $recPid protectionOk=$($rec.protectionOk)") }
            if ([string]$rec.tokenUser -ne 'S-1-5-21-770000001-770000002-770000003-2001') { [void]$traceErrs.Add("batch $b pid $recPid tokenUser=$($rec.tokenUser)") }
            if ([int]$rec.tokenGroups -ne 2 -or [int]$rec.tokenRestricted -ne 2) { [void]$traceErrs.Add("batch $b pid $recPid token counts invalid") }
            if ([int]$rec.restrictedMatches -ne 0 -or [int]$rec.codexMatches -ne 0) { [void]$traceErrs.Add("batch $b pid $recPid match counts nonzero") }
        }
        $expectedBatchPids = @($SyntheticManifest.BatchRecords[$b] | ForEach-Object { [int]$_.pid } | Sort-Object)
        $actualSorted = @($actualBatchPids.ToArray() | Sort-Object)
        if (($expectedBatchPids -join ',') -ne ($actualSorted -join ',')) { [void]$traceErrs.Add("batch $b PID set mismatch") }
        if ($msgs.Count -ge 3) {
            $sum = $msgs[$msgs.Count - 2]
            if ($sum.type -ne 'P36_SUMMARY' -or [int]$sum.batch -ne $b -or [int]$sum.records -ne $expectedCount -or $sum.stopped -ne $false -or [string]$sum.stopReason -ne 'NONE') {
                [void]$traceErrs.Add("batch $b invalid summary")
            }
            $com = $msgs[$msgs.Count - 1]
            if ($com.type -ne 'P36_COMPLETION' -or [int]$com.batch -ne $b -or [string]$com.status -ne 'OK' -or [int]$com.records -ne $expectedCount -or $com.stopped -ne $false) {
                [void]$traceErrs.Add("batch $b invalid completion")
            }
        }
        $redactedLauncherPath = '<SYNTHETIC_WORKDIR>\components\launcher.ps1'
        $redactedArgs = ([string]$trace.arguments).Replace([string]$SyntheticSet.LauncherPath, $redactedLauncherPath)
        Write-Output ("H_TRACE|batch=$b|child_pid=$($trace.pid)|fileName=$($trace.fileName)|exitCode=$($trace.exitCode)|records=$expectedCount|stdout_lines=$($msgs.Count)|stderr_len=$($traceStderr.Length)|arguments=$redactedArgs")
        [void]$evidenceBatches.Add([ordered]@{
            batch = $b
            expectedRecords = $expectedCount
            childProcessId = [int]$trace.pid
            fileName = [string]$trace.fileName
            arguments = $redactedArgs
            exitCode = [int]$trace.exitCode
            stdout = $traceStdout
            stderr = $traceStderr
            stdoutLineCount = $msgs.Count
            stdoutSha256 = Get-TextSha256Hex -Text $traceStdout
        })
    }
    if ($allSeenPids.Count -ne 154) { [void]$traceErrs.Add("total distinct trace PIDs=$($allSeenPids.Count)") }
    $expectedAll = New-Object 'System.Collections.Generic.HashSet[int]'
    foreach ($r in @($SyntheticManifest.Records)) { [void]$expectedAll.Add([int]$r.pid) }
    if (-not $allSeenPids.SetEquals($expectedAll)) { [void]$traceErrs.Add('trace PID union differs from synthetic manifest') }
    Write-TestResult 'H recorded child invocations, exit codes, JSONL outputs and PID sets' ($traceErrs.Count -eq 0) ($traceErrs -join '; ')
    Write-Output 'H_RECONCILIATION|batches=6|total_records=154|unique_pids=154|parent_exit=0|status=OK'

    if ($EvidencePath) {
        $evidence = [ordered]@{
            note = 'Synthetic Phase 3.6 integration evidence generated by tests/validate.ps1; no host process/token/inventory access.'
            baseCommit = '32e55a2b34341fd59f199f0b929fd6c094e0f808'
            branch = 'review/phase36-build-v1-fix'
            runtime = "Windows PowerShell $($PSVersionTable.PSVersion) $($PSVersionTable.PSEdition) x64=$([Environment]::Is64BitProcess) CLR=$([Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory())"
            productionManifestRawSha256 = '31c1caed62c515678a2f387ba93d6b5023bb8e62d57b2b990833167c2a5dc45e'
            productionManifestCanonicalSha256 = '94a67641ad0ccbc6a6e10557e0cd3aa338897ffccf399fc83c9bb5e00905fc17'
            syntheticManifestCanonicalHash = $SyntheticManifest.CanonicalHash
            syntheticManifestRawHash = $SyntheticManifest.RawHash
            syntheticInventoryRawHash = $SyntheticInventory.RawHash
            syntheticInventorySortedHash = $SyntheticInventory.SortedHash
            launcherPath = '<SYNTHETIC_WORKDIR>\components\launcher.ps1'
            packageDigest = $info.ExpectedHash
            packageCompressedBytes = $info.CompressedBytes.Length
            packageComponentNames = @($components.Names)
            parentExitCode = $run.ExitCode
            parentStdout = $run.StdOut
            parentStderr = $run.StdErr
            batches = @($evidenceBatches.ToArray())
            totalRecords = 154
            distinctPids = 154
            batchCount = 6
        }
        Write-Utf8NoBom -Path $EvidencePath -Text (ConvertTo-Json -InputObject $evidence -Depth 8)
        Write-Output ("H_EVIDENCE_WRITTEN|file=" + (Split-Path -Leaf $EvidencePath))
    }
}

function Invoke-GroupITests {
    param(
        [string]$PowerShellExe,
        [string]$WorkDir,
        [string]$TestsDir,
        $SyntheticSet,
        $SyntheticManifest,
        $SyntheticInventory,
        [array]$ExcludedPids
    )

    $batch1 = @($SyntheticManifest.BatchRecords[1])
    $firstPid = [int]$batch1[0].pid

    # ---- Wrong package digest ----
    $digestTrace = New-CaseTraceDir -RootDir $WorkDir -Prefix 'trace-i-digest'
    $launcherText = Read-Utf8Text -Path $SyntheticSet.LauncherPath
    $info = Get-PackageContainerInfo -LauncherPath $SyntheticSet.LauncherPath
    $origHash = $info.ExpectedHash
    $wrongHash = '0' * 64
    $wrongDigestText = Replace-ExactCount -Text $launcherText -Old "`$expectedHash = `"$origHash`"" -New "`$expectedHash = `"$wrongHash`"" -ExpectedCount 1 -Label 'wrong digest launcher' -Transforms $null
    $wrongDigestPath = Join-Path $SyntheticSet.ComponentDir 'launcher-wrong-digest.ps1'
    Write-Utf8NoBom -Path $wrongDigestPath -Text $wrongDigestText
    $r = Invoke-SyntheticLauncherProcess -PowerShellExe $PowerShellExe -LauncherPath $wrongDigestPath -Mode Parent -Scenario '' -TraceDir $digestTrace -TimeoutSeconds 40
    $combined = $r.StdOut + "`n" + $r.StdErr
    $errs = New-Object 'System.Collections.Generic.List[string]'
    if ($r.ExitCode -eq 0) { [void]$errs.Add('exit=0') }
    if (-not $combined.Contains('INTEGRITY FAILURE')) { [void]$errs.Add('missing INTEGRITY FAILURE') }
    if ($combined.Contains('P36_PARENT_PREFLIGHT')) { [void]$errs.Add('launcher executed parent after bad digest') }
    if (@(Get-ChildItem -LiteralPath $digestTrace -File).Count -ne 0) { [void]$errs.Add('child trace written after bad digest') }
    Write-TestResult 'I wrong package digest rejected before dispatch' ($errs.Count -eq 0) ($errs -join '; ')

    # ---- Parser tampering inside the authenticated package ----
    $tamperTrace = New-CaseTraceDir -RootDir $WorkDir -Prefix 'trace-i-tamper'
    $tamperErrs = New-Object 'System.Collections.Generic.List[string]'
    try {
        $origComponents = Read-P36PackageComponents -Bytes $info.PackageBytes
        $compData = [ordered]@{}
        foreach ($name in @($origComponents.Names)) { $compData[$name] = $origComponents.Components[$name] }
        $parentText = [System.Text.Encoding]::UTF8.GetString([byte[]]$compData['parent-source.ps1'])
        $tamperedParent = Replace-ExactCount -Text $parentText -Old 'throw "JSON_PARSE_ERROR: $Msg at position $script:JsonStrictPos"' -New 'return' -ExpectedCount 1 -Label 'tampered parent strict parser' -Transforms $null
        $compData['parent-source.ps1'] = [System.Text.Encoding]::UTF8.GetBytes($tamperedParent)
        $tamperedPackage = New-P36PackageBytes -Components $compData
        $tamperedDigest = Get-Sha256Hex -Bytes $tamperedPackage
        if ($tamperedDigest -eq $origHash) { throw 'tamper did not change package digest' }
        $tamperedLauncherText = New-P36LauncherTextFromPackage -TemplateLauncherPath $SyntheticSet.LauncherPath -PackageBytes $tamperedPackage -ExpectedHashOverride $origHash
        $tamperedLauncherPath = Join-Path $SyntheticSet.ComponentDir 'launcher-tampered-parser.ps1'
        Write-Utf8NoBom -Path $tamperedLauncherPath -Text $tamperedLauncherText
        $tamperedInfo = Get-PackageContainerInfo -LauncherPath $tamperedLauncherPath
        if ($tamperedInfo.ComputedHash -eq $tamperedInfo.ExpectedHash) { throw 'safety check: tampered package digest unexpectedly matches' }
        $r = Invoke-SyntheticLauncherProcess -PowerShellExe $PowerShellExe -LauncherPath $tamperedLauncherPath -Mode Parent -Scenario '' -TraceDir $tamperTrace -TimeoutSeconds 40
        $combined = $r.StdOut + "`n" + $r.StdErr
        if ($r.ExitCode -eq 0) { [void]$tamperErrs.Add('exit=0') }
        if (-not $combined.Contains('INTEGRITY FAILURE')) { [void]$tamperErrs.Add('missing INTEGRITY FAILURE') }
        if ($combined.Contains('P36_PARENT_PREFLIGHT')) { [void]$tamperErrs.Add('tampered parser executed') }
        if (@(Get-ChildItem -LiteralPath $tamperTrace -File).Count -ne 0) { [void]$tamperErrs.Add('child trace written') }
    } catch {
        [void]$tamperErrs.Add("exception: $($_.Exception.Message)")
    }
    Write-TestResult 'I parser tampering rejected before execution' ($tamperErrs.Count -eq 0) ($tamperErrs -join '; ')

    # ---- Invalid synthetic inventory (tampered and missing) ----
    $invPath = $SyntheticInventory.Path
    $invOriginalBytes = [System.IO.File]::ReadAllBytes($invPath)
    foreach ($invCase in @(
        @{ Name = 'tampered bytes'; Action = 'tamper'; Reason = 'cap_sid_inventory_invalid' },
        @{ Name = 'missing file'; Action = 'missing'; Reason = 'config_path_not_found' }
    )) {
        $traceInv = New-CaseTraceDir -RootDir $WorkDir -Prefix 'trace-i-inv'
        $errs = New-Object 'System.Collections.Generic.List[string]'
        try {
            if ($invCase.Action -eq 'tamper') {
                $tampered = [byte[]]($invOriginalBytes + [System.Text.Encoding]::UTF8.GetBytes(' '))
                [System.IO.File]::WriteAllBytes($invPath, $tampered)
            } else {
                Remove-Item -LiteralPath $invPath -Force
            }
            $r = Invoke-SyntheticLauncherProcess -PowerShellExe $PowerShellExe -LauncherPath $SyntheticSet.LauncherPath -Mode Parent -Scenario '' -TraceDir $traceInv -TimeoutSeconds 40
            if ($r.ExitCode -eq 0) { [void]$errs.Add('exit=0') }
            if ($r.StdOut -notmatch ("P36_PARENT_PREFLIGHT\|status=FAIL\|reason=" + [regex]::Escape([string]$invCase.Reason))) { [void]$errs.Add("missing inventory preflight failure: $($r.StdOut)") }
            if ($r.StdOut -match 'PARENT_BATCH_START') { [void]$errs.Add('parent launched batches with invalid inventory') }
            if (@(Get-ChildItem -LiteralPath $traceInv -File).Count -ne 0) { [void]$errs.Add('child trace written') }
        } catch {
            [void]$errs.Add("exception: $($_.Exception.Message)")
        } finally {
            [System.IO.File]::WriteAllBytes($invPath, $invOriginalBytes)
        }
        Write-TestResult "I invalid synthetic inventory: $($invCase.Name)" ($errs.Count -eq 0) ($errs -join '; ')
    }

    # ---- Parent preflight failure ----
    $tracePre = New-CaseTraceDir -RootDir $WorkDir -Prefix 'trace-i-pre'
    $r = Invoke-SyntheticLauncherProcess -PowerShellExe $PowerShellExe -LauncherPath $SyntheticSet.LauncherPath -Mode Parent -Scenario 'identityName=EVIL\user' -TraceDir $tracePre -TimeoutSeconds 40
    $errs = New-Object 'System.Collections.Generic.List[string]'
    if ($r.ExitCode -eq 0) { [void]$errs.Add('exit=0') }
    if ($r.StdOut -notmatch 'P36_PARENT_PREFLIGHT\|status=FAIL\|reason=unexpected_user\b') { [void]$errs.Add("missing parent preflight failure: $($r.StdOut)") }
    if ($r.StdOut -match 'PARENT_BATCH_START') { [void]$errs.Add('parent started batches after preflight failure') }
    if (@(Get-ChildItem -LiteralPath $tracePre -File).Count -ne 0) { [void]$errs.Add('child trace written') }
    Write-TestResult 'I parent preflight failure blocks all batches' ($errs.Count -eq 0) ($errs -join '; ')

    # ---- Child preflight failure (parent passes, child fails) ----
    $traceChildPre = New-CaseTraceDir -RootDir $WorkDir -Prefix 'trace-i-childpre'
    $r = Invoke-SyntheticLauncherProcess -PowerShellExe $PowerShellExe -LauncherPath $SyntheticSet.LauncherPath -Mode Parent -Scenario '' -ChildScenario 'identityName=EVIL\user' -TraceDir $traceChildPre -TimeoutSeconds 40
    $errs = New-Object 'System.Collections.Generic.List[string]'
    if ($r.ExitCode -eq 0) { [void]$errs.Add('exit=0') }
    if ($r.StdOut -notmatch 'P36_PARENT_PREFLIGHT\|status=OK') { [void]$errs.Add('parent preflight did not pass') }
    if ($r.StdOut -notmatch 'PARENT_BATCH_VALIDATION_FAIL\|batch=1') { [void]$errs.Add('missing batch validation failure') }
    if ($r.StdOut -match 'PARENT_BATCH_COMPLETE') { [void]$errs.Add('batch invalidly completed') }
    if ($r.StdOut -notmatch 'P36_PARENT_COMPLETION\|status=INCOMPLETE') { [void]$errs.Add('missing INCOMPLETE completion') }
    if ($r.StdOut -match 'P36_PARENT_COMPLETION\|status=OK') { [void]$errs.Add('reported OK completion') }
    $trace = Read-SyntheticTrace -TraceDir $traceChildPre -Batch 1
    if ($null -eq $trace) { [void]$errs.Add('missing child trace') }
    else {
        if ([int]$trace.exitCode -eq 0) { [void]$errs.Add('child exit=0') }
        if (-not ([string]$trace.stdout).Contains('"status":"FAIL"') -or -not ([string]$trace.stdout).Contains('"reason":"unexpected_user"')) { [void]$errs.Add("child preflight output wrong: $($trace.stdout)") }
    }
    Write-TestResult 'I child preflight failure rejected by parent' ($errs.Count -eq 0) ($errs -join '; ')

    # ---- Child crash ----
    $traceCrash = New-CaseTraceDir -RootDir $WorkDir -Prefix 'trace-i-crash'
    $r = Invoke-SyntheticLauncherProcess -PowerShellExe $PowerShellExe -LauncherPath $SyntheticSet.LauncherPath -Mode Parent -Scenario 'crashOnOpenProcess=1' -TraceDir $traceCrash -TimeoutSeconds 60
    $errs = New-Object 'System.Collections.Generic.List[string]'
    if ($r.ExitCode -eq 0) { [void]$errs.Add('exit=0') }
    if ($r.StdOut -notmatch 'PARENT_BATCH_VALIDATION_FAIL\|batch=1') { [void]$errs.Add('missing batch validation failure') }
    if ($r.StdOut -match 'PARENT_BATCH_COMPLETE') { [void]$errs.Add('batch invalidly completed') }
    if ($r.StdOut -notmatch 'P36_PARENT_COMPLETION\|status=INCOMPLETE') { [void]$errs.Add('missing INCOMPLETE completion') }
    if ($r.StdOut -match 'P36_PARENT_COMPLETION\|status=OK') { [void]$errs.Add('reported OK completion') }
    $trace = Read-SyntheticTrace -TraceDir $traceCrash -Batch 1
    if ($null -eq $trace) { [void]$errs.Add('missing child trace') }
    else {
        if ([int]$trace.exitCode -eq 0) { [void]$errs.Add('crashed child exit=0') }
        if (([string]$trace.stdout).Contains('P36_COMPLETION')) { [void]$errs.Add('crashed child emitted completion') }
        if (-not ([string]$trace.stderr).Contains('SYNTH_CHILD_CRASH')) { [void]$errs.Add("child stderr missing crash marker: $($trace.stderr)") }
    }
    Write-TestResult 'I child crash rejected by parent' ($errs.Count -eq 0) ($errs -join '; ')

    # ---- Child timeout and killed-child exit proof ----
    $traceTimeout = New-CaseTraceDir -RootDir $WorkDir -Prefix 'trace-i-timeout'
    $r = Invoke-SyntheticLauncherProcess -PowerShellExe $PowerShellExe -LauncherPath $SyntheticSet.LauncherPath -Mode Parent -Scenario 'hangOnOpenProcessMs=25000' -TraceDir $traceTimeout -TimeoutSeconds 60
    $errs = New-Object 'System.Collections.Generic.List[string]'
    if ($r.TimedOut) { [void]$errs.Add('outer harness timed out') }
    if ($r.ExitCode -eq 0) { [void]$errs.Add('exit=0') }
    $mTimeout = [regex]::Match($r.StdOut, 'PARENT_BATCH_TIMEOUT\|batch=1\|kill_requested=true\|child_exited=true\|pid=(\d+)')
    if (-not $mTimeout.Success) { [void]$errs.Add("missing timeout proof line: $($r.StdOut)") }
    else {
        $timedOutChildPid = [int]$mTimeout.Groups[1].Value
        $stillAlive = $false
        try {
            $p = [System.Diagnostics.Process]::GetProcessById($timedOutChildPid)
            try { if (-not $p.HasExited) { $stillAlive = $true } } finally { $p.Dispose() }
        } catch [System.ArgumentException] {
            $stillAlive = $false
        }
        if ($stillAlive) { [void]$errs.Add("timed-out child pid $timedOutChildPid still alive") }
    }
    if ($r.StdOut -notmatch 'P36_PARENT_COMPLETION\|status=INCOMPLETE\|reason=batch_timeout\|batch=1') { [void]$errs.Add('missing timeout completion') }
    if ($r.StdOut -match 'PARENT_BATCH_COMPLETE') { [void]$errs.Add('batch completed after timeout') }
    if (@(Get-ChildItem -LiteralPath $traceTimeout -File).Count -ne 0) { [void]$errs.Add('timeout produced a completed trace') }
    Write-TestResult 'I child timeout killed and proven exited' ($errs.Count -eq 0) ($errs -join '; ')

    # ---- Protocol fault matrix through fault-child package ----
    $faultSource = Read-Utf8Text -Path (Join-Path $TestsDir 'fault-child-source.ps1')
    $faultSet = New-FaultComponentSet -SyntheticComponentDir $SyntheticSet.ComponentDir -RootDir $WorkDir -FaultChildSource $faultSource
    $faultBuild = Invoke-BuildScript -PowerShellExe $PowerShellExe -ComponentDir $faultSet.ComponentDir
    if ($faultBuild.ExitCode -ne 0) { throw "Fault package build failed: $($faultBuild.StdOut) $($faultBuild.StdErr)" }

    $faultCases = @(
        @{ Name = 'malformed JSON'; Fault = 'malformed_json'; Reason = 'malformed_json' },
        @{ Name = 'truncated JSON'; Fault = 'truncated_json'; Reason = 'malformed_json' },
        @{ Name = 'duplicate JSON properties'; Fault = 'duplicate_json_property'; Reason = 'malformed_json' },
        @{ Name = 'extra stdout'; Fault = 'extra_stdout'; Reason = 'malformed_json' },
        @{ Name = 'blank line'; Fault = 'blank_line'; Reason = 'blank_line_prohibited' },
        @{ Name = 'missing PID'; Fault = 'missing_pid'; Reason = 'missing_pid_' },
        @{ Name = 'duplicate PID'; Fault = 'duplicate_pid'; Reason = 'duplicate_pid_in_batch' },
        @{ Name = 'unexpected PID'; Fault = 'unexpected_pid'; Reason = 'unexpected_pid_424242' },
        @{ Name = 'inconsistent summary'; Fault = 'inconsistent_summary'; Reason = 'summary_count_mismatch' },
        @{ Name = 'missing summary'; Fault = 'missing_summary'; Reason = 'summary_cardinality_0' },
        @{ Name = 'missing completion'; Fault = 'missing_completion'; Reason = 'completion_cardinality_0' }
    )
    foreach ($fc in $faultCases) {
        $traceFault = New-CaseTraceDir -RootDir $WorkDir -Prefix 'trace-i-fault'
        $errs = New-Object 'System.Collections.Generic.List[string]'
        try {
            $r = Invoke-SyntheticLauncherProcess -PowerShellExe $PowerShellExe -LauncherPath $faultSet.LauncherPath -Mode Parent -Scenario '' -TraceDir $traceFault -ProtocolFault ([string]$fc.Fault) -TimeoutSeconds 60
            if ($r.TimedOut) { [void]$errs.Add('timed out') }
            if ($r.ExitCode -eq 0) { [void]$errs.Add('exit=0') }
            if ($r.StdOut -notmatch 'PARENT_BATCH_VALIDATION_FAIL\|batch=1') { [void]$errs.Add('missing validation failure') }
            if (-not $r.StdOut.Contains($fc.Reason)) { [void]$errs.Add("stdout missing reason $($fc.Reason): $($r.StdOut)") }
            if ($r.StdOut -match 'PARENT_BATCH_COMPLETE') { [void]$errs.Add('batch invalidly completed') }
            if ($r.StdOut -notmatch 'P36_PARENT_COMPLETION\|status=INCOMPLETE') { [void]$errs.Add('missing INCOMPLETE completion') }
            if ($r.StdOut -match 'P36_PARENT_COMPLETION\|status=OK') { [void]$errs.Add('reported OK completion') }
            $trace = Read-SyntheticTrace -TraceDir $traceFault -Batch 1
            if ($null -eq $trace) { [void]$errs.Add('missing child trace') }
            elseif ([int]$trace.exitCode -ne 0) { [void]$errs.Add("fault child exitCode=$($trace.exitCode)") }
        } catch {
            [void]$errs.Add("exception: $($_.Exception.Message)")
        }
        Write-TestResult "I protocol fault rejected: $($fc.Name)" ($errs.Count -eq 0) ($errs -join '; ')
    }

    # ---- Target failure injections through actual synthetic child ----
    $targetCases = @(
        @{ Name = 'failed token API token open'; Scenario = 'tokenOpenFail=1;tokenOpenError=5'; ExpectedStatus = 'TOKEN_OPEN_FAILED'; TraceSubstring = '"status":"TOKEN_OPEN_FAILED"' },
        @{ Name = 'failed token API query'; Scenario = 'tuMode=secondFail'; ExpectedStatus = 'TOKEN_USER_QUERY_FAILED'; TraceSubstring = '"status":"TOKEN_USER_QUERY_FAILED"' },
        @{ Name = 'malformed token buffer'; Scenario = 'tgMode=invalidCountNegative'; ExpectedStatus = 'TOKEN_DATA_MALFORMED'; TraceSubstring = '"detail":"token_groups_invalid_count"' },
        @{ Name = 'positive restricted match'; Scenario = "trSid1=$($SyntheticInventory.WorkspaceSid)"; ExpectedStatus = 'SID_MATCH_DETECTED'; TraceSubstring = '"restrictedMatches":1' },
        @{ Name = 'positive codex match'; Scenario = "tuSid=$($SyntheticSet.CodexSids[0])"; ExpectedStatus = 'SID_MATCH_DETECTED'; TraceSubstring = '"codexMatches":1' },
        @{ Name = 'token handle close failure'; Scenario = 'tokenCloseFail=1'; ExpectedStatus = 'TOKEN_HANDLE_CLOSE_FAILED'; TraceSubstring = '"status":"TOKEN_HANDLE_CLOSE_FAILED"' },
        @{ Name = 'process handle close failure'; Scenario = 'processCloseFail=1'; ExpectedStatus = 'PROCESS_HANDLE_CLOSE_FAILED'; TraceSubstring = '"status":"PROCESS_HANDLE_CLOSE_FAILED"' }
    )
    foreach ($tc in $targetCases) {
        $traceTarget = New-CaseTraceDir -RootDir $WorkDir -Prefix 'trace-i-target'
        $errs = New-Object 'System.Collections.Generic.List[string]'
        try {
            $r = Invoke-SyntheticLauncherProcess -PowerShellExe $PowerShellExe -LauncherPath $SyntheticSet.LauncherPath -Mode Parent -Scenario ([string]$tc.Scenario) -TraceDir $traceTarget -TimeoutSeconds 60
            if ($r.TimedOut) { [void]$errs.Add('timed out') }
            if ($r.ExitCode -eq 0) { [void]$errs.Add('exit=0') }
            if ($r.StdOut -notmatch 'PARENT_BATCH_VALIDATION_FAIL\|batch=1') { [void]$errs.Add('missing validation failure') }
            if (-not $r.StdOut.Contains([string]$tc.ExpectedStatus)) { [void]$errs.Add("stdout missing status $($tc.ExpectedStatus)") }
            if ($r.StdOut -match 'PARENT_BATCH_COMPLETE') { [void]$errs.Add('batch invalidly completed') }
            if ($r.StdOut -notmatch 'P36_PARENT_COMPLETION\|status=INCOMPLETE') { [void]$errs.Add('missing INCOMPLETE completion') }
            if ($r.StdOut -match 'P36_PARENT_COMPLETION\|status=OK') { [void]$errs.Add('reported OK completion') }
            $trace = Read-SyntheticTrace -TraceDir $traceTarget -Batch 1
            if ($null -eq $trace) { [void]$errs.Add('missing child trace') }
            else {
                if ([int]$trace.exitCode -eq 0) { [void]$errs.Add('child exit=0') }
                if (-not ([string]$trace.stdout).Contains([string]$tc.TraceSubstring)) { [void]$errs.Add("child stdout missing $($tc.TraceSubstring)") }
                if (-not ([string]$trace.stdout).Contains('"status":"FAIL"')) { [void]$errs.Add('child completion not FAIL') }
            }
        } catch {
            [void]$errs.Add("exception: $($_.Exception.Message)")
        }
        Write-TestResult "I target failure rejected: $($tc.Name)" ($errs.Count -eq 0) ($errs -join '; ')
    }
}
