# synth-lib.ps1 — synthetic test helpers for Phase 3.6 corrective candidate.
# All values are synthetic. No real host identity, SID, path, or inventory is used.
# Ephemeral private keys exist only in memory and are disposed after tests.

$script:P36SynthPassed = 0
$script:P36SynthFailed = 0
$script:P36SynthBlocked = 0

function Write-P36TestResult {
    param([string]$Name, [bool]$Ok, [string]$Detail = '')
    if ($Ok) {
        $script:P36SynthPassed++
        Write-Output ("PASS: " + $Name)
    } else {
        $script:P36SynthFailed++
        Write-Output ("FAIL: " + $Name + " | " + $Detail)
    }
}

function Write-P36BlockedResult {
    param([string]$Name, [string]$Detail = '')
    $script:P36SynthBlocked++
    Write-Output ("BLOCKED: " + $Name + " | " + $Detail)
}

function Get-P36SynthRuntimeSid {
    return [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
}

function New-P36SynthTempRoot {
    param([string]$Prefix = 'p36synth_')
    $root = Join-Path ([System.IO.Path]::GetTempPath()) ($Prefix + [guid]::NewGuid().ToString('N'))
    [System.IO.Directory]::CreateDirectory($root) | Out-Null
    return $root
}

function Remove-P36SynthTempRoot {
    param([string]$Path)
    if ([string]::IsNullOrEmpty($Path)) { return }
    try { & icacls.exe "$Path" /reset /T /C /Q 2>$null | Out-Null } catch { }
    try { Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction SilentlyContinue } catch { }
}

function Write-P36SynthUtf8File {
    param([string]$Path, [string]$Content)
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $enc)
}

function Set-P36SynthAcl {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][bool]$IsDirectory,
        [switch]$Unprotected,
        [switch]$OmitSystem,
        [switch]$OmitAdmin,
        [switch]$OmitRuntime,
        [string]$SystemRights = 'FullControl',
        [string]$AdminRights = 'FullControl',
        [string]$RuntimeRights = '',
        [switch]$AddDenyRuntime,
        [switch]$AddUnexpectedUsers
    )
    $runtimeSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
    $sysSid = New-Object System.Security.Principal.SecurityIdentifier('S-1-5-18')
    $admSid = New-Object System.Security.Principal.SecurityIdentifier('S-1-5-32-544')
    if ($IsDirectory) { $acl = New-Object System.Security.AccessControl.DirectorySecurity }
    else { $acl = New-Object System.Security.AccessControl.FileSecurity }
    if ($Unprotected) {
        $acl.SetAccessRuleProtection($false, $true)
    } else {
        $acl.SetAccessRuleProtection($true, $false)
    }
    if ($IsDirectory) {
        $inh = [System.Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit'
    } else {
        $inh = [System.Security.AccessControl.InheritanceFlags]::None
    }
    $prop = [System.Security.AccessControl.PropagationFlags]::None
    if (-not $OmitSystem) {
        $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($sysSid, $SystemRights, $inh, $prop, [System.Security.AccessControl.AccessControlType]::Allow)
        $acl.AddAccessRule($rule)
    }
    if (-not $OmitAdmin) {
        $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($admSid, $AdminRights, $inh, $prop, [System.Security.AccessControl.AccessControlType]::Allow)
        $acl.AddAccessRule($rule)
    }
    if (-not $OmitRuntime) {
        $rights = $RuntimeRights
        if ([string]::IsNullOrEmpty($rights)) {
            if ($IsDirectory) { $rights = 'ReadAndExecute' } else { $rights = 'Read' }
        }
        $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($runtimeSid, $rights, $inh, $prop, [System.Security.AccessControl.AccessControlType]::Allow)
        $acl.AddAccessRule($rule)
    }
    if ($AddDenyRuntime) {
        $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($runtimeSid, 'Read', $inh, $prop, [System.Security.AccessControl.AccessControlType]::Deny)
        $acl.AddAccessRule($rule)
    }
    if ($AddUnexpectedUsers) {
        $usersSid = New-Object System.Security.Principal.SecurityIdentifier('S-1-5-11')
        $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($usersSid, 'Read', $inh, $prop, [System.Security.AccessControl.AccessControlType]::Allow)
        $acl.AddAccessRule($rule)
    }
    Set-Acl -LiteralPath $Path -AclObject $acl
}

function New-P36SynthKey {
    return New-Object System.Security.Cryptography.RSACryptoServiceProvider(2048)
}

function New-P36SynthInventory {
    param([Parameter(Mandatory = $true)][string]$Path)
    $base = 'S-1-5-21-4242424242-4242424242-4242424242-'
    $ws = [ordered]@{}
    $wr = [ordered]@{}
    $all = New-Object System.Collections.Generic.List[string]
    $workspace = $base + '1000'
    $readonly = $base + '1001'
    $all.Add($workspace)
    $all.Add($readonly)
    for ($i = 0; $i -lt 10; $i++) {
        $v = $base + (1002 + $i)
        $ws['C:\synth\ws' + $i] = $v
        $all.Add($v)
    }
    for ($i = 0; $i -lt 129; $i++) {
        $v = $base + (1012 + $i)
        $wr['C:\synth\root' + $i] = $v
        $all.Add($v)
    }
    $obj = [ordered]@{
        workspace = $workspace
        readonly = $readonly
        workspace_by_cwd = $ws
        writable_root_by_path = $wr
    }
    $json = ($obj | ConvertTo-Json -Depth 10 -Compress)
    Write-P36SynthUtf8File -Path $Path -Content $json
    $bytes = [System.IO.File]::ReadAllBytes($Path)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $rawHash = [System.BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '').ToLower()
    $sorted = @($all | Select-Object -Unique)
    $sl = New-Object System.Collections.Generic.List[string]
    foreach ($s in $sorted) { $sl.Add($s) }
    $sl.Sort([System.StringComparer]::Ordinal)
    $joined = (@($sl) -join "`n")
    $sortedHash = [System.BitConverter]::ToString($sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($joined))).Replace('-', '').ToLower()
    return @{ RawHash = $rawHash; SortedHash = $sortedHash; AdvisoryCount = $sorted.Count }
}

