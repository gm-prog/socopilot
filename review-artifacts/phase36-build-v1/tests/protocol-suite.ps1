# protocol-suite.ps1 — synthetic security regression harness for Phase 3.6 corrective candidate.
# Runs under Windows PowerShell 5.1 x64. Uses only synthetic identities, SIDs,
# paths, inventory, and ephemeral in-memory RSA keys. No live process census.

param(
    [string]$Scenario = 'main'
)

$ErrorActionPreference = 'Stop'
$testsDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$buildDir = Split-Path -Parent $testsDir
. (Join-Path $testsDir 'synth-lib.ps1')

# ---------------- shared helpers ----------------

function Invoke-P36IsolatedScript {
    param([string]$ScriptText, [hashtable]$Arguments)
    $ps = [powershell]::Create()
    $cmd = $ps.AddScript($ScriptText)
    if ($null -ne $Arguments) {
        foreach ($k in $Arguments.Keys) { $cmd.AddParameter($k, $Arguments[$k]) | Out-Null }
    }
    try { $out = $ps.Invoke() }
    catch { $out = @() }
    $err = @($ps.Streams.Error | ForEach-Object { $_.ToString() }) -join "`n"
    $ps.Dispose()
    return @{ Output = @($out | ForEach-Object { $_.ToString() }); ErrorText = $err }
}

function Invoke-P36Subprocess {
    param([string[]]$Arguments)
    $psExe = Join-Path $PSHOME 'powershell.exe'
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $psExe
    $psi.Arguments = ($Arguments -join ' ')
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    $proc = [System.Diagnostics.Process]::Start($psi)
    $stdout = $proc.StandardOutput.ReadToEnd()
    $stderr = $proc.StandardError.ReadToEnd()
    $proc.WaitForExit()
    return @{ Output = $stdout + "`n" + $stderr; ExitCode = $proc.ExitCode }
}

function Test-P36SyntheticLeak {
    param([string]$Text, $ScenarioData)
    $cfg = $ScenarioData.Config
    $vals = @(
        [string]$cfg['expectedCallerIdentity'],
        [string]$cfg['expectedUserSid'],
        [string]$cfg['capabilityInventoryPath'],
        [string]$cfg['expectedRawInventoryHash'],
        [string]$cfg['expectedSortedInventoryHash'],
        [string]$ScenarioData.Root
    )
    if ($cfg.Contains('expectedCapabilitySids')) {
        foreach ($s in @($cfg['expectedCapabilitySids'])) { $vals += [string]$s }
    }
    foreach ($v in $vals) {
        if (-not [string]::IsNullOrEmpty($v) -and $Text.Contains($v)) { return $false }
    }
    return $true
}

# ---------------- ordering scenario runner ----------------

if ($Scenario -ne 'main') {
    . (Join-Path $testsDir 'synth-lib.ps1')
    Add-Type -TypeDefinition ([System.IO.File]::ReadAllText((Join-Path $testsDir 'fake-interop.cs'))) -Language CSharp -ErrorAction Stop
    $strictSource = [System.IO.File]::ReadAllText((Join-Path $buildDir 'json-strict-parser.ps1'))
    $sharedSource = [System.IO.File]::ReadAllText((Join-Path $buildDir 'shared-capability-parser.ps1'))
    $manifestJson = [System.IO.File]::ReadAllText((Join-Path $buildDir 'manifest.json'))
    $baseline = New-P36SynthTempRoot
    try {
        $case = @{ Root = $baseline; InventoryPath = (Join-Path $baseline 'inventory.json') }
        $configPath = Join-Path $baseline 'private-config.json'
        $invInfo = New-P36SynthInventory -Path $case.InventoryPath
        $rsa = New-P36SynthKey
        $cfg = New-P36SynthConfig -ConfigPath $configPath -InventoryPath $case.InventoryPath -InventoryInfo $invInfo -Rsa $rsa
        $scenarioData = @{ Root = $baseline; InventoryPath = $case.InventoryPath; InventoryInfo = $invInfo; ConfigPath = $configPath; Config = $cfg; Rsa = $rsa }
        if ($Scenario -like '*_invalid') {
            $cfg['expectedCallerIdentity'] = 'SYNTHHOST\tampered'
            Write-P36SynthConfigFile -Path $configPath -Config $cfg
        }
        Set-P36SynthAcl -Path $case.InventoryPath -IsDirectory $false
        Set-P36SynthAcl -Path $baseline -IsDirectory $true
        Set-P36SynthAcl -Path $configPath -IsDirectory $false
        $configArgs = @{ TestMode = $true; TestPublicKey = $rsa; TestConfigPath = $configPath }

        if ($Scenario -like 'parent_*') {
            $source = [System.IO.File]::ReadAllText((Join-Path $buildDir 'parent-source.ps1'))
            [P36Interop]::ResetCounters()
            $args = @{
                LauncherPath = 'C:\synth\launcher.ps1'
                PackageManifestJson = $manifestJson
                PackageStrictJsonParserSource = $strictSource
                PackageSharedParserSource = $sharedSource
                TestConfigArgs = $configArgs
            }
            $res = Invoke-P36IsolatedScript -ScriptText $source -Arguments $args
            $text = ($res.Output -join "`n") + "`n" + $res.ErrorText
            $tokenCalls = [P36Interop]::OpenProcessTokenCalls + [P36Interop]::OpenProcessCalls + [P36Interop]::GetTokenInformationCalls
            $log = [P36Interop]::CallLog
            if ($Scenario -eq 'parent_valid') {
                $configLoaded = ($text -match 'P36_PARENT_PREFLIGHT\|status=START') -and ($text -notmatch 'reason=config_')
                $fieldConsumed = ($text -match 'reason=unexpected_user' -or $text -match 'reason=unexpected_sid' -or $text -match 'reason=token_open_failed')
                $orderOk = ($tokenCalls -eq 0) -or (($log.IndexOf('SecureReadFile') -ge 0) -and ($log.IndexOf('SecureReadFile') -lt $log.IndexOf('OpenProcessToken')))
                Write-P36TestResult 'Parent loads and validates config before consuming fields or native operations' ($configLoaded -and $fieldConsumed -and $orderOk) "configLoaded=$configLoaded fieldConsumed=$fieldConsumed tokenCalls=$tokenCalls orderOk=$orderOk"
                Write-P36TestResult 'Parent output does not emit synthetic configuration values' (Test-P36SyntheticLeak -Text $text -ScenarioData $scenarioData) 'leak detected'
            } else {
                Write-P36TestResult 'Parent invalid config stops before token operations' ($tokenCalls -eq 0 -and $text -match 'config_signature_invalid') "tokenCalls=$tokenCalls"
                Write-P36TestResult 'Parent failure output does not emit synthetic configuration values' (Test-P36SyntheticLeak -Text $text -ScenarioData $scenarioData) 'leak detected'
            }
        } else {
            $source = [System.IO.File]::ReadAllText((Join-Path $buildDir 'child-source.ps1'))
            [P36Interop]::ResetCounters()
            $args = @{
                BatchNumber = 1
                LauncherPath = 'C:\synth\launcher.ps1'
                PackageManifestJson = $manifestJson
                PackageStrictJsonParserSource = $strictSource
                PackageSharedParserSource = $sharedSource
                TestConfigArgs = $configArgs
            }
            $res = Invoke-P36IsolatedScript -ScriptText $source -Arguments $args
            $text = ($res.Output -join "`n") + "`n" + $res.ErrorText
            $tokenCalls = [P36Interop]::OpenProcessTokenCalls + [P36Interop]::OpenProcessCalls + [P36Interop]::GetTokenInformationCalls
            $log = [P36Interop]::CallLog
            if ($Scenario -eq 'child_valid') {
                $noConfigFail = ($text -notmatch 'config_signature_invalid' -and $text -notmatch 'config_trust_anchor')
                $orderOk = ($log.IndexOf('SecureReadFile') -ge 0) -and ($log.IndexOf('SecureReadFile') -lt $log.IndexOf('OpenProcessToken'))
                Write-P36TestResult 'Child independently validates config before token operations' ($noConfigFail -and $tokenCalls -gt 0 -and $orderOk) "noConfigFail=$noConfigFail tokenCalls=$tokenCalls orderOk=$orderOk"
                Write-P36TestResult 'Child output does not emit synthetic configuration values' (Test-P36SyntheticLeak -Text $text -ScenarioData $scenarioData) 'leak detected'
            } else {
                Write-P36TestResult 'Child invalid config stops before token operations' ($tokenCalls -eq 0 -and $text -match 'config_signature_invalid') "tokenCalls=$tokenCalls"
                Write-P36TestResult 'Child failure output does not emit synthetic configuration values' (Test-P36SyntheticLeak -Text $text -ScenarioData $scenarioData) 'leak detected'
            }
        }
        try { $rsa.Dispose() } catch { }
    } finally {
        Remove-P36SynthTempRoot $baseline
    }
    if ($script:P36SynthFailed -gt 0) { exit 1 }
    exit 0
}

