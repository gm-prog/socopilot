$src = Get-Content -Path (Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Definition) '..\interop.cs') -Raw
try {
    Add-Type -TypeDefinition $src -Language CSharp -ErrorAction Stop
    Write-Output 'C# compilation: SUCCESS'
} catch {
    Write-Output 'C# compilation: FAILED'
    Write-Output $_.Exception.Message
}