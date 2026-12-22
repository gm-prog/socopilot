# shared-capability-parser.ps1
# Shared authoritative parser for the Codex capability SID inventory.
# This component is part of the authenticated launcher package.
#
# Gate 2: Host-specific values live in a signed local configuration.
# The production public verification key is UNCONFIGURED (production signing
# authority unresolved). Runtime fails closed with config_trust_anchor_unconfigured.
#
# ---- Local configuration access policy (corrective candidate) ----
# Configuration file (production fixed path):
#   C:\ProgramData\SOCopilot\private-config.json
# Configuration directory:
#   C:\ProgramData\SOCopilot
#
# On-disk security descriptor policy for the configuration directory, the
# configuration file, the inventory parent directory, and the inventory file:
#   - Local fixed volume path only (UNC/network and traversal paths rejected).
#   - Every path component is opened with FILE_FLAG_OPEN_REPARSE_POINT and
#     checked for FILE_ATTRIBUTE_REPARSE_POINT; final path must match.
#   - Object owner must be one of:
#       * NT AUTHORITY\SYSTEM          (S-1-5-18)
#       * BUILTIN\Administrators       (S-1-5-32-544)
#       * the current runtime caller   (elevated administrator per preflight)
#   - DACL must be present and protected (inheritance disabled); inherited ACEs
#     and all non-Allow ACEs are rejected.
#   - Permitted explicit Allow ACEs (one per identity, no duplicates, no other):
#       * NT AUTHORITY\SYSTEM        FullControl (0x1F01FF)
#       * BUILTIN\Administrators     FullControl (0x1F01FF)
#       * runtime caller identity    read-only:
#           file: Read bits (0x20089) and no bits outside 0x1200A9
#           dir:  ReadAndExecute bits (0x200A9) and no bits outside 0x1200A9
#   - No other identities, no Deny ACEs, no unknown ACE types.
#   - The provisioning authority is either SYSTEM, Administrators, or the
#     runtime caller identity when provisioned by the elevated administrator.
#
# The runtime caller (and therefore same-user processes) can read the
# configuration. Confidentiality is NOT claimed against the runtime user's own
# processes. The RSA-SHA256 signature remains the integrity boundary against
# tampering by parties without the private signing key; ACLs are an additional
# local access-control boundary, not a substitute for signature verification.
# No ACL-only production fallback exists: production has no trust anchor and
# fails closed.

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

# ---- ACL policy constants ----
$script:P36_SYSTEM_SID = 'S-1-5-18'
$script:P36_ADMINS_SID = 'S-1-5-32-544'
$script:P36_FULL_CONTROL_MASK = 0x1F01FF
$script:P36_READ_ALLOWED_MASK = 0x1200A9
$script:P36_FILE_REQUIRED_READ_MASK = 0x20089
$script:P36_DIR_REQUIRED_READ_MASK = 0x200A9

$script:P36_CONFIG_REASON = 'OK'
$script:P36_INVENTORY_REASON = 'OK'

