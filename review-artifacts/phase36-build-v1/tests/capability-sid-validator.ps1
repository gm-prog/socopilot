$ErrorActionPreference = 'Stop'

$sourcePath = Join-Path (Split-Path -Parent $PSScriptRoot) 'shared-capability-parser.ps1'
$tokens = $null
$parseErrors = $null
$sourceAst = [System.Management.Automation.Language.Parser]::ParseFile(
    $sourcePath,
    [ref]$tokens,
    [ref]$parseErrors
)
if ($parseErrors.Count -ne 0) {
    throw "Production source has $($parseErrors.Count) parse error(s)."
}

$helperAsts = @($sourceAst.FindAll({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
        $node.Name -eq 'Test-P36ExactThreeCapabilitySids'
}, $false))
if ($helperAsts.Count -ne 1) {
    throw "Expected one production Test-P36ExactThreeCapabilitySids helper; found $($helperAsts.Count)."
}

$helperScript = [scriptblock]::Create($helperAsts[0].Extent.Text)
. $helperScript

$sidA = 'S-1-5-21-4242424242-4242424242-4242424242-6001'
$sidB = 'S-1-5-21-4242424242-4242424242-4242424242-6002'
$sidC = 'S-1-5-21-4242424242-4242424242-4242424242-6003'
$sidD = 'S-1-5-21-4242424242-4242424242-4242424242-6004'
$cases = @(
    @{ Name = 'Exactly three unique SIDs accepted'; Sids = @($sidA, $sidB, $sidC); Expected = $null }
    @{ Name = 'Zero SIDs rejected'; Sids = @(); Expected = 'config_invalid_sid' }
    @{ Name = 'One SID rejected'; Sids = @($sidA); Expected = 'config_invalid_sid' }
    @{ Name = 'Two SIDs rejected'; Sids = @($sidA, $sidB); Expected = 'config_invalid_sid' }
    @{ Name = 'Four SIDs rejected'; Sids = @($sidA, $sidB, $sidC, $sidD); Expected = 'config_invalid_sid' }
    @{ Name = 'Three entries with duplicate rejected'; Sids = @($sidA, $sidA, $sidC); Expected = 'config_duplicate_sid' }
)

$failed = 0
foreach ($case in $cases) {
    $actual = Test-P36ExactThreeCapabilitySids -CapabilitySids $case.Sids
    $passed = if ($null -eq $case.Expected) { $null -eq $actual } else { $actual -eq $case.Expected }
    if ($passed) {
        Write-Output "PASS: $($case.Name)"
    } else {
        $failed++
        Write-Output "FAIL: $($case.Name) (expected '$($case.Expected)', got '$actual')"
    }
}

Write-Output "PowerShell: $($PSVersionTable.PSVersion) ($($PSVersionTable.PSEdition))"
Write-Output "Architecture: $([IntPtr]::Size * 8)-bit"
Write-Output "Summary: $($cases.Count - $failed) passed, $failed failed"
if ($failed -gt 0) {
    exit 1
}