$script:P36SynthAllowedFields = @(
    'version', 'issuedAt', 'expectedCallerIdentity', 'expectedUserSid',
    'expectedCapabilitySids', 'capabilityInventoryPath',
    'expectedRawInventoryHash', 'expectedSortedInventoryHash',
    'expectedIntegritySid', 'expectedAdminGroupSids', 'manifestCanonicalHash', 'signature'
)

function Get-P36SynthConfigCanonicalBytes {
    param([System.Collections.IDictionary]$Config)
    $canonical = [ordered]@{}
    $names = @($Config.Keys)
    foreach ($f in ($script:P36SynthAllowedFields | Where-Object { $_ -ne 'signature' } | Sort-Object)) {
        if ($names -contains $f) { $canonical[$f] = $Config[$f] }
    }
    $json = ($canonical | ConvertTo-Json -Compress -Depth 10)
    return [System.Text.Encoding]::UTF8.GetBytes($json)
}

function Write-P36SynthConfigFile {
    param([string]$Path, $Config)
    Write-P36SynthUtf8File -Path $Path -Content ($Config | ConvertTo-Json -Depth 10 -Compress)
}

function New-P36SynthConfig {
    param(
        [string]$ConfigPath = '',
        [Parameter(Mandatory = $true)][string]$InventoryPath,
        [Parameter(Mandatory = $true)]$InventoryInfo,
        [Parameter(Mandatory = $true)]$Rsa,
        [hashtable]$Overrides = @{}
    )
    $base = 'S-1-5-21-4242424242-4242424242-4242424242-'
    $cfg = [ordered]@{
        version = 1
        issuedAt = '2026-12-22T00:00:00Z'
        expectedCallerIdentity = 'SYNTHHOST\synthuser'
        expectedUserSid = ($base + '5001')
        expectedCapabilitySids = @(($base + '6001'), ($base + '6002'), ($base + '6003'))
        capabilityInventoryPath = $InventoryPath
        expectedRawInventoryHash = $InventoryInfo.RawHash
        expectedSortedInventoryHash = $InventoryInfo.SortedHash
    }
    $sigOverride = $Overrides.ContainsKey('signature')
    foreach ($k in @($Overrides.Keys)) {
        $v = $Overrides[$k]
        if ($v -eq '__REMOVE__') { $cfg.Remove($k) } else { $cfg[$k] = $v }
    }
    if (-not $sigOverride) {
        $canonicalBytes = Get-P36SynthConfigCanonicalBytes -Config $cfg
        $sig = $Rsa.SignData($canonicalBytes, [System.Security.Cryptography.HashAlgorithmName]::SHA256, [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
        $cfg['signature'] = [System.Convert]::ToBase64String($sig)
    }
    if (-not [string]::IsNullOrEmpty($ConfigPath)) {
        Write-P36SynthConfigFile -Path $ConfigPath -Config $cfg
    }
    return $cfg
}

function Get-P36SynthManifestCanonicalHash {
    param([Parameter(Mandatory = $true)][string]$ManifestPath)
    $manifest = [System.IO.File]::ReadAllText($ManifestPath) | ConvertFrom-Json
    if ($manifest -isnot [array]) { $manifest = @($manifest) }
    $fieldOrder = @('pid', 'imageLeaf', 'openErr', 'sourceComment', 'band', 'bandStartUtc', 'bandStartFileTime')
    $lines = @()
    foreach ($r in ($manifest | Sort-Object -Property pid)) {
        $obj = [ordered]@{}
        foreach ($k in $fieldOrder) { $obj[$k] = $r.$k }
        $lines += (ConvertTo-Json -InputObject $obj -Compress)
    }
    $canonical = ($lines -join "`n") + "`n"
    $sha = [System.Security.Cryptography.SHA256]::Create()
    return [System.BitConverter]::ToString($sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($canonical))).Replace('-', '').ToLower()
}

function New-P36SynthConfigScenario {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [hashtable]$Overrides = @{},
        [string]$ConfigFileName = 'private-config.json',
        [switch]$NoSign
    )
    $invPath = Join-Path $Root 'inventory.json'
    $invInfo = New-P36SynthInventory -Path $invPath
    $rsa = New-P36SynthKey
    $cfgPath = Join-Path $Root $ConfigFileName
    if ($NoSign) {
        $cfg = New-P36SynthConfig -InventoryPath $invPath -InventoryInfo $invInfo -Rsa $rsa -Overrides $Overrides
        Write-P36SynthConfigFile -Path $cfgPath -Config $cfg
    } else {
        $cfg = New-P36SynthConfig -ConfigPath $cfgPath -InventoryPath $invPath -InventoryInfo $invInfo -Rsa $rsa -Overrides $Overrides
    }
    Set-P36SynthAcl -Path $invPath -IsDirectory $false
    Set-P36SynthAcl -Path $Root -IsDirectory $true
    Set-P36SynthAcl -Path $cfgPath -IsDirectory $false
    return @{
        Root = $Root
        InventoryPath = $invPath
        InventoryInfo = $invInfo
        ConfigPath = $cfgPath
        Config = $cfg
        Rsa = $rsa
    }
}
