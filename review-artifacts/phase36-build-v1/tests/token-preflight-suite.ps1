# tests/token-preflight-suite.ps1 - Groups E and F token-buffer parsing and
# synthetic caller-preflight matrices. Uses only fake P36Interop and the
# transformed synthetic child helper functions extracted from the authenticated
# synthetic package. No real process, token, or SID native call is made.

function Initialize-P36FakeInterop {
    param([string]$FakeInteropPath)
    if (-not ('P36Interop' -as [type])) {
        Add-Type -Path $FakeInteropPath -ErrorAction Stop
    }
    [P36Interop]::ResetFromEnvironment()
}

function New-P36SyntheticToken {
    param([bool]$Preflight = $false, [int]$TargetPid = 55001)
    $tok = [IntPtr]::Zero
    if ($Preflight) {
        $ph = [P36Interop]::GetSyntheticCurrentProcessHandle()
        $opened = [P36Interop]::OpenProcessToken($ph, 0x0008, [ref]$tok)
    } else {
        $ph = [P36Interop]::OpenProcess(0x1000, $false, $TargetPid)
        if ($ph -eq [IntPtr]::Zero) { return [IntPtr]::Zero }
        $opened = [P36Interop]::OpenProcessToken($ph, 0x0008, [ref]$tok)
    }
    if (-not $opened -or $tok -eq [IntPtr]::Zero) { return [IntPtr]::Zero }
    return $tok
}

function Get-P36TokenModeScenario {
    param([int]$InfoClass, [string]$Mode)
    switch ($InfoClass) {
        1 { return "tuMode=$Mode" }
        2 { return "tgMode=$Mode" }
        11 { return "trMode=$Mode" }
        3 { return "prePrivMode=$Mode" }
        default { throw "Unsupported token info class $InfoClass" }
    }
}

function Invoke-P36TokenParseCase {
    param([int]$InfoClass, [string]$Mode, [string]$ExtraScenario = '')
    $scenario = Get-P36TokenModeScenario -InfoClass $InfoClass -Mode $Mode
    if ($ExtraScenario) { $scenario = $scenario + ';' + $ExtraScenario }
    $env:P36_SYNTH_SCENARIO = $scenario
    [P36Interop]::ResetFromEnvironment()
    $tok = New-P36SyntheticToken -Preflight $false -TargetPid 55001
    if ($tok -eq [IntPtr]::Zero) {
        return [ordered]@{ QueryOk = $false; QueryReason = 'synthetic_token_creation_failed'; ParseOk = $false; ParseReason = ''; Sid = $null; Entries = @() }
    }
    $q = Get-SizedTokenBuffer -TokenHandle $tok -InfoClass $InfoClass -ReasonPrefix 'test'
    if (-not $q.Ok) {
        return [ordered]@{ QueryOk = $false; QueryReason = $q.Reason; ParseOk = $false; ParseReason = ''; Sid = $null; Entries = @() }
    }
    $parseOk = $false
    $parseReason = ''
    $sid = $null
    $entries = @()
    try {
        if ($InfoClass -eq 1) {
            $p = ConvertFrom-SingleSidBuffer -Buffer $q.Buffer -Returned $q.Returned
            $parseOk = [bool]$p.Ok
            if ($parseOk) { $sid = [string]$p.Sid } else { $parseReason = [string]$p.Reason }
        } elseif ($InfoClass -eq 2 -or $InfoClass -eq 11) {
            $p = ConvertFrom-SidArrayBuffer -Buffer $q.Buffer -Returned $q.Returned
            $parseOk = [bool]$p.Ok
            if ($parseOk) { $entries = @($p.Entries) } else { $parseReason = [string]$p.Reason }
        } elseif ($InfoClass -eq 3) {
            $p = ConvertFrom-PrivilegeBuffer -Buffer $q.Buffer -Returned $q.Returned
            $parseOk = [bool]$p.Ok
            if ($parseOk) { $entries = @($p.Entries) } else { $parseReason = [string]$p.Reason }
        } else {
            $parseReason = 'unsupported_info_class'
        }
    } catch {
        $parseOk = $false
        $parseReason = 'parser_exception:' + $_.Exception.Message
    } finally {
        if ($q.Buffer -ne [IntPtr]::Zero) {
            [System.Runtime.InteropServices.Marshal]::FreeHGlobal($q.Buffer)
        }
    }
    return [ordered]@{
        QueryOk = $true
        QueryReason = 'OK'
        ParseOk = $parseOk
        ParseReason = $parseReason
        Sid = $sid
        Entries = @($entries)
    }
}

