# shared-capability-parser.ps1
# Shared authoritative parser for configuration trust validation and the
# capability SID inventory. This component is part of the authenticated package.
#
# Production trust anchor:
#   UNCONFIGURED. The production public verification key is $null and the runtime
#   MUST fail closed with config_trust_anchor_unconfigured. Do not accept a public
#   key from environment variables, CLI arguments, or configuration contents.
#   Synthetic tests inject a test-only verification key by transforming a copy of
#   this component; the production source is never modified at runtime.

# ---- Production trust anchor (must remain unconfigured) ----
$script:P36_PRODUCTION_PUBLIC_KEY_XML = $null

# ---- Fixed local configuration path (no redirection) ----
$script:P36_CONFIG_PATH = 'C:\ProgramData\SOCopilot\private-config.json'

# ---- Configuration schema ----
$script:P36_CONFIG_REQUIRED_FIELDS = @(
    'version',
    'issuedAt',
    'expiresAt',
    'expectedCallerIdentity',
    'expectedUserSid',
    'expectedCapabilitySids',
    'capabilityInventoryPath',
    'expectedRawInventoryHash',
    'expectedSortedInventoryHash',
    'signature'
)

$script:P36_CONFIG_OPTIONAL_FIELDS = @(
    'expectedIntegritySid',
    'expectedAdminGroupSids',
    'manifestCanonicalHash'
)

$script:P36_CONFIG_ALLOWED_FIELDS = @($script:P36_CONFIG_REQUIRED_FIELDS + $script:P36_CONFIG_OPTIONAL_FIELDS)

# Documented canonical field order for the signed payload (signature excluded).
$script:P36_CONFIG_CANONICAL_FIELD_ORDER = @(
    'capabilityInventoryPath',
    'expectedAdminGroupSids',
    'expectedCallerIdentity',
    'expectedCapabilitySids',
    'expectedIntegritySid',
    'expectedRawInventoryHash',
    'expectedSortedInventoryHash',
    'expectedUserSid',
    'expiresAt',
    'issuedAt',
    'manifestCanonicalHash',
    'version'
)

$script:P36_CONFIG_MAX_VALIDITY_SECONDS = 30 * 24 * 60 * 60
$script:P36_CONFIG_MAX_FUTURE_SKEW_SECONDS = 5 * 60
$script:P36_CONFIG_MAX_ARRAY_ITEMS = 1024

# Stable, non-sensitive reason code set by Get-PrivateConfig.
$script:P36_CONFIG_REASON = 'OK'

# ---- Strict JSON parser ----
# json-strict-parser.ps1 (embedded shared implementation)
# Strict duplicate-aware JSON parser for Windows PowerShell 5.1 / .NET Framework.
# Preserves token types: string, integer, double, boolean, null, array, object.
# Returns OrderedDictionary objects with ordinal (case-sensitive) key lookup.
# Rejects duplicate property names (decoded, ordinal case-insensitive) at every
# object level, malformed JSON, trailing content, trailing commas, invalid or
# uppercase escapes, unpaired surrogates, unescaped control characters, invalid
# numbers, and non-finite numbers.

$script:JsonStrictText = ''
$script:JsonStrictPos = 0
$script:JsonStrictLen = 0

function JsonStrict-Error {
    param([string]$Msg)
    throw "JSON_PARSE_ERROR: $Msg at position $script:JsonStrictPos"
}

function JsonStrict-SkipWs {
    while ($script:JsonStrictPos -lt $script:JsonStrictLen) {
        $ch = $script:JsonStrictText[$script:JsonStrictPos]
        if ($ch -eq ' ' -or $ch -eq "`t" -or $ch -eq "`n" -or $ch -eq "`r") {
            $script:JsonStrictPos++
        } else { break }
    }
}

