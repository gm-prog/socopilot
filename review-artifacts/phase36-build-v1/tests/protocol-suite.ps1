# tests/protocol-suite.ps1 - Group C protocol-schema rejection tests.
# Calls the actual production Test-ParentBatchOutput function extracted from
# parent-source.ps1. Test-only; no host processes or native APIs.

function Copy-P36ProtoObject {
    param($Obj)
    $copy = [ordered]@{}
    foreach ($k in @($Obj.Keys)) { $copy[$k] = $Obj[$k] }
    return $copy
}

function Remove-P36ProtoKey {
    param($Obj, [string]$Key)
    $copy = [ordered]@{}
    foreach ($k in @($Obj.Keys)) { if ($k -ne $Key) { $copy[$k] = $Obj[$k] } }
    return $copy
}

function Add-P36ProtoKey {
    param($Obj, [string]$Key, $Value)
    $copy = [ordered]@{}
    foreach ($k in @($Obj.Keys)) { $copy[$k] = $Obj[$k] }
    $copy[$Key] = $Value
    return $copy
}

function ConvertTo-P36ProtoLine {
    param($Obj)
    return (ConvertTo-Json -InputObject $Obj -Compress)
}

function Invoke-GroupCProtocolTests {
    param([int]$ExpectedBatch, [array]$ExpectedRecords)

    if ($ExpectedRecords.Count -ne 1) { throw 'Group C expects a single-record synthetic batch fixture' }
    $expectedPid = [int]$ExpectedRecords[0].pid
    $expectedImage = [string]$ExpectedRecords[0].imageLeaf

    $basePre = [ordered]@{ type = 'P36_CHILD_PREFLIGHT'; batch = $ExpectedBatch; status = 'OK'; reason = 'OK' }
    $baseRec = [ordered]@{
        type = 'P36_RECORD'; batch = $ExpectedBatch; pid = $expectedPid; status = 'COMPLETE'
        image = $expectedImage; protection = 4; protectionOk = $true
        tokenUser = 'S-1-5-21-990000001-990000002-990000003-1001'
        tokenGroups = 2; tokenRestricted = 2; restrictedMatches = 0; codexMatches = 0
    }
    $baseSummary = [ordered]@{ type = 'P36_SUMMARY'; batch = $ExpectedBatch; records = 1; stopped = $false; stopReason = 'NONE' }
    $baseCompletion = [ordered]@{ type = 'P36_COMPLETION'; batch = $ExpectedBatch; status = 'OK'; records = 1; stopped = $false }

    $makeStdout = {
        param($Pre, $Records, $Summary, $Completion)
        $lines = New-Object System.Collections.Generic.List[string]
        foreach ($m in @($Pre)) { if ($null -ne $m) { [void]$lines.Add((ConvertTo-P36ProtoLine $m)) } }
        foreach ($m in @($Records)) { if ($null -ne $m) { [void]$lines.Add((ConvertTo-P36ProtoLine $m)) } }
        foreach ($m in @($Summary)) { if ($null -ne $m) { [void]$lines.Add((ConvertTo-P36ProtoLine $m)) } }
        foreach ($m in @($Completion)) { if ($null -ne $m) { [void]$lines.Add((ConvertTo-P36ProtoLine $m)) } }
        return ($lines.ToArray() -join "`n")
    }

    $baseline = & $makeStdout $basePre $baseRec $baseSummary $baseCompletion
    $baseResult = Test-ParentBatchOutput -BatchNumber $ExpectedBatch -ExpectedRecords $ExpectedRecords -Stdout $baseline -StderrFatal $false -ExitCode 0
    Write-TestResult "C protocol accepts valid preflight/record/summary/completion" $baseResult.Valid ("Reasons: " + ($baseResult.Reasons -join ','))

    $invokeInvalid = {
        param([string]$Name, [string]$Stdout, [string]$ExpectedReason, [bool]$StderrFatal = $false, [int]$ExitCode = 0)
        $ok = $false
        $detail = ''
        try {
            $r = Test-ParentBatchOutput -BatchNumber $ExpectedBatch -ExpectedRecords $ExpectedRecords -Stdout $Stdout -StderrFatal $StderrFatal -ExitCode $ExitCode
            $joined = ($r.Reasons -join ',')
            if ($r.Valid) {
                $detail = 'validator accepted invalid output'
            } elseif ($ExpectedReason -and -not $joined.Contains($ExpectedReason)) {
                $detail = "rejected but expected '$ExpectedReason'; reasons=$joined"
            } else {
                $ok = $true
                $detail = $joined
            }
        } catch {
            $detail = "validator threw: $($_.Exception.Message)"
        }
        Write-TestResult "C protocol rejects: $Name" $ok $detail
    }

    # ---- Missing and unknown properties for every message type ----
    $kinds = @(
        @{ Name = 'preflight'; Obj = $basePre },
        @{ Name = 'record'; Obj = $baseRec },
        @{ Name = 'summary'; Obj = $baseSummary },
        @{ Name = 'completion'; Obj = $baseCompletion }
    )
    foreach ($kind in $kinds) {
        foreach ($key in @($kind.Obj.Keys)) {
            $mut = Remove-P36ProtoKey $kind.Obj $key
            $pre = if ($kind.Name -eq 'preflight') { $mut } else { $basePre }
            $rec = if ($kind.Name -eq 'record') { $mut } else { $baseRec }
            $sum = if ($kind.Name -eq 'summary') { $mut } else { $baseSummary }
            $com = if ($kind.Name -eq 'completion') { $mut } else { $baseCompletion }
            $stdout = & $makeStdout $pre $rec $sum $com
            $expected = if ($key -eq 'type') { 'missing_type_field' } elseif ($kind.Name -eq 'preflight') { 'preflight_schema_invalid' } elseif ($kind.Name -eq 'record') { if (@('batch','pid','status') -contains $key) { 'record_missing_base_field' } else { 'record_schema_invalid_' } } elseif ($kind.Name -eq 'summary') { 'summary_schema_invalid' } else { 'completion_schema_invalid' }
            & $invokeInvalid "$($kind.Name) missing property $key" $stdout $expected
        }
        $extra = Add-P36ProtoKey $kind.Obj 'unexpectedExtra' 1
        $pre = if ($kind.Name -eq 'preflight') { $extra } else { $basePre }
        $rec = if ($kind.Name -eq 'record') { $extra } else { $baseRec }
        $sum = if ($kind.Name -eq 'summary') { $extra } else { $baseSummary }
        $com = if ($kind.Name -eq 'completion') { $extra } else { $baseCompletion }
        $stdout = & $makeStdout $pre $rec $sum $com
        $expected = if ($kind.Name -eq 'preflight') { 'preflight_schema_invalid' } elseif ($kind.Name -eq 'record') { 'record_schema_invalid_' } elseif ($kind.Name -eq 'summary') { 'summary_schema_invalid' } else { 'completion_schema_invalid' }
        & $invokeInvalid "$($kind.Name) unknown property" $stdout $expected
    }

    # ---- Wrong JSON value types ----
    $wrongTypeCases = @(
        @{ Name = 'preflight batch string'; Kind = 'pre'; Key = 'batch'; Value = '6'; Reason = 'preflight_wrong_batch_type' },
        @{ Name = 'preflight batch float'; Kind = 'pre'; Key = 'batch'; Value = [double]6.0; Reason = 'preflight_wrong_batch_type' },
        @{ Name = 'preflight status integer'; Kind = 'pre'; Key = 'status'; Value = 1; Reason = 'preflight_wrong_status_type' },
        @{ Name = 'preflight reason boolean'; Kind = 'pre'; Key = 'reason'; Value = $true; Reason = 'preflight_wrong_reason_type' },
        @{ Name = 'record batch string'; Kind = 'rec'; Key = 'batch'; Value = '6'; Reason = 'record_wrong_batch_type_' },
        @{ Name = 'record pid string'; Kind = 'rec'; Key = 'pid'; Value = "$expectedPid"; Reason = 'record_pid_wrong_type_or_range' },
        @{ Name = 'record pid long out of int32 range'; Kind = 'rec'; Key = 'pid'; Value = [long]2147483648; Reason = 'record_pid_wrong_type_or_range' },
        @{ Name = 'record pstatus integer'; Kind = 'rec'; Key = 'status'; Value = 1; Reason = 'record_status_wrong_type_' },
        @{ Name = 'record image integer'; Kind = 'rec'; Key = 'image'; Value = 3; Reason = 'record_image_wrong_type_' },
        @{ Name = 'record protection string'; Kind = 'rec'; Key = 'protection'; Value = '4'; Reason = 'record_protection_wrong_type_' },
        @{ Name = 'record protectionOk string'; Kind = 'rec'; Key = 'protectionOk'; Value = 'true'; Reason = 'record_protectionok_wrong_type_' },
        @{ Name = 'record tokenUser integer'; Kind = 'rec'; Key = 'tokenUser'; Value = 7; Reason = 'record_tokenuser_wrong_type_' },
        @{ Name = 'record tokenGroups string'; Kind = 'rec'; Key = 'tokenGroups'; Value = '2'; Reason = 'record_tokengroups_wrong_type_' },
        @{ Name = 'record tokenRestricted boolean'; Kind = 'rec'; Key = 'tokenRestricted'; Value = $false; Reason = 'record_tokenrestricted_wrong_type_' },
        @{ Name = 'summary batch string'; Kind = 'sum'; Key = 'batch'; Value = '6'; Reason = 'summary_wrong_batch_type' },
        @{ Name = 'summary records string'; Kind = 'sum'; Key = 'records'; Value = '1'; Reason = 'summary_wrong_records_type' },
        @{ Name = 'summary records float'; Kind = 'sum'; Key = 'records'; Value = [double]1.0; Reason = 'summary_wrong_records_type' },
        @{ Name = 'summary stopped string'; Kind = 'sum'; Key = 'stopped'; Value = 'false'; Reason = 'summary_wrong_stopped_type' },
        @{ Name = 'summary stopReason integer'; Kind = 'sum'; Key = 'stopReason'; Value = 0; Reason = 'summary_wrong_stopreason_type' },
        @{ Name = 'completion batch string'; Kind = 'com'; Key = 'batch'; Value = '6'; Reason = 'completion_wrong_batch_type' },
        @{ Name = 'completion status integer'; Kind = 'com'; Key = 'status'; Value = 1; Reason = 'completion_wrong_status_type' },
        @{ Name = 'completion records string'; Kind = 'com'; Key = 'records'; Value = '1'; Reason = 'completion_wrong_records_type' },
        @{ Name = 'completion stopped integer'; Kind = 'com'; Key = 'stopped'; Value = 0; Reason = 'completion_wrong_stopped_type' }
    )
    foreach ($c in $wrongTypeCases) {
        $pre = Copy-P36ProtoObject $basePre
        $rec = Copy-P36ProtoObject $baseRec
        $sum = Copy-P36ProtoObject $baseSummary
        $com = Copy-P36ProtoObject $baseCompletion
        if ($c.Kind -eq 'pre') { $pre[$c.Key] = $c.Value }
        elseif ($c.Kind -eq 'rec') { $rec[$c.Key] = $c.Value }
        elseif ($c.Kind -eq 'sum') { $sum[$c.Key] = $c.Value }
        else { $com[$c.Key] = $c.Value }
        $stdout = & $makeStdout $pre $rec $sum $com
        if ($c.Name -match 'float') {
            $stdout = $stdout.Replace('"' + $c.Key + '":6', '"' + $c.Key + '":6.0').Replace('"' + $c.Key + '":1', '"' + $c.Key + '":1.0')
        }
        & $invokeInvalid $c.Name $stdout $c.Reason
    }

    # ---- Invalid status and batch ----
    $statusCases = @(
        @{ Name = 'preflight status FAIL'; Kind = 'pre'; Key = 'status'; Value = 'FAIL'; Reason = 'preflight_not_ok' },
        @{ Name = 'record invalid status'; Kind = 'rec'; Key = 'status'; Value = 'PROCESS_OPEN_FAILED'; Reason = 'non_complete_status_' },
        @{ Name = 'completion status FAIL'; Kind = 'com'; Key = 'status'; Value = 'FAIL'; Reason = 'completion_not_ok' },
        @{ Name = 'summary stopped true'; Kind = 'sum'; Key = 'stopped'; Value = $true; Reason = 'stopped_true' },
        @{ Name = 'summary unexpected stopReason with stopped=false'; Kind = 'sum'; Key = 'stopReason'; Value = 'PROCESS_OPEN_FAILED'; Reason = 'summary_unexpected_stopreason' },
        @{ Name = 'completion stopped true'; Kind = 'com'; Key = 'stopped'; Value = $true; Reason = 'completion_stopped_true' },
        @{ Name = 'preflight wrong batch'; Kind = 'pre'; Key = 'batch'; Value = 5; Reason = 'preflight_wrong_batch' },
        @{ Name = 'record wrong batch'; Kind = 'rec'; Key = 'batch'; Value = 5; Reason = 'wrong_batch_' },
        @{ Name = 'summary wrong batch'; Kind = 'sum'; Key = 'batch'; Value = 5; Reason = 'summary_wrong_batch' },
        @{ Name = 'completion wrong batch'; Kind = 'com'; Key = 'batch'; Value = 5; Reason = 'completion_wrong_batch' }
    )
    foreach ($c in $statusCases) {
        $pre = Copy-P36ProtoObject $basePre
        $rec = Copy-P36ProtoObject $baseRec
        $sum = Copy-P36ProtoObject $baseSummary
        $com = Copy-P36ProtoObject $baseCompletion
        if ($c.Kind -eq 'pre') { $pre[$c.Key] = $c.Value }
        elseif ($c.Kind -eq 'rec') { $rec[$c.Key] = $c.Value }
        elseif ($c.Kind -eq 'sum') { $sum[$c.Key] = $c.Value }
        else { $com[$c.Key] = $c.Value }
        $stdout = & $makeStdout $pre $rec $sum $com
        & $invokeInvalid $c.Name $stdout $c.Reason
    }

    # ---- Duplicate / missing messages ----
    $preLine = ConvertTo-P36ProtoLine $basePre
    $recLine = ConvertTo-P36ProtoLine $baseRec
    $sumLine = ConvertTo-P36ProtoLine $baseSummary
    $comLine = ConvertTo-P36ProtoLine $baseCompletion
    $validLines = @($preLine, $recLine, $sumLine, $comLine)

    & $invokeInvalid 'duplicate preflight' (@($preLine, $preLine, $recLine, $sumLine, $comLine) -join "`n") 'preflight_cardinality_2'
    & $invokeInvalid 'missing preflight' (@($recLine, $sumLine, $comLine) -join "`n") 'preflight_cardinality_0'
    & $invokeInvalid 'duplicate summary' (@($preLine, $recLine, $sumLine, $sumLine, $comLine) -join "`n") 'summary_cardinality_2'
    & $invokeInvalid 'missing summary' (@($preLine, $recLine, $comLine) -join "`n") 'summary_cardinality_0'
    & $invokeInvalid 'duplicate completion' (@($preLine, $recLine, $sumLine, $comLine, $comLine) -join "`n") 'completion_cardinality_2'
    & $invokeInvalid 'missing completion' (@($preLine, $recLine, $sumLine) -join "`n") 'completion_cardinality_0'

    # ---- PID cardinality: duplicate, missing, unexpected ----
    & $invokeInvalid 'duplicate PID record line' (@($preLine, $recLine, $recLine, $sumLine, $comLine) -join "`n") 'duplicate_pid_in_batch'
    & $invokeInvalid 'missing PID record line' (@($preLine, $sumLine, $comLine) -join "`n") 'missing_pid_'
    $recUnexpected = Copy-P36ProtoObject $baseRec
    $recUnexpected['pid'] = 424242
    & $invokeInvalid 'unexpected PID record' (@($preLine, (ConvertTo-P36ProtoLine $recUnexpected), $sumLine, $comLine) -join "`n") 'unexpected_pid_424242'
    $recSecondPid = Copy-P36ProtoObject $baseRec
    $recSecondPid['pid'] = 424243
    & $invokeInvalid 'record count cardinality mismatch (two records)' (@($preLine, $recLine, (ConvertTo-P36ProtoLine $recSecondPid), $sumLine, $comLine) -join "`n") 'record_count_2_vs_1'

    # ---- Inconsistent summary/completion counts ----
    $countCases = @(
        @{ Name = 'summary records zero'; Kind = 'sum'; Key = 'records'; Value = 0; Reason = 'summary_count_mismatch' },
        @{ Name = 'summary records two'; Kind = 'sum'; Key = 'records'; Value = 2; Reason = 'summary_count_mismatch' },
        @{ Name = 'summary records negative'; Kind = 'sum'; Key = 'records'; Value = -1; Reason = 'summary_negative_records' },
        @{ Name = 'completion records zero'; Kind = 'com'; Key = 'records'; Value = 0; Reason = 'completion_count_mismatch' },
        @{ Name = 'completion records negative'; Kind = 'com'; Key = 'records'; Value = -1; Reason = 'completion_negative_records' }
    )
    foreach ($c in $countCases) {
        $sum = Copy-P36ProtoObject $baseSummary
        $com = Copy-P36ProtoObject $baseCompletion
        if ($c.Kind -eq 'sum') { $sum[$c.Key] = $c.Value } else { $com[$c.Key] = $c.Value }
        $stdout = & $makeStdout $basePre $baseRec $sum $com
        & $invokeInvalid $c.Name $stdout $c.Reason
    }

    # ---- Match count types and values ----
    $matchValues = @(
        @{ Label = 'string "0"'; Value = '0'; Mode = 'value'; Reason = '_not_integer_' },
        @{ Label = 'float 0.0'; Value = [double]0.0; Mode = 'float0'; Reason = '_not_integer_' },
        @{ Label = 'positive 1'; Value = 1; Mode = 'value'; Reason = 'nonzero_' },
        @{ Label = 'negative -1'; Value = -1; Mode = 'value'; Reason = 'nonzero_' },
        @{ Label = 'null'; Value = $null; Mode = 'value'; Reason = '_not_integer_' },
        @{ Label = 'boolean false'; Value = $false; Mode = 'value'; Reason = '_not_integer_' },
        @{ Label = 'boolean true'; Value = $true; Mode = 'value'; Reason = '_not_integer_' }
    )
    foreach ($field in @('restrictedMatches', 'codexMatches')) {
        foreach ($mv in $matchValues) {
            $rec = Copy-P36ProtoObject $baseRec
            $rec[$field] = $mv.Value
            $line = ConvertTo-P36ProtoLine $rec
            if ($mv.Mode -eq 'float0') {
                $line = $line.Replace('"' + $field + '":0', '"' + $field + '":0.0')
            }
            $stdout = @($preLine, $line, $sumLine, $comLine) -join "`n"
            & $invokeInvalid ("$field $($mv.Label)") $stdout $mv.Reason
        }
    }

    # ---- Extra stdout, blank lines, malformed/truncated JSON, duplicate JSON properties ----
    & $invokeInvalid 'unknown message type extra stdout' (@($validLines[0], $validLines[1], '{"type":"P36_DEBUG","x":1}', $validLines[2], $validLines[3]) -join "`n") 'unknown_message_type_P36_DEBUG'
    & $invokeInvalid 'extra non-JSON stdout' (@($validLines[0], $validLines[1], 'EXTRA_STDOUT_LINE', $validLines[2], $validLines[3]) -join "`n") 'malformed_json'
    & $invokeInvalid 'blank line between messages' (@($validLines[0], '', $validLines[1], $validLines[2], $validLines[3]) -join "`n") 'blank_line_prohibited'
    & $invokeInvalid 'extra trailing blank line' ((@($validLines) -join "`n") + "`n`n") 'blank_line_prohibited'
    & $invokeInvalid 'non-object JSON message' (@($validLines[0], '123', $validLines[1], $validLines[2], $validLines[3]) -join "`n") 'message_not_object'
    & $invokeInvalid 'malformed JSON record' (@($validLines[0], '{"type":"P36_RECORD",', $validLines[2], $validLines[3]) -join "`n") 'malformed_json'
    $truncatedRec = $recLine.Substring(0, [Math]::Max(1, [int]($recLine.Length / 2)))
    & $invokeInvalid 'truncated JSON record' (@($preLine, $truncatedRec, $sumLine, $comLine) -join "`n") 'malformed_json'
    $dupPropRec = $recLine.Replace('"pid":' + $expectedPid, '"pid":' + $expectedPid + ',"pid":' + $expectedPid)
    & $invokeInvalid 'duplicate JSON property in record' (@($preLine, $dupPropRec, $sumLine, $comLine) -join "`n") 'malformed_json'
    $dupPropPre = $preLine.Replace('"status":"OK"', '"status":"OK","status":"OK"')
    & $invokeInvalid 'duplicate JSON property in preflight' (@($dupPropPre, $recLine, $sumLine, $comLine) -join "`n") 'malformed_json'

    # ---- Exit code / stderr policy ----
    & $invokeInvalid 'nonzero child exit code' $baseline 'exit_code_1' $false 1
    & $invokeInvalid 'fatal stderr' $baseline 'unexpected_stderr' $true 0

    # ---- Ordinal protocol casing and strict escape/casing rejection ----
    $preKeyType = $preLine.Replace('"type":"P36_CHILD_PREFLIGHT"', '"Type":"P36_CHILD_PREFLIGHT"')
    & $invokeInvalid 'preflight field type wrong casing' (@($preKeyType, $recLine, $sumLine, $comLine) -join "`n") 'missing_type_field'
    $recKeyType = $recLine.Replace('"type":"P36_RECORD"', '"Type":"P36_RECORD"')
    & $invokeInvalid 'record field type wrong casing' (@($preLine, $recKeyType, $sumLine, $comLine) -join "`n") 'missing_type_field'
    $preKeyStatus = $preLine.Replace('"status":"OK"', '"Status":"OK"')
    & $invokeInvalid 'preflight field status wrong casing' (@($preKeyStatus, $recLine, $sumLine, $comLine) -join "`n") 'preflight_schema_invalid'
    $preKeyReason = $preLine.Replace('"reason":"OK"', '"Reason":"OK"')
    & $invokeInvalid 'preflight field reason wrong casing' (@($preKeyReason, $recLine, $sumLine, $comLine) -join "`n") 'preflight_schema_invalid'
    $recKeyToken = $recLine.Replace('"tokenUser":', '"TokenUser":')
    & $invokeInvalid 'record field tokenUser wrong casing' (@($preLine, $recKeyToken, $sumLine, $comLine) -join "`n") 'record_schema_invalid_'
    $recKeyBatch = $recLine.Replace('"batch":', '"Batch":')
    & $invokeInvalid 'record field batch wrong casing' (@($preLine, $recKeyBatch, $sumLine, $comLine) -join "`n") 'record_missing_base_field'
    $sumKeyStop = $sumLine.Replace('"stopReason":', '"StopReason":')
    & $invokeInvalid 'summary field stopReason wrong casing' (@($preLine, $recLine, $sumKeyStop, $comLine) -join "`n") 'summary_schema_invalid'
    $comKeyStopped = $comLine.Replace('"stopped":', '"Stopped":')
    & $invokeInvalid 'completion field stopped wrong casing' (@($preLine, $recLine, $sumLine, $comKeyStopped) -join "`n") 'completion_schema_invalid'

    $preTypeLower = $preLine.Replace('"type":"P36_CHILD_PREFLIGHT"', '"type":"p36_child_preflight"')
    & $invokeInvalid 'preflight message type lowercase' (@($preTypeLower, $recLine, $sumLine, $comLine) -join "`n") 'unknown_message_type_p36_child_preflight'
    $recTypeMixed = $recLine.Replace('"type":"P36_RECORD"', '"type":"P36_record"')
    & $invokeInvalid 'record message type mixed case' (@($preLine, $recTypeMixed, $sumLine, $comLine) -join "`n") 'unknown_message_type_P36_record'
    $sumTypeLower = $sumLine.Replace('"type":"P36_SUMMARY"', '"type":"p36_summary"')
    & $invokeInvalid 'summary message type lowercase' (@($preLine, $recLine, $sumTypeLower, $comLine) -join "`n") 'unknown_message_type_p36_summary'
    $comTypeLower = $comLine.Replace('"type":"P36_COMPLETION"', '"type":"p36_completion"')
    & $invokeInvalid 'completion message type lowercase' (@($preLine, $recLine, $sumLine, $comTypeLower) -join "`n") 'unknown_message_type_p36_completion'

    $recStatusLower = $recLine.Replace('"status":"COMPLETE"', '"status":"complete"')
    & $invokeInvalid 'record status lowercase' (@($preLine, $recStatusLower, $sumLine, $comLine) -join "`n") 'non_complete_status_'
    $preStatusLower = $preLine.Replace('"status":"OK"', '"status":"ok"')
    & $invokeInvalid 'preflight status lowercase' (@($preStatusLower, $recLine, $sumLine, $comLine) -join "`n") 'preflight_not_ok'
    $preReasonLower = $preLine.Replace('"reason":"OK"', '"reason":"ok"')
    & $invokeInvalid 'preflight reason lowercase' (@($preReasonLower, $recLine, $sumLine, $comLine) -join "`n") 'preflight_unexpected_reason'
    $sumStopLower = $sumLine.Replace('"stopReason":"NONE"', '"stopReason":"none"')
    & $invokeInvalid 'summary stopReason lowercase' (@($preLine, $recLine, $sumStopLower, $comLine) -join "`n") 'summary_unexpected_stopreason'
    $comStatusLower = $comLine.Replace('"status":"OK"', '"status":"ok"')
    & $invokeInvalid 'completion status lowercase' (@($preLine, $recLine, $sumLine, $comStatusLower) -join "`n") 'completion_not_ok'

    $recDupCase = $recLine.Replace('"status":"COMPLETE"', '"status":"COMPLETE","Status":"COMPLETE"')
    & $invokeInvalid 'case-variant duplicate property in record' (@($preLine, $recDupCase, $sumLine, $comLine) -join "`n") 'malformed_json'
    $preDupCase = $preLine.Replace('"reason":"OK"', '"reason":"OK","Reason":"OK"')
    & $invokeInvalid 'case-variant duplicate property in preflight' (@($preDupCase, $recLine, $sumLine, $comLine) -join "`n") 'malformed_json'
    & $invokeInvalid 'uppercase JSON escape rejected' (@($preLine, $recLine, '{"type":"P36_DEBUG","x":"\N"}', $sumLine, $comLine) -join "`n") 'malformed_json'
    & $invokeInvalid 'unpaired surrogate escape rejected' (@($preLine, $recLine, '{"type":"P36_DEBUG","x":"\uD800"}', $sumLine, $comLine) -join "`n") 'malformed_json'
}
