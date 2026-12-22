# json-strict-parser.ps1
# Single canonical strict JSON validator for Windows PowerShell 5.1 / .NET Framework.
# Validation only: validates the full JSON grammar and detects duplicate members.
# It does not build a PowerShell object model. Callers may use ConvertFrom-Json
# only after validation succeeds.
#
# Result contract: Get-P36StrictJsonValidation -Json <string>
#   Status   : valid | duplicate_key | malformed_json
#   Reason   : stable, non-sensitive reason code
#   RootKind : object | array | scalar | none
#
# Nesting limit: 64 levels. Exceeding it returns malformed_json.

$script:JsonStrictText = ''
$script:JsonStrictPos = 0
$script:JsonStrictLen = 0
$script:JsonStrictFailure = 'valid'
$script:JsonStrictReason = 'OK'
$script:JsonStrictRootKind = 'none'
$script:JsonStrictMaxDepth = 64
$script:JsonStrictDepth = 0

function JsonStrict-Fail {
    param(
        [Parameter(Mandatory = $true)][string]$Status,
        [Parameter(Mandatory = $true)][string]$Reason
    )
    $script:JsonStrictFailure = $Status
    $script:JsonStrictReason = $Reason
    throw 'P36_STRICT_JSON_FAILURE'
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
    if ($script:JsonStrictPos -ge $script:JsonStrictLen -or $script:JsonStrictText[$script:JsonStrictPos] -ne '"') {
        JsonStrict-Fail -Status 'malformed_json' -Reason 'expected_string'
    }
    $script:JsonStrictPos++
    while ($script:JsonStrictPos -lt $script:JsonStrictLen) {
        $ch = $script:JsonStrictText[$script:JsonStrictPos]
        if ($ch -eq '"') {
            $script:JsonStrictPos++
            return
        }
        if ($ch -eq '\\') {
            $script:JsonStrictPos++
            if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'truncated_escape' }
            $esc = $script:JsonStrictText[$script:JsonStrictPos]
            if ($esc -ceq '"') { $script:JsonStrictPos++; continue }
            if ($esc -ceq '\\') { $script:JsonStrictPos++; continue }
            if ($esc -ceq '/') { $script:JsonStrictPos++; continue }
            if ($esc -ceq 'b') { $script:JsonStrictPos++; continue }
            if ($esc -ceq 'f') { $script:JsonStrictPos++; continue }
            if ($esc -ceq 'n') { $script:JsonStrictPos++; continue }
            if ($esc -ceq 'r') { $script:JsonStrictPos++; continue }
            if ($esc -ceq 't') { $script:JsonStrictPos++; continue }
            if ($esc -ceq 'u') {
                $script:JsonStrictPos++
                if ($script:JsonStrictPos + 4 -gt $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'truncated_unicode_escape' }
                $hex = $script:JsonStrictText.Substring($script:JsonStrictPos, 4)
                if ($hex -cnotmatch '^[0-9a-fA-F]{4}$') { JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_unicode_escape' }
                $code = [Convert]::ToInt32($hex, 16)
                if ($code -ge 0xD800 -and $code -le 0xDBFF) {
                    if ($script:JsonStrictPos + 10 -gt $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_high_surrogate' }
                    if ($script:JsonStrictText[$script:JsonStrictPos + 4] -cne '\\' -or $script:JsonStrictText[$script:JsonStrictPos + 5] -cne 'u') {
                        JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_high_surrogate'
                    }
                    $hexLow = $script:JsonStrictText.Substring($script:JsonStrictPos + 6, 4)
                    if ($hexLow -cnotmatch '^[0-9a-fA-F]{4}$') { JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_surrogate_unicode_escape' }
                    $codeLow = [Convert]::ToInt32($hexLow, 16)
                    if ($codeLow -lt 0xDC00 -or $codeLow -gt 0xDFFF) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_high_surrogate' }
                    $script:JsonStrictPos += 10
                    continue
                }
                if ($code -ge 0xDC00 -and $code -le 0xDFFF) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_low_surrogate' }
                $script:JsonStrictPos += 4
                continue
            }
            JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_escape'
        }
        if ([int][char]$ch -lt 0x20) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unescaped_control_character' }
        $codeUnit = [int][char]$ch
        if ($codeUnit -ge 0xD800 -and $codeUnit -le 0xDBFF) {
            if ($script:JsonStrictPos + 1 -ge $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_high_surrogate' }
            $nextUnit = [int][char]$script:JsonStrictText[$script:JsonStrictPos + 1]
            if ($nextUnit -lt 0xDC00 -or $nextUnit -gt 0xDFFF) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_high_surrogate' }
            $script:JsonStrictPos += 2
            continue
        }
        if ($codeUnit -ge 0xDC00 -and $codeUnit -le 0xDFFF) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_low_surrogate' }
        $script:JsonStrictPos++
    }
    JsonStrict-Fail -Status 'malformed_json' -Reason 'unterminated_string'
}

function JsonStrict-ParseNumber {
    $start = $script:JsonStrictPos
    if ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -eq '-') {
        $script:JsonStrictPos++
    }
    if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'truncated_number' }
    $firstDigit = $script:JsonStrictText[$script:JsonStrictPos]
    if ($firstDigit -eq '0') {
        $script:JsonStrictPos++
        if ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -match '[0-9]') {
            JsonStrict-Fail -Status 'malformed_json' -Reason 'leading_zero'
        }
    } elseif ($firstDigit -match '[1-9]') {
        $script:JsonStrictPos++
        while ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -match '[0-9]') {
            $script:JsonStrictPos++
        }
    } else {
        JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_number'
    }
    $isFloat = $false
    if ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -eq '.') {
        $isFloat = $true
        $script:JsonStrictPos++
        if ($script:JsonStrictPos -ge $script:JsonStrictLen -or $script:JsonStrictText[$script:JsonStrictPos] -notmatch '[0-9]') {
            JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_fraction'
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
            JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_exponent'
        }
        while ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -match '[0-9]') {
            $script:JsonStrictPos++
        }
    }
    $numStr = $script:JsonStrictText.Substring($start, $script:JsonStrictPos - $start)
    if ($isFloat) {
        $val = 0.0
        if (-not [double]::TryParse($numStr, [System.Globalization.NumberStyles]::Float, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$val)) {
            JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_number_value'
        }
    } else {
        $val = 0
        if (-not [long]::TryParse($numStr, [System.Globalization.NumberStyles]::Integer, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$val)) {
            JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_number_value'
        }
    }
}