# ---------------- main suite ----------------

$strictSource = [System.IO.File]::ReadAllText((Join-Path $buildDir 'json-strict-parser.ps1'))
$sharedSource = [System.IO.File]::ReadAllText((Join-Path $buildDir 'shared-capability-parser.ps1'))
$parentSource = [System.IO.File]::ReadAllText((Join-Path $buildDir 'parent-source.ps1'))
$childSource = [System.IO.File]::ReadAllText((Join-Path $buildDir 'child-source.ps1'))
$launcherSource = [System.IO.File]::ReadAllText((Join-Path $buildDir 'launcher.ps1'))

try {
    Add-Type -TypeDefinition ([System.IO.File]::ReadAllText((Join-Path $buildDir 'interop.cs'))) -Language CSharp -ErrorAction Stop
    Write-P36TestResult 'interop.cs compiles under Windows PowerShell 5.1' $true
} catch {
    Write-P36TestResult 'interop.cs compiles under Windows PowerShell 5.1' $false 'C# compilation failed'
    exit 1
}
. ([scriptblock]::Create($strictSource))
. ([scriptblock]::Create($sharedSource))

# ---- canonical strict JSON parser regression matrix ----
$strictCases = @(
    @{ N = 'empty input'; J = ''; S = 'malformed_json'; R = 'empty_input' },
    @{ N = 'whitespace-only input'; J = '   '; S = 'malformed_json'; R = 'empty_input' },
    @{ N = 'simple unique object'; J = '{"a":1,"b":2}'; S = 'valid'; R = 'OK' },
    @{ N = 'empty object'; J = '{}'; S = 'valid'; R = 'OK' },
    @{ N = 'array root'; J = '[1,2,3]'; S = 'valid'; R = 'OK' },
    @{ N = 'scalar root'; J = '"x"'; S = 'valid'; R = 'OK' },
    @{ N = 'valid nested object/array'; J = '{"a":{"b":[1,2,{"c":3}]}}'; S = 'valid'; R = 'OK' },
    @{ N = 'exact duplicate root key'; J = '{"a":1,"a":2}'; S = 'duplicate_key'; R = 'duplicate_property_name' },
    @{ N = 'case-variant root key'; J = '{"Name":1,"name":2}'; S = 'duplicate_key'; R = 'duplicate_property_name' },
    @{ N = 'escaped-equivalent root key'; J = '{"a":1,"\u0061":2}'; S = 'duplicate_key'; R = 'duplicate_property_name' },
    @{ N = 'escaped version key'; J = '{"ver\u0073ion":1,"version":2}'; S = 'duplicate_key'; R = 'duplicate_property_name' },
    @{ N = 'nested duplicate'; J = '{"outer":{"key":1,"KEY":2}}'; S = 'duplicate_key'; R = 'duplicate_property_name' },
    @{ N = 'duplicate inside array object'; J = '{"items":[{"x":1,"\u0078":2}]}'; S = 'duplicate_key'; R = 'duplicate_property_name' },
    @{ N = 'same key in sibling objects'; J = '{"left":{"id":1},"right":{"id":2}}'; S = 'valid'; R = 'OK' },
    @{ N = 'valid short escapes'; J = '{"s":"q\" b\\ s\/ \b\f\n\r\t"}'; S = 'valid'; R = 'OK' },
    @{ N = 'valid unicode and surrogate pair'; J = '{"s":"\u0041 \uD83D\uDE00"}'; S = 'valid'; R = 'OK' },
    @{ N = 'invalid escape letter'; J = '{"a":"\x41"}'; S = 'malformed_json'; R = 'invalid_escape' },
    @{ N = 'truncated unicode escape at end of input'; J = '{"a":"\u12'; S = 'malformed_json'; R = 'truncated_unicode_escape' },
    @{ N = 'short unicode escape before closing quote'; J = '{"a":"\u12"}'; S = 'malformed_json'; R = 'invalid_unicode_escape' },
    @{ N = 'invalid unicode hex digit'; J = '{"a":"\u12G4"}'; S = 'malformed_json'; R = 'invalid_unicode_escape' },
    @{ N = 'unpaired high surrogate'; J = '{"a":"\uD800"}'; S = 'malformed_json'; R = 'unpaired_high_surrogate' },
    @{ N = 'unpaired low surrogate'; J = '{"a":"\uDC00"}'; S = 'malformed_json'; R = 'unpaired_low_surrogate' },
    @{ N = 'raw control char'; J = ('{"a":"' + [char]10 + '"}'); S = 'malformed_json'; R = 'unescaped_control_character' },
    @{ N = 'integer larger than Int64 max'; J = '92233720368547758070'; S = 'valid'; R = 'OK' },
    @{ N = 'very large exponent'; J = '1e400'; S = 'valid'; R = 'OK' },
    @{ N = 'negative large integer'; J = '-92233720368547758070'; S = 'valid'; R = 'OK' },
    @{ N = 'leading plus rejected'; J = '+1'; S = 'malformed_json'; R = 'unexpected_character' },
    @{ N = 'minus without integer'; J = '-'; S = 'malformed_json'; R = 'truncated_number' },
    @{ N = 'exponent plus without digits'; J = '1e+'; S = 'malformed_json'; R = 'invalid_exponent' },
    @{ N = 'leading zero number'; J = '{"a":01}'; S = 'malformed_json'; R = 'leading_zero' },
    @{ N = 'incomplete fraction'; J = '{"a":1.}'; S = 'malformed_json'; R = 'invalid_fraction' },
    @{ N = 'incomplete exponent'; J = '{"a":1e}'; S = 'malformed_json'; R = 'invalid_exponent' },
    @{ N = 'trailing comma'; J = '{"a":1,}'; S = 'malformed_json'; R = 'trailing_comma' },
    @{ N = 'trailing content'; J = '{"a":1} {"b":2}'; S = 'malformed_json'; R = 'trailing_content' }
)
foreach ($tc in $strictCases) {
    $sr = Get-P36StrictJsonValidation -Json $tc.J
    Write-P36TestResult ('Parser: ' + $tc.N) ($sr.Status -eq $tc.S -and $sr.Reason -eq $tc.R) ("status=" + $sr.Status + " reason=" + $sr.Reason)
}
$d64 = ('[' * 64) + (']' * 64)
$d65 = ('[' * 65) + (']' * 65)
$sr = Get-P36StrictJsonValidation -Json $d64
Write-P36TestResult 'Parser: exactly maximum depth 64 valid' ($sr.Status -eq 'valid') ("status=" + $sr.Status + " reason=" + $sr.Reason)
$sr = Get-P36StrictJsonValidation -Json $d65
Write-P36TestResult 'Parser: depth 65 rejected' ($sr.Status -eq 'malformed_json' -and $sr.Reason -eq 'nesting_limit_exceeded') ("status=" + $sr.Status + " reason=" + $sr.Reason)
$sr = Get-P36StrictJsonValidation -Json '{"a":1,"a":2}'
$sr2 = Get-P36StrictJsonValidation -Json '{"ok":true}'
Write-P36TestResult 'Parser: duplicate failure resets state' ($sr.Status -eq 'duplicate_key' -and $sr2.Status -eq 'valid') ("second=" + $sr2.Status)
$sr = Get-P36StrictJsonValidation -Json '{"bad":'
$sr2 = Get-P36StrictJsonValidation -Json '{"ok":true}'
Write-P36TestResult 'Parser: malformed failure resets state' ($sr.Status -eq 'malformed_json' -and $sr2.Status -eq 'valid') ("second=" + $sr2.Status)
$rootCases = @(
    @{ N = 'object root on malformed tail'; J = '{"a":'; R = 'object' },
    @{ N = 'array root on malformed tail'; J = '[1,'; R = 'array' },
    @{ N = 'scalar string root on malformed tail'; J = '"unterminated'; R = 'scalar' },
    @{ N = 'empty input root kind'; J = ''; R = 'none' }
)
foreach ($tc in $rootCases) {
    $rr = Get-P36StrictJsonValidation -Json $tc.J
    Write-P36TestResult ('Parser: RootKind ' + $tc.N) ($rr.Status -eq 'malformed_json' -and $rr.RootKind -eq $tc.R) ("status=" + $rr.Status + " root=" + $rr.RootKind)
}

