# shared-capability-parser.ps1
# Shared authoritative parser for the Codex capability SID inventory.
# This component is part of the authenticated launcher package.
#
# Gate 2: Host-specific values moved to a signed local configuration.
# The public verification key is NOT embedded yet (production signing authority
# unresolved). Runtime fails closed with config_trust_anchor_unconfigured.

# ---- Production public verification key (trust anchor) ----
# UNCONFIGURED: production signing authority has not been established.
$script:P36_PRODUCTION_PUBLIC_KEY = $null

# ---- Fixed local configuration path ----
$script:P36_CONFIG_PATH = 'C:\ProgramData\SOCopilot\private-config.json'

# ---- Configuration field names (schema) ----
$script:P36_CONFIG_REQUIRED_FIELDS = @(
    'version',
    'expectedCallerIdentity',
    'expectedUserSid',
    'expectedCapabilitySids',
    'capabilityInventoryPath',
    'expectedRawInventoryHash',
    'expectedSortedInventoryHash',
    'signature'
)

$script:P36_CONFIG_ALLOWED_FIELDS = @(
    'version',
    'issuedAt',
    'expectedCallerIdentity',
    'expectedUserSid',
    'expectedCapabilitySids',
    'capabilityInventoryPath',
    'expectedRawInventoryHash',
    'expectedSortedInventoryHash',
    'expectedIntegritySid',
    'expectedAdminGroupSids',
    'manifestCanonicalHash',
    'signature'
)

# ---- SID regex ----
$script:P36_SID_REGEX = '^S-\d+-\d+(-\d+)+$'

# ---- Hex regex (64 hex chars) ----
$script:P36_HEX64_REGEX = '^[0-9a-fA-F]{64}$'