function JsonStrict-ParseValue {
    JsonStrict-SkipWs
    if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unexpected_end_of_input' }
    $ch = $script:JsonStrictText[$script:JsonStrictPos]
    if ($ch -eq '{') {
        $script:JsonStrictDepth++
        if ($script:JsonStrictDepth -gt $script:JsonStrictMaxDepth) { JsonStrict-Fail -Status 'malformed_json' -Reason 'nesting_limit_exceeded' }
        # parse object inline
        $script:JsonStrictPos++
        JsonStrict-SkipWs
        $seenKeys = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
        if ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -eq '}') {
            $script:JsonStrictPos++
        } else {
            while ($true) {
                JsonStrict-SkipWs
                if ($script:JsonStrictPos -ge $script:JsonStrictLen -or $script:JsonStrictText[$script:JsonStrictPos] -ne '"') {
                    JsonStrict-Fail -Status 'malformed_json' -Reason 'expected_property_name'
                }
                # capture string start to validate string and get key
                $key = JsonStrict-DecodeString
                if (-not $seenKeys.Add($key)) {
                    JsonStrict-Fail -Status 'duplicate_key' -Reason 'duplicate_property_name'
                }
                JsonStrict-SkipWs
                if ($script:JsonStrictPos -ge $script:JsonStrictLen -or $script:JsonStrictText[$script:JsonStrictPos] -ne ':') {
                    JsonStrict-Fail -Status 'malformed_json' -Reason 'expected_colon'
                }
                $script:JsonStrictPos++
                JsonStrict-ParseValue
                JsonStrict-SkipWs
                if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unterminated_object' }
                $next = $script:JsonStrictText[$script:JsonStrictPos]
                if ($next -eq ',') {
                    $script:JsonStrictPos++
                    JsonStrict-SkipWs
                    if ($script:JsonStrictPos -ge $script:JsonStrictLen -or $script:JsonStrictText[$script:JsonStrictPos] -eq '}') {
                        JsonStrict-Fail -Status 'malformed_json' -Reason 'trailing_comma'
                    }
                    continue
                }
                if ($next -eq '}') {
                    $script:JsonStrictPos++
                    break
                }
                JsonStrict-Fail -Status 'malformed_json' -Reason 'expected_comma_or_closing_brace'
            }
        }
        $script:JsonStrictDepth--
        return
    }
    if ($ch -eq '[') {
        $script:JsonStrictDepth++
        if ($script:JsonStrictDepth -gt $script:JsonStrictMaxDepth) { JsonStrict-Fail -Status 'malformed_json' -Reason 'nesting_limit_exceeded' }
        $script:JsonStrictPos++
        JsonStrict-SkipWs
        if ($script:JsonStrictPos -lt $script:JsonStrictLen -and $script:JsonStrictText[$script:JsonStrictPos] -eq ']') {
            $script:JsonStrictPos++
        } else {
            while ($true) {
                JsonStrict-ParseValue
                JsonStrict-SkipWs
                if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unterminated_array' }
                $next = $script:JsonStrictText[$script:JsonStrictPos]
                if ($next -eq ',') {
                    $script:JsonStrictPos++
                    JsonStrict-SkipWs
                    if ($script:JsonStrictPos -ge $script:JsonStrictLen -or $script:JsonStrictText[$script:JsonStrictPos] -eq ']') {
                        JsonStrict-Fail -Status 'malformed_json' -Reason 'trailing_comma'
                    }
                    continue
                }
                if ($next -eq ']') {
                    $script:JsonStrictPos++
                    break
                }
                JsonStrict-Fail -Status 'malformed_json' -Reason 'expected_comma_or_closing_brace'
            }
        }
        $script:JsonStrictDepth--
        return
    }
    if ($ch -eq '"') {
        JsonStrict-ParseString
        return
    }
    if ($ch -eq 't') {
        if ($script:JsonStrictPos + 4 -le $script:JsonStrictLen -and $script:JsonStrictText.Substring($script:JsonStrictPos, 4) -ceq 'true') {
            $script:JsonStrictPos += 4
            return
        }
        JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_literal'
    }
    if ($ch -eq 'f') {
        if ($script:JsonStrictPos + 5 -le $script:JsonStrictLen -and $script:JsonStrictText.Substring($script:JsonStrictPos, 5) -ceq 'false') {
            $script:JsonStrictPos += 5
            return
        }
        JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_literal'
    }
    if ($ch -eq 'n') {
        if ($script:JsonStrictPos + 4 -le $script:JsonStrictLen -and $script:JsonStrictText.Substring($script:JsonStrictPos, 4) -ceq 'null') {
            $script:JsonStrictPos += 4
            return
        }
        JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_literal'
    }
    if ($ch -eq '-' -or $ch -match '[0-9]') {
        JsonStrict-ParseNumber
        return
    }
    JsonStrict-Fail -Status 'malformed_json' -Reason 'unexpected_character'
}