function JsonStrict-ParseString {
    # Returns a [string] with decoded escapes. Throws on error.
    if ($script:JsonStrictText[$script:JsonStrictPos] -ne '"') { JsonStrict-Error 'expected string' }
    $script:JsonStrictPos++
    $sb = New-Object System.Text.StringBuilder
    while ($script:JsonStrictPos -lt $script:JsonStrictLen) {
        $ch = $script:JsonStrictText[$script:JsonStrictPos]
        if ($ch -eq '"') {
            $script:JsonStrictPos++
            return $sb.ToString()
        }
        if ($ch -eq '\') {
            $script:JsonStrictPos++
            if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Error 'truncated escape' }
            $esc = $script:JsonStrictText[$script:JsonStrictPos]
            if ($esc -ceq '"') { [void]$sb.Append('"'); $script:JsonStrictPos++; continue }
            if ($esc -ceq '\') { [void]$sb.Append('\'); $script:JsonStrictPos++; continue }
            if ($esc -ceq '/') { [void]$sb.Append('/'); $script:JsonStrictPos++; continue }
            if ($esc -ceq 'b') { [void]$sb.Append("`b"); $script:JsonStrictPos++; continue }
            if ($esc -ceq 'f') { [void]$sb.Append("`f"); $script:JsonStrictPos++; continue }
            if ($esc -ceq 'n') { [void]$sb.Append("`n"); $script:JsonStrictPos++; continue }
            if ($esc -ceq 'r') { [void]$sb.Append("`r"); $script:JsonStrictPos++; continue }
            if ($esc -ceq 't') { [void]$sb.Append("`t"); $script:JsonStrictPos++; continue }
            if ($esc -ceq 'u') {
                $script:JsonStrictPos++
                if ($script:JsonStrictPos + 4 -gt $script:JsonStrictLen) { JsonStrict-Error 'truncated unicode escape' }
                $hex = $script:JsonStrictText.Substring($script:JsonStrictPos, 4)
                if ($hex -cnotmatch '^[0-9a-fA-F]{4}$') { JsonStrict-Error 'invalid unicode escape' }
                $code = [Convert]::ToInt32($hex, 16)
                if ($code -ge 0xD800 -and $code -le 0xDBFF) {
                    if ($script:JsonStrictPos + 10 -gt $script:JsonStrictLen) { JsonStrict-Error 'unpaired high surrogate' }
                    if ($script:JsonStrictText[$script:JsonStrictPos + 4] -cne '\' -or $script:JsonStrictText[$script:JsonStrictPos + 5] -cne 'u') {
                        JsonStrict-Error 'unpaired high surrogate'
                    }
                    $hexLow = $script:JsonStrictText.Substring($script:JsonStrictPos + 6, 4)
                    if ($hexLow -cnotmatch '^[0-9a-fA-F]{4}$') { JsonStrict-Error 'invalid surrogate unicode escape' }
                    $codeLow = [Convert]::ToInt32($hexLow, 16)
                    if ($codeLow -lt 0xDC00 -or $codeLow -gt 0xDFFF) { JsonStrict-Error 'unpaired high surrogate' }
                    [void]$sb.Append([char]$code)
                    [void]$sb.Append([char]$codeLow)
                    $script:JsonStrictPos += 10
                    continue
                }
                if ($code -ge 0xDC00 -and $code -le 0xDFFF) { JsonStrict-Error 'unpaired low surrogate' }
                [void]$sb.Append([char]$code)
                $script:JsonStrictPos += 4
                continue
            }
            JsonStrict-Error 'invalid or uppercase escape sequence'
        }
        if ([int][char]$ch -lt 0x20) { JsonStrict-Error 'unescaped control character' }
        $codeUnit = [int][char]$ch
        if ($codeUnit -ge 0xD800 -and $codeUnit -le 0xDBFF) {
            if ($script:JsonStrictPos + 1 -ge $script:JsonStrictLen) { JsonStrict-Error 'unpaired high surrogate character' }
            $nextUnit = [int][char]$script:JsonStrictText[$script:JsonStrictPos + 1]
            if ($nextUnit -lt 0xDC00 -or $nextUnit -gt 0xDFFF) { JsonStrict-Error 'unpaired high surrogate character' }
            [void]$sb.Append($ch)
            [void]$sb.Append($script:JsonStrictText[$script:JsonStrictPos + 1])
            $script:JsonStrictPos += 2
            continue
        }
        if ($codeUnit -ge 0xDC00 -and $codeUnit -le 0xDFFF) { JsonStrict-Error 'unpaired low surrogate character' }
        [void]$sb.Append($ch)
        $script:JsonStrictPos++
    }
    JsonStrict-Error 'unterminated string'
}

function JsonStrict-ParseNumber {
    $start = $script:JsonStrictPos
    if ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -eq '-') {
        $script:JsonStrictPos++
    }
    if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Error 'truncated number' }
    $firstDigit = $script:JsonStrictText[$script:JsonStrictPos]
    if ($firstDigit -eq '0') {
        $script:JsonStrictPos++
        if ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -match '[0-9]') {
            JsonStrict-Error 'leading zero in number'
        }
    } elseif ($firstDigit -match '[1-9]') {
        $script:JsonStrictPos++
        while ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -match '[0-9]') {
            $script:JsonStrictPos++
        }
    } else {
        JsonStrict-Error 'invalid number'
    }
    $isFloat = $false
    if ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -eq '.') {
        $isFloat = $true
        $script:JsonStrictPos++
        if ($script:JsonStrictPos -ge $script:JsonStrictLen -or $script:JsonStrictText[$script:JsonStrictPos] -notmatch '[0-9]') {
            JsonStrict-Error 'invalid fraction'
        }
        while ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -match '[0-9]') {
            $script:JsonStrictPos++
        }
    }
    if ($script:JsonStrictPos -lt $script:JsonStrictLen -and ($script:JsonStrictText[$script:JsonStrictPos] -eq 'e' -or $script:JsonStrictText[$script:JsonStrictPos] -eq 'E')) {
        $isFloat = $true
        $script:JsonStrictPos++
        if ($script:JsonStrictPos -lt $script:JsonStrictLen -and ($script:JsonStrictText[$script:JsonStrictPos] -eq '+' -or $script:JsonStrictText[$script:JsonStrictPos] -eq '-')) {
            $script:JsonStrictPos++
        }
        if ($script:JsonStrictPos -ge $script:JsonStrictLen -or $script:JsonStrictText[$script:JsonStrictPos] -notmatch '[0-9]') {
            JsonStrict-Error 'invalid exponent'
        }
        while ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -match '[0-9]') {
            $script:JsonStrictPos++
        }
    }
    $numStr = $script:JsonStrictText.Substring($start, $script:JsonStrictPos - $start)
    if ($isFloat) {
        $val = 0.0
        if (-not [double]::TryParse($numStr, [System.Globalization.NumberStyles]::Float, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$val)) {
            JsonStrict-Error 'invalid number value'
        }
        if ([double]::IsNaN($val) -or [double]::IsInfinity($val)) { JsonStrict-Error 'non-finite number' }
        return [double]$val
    } else {
        $val = 0
        if (-not [long]::TryParse($numStr, [System.Globalization.NumberStyles]::Integer, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$val)) {
            JsonStrict-Error 'invalid integer value'
        }
        if ($val -ge [int]::MinValue -and $val -le [int]::MaxValue) {
            return [int]$val
        }
        return [long]$val
    }
}

function Test-P36JsonArrayToken {
    param($Value)
    return ($Value -is [System.Management.Automation.PSCustomObject] -and $null -ne $Value.PSObject.Properties['P36JsonArray'])
}

