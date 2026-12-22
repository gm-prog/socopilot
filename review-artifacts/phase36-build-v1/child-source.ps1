# child-source.ps1
# Phase 3.6 — Child inspection implementation
# Runs in Windows PowerShell 5.1, non-interactive, stdin closed.
# Inspects a single batch of fixed manifest PIDs.
# Read-only: no ACL, owner, group, or privilege changes.

param(
    [Parameter(Mandatory = $true)]
    [int]$BatchNumber,
    [string]$LauncherPath = '',
    [string]$PackageManifestJson = '',
    [string]$PackageSharedParserSource = ''
)

$ErrorActionPreference = 'Stop'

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

function Get-InspectionMatchCounts {
    param([string]$TokenUserSid, [array]$GroupEntries, [array]$RestrictedEntries, [string[]]$CapSids, [string[]]$CodexSids)
    $restrictedMatchCount = 0
    foreach ($re in $RestrictedEntries) {
        if ($CapSids -ccontains $re.Sid) { $restrictedMatchCount++ }
    }
    $codexMatchCount = 0
    if ($CodexSids -ccontains $TokenUserSid) { $codexMatchCount++ }
    foreach ($ge in $GroupEntries) {
        if ($CodexSids -ccontains $ge.Sid) { $codexMatchCount++ }
    }
    return [ordered]@{ RestrictedMatches = $restrictedMatchCount; CodexMatches = $codexMatchCount }
}