# ---- Runtime identity SID ----
function Get-P36RuntimeSid {
    try {
        return [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    } catch {
        return $null
    }
}

# ---- Map interop security error code to a stable reason code ----
function ConvertTo-P36SecurityReason {
    param(
        [string]$ErrorCode,
        [string]$ReasonPrefix
    )
    if ($null -eq $ErrorCode -or $ErrorCode -eq 'OK') { return $null }
    if ($ErrorCode -like '*reparse_point*') { return "${ReasonPrefix}_reparse_point" }
    if ($ErrorCode -like '*not_found*') { return "${ReasonPrefix}_path_not_found" }
    if ($ErrorCode -like '*final_path_mismatch*') { return "${ReasonPrefix}_final_path_mismatch" }
    if ($ErrorCode -like '*disallowed_path*' -or $ErrorCode -like '*invalid_path*') { return "${ReasonPrefix}_disallowed_path" }
    if ($ErrorCode -like '*not_local_volume*') { return "${ReasonPrefix}_not_local_volume" }
    if ($ErrorCode -like '*no_dacl*') { return "${ReasonPrefix}_acl_missing" }
    if ($ErrorCode -like '*read_failed*') { return "${ReasonPrefix}_read_failed" }
    if ($ErrorCode -like '*access_denied*') { return "${ReasonPrefix}_open_failed" }
    return "${ReasonPrefix}_security_error"
}

# ---- Evaluate the security descriptor policy against a result object ----
# Returns $null when the policy passes, or a stable reason code on failure.
function Test-P36ObjectSecurityPolicy {
    param(
        [Parameter(Mandatory = $true)]$SecurityResult,
        [Parameter(Mandatory = $true)][bool]$IsDirectory,
        [Parameter(Mandatory = $true)][string]$RuntimeSid,
        [string]$ReasonPrefix = 'config'
    )

    if ($null -eq $SecurityResult) {
        return "${ReasonPrefix}_security_error"
    }
    if (-not $SecurityResult.Ok -and $null -eq $SecurityResult.Aces) {
        return "${ReasonPrefix}_security_error"
    }
    if ($null -eq $SecurityResult.Aces) {
        return "${ReasonPrefix}_acl_missing"
    }
    if (-not $SecurityResult.DaclProtected) {
        return "${ReasonPrefix}_acl_not_protected"
    }
    $owner = $SecurityResult.OwnerSid
    if ([string]::IsNullOrEmpty($owner)) {
        return "${ReasonPrefix}_owner_missing"
    }
    $allowedOwners = @($script:P36_SYSTEM_SID, $script:P36_ADMINS_SID, $RuntimeSid) | Select-Object -Unique
    if ($allowedOwners -notcontains $owner) {
        return "${ReasonPrefix}_owner_not_allowed"
    }

    $allowedIds = @($script:P36_SYSTEM_SID, $script:P36_ADMINS_SID, $RuntimeSid) | Select-Object -Unique
    $seen = @{}
    foreach ($ace in @($SecurityResult.Aces)) {
        if ($null -eq $ace) { return "${ReasonPrefix}_acl_invalid_entry" }
        if ($ace.IsInherited) {
            return "${ReasonPrefix}_acl_inherited_entry"
        }
        if ($ace.AceType -ne 0) {
            return "${ReasonPrefix}_acl_unsupported_ace"
        }
        $sid = $ace.Sid
        if ([string]::IsNullOrEmpty($sid)) {
            return "${ReasonPrefix}_acl_invalid_entry"
        }
        if ($allowedIds -notcontains $sid) {
            return "${ReasonPrefix}_acl_unexpected_identity"
        }
        if ($seen.ContainsKey($sid)) {
            return "${ReasonPrefix}_acl_duplicate_identity"
        }
        $seen[$sid] = $true
        $mask = [int]$ace.AccessMask
        if ($sid -eq $script:P36_SYSTEM_SID -or $sid -eq $script:P36_ADMINS_SID) {
            if (($mask -band $script:P36_FULL_CONTROL_MASK) -ne $script:P36_FULL_CONTROL_MASK) {
                return "${ReasonPrefix}_acl_admin_rights_insufficient"
            }
        } else {
            if (($mask -band (-bnot $script:P36_READ_ALLOWED_MASK)) -ne 0) {
                return "${ReasonPrefix}_acl_runtime_rights_excessive"
            }
            $required = if ($IsDirectory) { $script:P36_DIR_REQUIRED_READ_MASK } else { $script:P36_FILE_REQUIRED_READ_MASK }
            if (($mask -band $required) -ne $required) {
                return "${ReasonPrefix}_acl_runtime_rights_missing"
            }
        }
    }
    foreach ($need in $allowedIds) {
        if (-not $seen.ContainsKey($need)) {
            if ($need -eq $script:P36_SYSTEM_SID) { return "${ReasonPrefix}_acl_missing_system" }
            if ($need -eq $script:P36_ADMINS_SID) { return "${ReasonPrefix}_acl_missing_admin" }
            return "${ReasonPrefix}_acl_missing_runtime"
        }
    }
    return $null
}

# ---- Validate path + ACL policy for one filesystem object ----
# Uses handle-based validation in P36Interop.GetObjectSecurity.
function Test-P36PathObject {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][bool]$IsDirectory,
        [Parameter(Mandatory = $true)][string]$RuntimeSid,
        [string]$ReasonPrefix = 'config'
    )
    try {
        $res = [P36Interop]::GetObjectSecurity($Path, $IsDirectory)
    } catch {
        return "${ReasonPrefix}_security_error"
    }
    if ($null -eq $res) { return "${ReasonPrefix}_security_error" }
    if (-not $res.Ok) {
        return (ConvertTo-P36SecurityReason -ErrorCode $res.ErrorCode -ReasonPrefix $ReasonPrefix)
    }
    return (Test-P36ObjectSecurityPolicy -SecurityResult $res -IsDirectory $IsDirectory -RuntimeSid $RuntimeSid -ReasonPrefix $ReasonPrefix)
}

