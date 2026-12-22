# tests/trust-hardening-suite.ps1 - Configuration trust validation hardening tests.
# Test-only. No production trust anchor is configured and no host process, token,
# or ACL operation is performed. Synthetic RSA keys exist only in memory.

$ErrorActionPreference = 'Stop'

function New-TrustConfigFields {
    param(
        [string]$InventoryPath,
        [DateTime]$IssuedAt,
        [DateTime]$ExpiresAt,
        [string]$IdentityName = 'SYNTH\p36user',
        [string]$UserSid = 'S-1-5-21-880000001-880000002-880000003-1001',
        [string[]]$CapabilitySids = @(
            'S-1-5-21-880000001-880000002-880000003-9101',
            'S-1-5-21-880000001-880000002-880000003-9102',
            'S-1-5-21-880000001-880000002-880000003-9103'
        ),
        [string]$RawHash = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
        [string]$SortedHash = 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb',
        [string]$ManifestHash = 'cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc'
    )
    return [ordered]@{
        version = 1
        issuedAt = Get-P36UtcTimestampText -Value $IssuedAt
        expiresAt = Get-P36UtcTimestampText -Value $ExpiresAt
        expectedCallerIdentity = $IdentityName
        expectedUserSid = $UserSid
        expectedCapabilitySids = [string[]]$CapabilitySids
        capabilityInventoryPath = $InventoryPath
        expectedRawInventoryHash = $RawHash
        expectedSortedInventoryHash = $SortedHash
        manifestCanonicalHash = $ManifestHash
        expectedIntegritySid = 'S-1-16-12288'
        expectedAdminGroupSids = [string[]]@('S-1-5-32-544','S-1-5-114')
    }
}

function Test-TrustOrdinalEqual {
    param([string]$Left, [string]$Right)
    return [string]::Equals($Left, $Right, [System.StringComparison]::Ordinal)
}

function Copy-TrustFields {
    param($Fields)
    $copy = [ordered]@{}
    foreach ($k in @($Fields.Keys)) { $copy[$k] = $Fields[$k] }
    return $copy
}

function New-TrustFieldsVariant {
    param(
        $BaseFields,
        [string]$SetField = '',
        $SetValue = $null,
        [string]$RemoveField = '',
        [string]$AddField = '',
        $AddValue = $null,
        $FieldsOverride = $null
    )
    $copy = if ($null -ne $FieldsOverride) { Copy-TrustFields -Fields $FieldsOverride } else { Copy-TrustFields -Fields $BaseFields }
    if ($SetField) { $copy[$SetField] = $SetValue }
    if ($RemoveField) { $copy.Remove($RemoveField) }
    if ($AddField) { $copy[$AddField] = $AddValue }
    return $copy
}

function ConvertTo-TrustUtf8Bytes {
    param([string]$Text)
    return ,((New-Object System.Text.UTF8Encoding($false)).GetBytes($Text))
}

function New-TrustDummySignature {
    return [Convert]::ToBase64String((New-Object byte[] 256))
}

function ConvertTo-TrustConfigJsonBytes {
    param(
        $Fields,
        [switch]$OmitSignature
    )
    $copy = Copy-TrustFields -Fields $Fields
    if (-not $OmitSignature -and -not $copy.Contains('signature')) {
        $copy['signature'] = (New-TrustDummySignature)
    }
    $json = ConvertTo-Json -InputObject $copy -Depth 10 -Compress
    return ,((New-Object System.Text.UTF8Encoding($false)).GetBytes($json))
}

function New-TrustSignedConfigBytes {
    param($Fields, [System.Security.Cryptography.RSA]$SigningKey)
    $signed = ConvertTo-P36SyntheticSignedConfig -Fields $Fields -SigningKey $SigningKey
    return [byte[]]$signed.Bytes
}

function New-TrustRsaKey {
    $rsa = New-Object System.Security.Cryptography.RSACryptoServiceProvider(2048)
    $rsa.PersistKeyInCsp = $false
    return $rsa
}

function Test-TrustConfigRejectCase {
    param(
        [string]$Name,
        [byte[]]$Bytes,
        [string]$ExpectedReason,
        [System.Security.Cryptography.RSA]$VerifyKey,
        [DateTime]$NowUtc
    )
    $result = Get-P36PrivateConfigFromBytes -Bytes $Bytes -VerifyKey $VerifyKey -NowUtc $NowUtc
    $ok = ($result.Ok -eq $false) -and ($result.Reason -ceq $ExpectedReason)
    Write-TestResult "B config schema rejects: $Name" $ok ("Ok=$($result.Ok) Reason=$($result.Reason) Expected=$ExpectedReason")
}

function Test-TrustConfigRejectCases {
    param(
        [string]$Category,
        [array]$Cases,
        [System.Security.Cryptography.RSA]$VerifyKey,
        [DateTime]$NowUtc
    )
    $failures = New-Object 'System.Collections.Generic.List[string]'
    foreach ($c in $Cases) {
        $result = Get-P36PrivateConfigFromBytes -Bytes ([byte[]]$c.Bytes) -VerifyKey $VerifyKey -NowUtc $NowUtc
        if ($result.Ok -or $result.Reason -cne [string]$c.Reason) {
            [void]$failures.Add("$($c.Name): Ok=$($result.Ok) Reason=$($result.Reason) Expected=$($c.Reason)")
        }
    }
    Write-TestResult "B config $Category ($($Cases.Count) cases)" ($failures.Count -eq 0) ($failures -join '; ')
}

