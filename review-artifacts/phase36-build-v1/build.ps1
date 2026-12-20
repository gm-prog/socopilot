# build.ps1 — Deterministic packaging procedure for Phase 3.6 launcher
# Run from the build directory: powershell -File build.ps1
# Output: launcher.ps1 (compressed, self-contained, integrity-guarded)
#
# Package format (P36PKG1):
#   Magic: "P36PKG1" (7 bytes)
#   Version: 1 (1 byte)
#   Component count: uint32 LE (4 bytes)
#   For each component (in fixed order):
#     Name length: uint32 LE (4 bytes)
#     Name: UTF-8 bytes
#     Data length: uint32 LE (4 bytes)
#     Data: raw bytes
#   SHA-256 covers the entire uncompressed package (magic through last data byte).
#
# Component order (fixed, deterministic):
#   1. interop.cs
#   2. shared-capability-parser.ps1
#   3. manifest.json
#   4. parent-source.ps1
#   5. child-source.ps1
#
# Compression: GZip
# Hash: SHA-256
# Encoding: UTF-8 (no BOM) for text components

param(
    [string]$OutputFile = "launcher.ps1"
)

$ErrorActionPreference = 'Stop'

$buildDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $buildDir

# Component definitions (name, file path) in fixed order
$componentList = @(
    @{ Name = "interop.cs"; Path = (Join-Path $buildDir "interop.cs") },
    @{ Name = "shared-capability-parser.ps1"; Path = (Join-Path $buildDir "shared-capability-parser.ps1") },
    @{ Name = "manifest.json"; Path = (Join-Path $buildDir "manifest.json") },
    @{ Name = "parent-source.ps1"; Path = (Join-Path $buildDir "parent-source.ps1") },
    @{ Name = "child-source.ps1"; Path = (Join-Path $buildDir "child-source.ps1") }
)

# Read all component bytes
$componentData = @()
foreach ($comp in $componentList) {
    if (-not (Test-Path -LiteralPath $comp.Path)) {
        throw "Missing component file: $($comp.Path)"
    }
    $bytes = [System.IO.File]::ReadAllBytes($comp.Path)
    $componentData += @{ Name = $comp.Name; Bytes = $bytes }
}

# Build the deterministic package in memory
$ms = New-Object System.IO.MemoryStream
$bw = New-Object System.IO.BinaryWriter($ms, [System.Text.Encoding]::UTF8)

# Magic
$magicBytes = [System.Text.Encoding]::ASCII.GetBytes("P36PKG1")
$bw.Write($magicBytes)

# Version
$bw.Write([byte]1)

# Component count
$bw.Write([uint32]$componentData.Count)

# Components in fixed order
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

# Compute SHA-256 over the complete uncompressed package
$sha = [System.Security.Cryptography.SHA256]::Create()
$hashBytes = $sha.ComputeHash($packageBytes)
$hashHex = [System.BitConverter]::ToString($hashBytes).Replace("-", "").ToLower()

# Compress using GZip
$ms2 = New-Object System.IO.MemoryStream
$gz = New-Object System.IO.Compression.GZipStream($ms2, [System.IO.Compression.CompressionMode]::Compress)
$gz.Write($packageBytes, 0, $packageBytes.Length)
$gz.Close()
$compressedBytes = $ms2.ToArray()
$ms2.Close()

# Base64 encode
$b64 = [System.Convert]::ToBase64String($compressedBytes)

# Launcher template (mode-dispatching, full-package integrity)
$launcherTemplate = @'
# launcher.ps1 — Phase 3.6 self-contained compressed launcher
# Integrity guard: SHA-256 over complete uncompressed package before script-block creation.
# DO NOT EDIT THE PAYLOAD MANUALLY.
#
# Package format: P36PKG1 (magic 7 bytes + version 1 byte + component count uint32 LE +
#   for each component: name length uint32 LE + name UTF-8 + data length uint32 LE + data bytes)
# Hash: SHA-256 over entire uncompressed package bytes.
# Components: interop.cs, shared-capability-parser.ps1, manifest.json, parent-source.ps1, child-source.ps1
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

# ---- Integrity guard ----
try {
    $compressedBytes = [System.Convert]::FromBase64String($payloadBase64)
} catch {
    Write-Error "Failed to decode base64 payload: $_"
    exit 1
}

$ms = New-Object System.IO.MemoryStream(,$compressedBytes)
$gz = New-Object System.IO.Compression.GZipStream($ms, [System.IO.Compression.CompressionMode]::Decompress)
$decompressedMs = New-Object System.IO.MemoryStream
$gz.CopyTo($decompressedMs)
$gz.Close()
$ms.Close()
$packageBytes = $decompressedMs.ToArray()
$decompressedMs.Close()

# Compute SHA-256 over exact decompressed bytes
$sha = [System.Security.Cryptography.SHA256]::Create()
$computedHashBytes = $sha.ComputeHash($packageBytes)
$computedHash = [System.BitConverter]::ToString($computedHashBytes).Replace("-", "").ToLower()

