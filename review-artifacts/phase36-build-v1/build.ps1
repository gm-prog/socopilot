# build.ps1 — Deterministic packaging procedure for Phase 3.6 launcher
# Run from the build directory: powershell -File build.ps1
# Output: launcher.ps1 (compressed, self-contained, integrity-guarded)
#
# Package format version 2 (magic "P36PKG2"):
#   Magic: "P36PKG2" (7 bytes)
#   Version: 2 (1 byte)
#   Component count: uint32 LE (4 bytes), must be exactly 6
#   For each component (in fixed order):
#     Name length: uint32 LE (4 bytes)
#     Name: UTF-8 bytes
#     Data length: uint32 LE (4 bytes)
#     Data: raw bytes
#   SHA-256 covers the entire uncompressed package (magic through last data byte).
#   No trailing bytes are permitted.
#
# Component order (fixed, deterministic):
#   1. interop.cs
#   2. json-strict-parser.ps1
#   3. shared-capability-parser.ps1
#   4. manifest.json
#   5. parent-source.ps1
#   6. child-source.ps1
#
# Compression: GZip
# Hash: SHA-256
# Encoding: UTF-8 (no BOM) for text components and launcher output

param(
    [string]$OutputFile = "launcher.ps1"
)

$ErrorActionPreference = 'Stop'

$buildDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $buildDir

$componentList = @(
    @{ Name = "interop.cs"; Path = (Join-Path $buildDir "interop.cs") },
    @{ Name = "json-strict-parser.ps1"; Path = (Join-Path $buildDir "json-strict-parser.ps1") },
    @{ Name = "shared-capability-parser.ps1"; Path = (Join-Path $buildDir "shared-capability-parser.ps1") },
    @{ Name = "manifest.json"; Path = (Join-Path $buildDir "manifest.json") },
    @{ Name = "parent-source.ps1"; Path = (Join-Path $buildDir "parent-source.ps1") },
    @{ Name = "child-source.ps1"; Path = (Join-Path $buildDir "child-source.ps1") }
)

$componentData = @()
foreach ($comp in $componentList) {
    if (-not (Test-Path -LiteralPath $comp.Path)) {
        throw "Missing component file: $($comp.Path)"
    }
    $bytes = [System.IO.File]::ReadAllBytes($comp.Path)
    $componentData += @{ Name = $comp.Name; Bytes = $bytes }
}

$ms = New-Object System.IO.MemoryStream
$bw = New-Object System.IO.BinaryWriter($ms, [System.Text.Encoding]::UTF8)

$bw.Write([System.Text.Encoding]::ASCII.GetBytes("P36PKG2"))
$bw.Write([byte]2)
$bw.Write([uint32]$componentData.Count)

foreach ($comp in $componentData) {
    $nameBytes = [System.Text.Encoding]::UTF8.GetBytes($comp.Name)
    $bw.Write([uint32]$nameBytes.Length)
    $bw.Write($nameBytes)
    $bw.Write([uint32]$comp.Bytes.Length)
    $bw.Write($comp.Bytes)
}

$bw.Flush()
$packageBytes = $ms.ToArray()
$bw.Close()
$ms.Close()

$sha = [System.Security.Cryptography.SHA256]::Create()
$hashBytes = $sha.ComputeHash($packageBytes)
$hashHex = [System.BitConverter]::ToString($hashBytes).Replace("-", "").ToLower()

$ms2 = New-Object System.IO.MemoryStream
$gz = New-Object System.IO.Compression.GZipStream($ms2, [System.IO.Compression.CompressionMode]::Compress)
$gz.Write($packageBytes, 0, $packageBytes.Length)
$gz.Close()
$compressedBytes = $ms2.ToArray()
$ms2.Close()

$b64 = [System.Convert]::ToBase64String($compressedBytes)