function Invoke-GroupETests {
    $failures = New-Object System.Collections.Generic.List[string]

    $r = Invoke-P36TokenParseCase -InfoClass 1 -Mode 'ok'
    $ok = $r.QueryOk -and $r.ParseOk -and $r.Sid -eq 'S-1-5-21-770000001-770000002-770000003-2001'
    Write-TestResult 'E token parser TokenUser valid' $ok ("Query=$($r.QueryOk)/$($r.QueryReason) Parse=$($r.ParseOk)/$($r.ParseReason) Sid=$($r.Sid)")

    $tuMalformed = @(
        'unexpectedSizingError', 'zeroSize', 'negativeSize', 'sizingFirstOk', 'secondFail',
        'returnedTooLarge', 'returnedZero', 'truncatedHeader', 'invalidSidPtr',
        'sidOutsideBuffer', 'sidTruncatedInBuffer', 'badRevision', 'badSubAuthCount', 'sidConversionFail'
    )
    foreach ($mode in $tuMalformed) {
        $r = Invoke-P36TokenParseCase -InfoClass 1 -Mode $mode
        $failedClosed = -not ($r.QueryOk -and $r.ParseOk)
        Write-TestResult "E TokenUser malformed fails closed: $mode" $failedClosed ("Query=$($r.QueryOk)/$($r.QueryReason) Parse=$($r.ParseOk)/$($r.ParseReason)")
    }

    foreach ($spec in @(
        @{ Mode = 'zero'; Count = 0; Sids = @() },
        @{ Mode = 'one'; Count = 1; Sids = @('S-1-5-21-770000001-770000002-770000003-2101') },
        @{ Mode = 'multi'; Count = 3; Sids = @('S-1-5-21-770000001-770000002-770000003-2101', 'S-1-5-21-770000001-770000002-770000003-2102', 'S-1-5-21-770000001-770000002-770000003-2103') }
    )) {
        $r = Invoke-P36TokenParseCase -InfoClass 2 -Mode $spec.Mode
        $actualSids = @($r.Entries | ForEach-Object { $_.Sid })
        $sameSids = ($actualSids.Count -eq $spec.Sids.Count)
        if ($sameSids) {
            for ($i = 0; $i -lt $spec.Sids.Count; $i++) {
                if ($actualSids[$i] -ne $spec.Sids[$i]) { $sameSids = $false }
            }
        }
        $ok = $r.QueryOk -and $r.ParseOk -and ($r.Entries.Count -eq $spec.Count) -and $sameSids
        Write-TestResult "E token parser TokenGroups valid: $($spec.Mode)" $ok ("Query=$($r.QueryOk)/$($r.QueryReason) Parse=$($r.ParseOk)/$($r.ParseReason) Count=$($r.Entries.Count) Sids=$($actualSids -join ',')")
    }

    $arrayMalformed = @(
        'unexpectedSizingError', 'zeroSize', 'negativeSize', 'sizingFirstOk', 'secondFail',
        'returnedTooLarge', 'returnedZero', 'truncatedHeader', 'invalidCountNegative',
        'invalidCountTooLarge', 'truncatedEntries', 'truncatedEntry', 'invalidSidPointer',
        'sidOutsideBuffer', 'sidTruncatedInBuffer', 'badRevision', 'badSubAuthCount', 'sidConversionFail'
    )
    foreach ($mode in $arrayMalformed) {
        $r = Invoke-P36TokenParseCase -InfoClass 2 -Mode $mode
        $failedClosed = -not ($r.QueryOk -and $r.ParseOk)
        Write-TestResult "E TokenGroups malformed fails closed: $mode" $failedClosed ("Query=$($r.QueryOk)/$($r.QueryReason) Parse=$($r.ParseOk)/$($r.ParseReason)")
    }

    foreach ($spec in @(
        @{ Mode = 'zero'; Count = 0; Sids = @() },
        @{ Mode = 'one'; Count = 1; Sids = @('S-1-5-21-770000001-770000002-770000003-2201') },
        @{ Mode = 'multi'; Count = 3; Sids = @('S-1-5-21-770000001-770000002-770000003-2201', 'S-1-5-21-770000001-770000002-770000003-2202', 'S-1-5-21-770000001-770000002-770000003-2203') }
    )) {
        $r = Invoke-P36TokenParseCase -InfoClass 11 -Mode $spec.Mode
        $actualSids = @($r.Entries | ForEach-Object { $_.Sid })
        $sameSids = ($actualSids.Count -eq $spec.Sids.Count)
        if ($sameSids) {
            for ($i = 0; $i -lt $spec.Sids.Count; $i++) {
                if ($actualSids[$i] -ne $spec.Sids[$i]) { $sameSids = $false }
            }
        }
        $ok = $r.QueryOk -and $r.ParseOk -and ($r.Entries.Count -eq $spec.Count) -and $sameSids
        Write-TestResult "E token parser TokenRestrictedSids valid: $($spec.Mode)" $ok ("Query=$($r.QueryOk)/$($r.QueryReason) Parse=$($r.ParseOk)/$($r.ParseReason) Count=$($r.Entries.Count) Sids=$($actualSids -join ',')")
    }

    foreach ($mode in $arrayMalformed) {
        $r = Invoke-P36TokenParseCase -InfoClass 11 -Mode $mode
        $failedClosed = -not ($r.QueryOk -and $r.ParseOk)
        Write-TestResult "E TokenRestrictedSids malformed fails closed: $mode" $failedClosed ("Query=$($r.QueryOk)/$($r.QueryReason) Parse=$($r.ParseOk)/$($r.ParseReason)")
    }

    $r = Invoke-P36TokenParseCase -InfoClass 3 -Mode 'zero'
    $ok = $r.QueryOk -and $r.ParseOk -and $r.Entries.Count -eq 0
    Write-TestResult 'E token parser TokenPrivileges valid empty' $ok ("Query=$($r.QueryOk)/$($r.QueryReason) Parse=$($r.ParseOk)/$($r.ParseReason) Count=$($r.Entries.Count)")

    $r = Invoke-P36TokenParseCase -InfoClass 3 -Mode 'ok'
    $ok = $r.QueryOk -and $r.ParseOk -and $r.Entries.Count -eq 1 -and $r.Entries[0].LowPart -eq 20 -and $r.Entries[0].HighPart -eq 0 -and ($r.Entries[0].Attributes -band 2) -ne 0
    Write-TestResult 'E token parser TokenPrivileges valid SeDebug enabled' $ok ("Query=$($r.QueryOk)/$($r.QueryReason) Parse=$($r.ParseOk)/$($r.ParseReason) Count=$($r.Entries.Count)")

    $r = Invoke-P36TokenParseCase -InfoClass 3 -Mode 'multi'
    $hasDebug = $false
    foreach ($e in $r.Entries) {
        if ($e.LowPart -eq 20 -and ($e.Attributes -band 2) -ne 0) { $hasDebug = $true }
    }
    $ok = $r.QueryOk -and $r.ParseOk -and $r.Entries.Count -eq 3 -and $hasDebug
    Write-TestResult 'E token parser TokenPrivileges valid multi' $ok ("Query=$($r.QueryOk)/$($r.QueryReason) Parse=$($r.ParseOk)/$($r.ParseReason) Count=$($r.Entries.Count)")

    $privMalformed = @(
        'unexpectedSizingError', 'zeroSize', 'negativeSize', 'sizingFirstOk', 'secondFail',
        'returnedTooLarge', 'returnedZero', 'truncatedHeader', 'invalidCountNegative',
        'invalidCountTooLarge', 'truncatedEntry'
    )
    foreach ($mode in $privMalformed) {
        $r = Invoke-P36TokenParseCase -InfoClass 3 -Mode $mode
        $failedClosed = -not ($r.QueryOk -and $r.ParseOk)
        Write-TestResult "E TokenPrivileges malformed fails closed: $mode" $failedClosed ("Query=$($r.QueryOk)/$($r.QueryReason) Parse=$($r.ParseOk)/$($r.ParseReason)")
    }
}

