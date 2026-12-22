# parent-source.ps1
# Phase 3.6 — Parent orchestration and output-validation implementation
# Launches six child batches sequentially, validates markers, reconciles to 154 PID manifest.

param(
    [string]$Mode = 'Parent',
    [string]$LauncherPath = '',
    [string]$PackageManifestJson = '',
    [string]$PackageSharedParserSource = '',
    [string]$PackageInteropSource = ''
)

$ErrorActionPreference = 'Stop'

# ---- Strict JSON parser (embedded) ----
# json-strict-parser.ps1
# Strict duplicate-aware JSON parser for Windows PowerShell 5.1 / .NET Framework.
# Preserves token types: string, integer, double, boolean, null.
# Returns OrderedDictionary objects with ordinal (case-sensitive) key lookup.
# Rejects duplicate keys (including case-variant duplicates) at every nesting level,
# malformed JSON, trailing content, invalid/uppercase escapes, unpaired surrogates,
# unescaped control characters, invalid numbers and trailing commas.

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
            # Escape letters are strictly lowercase (case-sensitive comparisons).
            if ($esc -ceq '"') { $sb.Append('"') | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq '\') { $sb.Append('\') | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq '/') { $sb.Append('/') | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq 'b') { $sb.Append("`b") | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq 'f') { $sb.Append("`f") | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq 'n') { $sb.Append("`n") | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq 'r') { $sb.Append("`r") | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq 't') { $sb.Append("`t") | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq 'u') {
                $script:JsonStrictPos++
                if ($script:JsonStrictPos + 4 -gt $script:JsonStrictLen) { JsonStrict-Error 'truncated unicode escape' }
                $hex = $script:JsonStrictText.Substring($script:JsonStrictPos, 4)
                if ($hex -cnotmatch '^[0-9a-fA-F]{4}$') { JsonStrict-Error 'invalid unicode escape' }
                $code = [Convert]::ToInt32($hex, 16)
                if ($code -ge 0xD800 -and $code -le 0xDBFF) {
                    # A high surrogate must be immediately followed by an escaped low surrogate.
                    if ($script:JsonStrictPos + 10 -gt $script:JsonStrictLen) { JsonStrict-Error 'unpaired high surrogate' }
                    if ($script:JsonStrictText[$script:JsonStrictPos + 4] -cne '\' -or $script:JsonStrictText[$script:JsonStrictPos + 5] -cne 'u') {
                        JsonStrict-Error 'unpaired high surrogate'
                    }
                    $hexLow = $script:JsonStrictText.Substring($script:JsonStrictPos + 6, 4)
                    if ($hexLow -cnotmatch '^[0-9a-fA-F]{4}$') { JsonStrict-Error 'invalid surrogate unicode escape' }
                    $codeLow = [Convert]::ToInt32($hexLow, 16)
                    if ($codeLow -lt 0xDC00 -or $codeLow -gt 0xDFFF) { JsonStrict-Error 'unpaired high surrogate' }
                    $sb.Append([char]$code) | Out-Null
                    $sb.Append([char]$codeLow) | Out-Null
                    $script:JsonStrictPos += 10
                    continue
                }
                if ($code -ge 0xDC00 -and $code -le 0xDFFF) { JsonStrict-Error 'unpaired low surrogate' }
                $sb.Append([char]$code) | Out-Null
                $script:JsonStrictPos += 4
                continue
            }
            JsonStrict-Error 'invalid or uppercase escape sequence'
        }
        # Reject unescaped control characters.
        if ([int][char]$ch -lt 0x20) { JsonStrict-Error 'unescaped control character' }
        # Reject unpaired raw UTF-16 surrogates; preserve valid surrogate pairs.
        $codeUnit = [int][char]$ch
        if ($codeUnit -ge 0xD800 -and $codeUnit -le 0xDBFF) {
            if ($script:JsonStrictPos + 1 -ge $script:JsonStrictLen) { JsonStrict-Error 'unpaired high surrogate character' }
            $nextUnit = [int][char]$script:JsonStrictText[$script:JsonStrictPos + 1]
            if ($nextUnit -lt 0xDC00 -or $nextUnit -gt 0xDFFF) { JsonStrict-Error 'unpaired high surrogate character' }
            $sb.Append($ch) | Out-Null
            $sb.Append($script:JsonStrictText[$script:JsonStrictPos + 1]) | Out-Null
            $script:JsonStrictPos += 2
            continue
        }
        if ($codeUnit -ge 0xDC00 -and $codeUnit -le 0xDFFF) { JsonStrict-Error 'unpaired low surrogate character' }
        $sb.Append($ch) | Out-Null
        $script:JsonStrictPos++
    }
    JsonStrict-Error 'unterminated string'
}

function JsonStrict-ParseNumber {
    $start = $script:JsonStrictPos
    # Optional minus
    if ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -eq '-') {
        $script:JsonStrictPos++
    }
    # Integer part
    if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Error 'truncated number' }
    $firstDigit = $script:JsonStrictText[$script:JsonStrictPos]
    if ($firstDigit -eq '0') {
        $script:JsonStrictPos++
        # No leading zeros unless the number is exactly 0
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
    # Fraction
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
    # Exponent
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
        return [double]$val
    } else {
        $val = 0
        if (-not [long]::TryParse($numStr, [System.Globalization.NumberStyles]::Integer, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$val)) {
            JsonStrict-Error 'invalid integer value'
        }
        # Return as int if fits, otherwise long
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
    JsonStrict-Error "unexpected character '$ch'"
}