# ---- Load and validate private configuration ----
function Get-PrivateConfig {
    param(
        [System.Security.Cryptography.RSA]$TestPublicKey = $null,
        [switch]$TestMode
    )

    $script:P36_CONFIG_REASON = 'OK'

    $verifyKey = $null
    if ($TestMode -and $null -ne $TestPublicKey) {
        $verifyKey = $TestPublicKey
    } elseif ($null -ne $script:P36_PRODUCTION_PUBLIC_KEY) {
        $verifyKey = $script:P36_PRODUCTION_PUBLIC_KEY
    } else {
        $script:P36_CONFIG_REASON = 'config_trust_anchor_unconfigured'
        return $null
    }

    $configPath = $script:P36_CONFIG_PATH

    if (-not (Test-Path -LiteralPath $configPath)) {
        $script:P36_CONFIG_REASON = 'config_missing'
        return $null
    }

    try {
        $rawBytes = [System.IO.File]::ReadAllBytes($configPath)
    } catch {
        $script:P36_CONFIG_REASON = 'config_unreadable'
        return $null
    }

    if ($rawBytes.Length -eq 0) {
        $script:P36_CONFIG_REASON = 'config_empty'
        return $null
    }

    $text = [System.Text.Encoding]::UTF8.GetString($rawBytes)
    if ($text.Trim() -eq '') {
        $script:P36_CONFIG_REASON = 'config_empty'
        return $null
    }

    try {
        $utf8Bytes = [System.Text.Encoding]::UTF8.GetBytes($text)
        if ($utf8Bytes.Length -ne $rawBytes.Length) {
            $script:P36_CONFIG_REASON = 'config_invalid_encoding'
            return $null
        }
        for ($i = 0; $i -lt $rawBytes.Length; $i++) {
            if ($rawBytes[$i] -ne $utf8Bytes[$i]) {
                $script:P36_CONFIG_REASON = 'config_invalid_encoding'
                return $null
            }
        }
    } catch {
        $script:P36_CONFIG_REASON = 'config_invalid_encoding'
        return $null
    }

    if (-not (Test-NoDuplicateJsonKeys -JsonStr $text)) {
        $script:P36_CONFIG_REASON = 'config_duplicate_key'
        return $null
    }

    try {
        $obj = $text | ConvertFrom-Json
    } catch {
        $script:P36_CONFIG_REASON = 'config_malformed_json'
        return $null
    }
    if ($null -eq $obj) {
        $script:P36_CONFIG_REASON = 'config_malformed_json'
        return $null
    }

    $actualFields = @($obj.PSObject.Properties.Name)
    foreach ($f in $actualFields) {
        if ($script:P36_CONFIG_ALLOWED_FIELDS -notcontains $f) {
            $script:P36_CONFIG_REASON = 'config_unknown_field'
            return $null
        }
    }

    foreach ($f in $script:P36_CONFIG_REQUIRED_FIELDS) {
        if ($actualFields -notcontains $f) {
            $script:P36_CONFIG_REASON = 'config_missing_field'
            return $null
        }
    }

    $signatureB64 = $obj.signature
    if ($signatureB64 -isnot [string] -or $signatureB64.Trim() -eq '') {
        $script:P36_CONFIG_REASON = 'config_invalid_signature'
        return $null
    }

    $canonicalObj = [ordered]@{}
    $sortedFields = $script:P36_CONFIG_ALLOWED_FIELDS | Where-Object { $_ -ne 'signature' } | Sort-Object
    foreach ($f in $sortedFields) {
        if ($actualFields -contains $f) {
            $canonicalObj[$f] = $obj.$f
        }
    }
    $canonicalJson = ($canonicalObj | ConvertTo-Json -Compress -Depth 10)
    $canonicalBytes = [System.Text.Encoding]::UTF8.GetBytes($canonicalJson)

    try {
        $sigBytes = [System.Convert]::FromBase64String($signatureB64)
    } catch {
        $script:P36_CONFIG_REASON = 'config_invalid_signature'
        return $null
    }

    $verified = $false
    try {
        $verified = $verifyKey.VerifyData($canonicalBytes, $sigBytes, [System.Security.Cryptography.HashAlgorithmName]::SHA256, [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
    } catch {
        $verified = $false
    }
    if (-not $verified) {
        $script:P36_CONFIG_REASON = 'config_signature_invalid'
        return $null
    }

    if ($obj.version -isnot [int] -and $obj.version -isnot [long]) {
        $parsedVersion = 0
        if (-not [int]::TryParse($obj.version.ToString(), [ref]$parsedVersion)) {
            $script:P36_CONFIG_REASON = 'config_wrong_type'
            return $null
        }
        $obj.version = $parsedVersion
    }
    if ($obj.version -ne 1) {
        $script:P36_CONFIG_REASON = 'config_unsupported_version'
        return $null
    }

    if ($obj.expectedCallerIdentity -isnot [string] -or $obj.expectedCallerIdentity.Trim() -eq '') {
        $script:P36_CONFIG_REASON = 'config_wrong_type'
        return $null
    }

    if ($obj.expectedUserSid -isnot [string] -or $obj.expectedUserSid -notmatch $script:P36_SID_REGEX) {
        $script:P36_CONFIG_REASON = 'config_invalid_sid'
        return $null
    }

    if ($obj.expectedCapabilitySids -isnot [array]) {
        $script:P36_CONFIG_REASON = 'config_wrong_type'
        return $null
    }
    $capSids = @($obj.expectedCapabilitySids)
    if ($capSids.Count -eq 0) {
        $script:P36_CONFIG_REASON = 'config_invalid_sid'
        return $null
    }
    foreach ($s in $capSids) {
        if ($s -isnot [string] -or $s -notmatch $script:P36_SID_REGEX) {
            $script:P36_CONFIG_REASON = 'config_invalid_sid'
            return $null
        }
    }
    $uniqueCapSids = @($capSids | Select-Object -Unique)
    if ($uniqueCapSids.Count -ne $capSids.Count) {
        $script:P36_CONFIG_REASON = 'config_duplicate_sid'
        return $null
    }

    $invPath = $obj.capabilityInventoryPath
    if ($invPath -isnot [string] -or $invPath.Trim() -eq '') {
        $script:P36_CONFIG_REASON = 'config_wrong_type'
        return $null
    }
    if ($invPath -match '^\\') {
        $script:P36_CONFIG_REASON = 'config_disallowed_path'
        return $null
    }
    if ($invPath -match '\.\.') {
        $script:P36_CONFIG_REASON = 'config_disallowed_path'
        return $null
    }
    if (-not (Test-Path -LiteralPath $invPath)) {
        $script:P36_CONFIG_REASON = 'config_path_not_found'
        return $null
    }
    try {
        $fileInfo = [System.IO.FileInfo]::new($invPath)
        if ($fileInfo.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            $script:P36_CONFIG_REASON = 'config_reparse_point'
            return $null
        }
    } catch {
        $script:P36_CONFIG_REASON = 'config_path_error'
        return $null
    }

    if ($obj.expectedRawInventoryHash -isnot [string] -or $obj.expectedRawInventoryHash -notmatch $script:P36_HEX64_REGEX) {
        $script:P36_CONFIG_REASON = 'config_invalid_hash'
        return $null
    }

    if ($obj.expectedSortedInventoryHash -isnot [string] -or $obj.expectedSortedInventoryHash -notmatch $script:P36_HEX64_REGEX) {
        $script:P36_CONFIG_REASON = 'config_invalid_hash'
        return $null
    }

    if ($actualFields -contains 'expectedIntegritySid') {
        if ($obj.expectedIntegritySid -isnot [string] -or $obj.expectedIntegritySid -notmatch $script:P36_SID_REGEX) {
            $script:P36_CONFIG_REASON = 'config_invalid_sid'
            return $null
        }
    }

    if ($actualFields -contains 'expectedAdminGroupSids') {
        if ($obj.expectedAdminGroupSids -isnot [array]) {
            $script:P36_CONFIG_REASON = 'config_wrong_type'
            return $null
        }
        foreach ($s in $obj.expectedAdminGroupSids) {
            if ($s -isnot [string] -or $s -notmatch $script:P36_SID_REGEX) {
                $script:P36_CONFIG_REASON = 'config_invalid_sid'
                return $null
            }
        }
    }

    if ($actualFields -contains 'manifestCanonicalHash') {
        if ($obj.manifestCanonicalHash -isnot [string] -or $obj.manifestCanonicalHash -notmatch $script:P36_HEX64_REGEX) {
            $script:P36_CONFIG_REASON = 'config_invalid_hash'
            return $null
        }
    }

    if ($actualFields -contains 'issuedAt') {
        if ($obj.issuedAt -isnot [string]) {
            $script:P36_CONFIG_REASON = 'config_wrong_type'
            return $null
        }
    }

    $result = @{
        version = $obj.version
        expectedCallerIdentity = $obj.expectedCallerIdentity
        expectedUserSid = $obj.expectedUserSid
        expectedCapabilitySids = $capSids
        capabilityInventoryPath = $invPath
        expectedRawInventoryHash = $obj.expectedRawInventoryHash.ToLower()
        expectedSortedInventoryHash = $obj.expectedSortedInventoryHash.ToLower()
    }
    if ($actualFields -contains 'expectedIntegritySid') { $result.expectedIntegritySid = $obj.expectedIntegritySid }
    if ($actualFields -contains 'expectedAdminGroupSids') { $result.expectedAdminGroupSids = @($obj.expectedAdminGroupSids) }
    if ($actualFields -contains 'manifestCanonicalHash') { $result.manifestCanonicalHash = $obj.manifestCanonicalHash.ToLower() }
    if ($actualFields -contains 'issuedAt') { $result.issuedAt = $obj.issuedAt }

    return $result
}

# ---- Duplicate JSON key detection (strict) ----
function Test-NoDuplicateJsonKeys {
    param([string]$JsonStr)
    $keys = @()
    $depth = 0
    $inString = $false
    $escaped = $false
    $i = 0
    $len = $JsonStr.Length
    $pendingKey = ''
    $isPendingKey = $false
    while ($i -lt $len) {
        $ch = $JsonStr.Substring($i, 1)
        if ($escaped) {
            if ($isPendingKey) { $pendingKey += $ch }
            $escaped = $false
            $i++
            continue
        }
        if ($inString) {
            if ($ch -eq '\') {
                $escaped = $true
                if ($isPendingKey) { $pendingKey += $ch }
                $i++
                continue
            }
            if ($ch -eq '"') {
                $inString = $false
                if ($isPendingKey) {
                    $j = $i + 1
                    while ($j -lt $len -and $JsonStr.Substring($j, 1) -match '\s') { $j++ }
                    if ($j -lt $len -and $JsonStr.Substring($j, 1) -eq ':') {
                        $keys += $pendingKey
                    }
                    $isPendingKey = $false
                    $pendingKey = ''
                }
            } else {
                if ($isPendingKey) { $pendingKey += $ch }
            }
            $i++
            continue
        }
        if ($ch -eq '"') {
            $inString = $true
            if ($depth -eq 1) {
                $isPendingKey = $true
                $pendingKey = ''
            } else {
                $isPendingKey = $false
            }
            $i++
            continue
        }
        if ($ch -eq '{' -or $ch -eq '[') {
            $depth++
            $isPendingKey = $false
            $i++
            continue
        }
        if ($ch -eq '}' -or $ch -eq ']') {
            $depth--
            $isPendingKey = $false
            $i++
            continue
        }
        $isPendingKey = $false
        $i++
    }
    $uniqueKeys = @($keys | Select-Object -Unique)
    return ($keys.Count -eq $uniqueKeys.Count)
}

# ---- Capability SID inventory parser ----
# Path and hash constants now come from config, not hardcoded.
function Get-CapabilitySidInventory {
    param(
        [string]$Path,
        [string]$ExpectedRawHash,
        [string]$ExpectedSortedHash
    )

    if (-not $Path) { return $null }
    if (-not (Test-Path -LiteralPath $Path)) { return $null }

    $rawBytes = [System.IO.File]::ReadAllBytes($Path)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $rawHash = [System.BitConverter]::ToString($sha.ComputeHash($rawBytes)).Replace('-','').ToLower()
    if ($ExpectedRawHash -and $rawHash -ne $ExpectedRawHash.ToLower()) { return $null }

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
    if ($ExpectedSortedHash -and $sortedHash -ne $ExpectedSortedHash.ToLower()) { return $null }
    return $sorted
}