$launcherTemplate = @'
# launcher.ps1 — Phase 3.6 self-contained compressed launcher
# Integrity guard: SHA-256 over complete uncompressed package before script-block creation.
# DO NOT EDIT THE PAYLOAD MANUALLY.
#
# Package format: P36PKG2 (magic 7 bytes + version 2 byte + component count uint32 LE +
#   for each component: name length uint32 LE + name UTF-8 + data length uint32 LE + data bytes)
# Hash: SHA-256 over entire uncompressed package bytes.
# Components (fixed order): interop.cs, json-strict-parser.ps1, shared-capability-parser.ps1,
#   manifest.json, parent-source.ps1, child-source.ps1
# Threat model: embedded hash protects against accidental/partial corruption only.
# It is NOT a digital signature and does not protect against an attacker who can
# replace both the payload and the embedded expected hash.

param(
    [ValidateSet("Parent","Child")]
    [string]$Mode = "Parent",
    [int]$BatchNumber = 0
)

$ErrorActionPreference = 'Stop'

# ---- Embedded expected hash ----
$expectedHash = "HASH_PLACEHOLDER"

# ---- Embedded compressed payload (base64) ----
$payloadBase64 = "PAYLOAD_PLACEHOLDER"

function Fail-P36Integrity {
    param([string]$Reason)
    [Console]::Error.WriteLine("INTEGRITY FAILURE: " + $Reason)
    exit 1
}

# ---- Integrity guard ----
try {
    $compressedBytes = [System.Convert]::FromBase64String($payloadBase64)
} catch {
    Fail-P36Integrity 'invalid_payload_encoding'
}

try {
    $ms = New-Object System.IO.MemoryStream(,$compressedBytes)
    $gz = New-Object System.IO.Compression.GZipStream($ms, [System.IO.Compression.CompressionMode]::Decompress)
    $decompressedMs = New-Object System.IO.MemoryStream
    $gz.CopyTo($decompressedMs)
    $gz.Close()
    $ms.Close()
    $packageBytes = $decompressedMs.ToArray()
    $decompressedMs.Close()
} catch {
    Fail-P36Integrity 'invalid_compressed_payload'
}

$sha = [System.Security.Cryptography.SHA256]::Create()
$computedHashBytes = $sha.ComputeHash($packageBytes)
$computedHash = [System.BitConverter]::ToString($computedHashBytes).Replace("-", "").ToLower()
if ($computedHash -ne $expectedHash) {
    Fail-P36Integrity 'hash_mismatch'
}

# Parse package container
$reader = New-Object System.IO.BinaryReader((New-Object System.IO.MemoryStream(,$packageBytes)))

$magic = $reader.ReadBytes(7)
if ($magic.Length -ne 7) { Fail-P36Integrity 'truncated_magic' }
if ([System.Text.Encoding]::ASCII.GetString($magic) -ne "P36PKG2") {
    Fail-P36Integrity 'invalid_package_magic_or_version'
}

if ($reader.BaseStream.Position -ge $reader.BaseStream.Length) { Fail-P36Integrity 'truncated_version' }
$version = $reader.ReadByte()
if ($version -ne 2) {
    Fail-P36Integrity 'unsupported_package_version'
}

if ($reader.BaseStream.Position + 4 -gt $reader.BaseStream.Length) { Fail-P36Integrity 'truncated_component_count' }
$compCount = $reader.ReadUInt32()
if ($compCount -ne 6) {
    Fail-P36Integrity 'invalid_component_count'
}