function JsonStrict-ParseObject {
    # Ordinal comparer: property lookup is case-sensitive.
    $obj = [System.Collections.Specialized.OrderedDictionary]::new([System.StringComparer]::Ordinal)
    # OrdinalIgnoreCase rejects both exact and case-variant duplicate property names.
    $seenKeys = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    $script:JsonStrictPos++  # skip {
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
            JsonStrict-Error "duplicate property name '$key'"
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
    $arr = [System.Collections.Generic.List[object]]::new()
    $script:JsonStrictPos++  # skip [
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

# Test function: returns $true if valid, $false if invalid
function Test-JsonStrict {
    param([string]$Json)
    try {
        $null = ConvertFrom-JsonStrict -Json $Json
        return $true
    } catch {
        return $false
    }
}

# ---- Constants ----
$TIMEOUT_SECONDS = 15
$MAX_CMDLINE_CHARS = 32000
$EXPECTED_BATCH_COUNT = 6
$EXPECTED_RECORD_COUNT = 154

# Approved manifest band strings (Unicode en dash) — must match manifest exactly
$APPROVED_BANDS = @('0–4999','5000–9999','10000–14999','15000–19999','20000–24999','25000–29999')
$BAND_PID_RANGES = @{
    '0–4999' = @{Min = 0; Max = 4999}
    '5000–9999' = @{Min = 5000; Max = 9999}
    '10000–14999' = @{Min = 10000; Max = 14999}
    '15000–19999' = @{Min = 15000; Max = 19999}
    '20000–24999' = @{Min = 20000; Max = 24999}
    '25000–29999' = @{Min = 25000; Max = 29999}
}
$BAND_COUNTS = @{
    '0–4999' = 66
    '5000–9999' = 48
    '10000–14999' = 17
    '15000–19999' = 13
    '20000–24999' = 9
    '25000–29999' = 1
}

# Expected manifest digest and Codex capability SIDs are supplied by the
# validated signed configuration, not compiled into runtime source.

# ---- Load shared capability parser (authenticated package component only) ----
$sharedParserSource = $PackageSharedParserSource
if (-not $sharedParserSource) {
    Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=shared_parser_missing'
    exit 1
}
. ([scriptblock]::Create($sharedParserSource))

# Interop type P36Interop is already loaded by the launcher process.
# Do NOT recompile or dot-source C# source here.

# ---- Helper: canonical manifest hash ----
function Get-ManifestCanonicalHash {
    param([array]$Manifest)
    $fieldOrder = @('pid','imageLeaf','openErr','sourceComment','band','bandStartUtc','bandStartFileTime')
    $lines = @()
    foreach ($r in ($Manifest | Sort-Object -Property pid)) {
        $obj = [ordered]@{}
        foreach ($k in $fieldOrder) { $obj[$k] = $r.$k }
        $lines += (ConvertTo-Json -InputObject $obj -Compress)
    }
    $canonical = ($lines -join "`n") + "`n"
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($canonical)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $hash = [System.BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-','').ToLower()
    return $hash
}

# ---- Native runtime provider helpers (single transformation point for tests) ----
function Get-Win32LastError { return [System.Runtime.InteropServices.Marshal]::GetLastWin32Error() }
function Get-CurrentProcessHandle { return [System.Diagnostics.Process]::GetCurrentProcess().Handle }
function Get-CurrentIdentity { return [System.Security.Principal.WindowsIdentity]::GetCurrent() }
function Get-RuntimeQualificationInfo {
    $clrVersion = $null
    try { $clrVersion = [System.Environment]::Version } catch { $clrVersion = $null }
    return [ordered]@{
        PsMajor = [int]$PSVersionTable.PSVersion.Major
        PsMinor = [int]$PSVersionTable.PSVersion.Minor
        PsEdition = [string]$PSVersionTable.PSEdition
        Process64Bit = [bool][Environment]::Is64BitProcess
        Os64Bit = [bool][Environment]::Is64BitOperatingSystem
        ClrMajor = if ($null -ne $clrVersion) { [int]$clrVersion.Major } else { -1 }
        ClrMinor = if ($null -ne $clrVersion) { [int]$clrVersion.Minor } else { -1 }
        ClrBuild = if ($null -ne $clrVersion) { [int]$clrVersion.Build } else { -1 }
        RuntimeDirectory = [string][System.Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
    }
}

function Test-RuntimeQualification {
    try {
        $info = Get-RuntimeQualificationInfo
        if ($null -eq $info) { return [ordered]@{ Ok = $false; Reason = 'runtime_info_missing' } }
        if ([int]$info.PsMajor -ne 5 -or [int]$info.PsMinor -ne 1 -or [string]$info.PsEdition -cne 'Desktop') {
            return [ordered]@{ Ok = $false; Reason = 'not_powershell_5.1_desktop' }
        }
        if (-not [bool]$info.Process64Bit) { return [ordered]@{ Ok = $false; Reason = 'not_x64_process' } }
        if (-not [bool]$info.Os64Bit) { return [ordered]@{ Ok = $false; Reason = 'not_x64_os' } }
        if ([int]$info.ClrMajor -ne 4 -or [int]$info.ClrMinor -ne 0 -or [int]$info.ClrBuild -ne 30319) {
            return [ordered]@{ Ok = $false; Reason = 'unexpected_clr_runtime' }
        }
        $runtimeDir = [string]$info.RuntimeDirectory
        if ([string]::IsNullOrEmpty($runtimeDir) -or $runtimeDir -notmatch '(?i)\\Framework64\\v4\.0\.30319\\?$') {
            return [ordered]@{ Ok = $false; Reason = 'unexpected_clr_runtime' }
        }
        return [ordered]@{ Ok = $true; Reason = 'OK' }
    } catch {
        return [ordered]@{ Ok = $false; Reason = 'runtime_qualification_exception' }
    }
}

$ERROR_INSUFFICIENT_BUFFER = 122

function Get-SizedTokenBuffer {
    param([IntPtr]$TokenHandle, [int]$InfoClass, [string]$ReasonPrefix)
    $size = 0
    $firstOk = [P36Interop]::GetTokenInformation($TokenHandle, $InfoClass, [IntPtr]::Zero, 0, [ref]$size)
    $firstErr = Get-Win32LastError
    if ($firstOk -or $firstErr -ne $ERROR_INSUFFICIENT_BUFFER -or $size -le 0) {
        return [ordered]@{ Ok = $false; Buffer = [IntPtr]::Zero; Capacity = 0; Returned = 0; Reason = "${ReasonPrefix}_query_failed" }
    }
    $capacity = $size
    $buf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($capacity)
    $returned = 0
    $secondOk = [P36Interop]::GetTokenInformation($TokenHandle, $InfoClass, $buf, $capacity, [ref]$returned)
    if (-not $secondOk -or $returned -le 0 -or $returned -gt $capacity) {
        [System.Runtime.InteropServices.Marshal]::FreeHGlobal($buf)
        return [ordered]@{ Ok = $false; Buffer = [IntPtr]::Zero; Capacity = 0; Returned = 0; Reason = "${ReasonPrefix}_query_failed" }
    }
    return [ordered]@{ Ok = $true; Buffer = $buf; Capacity = $capacity; Returned = $returned; Reason = 'OK' }
}

function ConvertFrom-SingleSidBuffer {
    param([IntPtr]$Buffer, [int]$Returned)
    $headerSize = [IntPtr]::Size
    if ($Buffer -eq [IntPtr]::Zero) { return [ordered]@{ Ok = $false; Reason = 'invalid_buffer'; Sid = $null } }
    if ($headerSize -ne 4 -and $headerSize -ne 8) { return [ordered]@{ Ok = $false; Reason = 'unsupported_architecture'; Sid = $null } }
    if ($Returned -lt $headerSize) { return [ordered]@{ Ok = $false; Reason = 'truncated'; Sid = $null } }
    $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($Buffer, 0)
    $sidOffset = 0
    $sidSize = 0
    if (-not [P36Interop]::TryGetSidSizeInBuffer($Buffer, $Returned, $sidPtr, [ref]$sidOffset, [ref]$sidSize)) {
        return [ordered]@{ Ok = $false; Reason = 'invalid_sid_pointer'; Sid = $null }
    }
    if ($sidOffset -lt $headerSize) {
        return [ordered]@{ Ok = $false; Reason = 'sid_overlaps_header'; Sid = $null }
    }
    if (([long]$sidOffset + [long]$sidSize) -gt [long]$Returned) {
        return [ordered]@{ Ok = $false; Reason = 'invalid_sid_pointer'; Sid = $null }
    }
    $sidStr = [P36Interop]::SidToString($sidPtr)
    if ($null -eq $sidStr) { return [ordered]@{ Ok = $false; Reason = 'sid_conversion_failed'; Sid = $null } }
    return [ordered]@{ Ok = $true; Reason = 'OK'; Sid = $sidStr }
}

function ConvertFrom-SidArrayBuffer {
    param([IntPtr]$Buffer, [int]$Returned)
    $ptrSize = [IntPtr]::Size
    if ($ptrSize -ne 4 -and $ptrSize -ne 8) { return [ordered]@{ Ok = $false; Reason = 'unsupported_architecture'; Entries = @() } }
    if ($Buffer -eq [IntPtr]::Zero) { return [ordered]@{ Ok = $false; Reason = 'invalid_buffer'; Entries = @() } }
    if ($Returned -lt 4) { return [ordered]@{ Ok = $false; Reason = 'truncated_header'; Entries = @() } }
    $headerOffset = 0
    $stride = 0
    $entriesEndLong = [long]0
    if (-not [P36Interop]::TryComputeSidArrayLayout($ptrSize, 0, [ref]$headerOffset, [ref]$stride, [ref]$entriesEndLong)) {
        return [ordered]@{ Ok = $false; Reason = 'invalid_layout'; Entries = @() }
    }
    if ($Returned -lt $headerOffset) { return [ordered]@{ Ok = $false; Reason = 'truncated_header'; Entries = @() } }
    $count = [System.Runtime.InteropServices.Marshal]::ReadInt32($Buffer, 0)
    if ($count -lt 0 -or $count -gt 10000) { return [ordered]@{ Ok = $false; Reason = 'invalid_count'; Entries = @() } }
    if (-not [P36Interop]::TryComputeSidArrayLayout($ptrSize, $count, [ref]$headerOffset, [ref]$stride, [ref]$entriesEndLong)) {
        return [ordered]@{ Ok = $false; Reason = 'invalid_layout'; Entries = @() }
    }
    if ($entriesEndLong -gt [long]$Returned) { return [ordered]@{ Ok = $false; Reason = 'truncated_entries'; Entries = @() } }
    $entriesEnd = [int]$entriesEndLong
    $entries = [System.Collections.Generic.List[object]]::new()
    $sidRanges = [System.Collections.Generic.List[object]]::new()
    for ($i = 0; $i -lt $count; $i++) {
        $entryOffLong = [long]$headerOffset + ([long]$i * [long]$stride)
        if ($entryOffLong -lt [long]$headerOffset -or ($entryOffLong + [long]$stride) -gt [long]$entriesEnd) {
            return [ordered]@{ Ok = $false; Reason = 'entry_out_of_bounds'; Entries = @() }
        }
        $entryOff = [int]$entryOffLong
        if (($entryOff % $ptrSize) -ne 0) { return [ordered]@{ Ok = $false; Reason = 'invalid_entry_alignment'; Entries = @() } }
        if (($entryOff + $ptrSize + 4) -gt $entriesEnd) { return [ordered]@{ Ok = $false; Reason = 'truncated_entry'; Entries = @() } }
        $sidPtr = [System.Runtime.InteropServices.Marshal]::ReadIntPtr($Buffer, $entryOff)
        $attrs = [System.Runtime.InteropServices.Marshal]::ReadInt32($Buffer, $entryOff + $ptrSize)
        $sidOffset = 0
        $sidSize = 0
        if (-not [P36Interop]::TryGetSidSizeInBuffer($Buffer, $Returned, $sidPtr, [ref]$sidOffset, [ref]$sidSize)) {
            return [ordered]@{ Ok = $false; Reason = 'invalid_sid_pointer'; Entries = @() }
        }
        $sidEndLong = [long]$sidOffset + [long]$sidSize
        if ($sidOffset -lt $entriesEnd) {
            return [ordered]@{ Ok = $false; Reason = 'sid_overlaps_header_or_entries'; Entries = @() }
        }
        if ($sidEndLong -gt [long]$Returned) {
            return [ordered]@{ Ok = $false; Reason = 'invalid_sid_pointer'; Entries = @() }
        }
        foreach ($range in $sidRanges) {
            if ($sidOffset -eq [int]$range.Start) {
                return [ordered]@{ Ok = $false; Reason = 'sid_aliasing'; Entries = @() }
            }
            if (([long]$sidOffset -lt [long]$range.End) -and ([long]$range.Start -lt $sidEndLong)) {
                return [ordered]@{ Ok = $false; Reason = 'sid_overlap'; Entries = @() }
            }
        }
        [void]$sidRanges.Add([ordered]@{ Start = $sidOffset; End = $sidEndLong })
        $sidStr = [P36Interop]::SidToString($sidPtr)
        if ($null -eq $sidStr) { return [ordered]@{ Ok = $false; Reason = 'sid_conversion_failed'; Entries = @() } }
        [void]$entries.Add([ordered]@{ Sid = $sidStr; Attributes = $attrs })
    }
    return [ordered]@{ Ok = $true; Reason = 'OK'; Entries = @($entries.ToArray()) }
}

function ConvertFrom-PrivilegeBuffer {
    param([IntPtr]$Buffer, [int]$Returned)
    if ($Buffer -eq [IntPtr]::Zero) { return [ordered]@{ Ok = $false; Reason = 'invalid_buffer'; Entries = @() } }
    if ($Returned -lt 4) { return [ordered]@{ Ok = $false; Reason = 'truncated_header'; Entries = @() } }
    $count = [System.Runtime.InteropServices.Marshal]::ReadInt32($Buffer, 0)
    if ($count -lt 0 -or $count -gt 10000) { return [ordered]@{ Ok = $false; Reason = 'invalid_count'; Entries = @() } }
    $stride = 12
    $entriesEndLong = 4L + ([long]$count * [long]$stride)
    if ($entriesEndLong -gt [long]$Returned) { return [ordered]@{ Ok = $false; Reason = 'truncated_entries'; Entries = @() } }
    $entries = [System.Collections.Generic.List[object]]::new()
    for ($i = 0; $i -lt $count; $i++) {
        $offLong = 4L + ([long]$i * [long]$stride)
        if ($offLong -lt 4L -or ($offLong + [long]$stride) -gt $entriesEndLong) {
            return [ordered]@{ Ok = $false; Reason = 'entry_out_of_bounds'; Entries = @() }
        }
        $off = [int]$offLong
        if (($off % 4) -ne 0) { return [ordered]@{ Ok = $false; Reason = 'invalid_entry_alignment'; Entries = @() } }
        $lo = [System.Runtime.InteropServices.Marshal]::ReadInt32($Buffer, $off)
        $hi = [System.Runtime.InteropServices.Marshal]::ReadInt32($Buffer, $off + 4)
        $attrs = [System.Runtime.InteropServices.Marshal]::ReadInt32($Buffer, $off + 8)
        [void]$entries.Add([ordered]@{ LowPart = $lo; HighPart = $hi; Attributes = $attrs })
    }
    return [ordered]@{ Ok = $true; Reason = 'OK'; Entries = @($entries.ToArray()) }
}

# ---- Preflight ----
function Test-CallerPreflight {
    param($Config)
    $result = [ordered]@{ Ok = $true; Reason = 'OK' }
    if ($null -eq $Config) { $result.Ok = $false; $result.Reason = 'preflight_config_missing'; return $result }
    $expectedCallerIdentity = [string]$Config['expectedCallerIdentity']
    $expectedUserSid = [string]$Config['expectedUserSid']
    $expectedIntegritySid = 'S-1-16-12288'
    if ($Config.Contains('expectedIntegritySid')) { $expectedIntegritySid = [string]$Config['expectedIntegritySid'] }
    $expectedAdminGroupSids = @('S-1-5-32-544','S-1-5-114')
    if ($Config.Contains('expectedAdminGroupSids')) { $expectedAdminGroupSids = @($Config['expectedAdminGroupSids']) }
    $runtime = Test-RuntimeQualification
    if (-not $runtime.Ok) { $result.Ok = $false; $result.Reason = $runtime.Reason; return $result }
    $identity = Get-CurrentIdentity
    if ($identity.Name -cne $expectedCallerIdentity) { $result.Ok = $false; $result.Reason = 'unexpected_user'; return $result }
    if ($identity.User.Value -cne $expectedUserSid) { $result.Ok = $false; $result.Reason = 'unexpected_sid'; return $result }

    $tokHandle = [IntPtr]::Zero
    $opened = [P36Interop]::OpenProcessToken((Get-CurrentProcessHandle), 0x0008, [ref]$tokHandle)
    if (-not $opened -or $tokHandle -eq [IntPtr]::Zero) { $result.Ok = $false; $result.Reason = 'token_open_failed'; return $result }
    try {
        # Elevation type (18)
        $buf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal(4)
        try {
            $ret = 0
            $ok = [P36Interop]::GetTokenInformation($tokHandle, 18, $buf, 4, [ref]$ret)
            if (-not $ok) { $result.Ok = $false; $result.Reason = 'elevation_query_failed'; return $result }
            if ($ret -ne 4) { $result.Ok = $false; $result.Reason = 'elevation_length_invalid'; return $result }
            $elevType = [System.Runtime.InteropServices.Marshal]::ReadInt32($buf,0)
            if ($elevType -ne 2) { $result.Ok = $false; $result.Reason = "elevation_type_$elevType"; return $result }
        } finally { [System.Runtime.InteropServices.Marshal]::FreeHGlobal($buf) }

        # Integrity level (25)
        $q = Get-SizedTokenBuffer -TokenHandle $tokHandle -InfoClass 25 -ReasonPrefix 'integrity'
        if (-not $q.Ok) { $result.Ok = $false; $result.Reason = 'integrity_query_failed'; return $result }
        try {
            $parsed = ConvertFrom-SingleSidBuffer -Buffer $q.Buffer -Returned $q.Returned
            if (-not $parsed.Ok) {
                if ($parsed.Reason -eq 'truncated') { $reason = 'integrity_truncated' }
                elseif ($parsed.Reason -eq 'sid_conversion_failed') { $reason = 'integrity_sid_conversion_failed' }
                else { $reason = 'integrity_invalid_sid' }
                $result.Ok = $false; $result.Reason = $reason; return $result
            }
            $intSid = [string]$parsed.Sid
            if ($intSid -cne $expectedIntegritySid) { $result.Ok = $false; $result.Reason = 'integrity_mismatch'; return $result }
        } finally { [System.Runtime.InteropServices.Marshal]::FreeHGlobal($q.Buffer) }

        # SeDebugPrivilege present and enabled (class 3)
        $q = Get-SizedTokenBuffer -TokenHandle $tokHandle -InfoClass 3 -ReasonPrefix 'privilege'
        if (-not $q.Ok) { $result.Ok = $false; $result.Reason = 'privilege_query_failed'; return $result }
        try {
            $parsed = ConvertFrom-PrivilegeBuffer -Buffer $q.Buffer -Returned $q.Returned
            if (-not $parsed.Ok) { $result.Ok = $false; $result.Reason = "privilege_buffer_$($parsed.Reason)"; return $result }
            $luid = New-Object P36Interop+LUID
            if (-not [P36Interop]::LookupPrivilegeValueW($null,'SeDebugPrivilege',[ref]$luid)) { $result.Ok = $false; $result.Reason = 'lookup_privilege_failed'; return $result }
            $found = $false; $enabled = $false
            foreach ($p in $parsed.Entries) {
                if (([uint32]$p.LowPart) -eq ([uint32]$luid.LowPart) -and ([int]$p.HighPart) -eq ([int]$luid.HighPart)) {
                    $found = $true
                    if (($p.Attributes -band 0x00000002) -ne 0) { $enabled = $true }
                }
            }
            if (-not $found) { $result.Ok = $false; $result.Reason = 'se_debug_not_present'; return $result }
            if (-not $enabled) { $result.Ok = $false; $result.Reason = 'se_debug_not_enabled'; return $result }
        } finally { [System.Runtime.InteropServices.Marshal]::FreeHGlobal($q.Buffer) }

        # Admin group SIDs enabled (class 2)
        $q = Get-SizedTokenBuffer -TokenHandle $tokHandle -InfoClass 2 -ReasonPrefix 'group'
        if (-not $q.Ok) { $result.Ok = $false; $result.Reason = 'group_query_failed'; return $result }
        try {
            $parsed = ConvertFrom-SidArrayBuffer -Buffer $q.Buffer -Returned $q.Returned
            if (-not $parsed.Ok) { $result.Ok = $false; $result.Reason = "group_buffer_$($parsed.Reason)"; return $result }
            $enabledGroupSids = New-Object 'System.Collections.Generic.HashSet[string]'([System.StringComparer]::OrdinalIgnoreCase)
            foreach ($g in $parsed.Entries) {
                $enabled = (($g.Attributes -band 0x00000004) -ne 0)
                if ($enabled) { [void]$enabledGroupSids.Add([string]$g.Sid) }
            }
            foreach ($reqGroupSid in $expectedAdminGroupSids) {
                if (-not $enabledGroupSids.Contains([string]$reqGroupSid)) {
                    if ($reqGroupSid -ceq 'S-1-5-32-544') { $result.Ok = $false; $result.Reason = 'builtin_administrators_not_enabled'; return $result }
                    if ($reqGroupSid -ceq 'S-1-5-114') { $result.Ok = $false; $result.Reason = 'local_administrators_alias_not_enabled'; return $result }
                    $result.Ok = $false; $result.Reason = 'required_admin_group_not_enabled'; return $result
                }
            }
        } finally { [System.Runtime.InteropServices.Marshal]::FreeHGlobal($q.Buffer) }
    } finally {
        if (-not [P36Interop]::CloseHandle($tokHandle)) {
            $result.Ok = $false
            $result.Reason = 'preflight_token_close_failed'
        }
    }
    return $result
}

# ---- Strict protocol validation helpers ----
$MANIFEST_FIELDS = @('pid','imageLeaf','openErr','sourceComment','band','bandStartUtc','bandStartFileTime')

function Test-ManifestRecordShape {
    param($Record)
    if ($Record -isnot [System.Collections.Specialized.OrderedDictionary]) { return $false }
    $keys = @($Record.Keys)
    if ($keys.Count -ne $MANIFEST_FIELDS.Count) { return $false }
    foreach ($k in $keys) {
        if ($k -isnot [string]) { return $false }
        if ($MANIFEST_FIELDS -cnotcontains $k) { return $false }
    }
    foreach ($f in $MANIFEST_FIELDS) {
        if ($keys -cnotcontains $f) { return $false }
    }
    return $true
}

function Test-IsIntegerValue {
    param($Value)
    return ($Value -is [int] -or $Value -is [long])
}

function Test-IsInt32Value {
    param($Value)
    if ($Value -is [int]) { return $true }
    if ($Value -is [long]) { return ($Value -ge [int]::MinValue -and $Value -le [int]::MaxValue) }
    return $false
}

function Test-StrictObjectShape {
    param($Obj, [string[]]$Required, [string[]]$Optional = @())
    if ($Obj -isnot [System.Collections.Specialized.OrderedDictionary]) { return $false }
    $allowed = @($Required) + @($Optional)
    $keys = @($Obj.Keys)
    if ($keys.Count -ne $allowed.Count) { return $false }
    foreach ($k in $keys) {
        if ($k -isnot [string]) { return $false }
        if ($allowed -cnotcontains $k) { return $false }
    }
    foreach ($k in $Required) {
        if ($keys -cnotcontains $k) { return $false }
    }
    foreach ($k in $Optional) {
        if ($keys -ccontains $k) {
            # optional key present is allowed; shape count above already enforces exact total
        }
    }
    return $true
}

function Test-ParentBatchOutput {
    param(
        [int]$BatchNumber,
        [array]$ExpectedRecords,
        [string]$Stdout,
        [bool]$StderrFatal,
        [int]$ExitCode
    )
    $reasons = [System.Collections.Generic.List[string]]::new()
    $parsedObjects = [System.Collections.Generic.List[object]]::new()
    $recordObjs = [System.Collections.Generic.List[object]]::new()
    $preflightList = [System.Collections.Generic.List[object]]::new()
    $summaryList = [System.Collections.Generic.List[object]]::new()
    $completionList = [System.Collections.Generic.List[object]]::new()
    $recordPids = [System.Collections.Generic.List[int]]::new()
    $recordsNormalized = [System.Collections.Generic.List[object]]::new()

    $lines = @($Stdout -split "`r?`n")
    if ($lines.Count -gt 0 -and $lines[$lines.Count - 1] -eq '') {
        if ($lines.Count -eq 1) { $lines = @() } else { $lines = @($lines[0..($lines.Count - 2)]) }
    }
    foreach ($line in $lines) {
        if ($line.Trim() -eq '') {
            [void]$reasons.Add('blank_line_prohibited')
            continue
        }
        try {
            $obj = ConvertFrom-JsonStrict -Json $line.Trim()
            [void]$parsedObjects.Add($obj)
        } catch {
            [void]$reasons.Add('malformed_json')
        }
    }
    if ($StderrFatal) { [void]$reasons.Add('unexpected_stderr') }
    if ($ExitCode -ne 0) { [void]$reasons.Add("exit_code_$ExitCode") }

    foreach ($po in $parsedObjects) {
        if ($po -isnot [System.Collections.Specialized.OrderedDictionary]) {
            [void]$reasons.Add('message_not_object')
            continue
        }
        if (-not $po.Contains('type')) { [void]$reasons.Add('missing_type_field'); continue }
        if ($po['type'] -isnot [string]) { [void]$reasons.Add('wrong_type_field_type'); continue }
        $msgType = [string]$po['type']
        if ($msgType -ceq 'P36_CHILD_PREFLIGHT') { [void]$preflightList.Add($po) }
        elseif ($msgType -ceq 'P36_RECORD') { [void]$recordObjs.Add($po) }
        elseif ($msgType -ceq 'P36_SUMMARY') { [void]$summaryList.Add($po) }
        elseif ($msgType -ceq 'P36_COMPLETION') { [void]$completionList.Add($po) }
        else { [void]$reasons.Add("unknown_message_type_$msgType") }
    }
    $preflightObjs = @($preflightList.ToArray())
    $summaryObjs = @($summaryList.ToArray())
    $completionObjs = @($completionList.ToArray())

    if ($preflightObjs.Count -ne 1) { [void]$reasons.Add("preflight_cardinality_$($preflightObjs.Count)") }
    if ($summaryObjs.Count -ne 1) { [void]$reasons.Add("summary_cardinality_$($summaryObjs.Count)") }
    if ($completionObjs.Count -ne 1) { [void]$reasons.Add("completion_cardinality_$($completionObjs.Count)") }
    $expectedCount = @($ExpectedRecords).Count
    if ($recordObjs.Count -ne $expectedCount) { [void]$reasons.Add("record_count_$($recordObjs.Count)_vs_$expectedCount") }

    if ($preflightObjs.Count -eq 1) {
        $pf = $preflightObjs[0]
        if (-not (Test-StrictObjectShape -Obj $pf -Required @('type','batch','status','reason'))) {
            [void]$reasons.Add('preflight_schema_invalid')
        } else {
            if (-not (Test-IsIntegerValue $pf['batch'])) { [void]$reasons.Add('preflight_wrong_batch_type') }
            elseif ([long]$pf['batch'] -ne [long]$BatchNumber) { [void]$reasons.Add('preflight_wrong_batch') }
            if ($pf['status'] -isnot [string]) { [void]$reasons.Add('preflight_wrong_status_type') }
            elseif ($pf['status'] -cne 'OK') { [void]$reasons.Add('preflight_not_ok') }
            if ($pf['reason'] -isnot [string]) { [void]$reasons.Add('preflight_wrong_reason_type') }
            elseif ($pf['reason'] -cne 'OK') { [void]$reasons.Add('preflight_unexpected_reason') }
        }
    }

    $manifestByPid = @{}
    foreach ($m in @($ExpectedRecords)) { $manifestByPid[[int]$m.pid] = $m }
    $recordFields = @('type','batch','pid','status','image','protection','protectionOk','tokenUser','tokenGroups','tokenRestricted','restrictedMatches','codexMatches')
    foreach ($robj in $recordObjs) {
        if (-not ($robj.Contains('batch') -and $robj.Contains('pid') -and $robj.Contains('status'))) {
            [void]$reasons.Add('record_missing_base_field')
            continue
        }
        $rpid = $robj['pid']
        if (-not (Test-IsInt32Value $rpid)) { [void]$reasons.Add('record_pid_wrong_type_or_range'); continue }
        $rpidInt = [int]$rpid
        [void]$recordPids.Add($rpidInt)
        if (-not (Test-IsIntegerValue $robj['batch'])) { [void]$reasons.Add("record_wrong_batch_type_$rpidInt") }
        elseif ([long]$robj['batch'] -ne [long]$BatchNumber) { [void]$reasons.Add("wrong_batch_$rpidInt") }
        if ($robj['status'] -isnot [string]) { [void]$reasons.Add("record_status_wrong_type_$rpidInt"); continue }
        if ($robj['status'] -cne 'COMPLETE') {
            [void]$reasons.Add("non_complete_status_${rpidInt}_$($robj['status'])")
            continue
        }
        if (-not (Test-StrictObjectShape -Obj $robj -Required $recordFields)) {
            [void]$reasons.Add("record_schema_invalid_$rpidInt")
            continue
        }
        if (-not $manifestByPid.ContainsKey($rpidInt)) {
            [void]$reasons.Add("unexpected_pid_$rpidInt")
            continue
        }
        $manEntry = $manifestByPid[$rpidInt]
        if ($robj['image'] -isnot [string]) { [void]$reasons.Add("record_image_wrong_type_$rpidInt") }
        elseif ($robj['image'] -cne [string]$manEntry.imageLeaf) { [void]$reasons.Add("image_mismatch_$rpidInt") }
        if (-not (Test-IsIntegerValue $robj['protection'])) { [void]$reasons.Add("record_protection_wrong_type_$rpidInt") }
        if ($robj['protectionOk'] -isnot [bool]) { [void]$reasons.Add("record_protectionok_wrong_type_$rpidInt") }
        elseif ($robj['protectionOk'] -ne $true) { [void]$reasons.Add("protection_query_failed_$rpidInt") }
        if ($robj['tokenUser'] -isnot [string]) { [void]$reasons.Add("record_tokenuser_wrong_type_$rpidInt") }
        elseif ([string]::IsNullOrEmpty($robj['tokenUser'])) { [void]$reasons.Add("incomplete_token_$rpidInt") }
        if (-not (Test-IsIntegerValue $robj['tokenGroups']) -or [long]$robj['tokenGroups'] -lt 0) { [void]$reasons.Add("record_tokengroups_wrong_type_$rpidInt") }
        if (-not (Test-IsIntegerValue $robj['tokenRestricted']) -or [long]$robj['tokenRestricted'] -lt 0) { [void]$reasons.Add("record_tokenrestricted_wrong_type_$rpidInt") }
        if (-not (Test-IsIntegerValue $robj['restrictedMatches'])) { [void]$reasons.Add("restricted_matches_not_integer_$rpidInt") }
        elseif ([long]$robj['restrictedMatches'] -ne 0) { [void]$reasons.Add("nonzero_restricted_matches_$rpidInt") }
        if (-not (Test-IsIntegerValue $robj['codexMatches'])) { [void]$reasons.Add("codex_matches_not_integer_$rpidInt") }
        elseif ([long]$robj['codexMatches'] -ne 0) { [void]$reasons.Add("nonzero_codex_matches_$rpidInt") }
        [void]$recordsNormalized.Add($robj)
    }
    $expectedPids = @($ExpectedRecords | ForEach-Object { [int]$_.pid })
    $seenPids = @($recordPids.ToArray())
    if ($seenPids.Count -ne @($seenPids | Select-Object -Unique).Count) { [void]$reasons.Add('duplicate_pid_in_batch') }
    foreach ($ep in $expectedPids) { if ($seenPids -notcontains $ep) { [void]$reasons.Add("missing_pid_$ep") } }
    foreach ($sp in @($seenPids | Select-Object -Unique)) { if ($expectedPids -notcontains $sp) { [void]$reasons.Add("unexpected_pid_$sp") } }
    foreach ($ep in $expectedPids) {
        $matching = @($recordObjs | Where-Object {
            ($_ -is [System.Collections.Specialized.OrderedDictionary]) -and $_.Contains('pid') -and (Test-IsInt32Value $_['pid']) -and [int]$_['pid'] -eq $ep
        })
        if ($matching.Count -ne 1) { [void]$reasons.Add("record_cardinality_$ep") }
        elseif ($matching[0]['status'] -cne 'COMPLETE') { [void]$reasons.Add("non_complete_$ep") }
    }

    if ($summaryObjs.Count -eq 1) {
        $sm = $summaryObjs[0]
        if (-not (Test-StrictObjectShape -Obj $sm -Required @('type','batch','records','stopped','stopReason'))) {
            [void]$reasons.Add('summary_schema_invalid')
        } else {
            if (-not (Test-IsIntegerValue $sm['batch'])) { [void]$reasons.Add('summary_wrong_batch_type') }
            elseif ([long]$sm['batch'] -ne [long]$BatchNumber) { [void]$reasons.Add('summary_wrong_batch') }
            if (-not (Test-IsIntegerValue $sm['records'])) { [void]$reasons.Add('summary_wrong_records_type') }
            else {
                if ([long]$sm['records'] -lt 0) { [void]$reasons.Add('summary_negative_records') }
                if ([long]$sm['records'] -ne $recordObjs.Count) { [void]$reasons.Add('summary_count_mismatch') }
                if ([long]$sm['records'] -ne $expectedCount) { [void]$reasons.Add('summary_expected_count_mismatch') }
            }
            if ($sm['stopped'] -isnot [bool]) { [void]$reasons.Add('summary_wrong_stopped_type') }
            elseif ($sm['stopped'] -ne $false) { [void]$reasons.Add('stopped_true') }
            if ($sm['stopReason'] -isnot [string]) { [void]$reasons.Add('summary_wrong_stopreason_type') }
            elseif ($sm['stopped'] -is [bool] -and $sm['stopped'] -eq $false -and $sm['stopReason'] -cne 'NONE') { [void]$reasons.Add('summary_unexpected_stopreason') }
        }
    }

    if ($completionObjs.Count -eq 1) {
        $co = $completionObjs[0]
        if (-not (Test-StrictObjectShape -Obj $co -Required @('type','batch','status','records','stopped'))) {
            [void]$reasons.Add('completion_schema_invalid')
        } else {
            if (-not (Test-IsIntegerValue $co['batch'])) { [void]$reasons.Add('completion_wrong_batch_type') }
            elseif ([long]$co['batch'] -ne [long]$BatchNumber) { [void]$reasons.Add('completion_wrong_batch') }
            if ($co['status'] -isnot [string]) { [void]$reasons.Add('completion_wrong_status_type') }
            elseif ($co['status'] -cne 'OK') { [void]$reasons.Add('completion_not_ok') }
            if (-not (Test-IsIntegerValue $co['records'])) { [void]$reasons.Add('completion_wrong_records_type') }
            else {
                if ([long]$co['records'] -lt 0) { [void]$reasons.Add('completion_negative_records') }
                if ([long]$co['records'] -ne $recordObjs.Count) { [void]$reasons.Add('completion_count_mismatch') }
                if ([long]$co['records'] -ne $expectedCount) { [void]$reasons.Add('completion_expected_count_mismatch') }
            }
            if ($co['stopped'] -isnot [bool]) { [void]$reasons.Add('completion_wrong_stopped_type') }
            elseif ($co['stopped'] -ne $false) { [void]$reasons.Add('completion_stopped_true') }
        }
    }

    return [ordered]@{
        Valid = ($reasons.Count -eq 0)
        Reasons = @($reasons.ToArray())
        Records = @($recordsNormalized.ToArray())
    }
}

# ---- Strict stderr classification ----
function Test-BenignStderr {
    param([string]$Stderr)
    if ($null -eq $Stderr) { return $true }
    $normalized = $Stderr.Replace("`r`n", "`n")
    if ($normalized.Trim().Length -eq 0) { return $true }

    # Exact standalone benign progress line(s), no embedded or substring matching.
    $plainLines = @($normalized -split "`n")
    if ($plainLines.Count -gt 0 -and $plainLines[$plainLines.Count - 1] -eq '') {
        if ($plainLines.Count -eq 1) { $plainLines = @() } else { $plainLines = @($plainLines[0..($plainLines.Count - 2)]) }
    }
    $plainOk = ($plainLines.Count -gt 0)
    foreach ($line in $plainLines) {
        if ($line -cne 'Preparing modules for first use.') { $plainOk = $false; break }
    }
    if ($plainOk) { return $true }

    # Structured CLIXML: header line must be exact; body must be a complete,
    # DTD-free XML document containing only progress objects in the known schema.
    $header = '#< CLIXML'
    if (-not $normalized.StartsWith($header + "`n", [System.StringComparison]::Ordinal)) { return $false }
    $xmlText = $normalized.Substring($header.Length + 1)
    if ($xmlText.Trim().Length -eq 0) { return $false }
    $doc = $null
    try {
        $settings = New-Object System.Xml.XmlReaderSettings
        $settings.DtdProcessing = [System.Xml.DtdProcessing]::Prohibit
        $settings.XmlResolver = $null
        $settings.IgnoreWhitespace = $true
        $settings.IgnoreComments = $false
        $settings.IgnoreProcessingInstructions = $false
        $doc = New-Object System.Xml.XmlDocument
        $doc.XmlResolver = $null
        $sr = New-Object System.IO.StringReader($xmlText)
        $reader = [System.Xml.XmlReader]::Create($sr, $settings)
        try { $doc.Load($reader) } finally { $reader.Close(); $sr.Close() }
    } catch {
        return $false
    }
    $root = $doc.DocumentElement
    if ($null -eq $root) { return $false }
    $ns = 'http://schemas.microsoft.com/powershell/2004/04'
    if ($root.LocalName -cne 'Objs' -or $root.NamespaceURI -cne $ns) { return $false }
    foreach ($node in @($doc.ChildNodes)) {
        if ($node -eq $root) { continue }
        if ($node.NodeType -eq [System.Xml.XmlNodeType]::XmlDeclaration) { continue }
        if ($node.NodeType -eq [System.Xml.XmlNodeType]::Whitespace -or $node.NodeType -eq [System.Xml.XmlNodeType]::SignificantWhitespace) { continue }
        return $false
    }
    $namedVersion = $false
    foreach ($attr in @($root.Attributes)) {
        if ($null -eq $attr) { continue }
        if ($attr.LocalName -ceq 'Version' -and $attr.NamespaceURI -eq '') {
            if ($attr.Value -cne '1.1.0.1') { return $false }
            $namedVersion = $true
        } elseif ($attr.LocalName -ceq 'xmlns' -or $attr.Prefix -ceq 'xmlns') {
            if ($attr.Value -cne $ns) { return $false }
        } else {
            return $false
        }
    }
    if (-not $namedVersion) { return $false }

    $objNodes = @()
    foreach ($node in @($root.ChildNodes)) {
        if ($node.NodeType -eq [System.Xml.XmlNodeType]::Element) { $objNodes += $node }
        elseif ($node.NodeType -eq [System.Xml.XmlNodeType]::Whitespace -or $node.NodeType -eq [System.Xml.XmlNodeType]::SignificantWhitespace) { continue }
        else { return $false }
    }
    if ($objNodes.Count -eq 0) { return $false }
    $allowedTags = @('TN','T','MS','I64','PR','AV','AI','Nil','PI','PC','SR','SD','S')
    foreach ($obj in $objNodes) {
        if ($obj.LocalName -cne 'Obj' -or $obj.NamespaceURI -cne $ns) { return $false }
        $sVal = $null
        $sSeen = $false
        foreach ($attr in @($obj.Attributes)) {
            if ($null -eq $attr) { continue }
            if ($attr.LocalName -ceq 'S' -and $attr.NamespaceURI -eq '') { $sVal = $attr.Value; $sSeen = $true }
            elseif ($attr.LocalName -ceq 'RefId' -and $attr.NamespaceURI -eq '' -and $attr.Value -match '^[0-9]+$') { }
            else { return $false }
        }
        if (-not $sSeen -or $sVal -cne 'progress') { return $false }
        $directElementCount = 0
        foreach ($c in @($obj.ChildNodes)) {
            if ($c.NodeType -eq [System.Xml.XmlNodeType]::Element) { $directElementCount++ }
            elseif ($c.NodeType -eq [System.Xml.XmlNodeType]::Whitespace -or $c.NodeType -eq [System.Xml.XmlNodeType]::SignificantWhitespace) { continue }
            elseif ($c.NodeType -eq [System.Xml.XmlNodeType]::Text -or $c.NodeType -eq [System.Xml.XmlNodeType]::CDATA) {
                if ($c.Value.Trim().Length -gt 0) { return $false }
            } else { return $false }
        }
        if ($directElementCount -eq 0) { return $false }
        $stack = New-Object System.Collections.Generic.Stack[object]
        foreach ($c in @($obj.ChildNodes)) { if ($c.NodeType -eq [System.Xml.XmlNodeType]::Element) { $stack.Push($c) } }
        while ($stack.Count -gt 0) {
            $node = $stack.Pop()
            if ($node.NodeType -ne [System.Xml.XmlNodeType]::Element) { return $false }
            if ($node.NamespaceURI -cne $ns) { return $false }
            if ($allowedTags -cnotcontains $node.LocalName) { return $false }
            foreach ($attr in @($node.Attributes)) {
                if ($null -eq $attr) { continue }
                if (($attr.LocalName -ceq 'N' -or $attr.LocalName -ceq 'RefId') -and $attr.NamespaceURI -eq '' -and $attr.Value -match '^[0-9A-Za-z_.-]+$') { }
                else { return $false }
            }
            foreach ($c in @($node.ChildNodes)) {
                if ($c.NodeType -eq [System.Xml.XmlNodeType]::Element) { $stack.Push($c) }
                elseif ($c.NodeType -eq [System.Xml.XmlNodeType]::Text -or $c.NodeType -eq [System.Xml.XmlNodeType]::Whitespace -or $c.NodeType -eq [System.Xml.XmlNodeType]::SignificantWhitespace -or $c.NodeType -eq [System.Xml.XmlNodeType]::CDATA) { }
                else { return $false }
            }
        }
    }
    return $true
}

# ---- Bounded child-process helpers ----
function Complete-TaskWithTimeout {
    param($Task, [int]$TimeoutMs)
    if ($null -eq $Task) { return [ordered]@{ Ok = $false; Value = $null; Reason = 'task_missing'; Status = 'Missing' } }
    try {
        if (-not $Task.IsCompleted) {
            $finished = $Task.Wait($TimeoutMs)
            if (-not $finished) {
                return [ordered]@{ Ok = $false; Value = $null; Reason = 'timeout'; Status = [string]$Task.Status }
            }
        }
    } catch {
        # Wait throws for faulted/canceled tasks; inspect state without touching .Result.
    }
    $status = [string]$Task.Status
    if ($Task.IsCanceled) { return [ordered]@{ Ok = $false; Value = $null; Reason = 'canceled'; Status = $status } }
    if ($Task.IsFaulted) { return [ordered]@{ Ok = $false; Value = $null; Reason = 'faulted'; Status = $status } }
    if ($Task.Status -ne [System.Threading.Tasks.TaskStatus]::RanToCompletion) {
        return [ordered]@{ Ok = $false; Value = $null; Reason = 'not_completed'; Status = $status }
    }
    # Positive completion (RanToCompletion) is established before reading .Result.
    try {
        $value = $Task.Result
    } catch {
        return [ordered]@{ Ok = $false; Value = $null; Reason = 'result_access_failed'; Status = $status }
    }
    return [ordered]@{ Ok = $true; Value = $value; Reason = 'OK'; Status = $status }
}

function Complete-ProcessStreams {
    param($StdoutTask, $StderrTask, [int]$TimeoutMs)
    $outRes = Complete-TaskWithTimeout -Task $StdoutTask -TimeoutMs $TimeoutMs
    $errRes = Complete-TaskWithTimeout -Task $StderrTask -TimeoutMs $TimeoutMs
    $parts = [System.Collections.Generic.List[string]]::new()
    if (-not $outRes.Ok) { [void]$parts.Add("stdout_$($outRes.Reason)") }
    if (-not $errRes.Ok) { [void]$parts.Add("stderr_$($errRes.Reason)") }
    return [ordered]@{
        Ok = ($outRes.Ok -and $errRes.Ok)
        Stdout = if ($outRes.Ok) { [string]$outRes.Value } else { '' }
        Stderr = if ($errRes.Ok) { [string]$errRes.Value } else { '' }
        StdoutStatus = [string]$outRes.Status
        StderrStatus = [string]$errRes.Status
        Reason = if ($parts.Count -eq 0) { 'OK' } else { ($parts.ToArray() -join '+') }
    }
}

# ---- Bounded process-exit / termination helpers ----
# No .Result access occurs anywhere in this file without positive task completion.
# Termination targets only the direct child process; descendant processes are not
# terminated (Process.Kill() is not a tree-kill API in Windows PowerShell 5.1).
$CHILD_KILL_WAIT_TIMEOUT_MS = 5000
$CHILD_STREAM_DRAIN_TIMEOUT_MS = 2000
$CHILD_EXIT_VERIFY_TIMEOUT_MS = 2000

function Wait-BoundedProcessExit {
    param($Process, [int]$TimeoutMs)
    if ($null -eq $Process) { return $false }
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($sw.ElapsedMilliseconds -lt $TimeoutMs) {
        try { if ($Process.HasExited) { return $true } } catch { return $false }
        Start-Sleep -Milliseconds 50
    }
    try { return [bool]$Process.HasExited } catch { return $false }
}

function Stop-BoundedProcess {
    param($Process, [int]$TimeoutMs)
    $killRequested = $false
    $exited = $false
    $killError = ''
    if ($null -eq $Process) {
        return [ordered]@{ KillRequested = $false; Exited = $false; TerminationFailed = $true; KillError = 'process_missing' }
    }
    try {
        if ($Process.HasExited) {
            $exited = $true
        } else {
            try {
                $Process.Kill()
                $killRequested = $true
            } catch {
                $killRequested = $false
                $killError = 'kill_exception'
            }
            if ($killRequested) {
                try { $exited = [bool]$Process.WaitForExit($TimeoutMs) } catch { $exited = $false }
                if (-not $exited) {
                    try { $exited = [bool]$Process.HasExited } catch { $exited = $false }
                }
            } else {
                # Do not retry termination; observe whether the child exited independently.
                Start-Sleep -Milliseconds 200
                try { $exited = [bool]$Process.HasExited } catch { $exited = $false }
            }
        }
    } catch {
        $exited = $false
        if ($killError -eq '') { $killError = 'state_exception' }
    }
    return [ordered]@{
        KillRequested = $killRequested
        Exited = $exited
        TerminationFailed = (-not $exited)
        KillError = $killError
    }
}

# ---- Main parent flow ----
Write-Output 'P36_PARENT_PREFLIGHT|status=START'

# Configuration trust validation must complete before any native process or
# token operation. Get-PrivateConfig uses only the compiled-in trust anchor and
# the fixed local configuration path; no environment, CLI, or config key input.
$privateConfig = $null
try { $privateConfig = Get-PrivateConfig } catch {
    $privateConfig = $null
    if ([string]$script:P36_CONFIG_REASON -eq 'OK') { $script:P36_CONFIG_REASON = 'config_validation_exception' }
}
if ($null -eq $privateConfig) {
    Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=$($script:P36_CONFIG_REASON)"
    exit 1
}
if (-not $privateConfig.Contains('manifestCanonicalHash')) {
    Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=manifest_hash_missing'
    exit 1
}
$expectedManifestHash = [string]$privateConfig['manifestCanonicalHash']

try { $preflight = Test-CallerPreflight -Config $privateConfig } catch { $preflight = [ordered]@{ Ok = $false; Reason = 'preflight_exception' } }
if (-not $preflight.Ok) {
    Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=$($preflight.Reason)"
    exit 1
}
Write-Output 'P36_PARENT_PREFLIGHT|status=OK'

# Load manifest: must use -Raw for single JSON parse
$scriptDir = if ($PSScriptRoot) { $PSScriptRoot } elseif ($MyInvocation.MyCommand.Path) { Split-Path -Parent $MyInvocation.MyCommand.Path } else { (Get-Location).Path }
if ($PackageManifestJson) {
    $manifestRaw = $PackageManifestJson
} else {
    $manifestPath = Join-Path $scriptDir 'manifest.json'
    if (-not (Test-Path -LiteralPath $manifestPath)) {
        Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=manifest_missing'
        exit 1
    }
    $manifestRaw = [System.IO.File]::ReadAllText($manifestPath)
}
try {
    $manifest = ConvertFrom-JsonStrict -Json $manifestRaw
} catch {
    Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=manifest_json_invalid'
    exit 1
}
if ($manifest -isnot [array]) { $manifest = @($manifest) }

# Validate manifest
if ($manifest.Count -ne $EXPECTED_RECORD_COUNT) {
    Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=manifest_count_$($manifest.Count)"
    exit 1
}
$pids = New-Object 'System.Collections.Generic.List[int]'
$uniquePidSet = New-Object 'System.Collections.Generic.HashSet[int]'
foreach ($r in $manifest) {
    if (-not (Test-ManifestRecordShape -Record $r)) {
        Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=manifest_record_schema_invalid'
        exit 1
    }
    if (-not (Test-IsInt32Value $r['pid'])) {
        Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=manifest_pid_invalid'
        exit 1
    }
    $pidValue = [int]$r['pid']
    if ($pidValue -eq 0) {
        Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=pid_0_present'
        exit 1
    }
    if (-not $uniquePidSet.Add($pidValue)) {
        Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=duplicate_pid'
        exit 1
    }
    [void]$pids.Add($pidValue)
    if (-not (Test-IsIntegerValue $r['openErr']) -or [long]$r['openErr'] -ne 5) {
        Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=bad_openerr_$pidValue"
        exit 1
    }
    if ($r['imageLeaf'] -isnot [string] -or [string]::IsNullOrEmpty($r['imageLeaf'])) {
        Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=bad_imageleaf_$pidValue"
        exit 1
    }
    if ($r['sourceComment'] -isnot [string]) {
        Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=bad_sourcecomment_$pidValue"
        exit 1
    }
    if ($r['band'] -isnot [string] -or ($APPROVED_BANDS -cnotcontains [string]$r['band'])) {
        Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=bad_band_$pidValue"
        exit 1
    }
    if ($r['bandStartUtc'] -isnot [string]) {
        Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=bad_bandstartutc_$pidValue"
        exit 1
    }
    if (-not (Test-IsIntegerValue $r['bandStartFileTime'])) {
        Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=bad_bandstartfiletime_$pidValue"
        exit 1
    }
}
# Band counts (ordinal band matches)
foreach ($b in $APPROVED_BANDS) {
    $c = 0
    foreach ($r in $manifest) {
        if ([string]$r['band'] -ceq $b) { $c++ }
    }
    if ($c -ne $BAND_COUNTS[$b]) {
        Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=band_count_$b"
        exit 1
    }
}
# Exclusions
$excluded = @(4,1128,1312,1364,1388,4716,4900,5644,7996,8976,14752,14848)
foreach ($e in $excluded) {
    if ($uniquePidSet.Contains([int]$e)) { Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=excluded_pid_$e"; exit 1 }
}

# Canonical hash
$computedHash = Get-ManifestCanonicalHash -Manifest $manifest
if ($computedHash -cne $expectedManifestHash) {
    Write-Output "P36_PARENT_PREFLIGHT|status=FAIL|reason=manifest_hash_mismatch"
    exit 1
}

# Capability SID inventory
try {
    $capSids = Get-CapabilitySidInventory -Path $privateConfig['capabilityInventoryPath'] -ExpectedRawHash $privateConfig['expectedRawInventoryHash'] -ExpectedSortedHash $privateConfig['expectedSortedInventoryHash']
} catch { $capSids = $null }
if ($null -eq $capSids) {
    Write-Output 'P36_PARENT_PREFLIGHT|status=FAIL|reason=cap_sid_inventory_invalid'
    exit 1
}
$capSidJson = @($capSids) | ConvertTo-Json -Compress

# PowerShell executable path (resolve via $PSHOME, never /mnt/c)
$psExe = Join-Path $PSHOME 'powershell.exe'
if (-not (Test-Path -LiteralPath $psExe)) {
    # fallback to PATH
    $psExe = 'powershell.exe'
}

# ---- Launch child batches sequentially ----
$overallStatus = $true
$failedBatches = @()
$allBatchRecords = @()
$allExpectedPids = @($manifest | ForEach-Object { [int]$_['pid'] })

for ($batchNum = 1; $batchNum -le $EXPECTED_BATCH_COUNT; $batchNum++) {
    $bandKey = $APPROVED_BANDS[$batchNum - 1]
    $bandManifest = @($manifest | Where-Object { ([string]$_['band']) -ceq $bandKey })
    $batchExpectedCount = $bandManifest.Count
    $batchExpectedPids = @($bandManifest | ForEach-Object { [int]$_['pid'] })

    Write-Output "PARENT_BATCH_START|batch=$batchNum"

    # Build child invocation using the same launcher in child mode.
    if (-not $LauncherPath) { $LauncherPath = $PSCommandPath }
    if (-not $LauncherPath) { $LauncherPath = $MyInvocation.MyCommand.Path }
    if (-not (Test-Path -LiteralPath $LauncherPath)) {
        Write-Output "PARENT_BATCH_FAIL|batch=$batchNum|reason=launcher_missing"
        $overallStatus = $false
        $failedBatches += $batchNum
        break
    }

    $arguments = "-NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text -File `"$LauncherPath`" -Mode Child -BatchNumber $batchNum"

    # Measure actual command line length
    $cmdLine = '"' + $psExe + '" ' + $arguments
    if (($cmdLine.Length + 1) -gt $MAX_CMDLINE_CHARS) {
        Write-Output "PARENT_BATCH_FAIL|batch=$batchNum|reason=cmdline_too_long|chars=$($cmdLine.Length)"
        $overallStatus = $false
        $failedBatches += $batchNum
        break
    }

    Write-Output "PARENT_LAUNCHING|batch=$batchNum|cmdline_chars=$($cmdLine.Length)"

    # Launch process with in-memory stream capture (no files)
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $psExe
    $psi.Arguments = $arguments
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.RedirectStandardInput = $true
    $psi.CreateNoWindow = $true

    $proc = $null
    try {
        $proc = [System.Diagnostics.Process]::Start($psi)
    } catch {
        Write-Output "PARENT_BATCH_FAIL|batch=$batchNum|reason=launch_failed"
        $overallStatus = $false
        $failedBatches += $batchNum
        Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|reason=batch_launch_failed|batch=$batchNum"
        exit 1
    }
    if ($null -eq $proc) {
        Write-Output "PARENT_BATCH_FAIL|batch=$batchNum|reason=launch_failed"
        Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|reason=batch_launch_failed|batch=$batchNum"
        exit 1
    }
    try { $proc.StandardInput.Close() } catch { }
    $stdoutTask = $null
    $stderrTask = $null
    $streamStartError = ''
    try {
        $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
        $stderrTask = $proc.StandardError.ReadToEndAsync()
    } catch {
        $streamStartError = 'stream_reader_start_failed'
    }
    if ($streamStartError -ne '') {
        $stopStart = Stop-BoundedProcess -Process $proc -TimeoutMs $CHILD_KILL_WAIT_TIMEOUT_MS
        Write-Output "PARENT_BATCH_FAIL|batch=$batchNum|reason=stream_reader_start_failed|kill_requested=$($stopStart.KillRequested.ToString().ToLower())|child_exited=$($stopStart.Exited.ToString().ToLower())|termination_failed=$($stopStart.TerminationFailed.ToString().ToLower())"
        Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|reason=stream_reader_failure|batch=$batchNum"
        exit 1
    }

    $exited = Wait-BoundedProcessExit -Process $proc -TimeoutMs ($TIMEOUT_SECONDS * 1000)
    if (-not $exited) {
        # Bounded single-request termination of the direct child only.
        # Process.Kill() does not terminate descendants; no tree kill is attempted.
        $stop = Stop-BoundedProcess -Process $proc -TimeoutMs $CHILD_KILL_WAIT_TIMEOUT_MS
        $drain = Complete-ProcessStreams -StdoutTask $stdoutTask -StderrTask $stderrTask -TimeoutMs $CHILD_STREAM_DRAIN_TIMEOUT_MS
        $killRequested = $stop.KillRequested
        $exitedAfterKill = $stop.Exited
        Write-Output "PARENT_BATCH_TIMEOUT|batch=$batchNum|kill_requested=$($killRequested.ToString().ToLower())|child_exited=$($exitedAfterKill.ToString().ToLower())|pid=$($proc.Id)|termination_failed=$($stop.TerminationFailed.ToString().ToLower())|tree_termination=not_attempted|streams=$($drain.Reason)"
        $overallStatus = $false
        $failedBatches += $batchNum
        Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|reason=batch_timeout|batch=$batchNum"
        exit 1
    }

    $exitVerified = $false
    try { $exitVerified = $proc.WaitForExit($CHILD_EXIT_VERIFY_TIMEOUT_MS) } catch { $exitVerified = $false }
    $drain = Complete-ProcessStreams -StdoutTask $stdoutTask -StderrTask $stderrTask -TimeoutMs $CHILD_STREAM_DRAIN_TIMEOUT_MS
    $stdout = $drain.Stdout
    $stderr = $drain.Stderr
    if (-not $exitVerified) {
        Write-Output "PARENT_BATCH_FAIL|batch=$batchNum|reason=process_exit_race|exit_verified=false|streams=$($drain.Reason)"
        $overallStatus = $false
        $failedBatches += $batchNum
        Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|reason=process_exit_race|batch=$batchNum"
        exit 1
    }
    $exitCode = $proc.ExitCode
    if (-not $drain.Ok) {
        Write-Output "PARENT_BATCH_FAIL|batch=$batchNum|reason=stream_reader_failure|detail=$($drain.Reason)|stream_timeout_ms=$CHILD_STREAM_DRAIN_TIMEOUT_MS"
        $overallStatus = $false
        $failedBatches += $batchNum
        Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|reason=stream_reader_failure|batch=$batchNum"
        exit 1
    }

    # Stderr policy: strict structural classification of known benign progress output.
    $stderrFatal = -not (Test-BenignStderr -Stderr $stderr)

    # Parse and validate child output as strict JSON Lines
    $validation = Test-ParentBatchOutput -BatchNumber $batchNum -ExpectedRecords $bandManifest -Stdout $stdout -StderrFatal $stderrFatal -ExitCode $exitCode
    if (-not $validation.Valid) {
        Write-Output "PARENT_BATCH_VALIDATION_FAIL|batch=$batchNum|reasons=$($validation.Reasons -join ',')"
        $overallStatus = $false
        $failedBatches += $batchNum
        Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|reason=batch_validation_failed|batch=$batchNum"
        exit 1
    }

    # Accumulate records (as parsed dicts)
    $allBatchRecords += $validation.Records

    Write-Output "PARENT_BATCH_COMPLETE|batch=$batchNum|records=$($validation.Records.Count)|valid=True"
}

# ---- Final reconciliation across all six batches ----
$allPidsSeen = @($allBatchRecords | ForEach-Object { [int]$_['pid'] })
if ($allPidsSeen.Count -ne $EXPECTED_RECORD_COUNT) {
    Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|reason=total_count_$($allPidsSeen.Count)"
    exit 1
}
if (($allPidsSeen | Select-Object -Unique).Count -ne $EXPECTED_RECORD_COUNT) {
    Write-Output 'P36_PARENT_COMPLETION|status=INCOMPLETE|reason=duplicate_pid_across_batches'
    exit 1
}
foreach ($ep in $allExpectedPids) {
    if ($allPidsSeen -notcontains $ep) {
        Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|reason=missing_pid_$ep"
        exit 1
    }
}
foreach ($sp in $allPidsSeen) {
    if ($allExpectedPids -notcontains $sp) {
        Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|reason=unexpected_pid_$sp"
        exit 1
    }
}

if ($overallStatus) {
    Write-Output "P36_PARENT_COMPLETION|status=OK|total_records=$EXPECTED_RECORD_COUNT|batches=$EXPECTED_BATCH_COUNT"
    exit 0
} else {
    Write-Output "P36_PARENT_COMPLETION|status=INCOMPLETE|failed=$($failedBatches.Count)"
    exit 1
}
