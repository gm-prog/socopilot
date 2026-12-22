# tests/fault-child-source.ps1
# TEST-ONLY authenticated-package child fixture for protocol fault injection.
# It is never part of the production package. It emits well-formed JSONL unless
# P36_PROTOCOL_FAULT selects a deliberate protocol violation for parent rejection tests.

param(
    [Parameter(Mandatory = $true)]
    [int]$BatchNumber,
    [string]$LauncherPath = '',
    [string]$PackageManifestJson = '',
    [string]$PackageSharedParserSource = ''
)

$ErrorActionPreference = 'Stop'

if (-not $PackageManifestJson) { exit 9 }
$rawManifest = ConvertFrom-Json -InputObject $PackageManifestJson
$manifest = @($rawManifest | ForEach-Object { $_ })
$dash = [string][char]0x2013
$bandByBatch = @{
    1 = "0${dash}4999"
    2 = "5000${dash}9999"
    3 = "10000${dash}14999"
    4 = "15000${dash}19999"
    5 = "20000${dash}24999"
    6 = "25000${dash}29999"
}
$band = $bandByBatch[$BatchNumber]
$batchManifest = @($manifest | Where-Object { $_.band -eq $band })
$expected = $batchManifest.Count
$fault = [string]$env:P36_PROTOCOL_FAULT

$preflightObj = [ordered]@{ type = 'P36_CHILD_PREFLIGHT'; batch = $BatchNumber; status = 'OK'; reason = 'OK' }
Write-Output (ConvertTo-Json -InputObject $preflightObj -Compress)
if ($fault -eq 'blank_line') { Write-Output '' }

$recordLines = New-Object System.Collections.Generic.List[string]
foreach ($r in $batchManifest) {
    $rec = [ordered]@{
        type = 'P36_RECORD'
        batch = $BatchNumber
        pid = [int]$r.pid
        status = 'COMPLETE'
        image = [string]$r.imageLeaf
        protection = 4
        protectionOk = $true
        tokenUser = 'S-1-5-21-990000001-990000002-990000003-1001'
        tokenGroups = 2
        tokenRestricted = 2
        restrictedMatches = 0
        codexMatches = 0
    }
    [void]$recordLines.Add((ConvertTo-Json -InputObject $rec -Compress))
}

if ($fault -eq 'missing_pid') {
    [void]$recordLines.RemoveAt(0)
} elseif ($fault -eq 'duplicate_pid' -and $recordLines.Count -gt 1) {
    $dup = ConvertTo-Json -InputObject ([ordered]@{
        type = 'P36_RECORD'; batch = $BatchNumber; pid = [int]$batchManifest[0].pid; status = 'COMPLETE'
        image = [string]$batchManifest[0].imageLeaf; protection = 4; protectionOk = $true
        tokenUser = 'S-1-5-21-990000001-990000002-990000003-1001'; tokenGroups = 2; tokenRestricted = 2
        restrictedMatches = 0; codexMatches = 0
    }) -Compress
    $recordLines[$recordLines.Count - 1] = $dup
} elseif ($fault -eq 'unexpected_pid' -and $recordLines.Count -gt 0) {
    $last = $batchManifest[$batchManifest.Count - 1]
    $unexpected = ConvertTo-Json -InputObject ([ordered]@{
        type = 'P36_RECORD'; batch = $BatchNumber; pid = 424242; status = 'COMPLETE'
        image = [string]$last.imageLeaf; protection = 4; protectionOk = $true
        tokenUser = 'S-1-5-21-990000001-990000002-990000003-1001'; tokenGroups = 2; tokenRestricted = 2
        restrictedMatches = 0; codexMatches = 0
    }) -Compress
    $recordLines[$recordLines.Count - 1] = $unexpected
} elseif ($fault -eq 'duplicate_json_property' -and $recordLines.Count -gt 0) {
    $recordLines[0] = $recordLines[0].Replace('"status":"COMPLETE"', '"status":"COMPLETE","status":"COMPLETE"')
}

for ($i = 0; $i -lt $recordLines.Count; $i++) {
    Write-Output $recordLines[$i]
}

if ($fault -eq 'malformed_json') { Write-Output 'this-is-not-json' }
if ($fault -eq 'truncated_json') { Write-Output '{"type":"P36_RECORD","batch":1,"pid":' }
if ($fault -eq 'extra_stdout') { Write-Output 'UNEXPECTED_EXTRA_STDOUT' }

$summaryCount = $recordLines.Count
if ($fault -eq 'inconsistent_summary') { $summaryCount = $expected - 1 }
$summaryObj = [ordered]@{
    type = 'P36_SUMMARY'
    batch = $BatchNumber
    records = $summaryCount
    stopped = $false
    stopReason = 'NONE'
}
if ($fault -ne 'missing_summary') {
    Write-Output (ConvertTo-Json -InputObject $summaryObj -Compress)
}

$completionCount = $recordLines.Count
$completionObj = [ordered]@{
    type = 'P36_COMPLETION'
    batch = $BatchNumber
    status = 'OK'
    records = $completionCount
    stopped = $false
}
if ($fault -ne 'missing_completion') {
    Write-Output (ConvertTo-Json -InputObject $completionObj -Compress)
}

exit 0