# Compare
if ($computedHash -ne $expectedHash) {
    Write-Error "INTEGRITY FAILURE: computed hash $computedHash does not match expected $expectedHash"
    exit 1
}

# Parse package container
$reader = New-Object System.IO.BinaryReader((New-Object System.IO.MemoryStream(,$packageBytes)), [System.Text.Encoding]::UTF8)

# Magic
$magic = $reader.ReadBytes(7)
$magicStr = [System.Text.Encoding]::ASCII.GetString($magic)
if ($magicStr -ne "P36PKG1") {
    Write-Error "INTEGRITY FAILURE: invalid package magic"
    exit 1
}

# Version
$version = $reader.ReadByte()
if ($version -ne 1) {
    Write-Error "INTEGRITY FAILURE: unsupported package version $version"
    exit 1
}

# Component count
$compCount = $reader.ReadUInt32()
if ($compCount -ne 5) {
    Write-Error "INTEGRITY FAILURE: invalid component count $compCount"
    exit 1
}

# Read components
$components = @{}
$componentNames = @()
for ($i = 0; $i -lt $compCount; $i++) {
    $nameLen = $reader.ReadUInt32()
    if ($nameLen -eq 0 -or $nameLen -gt 256) {
        Write-Error "INTEGRITY FAILURE: invalid component name length"
        exit 1
    }
    $nameBytes = $reader.ReadBytes($nameLen)
    $compName = [System.Text.Encoding]::UTF8.GetString($nameBytes)
    $dataLen = $reader.ReadUInt32()
    if ($dataLen -gt 100MB) {
        Write-Error "INTEGRITY FAILURE: invalid component data length"
        exit 1
    }
    $compData = $reader.ReadBytes($dataLen)
    if ($compData.Length -ne $dataLen) {
        Write-Error "INTEGRITY FAILURE: truncated component data for $compName"
        exit 1
    }
    if ($components.ContainsKey($compName)) {
        Write-Error "INTEGRITY FAILURE: duplicate component $compName"
        exit 1
    }
    $components[$compName] = $compData
    $componentNames += $compName
}

# Check for trailing bytes
if ($reader.BaseStream.Position -ne $reader.BaseStream.Length) {
    Write-Error "INTEGRITY FAILURE: trailing bytes after last component"
    exit 1
}

$reader.Close()

# Validate required components exist exactly once
$requiredComponents = @("interop.cs", "shared-capability-parser.ps1", "manifest.json", "parent-source.ps1", "child-source.ps1")
foreach ($req in $requiredComponents) {
    if (-not $components.ContainsKey($req)) {
        Write-Error "INTEGRITY FAILURE: missing required component $req"
        exit 1
    }
}

# Decode component text
$interopSource = [System.Text.Encoding]::UTF8.GetString($components["interop.cs"])
$sharedParserSource = [System.Text.Encoding]::UTF8.GetString($components["shared-capability-parser.ps1"])
$manifestJson = [System.Text.Encoding]::UTF8.GetString($components["manifest.json"])
$parentSource = [System.Text.Encoding]::UTF8.GetString($components["parent-source.ps1"])
$childSource = [System.Text.Encoding]::UTF8.GetString($components["child-source.ps1"])

# Load shared parser and interop into current scope
. ([scriptblock]::Create($sharedParserSource))
Add-Type -TypeDefinition $interopSource -Language CSharp -ErrorAction Stop

# Validate mode and dispatch
if ($Mode -eq "Parent") {
    if ($BatchNumber -ne 0) {
        Write-Error "INVALID INVOCATION: BatchNumber must be 0 in Parent mode"
        exit 1
    }
    $sb = [scriptblock]::Create($parentSource)
    & $sb -LauncherPath $PSCommandPath -PackageManifestJson $manifestJson -PackageSharedParserSource $sharedParserSource
} elseif ($Mode -eq "Child") {
    if ($BatchNumber -lt 1 -or $BatchNumber -gt 6) {
        Write-Error "INVALID INVOCATION: BatchNumber must be 1-6 in Child mode"
        exit 1
    }
    $sb = [scriptblock]::Create($childSource)
    & $sb -BatchNumber $BatchNumber -LauncherPath $PSCommandPath -PackageManifestJson $manifestJson -PackageSharedParserSource $sharedParserSource
} else {
    Write-Error "INVALID INVOCATION: unknown mode $Mode"
    exit 1
}
'@

$launcherContent = $launcherTemplate.Replace("HASH_PLACEHOLDER", $hashHex).Replace("PAYLOAD_PLACEHOLDER", $b64)

# Write launcher
[System.IO.File]::WriteAllText((Join-Path $buildDir $OutputFile), $launcherContent, [System.Text.Encoding]::UTF8)

Write-Output "Build complete."
Write-Output "Package components: $($componentData.Count)"
Write-Output "Package size: $($packageBytes.Length) bytes"
Write-Output "SHA-256: $hashHex"
Write-Output "Compressed: $($compressedBytes.Length) bytes"
Write-Output "Base64: $($b64.Length) chars"
Write-Output "Launcher: $OutputFile"