$expectedNames = @("interop.cs","json-strict-parser.ps1","shared-capability-parser.ps1","manifest.json","parent-source.ps1","child-source.ps1")
$strictUtf8 = New-Object System.Text.UTF8Encoding($false, $true)
$components = @{}
for ($i = 0; $i -lt $compCount; $i++) {
    if ($reader.BaseStream.Position + 4 -gt $reader.BaseStream.Length) { Fail-P36Integrity 'truncated_component_header' }
    $nameLen = $reader.ReadUInt32()
    if ($nameLen -eq 0 -or $nameLen -gt 256) {
        Fail-P36Integrity 'invalid_component_name_length'
    }
    if ($reader.BaseStream.Position + $nameLen -gt $reader.BaseStream.Length) { Fail-P36Integrity 'truncated_component_name' }
    $nameBytes = $reader.ReadBytes([int]$nameLen)
    if ($nameBytes.Length -ne $nameLen) { Fail-P36Integrity 'truncated_component_name' }
    try {
        $compName = $strictUtf8.GetString($nameBytes)
    } catch {
        Fail-P36Integrity 'invalid_component_name_encoding'
    }
    if ($components.ContainsKey($compName)) { Fail-P36Integrity 'duplicate_component_name' }
    if ($compName -cne $expectedNames[$i]) { Fail-P36Integrity 'invalid_component_name_or_order' }
    if ($reader.BaseStream.Position + 4 -gt $reader.BaseStream.Length) { Fail-P36Integrity 'truncated_component_header' }
    $dataLen = $reader.ReadUInt32()
    if ($dataLen -gt 104857600) {
        Fail-P36Integrity 'invalid_component_data_length'
    }
    if ($reader.BaseStream.Position + $dataLen -gt $reader.BaseStream.Length) { Fail-P36Integrity 'truncated_component_data' }
    $compData = $reader.ReadBytes([int]$dataLen)
    if ($compData.Length -ne $dataLen) { Fail-P36Integrity 'truncated_component_data' }
    $components[$compName] = $compData
}

if ($reader.BaseStream.Position -ne $reader.BaseStream.Length) {
    Fail-P36Integrity 'trailing_bytes'
}
$reader.Close()

# Decode text components with strict UTF-8 (no replacement fallback)
try {
    $interopSource = $strictUtf8.GetString($components["interop.cs"])
    $strictParserSource = $strictUtf8.GetString($components["json-strict-parser.ps1"])
    $sharedParserSource = $strictUtf8.GetString($components["shared-capability-parser.ps1"])
    $manifestJson = $strictUtf8.GetString($components["manifest.json"])
    $parentSource = $strictUtf8.GetString($components["parent-source.ps1"])
    $childSource = $strictUtf8.GetString($components["child-source.ps1"])
} catch {
    Fail-P36Integrity 'invalid_component_text_encoding'
}

# Load interop, strict parser and shared parser into current scope.
try {
    Add-Type -TypeDefinition $interopSource -Language CSharp -ErrorAction Stop
    . ([scriptblock]::Create($strictParserSource))
    . ([scriptblock]::Create($sharedParserSource))
} catch {
    Write-Error 'LAUNCHER LOAD FAILURE'
    exit 1
}

# Validate mode and dispatch
if ($Mode -eq "Parent") {
    if ($BatchNumber -ne 0) {
        Write-Error "INVALID INVOCATION: BatchNumber must be 0 in Parent mode"
        exit 1
    }
    $sb = [scriptblock]::Create($parentSource)
    & $sb -LauncherPath $PSCommandPath -PackageManifestJson $manifestJson -PackageStrictJsonParserSource $strictParserSource -PackageSharedParserSource $sharedParserSource
} elseif ($Mode -eq "Child") {
    if ($BatchNumber -lt 1 -or $BatchNumber -gt 6) {
        Write-Error "INVALID INVOCATION: BatchNumber must be 1-6 in Child mode"
        exit 1
    }
    $sb = [scriptblock]::Create($childSource)
    & $sb -BatchNumber $BatchNumber -LauncherPath $PSCommandPath -PackageManifestJson $manifestJson -PackageStrictJsonParserSource $strictParserSource -PackageSharedParserSource $sharedParserSource
} else {
    Write-Error "INVALID INVOCATION: unknown mode $Mode"
    exit 1
}
'@

$launcherContent = $launcherTemplate.Replace("HASH_PLACEHOLDER", $hashHex).Replace("PAYLOAD_PLACEHOLDER", $b64)

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $buildDir $OutputFile), $launcherContent, $utf8NoBom)

Write-Output "Build complete."
Write-Output "Package format: P36PKG2 v2"
Write-Output "Package components: $($componentData.Count)"
Write-Output "Package size: $($packageBytes.Length) bytes"
Write-Output "SHA-256: $hashHex"
Write-Output "Compressed: $($compressedBytes.Length) bytes"
Write-Output "Base64: $($b64.Length) chars"
Write-Output "Launcher: $OutputFile"