function Invoke-GroupFTests {
    param($Config)

    $cases = @(
        @{ Name = 'valid synthetic identity/token'; Scenario = ''; ExpectOk = $true; Reason = 'OK' },
        @{ Name = 'wrong user'; Scenario = 'identityName=SYNTH\wrong'; ExpectOk = $false; Reason = 'unexpected_user' },
        @{ Name = 'wrong user SID'; Scenario = 'identitySid=S-1-5-21-880000001-880000002-880000003-9999'; ExpectOk = $false; Reason = 'unexpected_sid' },
        @{ Name = 'token open failed'; Scenario = 'preflightOpenTokenFail=1'; ExpectOk = $false; Reason = 'token_open_failed' },
        @{ Name = 'wrong elevation type'; Scenario = 'elevationValue=1'; ExpectOk = $false; Reason = 'elevation_type_1' },
        @{ Name = 'elevation query failed'; Scenario = 'elevationFail=1'; ExpectOk = $false; Reason = 'elevation_query_failed' },
        @{ Name = 'elevation returned length invalid'; Scenario = 'elevationReturned=3'; ExpectOk = $false; Reason = 'elevation_length_invalid' },
        @{ Name = 'wrong integrity SID'; Scenario = 'integritySid=S-1-16-4096'; ExpectOk = $false; Reason = 'integrity_mismatch' },
        @{ Name = 'integrity invalid SID pointer'; Scenario = 'preIntegrityMode=invalidSidPtr'; ExpectOk = $false; Reason = 'integrity_invalid_sid' },
        @{ Name = 'integrity SID outside buffer'; Scenario = 'preIntegrityMode=sidOutsideBuffer'; ExpectOk = $false; Reason = 'integrity_invalid_sid' },
        @{ Name = 'integrity truncated header'; Scenario = 'preIntegrityMode=truncatedHeader'; ExpectOk = $false; Reason = 'integrity_truncated' },
        @{ Name = 'integrity truncated SID in buffer'; Scenario = 'preIntegrityMode=sidTruncatedInBuffer'; ExpectOk = $false; Reason = 'integrity_invalid_sid' },
        @{ Name = 'integrity SID conversion failed'; Scenario = 'preIntegrityMode=sidConversionFail'; ExpectOk = $false; Reason = 'integrity_sid_conversion_failed' },
        @{ Name = 'integrity sizing unexpected error'; Scenario = 'preIntegrityMode=unexpectedSizingError'; ExpectOk = $false; Reason = 'integrity_query_failed' },
        @{ Name = 'integrity returned length too large'; Scenario = 'preIntegrityMode=returnedTooLarge'; ExpectOk = $false; Reason = 'integrity_query_failed' },
        @{ Name = 'integrity zero sizing length'; Scenario = 'preIntegrityMode=zeroSize'; ExpectOk = $false; Reason = 'integrity_query_failed' },
        @{ Name = 'missing builtin Administrators group'; Scenario = 'preGroupsMode=missingAdmin'; ExpectOk = $false; Reason = 'builtin_administrators_not_enabled' },
        @{ Name = 'disabled builtin Administrators group'; Scenario = 'preGroupsMode=disabledAdmin'; ExpectOk = $false; Reason = 'builtin_administrators_not_enabled' },
        @{ Name = 'missing local Administrators alias'; Scenario = 'preGroupsMode=missingLocal'; ExpectOk = $false; Reason = 'local_administrators_alias_not_enabled' },
        @{ Name = 'disabled local Administrators alias'; Scenario = 'preGroupsMode=disabledLocal'; ExpectOk = $false; Reason = 'local_administrators_alias_not_enabled' },
        @{ Name = 'malformed group invalid SID pointer'; Scenario = 'preGroupsMode=invalidSidPointer'; ExpectOk = $false; Reason = 'group_buffer_invalid_sid_pointer' },
        @{ Name = 'malformed group SID outside buffer'; Scenario = 'preGroupsMode=sidOutsideBuffer'; ExpectOk = $false; Reason = 'group_buffer_invalid_sid_pointer' },
        @{ Name = 'malformed group SID truncated in buffer'; Scenario = 'preGroupsMode=sidTruncatedInBuffer'; ExpectOk = $false; Reason = 'group_buffer_invalid_sid_pointer' },
        @{ Name = 'malformed group bad SID revision'; Scenario = 'preGroupsMode=badRevision'; ExpectOk = $false; Reason = 'group_buffer_invalid_sid_pointer' },
        @{ Name = 'malformed group bad SID subauthority count'; Scenario = 'preGroupsMode=badSubAuthCount'; ExpectOk = $false; Reason = 'group_buffer_invalid_sid_pointer' },
        @{ Name = 'malformed group SID conversion failed'; Scenario = 'preGroupsMode=sidConversionFail'; ExpectOk = $false; Reason = 'group_buffer_sid_conversion_failed' },
        @{ Name = 'malformed group truncated header'; Scenario = 'preGroupsMode=truncatedHeader'; ExpectOk = $false; Reason = 'group_buffer_truncated_header' },
        @{ Name = 'malformed group negative count'; Scenario = 'preGroupsMode=invalidCountNegative'; ExpectOk = $false; Reason = 'group_buffer_invalid_count' },
        @{ Name = 'malformed group huge count'; Scenario = 'preGroupsMode=invalidCountTooLarge'; ExpectOk = $false; Reason = 'group_buffer_invalid_count' },
        @{ Name = 'malformed group truncated entries'; Scenario = 'preGroupsMode=truncatedEntries'; ExpectOk = $false; Reason = 'group_buffer_truncated_entries' },
        @{ Name = 'group sizing unexpected error'; Scenario = 'preGroupsMode=unexpectedSizingError'; ExpectOk = $false; Reason = 'group_query_failed' },
        @{ Name = 'group sizing first call succeeded'; Scenario = 'preGroupsMode=sizingFirstOk'; ExpectOk = $false; Reason = 'group_query_failed' },
        @{ Name = 'group second query failed'; Scenario = 'preGroupsMode=secondFail'; ExpectOk = $false; Reason = 'group_query_failed' },
        @{ Name = 'group returned length too large'; Scenario = 'preGroupsMode=returnedTooLarge'; ExpectOk = $false; Reason = 'group_query_failed' },
        @{ Name = 'group zero sizing length'; Scenario = 'preGroupsMode=zeroSize'; ExpectOk = $false; Reason = 'group_query_failed' },
        @{ Name = 'privilege missing SeDebug'; Scenario = 'prePrivMode=missing'; ExpectOk = $false; Reason = 'se_debug_not_present' },
        @{ Name = 'privilege disabled SeDebug'; Scenario = 'prePrivMode=disabled'; ExpectOk = $false; Reason = 'se_debug_not_enabled' },
        @{ Name = 'privilege lookup failed'; Scenario = 'prePrivMode=ok;lookupFail=1'; ExpectOk = $false; Reason = 'lookup_privilege_failed' },
        @{ Name = 'privilege LUID mismatch'; Scenario = 'prePrivMode=ok;debugLuidLow=99'; ExpectOk = $false; Reason = 'se_debug_not_present' },
        @{ Name = 'privilege truncated header'; Scenario = 'prePrivMode=truncatedHeader'; ExpectOk = $false; Reason = 'privilege_buffer_truncated_header' },
        @{ Name = 'privilege negative count'; Scenario = 'prePrivMode=invalidCountNegative'; ExpectOk = $false; Reason = 'privilege_buffer_invalid_count' },
        @{ Name = 'privilege huge count'; Scenario = 'prePrivMode=invalidCountTooLarge'; ExpectOk = $false; Reason = 'privilege_buffer_invalid_count' },
        @{ Name = 'privilege truncated entry'; Scenario = 'prePrivMode=truncatedEntry'; ExpectOk = $false; Reason = 'privilege_buffer_truncated_entries' },
        @{ Name = 'privilege sizing unexpected error'; Scenario = 'prePrivMode=unexpectedSizingError'; ExpectOk = $false; Reason = 'privilege_query_failed' },
        @{ Name = 'privilege sizing first call succeeded'; Scenario = 'prePrivMode=sizingFirstOk'; ExpectOk = $false; Reason = 'privilege_query_failed' },
        @{ Name = 'privilege second query failed'; Scenario = 'prePrivMode=secondFail'; ExpectOk = $false; Reason = 'privilege_query_failed' },
        @{ Name = 'privilege returned length too large'; Scenario = 'prePrivMode=returnedTooLarge'; ExpectOk = $false; Reason = 'privilege_query_failed' },
        @{ Name = 'privilege zero sizing length'; Scenario = 'prePrivMode=zeroSize'; ExpectOk = $false; Reason = 'privilege_query_failed' },
        @{ Name = 'preflight token close failure'; Scenario = 'preflightCloseFail=1'; ExpectOk = $false; Reason = 'preflight_token_close_failed' }
    )

    $missingConfig = Test-CallerPreflight -Config $null
    $missingOk = ($missingConfig.Ok -eq $false -and $missingConfig.Reason -eq 'preflight_config_missing')
    Write-TestResult 'F synthetic preflight: null configuration rejected' $missingOk ("Ok=$($missingConfig.Ok) Reason=$($missingConfig.Reason)")

    foreach ($c in $cases) {
        $env:P36_SYNTH_SCENARIO = $c.Scenario
        [P36Interop]::ResetFromEnvironment()
        $r = $null
        try {
            $r = Test-CallerPreflight -Config $Config
        } catch {
            $r = [ordered]@{ Ok = $false; Reason = 'exception:' + $_.Exception.Message }
        }
        $ok = ($r.Ok -eq $c.ExpectOk) -and ($r.Reason -ceq $c.Reason)
        Write-TestResult "F synthetic preflight: $($c.Name)" $ok ("Ok=$($r.Ok) Reason=$($r.Reason) expected Ok=$($c.ExpectOk) Reason=$($c.Reason)")
    }
}