function Invoke-TargetProcessInspection {
    param([int]$BatchNumber, $Entry, [string[]]$CapSids, [string[]]$CodexSids)

    $targetPid = [int]$Entry.pid
    $expectedImage = [string]$Entry.imageLeaf
    $bandStartFileTime = [long]$Entry.bandStartFileTime
    $outcome = [ordered]@{ Ok = $false; StopReason = 'UNKNOWN'; Record = $null }
    $hProcess = [IntPtr]::Zero

    try {
        do {
            $hProcess = [P36Interop]::OpenProcess(0x1000, $false, $targetPid)
            if ($hProcess -eq [IntPtr]::Zero) {
                $err = Get-Win32LastError
                $outcome.StopReason = 'PROCESS_OPEN_FAILED'
                $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'PROCESS_OPEN_FAILED'; error = $err }
                break
            }

            $actualPid = [P36Interop]::GetProcessId($hProcess)
            if ($actualPid -ne $targetPid) {
                $outcome.StopReason = 'PID_MISMATCH'
                $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'PID_MISMATCH'; actual = $actualPid }
                break
            }

            $creationTime = [long]0; $exitTime = [long]0; $kernelTime = [long]0; $userTime = [long]0
            $timesOk = [P36Interop]::GetProcessTimes($hProcess, [ref]$creationTime, [ref]$exitTime, [ref]$kernelTime, [ref]$userTime)
            if (-not $timesOk) {
                $err = Get-Win32LastError
                $outcome.StopReason = 'PROCESS_TIMES_FAILED'
                $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'PROCESS_TIMES_FAILED'; error = $err }
                break
            }
            if ($creationTime -gt $bandStartFileTime) {
                $outcome.StopReason = 'CREATION_TIME_AFTER_BAND_START'
                $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'CREATION_TIME_AFTER_BAND_START'; creation = $creationTime; bandStart = $bandStartFileTime; error = 0 }
                break
            }

            $sb = New-Object System.Text.StringBuilder(1024)
            $size = 1024
            $imageOk = [P36Interop]::QueryFullProcessImageNameW($hProcess, 0, $sb, [ref]$size)
            if (-not $imageOk) {
                $err = Get-Win32LastError
                $outcome.StopReason = 'IMAGE_QUERY_FAILED'
                $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'IMAGE_QUERY_FAILED'; error = $err }
                break
            }
            $fullPath = $sb.ToString()
            $imageLeaf = if ([string]::IsNullOrEmpty($fullPath)) { '' } else { [System.IO.Path]::GetFileName($fullPath) }
            if ($imageLeaf -cne $expectedImage) {
                $outcome.StopReason = 'IMAGE_MISMATCH'
                $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'IMAGE_MISMATCH'; expected = $expectedImage; actual = $imageLeaf; error = 0 }
                break
            }

            $protBuf = [System.Runtime.InteropServices.Marshal]::AllocHGlobal(4)
            $protValue = 0; $protOk = $false; $protErr = 0
            try {
                $protOk = [P36Interop]::GetProcessInformation($hProcess, 7, $protBuf, 4)
                if ($protOk) { $protValue = [System.Runtime.InteropServices.Marshal]::ReadInt32($protBuf, 0) }
                else { $protErr = Get-Win32LastError }
            } finally {
                [System.Runtime.InteropServices.Marshal]::FreeHGlobal($protBuf)
            }
            if (-not $protOk) {
                $outcome.StopReason = 'PROTECTION_QUERY_FAILED'
                $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'PROTECTION_QUERY_FAILED'; error = $protErr; protectionOk = $false }
                break
            }

            $hToken = [IntPtr]::Zero
            $tokenOpened = [P36Interop]::OpenProcessToken($hProcess, 0x0008, [ref]$hToken)
            if (-not $tokenOpened -or $hToken -eq [IntPtr]::Zero) {
                $err = Get-Win32LastError
                $outcome.StopReason = 'TOKEN_OPEN_FAILED'
                $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'TOKEN_OPEN_FAILED'; error = $err; image = $imageLeaf; protection = $protValue; protectionOk = $true }
                break
            }

            $tokenClosed = $true
            try {
                do {
                    $q = Get-SizedTokenBuffer -TokenHandle $hToken -InfoClass 1 -ReasonPrefix 'token_user'
                    if (-not $q.Ok) {
                        $outcome.StopReason = 'TOKEN_USER_QUERY_FAILED'
                        $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'TOKEN_USER_QUERY_FAILED'; error = 0; detail = $q.Reason }
                        break
                    }
                    $tokenUserSid = $null
                    try {
                        $parsed = ConvertFrom-SingleSidBuffer -Buffer $q.Buffer -Returned $q.Returned
                        if (-not $parsed.Ok) {
                            $outcome.StopReason = 'TOKEN_DATA_MALFORMED'
                            $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'TOKEN_DATA_MALFORMED'; error = 0; detail = "token_user_$($parsed.Reason)" }
                            break
                        }
                        $tokenUserSid = $parsed.Sid
                    } finally {
                        [System.Runtime.InteropServices.Marshal]::FreeHGlobal($q.Buffer)
                    }
                    if (-not $outcome.Ok -and $outcome.StopReason -eq 'TOKEN_DATA_MALFORMED') { break }

                    $q = Get-SizedTokenBuffer -TokenHandle $hToken -InfoClass 2 -ReasonPrefix 'token_groups'
                    if (-not $q.Ok) {
                        $outcome.StopReason = 'TOKEN_GROUPS_QUERY_FAILED'
                        $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'TOKEN_GROUPS_QUERY_FAILED'; error = 0; detail = $q.Reason }
                        break
                    }
                    $groupEntries = @()
                    try {
                        $parsed = ConvertFrom-SidArrayBuffer -Buffer $q.Buffer -Returned $q.Returned
                        if (-not $parsed.Ok) {
                            $outcome.StopReason = 'TOKEN_DATA_MALFORMED'
                            $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'TOKEN_DATA_MALFORMED'; error = 0; detail = "token_groups_$($parsed.Reason)" }
                            break
                        }
                        $groupEntries = @($parsed.Entries)
                    } finally {
                        [System.Runtime.InteropServices.Marshal]::FreeHGlobal($q.Buffer)
                    }
                    if (-not $outcome.Ok -and $outcome.StopReason -eq 'TOKEN_DATA_MALFORMED') { break }

                    $q = Get-SizedTokenBuffer -TokenHandle $hToken -InfoClass 11 -ReasonPrefix 'token_restricted_sids'
                    if (-not $q.Ok) {
                        $outcome.StopReason = 'TOKEN_RESTRICTED_SIDS_QUERY_FAILED'
                        $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'TOKEN_RESTRICTED_SIDS_QUERY_FAILED'; error = 0; detail = $q.Reason }
                        break
                    }
                    $restrictedEntries = @()
                    try {
                        $parsed = ConvertFrom-SidArrayBuffer -Buffer $q.Buffer -Returned $q.Returned
                        if (-not $parsed.Ok) {
                            $outcome.StopReason = 'TOKEN_DATA_MALFORMED'
                            $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'TOKEN_DATA_MALFORMED'; error = 0; detail = "token_restricted_$($parsed.Reason)" }
                            break
                        }
                        $restrictedEntries = @($parsed.Entries)
                    } finally {
                        [System.Runtime.InteropServices.Marshal]::FreeHGlobal($q.Buffer)
                    }
                    if (-not $outcome.Ok -and $outcome.StopReason -eq 'TOKEN_DATA_MALFORMED') { break }

                    try {
                        $matchCounts = Get-InspectionMatchCounts -TokenUserSid $tokenUserSid -GroupEntries $groupEntries -RestrictedEntries $restrictedEntries -CapSids $CapSids -CodexSids $CodexSids
                        $restrictedMatchCount = [int]$matchCounts.RestrictedMatches
                        $codexMatchCount = [int]$matchCounts.CodexMatches
                    } catch {
                        $outcome.StopReason = 'MATCH_CALCULATION_FAILED'
                        $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'MATCH_CALCULATION_FAILED'; error = 0; detail = 'match_calculation_exception' }
                        break
                    }

                    if ($restrictedMatchCount -gt 0 -or $codexMatchCount -gt 0) {
                        $outcome.StopReason = 'SID_MATCH_DETECTED'
                        $outcome.Record = [ordered]@{
                            type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'SID_MATCH_DETECTED'
                            image = $imageLeaf; protection = $protValue; protectionOk = $true
                            tokenUser = $tokenUserSid; tokenGroups = $groupEntries.Count; tokenRestricted = $restrictedEntries.Count
                            restrictedMatches = $restrictedMatchCount; codexMatches = $codexMatchCount
                        }
                        break
                    }

                    $outcome.Ok = $true
                    $outcome.StopReason = 'NONE'
                    $outcome.Record = [ordered]@{
                        type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'COMPLETE'
                        image = $imageLeaf; protection = $protValue; protectionOk = $true
                        tokenUser = $tokenUserSid; tokenGroups = $groupEntries.Count; tokenRestricted = $restrictedEntries.Count
                        restrictedMatches = $restrictedMatchCount; codexMatches = $codexMatchCount
                    }
                } while ($false)
            } finally {
                $tokenClosed = [P36Interop]::CloseHandle($hToken)
            }
            if (-not $tokenClosed -and $outcome.Ok) {
                $outcome.Ok = $false
                $outcome.StopReason = 'TOKEN_HANDLE_CLOSE_FAILED'
                $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'TOKEN_HANDLE_CLOSE_FAILED'; error = 0 }
            }
        } while ($false)
    } finally {
        if ($hProcess -ne [IntPtr]::Zero) {
            $procClosed = [P36Interop]::CloseHandle($hProcess)
            if (-not $procClosed -and $outcome.Ok) {
                $outcome.Ok = $false
                $outcome.StopReason = 'PROCESS_HANDLE_CLOSE_FAILED'
                $outcome.Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = $targetPid; status = 'PROCESS_HANDLE_CLOSE_FAILED'; error = 0 }
            }
        }
    }
    return $outcome
}