function JsonStrict-ParseValue {
    JsonStrict-SkipWs
    if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Error 'unexpected end of input' }
    $ch = $script:JsonStrictText[$script:JsonStrictPos]
    if ($ch -eq '{') { return (JsonStrict-ParseObject) }
    if ($ch -eq '[') { return (JsonStrict-ParseArray) }
    if ($ch -eq '"') { return (JsonStrict-ParseString) }
    if ($ch -eq 't') {
        if ($script:JsonStrictPos + 4 -le $script:JsonStrictLen -and $script:JsonStrictText.Substring($script:JsonStrictPos, 4) -ceq 'true') {
            $script:JsonStrictPos += 4
            return $true
        }
        JsonStrict-Error 'invalid literal'
    }
    if ($ch -eq 'f') {
        if ($script:JsonStrictPos + 5 -le $script:JsonStrictLen -and $script:JsonStrictText.Substring($script:JsonStrictPos, 5) -ceq 'false') {
            $script:JsonStrictPos += 5
            return $false
        }
        JsonStrict-Error 'invalid literal'
    }
    if ($ch -eq 'n') {
        if ($script:JsonStrictPos + 4 -le $script:JsonStrictLen -and $script:JsonStrictText.Substring($script:JsonStrictPos, 4) -ceq 'null') {
            $script:JsonStrictPos += 4
            return $null
        }
        JsonStrict-Error 'invalid literal'
    }
    if ($ch -eq '-' -or $ch -match '[0-9]') { return (JsonStrict-ParseNumber) }
    JsonStrict-Error 'unexpected character'
}

function JsonStrict-ParseObject {
    $obj = New-Object System.Collections.Specialized.OrderedDictionary([System.StringComparer]::Ordinal)
    $seenKeys = New-Object 'System.Collections.Generic.HashSet[string]'([System.StringComparer]::OrdinalIgnoreCase)
    $script:JsonStrictPos++
    JsonStrict-SkipWs
    if ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -eq '}') {
        $script:JsonStrictPos++
        return $obj
    }
    while ($true) {
        JsonStrict-SkipWs
        if ($script:JsonStrictPos -ge $script:JsonStrictLen -or $script:JsonStrictText[$script:JsonStrictPos] -ne '"') {
            JsonStrict-Error 'expected property name'
        }
        $key = JsonStrict-ParseString
        if (-not $seenKeys.Add($key)) {
            JsonStrict-Error 'duplicate property name'
        }
        JsonStrict-SkipWs
        if ($script:JsonStrictPos -ge $script:JsonStrictLen -or $script:JsonStrictText[$script:JsonStrictPos] -ne ':') {
            JsonStrict-Error 'expected colon after property name'
        }
        $script:JsonStrictPos++
        $val = JsonStrict-ParseValue
        if (Test-P36JsonArrayToken -Value $val) { $obj[$key] = $val.Items } else { $obj[$key] = $val }
        JsonStrict-SkipWs
        if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Error 'unterminated object' }
        $ch = $script:JsonStrictText[$script:JsonStrictPos]
        if ($ch -eq ',') {
            $script:JsonStrictPos++
            JsonStrict-SkipWs
            if ($script:JsonStrictPos -ge $script:JsonStrictLen -or $script:JsonStrictText[$script:JsonStrictPos] -eq '}') {
                JsonStrict-Error 'trailing comma'
            }
            continue
        }
        if ($ch -eq '}') {
            $script:JsonStrictPos++
            break
        }
        JsonStrict-Error 'expected comma or closing brace'
    }
    return $obj
}

function JsonStrict-ParseArray {
    $arr = New-Object 'System.Collections.Generic.List[object]'
    $script:JsonStrictPos++
    JsonStrict-SkipWs
    if ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -eq ']') {
        $script:JsonStrictPos++
        return [pscustomobject]@{ P36JsonArray = $true; Items = $arr.ToArray() }
    }
    while ($true) {
        $val = JsonStrict-ParseValue
        if (Test-P36JsonArrayToken -Value $val) { [void]$arr.Add($val.Items) } else { [void]$arr.Add($val) }
        JsonStrict-SkipWs
        if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Error 'unterminated array' }
        $ch = $script:JsonStrictText[$script:JsonStrictPos]
        if ($ch -eq ',') {
            $script:JsonStrictPos++
            JsonStrict-SkipWs
            if ($script:JsonStrictPos -ge $script:JsonStrictLen -or $script:JsonStrictText[$script:JsonStrictPos] -eq ']') {
                JsonStrict-Error 'trailing comma'
            }
            continue
        }
        if ($ch -eq ']') {
            $script:JsonStrictPos++
            break
        }
        JsonStrict-Error 'expected comma or closing bracket'
    }
    return [pscustomobject]@{ P36JsonArray = $true; Items = $arr.ToArray() }
}

function ConvertFrom-JsonStrict {
    param([string]$Json)
    $script:JsonStrictText = $Json
    $script:JsonStrictPos = 0
    $script:JsonStrictLen = $Json.Length
    JsonStrict-SkipWs
    if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Error 'empty input' }
    $result = JsonStrict-ParseValue
    JsonStrict-SkipWs
    if ($script:JsonStrictPos -ne $script:JsonStrictLen) {
        JsonStrict-Error 'trailing content after JSON value'
    }
    if (Test-P36JsonArrayToken -Value $result) {
        $items = $result.Items
        return ,$items
    }
    return $result
}

# Test function: returns $true if valid, $false if invalid.
function Test-JsonStrict {
    param([string]$Json)
    try {
        $null = ConvertFrom-JsonStrict -Json $Json
        return $true
    } catch {
        return $false
    }
}

