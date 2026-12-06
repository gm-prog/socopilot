param(
    [string]$Command,
    [string]$TenantName,
    [string]$Email
)

$BASE_URL = "http://localhost:8000"

function Login {

    Write-Host "Logging in..."

    if (-not $TenantName) { $TenantName = Read-Host "Exact workspace name" }
    if (-not $Email) { $Email = Read-Host "Email" }
    $securePassword = Read-Host "Password" -AsSecureString
    $credential = [System.Management.Automation.PSCredential]::new($Email, $securePassword)
    $body = @{
        tenant_name = $TenantName
        email = $Email
        password = $credential.GetNetworkCredential().Password
    } | ConvertTo-Json

    try {

        $response = Invoke-RestMethod `
            -Uri "$BASE_URL/api/v1/auth/login" `
            -Method POST `
            -ContentType "application/json" `
            -Body $body

        $token = $response.access_token

        if (-not $token) {
            Write-Host "Login failed"
            return
        }

        Set-Content -Path ".soc_token" -Value $token
        Write-Host "Token saved to .soc_token (gitignored)"

    } catch {

        Write-Host ""
        Write-Host "Request failed"
    }
}

function Me {

    if (!(Test-Path ".soc_token")) {
        Write-Host "No token found. Run login first."
        return
    }

    $token = Get-Content ".soc_token"

    try {

        Invoke-RestMethod `
            -Uri "$BASE_URL/api/v1/auth/me" `
            -Method GET `
            -Headers @{
                Authorization = "Bearer $token"
            }

    } catch {

        Write-Host ""
        Write-Host "Request failed"
    }
}

function Test-Ingest {

    if (!(Test-Path ".soc_token")) {
        Write-Host "No token found. Run login first."
        return
    }

    $token = Get-Content ".soc_token"

    $body = @{
        title = "Suspicious PowerShell Activity"
        severity = "high"
        source = "soc-cli"
        description = "Encoded PowerShell command detected"
    } | ConvertTo-Json

    try {

        $response = Invoke-RestMethod `
            -Uri "$BASE_URL/api/v1/ingest/alerts" `
            -Method POST `
            -ContentType "application/json" `
            -Headers @{
                Authorization = "Bearer $token"
            } `
            -Body $body

        Write-Host ""
        Write-Host "Alert ingested successfully"
        Write-Host ""

        $response | ConvertTo-Json -Depth 10

    } catch {

        Write-Host ""
        Write-Host "Ingest failed"
    }
}

switch ($Command) {

    "login" {
        Login
    }

    "me" {
        Me
    }

    "test-ingest" {
        Test-Ingest
    }

    default {

        Write-Host ""
        Write-Host "Available commands:"
        Write-Host ""

        Write-Host ".\soc.ps1 login -TenantName <workspace> -Email <email> (password prompted)"
        Write-Host ".\soc.ps1 me"
        Write-Host ".\soc.ps1 test-ingest"
    }
}