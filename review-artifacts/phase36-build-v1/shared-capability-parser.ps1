# shared-capability-parser.ps1
# Shared authoritative parser for the Codex capability SID inventory.
# This component is part of the authenticated launcher package.

# Authoritative hash constants (used by both parent and child)
$EXPECTED_CAP_RAW_HASH = 'ba9c5413cafe5fee837d0e6d399c6bc0686c642afa57c8c36c2d026bdc905760'
$EXPECTED_CAP_SORTED_HASH = 'f3025d21711eefd0a9edb3b03c2c642e40b536e2c7c9619504d518bf462dd7cb'

function Get-CapabilitySidInventory {
    param([string]$Path = 'C:\Users\deysa\.codex\cap_sid')

    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $rawBytes = [System.IO.File]::ReadAllBytes($Path)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $rawHash = [System.BitConverter]::ToString($sha.ComputeHash($rawBytes)).Replace('-','').ToLower()
    if ($rawHash -ne $EXPECTED_CAP_RAW_HASH) { return $null }

    $text = [System.Text.Encoding]::UTF8.GetString($rawBytes)
    try { $obj = $text | ConvertFrom-Json } catch { return $null }
    if ($null -eq $obj) { return $null }

    $expectedKeys = @('workspace','readonly','workspace_by_cwd','writable_root_by_path')
    $actualKeys = @($obj.PSObject.Properties.Name)
    if ($actualKeys.Count -ne $expectedKeys.Count) { return $null }
    foreach ($k in $expectedKeys) {
        if ($actualKeys -notcontains $k) { return $null }
    }
    foreach ($k in $actualKeys) {
        if ($expectedKeys -notcontains $k) { return $null }
    }

    if ($obj.workspace -isnot [string]) { return $null }
    if ($obj.readonly -isnot [string]) { return $null }
    if ($obj.workspace_by_cwd -isnot [PSCustomObject] -and $obj.workspace_by_cwd -isnot [hashtable]) { return $null }
    if ($obj.writable_root_by_path -isnot [PSCustomObject] -and $obj.writable_root_by_path -isnot [hashtable]) { return $null }
    $wsByCwdProps = @($obj.workspace_by_cwd.PSObject.Properties)
    $writableProps = @($obj.writable_root_by_path.PSObject.Properties)
    if ($wsByCwdProps.Count -ne 10) { return $null }
    if ($writableProps.Count -ne 129) { return $null }

    $sidRegex = '^S-\d+-\d+(-\d+)+$'
    if ($obj.workspace -notmatch $sidRegex) { return $null }
    if ($obj.readonly -notmatch $sidRegex) { return $null }

    $sidList = [System.Collections.Generic.List[string]]::new()
    $sidList.Add($obj.workspace)
    $sidList.Add($obj.readonly)
    foreach ($p in $wsByCwdProps) {
        if ($p.Value -isnot [string]) { return $null }
        if ($p.Value -notmatch $sidRegex) { return $null }
        $sidList.Add($p.Value)
    }
    foreach ($p in $writableProps) {
        if ($p.Value -isnot [string]) { return $null }
        if ($p.Value -notmatch $sidRegex) { return $null }
        $sidList.Add($p.Value)
    }

    $unique = @($sidList | Select-Object -Unique)
    if ($unique.Count -ne 141) { return $null }
    $sortedList = [System.Collections.Generic.List[string]]::new()
    foreach ($s in $unique) { $sortedList.Add($s) }
    $sortedList.Sort([System.StringComparer]::Ordinal)
    $sorted = @($sortedList)
    $joined = ($sorted -join "`n")
    $sha2 = [System.Security.Cryptography.SHA256]::Create()
    $sortedHash = [System.BitConverter]::ToString($sha2.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($joined))).Replace('-','').ToLower()
    if ($sortedHash -ne $EXPECTED_CAP_SORTED_HASH) { return $null }
    return $sorted
}