# Backward-compatible name: returns $true only for strict JSON with no duplicate
# property names (decoded, ordinal case-insensitive) and no malformed constructs.
function Test-NoDuplicateJsonKeys {
    param([string]$JsonStr)
    return (Test-JsonStrict -Json $JsonStr)
}

# ---- Canonical configuration serialization ----
# Contract:
#   * UTF-8 without BOM when encoded to bytes by Get-PrivateConfigCanonicalBytes.
#   * Compact JSON: no insignificant whitespace, fixed documented field order
#     ($script:P36_CONFIG_CANONICAL_FIELD_ORDER) excluding signature.
#   * Optional protected fields are emitted only when present.
#   * Strings are escaped minimally: quote, backslash, \b, \f, \n, \r, \t, and
#     other control characters U+0000..U+001F as lowercase \u00xx. All other
#     Unicode scalar values are emitted directly as UTF-8; no Unicode
#     normalization is performed.
#   * Arrays preserve validated order and serialize as compact JSON arrays.
#   * Integers serialize in invariant decimal form (config version must be 1).
function ConvertTo-P36CanonicalJsonString {
    param([string]$Value)
    if ($null -eq $Value) { throw 'CanonicalJsonString: null value' }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    for ($i = 0; $i -lt $Value.Length; $i++) {
        $ch = $Value[$i]
        $code = [int][char]$ch
        if ($code -ge 0xD800 -and $code -le 0xDBFF) {
            if ($i + 1 -ge $Value.Length) { throw 'CanonicalJsonString: unpaired high surrogate' }
            $nextCode = [int][char]$Value[$i + 1]
            if ($nextCode -lt 0xDC00 -or $nextCode -gt 0xDFFF) { throw 'CanonicalJsonString: unpaired high surrogate' }
            [void]$sb.Append($ch)
            [void]$sb.Append($Value[$i + 1])
            $i++
            continue
        }
        if ($code -ge 0xDC00 -and $code -le 0xDFFF) { throw 'CanonicalJsonString: unpaired low surrogate' }
        if ($code -eq 0x22) { [void]$sb.Append('\"'); continue }
        if ($code -eq 0x5C) { [void]$sb.Append('\\'); continue }
        if ($code -eq 0x08) { [void]$sb.Append('\b'); continue }
        if ($code -eq 0x0C) { [void]$sb.Append('\f'); continue }
        if ($code -eq 0x0A) { [void]$sb.Append('\n'); continue }
        if ($code -eq 0x0D) { [void]$sb.Append('\r'); continue }
        if ($code -eq 0x09) { [void]$sb.Append('\t'); continue }
        if ($code -lt 0x20) {
            [void]$sb.Append('\u' + $code.ToString('x4', [System.Globalization.CultureInfo]::InvariantCulture))
            continue
        }
        [void]$sb.Append($ch)
    }
    [void]$sb.Append('"')
    return $sb.ToString()
}

function ConvertTo-P36CanonicalJsonValue {
    param($Value)
    if ($Value -is [string]) {
        return (ConvertTo-P36CanonicalJsonString -Value $Value)
    }
    if ($Value -is [int] -or $Value -is [long]) {
        return ([long]$Value).ToString([System.Globalization.CultureInfo]::InvariantCulture)
    }
    if ($Value -is [array]) {
        $parts = New-Object 'System.Collections.Generic.List[string]'
        foreach ($item in $Value) {
            if ($null -eq $item -or $item -is [array]) {
                throw 'CanonicalJsonValue: unsupported validated array item'
            }
            [void]$parts.Add((ConvertTo-P36CanonicalJsonValue -Value $item))
        }
        return '[' + ($parts.ToArray() -join ',') + ']'
    }
    throw 'CanonicalJsonValue: unsupported validated value type'
}

function ConvertTo-P36CanonicalConfigJson {
    param($Config)
    if ($null -eq $Config -or $Config -isnot [System.Collections.IDictionary]) {
        throw 'CanonicalConfigJson: config must be a validated dictionary'
    }
    foreach ($k in @($Config.Keys)) {
        if ($script:P36_CONFIG_ALLOWED_FIELDS -cnotcontains [string]$k) {
            throw "CanonicalConfigJson: unknown field '$k'"
        }
    }
    foreach ($requiredField in $script:P36_CONFIG_REQUIRED_FIELDS) {
        if ($requiredField -eq 'signature') { continue }
        if (-not $Config.Contains($requiredField)) {
            throw "CanonicalConfigJson: missing field '$requiredField'"
        }
    }
    $parts = New-Object 'System.Collections.Generic.List[string]'
    foreach ($field in $script:P36_CONFIG_CANONICAL_FIELD_ORDER) {
        if ($field -eq 'signature') { continue }
        if ($Config.Contains($field)) {
            $val = $Config[$field]
            if ($null -eq $val) { throw "CanonicalConfigJson: null field $field" }
            $keyJson = ConvertTo-P36CanonicalJsonString -Value $field
            $valJson = ConvertTo-P36CanonicalJsonValue -Value $val
            [void]$parts.Add($keyJson + ':' + $valJson)
        }
    }
    return '{' + ($parts.ToArray() -join ',') + '}'
}

function Get-P36CanonicalUtf8Bytes {
    param([string]$Text)
    $enc = New-Object System.Text.UTF8Encoding($false)
    return ,$enc.GetBytes($Text)
}

# ---- Configuration validation helpers ----
function Test-P36CanonicalSid {
    param($Value)
    if ($Value -isnot [string]) { return $false }
    if ($Value.Length -lt 5 -or $Value.Length -gt 184) { return $false }
    if ($Value -cnotmatch '^S-1-(0|[1-9][0-9]*)(-(0|[1-9][0-9]*))+$') { return $false }
    try {
        $sid = New-Object System.Security.Principal.SecurityIdentifier($Value)
        return ($sid.Value -ceq $Value)
    } catch {
        return $false
    }
}