# ---- direct production Parent JSONL helper tests ----
$tokens = $null
$parseErrors = $null
$parentAst = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $buildDir 'parent-source.ps1'), [ref]$tokens, [ref]$parseErrors)
$jsonlFunctionAst = $parentAst.Find({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Invoke-P36ParseParentJsonl' }, $true)
if ($null -ne $jsonlFunctionAst) {
    . ([scriptblock]::Create($jsonlFunctionAst.Extent.Text))
}
Write-P36TestResult 'Parent JSONL helper is extracted from production source' ($null -ne $jsonlFunctionAst) 'helper function missing'

$validJsonl = @(
    '{"type":"P36_CHILD_PREFLIGHT"}',
    '{"type":"P36_RECORD"}',
    '{"type":"P36_SUMMARY"}',
    '{"type":"P36_COMPLETION"}'
) -join "`r`n"
$jr = Invoke-P36ParseParentJsonl -Stdout $validJsonl
Write-P36TestResult 'Parent JSONL: valid preflight record summary completion' ([bool]$jr.AllAccepted -and @($jr.AcceptedObjects).Count -eq 4) ("accepted=" + @($jr.AcceptedObjects).Count)

$acceptedTypeCases = @(
    @{ N = 'P36_CHILD_PREFLIGHT'; J = '{"type":"P36_CHILD_PREFLIGHT"}' },
    @{ N = 'P36_RECORD'; J = '{"type":"P36_RECORD"}' },
    @{ N = 'P36_SUMMARY'; J = '{"type":"P36_SUMMARY"}' },
    @{ N = 'P36_COMPLETION'; J = '{"type":"P36_COMPLETION"}' },
    @{ N = 'escaped exact type property'; J = '{"t\u0079pe":"P36_RECORD"}' }
)
foreach ($tc in $acceptedTypeCases) {
    $jr = Invoke-P36ParseParentJsonl -Stdout $tc.J
    Write-P36TestResult ('Parent JSONL: exact type accepted ' + $tc.N) ([bool]$jr.AllAccepted -and @($jr.AcceptedObjects).Count -eq 1 -and @($jr.ParseErrors).Count -eq 0) ("accepted=" + @($jr.AcceptedObjects).Count + " errors=" + (@($jr.ParseErrors) -join ','))
}

$jsonlCases = @(
    @{ N = 'capitalized type property'; J = '{"Type":"P36_RECORD"}'; E = 'invalid_json' },
    @{ N = 'uppercase type property'; J = '{"TYPE":"P36_RECORD"}'; E = 'invalid_json' },
    @{ N = 'lowercase message type'; J = '{"type":"p36_record"}'; E = 'invalid_json' },
    @{ N = 'mixed-case message type'; J = '{"type":"P36_record"}'; E = 'invalid_json' },
    @{ N = 'exact duplicate root key'; J = '{"type":"P36_RECORD","type":"P36_RECORD"}'; E = 'duplicate_json_key' },
    @{ N = 'case-variant duplicate root key'; J = '{"Type":"P36_RECORD","type":"P36_RECORD"}'; E = 'duplicate_json_key' },
    @{ N = 'escaped-equivalent duplicate root key'; J = '{"type":"P36_RECORD","t\u0079pe":"P36_RECORD"}'; E = 'duplicate_json_key' },
    @{ N = 'nested duplicate keys'; J = '{"type":"P36_RECORD","x":{"a":1,"A":2}}'; E = 'duplicate_json_key' },
    @{ N = 'duplicate in array object'; J = '{"type":"P36_RECORD","x":[{"a":1,"\u0061":2}]}'; E = 'duplicate_json_key' },
    @{ N = 'malformed escape'; J = '{"type":"P36_RECORD","x":"\x41"}'; E = 'invalid_json' },
    @{ N = 'malformed JSON trailing content'; J = '{"type":"P36_RECORD"} {}'; E = 'invalid_json' },
    @{ N = 'array root'; J = '[{"type":"P36_RECORD"}]'; E = 'invalid_json' },
    @{ N = 'scalar root'; J = '"P36_RECORD"'; E = 'invalid_json' },
    @{ N = 'null root'; J = 'null'; E = 'invalid_json' },
    @{ N = 'missing type'; J = '{"status":"ok"}'; E = 'invalid_json' },
    @{ N = 'non-string type'; J = '{"type":1}'; E = 'invalid_json' },
    @{ N = 'unknown type'; J = '{"type":"UNKNOWN"}'; E = 'invalid_json' }
)
foreach ($tc in $jsonlCases) {
    $jr = Invoke-P36ParseParentJsonl -Stdout $tc.J
    $errors = @($jr.ParseErrors)
    $accepted = @($jr.AcceptedObjects).Count
    Write-P36TestResult ('Parent JSONL: ' + $tc.N) (-not [bool]$jr.AllAccepted -and $accepted -eq 0 -and $errors -contains $tc.E) ("accepted=$accepted errors=" + ($errors -join ','))
}

$jr = Invoke-P36ParseParentJsonl -Stdout '{"type":"P36_RECORD"}'
Write-P36TestResult 'Parent JSONL: same key in sibling objects valid' ([bool]$jr.AllAccepted -and @($jr.AcceptedObjects).Count -eq 1) 'unexpected rejection'
$jr = Invoke-P36ParseParentJsonl -Stdout '{"left":{"id":1},"right":{"id":2},"type":"P36_RECORD"}'
Write-P36TestResult 'Parent JSONL: same key in sibling objects valid' ([bool]$jr.AllAccepted -and @($jr.AcceptedObjects).Count -eq 1) 'unexpected rejection'
$jr = Invoke-P36ParseParentJsonl -Stdout '{"type":"P36_RECORD","s":"q\" b\\ s\/ \b\f\n\r\t"}'
Write-P36TestResult 'Parent JSONL: escaped quote/backslash valid' ([bool]$jr.AllAccepted -and @($jr.AcceptedObjects).Count -eq 1) 'unexpected rejection'

$mixed = '{"type":"P36_RECORD"}' + "`n" + '{"type":"P36_RECORD","type":"P36_RECORD"}' + "`n" + '{"type":"P36_SUMMARY"}'
$jr = Invoke-P36ParseParentJsonl -Stdout $mixed
$acceptedTypes = @($jr.AcceptedObjects | ForEach-Object { $_.type })
Write-P36TestResult 'Parent JSONL: mixed invalid batch exposes no records for processing' (-not [bool]$jr.AllAccepted -and $acceptedTypes.Count -eq 0 -and @($jr.AcceptedObjects).Count -eq 0 -and @($jr.ParseErrors).Count -eq 1) ("accepted=" + @($jr.AcceptedObjects).Count + " errors=" + (@($jr.ParseErrors) -join ','))

$emptyCases = @(
    @{ N = 'empty lines'; J = "`n`n  `n"; E = $true },
    @{ N = 'trailing newline'; J = '{"type":"P36_RECORD"}' + "`n"; E = $true }
)
foreach ($tc in $emptyCases) {
    $jr = Invoke-P36ParseParentJsonl -Stdout $tc.J
    if ($tc.N -eq 'trailing newline') {
        $ok = ([bool]$jr.AllAccepted -and @($jr.AcceptedObjects).Count -eq 1)
    } else {
        $ok = ([bool]$jr.AllAccepted -and @($jr.AcceptedObjects).Count -eq 0)
    }
    Write-P36TestResult ('Parent JSONL: ' + $tc.N) $ok ("accepted=" + @($jr.AcceptedObjects).Count)
}

# Syntax parsing (PowerShell 5.1 parser)
foreach ($pair in @(
    @{ N = 'json-strict-parser.ps1'; P = (Join-Path $buildDir 'json-strict-parser.ps1') },
    @{ N = 'shared-capability-parser.ps1'; P = (Join-Path $buildDir 'shared-capability-parser.ps1') },
    @{ N = 'parent-source.ps1'; P = (Join-Path $buildDir 'parent-source.ps1') },
    @{ N = 'child-source.ps1'; P = (Join-Path $buildDir 'child-source.ps1') },
    @{ N = 'launcher.ps1'; P = (Join-Path $buildDir 'launcher.ps1') })) {
    $tokens = $null; $errors = $null
    [System.Management.Automation.Language.Parser]::ParseFile($pair.P, [ref]$tokens, [ref]$errors) | Out-Null
    Write-P36TestResult ("Parse " + $pair.N) ($errors.Count -eq 0) ("errors=" + $errors.Count)
}

# Static execution-order check: no non-function top-level $privateConfig reference
# before the Get-PrivateConfig assignment.
function Test-P36TopLevelOrder {
    param([string]$Path)
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($Path, [ref]$tokens, [ref]$errors)
    $stmts = $ast.EndBlock.Statements
    $configIdx = -1
    for ($i = 0; $i -lt $stmts.Count; $i++) {
        if ($stmts[$i] -is [System.Management.Automation.Language.FunctionDefinitionAst]) { continue }
        if ($stmts[$i].Extent.Text -match '\$privateConfig\s*=\s*Get-PrivateConfig') { $configIdx = $i; break }
    }
    if ($configIdx -lt 0) { return 'no_config_load' }
    for ($i = 0; $i -lt $configIdx; $i++) {
        $s = $stmts[$i]
        if ($s -is [System.Management.Automation.Language.FunctionDefinitionAst]) { continue }
        if ($s.Extent.Text -match '\$privateConfig') { return 'early_config_ref' }
        if ($s.Extent.Text -match 'P36Interop\]::OpenProcess') { return 'early_native_operation' }
    }
    return 'OK'
}
Write-P36TestResult 'Parent has no top-level config/native use before config load' ((Test-P36TopLevelOrder -Path (Join-Path $buildDir 'parent-source.ps1')) -eq 'OK') 'ordering violation'
Write-P36TestResult 'Child has no top-level config/native use before config load' ((Test-P36TopLevelOrder -Path (Join-Path $buildDir 'child-source.ps1')) -eq 'OK') 'ordering violation'

# Static disclosure checks
Write-P36TestResult 'Parent has no dynamic identity/SID/PID reason interpolation' ($parentSource -notmatch 'elevation_type_\$elevType' -and $parentSource -notmatch 'unexpected_pid_\$' -and $parentSource -notmatch 'invalid_json: \$_' -and $parentSource -notmatch 'bad_openerr_\$' -and $parentSource -notmatch 'missing_pid_\$') 'dynamic interpolation found'
Write-P36TestResult 'Child has no dynamic identity/SID reason interpolation' ($childSource -notmatch 'elevation_type_\$tokenElevType' -and $childSource -notmatch 'unexpected_user_\$' -and $childSource -notmatch 'unexpected_sid_\$') 'dynamic interpolation found'
Write-P36TestResult 'Child does not emit live SID values' ($childSource -notmatch 'tokenUser\s*=\s*\$tokenUserSid' -and $childSource -notmatch 'restrictedList\s*=\s*\$restrictedList') 'live SID emission found'
Write-P36TestResult 'Parent child arguments carry only launcher and batch' ($parentSource -match '\$arguments = "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File' ) 'arguments check failed'

# ---- helper for cases ----
$baseRoot = New-P36SynthTempRoot -Prefix 'p36suite_'
function New-P36Case {
    param([string]$Name)
    $root = Join-Path $baseRoot ('c_' + $Name + '_' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    [System.IO.Directory]::CreateDirectory($root) | Out-Null
    $invPath = Join-Path $root 'inventory.json'
    $invInfo = New-P36SynthInventory -Path $invPath
    $rsa = New-P36SynthKey
    $cfgPath = Join-Path $root 'private-config.json'
    return @{ Root = $root; InventoryPath = $invPath; InventoryInfo = $invInfo; Rsa = $rsa; ConfigPath = $cfgPath }
}
function Protect-P36Case {
    param($Case)
    Set-P36SynthAcl -Path $Case.InventoryPath -IsDirectory $false
    Set-P36SynthAcl -Path $Case.Root -IsDirectory $true
    Set-P36SynthAcl -Path $Case.ConfigPath -IsDirectory $false
}
function Close-P36Case {
    param($Case)
    try { $Case.Rsa.Dispose() } catch { }
    Remove-P36SynthTempRoot $Case.Root
}

# Helper to create signed config and lock ACLs
function New-P36SignedCase {
    param([string]$Name, [hashtable]$Overrides = @{})
    $case = New-P36Case -Name $Name
    $cfg = New-P36SynthConfig -ConfigPath $case.ConfigPath -InventoryPath $case.InventoryPath -InventoryInfo $case.InventoryInfo -Rsa $case.Rsa -Overrides $Overrides
    $case['Config'] = $cfg
    Protect-P36Case -Case $case
    return $case
}

# ---- valid config + inventory ----
$caseValid = New-P36SignedCase -Name 'valid'
$r = Get-PrivateConfig -TestMode -TestPublicKey $caseValid.Rsa -TestConfigPath $caseValid.ConfigPath
Write-P36TestResult 'Valid signed config accepted' ($null -ne $r -and $script:P36_CONFIG_REASON -eq 'OK') ("reason=" + $script:P36_CONFIG_REASON)
Write-P36TestResult 'Valid config fields preserve synthetic values' ($null -ne $r -and $r.expectedCapabilitySids.Count -eq 3) 'field mismatch'
$invRes = Get-CapabilitySidInventory -Path $caseValid.InventoryPath -ExpectedRawHash $caseValid.InventoryInfo.RawHash -ExpectedSortedHash $caseValid.InventoryInfo.SortedHash
Write-P36TestResult 'Synthetic inventory parser returns 141 SIDs' ($null -ne $invRes -and $invRes.Count -eq 141 -and $script:P36_INVENTORY_REASON -eq 'OK') ("reason=" + $script:P36_INVENTORY_REASON)
Close-P36Case $caseValid

# ---- signature tests ----
$caseTamper = New-P36Case -Name 'tamper2'
$cfg = New-P36SynthConfig -ConfigPath $caseTamper.ConfigPath -InventoryPath $caseTamper.InventoryPath -InventoryInfo $caseTamper.InventoryInfo -Rsa $caseTamper.Rsa
$cfg['expectedCallerIdentity'] = 'SYNTHHOST\tampered'
Write-P36SynthConfigFile -Path $caseTamper.ConfigPath -Config $cfg
Protect-P36Case $caseTamper
$r = Get-PrivateConfig -TestMode -TestPublicKey $caseTamper.Rsa -TestConfigPath $caseTamper.ConfigPath
Write-P36TestResult 'Tampered signed config rejected' ($null -eq $r -and $script:P36_CONFIG_REASON -eq 'config_signature_invalid') ("reason=" + $script:P36_CONFIG_REASON)
Close-P36Case $caseTamper

$caseWrongKey = New-P36Case -Name 'wrongkey'
$otherKey = New-P36SynthKey
$cfg = New-P36SynthConfig -ConfigPath $caseWrongKey.ConfigPath -InventoryPath $caseWrongKey.InventoryPath -InventoryInfo $caseWrongKey.InventoryInfo -Rsa $caseWrongKey.Rsa
Protect-P36Case $caseWrongKey
$r = Get-PrivateConfig -TestMode -TestPublicKey $otherKey -TestConfigPath $caseWrongKey.ConfigPath
Write-P36TestResult 'Config signed with wrong key rejected' ($null -eq $r -and $script:P36_CONFIG_REASON -eq 'config_signature_invalid') ("reason=" + $script:P36_CONFIG_REASON)
$otherKey.Dispose(); Close-P36Case $caseWrongKey

# ---- failure modes ----
function Invoke-P36ConfigFailure {
    param([string]$Name, [hashtable]$Overrides = @{}, [string]$RawContent = '', [switch]$Raw)
    $case = New-P36Case -Name $Name
    if ($Raw) {
        Write-P36SynthUtf8File -Path $case.ConfigPath -Content $RawContent
    } else {
        $cfg = New-P36SynthConfig -ConfigPath $case.ConfigPath -InventoryPath $case.InventoryPath -InventoryInfo $case.InventoryInfo -Rsa $case.Rsa -Overrides $Overrides
    }
    Protect-P36Case $case
    $res = Get-PrivateConfig -TestMode -TestPublicKey $case.Rsa -TestConfigPath $case.ConfigPath
    $reason = $script:P36_CONFIG_REASON
    $ok = ($null -eq $res)
    Close-P36Case $case
    return @{ Ok = $ok; Reason = $reason }
}

$out = Invoke-P36ConfigFailure -Name 'empty_sig' -Overrides @{ signature = '' }
Write-P36TestResult 'Empty signature rejected' ($out.Ok -and $out.Reason -eq 'config_invalid_signature') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'missing_sig' -Overrides @{ signature = '__REMOVE__' }
Write-P36TestResult 'Missing signature field rejected' ($out.Ok -and $out.Reason -eq 'config_missing_field') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'unknown_field' -Overrides @{ unexpectedField = 'x' }
Write-P36TestResult 'Unknown config field rejected' ($out.Ok -and $out.Reason -eq 'config_unknown_field') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'missing_field' -Overrides @{ capabilityInventoryPath = '__REMOVE__' }
Write-P36TestResult 'Missing required field rejected' ($out.Ok -and $out.Reason -eq 'config_missing_field') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'wrong_type' -Overrides @{ expectedCapabilitySids = 'not-an-array' }
Write-P36TestResult 'Wrong config field type rejected' ($out.Ok -and $out.Reason -eq 'config_wrong_type') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'dup_sid' -Overrides @{ expectedCapabilitySids = @('S-1-5-21-4242424242-4242424242-4242424242-6001','S-1-5-21-4242424242-4242424242-4242424242-6001') }
Write-P36TestResult 'Duplicate capability SIDs rejected' ($out.Ok -and $out.Reason -eq 'config_duplicate_sid') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'bad_sid' -Overrides @{ expectedUserSid = 'not-a-sid' }
Write-P36TestResult 'Invalid SID format rejected' ($out.Ok -and $out.Reason -eq 'config_invalid_sid') ("reason=" + $out.Reason)
$baseSid = 'S-1-5-21-4242424242-4242424242-4242424242-'
$sid1 = @(($baseSid + '6001'))
$sid2 = @(($baseSid + '6001'), ($baseSid + '6002'))
$sid4 = @(($baseSid + '6001'), ($baseSid + '6002'), ($baseSid + '6003'), ($baseSid + '6004'))
$sidDup = @(($baseSid + '6001'), ($baseSid + '6001'), ($baseSid + '6002'))
$sidBad = @(($baseSid + '6001'), ($baseSid + '6002'), 'not-a-sid')
$sidWrongType = @(($baseSid + '6001'), ($baseSid + '6002'), 6003)
$out = Invoke-P36ConfigFailure -Name 'sid_1' -Overrides @{ expectedCapabilitySids = $sid1 }
Write-P36TestResult 'Capability SID cardinality 1 rejected' ($out.Ok -and $out.Reason -eq 'config_invalid_sid') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'sid_2' -Overrides @{ expectedCapabilitySids = $sid2 }
Write-P36TestResult 'Capability SID cardinality 2 rejected' ($out.Ok -and $out.Reason -eq 'config_invalid_sid') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'sid_4' -Overrides @{ expectedCapabilitySids = $sid4 }
Write-P36TestResult 'Capability SID cardinality 4 rejected' ($out.Ok -and $out.Reason -eq 'config_invalid_sid') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'sid_dup3' -Overrides @{ expectedCapabilitySids = $sidDup }
Write-P36TestResult '3 capability SID entries with duplicate rejected' ($out.Ok -and $out.Reason -eq 'config_duplicate_sid') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'sid_bad3' -Overrides @{ expectedCapabilitySids = $sidBad }
Write-P36TestResult '3 capability SID entries with invalid syntax rejected' ($out.Ok -and $out.Reason -eq 'config_invalid_sid') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'sid_type3' -Overrides @{ expectedCapabilitySids = $sidWrongType }
Write-P36TestResult '3 capability SID entries with wrong element type rejected' ($out.Ok -and $out.Reason -eq 'config_invalid_sid') ("reason=" + $out.Reason)
$sid3 = @(($baseSid + '6001'), ($baseSid + '6002'), ($baseSid + '6003'))
$caseSid3 = New-P36SignedCase -Name 'sid_3_ok' -Overrides @{ expectedCapabilitySids = $sid3 }
$r = Get-PrivateConfig -TestMode -TestPublicKey $caseSid3.Rsa -TestConfigPath $caseSid3.ConfigPath
Write-P36TestResult 'Capability SID cardinality 3 accepted with exact values' ($null -ne $r -and $script:P36_CONFIG_REASON -eq 'OK' -and $r.expectedCapabilitySids.Count -eq 3 -and $r.expectedCapabilitySids[0] -eq $sid3[0] -and $r.expectedCapabilitySids[1] -eq $sid3[1] -and $r.expectedCapabilitySids[2] -eq $sid3[2]) ("reason=" + $script:P36_CONFIG_REASON)
Close-P36Case $caseSid3
$out = Invoke-P36ConfigFailure -Name 'bad_hash' -Overrides @{ expectedRawInventoryHash = 'xyz' }
Write-P36TestResult 'Invalid hash format rejected' ($out.Ok -and $out.Reason -eq 'config_invalid_hash') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'bad_ver' -Overrides @{ version = 2 }
Write-P36TestResult 'Unsupported config version rejected' ($out.Ok -and $out.Reason -eq 'config_unsupported_version') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'missing_ver' -Overrides @{ version = '__REMOVE__' }
Write-P36TestResult 'Missing config version rejected' ($out.Ok -and $out.Reason -eq 'config_missing_field') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'string_ver' -Overrides @{ version = '1' }
Write-P36TestResult 'String config version rejected' ($out.Ok -and $out.Reason -eq 'config_wrong_type') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'true_ver' -Overrides @{ version = $true }
Write-P36TestResult 'Boolean true config version rejected' ($out.Ok -and $out.Reason -eq 'config_wrong_type') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'false_ver' -Overrides @{ version = $false }
Write-P36TestResult 'Boolean false config version rejected' ($out.Ok -and $out.Reason -eq 'config_wrong_type') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'double_ver' -Overrides @{ version = [double]1.0 }
Write-P36TestResult 'Floating-point config version 1.0 rejected' ($out.Ok -and $out.Reason -eq 'config_wrong_type') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'null_ver' -Overrides @{ version = $null }
Write-P36TestResult 'Null config version rejected' ($out.Ok -and $out.Reason -eq 'config_wrong_type') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'zero_ver' -Overrides @{ version = 0 }
Write-P36TestResult 'Zero config version rejected' ($out.Ok -and $out.Reason -eq 'config_unsupported_version') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'large_ver' -Overrides @{ version = [long]9223372036854775807 }
Write-P36TestResult 'Unsupported config version value rejected' ($out.Ok -and $out.Reason -eq 'config_unsupported_version') ("reason=" + $out.Reason)

$rawVersionCases = @(
    @{ Name = 'raw_exp_ver'; Json = '{"version":1e0}' },
    @{ Name = 'raw_exp_upper_ver'; Json = '{"version":1E+0}' },
    @{ Name = 'raw_fraction_ver'; Json = '{"version":1.0}' },
    @{ Name = 'raw_overflow_ver'; Json = '{"version":92233720368547758070}' }
)
foreach ($rawCase in $rawVersionCases) {
    $case = New-P36Case -Name $rawCase.Name
    $cfg = New-P36SynthConfig -InventoryPath $case.InventoryPath -InventoryInfo $case.InventoryInfo -Rsa $case.Rsa
    $rawJson = $cfg | ConvertTo-Json -Depth 10 -Compress
    $rawJson = [regex]::Replace($rawJson, '"version"\s*:\s*(?:[^,\}\]]+)', '"version":' + ([regex]::Match($rawCase.Json, '"version"\s*:\s*([^,\}\]]+)').Groups[1].Value))
    $rawObj = $rawJson | ConvertFrom-Json
    $canonicalObj = [ordered]@{}
    foreach ($field in @($script:P36SynthAllowedFields | Where-Object { $_ -ne 'signature' } | Sort-Object)) {
        if ($rawObj.PSObject.Properties.Name -contains $field) {
            $canonicalObj[$field] = $rawObj.$field
        }
    }
    $canonicalBytes = [System.Text.Encoding]::UTF8.GetBytes(($canonicalObj | ConvertTo-Json -Compress -Depth 10))
    $signatureBytes = $case.Rsa.SignData($canonicalBytes, [System.Security.Cryptography.HashAlgorithmName]::SHA256, [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
    $signatureB64 = [System.Convert]::ToBase64String($signatureBytes)
    $rawJson = [regex]::Replace($rawJson, '"signature"\s*:\s*"[^"]*"', '"signature":"' + $signatureB64 + '"')
    Write-P36SynthUtf8File -Path $case.ConfigPath -Content $rawJson
    Protect-P36Case $case
    $r = Get-PrivateConfig -TestMode -TestPublicKey $case.Rsa -TestConfigPath $case.ConfigPath
    Write-P36TestResult ('Raw config version ' + $rawCase.Name + ' rejected') ($null -eq $r -and $script:P36_CONFIG_REASON -eq 'config_wrong_type') ("reason=" + $script:P36_CONFIG_REASON)
    Close-P36Case $case
}
$out = Invoke-P36ConfigFailure -Name 'malformed' -Raw -RawContent '{"version":1,'
Write-P36TestResult 'Malformed JSON rejected' ($out.Ok -and $out.Reason -eq 'config_malformed_json') ("reason=" + $out.Reason)
$out = Invoke-P36ConfigFailure -Name 'empty' -Raw -RawContent ''
Write-P36TestResult 'Empty config rejected' ($out.Ok -and $out.Reason -eq 'config_empty') ("reason=" + $out.Reason)

# Duplicate JSON key rejected before parse
$dupRaw = '{"version":1,"version":1}'
$out = Invoke-P36ConfigFailure -Name 'dup_key' -Raw -RawContent $dupRaw
Write-P36TestResult 'Duplicate JSON key rejected' ($out.Ok -and $out.Reason -eq 'config_duplicate_key') ("reason=" + $out.Reason)
$dupEscRaw = '{"version":1,"\u0076ersion":1}'
$out = Invoke-P36ConfigFailure -Name 'dup_key_esc' -Raw -RawContent $dupEscRaw
Write-P36TestResult 'Escaped-equivalent JSON key rejected' ($out.Ok -and $out.Reason -eq 'config_duplicate_key') ("reason=" + $out.Reason)
$rootArrayRaw = '[1,2,3]'
$out = Invoke-P36ConfigFailure -Name 'root_array' -Raw -RawContent $rootArrayRaw
Write-P36TestResult 'Invalid config root type rejected' ($out.Ok -and $out.Reason -eq 'config_wrong_type') ("reason=" + $out.Reason)
Write-P36TestResult 'Duplicate-key detector accepts unique JSON' (Test-NoDuplicateJsonKeys -JsonStr '{"a":1,"b":2}') 'unique rejected'
Write-P36TestResult 'Duplicate-key detector rejects duplicate JSON' (-not (Test-NoDuplicateJsonKeys -JsonStr '{"a":1,"a":2}')) 'duplicate accepted'

# BOM / invalid UTF-8
$caseBom = New-P36Case -Name 'bom'
[System.IO.File]::WriteAllBytes($caseBom.ConfigPath, [byte[]](0xEF,0xBB,0xBF,0x7B,0x7D))
Protect-P36Case $caseBom
$r = Get-PrivateConfig -TestMode -TestPublicKey $caseBom.Rsa -TestConfigPath $caseBom.ConfigPath
Write-P36TestResult 'UTF-8 BOM rejected' ($null -eq $r -and $script:P36_CONFIG_REASON -eq 'config_invalid_encoding') ("reason=" + $script:P36_CONFIG_REASON)
Close-P36Case $caseBom

$caseUtf = New-P36Case -Name 'badutf8'
[System.IO.File]::WriteAllBytes($caseUtf.ConfigPath, [byte[]](0x7B,0xFF,0xFE,0x7D))
Protect-P36Case $caseUtf
$r = Get-PrivateConfig -TestMode -TestPublicKey $caseUtf.Rsa -TestConfigPath $caseUtf.ConfigPath
Write-P36TestResult 'Invalid UTF-8 rejected' ($null -eq $r -and $script:P36_CONFIG_REASON -eq 'config_invalid_encoding') ("reason=" + $script:P36_CONFIG_REASON)
Close-P36Case $caseUtf

# trust anchor unconfigured (production path; no test override)
$r = Get-PrivateConfig
Write-P36TestResult 'Production trust anchor unconfigured fails closed' ($null -eq $r -and $script:P36_CONFIG_REASON -eq 'config_trust_anchor_unconfigured') ("reason=" + $script:P36_CONFIG_REASON)

# ---- ACL / ownership real NTFS tests ----
function Invoke-P36AclCase {
    param([string]$Name, [scriptblock]$AclCustomizer)
    $case = New-P36Case -Name $Name
    New-P36SynthConfig -ConfigPath $case.ConfigPath -InventoryPath $case.InventoryPath -InventoryInfo $case.InventoryInfo -Rsa $case.Rsa | Out-Null
    # default valid ACL for inventory; customize config file or root
    Set-P36SynthAcl -Path $case.InventoryPath -IsDirectory $false
    & $AclCustomizer $case
    $res = Get-PrivateConfig -TestMode -TestPublicKey $case.Rsa -TestConfigPath $case.ConfigPath
    $reason = $script:P36_CONFIG_REASON
    Close-P36Case $case
    return @{ Ok = ($null -eq $res); Reason = $reason }
}

$out = Invoke-P36AclCase -Name 'acl_unprotected' -AclCustomizer { param($c) Set-P36SynthAcl -Path $c.Root -IsDirectory $true -Unprotected; Set-P36SynthAcl -Path $c.ConfigPath -IsDirectory $false -Unprotected }
Write-P36TestResult 'Unprotected/inherited config DACL rejected' ($out.Ok -and $out.Reason -eq 'config_acl_not_protected') ("reason=" + $out.Reason)
$out = Invoke-P36AclCase -Name 'acl_no_runtime' -AclCustomizer { param($c) Set-P36SynthAcl -Path $c.Root -IsDirectory $true; Set-P36SynthAcl -Path $c.ConfigPath -IsDirectory $false -OmitRuntime }
Write-P36TestResult 'Missing runtime ACE rejected' ($out.Ok -and ($out.Reason -eq 'config_acl_missing_runtime' -or $out.Reason -eq 'config_open_failed')) ("reason=" + $out.Reason)
$out = Invoke-P36AclCase -Name 'acl_no_system' -AclCustomizer { param($c) Set-P36SynthAcl -Path $c.Root -IsDirectory $true; Set-P36SynthAcl -Path $c.ConfigPath -IsDirectory $false -OmitSystem }
Write-P36TestResult 'Missing SYSTEM ACE rejected' ($out.Ok -and $out.Reason -eq 'config_acl_missing_system') ("reason=" + $out.Reason)
$out = Invoke-P36AclCase -Name 'acl_no_admin' -AclCustomizer { param($c) Set-P36SynthAcl -Path $c.Root -IsDirectory $true; Set-P36SynthAcl -Path $c.ConfigPath -IsDirectory $false -OmitAdmin }
Write-P36TestResult 'Missing Administrators ACE rejected' ($out.Ok -and $out.Reason -eq 'config_acl_missing_admin') ("reason=" + $out.Reason)
$out = Invoke-P36AclCase -Name 'acl_admin_weak' -AclCustomizer { param($c) Set-P36SynthAcl -Path $c.Root -IsDirectory $true; Set-P36SynthAcl -Path $c.ConfigPath -IsDirectory $false -AdminRights 'Read' }
Write-P36TestResult 'Insufficient Administrators rights rejected' ($out.Ok -and $out.Reason -eq 'config_acl_admin_rights_insufficient') ("reason=" + $out.Reason)
$out = Invoke-P36AclCase -Name 'acl_runtime_write' -AclCustomizer { param($c) Set-P36SynthAcl -Path $c.Root -IsDirectory $true; Set-P36SynthAcl -Path $c.ConfigPath -IsDirectory $false -RuntimeRights 'Modify' }
Write-P36TestResult 'Excessive runtime write rights rejected' ($out.Ok -and $out.Reason -eq 'config_acl_runtime_rights_excessive') ("reason=" + $out.Reason)
$out = Invoke-P36AclCase -Name 'acl_runtime_weak' -AclCustomizer { param($c) Set-P36SynthAcl -Path $c.Root -IsDirectory $true; Set-P36SynthAcl -Path $c.ConfigPath -IsDirectory $false -RuntimeRights 'Synchronize' }
Write-P36TestResult 'Insufficient runtime read rights rejected' ($out.Ok -and $out.Reason -eq 'config_acl_runtime_rights_missing') ("reason=" + $out.Reason)
$out = Invoke-P36AclCase -Name 'acl_unexpected' -AclCustomizer { param($c) Set-P36SynthAcl -Path $c.Root -IsDirectory $true; Set-P36SynthAcl -Path $c.ConfigPath -IsDirectory $false -AddUnexpectedUsers }
Write-P36TestResult 'Unexpected identity ACE rejected' ($out.Ok -and $out.Reason -eq 'config_acl_unexpected_identity') ("reason=" + $out.Reason)
$out = Invoke-P36AclCase -Name 'acl_deny' -AclCustomizer { param($c) Set-P36SynthAcl -Path $c.Root -IsDirectory $true; Set-P36SynthAcl -Path $c.ConfigPath -IsDirectory $false -AddDenyRuntime }
Write-P36TestResult 'Deny ACE rejected' ($out.Ok -and $out.Reason -eq 'config_acl_unsupported_ace') ("reason=" + $out.Reason)

# Policy unit tests with synthetic security results
function New-P36SynthSecurityResult {
    param([string]$OwnerSid, [bool]$Protected = $true, [array]$Aces)
    return [pscustomobject]@{ Ok = $true; ErrorCode = 'OK'; OwnerSid = $OwnerSid; DaclProtected = $Protected; Aces = $Aces }
}
function New-P36SynthAce {
    param([string]$Sid, [int]$Mask = 0x1F01FF, [int]$Type = 0, [bool]$Inherited = $false)
    return [pscustomobject]@{ Sid = $Sid; AccessMask = $Mask; AceType = $Type; AceFlags = 0; IsInherited = $Inherited }
}
$rt = Get-P36SynthRuntimeSid
$goodAces = @(
    (New-P36SynthAce -Sid 'S-1-5-18'),
    (New-P36SynthAce -Sid 'S-1-5-32-544'),
    (New-P36SynthAce -Sid $rt -Mask 0x120089)
)
$sec = New-P36SynthSecurityResult -OwnerSid 'S-1-5-32-544' -Aces $goodAces
Write-P36TestResult 'ACL policy accepts canonical descriptor' ($null -eq (Test-P36ObjectSecurityPolicy -SecurityResult $sec -IsDirectory $false -RuntimeSid $rt -ReasonPrefix 'config')) 'unexpected reject'
$secBadOwner = New-P36SynthSecurityResult -OwnerSid 'S-1-5-21-1111111111-2222222222-3333333333-1009' -Aces $goodAces
Write-P36TestResult 'ACL policy rejects unexpected owner' ((Test-P36ObjectSecurityPolicy -SecurityResult $secBadOwner -IsDirectory $false -RuntimeSid $rt -ReasonPrefix 'config') -eq 'config_owner_not_allowed') 'owner accepted'
$secInherited = New-P36SynthSecurityResult -OwnerSid 'S-1-5-32-544' -Aces @((New-P36SynthAce -Sid 'S-1-5-18'),(New-P36SynthAce -Sid 'S-1-5-32-544'),(New-P36SynthAce -Sid $rt -Mask 0x120089 -Inherited $true))
Write-P36TestResult 'ACL policy rejects inherited ACE' ((Test-P36ObjectSecurityPolicy -SecurityResult $secInherited -IsDirectory $false -RuntimeSid $rt -ReasonPrefix 'config') -eq 'config_acl_inherited_entry') 'inherited accepted'
$secDup = New-P36SynthSecurityResult -OwnerSid 'S-1-5-32-544' -Aces @((New-P36SynthAce -Sid 'S-1-5-18'),(New-P36SynthAce -Sid 'S-1-5-32-544'),(New-P36SynthAce -Sid 'S-1-5-32-544'),(New-P36SynthAce -Sid $rt -Mask 0x120089))
Write-P36TestResult 'ACL policy rejects duplicate identity ACE' ((Test-P36ObjectSecurityPolicy -SecurityResult $secDup -IsDirectory $false -RuntimeSid $rt -ReasonPrefix 'config') -eq 'config_acl_duplicate_identity') 'duplicate accepted'
$secMissing = New-P36SynthSecurityResult -OwnerSid 'S-1-5-32-544' -Aces @((New-P36SynthAce -Sid 'S-1-5-18'),(New-P36SynthAce -Sid 'S-1-5-32-544'))
Write-P36TestResult 'ACL policy rejects missing runtime ACE' ((Test-P36ObjectSecurityPolicy -SecurityResult $secMissing -IsDirectory $false -RuntimeSid $rt -ReasonPrefix 'config') -eq 'config_acl_missing_runtime') 'missing accepted'

# ---- Reparse / path tests ----
$caseJunction = New-P36Case -Name 'junction_target'
New-P36SynthConfig -ConfigPath $caseJunction.ConfigPath -InventoryPath $caseJunction.InventoryPath -InventoryInfo $caseJunction.InventoryInfo -Rsa $caseJunction.Rsa | Out-Null
Protect-P36Case $caseJunction
$linkPath = Join-Path $baseRoot ('jl_' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Junction -Path $linkPath -Target $caseJunction.Root | Out-Null
$jConfigPath = Join-Path $linkPath 'private-config.json'
$r = Get-PrivateConfig -TestMode -TestPublicKey $caseJunction.Rsa -TestConfigPath $jConfigPath
Write-P36TestResult 'Directory junction redirection rejected' ($null -eq $r -and $script:P36_CONFIG_REASON -eq 'config_reparse_point') ("reason=" + $script:P36_CONFIG_REASON)
try { Remove-Item -LiteralPath $linkPath -Force -ErrorAction SilentlyContinue } catch { }
Close-P36Case $caseJunction

$casePath = New-P36SignedCase -Name 'paths'
$r = Get-PrivateConfig -TestMode -TestPublicKey $casePath.Rsa -TestConfigPath '\\synthetic-server\share\private-config.json'
Write-P36TestResult 'UNC configuration path rejected' ($null -eq $r -and $script:P36_CONFIG_REASON -eq 'config_disallowed_path') ("reason=" + $script:P36_CONFIG_REASON)
$r = Get-PrivateConfig -TestMode -TestPublicKey $casePath.Rsa -TestConfigPath (Join-Path $casePath.Root '..\..\private-config.json')
Write-P36TestResult 'Traversal configuration path rejected' ($null -eq $r -and $script:P36_CONFIG_REASON -eq 'config_disallowed_path') ("reason=" + $script:P36_CONFIG_REASON)
$r = Get-PrivateConfig -TestMode -TestPublicKey $casePath.Rsa -TestConfigPath (Join-Path $casePath.Root 'missing-config.json')
Write-P36TestResult 'Missing configuration file rejected' ($null -eq $r -and $script:P36_CONFIG_REASON -eq 'config_path_not_found') ("reason=" + $script:P36_CONFIG_REASON)
$r = Get-PrivateConfig -TestMode -TestPublicKey $casePath.Rsa -TestConfigPath 'Z:\p36-nonexistent\private-config.json'
Write-P36TestResult 'Non-fixed-volume configuration path rejected' ($null -eq $r -and ($script:P36_CONFIG_REASON -eq 'config_not_local_volume' -or $script:P36_CONFIG_REASON -eq 'config_disallowed_path')) ("reason=" + $script:P36_CONFIG_REASON)
Close-P36Case $casePath

# Inventory security rejection
$caseInvAcl = New-P36Case -Name 'inv_acl'
New-P36SynthConfig -ConfigPath $caseInvAcl.ConfigPath -InventoryPath $caseInvAcl.InventoryPath -InventoryInfo $caseInvAcl.InventoryInfo -Rsa $caseInvAcl.Rsa | Out-Null
Set-P36SynthAcl -Path $caseInvAcl.InventoryPath -IsDirectory $false -OmitRuntime
Set-P36SynthAcl -Path $caseInvAcl.Root -IsDirectory $true
Set-P36SynthAcl -Path $caseInvAcl.ConfigPath -IsDirectory $false
$r = Get-PrivateConfig -TestMode -TestPublicKey $caseInvAcl.Rsa -TestConfigPath $caseInvAcl.ConfigPath
Write-P36TestResult 'Insecure inventory ACL rejected by config validation' ($null -eq $r -and ($script:P36_CONFIG_REASON -like 'config_inventory_acl_*' -or $script:P36_CONFIG_REASON -eq 'config_inventory_open_failed')) ("reason=" + $script:P36_CONFIG_REASON)
Close-P36Case $caseInvAcl

# Inventory hash mismatch
$caseHash = New-P36Case -Name 'inv_hash'
New-P36SynthConfig -ConfigPath $caseHash.ConfigPath -InventoryPath $caseHash.InventoryPath -InventoryInfo $caseHash.InventoryInfo -Rsa $caseHash.Rsa | Out-Null
Protect-P36Case $caseHash
$wrongHash = ('0' * 64)
$invRes = Get-CapabilitySidInventory -Path $caseHash.InventoryPath -ExpectedRawHash $wrongHash -ExpectedSortedHash $caseHash.InventoryInfo.SortedHash
Write-P36TestResult 'Wrong raw inventory fingerprint rejected' ($null -eq $invRes -and $script:P36_INVENTORY_REASON -eq 'inventory_raw_hash_mismatch') ("reason=" + $script:P36_INVENTORY_REASON)
$invRes = Get-CapabilitySidInventory -Path $caseHash.InventoryPath -ExpectedRawHash $caseHash.InventoryInfo.RawHash -ExpectedSortedHash $wrongHash
Write-P36TestResult 'Wrong sorted inventory fingerprint rejected' ($null -eq $invRes -and $script:P36_INVENTORY_REASON -eq 'inventory_sorted_hash_mismatch') ("reason=" + $script:P36_INVENTORY_REASON)
Close-P36Case $caseHash

# ---- launcher / package integrity ----
function Get-P36PackageFromLauncher {
    param([string]$LauncherText)
    $hashMatch = [regex]::Match($LauncherText, '\$expectedHash\s*=\s*"([0-9a-fA-F]{64})"')
    $payloadMatch = [regex]::Match($LauncherText, '\$payloadBase64\s*=\s*"([^"]+)"')
    if (-not $hashMatch.Success -or -not $payloadMatch.Success) { return $null }
    $expected = $hashMatch.Groups[1].Value.ToLower()
    $b64 = $payloadMatch.Groups[1].Value
    $compressed = [System.Convert]::FromBase64String($b64)
    $ms = New-Object System.IO.MemoryStream(,$compressed)
    $gz = New-Object System.IO.Compression.GZipStream($ms, [System.IO.Compression.CompressionMode]::Decompress)
    $out = New-Object System.IO.MemoryStream
    $gz.CopyTo($out)
    $gz.Close(); $ms.Close()
    $pkg = $out.ToArray(); $out.Close()
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $computed = [System.BitConverter]::ToString($sha.ComputeHash($pkg)).Replace('-','').ToLower()
    $magic = [System.Text.Encoding]::ASCII.GetString($pkg, 0, 7)
    $version = $pkg[7]
    $count = [System.BitConverter]::ToUInt32($pkg, 8)
    $offset = 12
    $comps = @{}
    for ($i = 0; $i -lt $count; $i++) {
        $nLen = [System.BitConverter]::ToUInt32($pkg, $offset); $offset += 4
        $name = [System.Text.Encoding]::UTF8.GetString($pkg, $offset, $nLen); $offset += $nLen
        $dLen = [System.BitConverter]::ToUInt32($pkg, $offset); $offset += 4
        $data = New-Object byte[] $dLen
        [Array]::Copy($pkg, $offset, $data, 0, $dLen); $offset += $dLen
        $comps[$name] = $data
    }
    $trailing = $pkg.Length - $offset
    return @{ Expected = $expected; Computed = $computed; Magic = $magic; Version = $version; Count = $count; Components = $comps; Trailing = $trailing; Package = $pkg }
}
$pkgInfo = Get-P36PackageFromLauncher -LauncherText $launcherSource
Write-P36TestResult 'Launcher package decodes and hash matches' ($null -ne $pkgInfo -and $pkgInfo.Magic -eq 'P36PKG2' -and $pkgInfo.Version -eq 2 -and $pkgInfo.Count -eq 6 -and $pkgInfo.Computed -eq $pkgInfo.Expected -and $pkgInfo.Trailing -eq 0) 'package metadata mismatch'
$allMatch = $true
if ($null -ne $pkgInfo) {
    foreach ($n in @('interop.cs','json-strict-parser.ps1','shared-capability-parser.ps1','manifest.json','parent-source.ps1','child-source.ps1')) {
        $standalone = [System.IO.File]::ReadAllBytes((Join-Path $buildDir $n))
        if (-not $pkgInfo.Components.ContainsKey($n)) { $allMatch = $false; continue }
        if ($pkgInfo.Components[$n].Length -ne $standalone.Length) { $allMatch = $false; continue }
        for ($b = 0; $b -lt $standalone.Length; $b++) { if ($pkgInfo.Components[$n][$b] -ne $standalone[$b]) { $allMatch = $false; break } }
    }
}
Write-P36TestResult 'All embedded components match standalone files byte-for-byte' $allMatch 'component mismatch'

# Rebuild determinism: recompute package from components and compare
$order = @('interop.cs','json-strict-parser.ps1','shared-capability-parser.ps1','manifest.json','parent-source.ps1','child-source.ps1')
$ms = New-Object System.IO.MemoryStream
$bw = New-Object System.IO.BinaryWriter($ms, [System.Text.Encoding]::UTF8)
$bw.Write([System.Text.Encoding]::ASCII.GetBytes('P36PKG2'))
$bw.Write([byte]2)
$bw.Write([uint32]$order.Count)
foreach ($n in $order) {
    $bytes = [System.IO.File]::ReadAllBytes((Join-Path $buildDir $n))
    $nb = [System.Text.Encoding]::UTF8.GetBytes($n)
    $bw.Write([uint32]$nb.Length); $bw.Write($nb); $bw.Write([uint32]$bytes.Length); $bw.Write($bytes)
}
$bw.Flush(); $rebuilt = $ms.ToArray(); $bw.Close(); $ms.Close()
$rebuiltHash = [System.BitConverter]::ToString([System.Security.Cryptography.SHA256]::Create().ComputeHash($rebuilt)).Replace('-','').ToLower()
Write-P36TestResult 'Rebuilt package matches embedded package bytes' ($null -ne $pkgInfo -and $rebuiltHash -eq $pkgInfo.Computed -and $rebuilt.Length -eq $pkgInfo.Package.Length) 'rebuild mismatch'

# Tampered launcher rejected by subprocess
$tamperLauncher = $launcherSource -replace '\$expectedHash\s*=\s*"[0-9a-fA-F]{64}"', ('$expectedHash = "' + ('0' * 64) + '"')
$tmpTamper = Join-Path $baseRoot 'launcher_tampered.ps1'
[System.IO.File]::WriteAllText($tmpTamper, $tamperLauncher, (New-Object System.Text.UTF8Encoding($false)))
$psi2 = New-Object System.Diagnostics.ProcessStartInfo
$psi2.FileName = (Join-Path $PSHOME 'powershell.exe')
$psi2.Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $tmpTamper + '"'
$psi2.UseShellExecute = $false; $psi2.RedirectStandardOutput = $true; $psi2.RedirectStandardError = $true; $psi2.CreateNoWindow = $true
$proc2 = [System.Diagnostics.Process]::Start($psi2)
$tOut = $proc2.StandardOutput.ReadToEnd(); $tErr = $proc2.StandardError.ReadToEnd(); $proc2.WaitForExit()
$tText = $tOut + "`n" + $tErr
Write-P36TestResult 'Tampered launcher package rejected' ($proc2.ExitCode -ne 0 -and $tText -match 'INTEGRITY FAILURE') ("exit=" + $proc2.ExitCode)
Remove-Item -LiteralPath $tmpTamper -Force -ErrorAction SilentlyContinue

# Production launcher fails closed without trust anchor
$psi3 = New-Object System.Diagnostics.ProcessStartInfo
$psi3.FileName = (Join-Path $PSHOME 'powershell.exe')
$psi3.Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + (Join-Path $buildDir 'launcher.ps1') + '" -Mode Parent'
$psi3.UseShellExecute = $false; $psi3.RedirectStandardOutput = $true; $psi3.RedirectStandardError = $true; $psi3.CreateNoWindow = $true
$proc3 = [System.Diagnostics.Process]::Start($psi3)
$pOut = $proc3.StandardOutput.ReadToEnd(); $pErr = $proc3.StandardError.ReadToEnd(); $proc3.WaitForExit()
$pText = $pOut + "`n" + $pErr
Write-P36TestResult 'Production Parent fails closed when trust anchor unconfigured' ($proc3.ExitCode -ne 0 -and $pText -match 'config_trust_anchor_unconfigured') ("exit=" + $proc3.ExitCode)

$psi4 = New-Object System.Diagnostics.ProcessStartInfo
$psi4.FileName = (Join-Path $PSHOME 'powershell.exe')
$psi4.Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + (Join-Path $buildDir 'launcher.ps1') + '" -Mode Child -BatchNumber 1'
$psi4.UseShellExecute = $false; $psi4.RedirectStandardOutput = $true; $psi4.RedirectStandardError = $true; $psi4.CreateNoWindow = $true
$proc4 = [System.Diagnostics.Process]::Start($psi4)
$cOut = $proc4.StandardOutput.ReadToEnd(); $cErr = $proc4.StandardError.ReadToEnd(); $proc4.WaitForExit()
$cText = $cOut + "`n" + $cErr
Write-P36TestResult 'Production Child fails closed when trust anchor unconfigured' ($proc4.ExitCode -ne 0 -and $cText -match 'config_trust_anchor_unconfigured') ("exit=" + $proc4.ExitCode)

# Invalid launcher invocation rejected
$psi5 = New-Object System.Diagnostics.ProcessStartInfo
$psi5.FileName = (Join-Path $PSHOME 'powershell.exe')
$psi5.Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + (Join-Path $buildDir 'launcher.ps1') + '" -Mode Parent -BatchNumber 1'
$psi5.UseShellExecute = $false; $psi5.RedirectStandardOutput = $true; $psi5.RedirectStandardError = $true; $psi5.CreateNoWindow = $true
$proc5 = [System.Diagnostics.Process]::Start($psi5)
$iOut = $proc5.StandardOutput.ReadToEnd(); $iErr = $proc5.StandardError.ReadToEnd(); $proc5.WaitForExit()
$iText = $iOut + "`n" + $iErr
Write-P36TestResult 'Launcher rejects invalid Parent BatchNumber' ($proc5.ExitCode -ne 0 -and $iText -match 'BatchNumber must be 0') ("exit=" + $proc5.ExitCode)

# Manifest canonical digest distinct from config inventory fingerprints
$manifestPath = Join-Path $buildDir 'manifest.json'
$manifestHash = Get-P36SynthManifestCanonicalHash -ManifestPath $manifestPath
Write-P36TestResult 'Manifest canonical digest matches expected value' ($manifestHash -eq '94a67641ad0ccbc6a6e10557e0cd3aa338897ffccf399fc83c9bb5e00905fc17') 'digest mismatch'
$caseDistinct = New-P36SignedCase -Name 'distinct'
Write-P36TestResult 'Config inventory fingerprints differ from manifest canonical digest' ($caseDistinct.Config['expectedRawInventoryHash'] -ne $manifestHash -and $caseDistinct.Config['expectedSortedInventoryHash'] -ne $manifestHash) 'fingerprint equals manifest digest'
Close-P36Case $caseDistinct

# ---- ordering scenarios in isolated processes with fake interop ----
$scenarios = @('parent_valid','parent_invalid','child_valid','child_invalid')
foreach ($sc in $scenarios) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = (Join-Path $PSHOME 'powershell.exe')
    $psi.Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $PSCommandPath + '" -Scenario ' + $sc
    $psi.UseShellExecute = $false; $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true; $psi.CreateNoWindow = $true
    $proc = [System.Diagnostics.Process]::Start($psi)
    $sOut = $proc.StandardOutput.ReadToEnd(); $sErr = $proc.StandardError.ReadToEnd(); $proc.WaitForExit()
    $sText = $sOut + "`n" + $sErr
    foreach ($line in ($sText -split "`r?`n")) {
        if ($line -match '^PASS: ') { Write-Output $line; $script:P36SynthPassed++ }
        elseif ($line -match '^FAIL: ') { Write-Output $line; $script:P36SynthFailed++ }
        elseif ($line -match '^BLOCKED: ') { Write-Output $line; $script:P36SynthBlocked++ }
    }
    if ($proc.ExitCode -ne 0 -and ($sText -notmatch '^FAIL: ')) {
        Write-P36TestResult ("Ordering scenario " + $sc) $false ("scenario exit=" + $proc.ExitCode)
    } elseif ($proc.ExitCode -eq 0 -and ($sText -notmatch '^PASS: ')) {
        Write-P36TestResult ("Ordering scenario " + $sc) $false 'no result reported'
    }
}

Remove-P36SynthTempRoot $baseRoot

Write-Output ("SUMMARY: passed=" + $script:P36SynthPassed + " failed=" + $script:P36SynthFailed + " blocked=" + $script:P36SynthBlocked)
if ($script:P36SynthFailed -gt 0) { exit 1 }
exit 0