# ---- Load shared capability parser (authenticated package component) ----
if (-not $PackageSharedParserSource) {
    $preflightObj = [ordered]@{ type = "P36_CHILD_PREFLIGHT"; batch = $BatchNumber; status = "FAIL"; reason = "shared_parser_missing" }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}
try {
    . ([scriptblock]::Create($PackageSharedParserSource))
} catch {
    $preflightObj = [ordered]@{ type = "P36_CHILD_PREFLIGHT"; batch = $BatchNumber; status = "FAIL"; reason = "shared_parser_load_failed" }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}
if (-not (Get-Command -Name 'Get-CapabilitySidInventory' -CommandType Function -ErrorAction SilentlyContinue)) {
    $preflightObj = [ordered]@{ type = "P36_CHILD_PREFLIGHT"; batch = $BatchNumber; status = "FAIL"; reason = "shared_parser_missing" }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}

# Interop type P36Interop is already loaded by the launcher process.
# Do NOT recompile or call Add-Type here.

# ---- Independent configuration trust validation ----
# Must complete before any native process or token operation. Both Parent and
# Child load and validate the fixed local configuration independently.
$privateConfig = $null
try { $privateConfig = Get-PrivateConfig } catch {
    $privateConfig = $null
    if ([string]$script:P36_CONFIG_REASON -eq 'OK') { $script:P36_CONFIG_REASON = 'config_validation_exception' }
}
if ($null -eq $privateConfig) {
    $preflightObj = [ordered]@{ type = "P36_CHILD_PREFLIGHT"; batch = $BatchNumber; status = "FAIL"; reason = [string]$script:P36_CONFIG_REASON }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}

$PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
$TOKEN_QUERY = 0x0008

# ---- Load manifest from authenticated package ----
if (-not $PackageManifestJson) {
    $preflightObj = [ordered]@{ type = "P36_CHILD_PREFLIGHT"; batch = $BatchNumber; status = "FAIL"; reason = "manifest_missing" }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}
try {
    $manifest = ConvertFrom-JsonStrict -Json $PackageManifestJson
} catch {
    $preflightObj = [ordered]@{ type = "P36_CHILD_PREFLIGHT"; batch = $BatchNumber; status = "FAIL"; reason = "manifest_json_invalid" }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}