function Test-P36LocalAbsoluteInventoryPath {
    param($Value)
    if ($Value -isnot [string]) { return $false }
    if ($Value.Length -lt 4 -or $Value.Length -gt 1024) { return $false }
    if ($Value -cne $Value.Trim()) { return $false }
    if ($Value -match '[\x00-\x1f\x7f<>"|?*]') { return $false }
    if ($Value -cmatch '^\\\\') { return $false }
    if ($Value -cnotmatch '^[A-Za-z]:\\') { return $false }
    if ($Value.Substring(2).IndexOf(':') -ge 0) { return $false }
    if ($Value -match '(^|\\)\.\.(\\|$)') { return $false }
    if ($Value.IndexOf('/') -ge 0) { return $false }
    return $true
}

function ConvertFrom-P36StrictUtcTimestamp {
    param($Value)
    if ($Value -isnot [string]) { return $null }
    if ($Value -cnotmatch '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$') { return $null }
    $parsed = [DateTime]::MinValue
    $styles = [System.Globalization.DateTimeStyles]::AssumeUniversal -bor [System.Globalization.DateTimeStyles]::AdjustToUniversal
    try {
        $ok = [DateTime]::TryParseExact($Value, "yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture, $styles, [ref]$parsed)
    } catch {
        return $null
    }
    if (-not $ok) { return $null }
    if ($parsed.Kind -ne [DateTimeKind]::Utc) { $parsed = [DateTime]::SpecifyKind($parsed, [DateTimeKind]::Utc) }
    return $parsed
}

function Test-P36StrictUtcTimestampFormat {
    param($Value)
    return ($null -ne (ConvertFrom-P36StrictUtcTimestamp -Value $Value))
}

function Test-P36CallerIdentityValue {
    param($Value)
    if ($Value -isnot [string]) { return $false }
    if ($Value.Length -lt 3 -or $Value.Length -gt 256) { return $false }
    if ([string]::IsNullOrWhiteSpace($Value)) { return $false }
    if ($Value -cne $Value.Trim()) { return $false }
    if ($Value -match '[\x00-\x1f\x7f]') { return $false }
    if ($Value.IndexOf('/') -ge 0) { return $false }
    $parts = $Value.Split([char]92)
    if ($parts.Length -ne 2) { return $false }
    if ([string]::IsNullOrWhiteSpace($parts[0]) -or [string]::IsNullOrWhiteSpace($parts[1])) { return $false }
    return $true
}

function New-P36RsaFromPublicKeyXml {
    param([string]$Xml)
    if ([string]::IsNullOrEmpty($Xml)) { throw 'empty public key' }
    if ($Xml -match '<D>') { throw 'private key material not permitted in trust anchor' }
    $rsa = New-Object System.Security.Cryptography.RSACryptoServiceProvider
    $rsa.PersistKeyInCsp = $false
    try {
        $rsa.FromXmlString($Xml)
        return $rsa
    } catch {
        $rsa.Dispose()
        throw
    }
}

# Internal validation seam. Production Get-PrivateConfig supplies only the
# compiled-in trust anchor and current UTC time. Tests may call this function
# directly with a synthetic key and fixed time; no environment variable, CLI
# parameter, or configuration-supplied key is consulted here.
function Test-P36ValueContainsNestedObject {
    param($Value)
    if ($Value -is [System.Collections.Specialized.OrderedDictionary]) { return $true }
    if ($Value -is [array]) {
        foreach ($item in $Value) {
            if (Test-P36ValueContainsNestedObject -Value $item) { return $true }
        }
    }
    return $false
}

function Get-P36PrivateConfigFromBytes {
    param(
        [byte[]]$Bytes,
        [System.Security.Cryptography.RSA]$VerifyKey,
        [DateTime]$NowUtc
    )
    $fail = {
        param([string]$Reason)
        return [ordered]@{ Ok = $false; Reason = $Reason; Config = $null }
    }

    if ($null -eq $VerifyKey) { return (& $fail 'config_trust_anchor_unconfigured') }
    if ($null -eq $Bytes -or $Bytes.Length -eq 0) { return (& $fail 'config_empty') }
    if ($Bytes.Length -ge 3 -and $Bytes[0] -eq 0xEF -and $Bytes[1] -eq 0xBB -and $Bytes[2] -eq 0xBF) {
        return (& $fail 'config_invalid_encoding')
    }

    $text = $null
    try {
        $strictUtf8 = New-Object System.Text.UTF8Encoding($false, $true)
        $text = $strictUtf8.GetString($Bytes)
    } catch {
        return (& $fail 'config_invalid_encoding')
    }
    if ($null -eq $text -or $text.Trim().Length -eq 0) { return (& $fail 'config_empty') }
    if ($text[0] -eq [char]0xFEFF) { return (& $fail 'config_invalid_encoding') }
    # Reject any unpaired UTF-16 surrogate in decoded text.
    for ($i = 0; $i -lt $text.Length; $i++) {
        $code = [int][char]$text[$i]
        if ($code -ge 0xD800 -and $code -le 0xDBFF) {
            if ($i + 1 -ge $text.Length) { return (& $fail 'config_invalid_encoding') }
            $next = [int][char]$text[$i + 1]
            if ($next -lt 0xDC00 -or $next -gt 0xDFFF) { return (& $fail 'config_invalid_encoding') }
            $i++
            continue
        }
        if ($code -ge 0xDC00 -and $code -le 0xDFFF) { return (& $fail 'config_invalid_encoding') }
    }

    $root = $null
    try {
        $root = ConvertFrom-JsonStrict -Json $text
    } catch {
        if ($_.Exception.Message -match 'duplicate property name') { return (& $fail 'config_duplicate_key') }
        return (& $fail 'config_malformed_json')
    }
    if ($root -isnot [System.Collections.Specialized.OrderedDictionary]) {
        return (& $fail 'config_top_level_not_object')
    }

    # Configuration is a flat object: values may be scalars or arrays of scalars.
    # Nested objects at any depth are prohibited.
    foreach ($key in @($root.Keys)) {
        $val = $root[$key]
        if (Test-P36ValueContainsNestedObject -Value $val) { return (& $fail 'config_nested_object') }
    }

    $actualFields = @($root.Keys)
    foreach ($f in $actualFields) {
        if ($script:P36_CONFIG_ALLOWED_FIELDS -cnotcontains $f) { return (& $fail 'config_unknown_field') }
    }
    foreach ($f in $script:P36_CONFIG_REQUIRED_FIELDS) {
        if ($actualFields -cnotcontains $f) { return (& $fail 'config_missing_field') }
    }

    $validated = New-Object System.Collections.Specialized.OrderedDictionary([System.StringComparer]::Ordinal)

    # version: JSON integer token exactly 1 (no string/boolean/double coercion).
    $version = $root['version']
    if (-not ($version -is [int] -or $version -is [long])) { return (& $fail 'config_wrong_type') }
    if ([long]$version -ne 1) { return (& $fail 'config_unsupported_version') }
    $validated['version'] = [int]1

    # issuedAt / expiresAt: strict UTC timestamps.
    $issuedAtRaw = $root['issuedAt']
    $expiresAtRaw = $root['expiresAt']
    if ($issuedAtRaw -isnot [string] -or $expiresAtRaw -isnot [string]) { return (& $fail 'config_wrong_type') }
    $issuedAt = ConvertFrom-P36StrictUtcTimestamp -Value $issuedAtRaw
    if ($null -eq $issuedAt) { return (& $fail 'config_invalid_timestamp') }
    $expiresAt = ConvertFrom-P36StrictUtcTimestamp -Value $expiresAtRaw
    if ($null -eq $expiresAt) { return (& $fail 'config_invalid_timestamp') }
    $validated['issuedAt'] = [string]$issuedAtRaw
    $validated['expiresAt'] = [string]$expiresAtRaw

    # expectedCallerIdentity
    $identity = $root['expectedCallerIdentity']
    if (-not (Test-P36CallerIdentityValue -Value $identity)) {
        if ($identity -isnot [string]) { return (& $fail 'config_wrong_type') }
        return (& $fail 'config_invalid_identity')
    }
    $validated['expectedCallerIdentity'] = [string]$identity

    # expectedUserSid
    $userSid = $root['expectedUserSid']
    if (-not (Test-P36CanonicalSid -Value $userSid)) { return (& $fail 'config_invalid_sid') }
    $validated['expectedUserSid'] = [string]$userSid

    # expectedCapabilitySids
    $capSidsRaw = $root['expectedCapabilitySids']
    if ($capSidsRaw -isnot [array]) { return (& $fail 'config_wrong_type') }
    if ($capSidsRaw.Length -eq 0 -or $capSidsRaw.Length -gt $script:P36_CONFIG_MAX_ARRAY_ITEMS) { return (& $fail 'config_invalid_sid') }
    $capSids = New-Object 'System.Collections.Generic.List[string]'
    $capSeen = New-Object 'System.Collections.Generic.HashSet[string]'([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($s in $capSidsRaw) {
        if (-not (Test-P36CanonicalSid -Value $s)) { return (& $fail 'config_invalid_sid') }
        if (-not $capSeen.Add([string]$s)) { return (& $fail 'config_duplicate_sid') }
        [void]$capSids.Add([string]$s)
    }
    $validated['expectedCapabilitySids'] = [string[]]$capSids.ToArray()

    # capabilityInventoryPath
    $invPath = $root['capabilityInventoryPath']
    if ($invPath -isnot [string]) { return (& $fail 'config_wrong_type') }
    if ($invPath.Trim().Length -eq 0) { return (& $fail 'config_wrong_type') }
    if (-not (Test-P36LocalAbsoluteInventoryPath -Value $invPath)) { return (& $fail 'config_disallowed_path') }
    try {
        if (-not (Test-Path -LiteralPath $invPath -PathType Leaf)) { return (& $fail 'config_path_not_found') }
        $fileInfo = New-Object System.IO.FileInfo($invPath)
        if (($fileInfo.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { return (& $fail 'config_reparse_point') }
    } catch {
        return (& $fail 'config_path_error')
    }
    $validated['capabilityInventoryPath'] = [string]$invPath

    # Inventory hashes: 64 hex characters. Exact validated text is signed.
    $rawHash = $root['expectedRawInventoryHash']
    $sortedHash = $root['expectedSortedInventoryHash']
    if ($rawHash -isnot [string] -or $rawHash -cnotmatch '^[0-9a-fA-F]{64}$') { return (& $fail 'config_invalid_hash') }
    if ($sortedHash -isnot [string] -or $sortedHash -cnotmatch '^[0-9a-fA-F]{64}$') { return (& $fail 'config_invalid_hash') }
    $validated['expectedRawInventoryHash'] = [string]$rawHash
    $validated['expectedSortedInventoryHash'] = [string]$sortedHash

    # Optional expectedIntegritySid
    if ($actualFields -ccontains 'expectedIntegritySid') {
        $intSid = $root['expectedIntegritySid']
        if (-not (Test-P36CanonicalSid -Value $intSid)) { return (& $fail 'config_invalid_sid') }
        $validated['expectedIntegritySid'] = [string]$intSid
    }

    # Optional expectedAdminGroupSids
    if ($actualFields -ccontains 'expectedAdminGroupSids') {
        $adminRaw = $root['expectedAdminGroupSids']
        if ($adminRaw -isnot [array]) { return (& $fail 'config_wrong_type') }
        if ($adminRaw.Length -eq 0 -or $adminRaw.Length -gt $script:P36_CONFIG_MAX_ARRAY_ITEMS) { return (& $fail 'config_invalid_sid') }
        $adminList = New-Object 'System.Collections.Generic.List[string]'
        $adminSeen = New-Object 'System.Collections.Generic.HashSet[string]'([System.StringComparer]::OrdinalIgnoreCase)
        foreach ($s in $adminRaw) {
            if (-not (Test-P36CanonicalSid -Value $s)) { return (& $fail 'config_invalid_sid') }
            if (-not $adminSeen.Add([string]$s)) { return (& $fail 'config_duplicate_sid') }
            [void]$adminList.Add([string]$s)
        }
        $validated['expectedAdminGroupSids'] = [string[]]$adminList.ToArray()
    }

    # Optional manifestCanonicalHash
    if ($actualFields -ccontains 'manifestCanonicalHash') {
        $mHash = $root['manifestCanonicalHash']
        if ($mHash -isnot [string] -or $mHash -cnotmatch '^[0-9a-fA-F]{64}$') { return (& $fail 'config_invalid_hash') }
        $validated['manifestCanonicalHash'] = [string]$mHash
    }

    # signature: required non-empty strict base64; verified over canonical bytes.
    $signatureRaw = $root['signature']
    if ($signatureRaw -isnot [string]) { return (& $fail 'config_invalid_signature') }
    if ($signatureRaw.Length -eq 0 -or ($signatureRaw.Length % 4) -ne 0 -or $signatureRaw -cnotmatch '^[A-Za-z0-9+/]+={0,2}$') {
        return (& $fail 'config_invalid_signature')
    }
    $sigBytes = $null
    try {
        $sigBytes = [Convert]::FromBase64String($signatureRaw)
    } catch {
        return (& $fail 'config_invalid_signature')
    }
    if ($null -eq $sigBytes -or $sigBytes.Length -eq 0) { return (& $fail 'config_invalid_signature') }
    if ([Convert]::ToBase64String($sigBytes) -cne $signatureRaw) { return (& $fail 'config_invalid_signature') }
    try {
        if ($sigBytes.Length -ne [int]($VerifyKey.KeySize / 8)) { return (& $fail 'config_signature_invalid') }
    } catch {
        return (& $fail 'config_signature_invalid')
    }

    $canonicalJson = ConvertTo-P36CanonicalConfigJson -Config $validated
    $canonicalBytes = Get-P36CanonicalUtf8Bytes -Text $canonicalJson
    $verified = $false
    try {
        $verified = $VerifyKey.VerifyData($canonicalBytes, $sigBytes, [System.Security.Cryptography.HashAlgorithmName]::SHA256, [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
    } catch {
        $verified = $false
    }
    if (-not $verified) { return (& $fail 'config_signature_invalid') }

    # Freshness checks run only after schema validation and signature verification.
    $now = $NowUtc
    if ($now.Kind -eq [DateTimeKind]::Unspecified) {
        $now = [DateTime]::SpecifyKind($now, [DateTimeKind]::Utc)
    } elseif ($now.Kind -eq [DateTimeKind]::Local) {
        $now = $now.ToUniversalTime()
    }
    $validity = $expiresAt - $issuedAt
    if ($validity.Ticks -le 0) { return (& $fail 'config_invalid_validity_interval') }
    if ($validity.TotalSeconds -gt $script:P36_CONFIG_MAX_VALIDITY_SECONDS) { return (& $fail 'config_validity_too_long') }
    if ($issuedAt -gt $now.AddSeconds($script:P36_CONFIG_MAX_FUTURE_SKEW_SECONDS)) { return (& $fail 'config_issued_in_future') }
    if ($expiresAt -le $now) { return (& $fail 'config_expired') }

    return [ordered]@{ Ok = $true; Reason = 'OK'; Config = $validated }
}

function Get-P36PrivateConfigFromPath {
    param(
        [string]$Path,
        [System.Security.Cryptography.RSA]$VerifyKey,
        [DateTime]$NowUtc
    )
    if ([string]::IsNullOrEmpty($Path)) {
        return [ordered]@{ Ok = $false; Reason = 'config_missing'; Config = $null }
    }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return [ordered]@{ Ok = $false; Reason = 'config_missing'; Config = $null }
    }
    $rawBytes = $null
    try {
        $rawBytes = [System.IO.File]::ReadAllBytes($Path)
    } catch {
        return [ordered]@{ Ok = $false; Reason = 'config_unreadable'; Config = $null }
    }
    return (Get-P36PrivateConfigFromBytes -Bytes $rawBytes -VerifyKey $VerifyKey -NowUtc $NowUtc)
}

# Production loader. No parameters, no environment/CLI/config trust overrides.
# Returns the validated configuration ordered dictionary, or $null on failure
# with $script:P36_CONFIG_REASON set to a stable reason code.
function Get-PrivateConfig {
    $script:P36_CONFIG_REASON = 'OK'
    if ([string]::IsNullOrEmpty($script:P36_PRODUCTION_PUBLIC_KEY_XML)) {
        $script:P36_CONFIG_REASON = 'config_trust_anchor_unconfigured'
        return $null
    }
    $verifyKey = $null
    try {
        $verifyKey = New-P36RsaFromPublicKeyXml -Xml $script:P36_PRODUCTION_PUBLIC_KEY_XML
    } catch {
        $script:P36_CONFIG_REASON = 'config_trust_anchor_invalid'
        return $null
    }
    try {
        $result = Get-P36PrivateConfigFromPath -Path $script:P36_CONFIG_PATH -VerifyKey $verifyKey -NowUtc ([DateTime]::UtcNow)
        $script:P36_CONFIG_REASON = [string]$result.Reason
        if ($result.Ok) { return $result.Config }
        return $null
    } catch {
        $script:P36_CONFIG_REASON = 'config_validation_exception'
        return $null
    } finally {
        if ($null -ne $verifyKey) { $verifyKey.Dispose() }
    }
}

# ---- Capability SID inventory parser ----
# Path and expected hashes are supplied by the validated configuration.
function Get-CapabilitySidInventory {
    param(
        [string]$Path,
        [string]$ExpectedRawHash,
        [string]$ExpectedSortedHash
    )

    if ([string]::IsNullOrEmpty($Path)) { return $null }
    if ($ExpectedRawHash -cnotmatch '^[0-9a-fA-F]{64}$') { return $null }
    if ($ExpectedSortedHash -cnotmatch '^[0-9a-fA-F]{64}$') { return $null }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }

    try {
        $rawBytes = [System.IO.File]::ReadAllBytes($Path)
    } catch {
        return $null
    }
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $rawHash = [System.BitConverter]::ToString($sha.ComputeHash($rawBytes)).Replace('-','').ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
    if ($rawHash -cne $ExpectedRawHash.ToLowerInvariant()) { return $null }

    # UTF-8 without BOM; reject malformed UTF-8 and unpaired surrogates identically
    # to configuration loading.
    if ($rawBytes.Length -ge 3 -and $rawBytes[0] -eq 0xEF -and $rawBytes[1] -eq 0xBB -and $rawBytes[2] -eq 0xBF) { return $null }
    $text = $null
    try {
        $strictUtf8 = New-Object System.Text.UTF8Encoding($false, $true)
        $text = $strictUtf8.GetString($rawBytes)
    } catch {
        return $null
    }
    if ($null -eq $text -or $text.Length -eq 0 -or $text[0] -eq [char]0xFEFF) { return $null }
    for ($ci = 0; $ci -lt $text.Length; $ci++) {
        $cu = [int][char]$text[$ci]
        if ($cu -ge 0xD800 -and $cu -le 0xDBFF) {
            if ($ci + 1 -ge $text.Length) { return $null }
            $nextCu = [int][char]$text[$ci + 1]
            if ($nextCu -lt 0xDC00 -or $nextCu -gt 0xDFFF) { return $null }
            $ci++
            continue
        }
        if ($cu -ge 0xDC00 -and $cu -le 0xDFFF) { return $null }
    }

    try { $obj = ConvertFrom-JsonStrict -Json $text } catch { return $null }
    if ($obj -isnot [System.Collections.Specialized.OrderedDictionary]) { return $null }

    $expectedKeys = @('workspace','readonly','workspace_by_cwd','writable_root_by_path')
    $actualKeys = @($obj.Keys)
    if ($actualKeys.Count -ne $expectedKeys.Count) { return $null }
    foreach ($k in $expectedKeys) {
        if ($actualKeys -cnotcontains $k) { return $null }
    }
    foreach ($k in $actualKeys) {
        if ($expectedKeys -cnotcontains $k) { return $null }
    }

    if ($obj['workspace'] -isnot [string]) { return $null }
    if ($obj['readonly'] -isnot [string]) { return $null }
    $wsByCwd = $obj['workspace_by_cwd']
    $writableByPath = $obj['writable_root_by_path']
    if ($wsByCwd -isnot [System.Collections.Specialized.OrderedDictionary]) { return $null }
    if ($writableByPath -isnot [System.Collections.Specialized.OrderedDictionary]) { return $null }
    if ($wsByCwd.Count -ne 10) { return $null }
    if ($writableByPath.Count -ne 129) { return $null }

    if (-not (Test-P36CanonicalSid -Value $obj['workspace'])) { return $null }
    if (-not (Test-P36CanonicalSid -Value $obj['readonly'])) { return $null }

    $sidList = New-Object 'System.Collections.Generic.List[string]'
    $sidList.Add($obj['workspace'])
    $sidList.Add($obj['readonly'])
    foreach ($key in @($wsByCwd.Keys)) {
        $val = $wsByCwd[$key]
        if ($val -isnot [string]) { return $null }
        if (-not (Test-P36CanonicalSid -Value $val)) { return $null }
        $sidList.Add($val)
    }
    foreach ($key in @($writableByPath.Keys)) {
        $val = $writableByPath[$key]
        if ($val -isnot [string]) { return $null }
        if (-not (Test-P36CanonicalSid -Value $val)) { return $null }
        $sidList.Add($val)
    }

    $uniqueSeen = New-Object 'System.Collections.Generic.HashSet[string]'([System.StringComparer]::Ordinal)
    $uniqueList = New-Object 'System.Collections.Generic.List[string]'
    foreach ($s in $sidList) {
        if ($uniqueSeen.Add($s)) { [void]$uniqueList.Add($s) }
    }
    if ($uniqueList.Count -ne 141) { return $null }
    $sortedList = New-Object 'System.Collections.Generic.List[string]'
    foreach ($s in $uniqueList) { [void]$sortedList.Add($s) }
    $sortedList.Sort([System.StringComparer]::Ordinal)
    $sorted = $sortedList.ToArray()
    $joined = ($sorted -join "`n")
    $sha2 = [System.Security.Cryptography.SHA256]::Create()
    try {
        $sortedHash = [System.BitConverter]::ToString($sha2.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($joined))).Replace('-','').ToLowerInvariant()
    } finally {
        $sha2.Dispose()
    }
    if ($sortedHash -cne $ExpectedSortedHash.ToLowerInvariant()) { return $null }
    return $sorted
}