# ---- Load and validate private configuration ----
function Get-PrivateConfig {
    param(
        [System.Security.Cryptography.RSA]$TestPublicKey = $null,
        [switch]$TestMode,
        [string]$TestConfigPath = ''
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

    # Production runtime uses only the fixed path. TestMode may inject a path
    # at this internal function boundary; no environment or CLI override exists.
    $configPath = $script:P36_CONFIG_PATH
    if ($TestMode -and -not [string]::IsNullOrEmpty($TestConfigPath)) {
        $configPath = $TestConfigPath
        $configDir = Split-Path -Parent $configPath
    } else {
        $configDir = Split-Path -Parent $script:P36_CONFIG_PATH
    }
    if ([string]::IsNullOrEmpty($configDir)) {
        $script:P36_CONFIG_REASON = 'config_disallowed_path'
        return $null
    }

    $runtimeSid = Get-P36RuntimeSid
    if ([string]::IsNullOrEmpty($runtimeSid)) {
        $script:P36_CONFIG_REASON = 'config_security_error'
        return $null
    }

    # Validate the configuration directory before opening the file.
    $dirReason = Test-P36PathObject -Path $configDir -IsDirectory $true -RuntimeSid $runtimeSid -ReasonPrefix 'config'
    if ($dirReason) {
        $script:P36_CONFIG_REASON = $dirReason
        return $null
    }

    # Open, validate, and read the configuration file through one handle.
    try {
        $fileRes = [P36Interop]::SecureReadFile($configPath)
    } catch {
        $script:P36_CONFIG_REASON = 'config_security_error'
        return $null
    }
    if ($null -eq $fileRes) {
        $script:P36_CONFIG_REASON = 'config_security_error'
        return $null
    }
    if (-not $fileRes.Ok) {
        $diag = $null
        if ($null -ne $fileRes.Aces) {
            $diag = Test-P36ObjectSecurityPolicy -SecurityResult $fileRes -IsDirectory $false -RuntimeSid $runtimeSid -ReasonPrefix 'config'
        }
        if ($diag) { $script:P36_CONFIG_REASON = $diag }
        else { $script:P36_CONFIG_REASON = ConvertTo-P36SecurityReason -ErrorCode $fileRes.ErrorCode -ReasonPrefix 'config' }
        return $null
    }
    $filePolicyReason = Test-P36ObjectSecurityPolicy -SecurityResult $fileRes -IsDirectory $false -RuntimeSid $runtimeSid -ReasonPrefix 'config'
    if ($filePolicyReason) {
        $script:P36_CONFIG_REASON = $filePolicyReason
        return $null
    }

    $rawBytes = $fileRes.Data
    if ($null -eq $rawBytes) { $rawBytes = @() }
    if ($rawBytes.Length -eq 0) {
        $script:P36_CONFIG_REASON = 'config_empty'
        return $null
    }
    # Reject UTF-8 BOM explicitly (strict UTF-8 without BOM).
    if ($rawBytes.Length -ge 3 -and $rawBytes[0] -eq 0xEF -and $rawBytes[1] -eq 0xBB -and $rawBytes[2] -eq 0xBF) {
        $script:P36_CONFIG_REASON = 'config_invalid_encoding'
        return $null
    }
    try {
        $strictUtf8 = New-Object System.Text.UTF8Encoding($false, $true)
        $text = $strictUtf8.GetString($rawBytes)
    } catch {
        $script:P36_CONFIG_REASON = 'config_invalid_encoding'
        return $null
    }
    if ($text.Trim() -eq '') {
        $script:P36_CONFIG_REASON = 'config_empty'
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

    # Require exactly three capability SIDs per security specification
    if ($capSids.Count -ne 3) {
        $script:P36_CONFIG_REASON = 'config_invalid_sid'
        return $null
    }

    $invPath = $obj.capabilityInventoryPath
    if ($invPath -isnot [string] -or $invPath.Trim() -eq '') {
        $script:P36_CONFIG_REASON = 'config_wrong_type'
        return $null
    }
    if ($invPath -match '^(\\\\|//)') {
        $script:P36_CONFIG_REASON = 'config_inventory_disallowed_path'
        return $null
    }
    if ($invPath -match '(^|[\\/])\.\.([\\/]|$)') {
        $script:P36_CONFIG_REASON = 'config_inventory_disallowed_path'
        return $null
    }

    # Validate the inventory parent directory and inventory file policies.
    try {
        $invParent = Split-Path -Parent $invPath
    } catch {
        $invParent = $null
    }
    if ([string]::IsNullOrEmpty($invParent)) {
        $script:P36_CONFIG_REASON = 'config_inventory_disallowed_path'
        return $null
    }
    $invParentReason = Test-P36PathObject -Path $invParent -IsDirectory $true -RuntimeSid $runtimeSid -ReasonPrefix 'config_inventory'
    if ($invParentReason) {
        $script:P36_CONFIG_REASON = $invParentReason
        return $null
    }
    $invFileReason = Test-P36PathObject -Path $invPath -IsDirectory $false -RuntimeSid $runtimeSid -ReasonPrefix 'config_inventory'
    if ($invFileReason) {
        $script:P36_CONFIG_REASON = $invFileReason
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
        expectedRawInventoryHash = $obj.expectedRawInventoryHash.ToLowerInvariant()
        expectedSortedInventoryHash = $obj.expectedSortedInventoryHash.ToLowerInvariant()
    }
    if ($actualFields -contains 'expectedIntegritySid') { $result.expectedIntegritySid = $obj.expectedIntegritySid }
    if ($actualFields -contains 'expectedAdminGroupSids') { $result.expectedAdminGroupSids = @($obj.expectedAdminGroupSids) }
    if ($actualFields -contains 'manifestCanonicalHash') { $result.manifestCanonicalHash = $obj.manifestCanonicalHash.ToLowerInvariant() }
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
            if ($isPendingKey) { return $false }
            $escaped = $false
            $i++
            continue
        }
        if ($inString) {
            if ($ch -eq '\') {
                $escaped = $true
                if ($isPendingKey) { return $false }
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
                if ($isPendingKey) { return $false }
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
    $uniqueKeys = @()
    foreach ($k in $keys) {
        $found = $false
        foreach ($uk in $uniqueKeys) {
            if ([string]::Equals($k, $uk, [System.StringComparison]::OrdinalIgnoreCase)) {
                $found = $true
                break
            }
        }
        if (-not $found) { $uniqueKeys += $k }
    }
    return ($keys.Count -eq $uniqueKeys.Count)
    return ($keys.Count -eq $uniqueKeys.Count)
}

# ---- Capability SID inventory parser ----
# Path and hashes come from verified configuration. The file is read through
# the same handle-based validation used for the configuration file.
function Get-CapabilitySidInventory {
    param(
        [string]$Path,
        [string]$ExpectedRawHash,
        [string]$ExpectedSortedHash
    )

    $script:P36_INVENTORY_REASON = 'OK'
    if ([string]::IsNullOrEmpty($Path)) {
        $script:P36_INVENTORY_REASON = 'inventory_disallowed_path'
        return $null
    }
    $runtimeSid = Get-P36RuntimeSid
    if ([string]::IsNullOrEmpty($runtimeSid)) {
        $script:P36_INVENTORY_REASON = 'inventory_security_error'
        return $null
    }
    try {
        $parent = Split-Path -Parent $Path
    } catch {
        $parent = $null
    }
    if ([string]::IsNullOrEmpty($parent)) {
        $script:P36_INVENTORY_REASON = 'inventory_disallowed_path'
        return $null
    }
    $parentReason = Test-P36PathObject -Path $parent -IsDirectory $true -RuntimeSid $runtimeSid -ReasonPrefix 'inventory'
    if ($parentReason) {
        $script:P36_INVENTORY_REASON = $parentReason
        return $null
    }
    try {
        $fileRes = [P36Interop]::SecureReadFile($Path)
    } catch {
        $script:P36_INVENTORY_REASON = 'inventory_security_error'
        return $null
    }
    if ($null -eq $fileRes) {
        $script:P36_INVENTORY_REASON = 'inventory_security_error'
        return $null
    }
    if (-not $fileRes.Ok) {
        $diag = $null
        if ($null -ne $fileRes.Aces) {
            $diag = Test-P36ObjectSecurityPolicy -SecurityResult $fileRes -IsDirectory $false -RuntimeSid $runtimeSid -ReasonPrefix 'inventory'
        }
        if ($diag) { $script:P36_INVENTORY_REASON = $diag }
        else { $script:P36_INVENTORY_REASON = ConvertTo-P36SecurityReason -ErrorCode $fileRes.ErrorCode -ReasonPrefix 'inventory' }
        return $null
    }
    $policyReason = Test-P36ObjectSecurityPolicy -SecurityResult $fileRes -IsDirectory $false -RuntimeSid $runtimeSid -ReasonPrefix 'inventory'
    if ($policyReason) {
        $script:P36_INVENTORY_REASON = $policyReason
        return $null
    }

    $rawBytes = $fileRes.Data
    if ($null -eq $rawBytes) { $rawBytes = @() }
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $rawHash = [System.BitConverter]::ToString($sha.ComputeHash([byte[]]$rawBytes)).Replace('-','').ToLowerInvariant()
    if ($ExpectedRawHash -and $rawHash -ne $ExpectedRawHash.ToLowerInvariant()) {
        $script:P36_INVENTORY_REASON = 'inventory_raw_hash_mismatch'
        return $null
    }

    $text = [System.Text.Encoding]::UTF8.GetString([byte[]]$rawBytes)
    try { $obj = $text | ConvertFrom-Json } catch { $script:P36_INVENTORY_REASON = 'inventory_parse_failed'; return $null }
    if ($null -eq $obj) { $script:P36_INVENTORY_REASON = 'inventory_parse_failed'; return $null }

    $expectedKeys = @('workspace','readonly','workspace_by_cwd','writable_root_by_path')
    $actualKeys = @($obj.PSObject.Properties.Name)
    if ($actualKeys.Count -ne $expectedKeys.Count) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
    foreach ($k in $expectedKeys) {
        if ($actualKeys -notcontains $k) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
    }
    foreach ($k in $actualKeys) {
        if ($expectedKeys -notcontains $k) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
    }

    if ($obj.workspace -isnot [string]) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
    if ($obj.readonly -isnot [string]) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
    if ($obj.workspace_by_cwd -isnot [PSCustomObject] -and $obj.workspace_by_cwd -isnot [hashtable]) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
    if ($obj.writable_root_by_path -isnot [PSCustomObject] -and $obj.writable_root_by_path -isnot [hashtable]) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
    $wsByCwdProps = @($obj.workspace_by_cwd.PSObject.Properties)
    $writableProps = @($obj.writable_root_by_path.PSObject.Properties)
    if ($wsByCwdProps.Count -ne 10) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
    if ($writableProps.Count -ne 129) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }

    $sidRegex = '^S-\d+-\d+(-\d+)+$'
    if ($obj.workspace -notmatch $sidRegex) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
    if ($obj.readonly -notmatch $sidRegex) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }

    $sidList = [System.Collections.Generic.List[string]]::new()
    $sidList.Add($obj.workspace)
    $sidList.Add($obj.readonly)
    foreach ($p in $wsByCwdProps) {
        if ($p.Value -isnot [string]) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
        if ($p.Value -notmatch $sidRegex) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
        $sidList.Add($p.Value)
    }
    foreach ($p in $writableProps) {
        if ($p.Value -isnot [string]) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
        if ($p.Value -notmatch $sidRegex) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
        $sidList.Add($p.Value)
    }

    $unique = @($sidList | Select-Object -Unique)
    if ($unique.Count -ne 141) { $script:P36_INVENTORY_REASON = 'inventory_structure_invalid'; return $null }
    $sortedList = [System.Collections.Generic.List[string]]::new()
    foreach ($s in $unique) { $sortedList.Add($s) }
    $sortedList.Sort([System.StringComparer]::Ordinal)
    $sorted = @($sortedList)
    $joined = ($sorted -join "`n")
    $sha2 = [System.Security.Cryptography.SHA256]::Create()
    $sortedHash = [System.BitConverter]::ToString($sha2.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($joined))).Replace('-','').ToLowerInvariant()
    if ($ExpectedSortedHash -and $sortedHash -ne $ExpectedSortedHash.ToLowerInvariant()) {
        $script:P36_INVENTORY_REASON = 'inventory_sorted_hash_mismatch'
        return $null
    }
    return $sorted
}