# Helper that decodes a JSON string starting at current pos and returns it,
# advancing pos past the closing quote.
function JsonStrict-DecodeString {
    # Assumes current pos at opening quote.
    if ($script:JsonStrictText[$script:JsonStrictPos] -ne '"') { JsonStrict-Fail -Status 'malformed_json' -Reason 'expected_string' }
    $script:JsonStrictPos++
    $sb = New-Object System.Text.StringBuilder
    while ($script:JsonStrictPos -lt $script:JsonStrictLen) {
        $ch = $script:JsonStrictText[$script:JsonStrictPos]
        if ($ch -eq '"') {
            $script:JsonStrictPos++
            return $sb.ToString()
        }
        if ($ch -eq '\\') {
            $script:JsonStrictPos++
            if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'truncated_escape' }
            $esc = $script:JsonStrictText[$script:JsonStrictPos]
            if ($esc -ceq '"') { $sb.Append('"') | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq '\\') { $sb.Append('\\') | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq '/') { $sb.Append('/') | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq 'b') { $sb.Append("`b") | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq 'f') { $sb.Append("`f") | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq 'n') { $sb.Append("`n") | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq 'r') { $sb.Append("`r") | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq 't') { $sb.Append("`t") | Out-Null; $script:JsonStrictPos++; continue }
            if ($esc -ceq 'u') {
                $script:JsonStrictPos++
                if ($script:JsonStrictPos + 4 -gt $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'truncated_unicode_escape' }
                $hex = $script:JsonStrictText.Substring($script:JsonStrictPos, 4)
                if ($hex -cnotmatch '^[0-9a-fA-F]{4}$') { JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_unicode_escape' }
                $code = [Convert]::ToInt32($hex, 16)
                if ($code -ge 0xD800 -and $code -le 0xDBFF) {
                    if ($script:JsonStrictPos + 10 -gt $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_high_surrogate' }
                    if ($script:JsonStrictText[$script:JsonStrictPos + 4] -cne '\\' -or $script:JsonStrictText[$script:JsonStrictPos + 5] -cne 'u') {
                        JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_high_surrogate'
                    }
                    $hexLow = $script:JsonStrictText.Substring($script:JsonStrictPos + 6, 4)
                    if ($hexLow -cnotmatch '^[0-9a-fA-F]{4}$') { JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_surrogate_unicode_escape' }
                    $codeLow = [Convert]::ToInt32($hexLow, 16)
                    if ($codeLow -lt 0xDC00 -or $codeLow -gt 0xDFFF) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_high_surrogate' }
                    $sb.Append([char]$code) | Out-Null
                    $sb.Append([char]$codeLow) | Out-Null
                    $script:JsonStrictPos += 10
                    continue
                }
                if ($code -ge 0xDC00 -and $code -le 0xDFFF) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_low_surrogate' }
                $sb.Append([char]$code) | Out-Null
                $script:JsonStrictPos += 4
                continue
            }
            JsonStrict-Fail -Status 'malformed_json' -Reason 'invalid_escape'
        }
        if ([int][char]$ch -lt 0x20) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unescaped_control_character' }
        $codeUnit = [int][char]$ch
        if ($codeUnit -ge 0xD800 -and $codeUnit -le 0xDBFF) {
            if ($script:JsonStrictPos + 1 -ge $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_high_surrogate' }
            $nextUnit = [int][char]$script:JsonStrictText[$script:JsonStrictPos + 1]
            if ($nextUnit -lt 0xDC00 -or $nextUnit -gt 0xDFFF) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_high_surrogate' }
            $sb.Append($ch) | Out-Null
            $sb.Append($script:JsonStrictText[$script:JsonStrictPos + 1]) | Out-Null
            $script:JsonStrictPos += 2
            continue
        }
        if ($codeUnit -ge 0xDC00 -and $codeUnit -le 0xDFFF) { JsonStrict-Fail -Status 'malformed_json' -Reason 'unpaired_low_surrogate' }
        $sb.Append($ch) | Out-Null
        $script:JsonStrictPos++
    }
    JsonStrict-Fail -Status 'malformed_json' -Reason 'unterminated_string'
}

# Note: JsonStrict-ParseString above now expects decoded key; but it discards decoded
# value. We instead need duplicate detection on decoded keys. To support that,
# replace the object parsing path's string handling: instead of calling
# JsonStrict-ParseString then JsonStrict-DecodeString, we can keep JsonStrict-ParseString
# as validation and JsonStrict-DecodeString for key. The above duplication is
# acceptable for this validation-only parser.

function Get-P36StrictJsonValidation {
    param([string]$Json)
    $script:JsonStrictText = $Json
    $script:JsonStrictPos = 0
    $script:JsonStrictLen = $Json.Length
    $script:JsonStrictFailure = 'valid'
    $script:JsonStrictReason = 'OK'
    $script:JsonStrictRootKind = 'none'
    $script:JsonStrictDepth = 0
    $rootKind = 'none'
    try {
        JsonStrict-SkipWs
        if ($script:JsonStrictPos -ge $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'empty_input' }
        $first = $script:JsonStrictText[$script:JsonStrictPos]
        if ($first -eq '{') { $rootKind = 'object' }
        elseif ($first -eq '[') { $rootKind = 'array' }
        else { $rootKind = 'scalar' }
        JsonStrict-ParseValue
        JsonStrict-SkipWs
        if ($script:JsonStrictPos -ne $script:JsonStrictLen) { JsonStrict-Fail -Status 'malformed_json' -Reason 'trailing_content' }
        $script:JsonStrictRootKind = $rootKind
        return [pscustomobject]@{ Status = 'valid'; Reason = 'OK'; RootKind = $rootKind }
    } catch {
        $status = $script:JsonStrictFailure
        $reason = $script:JsonStrictReason
        if ($status -eq 'valid') { $status = 'malformed_json'; $reason = 'unexpected_error' }
        return [pscustomobject]@{ Status = $status; Reason = $reason; RootKind = $script:JsonStrictRootKind }
    }
}

function Test-P36StrictJsonValid {
    param([string]$Json)
    return ((Get-P36StrictJsonValidation -Json $Json).Status -eq 'valid')
}