if ($manifest -isnot [array]) { $manifest = @($manifest) }

# ---- Capability SID inventory (independent verification) ----
try {
    $capSidResult = Get-CapabilitySidInventory -Path $privateConfig['capabilityInventoryPath'] -ExpectedRawHash $privateConfig['expectedRawInventoryHash'] -ExpectedSortedHash $privateConfig['expectedSortedInventoryHash']
} catch { $capSidResult = $null }
if ($null -eq $capSidResult) {
    $preflightObj = [ordered]@{ type = "P36_CHILD_PREFLIGHT"; batch = $BatchNumber; status = "FAIL"; reason = "cap_sid_inventory_invalid" }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}
$capSids = @($capSidResult)

# ---- Caller preflight ----
try { $preflight = Test-CallerPreflight -Config $privateConfig } catch { $preflight = [ordered]@{ Ok = $false; Reason = 'preflight_exception' } }
$preflightStatus = if ($preflight.Ok) { "OK" } else { "FAIL" }
$preflightObj = [ordered]@{
    type = "P36_CHILD_PREFLIGHT"
    batch = $BatchNumber
    status = $preflightStatus
    reason = $preflight.Reason
}
Write-Output ($preflightObj | ConvertTo-Json -Compress)
if (-not $preflight.Ok) { exit 1 }

# ---- Batch isolation ----
$bandByBatch = @{
    1 = '0–4999'
    2 = '5000–9999'
    3 = '10000–14999'
    4 = '15000–19999'
    5 = '20000–24999'
    6 = '25000–29999'
}
if (-not ($bandByBatch.ContainsKey($BatchNumber))) {
    $preflightObj = [ordered]@{ type = "P36_CHILD_PREFLIGHT"; batch = $BatchNumber; status = "FAIL"; reason = "invalid_batch_number" }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}
$allowedBand = $bandByBatch[$BatchNumber]
if ($null -eq $allowedBand) {
    $preflightObj = [ordered]@{ type = "P36_CHILD_PREFLIGHT"; batch = $BatchNumber; status = "FAIL"; reason = "invalid_batch_number" }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}
$batchManifestList = New-Object 'System.Collections.Generic.List[object]'
foreach ($mr in $manifest) {
    if ($mr -isnot [System.Collections.Specialized.OrderedDictionary]) { continue }
    if (-not $mr.Contains('band')) { continue }
    $mb = $mr['band']
    if ($mb -is [string] -and $mb -ceq $allowedBand) { [void]$batchManifestList.Add($mr) }
}
$batchManifest = @($batchManifestList.ToArray())
if ($batchManifest.Count -eq 0) {
    $preflightObj = [ordered]@{ type = "P36_CHILD_PREFLIGHT"; batch = $BatchNumber; status = "FAIL"; reason = "empty_batch" }
    Write-Output ($preflightObj | ConvertTo-Json -Compress)
    exit 1
}

$codexSids = @($privateConfig['expectedCapabilitySids'])

$recordCount = 0
$stopped = $false
$stopReason = "NONE"

foreach ($entry in $batchManifest) {
    if ($stopped) { break }
    $result = Invoke-TargetProcessInspection -BatchNumber $BatchNumber -Entry $entry -CapSids $capSids -CodexSids $codexSids
    if ($null -eq $result -or $null -eq $result.Record) {
        $result = [ordered]@{ Ok = $false; StopReason = 'INSPECTION_EXCEPTION'; Record = [ordered]@{ type = 'P36_RECORD'; batch = $BatchNumber; pid = [int]$entry['pid']; status = 'INSPECTION_EXCEPTION'; error = 0 } }
    }
    Write-Output ($result.Record | ConvertTo-Json -Compress)
    $recordCount++
    if (-not $result.Ok) {
        $stopped = $true
        $stopReason = $result.StopReason
    }
}

$summaryObj = [ordered]@{
    type = "P36_SUMMARY"
    batch = $BatchNumber
    records = $recordCount
    stopped = $stopped
    stopReason = $stopReason
}
Write-Output ($summaryObj | ConvertTo-Json -Compress)

$completionStatus = if ($stopped) { "FAIL" } else { "OK" }
$completionObj = [ordered]@{
    type = "P36_COMPLETION"
    batch = $BatchNumber
    status = $completionStatus
    records = $recordCount
    stopped = $stopped
}
Write-Output ($completionObj | ConvertTo-Json -Compress)

if ($stopped) { exit 1 } else { exit 0 }
