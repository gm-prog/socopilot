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
        $obj[$key] = $val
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
        return $arr.ToArray()
    }
    while ($true) {
        $val = JsonStrict-ParseValue
        $arr.Add($val) | Out-Null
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
    return $arr.ToArray()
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