function Test-TrustParserText {
    param([string]$ParserText)
    $failures = New-Object 'System.Collections.Generic.List[string]'

    # Load the extracted parser into this function's local scope.
    . ([scriptblock]::Create($ParserText))

    $validChecks = @(
        @{
            Name = 'typed object values'
            Json = '{"a":1,"b":"x","c":true,"d":null,"e":1.5}'
            Check = {
                param($r)
                return ($r -is [System.Collections.Specialized.OrderedDictionary]) -and
                    ($r['a'] -is [int]) -and ($r['b'] -is [string]) -and
                    ($r['c'] -is [bool]) -and ($null -eq $r['d']) -and ($r['e'] -is [double])
            }
        },
        @{
            Name = 'all escapes and surrogate pair'
            Json = '{"s":"\"\\\/\b\f\n\r\t\u0041\u00e9\uD83D\uDE00"}'
            Check = {
                param($r)
                $expected = '"' + '\' + '/' + [char]8 + [char]12 + [char]10 + [char]13 + [char]9 + 'A' + [char]0xE9 + [char]0xD83D + [char]0xDE00
                return (Test-TrustOrdinalEqual -Left ([string]$r['s']) -Right $expected)
            }
        },
        @{
            Name = 'escaped key decode'
            Json = '{"\u0061":1,"b":"\u0041"}'
            Check = {
                param($r)
                return ($r.Contains('a') -and $r['a'] -eq 1 -and $r['b'] -ceq 'A')
            }
        },
        @{
            Name = 'object with empty and single arrays'
            Json = '{"a":[],"b":["x"],"c":[1],"d":[true,null],"e":[[1],[2,3]]}'
            Check = {
                param($r)
                return ($r['a'] -is [array]) -and ($r['a'].Length -eq 0) -and
                    ($r['b'] -is [array]) -and ($r['b'].Length -eq 1) -and ($r['b'][0] -ceq 'x') -and
                    ($r['c'] -is [array]) -and ($r['c'].Length -eq 1) -and ($r['c'][0] -eq 1) -and
                    ($r['d'] -is [array]) -and ($r['d'].Length -eq 2) -and
                    ($r['e'] -is [array]) -and ($r['e'].Length -eq 2) -and
                    ($r['e'][0] -is [array]) -and ($r['e'][0].Length -eq 1) -and
                    ($r['e'][1].Length -eq 2)
            }
        },
        @{
            Name = 'top-level primitive array'
            Json = '[1,2,"x",true,null,[]]'
            Check = {
                param($r)
                return ($r -is [array]) -and ($r.Length -eq 6) -and ($r[0] -is [int]) -and
                    ($r[2] -ceq 'x') -and ($r[3] -is [bool]) -and ($null -eq $r[4]) -and
                    ($r[5] -is [array]) -and ($r[5].Length -eq 0)
            }
        },
        @{
            Name = 'top-level single array'
            Json = '[1]'
            Check = {
                param($r)
                return ($r -is [array]) -and ($r.Length -eq 1) -and ($r[0] -eq 1)
            }
        },
        @{
            Name = 'top-level empty array'
            Json = '[]'
            Check = {
                param($r)
                return ($r -is [array]) -and ($r.Length -eq 0)
            }
        },
        @{
            Name = 'top-level string'
            Json = '"text"'
            Check = { param($r) return ($r -is [string]) -and ($r -ceq 'text') }
        },
        @{
            Name = 'top-level integer'
            Json = '123'
            Check = { param($r) return ($r -is [int]) -and ($r -eq 123) }
        },
        @{
            Name = 'top-level double'
            Json = '1.5'
            Check = { param($r) return ($r -is [double]) -and ($r -eq 1.5) }
        },
        @{
            Name = 'top-level true'
            Json = 'true'
            Check = { param($r) return ($r -is [bool]) -and ($r -eq $true) }
        },
        @{
            Name = 'top-level null'
            Json = 'null'
            Check = { param($r) return ($null -eq $r) }
        }
    )

    foreach ($case in $validChecks) {
        try {
            $r = ConvertFrom-JsonStrict -Json $case.Json
            $ok = & $case.Check $r
            if (-not $ok) { [void]$failures.Add("valid/$($case.Name): check failed") }
        } catch {
            [void]$failures.Add("valid/$($case.Name): threw $($_.Exception.Message)")
        }
    }

    $invalidCases = @(
        @{ Name = 'empty input'; Json = '' },
        @{ Name = 'whitespace only'; Json = '   ' },
        @{ Name = 'trailing content'; Json = '{"a":1} x' },
        @{ Name = 'second value'; Json = '{"a":1}{"b":2}' },
        @{ Name = 'trailing comma object'; Json = '{"a":1,}' },
        @{ Name = 'trailing comma array'; Json = '[1,]' },
        @{ Name = 'missing colon'; Json = '{"a" 1}' },
        @{ Name = 'missing comma'; Json = '{"a":1 "b":2}' },
        @{ Name = 'missing value'; Json = '{"a":}' },
        @{ Name = 'unterminated object'; Json = '{"a":1' },
        @{ Name = 'unterminated array'; Json = '[1' },
        @{ Name = 'leading zero'; Json = '{"a":01}' },
        @{ Name = 'negative leading zero'; Json = '{"a":-01}' },
        @{ Name = 'plus sign'; Json = '{"a":+1}' },
        @{ Name = 'leading dot'; Json = '{"a":.5}' },
        @{ Name = 'missing fraction digits'; Json = '{"a":1.}' },
        @{ Name = 'missing exponent digits'; Json = '{"a":1e}' },
        @{ Name = 'missing exponent plus digits'; Json = '{"a":1e+}' },
        @{ Name = 'non-finite positive'; Json = '{"a":1e400}' },
        @{ Name = 'non-finite negative'; Json = '{"a":-1e400}' },
        @{ Name = 'invalid escape'; Json = '{"a":"x\q"}' },
        @{ Name = 'uppercase escape'; Json = '{"a":"x\A"}' },
        @{ Name = 'uppercase unicode escape'; Json = '{"a":"x\U0041"}' },
        @{ Name = 'invalid unicode hex'; Json = '{"a":"x\u00G0"}' },
        @{ Name = 'truncated unicode escape'; Json = '{"a":"x\u12"}' },
        @{ Name = 'unpaired high escape'; Json = '{"a":"\uD800"}' },
        @{ Name = 'unpaired low escape'; Json = '{"a":"\uDC00"}' },
        @{ Name = 'high escape followed by non-low'; Json = '{"a":"\uD800\u0041"}' },
        @{ Name = 'unpaired raw high surrogate'; Json = ('{"a":"' + [char]0xD800 + '"}') },
        @{ Name = 'unpaired raw low surrogate'; Json = ('{"a":"' + [char]0xDC00 + '"}') },
        @{ Name = 'unescaped control char'; Json = ('{"a":"' + [char]1 + '"}') },
        @{ Name = 'invalid literal NaN'; Json = '{"a":NaN}' },
        @{ Name = 'invalid literal Infinity'; Json = '{"a":Infinity}' },
        @{ Name = 'truncated true'; Json = '{"a":tru}' },
        @{ Name = 'valid prefix falsex'; Json = '{"a":falsex}' },
        @{ Name = 'truncated null'; Json = '{"a":nul}' },
        @{ Name = 'single quoted string'; Json = "{'a':'x'}" },
        @{ Name = 'comment prohibited'; Json = '{"a":1}//x' },
        @{ Name = 'duplicate key'; Json = '{"a":1,"a":2}' },
        @{ Name = 'case-variant duplicate key'; Json = '{"a":1,"A":2}' },
        @{ Name = 'escaped duplicate key'; Json = '{"a":1,"\u0061":2}' },
        @{ Name = 'escaped case-variant duplicate key'; Json = '{"a":1,"\u0041":2}' },
        @{ Name = 'nested duplicate key'; Json = '{"a":{"b":1,"b":2}}' },
        @{ Name = 'array object duplicate key'; Json = '[{"a":1,"A":2}]' }
    )

    foreach ($case in $invalidCases) {
        $threw = $false
        try { $null = ConvertFrom-JsonStrict -Json $case.Json } catch { $threw = $true }
        if (-not $threw) { [void]$failures.Add("invalid/$($case.Name): did not throw") }
        $testStrict = $false
        try { $testStrict = Test-JsonStrict -Json $case.Json } catch { $testStrict = $false }
        if ($testStrict) { [void]$failures.Add("invalid/$($case.Name): Test-JsonStrict returned true") }
    }

    return $failures.ToArray()
}

