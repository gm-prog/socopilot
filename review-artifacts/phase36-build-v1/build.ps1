# build.ps1 — Deterministic packaging procedure for Phase 3.6 launcher
# Run from the build directory: powershell -File build.ps1
# Output: launcher.ps1 (compressed, self-contained, integrity-guarded)

param(
    [string]$SourceFile = "parent-source.ps1",
    [string]$OutputFile = "launcher.ps1"
)

$ErrorActionPreference = 'Stop'

$buildDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $buildDir

# Read the source file as raw bytes (UTF-8, no BOM)
$sourceBytes = [System.IO.File]::ReadAllBytes((Join-Path $buildDir $SourceFile))

# Compute SHA-256 over raw source bytes
$sha = [System.Security.Cryptography.SHA256]::Create()
$hashBytes = $sha.ComputeHash($sourceBytes)
$hashHex = [System.BitConverter]::ToString($hashBytes).Replace("-", "").ToLower()

# Compress using GZip
$ms = New-Object System.IO.MemoryStream
$gz = New-Object System.IO.Compression.GZipStream($ms, [System.IO.Compression.CompressionMode]::Compress)
$gz.Write($sourceBytes, 0, $sourceBytes.Length)
$gz.Close()
$compressedBytes = $ms.ToArray()
$ms.Close()

# Base64 encode
$b64 = [System.Convert]::ToBase64String($compressedBytes)

# Build the launcher script
$launcherTemplate = @'
# launcher.ps1 — Phase 3.6 self-contained compressed launcher
# Integrity guard: SHA-256 over decompressed bytes before script-block creation.
# DO NOT EDIT THE PAYLOAD MANUALLY.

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
$decompressedBytes = $decompressedMs.ToArray()
$decompressedMs.Close()

# Compute SHA-256 over exact decompressed bytes
$sha = [System.Security.Cryptography.SHA256]::Create()
$computedHashBytes = $sha.ComputeHash($decompressedBytes)
$computedHash = [System.BitConverter]::ToString($computedHashBytes).Replace("-", "").ToLower()

# Compare
if ($computedHash -ne $expectedHash) {
    Write-Error "INTEGRITY FAILURE: computed hash $computedHash does not match expected $expectedHash"
    exit 1
}

# Decode using UTF-8 (no BOM)
$sourceText = [System.Text.Encoding]::UTF8.GetString($decompressedBytes)

# Create and invoke script block ONLY after successful verification
$sb = [scriptblock]::Create($sourceText)
& $sb @args
'@

$launcherContent = $launcherTemplate.Replace("HASH_PLACEHOLDER", $hashHex).Replace("PAYLOAD_PLACEHOLDER", $b64)

# Write launcher
[System.IO.File]::WriteAllText((Join-Path $buildDir $OutputFile), $launcherContent, [System.Text.Encoding]::UTF8)

Write-Output "Build complete."
Write-Output "Source: $SourceFile ($($sourceBytes.Length) bytes)"
Write-Output "SHA-256: $hashHex"
Write-Output "Compressed: $($compressedBytes.Length) bytes"
Write-Output "Base64: $($b64.Length) chars"
Write-Output "Launcher: $OutputFile"
Write-Output "Command-line length check: N/A (launcher is self-contained)"