function Invoke-GroupBTrustTests {
    param(
        [string]$BuildDir,
        [string]$TestsDir,
        [string]$WorkDir
    )

    if (Test-Path -LiteralPath $WorkDir) { Remove-Item -LiteralPath $WorkDir -Recurse -Force }
    New-Item -ItemType Directory -Path $WorkDir -Force | Out-Null

    $rsa = $null
    $rsaOther = $null
    $pubKey = $null
    try {
        # ---- Strict scanner behavior across shared, parent, and child copies ----
        $sharedText = Read-Utf8Text -Path (Join-Path $BuildDir 'shared-capability-parser.ps1')
        $parentText = Read-Utf8Text -Path (Join-Path $BuildDir 'parent-source.ps1')
        $childText = Read-Utf8Text -Path (Join-Path $BuildDir 'child-source.ps1')
        $sharedParserSection = Get-SubstringBetween -Text $sharedText -StartMarker '# ---- Strict JSON parser ----' -EndMarker '# ---- Canonical configuration serialization ----' -Label 'shared strict parser section'
        $parentParserSection = Get-SubstringBetween -Text $parentText -StartMarker '# ---- Strict JSON parser (embedded) ----' -EndMarker '# ---- Constants ----' -Label 'parent strict parser section'
        $childParserSection = Get-SubstringBetween -Text $childText -StartMarker '# json-strict-parser.ps1' -EndMarker '# ---- Native runtime provider helpers' -Label 'child strict parser section'

        foreach ($spec in @(
            @{ Name = 'shared'; Text = $sharedParserSection },
            @{ Name = 'parent embedded'; Text = $parentParserSection },
            @{ Name = 'child embedded'; Text = $childParserSection }
        )) {
            $parserFailures = @(Test-TrustParserText -ParserText $spec.Text)
            Write-TestResult "B strict JSON scanner matrix ($($spec.Name))" ($parserFailures.Count -eq 0) (($parserFailures | Select-Object -First 6) -join '; ')
        }

        # ---- Fixed canonicalization vectors ----
        $vector1 = [ordered]@{
            version = 1
            issuedAt = '2026-01-02T00:00:00Z'
            expiresAt = '2026-01-03T00:00:00Z'
            expectedCallerIdentity = 'SYNTH\p36user'
            expectedUserSid = 'S-1-5-21-1-2-3-1001'
            expectedCapabilitySids = [string[]]@('S-1-5-21-1-2-3-501','S-1-5-21-1-2-3-502')
            capabilityInventoryPath = 'C:\Synthetic\cap_sid.json'
            expectedRawInventoryHash = '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef'
            expectedSortedInventoryHash = '1111111111111111111111111111111111111111111111111111111111111111'
            manifestCanonicalHash = '2222222222222222222222222222222222222222222222222222222222222222'
            expectedIntegritySid = 'S-1-5-21-1-2-3-8192'
            expectedAdminGroupSids = [string[]]@('S-1-5-32-544','S-1-5-114')
        }
        $expectedVector1 = '{"capabilityInventoryPath":"C:\\Synthetic\\cap_sid.json","expectedAdminGroupSids":["S-1-5-32-544","S-1-5-114"],"expectedCallerIdentity":"SYNTH\\p36user","expectedCapabilitySids":["S-1-5-21-1-2-3-501","S-1-5-21-1-2-3-502"],"expectedIntegritySid":"S-1-5-21-1-2-3-8192","expectedRawInventoryHash":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef","expectedSortedInventoryHash":"1111111111111111111111111111111111111111111111111111111111111111","expectedUserSid":"S-1-5-21-1-2-3-1001","expiresAt":"2026-01-03T00:00:00Z","issuedAt":"2026-01-02T00:00:00Z","manifestCanonicalHash":"2222222222222222222222222222222222222222222222222222222222222222","version":1}'
        $actualVector1 = ConvertTo-P36CanonicalConfigJson -Config $vector1
        Write-TestResult 'B canonical fixed vector: all fields exact order/text' (Test-TrustOrdinalEqual -Left $actualVector1 -Right $expectedVector1) ("Actual=$actualVector1")

        # Reversed insertion order must serialize identically.
        $vector1Reordered = [ordered]@{}
        $keysReversed = @($vector1.Keys)
        [array]::Reverse($keysReversed)
        foreach ($k in $keysReversed) { $vector1Reordered[$k] = $vector1[$k] }
        $actualReordered = ConvertTo-P36CanonicalConfigJson -Config $vector1Reordered
        Write-TestResult 'B canonical vector: input key order independent' (Test-TrustOrdinalEqual -Left $actualReordered -Right $expectedVector1) ("Actual=$actualReordered")

        # Minimal required fields only: optional fields omitted, single-element array preserved.
        $vector2 = [ordered]@{
            version = 1
            issuedAt = '2026-01-02T00:00:00Z'
            expiresAt = '2026-01-03T00:00:00Z'
            expectedCallerIdentity = 'SYNTH\p36user'
            expectedUserSid = 'S-1-5-21-1-2-3-1001'
            expectedCapabilitySids = [string[]]@('S-1-5-21-1-2-3-500')
            capabilityInventoryPath = 'C:\Synthetic\cap_sid.json'
            expectedRawInventoryHash = '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef'
            expectedSortedInventoryHash = '1111111111111111111111111111111111111111111111111111111111111111'
        }
        $expectedVector2 = '{"capabilityInventoryPath":"C:\\Synthetic\\cap_sid.json","expectedCallerIdentity":"SYNTH\\p36user","expectedCapabilitySids":["S-1-5-21-1-2-3-500"],"expectedRawInventoryHash":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef","expectedSortedInventoryHash":"1111111111111111111111111111111111111111111111111111111111111111","expectedUserSid":"S-1-5-21-1-2-3-1001","expiresAt":"2026-01-03T00:00:00Z","issuedAt":"2026-01-02T00:00:00Z","version":1}'
        $actualVector2 = ConvertTo-P36CanonicalConfigJson -Config $vector2
        Write-TestResult 'B canonical fixed vector: optional fields omitted, single-element array' (Test-TrustOrdinalEqual -Left $actualVector2 -Right $expectedVector2) ("Actual=$actualVector2")

        # UTF-16/UTF-8 escaping vector for canonical string serializer.
        $escapeInput = 'q' + [char]0x22 + 'b' + [char]0x5C + 'f' + [char]0x08 + [char]0x0C + [char]0x0A + [char]0x0D + [char]0x09 + [char]0x00 + [char]0x1F + '/' + [char]0xE9
        $escapeExpected = '"q\"b\\f\b\f\n\r\t\u0000\u001f/' + [char]0xE9 + '"'
        $escapeActual = ConvertTo-P36CanonicalJsonString -Value $escapeInput
        Write-TestResult 'B canonical fixed vector: string escaping and control characters' (Test-TrustOrdinalEqual -Left $escapeActual -Right $escapeExpected) ("Actual=$escapeActual Expected=$escapeExpected")

        # Unicode is emitted directly and not normalized.
        $precomposed = 'D' + [char]0xF6 + 'm' + [char]0x5C + 'us' + [char]0xE9 + 'r' + [char]0xD83D + [char]0xDE00
        $decomposed = 'D' + [char]0xF6 + 'm' + [char]0x5C + 'us' + 'e' + [char]0x301 + 'r' + [char]0xD83D + [char]0xDE00
        $unicodeFields = Copy-TrustFields -Fields $vector2
        $unicodeFields['expectedCallerIdentity'] = $precomposed
        $unicodeExpected = '{"capabilityInventoryPath":"C:\\Synthetic\\cap_sid.json","expectedCallerIdentity":"' + $precomposed.Replace('\','\\') + '","expectedCapabilitySids":["S-1-5-21-1-2-3-500"],"expectedRawInventoryHash":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef","expectedSortedInventoryHash":"1111111111111111111111111111111111111111111111111111111111111111","expectedUserSid":"S-1-5-21-1-2-3-1001","expiresAt":"2026-01-03T00:00:00Z","issuedAt":"2026-01-02T00:00:00Z","version":1}'
        $unicodeActual = ConvertTo-P36CanonicalConfigJson -Config $unicodeFields
        Write-TestResult 'B canonical fixed vector: Unicode emitted directly, no normalization' (Test-TrustOrdinalEqual -Left $unicodeActual -Right $unicodeExpected) ("Actual=$unicodeActual Expected=$unicodeExpected")
        $decomposedFields = Copy-TrustFields -Fields $unicodeFields
        $decomposedFields['expectedCallerIdentity'] = $decomposed
        $decomposedActual = ConvertTo-P36CanonicalConfigJson -Config $decomposedFields
        Write-TestResult 'B canonical normalization: precomposed and decomposed differ' (-not (Test-TrustOrdinalEqual -Left $decomposedActual -Right $unicodeActual)) 'Canonical output unexpectedly normalized Unicode'

        # Array representation and unsupported type rejection.
        $emptyArray = New-Object 'System.String[]' 0
        $singleArray = [string[]]@('x')
        $emptyJson = ConvertTo-P36CanonicalJsonValue -Value $emptyArray
        $singleJson = ConvertTo-P36CanonicalJsonValue -Value $singleArray
        $arrayOk = ($emptyJson -ceq '[]') -and ($singleJson -ceq '["x"]')
        Write-TestResult 'B canonical arrays: empty and single element' $arrayOk ("Empty=$emptyJson Single=$singleJson")
        $unsupportedOk = $true
        foreach ($badValue in @($true, 1.5, ([ordered]@{a=1}), $null)) {
            $threw = $false
            try { $null = ConvertTo-P36CanonicalJsonValue -Value $badValue } catch { $threw = $true }
            if (-not $threw) { $unsupportedOk = $false }
        }
        $unpaired = 'a' + [char]0xD800
        $unpairedThrew = $false
        try { $null = ConvertTo-P36CanonicalJsonString -Value $unpaired } catch { $unpairedThrew = $true }
        $unknownThrew = $false
        try { $null = ConvertTo-P36CanonicalConfigJson -Config (New-TrustFieldsVariant -BaseFields $vector2 -AddField 'unknownField' -AddValue 'x') } catch { $unknownThrew = $true }
        $missingThrew = $false
        try { $null = ConvertTo-P36CanonicalConfigJson -Config (New-TrustFieldsVariant -BaseFields $vector2 -RemoveField 'expectedUserSid') } catch { $missingThrew = $true }
        $rejectOk = $unsupportedOk -and $unpairedThrew -and $unknownThrew -and $missingThrew
        Write-TestResult 'B canonical rejects unsupported values, unpaired surrogates, unknown/missing fields' $rejectOk ("Unsupported=$unsupportedOk Unpaired=$unpairedThrew Unknown=$unknownThrew Missing=$missingThrew")

        # ---- Config validation seam setup ----
        $invPath = Join-Path $WorkDir 'cap_sid.json'
        Write-Utf8NoBom -Path $invPath -Text '{}'
        $rsa = New-TrustRsaKey
        $pubXml = $rsa.ToXmlString($false)
        $pubKey = New-P36RsaFromPublicKeyXml -Xml $pubXml
        $rsaOther = New-TrustRsaKey

        $fixedNow = [DateTime]::SpecifyKind([DateTime]::ParseExact('2026-06-15T12:00:00','yyyy-MM-ddTHH:mm:ss',[System.Globalization.CultureInfo]::InvariantCulture,[System.Globalization.DateTimeStyles]::None), [System.DateTimeKind]::Utc)
        $baseFields = New-TrustConfigFields -InventoryPath $invPath -IssuedAt $fixedNow.AddSeconds(-60) -ExpiresAt $fixedNow.AddSeconds(3600)
        $baseSigned = ConvertTo-P36SyntheticSignedConfig -Fields $baseFields -SigningKey $rsa
        $baseSignedBytes = [byte[]]$baseSigned.Bytes
        $baseSignedJson = [System.Text.Encoding]::UTF8.GetString($baseSignedBytes)

        # Directly verify the base config and canonical round-trip.
        $baseResult = Get-P36PrivateConfigFromBytes -Bytes $baseSignedBytes -VerifyKey $pubKey -NowUtc $fixedNow
        $baseConfigOk = $false
        if ($baseResult.Ok) {
            $roundTrip = ConvertTo-P36CanonicalConfigJson -Config $baseResult.Config
            $baseConfigOk = (Test-TrustOrdinalEqual -Left $roundTrip -Right $baseSigned.CanonicalJson) -and
                ($baseResult.Config['version'] -is [int]) -and
                ($baseResult.Config['expectedCapabilitySids'] -is [array]) -and
                ($baseResult.Config['expectedCapabilitySids'].Length -eq 3)
        }
        Write-TestResult 'B config valid signature accepted and canonical round-trips' $baseConfigOk ("Reason=$($baseResult.Reason)")
        Write-TestResult 'B canonical bytes contain no UTF-8 BOM' (($baseSigned.CanonicalBytes.Length -ge 3) -and -not ($baseSigned.CanonicalBytes[0] -eq 0xEF -and $baseSigned.CanonicalBytes[1] -eq 0xBB -and $baseSigned.CanonicalBytes[2] -eq 0xBF)) 'Unexpected BOM'

        # Manual independent signing over fixed-expected canonical bytes.
        $manualCanonical = ConvertTo-P36CanonicalConfigJson -Config $baseFields
        $manualSignature = $rsa.SignData([System.Text.Encoding]::UTF8.GetBytes($manualCanonical), [System.Security.Cryptography.HashAlgorithmName]::SHA256, [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
        $manualJson = $manualCanonical.Substring(0, $manualCanonical.Length - 1) + ',"signature":"' + [Convert]::ToBase64String($manualSignature) + '"}'
        $manualBytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($manualJson)
        $manualResult = Get-P36PrivateConfigFromBytes -Bytes $manualBytes -VerifyKey $pubKey -NowUtc $fixedNow
        Write-TestResult 'B config manually signed canonical bytes accepted' ($manualResult.Ok -and $manualResult.Reason -ceq 'OK') ("Ok=$($manualResult.Ok) Reason=$($manualResult.Reason)")

        # Same signing twice is deterministic.
        $signedAgain = ConvertTo-P36SyntheticSignedConfig -Fields $baseFields -SigningKey $rsa
        Write-TestResult 'B canonical signing deterministic for same fields' ($signedAgain.Signature -ceq $baseSigned.Signature) 'Signatures differ'

        # Optional fields absent are accepted and omitted from canonical output.
        $optionalAbsent = New-TrustFieldsVariant -BaseFields $baseFields -RemoveField 'expectedIntegritySid'
        $optionalAbsent = New-TrustFieldsVariant -BaseFields $optionalAbsent -RemoveField 'expectedAdminGroupSids'
        $optionalAbsent = New-TrustFieldsVariant -BaseFields $optionalAbsent -RemoveField 'manifestCanonicalHash'
        $optBytes = New-TrustSignedConfigBytes -Fields $optionalAbsent -SigningKey $rsa
        $optResult = Get-P36PrivateConfigFromBytes -Bytes $optBytes -VerifyKey $pubKey -NowUtc $fixedNow
        $optCanonicalOk = $false
        if ($optResult.Ok) {
            $optCanonical = ConvertTo-P36CanonicalConfigJson -Config $optResult.Config
            $optCanonicalOk = (-not $optResult.Config.Contains('expectedIntegritySid')) -and
                (-not $optResult.Config.Contains('expectedAdminGroupSids')) -and
                (-not $optResult.Config.Contains('manifestCanonicalHash')) -and
                (-not $optCanonical.Contains('expectedIntegritySid')) -and
                (-not $optCanonical.Contains('expectedAdminGroupSids')) -and
                (-not $optCanonical.Contains('manifestCanonicalHash'))
        }
        Write-TestResult 'B config optional fields omitted when absent' ($optResult.Ok -and $optCanonicalOk) ("Ok=$($optResult.Ok) Reason=$($optResult.Reason)")

        # Single-element arrays survive schema validation and canonical round-trip.
        $singleCapFields = New-TrustFieldsVariant -BaseFields $baseFields -SetField 'expectedCapabilitySids' -SetValue ([string[]]@('S-1-5-21-880000001-880000002-880000003-9101'))
        $singleCapFields['expectedAdminGroupSids'] = [string[]]@('S-1-5-32-544')
        $singleCapSigned = ConvertTo-P36SyntheticSignedConfig -Fields $singleCapFields -SigningKey $rsa
        $singleCapResult = Get-P36PrivateConfigFromBytes -Bytes ([byte[]]$singleCapSigned.Bytes) -VerifyKey $pubKey -NowUtc $fixedNow
        $singleCapOk = $singleCapResult.Ok -and ($singleCapResult.Config['expectedCapabilitySids'] -is [array]) -and ($singleCapResult.Config['expectedCapabilitySids'].Length -eq 1) -and ($singleCapResult.Config['expectedAdminGroupSids'].Length -eq 1) -and (Test-TrustOrdinalEqual -Left (ConvertTo-P36CanonicalConfigJson -Config $singleCapResult.Config) -Right $singleCapSigned.CanonicalJson)
        Write-TestResult 'B config single-element arrays preserved' $singleCapOk ("Ok=$($singleCapResult.Ok) Reason=$($singleCapResult.Reason)")

        # Wrong key must not verify.
        $wrongKeyResult = Get-P36PrivateConfigFromBytes -Bytes $baseSignedBytes -VerifyKey (New-P36RsaFromPublicKeyXml -Xml $rsaOther.ToXmlString($false)) -NowUtc $fixedNow
        Write-TestResult 'B config signature rejected under different RSA key' (-not $wrongKeyResult.Ok -and $wrongKeyResult.Reason -ceq 'config_signature_invalid') ("Ok=$($wrongKeyResult.Ok) Reason=$($wrongKeyResult.Reason)")

        # No key supplied fails closed before parsing.
        $noKeyResult = Get-P36PrivateConfigFromBytes -Bytes $baseSignedBytes -VerifyKey $null -NowUtc $fixedNow
        Write-TestResult 'B config null verification key fails closed' (-not $noKeyResult.Ok -and $noKeyResult.Reason -ceq 'config_trust_anchor_unconfigured') ("Ok=$($noKeyResult.Ok) Reason=$($noKeyResult.Reason)")

        # Input key order and whitespace do not change verification.
        $reorderedFields = Copy-TrustFields -Fields $baseFields
        $reorderedFields['signature'] = $baseSigned.Signature
        $reorderedObj = [ordered]@{}
        $roKeys = @($reorderedFields.Keys)
        [array]::Reverse($roKeys)
        foreach ($k in $roKeys) { $reorderedObj[$k] = $reorderedFields[$k] }
        $prettyJson = ConvertTo-Json -InputObject $reorderedObj -Depth 10
        $prettyResult = Get-P36PrivateConfigFromBytes -Bytes ((New-Object System.Text.UTF8Encoding($false)).GetBytes($prettyJson)) -VerifyKey $pubKey -NowUtc $fixedNow
        Write-TestResult 'B config accepts whitespace and arbitrary JSON key order' ($prettyResult.Ok -and $prettyResult.Reason -ceq 'OK') ("Ok=$($prettyResult.Ok) Reason=$($prettyResult.Reason)")

        # ---- Scanner / top-level / encoding rejection at config loader ----
        $emptyBytes = New-Object byte[] 0
        $whitespaceBytes = [System.Text.Encoding]::ASCII.GetBytes('   ')
        $bomPrefixed = New-Object 'System.Collections.Generic.List[byte]'
        [void]$bomPrefixed.Add(0xEF); [void]$bomPrefixed.Add(0xBB); [void]$bomPrefixed.Add(0xBF)
        foreach ($b in $baseSignedBytes) { [void]$bomPrefixed.Add($b) }
        $utf16BomBytes = [byte[]](0xFF,0xFE,0x7B,0x00,0x7D,0x00)
        $invalidUtf8Bytes = [byte[]](0xC3,0x28)
        Test-TrustConfigRejectCases -Category 'encoding, JSON, and document shape' -VerifyKey $pubKey -NowUtc $fixedNow -Cases @(
            @{ Name = 'empty bytes'; Bytes = $emptyBytes; Reason = 'config_empty' },
            @{ Name = 'whitespace only'; Bytes = $whitespaceBytes; Reason = 'config_empty' },
            @{ Name = 'UTF-8 BOM'; Bytes = $bomPrefixed.ToArray(); Reason = 'config_invalid_encoding' },
            @{ Name = 'UTF-16 BOM'; Bytes = $utf16BomBytes; Reason = 'config_invalid_encoding' },
            @{ Name = 'invalid UTF-8'; Bytes = $invalidUtf8Bytes; Reason = 'config_invalid_encoding' },
            @{ Name = 'top-level array'; Bytes = [System.Text.Encoding]::ASCII.GetBytes('[]'); Reason = 'config_top_level_not_object' },
            @{ Name = 'top-level number'; Bytes = [System.Text.Encoding]::ASCII.GetBytes('1'); Reason = 'config_top_level_not_object' },
            @{ Name = 'top-level string'; Bytes = [System.Text.Encoding]::ASCII.GetBytes('"x"'); Reason = 'config_top_level_not_object' },
            @{ Name = 'top-level null'; Bytes = [System.Text.Encoding]::ASCII.GetBytes('null'); Reason = 'config_top_level_not_object' },
            @{ Name = 'trailing comma'; Bytes = [System.Text.Encoding]::ASCII.GetBytes('{"version":1,}'); Reason = 'config_malformed_json' },
            @{ Name = 'trailing content'; Bytes = [System.Text.Encoding]::ASCII.GetBytes('{"version":1} x'); Reason = 'config_malformed_json' },
            @{ Name = 'duplicate key'; Bytes = [System.Text.Encoding]::ASCII.GetBytes('{"version":1,"version":1}'); Reason = 'config_duplicate_key' },
            @{ Name = 'case-variant duplicate key'; Bytes = [System.Text.Encoding]::ASCII.GetBytes('{"version":1,"Version":1}'); Reason = 'config_duplicate_key' },
            @{ Name = 'escaped duplicate key'; Bytes = [System.Text.Encoding]::ASCII.GetBytes('{"version":1,"\u0076ersion":1}'); Reason = 'config_duplicate_key' },
            @{ Name = 'nested duplicate key'; Bytes = [System.Text.Encoding]::ASCII.GetBytes('{"outer":{"a":1,"a":2}}'); Reason = 'config_duplicate_key' },
            @{ Name = 'unpaired surrogate escape'; Bytes = (ConvertTo-TrustUtf8Bytes -Text '{"expectedCallerIdentity":"SYNTH\\p36user","bad":"\uD800"}'); Reason = 'config_malformed_json' }
        )

        # Invalid UTF-8 encoding of a surrogate code point (ED A0 80) inside a
        # JSON string is rejected as invalid encoding before parsing.
        $rawSurrogateBytes = [byte[]]@(0x7B,0x22,0x62,0x61,0x64,0x22,0x3A,0x22,0xED,0xA0,0x80,0x22,0x7D)
        Test-TrustConfigRejectCase -Name 'raw invalid UTF-8 surrogate bytes' -Bytes $rawSurrogateBytes -ExpectedReason 'config_invalid_encoding' -VerifyKey $pubKey -NowUtc $fixedNow

        # Note: JSON escape \uD800 is valid UTF-8 input but scanner rejects unpaired surrogate.
        $escapedSurrogateBytes = [System.Text.Encoding]::ASCII.GetBytes('{"bad":"\uD800"}')
        $escapedSurrogateResult = Get-P36PrivateConfigFromBytes -Bytes $escapedSurrogateBytes -VerifyKey $pubKey -NowUtc $fixedNow
        Write-TestResult 'B config unpaired escaped surrogate rejected' (-not $escapedSurrogateResult.Ok -and $escapedSurrogateResult.Reason -ceq 'config_malformed_json') ("Ok=$($escapedSurrogateResult.Ok) Reason=$($escapedSurrogateResult.Reason)")

        # ---- Missing, unknown, nested object fields ----
        $missingCases = New-Object 'System.Collections.Generic.List[object]'
        foreach ($req in @('version','issuedAt','expiresAt','expectedCallerIdentity','expectedUserSid','expectedCapabilitySids','capabilityInventoryPath','expectedRawInventoryHash','expectedSortedInventoryHash','signature')) {
            $copy = New-TrustFieldsVariant -BaseFields $baseFields -RemoveField $req
            $bytes = if ($req -eq 'signature') { ConvertTo-TrustConfigJsonBytes -Fields $copy -OmitSignature } else { ConvertTo-TrustConfigJsonBytes -Fields $copy }
            [void]$missingCases.Add(@{ Name = "missing $req"; Bytes = $bytes; Reason = 'config_missing_field' })
        }
        Test-TrustConfigRejectCases -Category 'missing required fields' -Cases $missingCases.ToArray() -VerifyKey $pubKey -NowUtc $fixedNow

        $nestedObjFields = New-TrustFieldsVariant -BaseFields $baseFields -AddField 'unexpectedNested' -AddValue ([ordered]@{ inner = 'x' })
        $nestedArrFields = New-TrustFieldsVariant -BaseFields $baseFields -AddField 'unexpectedNestedArray' -AddValue @([ordered]@{ inner = 'x' })
        Test-TrustConfigRejectCases -Category 'unknown and nested fields' -VerifyKey $pubKey -NowUtc $fixedNow -Cases @(
            @{ Name = 'unknown field'; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields (New-TrustFieldsVariant -BaseFields $baseFields -AddField 'unexpectedField' -AddValue 'x')); Reason = 'config_unknown_field' },
            @{ Name = 'unknown public key field'; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields (New-TrustFieldsVariant -BaseFields $baseFields -AddField 'publicKeyXml' -AddValue '<RSAKeyValue/>')); Reason = 'config_unknown_field' },
            @{ Name = 'case-variant field name'; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields (New-TrustFieldsVariant -BaseFields $baseFields -AddField 'Version' -AddValue 1)); Reason = 'config_unknown_field' },
            @{ Name = 'nested object'; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields $nestedObjFields); Reason = 'config_nested_object' },
            @{ Name = 'array containing object'; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields $nestedArrFields); Reason = 'config_nested_object' }
        )

        # ---- Version strict JSON type matrix ----
        $versionCases = New-Object 'System.Collections.Generic.List[object]'
        foreach ($v in @(
            @{ Name = 'version string "1"'; Text = '"version":"1"' },
            @{ Name = 'version float 1.0'; Text = '"version":1.0' },
            @{ Name = 'version exponent 1e0'; Text = '"version":1e0' },
            @{ Name = 'version boolean true'; Text = '"version":true' },
            @{ Name = 'version null'; Text = '"version":null' },
            @{ Name = 'version array'; Text = '"version":[1]' },
            @{ Name = 'version 2'; Text = '"version":2' },
            @{ Name = 'version 0'; Text = '"version":0' },
            @{ Name = 'version -1'; Text = '"version":-1' },
            @{ Name = 'version long above int32'; Text = '"version":2147483648' },
            @{ Name = 'version integer overflow'; Text = '"version":999999999999999999999999999999' }
        )) {
            # Replace the single canonical "version":1 prefix with the variant.
            $idx = $baseSignedJson.IndexOf('"version":1', [System.StringComparison]::Ordinal)
            $variantJson = $baseSignedJson.Substring(0, $idx) + $v.Text + $baseSignedJson.Substring($idx + '"version":1'.Length)
            $reason = switch -Exact ($v.Name) {
                'version 2' { 'config_unsupported_version' }
                'version 0' { 'config_unsupported_version' }
                'version -1' { 'config_unsupported_version' }
                'version long above int32' { 'config_unsupported_version' }
                'version integer overflow' { 'config_malformed_json' }
                default { 'config_wrong_type' }
            }
            [void]$versionCases.Add(@{ Name = $v.Name; Bytes = (ConvertTo-TrustUtf8Bytes -Text $variantJson); Reason = $reason })
        }
        Test-TrustConfigRejectCases -Category 'version strict type matrix' -Cases $versionCases.ToArray() -VerifyKey $pubKey -NowUtc $fixedNow

        # ---- Timestamp format and type matrix ----
        $timestampCases = New-Object 'System.Collections.Generic.List[object]'
        foreach ($badTs in @(
            '2026-06-15T12:00:00',
            '2026-06-15T12:00:00+00:00',
            '2026-06-15T12:00:00.000Z',
            '2026-06-15 12:00:00Z',
            '2026-02-30T12:00:00Z',
            '2026-13-01T00:00:00Z',
            '2026-06-15T24:00:00Z',
            '2026-06-15T12:60:00Z',
            '2026-06-15T12:00:60Z',
            '2026-6-15T12:00:00Z',
            '2026-06-15t12:00:00z',
            ' 2026-06-15T12:00:00Z',
            '2026-06-15T12:00:00Z ',
            '2026-06-15T12:00:00+0000'
        )) {
            $f = New-TrustFieldsVariant -BaseFields $baseFields -SetField 'issuedAt' -SetValue $badTs
            [void]$timestampCases.Add(@{ Name = "issuedAt '$badTs'"; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields $f); Reason = 'config_invalid_timestamp' })
            $f2 = New-TrustFieldsVariant -BaseFields $baseFields -SetField 'expiresAt' -SetValue $badTs
            [void]$timestampCases.Add(@{ Name = "expiresAt '$badTs'"; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields $f2); Reason = 'config_invalid_timestamp' })
        }
        foreach ($badType in @(123, $true, $null, @('2026-06-15T12:00:00Z'))) {
            $badTypeLabel = 'unknown'
            if ($badType -is [array]) { $badTypeLabel = 'array' }
            elseif ($null -eq $badType) { $badTypeLabel = 'null' }
            else { $badTypeLabel = $badType.GetType().Name }
            $f = New-TrustFieldsVariant -BaseFields $baseFields -SetField 'issuedAt' -SetValue $badType
            [void]$timestampCases.Add(@{ Name = "issuedAt wrong type $badTypeLabel"; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields $f); Reason = 'config_wrong_type' })
            $f2 = New-TrustFieldsVariant -BaseFields $baseFields -SetField 'expiresAt' -SetValue $badType
            [void]$timestampCases.Add(@{ Name = "expiresAt wrong type $badTypeLabel"; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields $f2); Reason = 'config_wrong_type' })
        }
        Test-TrustConfigRejectCases -Category 'timestamp strict format/type matrix' -Cases $timestampCases.ToArray() -VerifyKey $pubKey -NowUtc $fixedNow

        # ---- Caller identity, SID, path, hash, array validation matrices ----
        $identityCases = New-Object 'System.Collections.Generic.List[object]'
        foreach ($ic in @(
            @{ Name = 'identity number'; Value = 123; Reason = 'config_wrong_type' },
            @{ Name = 'identity no backslash'; Value = 'singlepart'; Reason = 'config_invalid_identity' },
            @{ Name = 'identity slash'; Value = 'DOM/user'; Reason = 'config_invalid_identity' },
            @{ Name = 'identity leading space'; Value = ' DOM\user'; Reason = 'config_invalid_identity' },
            @{ Name = 'identity trailing space'; Value = 'DOM\user '; Reason = 'config_invalid_identity' },
            @{ Name = 'identity empty domain'; Value = '\user'; Reason = 'config_invalid_identity' },
            @{ Name = 'identity empty user'; Value = 'DOM\'; Reason = 'config_invalid_identity' },
            @{ Name = 'identity tab'; Value = ("DOM\`tuser"); Reason = 'config_invalid_identity' },
            @{ Name = 'identity too long'; Value = (('a' * 250) + '\' + ('b' * 10)); Reason = 'config_invalid_identity' }
        )) {
            $f = New-TrustFieldsVariant -BaseFields $baseFields -SetField 'expectedCallerIdentity' -SetValue $ic.Value
            [void]$identityCases.Add(@{ Name = $ic.Name; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields $f); Reason = $ic.Reason })
        }
        Test-TrustConfigRejectCases -Category 'caller identity validation' -Cases $identityCases.ToArray() -VerifyKey $pubKey -NowUtc $fixedNow

        $sidCases = New-Object 'System.Collections.Generic.List[object]'
        foreach ($sc in @(
            @{ Name = 'user SID number'; Value = 123; Reason = 'config_invalid_sid' },
            @{ Name = 'user SID lowercase prefix'; Value = 's-1-5-21-1-2-3-1001'; Reason = 'config_invalid_sid' },
            @{ Name = 'user SID leading zero authority'; Value = 'S-1-05-21-1-2-3-1001'; Reason = 'config_invalid_sid' },
            @{ Name = 'user SID whitespace'; Value = 'S-1-5-21-1-2-3-1001 '; Reason = 'config_invalid_sid' },
            @{ Name = 'user SID wrong prefix'; Value = 'X-1-5-21-1-2-3-1001'; Reason = 'config_invalid_sid' }
        )) {
            $f = New-TrustFieldsVariant -BaseFields $baseFields -SetField 'expectedUserSid' -SetValue $sc.Value
            [void]$sidCases.Add(@{ Name = $sc.Name; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields $f); Reason = $sc.Reason })
        }
        $tooManySids = New-Object 'System.Collections.Generic.List[string]'
        for ($i = 0; $i -lt 1025; $i++) { [void]$tooManySids.Add("S-1-5-21-1-2-3-$((10000 + $i))") }
        foreach ($cc in @(
            @{ Name = 'capability SIDs string'; Value = 'S-1-5-21-1-2-3-1'; Reason = 'config_wrong_type' },
            @{ Name = 'capability SIDs empty array'; Value = [string[]]@(); Reason = 'config_invalid_sid' },
            @{ Name = 'capability SIDs duplicate'; Value = [string[]]@('S-1-5-21-1-2-3-1','S-1-5-21-1-2-3-1'); Reason = 'config_duplicate_sid' },
            @{ Name = 'capability SIDs non-string item'; Value = @('S-1-5-21-1-2-3-1', 123); Reason = 'config_invalid_sid' },
            @{ Name = 'capability SIDs nested array item'; Value = @('S-1-5-21-1-2-3-1', @('x')); Reason = 'config_invalid_sid' },
            @{ Name = 'capability SIDs over maximum'; Value = $tooManySids.ToArray(); Reason = 'config_invalid_sid' }
        )) {
            $f = New-TrustFieldsVariant -BaseFields $baseFields -SetField 'expectedCapabilitySids' -SetValue $cc.Value
            [void]$sidCases.Add(@{ Name = $cc.Name; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields $f); Reason = $cc.Reason })
        }
        foreach ($ac in @(
            @{ Name = 'admin groups string'; Value = 'S-1-5-32-544'; Reason = 'config_wrong_type' },
            @{ Name = 'admin groups empty array'; Value = [string[]]@(); Reason = 'config_invalid_sid' },
            @{ Name = 'admin groups duplicate'; Value = [string[]]@('S-1-5-32-544','S-1-5-32-544'); Reason = 'config_duplicate_sid' },
            @{ Name = 'admin groups invalid SID'; Value = [string[]]@('S-1-5-32-544','not-a-sid'); Reason = 'config_invalid_sid' }
        )) {
            $f = New-TrustFieldsVariant -BaseFields $baseFields -SetField 'expectedAdminGroupSids' -SetValue $ac.Value
            [void]$sidCases.Add(@{ Name = $ac.Name; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields $f); Reason = $ac.Reason })
        }
        foreach ($intc in @(
            @{ Name = 'integrity SID number'; Value = 123 },
            @{ Name = 'integrity SID invalid'; Value = 'S-1-16-invalid' }
        )) {
            $f = New-TrustFieldsVariant -BaseFields $baseFields -SetField 'expectedIntegritySid' -SetValue $intc.Value
            [void]$sidCases.Add(@{ Name = $intc.Name; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields $f); Reason = 'config_invalid_sid' })
        }
        Test-TrustConfigRejectCases -Category 'SID/array validation' -Cases $sidCases.ToArray() -VerifyKey $pubKey -NowUtc $fixedNow

        $pathCases = New-Object 'System.Collections.Generic.List[object]'
        foreach ($pc in @(
            @{ Name = 'path number'; Value = 123; Reason = 'config_wrong_type' },
            @{ Name = 'path empty'; Value = ''; Reason = 'config_wrong_type' },
            @{ Name = 'path whitespace'; Value = '   '; Reason = 'config_wrong_type' },
            @{ Name = 'path relative'; Value = 'relative\file.json'; Reason = 'config_disallowed_path' },
            @{ Name = 'path forward slash'; Value = 'C:/absolute/file.json'; Reason = 'config_disallowed_path' },
            @{ Name = 'path parent traversal'; Value = 'C:\foo\..\bar.json'; Reason = 'config_disallowed_path' },
            @{ Name = 'path UNC'; Value = '\\server\share\file.json'; Reason = 'config_disallowed_path' },
            @{ Name = 'path alternate data stream'; Value = 'C:\foo:stream'; Reason = 'config_disallowed_path' },
            @{ Name = 'path wildcard'; Value = 'C:\foo\*.json'; Reason = 'config_disallowed_path' },
            @{ Name = 'path question wildcard'; Value = 'C:\foo?bar.json'; Reason = 'config_disallowed_path' },
            @{ Name = 'path leading space'; Value = ' C:\foo\bar.json'; Reason = 'config_disallowed_path' },
            @{ Name = 'path missing file'; Value = (Join-Path $WorkDir 'does-not-exist.json'); Reason = 'config_path_not_found' },
            @{ Name = 'path is directory'; Value = $WorkDir; Reason = 'config_path_not_found' }
        )) {
            $f = New-TrustFieldsVariant -BaseFields $baseFields -SetField 'capabilityInventoryPath' -SetValue $pc.Value
            [void]$pathCases.Add(@{ Name = $pc.Name; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields $f); Reason = $pc.Reason })
        }
        Test-TrustConfigRejectCases -Category 'inventory path validation' -Cases $pathCases.ToArray() -VerifyKey $pubKey -NowUtc $fixedNow

        $hashCases = New-Object 'System.Collections.Generic.List[object]'
        foreach ($hashField in @('expectedRawInventoryHash','expectedSortedInventoryHash','manifestCanonicalHash')) {
            foreach ($hc in @(
                @{ Name = 'number'; Value = 123 },
                @{ Name = '63 chars'; Value = ('a' * 63) },
                @{ Name = '65 chars'; Value = ('a' * 65) },
                @{ Name = 'nonhex'; Value = ('g' * 64) },
                @{ Name = 'whitespace'; Value = (' ' + ('a' * 63)) }
            )) {
                $f = New-TrustFieldsVariant -BaseFields $baseFields -SetField $hashField -SetValue $hc.Value
                [void]$hashCases.Add(@{ Name = "$hashField $($hc.Name)"; Bytes = (ConvertTo-TrustConfigJsonBytes -Fields $f); Reason = 'config_invalid_hash' })
            }
        }
        Test-TrustConfigRejectCases -Category 'hash validation' -Cases $hashCases.ToArray() -VerifyKey $pubKey -NowUtc $fixedNow

        $upperHashFields = New-TrustFieldsVariant -BaseFields $baseFields -SetField 'expectedRawInventoryHash' -SetValue ('A' * 64)
        $upperHashFields['expectedSortedInventoryHash'] = 'B' * 64
        $upperHashFields['manifestCanonicalHash'] = 'C' * 64
        $upperSigned = ConvertTo-P36SyntheticSignedConfig -Fields $upperHashFields -SigningKey $rsa
        $upperResult = Get-P36PrivateConfigFromBytes -Bytes ([byte[]]$upperSigned.Bytes) -VerifyKey $pubKey -NowUtc $fixedNow
        Write-TestResult 'B config uppercase hex hashes validated and preserved exactly' ($upperResult.Ok -and $upperResult.Config['expectedRawInventoryHash'] -ceq ('A' * 64)) ("Ok=$($upperResult.Ok) Reason=$($upperResult.Reason)")

        # ---- Signature failure matrix ----
        $signatureCases = New-Object 'System.Collections.Generic.List[object]'
        [void]$signatureCases.Add(@{ Name = 'signature number'; Bytes = (ConvertTo-TrustUtf8Bytes -Text $baseSignedJson.Replace('"signature":"' + $baseSigned.Signature + '"', '"signature":123')); Reason = 'config_invalid_signature' })
        [void]$signatureCases.Add(@{ Name = 'signature empty'; Bytes = (ConvertTo-TrustUtf8Bytes -Text $baseSignedJson.Replace($baseSigned.Signature, '')); Reason = 'config_invalid_signature' })
        [void]$signatureCases.Add(@{ Name = 'signature non-base64'; Bytes = (ConvertTo-TrustUtf8Bytes -Text $baseSignedJson.Replace($baseSigned.Signature, '!!!!')); Reason = 'config_invalid_signature' })
        [void]$signatureCases.Add(@{ Name = 'signature whitespace'; Bytes = (ConvertTo-TrustUtf8Bytes -Text $baseSignedJson.Replace($baseSigned.Signature, (' ' + $baseSigned.Signature.Substring(1)))); Reason = 'config_invalid_signature' })
        [void]$signatureCases.Add(@{ Name = 'signature too short'; Bytes = (ConvertTo-TrustUtf8Bytes -Text $baseSignedJson.Replace($baseSigned.Signature, 'AAAA')); Reason = 'config_signature_invalid' })
        $zeroSig = [Convert]::ToBase64String((New-Object byte[] 256))
        [void]$signatureCases.Add(@{ Name = 'signature all-zero valid length'; Bytes = (ConvertTo-TrustUtf8Bytes -Text $baseSignedJson.Replace($baseSigned.Signature, $zeroSig)); Reason = 'config_signature_invalid' })
        $tamperedIdentityJson = $baseSignedJson.Replace('SYNTH\\p36user', 'SYNTH\\p36useX')
        [void]$signatureCases.Add(@{ Name = 'tampered identity'; Bytes = (ConvertTo-TrustUtf8Bytes -Text $tamperedIdentityJson); Reason = 'config_signature_invalid' })
        $wrongKeySigBytes = $rsaOther.SignData($baseSigned.CanonicalBytes, [System.Security.Cryptography.HashAlgorithmName]::SHA256, [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
        $wrongKeyJson = $baseSignedJson.Replace($baseSigned.Signature, [Convert]::ToBase64String($wrongKeySigBytes))
        [void]$signatureCases.Add(@{ Name = 'signed by wrong key'; Bytes = (ConvertTo-TrustUtf8Bytes -Text $wrongKeyJson); Reason = 'config_signature_invalid' })
        Test-TrustConfigRejectCases -Category 'signature validation' -Cases $signatureCases.ToArray() -VerifyKey $pubKey -NowUtc $fixedNow

        # ---- Freshness and validity interval boundaries ----
        $freshCases = @(
            @{ Name = 'exact issuedAt future skew 300s accepted'; Issued = $fixedNow.AddSeconds(300); Expires = $fixedNow.AddSeconds(3600); ExpectOk = $true; Reason = 'OK' },
            @{ Name = 'issuedAt future skew 301s rejected'; Issued = $fixedNow.AddSeconds(301); Expires = $fixedNow.AddSeconds(3600); ExpectOk = $false; Reason = 'config_issued_in_future' },
            @{ Name = 'expiresAt one second in future accepted'; Issued = $fixedNow.AddSeconds(-60); Expires = $fixedNow.AddSeconds(1); ExpectOk = $true; Reason = 'OK' },
            @{ Name = 'expiresAt exactly now rejected'; Issued = $fixedNow.AddSeconds(-60); Expires = $fixedNow; ExpectOk = $false; Reason = 'config_expired' },
            @{ Name = 'expiresAt one second in past rejected'; Issued = $fixedNow.AddSeconds(-60); Expires = $fixedNow.AddSeconds(-1); ExpectOk = $false; Reason = 'config_expired' },
            @{ Name = 'expiresAt equal issuedAt rejected'; Issued = $fixedNow.AddSeconds(-60); Expires = $fixedNow.AddSeconds(-60); ExpectOk = $false; Reason = 'config_invalid_validity_interval' },
            @{ Name = 'expiresAt before issuedAt rejected'; Issued = $fixedNow.AddSeconds(-60); Expires = $fixedNow.AddSeconds(-120); ExpectOk = $false; Reason = 'config_invalid_validity_interval' },
            @{ Name = 'validity exactly 30 days accepted'; Issued = $fixedNow.AddSeconds(-60); Expires = $fixedNow.AddSeconds(-60).AddDays(30); ExpectOk = $true; Reason = 'OK' },
            @{ Name = 'validity 30 days plus one second rejected'; Issued = $fixedNow.AddSeconds(-60); Expires = $fixedNow.AddSeconds(-60).AddDays(30).AddSeconds(1); ExpectOk = $false; Reason = 'config_validity_too_long' }
        )
        $freshFailures = New-Object 'System.Collections.Generic.List[string]'
        foreach ($fc in $freshCases) {
            $f = New-TrustConfigFields -InventoryPath $invPath -IssuedAt $fc.Issued -ExpiresAt $fc.Expires
            $signed = ConvertTo-P36SyntheticSignedConfig -Fields $f -SigningKey $rsa
            $res = Get-P36PrivateConfigFromBytes -Bytes ([byte[]]$signed.Bytes) -VerifyKey $pubKey -NowUtc $fixedNow
            if (($res.Ok -ne $fc.ExpectOk) -or ($res.Reason -cne $fc.Reason)) {
                [void]$freshFailures.Add("$($fc.Name): Ok=$($res.Ok) Reason=$($res.Reason) ExpectedOk=$($fc.ExpectOk) ExpectedReason=$($fc.Reason)")
            }
        }
        Write-TestResult "B freshness/expiry exact boundaries ($($freshCases.Count) cases)" ($freshFailures.Count -eq 0) ($freshFailures -join '; ')

        # Signature verification must precede freshness checks (no reason oracle before signature).
        $expiredFields = New-TrustConfigFields -InventoryPath $invPath -IssuedAt $fixedNow.AddSeconds(-7200) -ExpiresAt $fixedNow.AddSeconds(-3600)
        $expiredSigned = ConvertTo-P36SyntheticSignedConfig -Fields $expiredFields -SigningKey $rsa
        $expiredJson = [System.Text.Encoding]::UTF8.GetString([byte[]]$expiredSigned.Bytes)
        $expiredBadSigJson = $expiredJson.Replace($expiredSigned.Signature, $zeroSig)
        $expiredBadSigResult = Get-P36PrivateConfigFromBytes -Bytes ((New-Object System.Text.UTF8Encoding($false)).GetBytes($expiredBadSigJson)) -VerifyKey $pubKey -NowUtc $fixedNow
        Write-TestResult 'B expired config with invalid signature reports signature failure first' (-not $expiredBadSigResult.Ok -and $expiredBadSigResult.Reason -ceq 'config_signature_invalid') ("Ok=$($expiredBadSigResult.Ok) Reason=$($expiredBadSigResult.Reason)")

        # ---- Production trust anchor must remain unconfigured and non-overridable ----
        $anchorValue = $script:P36_PRODUCTION_PUBLIC_KEY_XML
        Write-TestResult 'B production trust anchor is null' ($null -eq $anchorValue) 'Anchor was not null'

        $getConfigCmd = Get-Command -Name Get-PrivateConfig -CommandType Function -ErrorAction SilentlyContinue
        $noParams = $false
        if ($null -ne $getConfigCmd) {
            $noParams = (@($getConfigCmd.Parameters.Keys).Count -eq 0)
        }
        Write-TestResult 'B production Get-PrivateConfig accepts no parameters' $noParams ("Parameters=$(if ($null -ne $getConfigCmd) { @($getConfigCmd.Parameters.Keys) -join ',' } else { 'missing' })")

        $savedEnvNames = @('P36_CONFIG_PATH','P36_PUBLIC_KEY_XML','P36_PRIVATE_CONFIG_PATH','P36_TRUST_ANCHOR','P36_PRIVATE_CONFIG_NOW_UTC','P36_CONFIG_NOW_UTC')
        $envSaved = @{}
        foreach ($en in $savedEnvNames) { $envSaved[$en] = [Environment]::GetEnvironmentVariable($en, 'Process') }
        try {
            [Environment]::SetEnvironmentVariable('P36_CONFIG_PATH', $invPath, 'Process')
            [Environment]::SetEnvironmentVariable('P36_PUBLIC_KEY_XML', $pubXml, 'Process')
            [Environment]::SetEnvironmentVariable('P36_PRIVATE_CONFIG_PATH', $invPath, 'Process')
            [Environment]::SetEnvironmentVariable('P36_TRUST_ANCHOR', $pubXml, 'Process')
            [Environment]::SetEnvironmentVariable('P36_PRIVATE_CONFIG_NOW_UTC', '2026-06-15T12:00:00Z', 'Process')
            [Environment]::SetEnvironmentVariable('P36_CONFIG_NOW_UTC', '2026-06-15T12:00:00Z', 'Process')
            $script:P36_CONFIG_REASON = 'OK'
            $prodConfig = $null
            try { $prodConfig = Get-PrivateConfig } catch { $prodConfig = $null }
            $envIgnored = ($null -eq $prodConfig) -and ($script:P36_CONFIG_REASON -ceq 'config_trust_anchor_unconfigured')
            Write-TestResult 'B production loader ignores environment trust/time/path overrides' $envIgnored ("ConfigNull=$($null -eq $prodConfig) Reason=$($script:P36_CONFIG_REASON)")
        } finally {
            foreach ($en in $savedEnvNames) { [Environment]::SetEnvironmentVariable($en, $envSaved[$en], 'Process') }
        }

        # Production parser source must not contain any embedded key material; the only
        # occurrence of the anchor assignment must stay null.
        $anchorMatches = [regex]::Matches($sharedText, '\$script:P36_PRODUCTION_PUBLIC_KEY_XML\s*=')
        $nullAssignments = [regex]::Matches($sharedText, '\$script:P36_PRODUCTION_PUBLIC_KEY_XML\s*=\s*\$null')
        $noKeyMaterial = -not ($sharedText -match '<RSAKeyValue|<Modulus>|<Exponent>')
        $anchorStaticOk = ($anchorMatches.Count -eq 1) -and ($nullAssignments.Count -eq 1) -and $noKeyMaterial
        Write-TestResult 'B production parser source has null anchor and no key material' $anchorStaticOk ("Assignments=$($anchorMatches.Count) Null=$($nullAssignments.Count) KeyMaterial=$([int](-not $noKeyMaterial))")

        $privateKeyRejected = $false
        try { $null = New-P36RsaFromPublicKeyXml -Xml $rsa.ToXmlString($true) } catch { $privateKeyRejected = $true }
        $emptyKeyRejected = $false
        try { $null = New-P36RsaFromPublicKeyXml -Xml '' } catch { $emptyKeyRejected = $true }
        Write-TestResult 'B trust anchor key loader rejects private/empty key XML' ($privateKeyRejected -and $emptyKeyRejected) ("PrivateRejected=$privateKeyRejected EmptyRejected=$emptyKeyRejected")

        # ---- Inventory parser hardening smoke tests ----
        $invGood = Get-CapabilitySidInventory -Path $invPath -ExpectedRawHash (Get-Sha256Hex -Bytes ([System.IO.File]::ReadAllBytes($invPath))) -ExpectedSortedHash ('0' * 64)
        Write-TestResult 'B inventory parser rejects structurally invalid inventory object' ($null -eq $invGood) 'Accepted {} as inventory'

        $syntheticInv = New-SyntheticCapabilityInventory -Path (Join-Path $WorkDir 'synthetic-inventory.json')
        $acceptedInv = Get-CapabilitySidInventory -Path $syntheticInv.Path -ExpectedRawHash $syntheticInv.RawHash -ExpectedSortedHash $syntheticInv.SortedHash
        $acceptedInvOk = ($null -ne $acceptedInv) -and (@($acceptedInv).Count -eq 141)
        Write-TestResult 'B inventory parser accepts valid inventory with matching hashes' $acceptedInvOk ("Count=$(if ($null -ne $acceptedInv) { @($acceptedInv).Count } else { 0 })")

        $badHashResults = @(
            Get-CapabilitySidInventory -Path $syntheticInv.Path -ExpectedRawHash '' -ExpectedSortedHash $syntheticInv.SortedHash
            Get-CapabilitySidInventory -Path $syntheticInv.Path -ExpectedRawHash $syntheticInv.RawHash -ExpectedSortedHash ''
            Get-CapabilitySidInventory -Path $syntheticInv.Path -ExpectedRawHash ('0' * 64) -ExpectedSortedHash $syntheticInv.SortedHash
            Get-CapabilitySidInventory -Path $syntheticInv.Path -ExpectedRawHash $syntheticInv.RawHash -ExpectedSortedHash ('0' * 64)
        )
        $badHashRejected = $true
        foreach ($r in $badHashResults) { if ($null -ne $r) { $badHashRejected = $false } }
        Write-TestResult 'B inventory parser rejects missing or mismatched expected hashes' $badHashRejected 'Accepted missing/mismatched expected hash'

        $dupInvPath = Join-Path $WorkDir 'dup-inventory.json'
        Write-Utf8NoBom -Path $dupInvPath -Text '{"workspace":"S-1-5-21-1-2-3-1","workspace":"S-1-5-21-1-2-3-2","readonly":"S-1-5-21-1-2-3-3","workspace_by_cwd":{},"writable_root_by_path":{}}'
        $dupInvHash = Get-Sha256Hex -Bytes ([System.IO.File]::ReadAllBytes($dupInvPath))
        $dupInvResult = Get-CapabilitySidInventory -Path $dupInvPath -ExpectedRawHash $dupInvHash -ExpectedSortedHash ('0' * 64)
        Write-TestResult 'B inventory parser rejects duplicate keys' ($null -eq $dupInvResult) 'Accepted duplicate-key inventory'
    } finally {
        if ($null -ne $pubKey) { try { $pubKey.Dispose() } catch { } }
        if ($null -ne $rsa) { try { $rsa.Dispose() } catch { } }
        if ($null -ne $rsaOther) { try { $rsaOther.Dispose() } catch { } }
    }
}

function Invoke-GroupJTrustIntegrationTests {
    param(
        [string]$PowerShellExe,
        $SyntheticSet,
        [string]$WorkDir
    )

    $configPath = $SyntheticSet.ConfigPath
    $originalBytes = [byte[]]$SyntheticSet.ConfigBytes
    $originalJson = [System.Text.Encoding]::UTF8.GetString($originalBytes)
    [System.IO.File]::WriteAllBytes($configPath, $originalBytes)

    # Build signed freshness-invalid and malformed variants.
    $fieldsClone = [ordered]@{}
    foreach ($k in @($SyntheticSet.Config.Keys)) { $fieldsClone[$k] = $SyntheticSet.Config[$k] }
    $now = [DateTime]::UtcNow
    $freshVariant = [ordered]@{}
    foreach ($k in @($fieldsClone.Keys)) { $freshVariant[$k] = $fieldsClone[$k] }
    $freshVariant['issuedAt'] = Get-P36UtcTimestampText -Value $now.AddSeconds(-7200)
    $freshVariant['expiresAt'] = Get-P36UtcTimestampText -Value $now.AddSeconds(-3600)
    $expiredSignedBytes = [byte[]](ConvertTo-P36SyntheticSignedConfig -Fields $freshVariant -SigningKey $SyntheticSet.SigningKey).Bytes

    $sigMatch = [regex]::Match($originalJson, '"signature":"[^"]+"')
    if (-not $sigMatch.Success) { throw 'Could not locate synthetic config signature' }
    $zeroSig = [Convert]::ToBase64String((New-Object byte[] 256))
    $badSigJson = $originalJson.Substring(0, $sigMatch.Index) + '"signature":"' + $zeroSig + '"' + $originalJson.Substring($sigMatch.Index + $sigMatch.Length)

    $missingFieldMatch = [regex]::Match($originalJson, '"expectedUserSid":"[^"]+",')
    if (-not $missingFieldMatch.Success) { throw 'Could not locate synthetic config expectedUserSid' }
    $missingFieldJson = $originalJson.Remove($missingFieldMatch.Index, $missingFieldMatch.Length)

    $unknownFieldJson = '{' + '"unexpectedField":true,' + $originalJson.Substring(1)

    $bomBytes = New-Object 'System.Collections.Generic.List[byte]'
    [void]$bomBytes.Add(0xEF); [void]$bomBytes.Add(0xBB); [void]$bomBytes.Add(0xBF)
    foreach ($b in $originalBytes) { [void]$bomBytes.Add($b) }

    $enc = New-Object System.Text.UTF8Encoding($false)
    $zeroBytes = New-Object byte[] 0
    $cases = @(
        @{ Name = 'missing configuration file'; Action = 'delete'; Bytes = $null; Reason = 'config_missing' },
        @{ Name = 'empty configuration file'; Action = 'write'; Bytes = $zeroBytes; Reason = 'config_empty' },
        @{ Name = 'duplicate JSON key'; Action = 'write'; Bytes = $enc.GetBytes('{"version":1,"version":1}'); Reason = 'config_duplicate_key' },
        @{ Name = 'UTF-8 BOM'; Action = 'write'; Bytes = $bomBytes.ToArray(); Reason = 'config_invalid_encoding' },
        @{ Name = 'invalid signature'; Action = 'write'; Bytes = $enc.GetBytes($badSigJson); Reason = 'config_signature_invalid' },
        @{ Name = 'expired signed config'; Action = 'write'; Bytes = $expiredSignedBytes; Reason = 'config_expired' },
        @{ Name = 'missing required field'; Action = 'write'; Bytes = $enc.GetBytes($missingFieldJson); Reason = 'config_missing_field' },
        @{ Name = 'unknown field'; Action = 'write'; Bytes = $enc.GetBytes($unknownFieldJson); Reason = 'config_unknown_field' }
    )

    $traceRoot = Join-Path $WorkDir 'trace-j-config'
    if (Test-Path -LiteralPath $traceRoot) { Remove-Item -LiteralPath $traceRoot -Recurse -Force }
    New-Item -ItemType Directory -Path $traceRoot -Force | Out-Null

    try {
        foreach ($case in $cases) {
            foreach ($mode in @('Parent','Child')) {
                $errs = New-Object 'System.Collections.Generic.List[string]'
                $callTracePath = Join-Path $traceRoot ("calls-" + [guid]::NewGuid().ToString('N') + '.txt')
                try {
                    if ($case.Action -eq 'delete') {
                        if (Test-Path -LiteralPath $configPath) { Remove-Item -LiteralPath $configPath -Force }
                    } else {
                        [System.IO.File]::WriteAllBytes($configPath, [byte[]]$case.Bytes)
                    }
                    $run = Invoke-SyntheticLauncherProcess -PowerShellExe $PowerShellExe -LauncherPath $SyntheticSet.LauncherPath -Mode $mode -BatchNumber 1 -Scenario '' -CallTrace $callTracePath -TimeoutSeconds 120
                    $combined = $run.StdOut + "`n" + $run.StdErr
                    if ($run.TimedOut) { [void]$errs.Add('timed out') }
                    if ($run.ExitCode -eq 0) { [void]$errs.Add('exit=0') }
                    if ($mode -eq 'Parent') {
                        if (-not $combined.Contains("P36_PARENT_PREFLIGHT|status=FAIL|reason=$($case.Reason)")) { [void]$errs.Add("missing parent config failure reason $($case.Reason): $combined") }
                        if ($combined.Contains('P36_PARENT_PREFLIGHT|status=OK')) { [void]$errs.Add('parent preflight reported OK') }
                        if ($combined.Contains('PARENT_BATCH_START')) { [void]$errs.Add('parent started batch') }
                    } else {
                        if (-not ($combined.Contains('"type":"P36_CHILD_PREFLIGHT"') -and $combined.Contains('"status":"FAIL"') -and $combined.Contains("`"reason`":`"$($case.Reason)`""))) { [void]$errs.Add("missing child config failure reason $($case.Reason): $combined") }
                        if ($combined.Contains('"status":"OK"')) { [void]$errs.Add('child preflight reported OK') }
                    }
                    $traceExists = Test-Path -LiteralPath $callTracePath
                    $traceLength = if ($traceExists) { (Get-Item -LiteralPath $callTracePath).Length } else { 0 }
                    if ($traceLength -ne 0) {
                        $calls = [System.IO.File]::ReadAllText($callTracePath)
                        [void]$errs.Add("native-like interop calls reached on invalid config: $($calls -replace "`r?`n", ',')")
                    }
                } catch {
                    [void]$errs.Add("exception: $($_.Exception.Message)")
                }
                Write-TestResult "J invalid config blocks $mode before native operations: $($case.Name)" ($errs.Count -eq 0) ($errs -join '; ')
            }
        }
    } finally {
        [System.IO.File]::WriteAllBytes($configPath, $originalBytes)
    }
}
