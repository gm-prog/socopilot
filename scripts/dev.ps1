# Start the SOCoPilot development stack.
#
# Every Compose invocation passes an explicit repository-root interpolation
# file (--env-file) and an explicit project name, so the result never depends
# on the shell's working directory or on an implicit ./.env lookup.
#
# Modes
#   (default)        full development stack: --profile ai --profile workers
#   -Core            core API only: api + postgres + redis. No model download.
#   -Monitoring      add the monitoring profile (prometheus, grafana).
#                     With -Core this is the "core API plus monitoring" path:
#                     it never activates the ai profile, so no Ollama image
#                     and no embedding model are pulled.
#
# Environment files
#   <root>/.env                 canonical application configuration, created
#                               from .env.example when missing (never
#                               overwritten).
#   <root>/docker/grafana.env   Grafana-only credentials, created from
#                               docker/grafana.env.example when missing.
#                               Only the grafana container receives it.
param(
    [switch]$Build,
    [switch]$PullModels,
    [switch]$Core,
    [switch]$Monitoring,
    [string]$ProjectName = "socopilot"
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root

$EnvPath = Join-Path $Root ".env"
$EnvExample = Join-Path $Root ".env.example"
$GrafanaEnvPath = Join-Path $Root "docker/grafana.env"
$GrafanaEnvExample = Join-Path $Root "docker/grafana.env.example"
$ComposeFile = Join-Path $Root "docker/docker-compose.yml"

# The Compose service names that actually exist in docker/docker-compose.yml.
$AppServices = @("api", "worker-ingest", "worker-processing", "worker-enrichment", "celery-beat")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

function Write-Step {
    param([string]$Message)
    Write-Host $Message -ForegroundColor Cyan
}

function Write-Note {
    param([string]$Message)
    Write-Host $Message -ForegroundColor DarkGray
}

# Returns the NAMES of the Grafana keys that are still actively assigned in
# an environment file. The values are never read, never returned and never
# printed - only the key names are, so that a stale credential can be
# reported without leaking it into a terminal, a log or an exception.
function Get-ActiveGrafanaKeyNames {
    param([string]$Path)

    $keys = @("GF_SECURITY_ADMIN_USER", "GF_SECURITY_ADMIN_PASSWORD")
    $found = New-Object System.Collections.Generic.List[string]

    if (-not (Test-Path -LiteralPath $Path)) {
        return $found
    }

    foreach ($line in [System.IO.File]::ReadAllLines($Path)) {
        $trimmed = $line.Trim()
        if ($trimmed.Length -eq 0) { continue }
        # A commented-out example is not an active assignment.
        if ($trimmed.StartsWith("#")) { continue }
        if ($trimmed.StartsWith("export ")) { $trimmed = $trimmed.Substring(7).Trim() }
        foreach ($key in $keys) {
            if ($trimmed -match ("^" + [regex]::Escape($key) + "\s*=")) {
                if (-not $found.Contains($key)) { $found.Add($key) }
            }
        }
    }
    return $found
}

function Assert-NoStaleGrafanaCredentials {
    param([string]$Path)

    # Wrapped in an array for the same reason as below: an empty result must
    # arrive as an empty array, never as $null.
    $found = @(Get-ActiveGrafanaKeyNames -Path $Path)
    if ($found.Count -eq 0) { return }

    Write-Host ""
    Write-Host "REFUSING TO START: stale Grafana credentials in the root .env" -ForegroundColor Red
    Write-Host ""
    Write-Host "The following key(s) are still actively assigned in $Path :" -ForegroundColor Red
    foreach ($key in $found) {
        Write-Host ("  - " + $key) -ForegroundColor Red
    }
    Write-Host ""
    Write-Host "Grafana credentials are not application configuration. Leaving them"
    Write-Host "in the root .env would inject them into the api and worker"
    Write-Host "containers, which read that file."
    Write-Host ""
    Write-Host "Move the values into docker/grafana.env (create it from"
    Write-Host "docker/grafana.env.example), then remove those assignments from the"
    Write-Host "root .env by hand. This script does not rewrite your .env for you."
    Write-Host ""
    exit 1
}

function Invoke-Compose {
    # The Compose output is streamed to the host instead of the pipeline, so
    # the only thing this function returns is the exit code. Assigning the
    # call to a variable would otherwise capture Compose's stdout together
    # with the exit code and make the exit-code comparison unreliable.
    param([Parameter(Mandatory = $true)][string[]]$ComposeArgs)

    & docker compose --project-name $ProjectName --env-file $EnvPath -f $ComposeFile @script:Profiles @ComposeArgs | Out-Host
    return $LASTEXITCODE
}

# ---------------------------------------------------------------------------
# 1. Environment files
# ---------------------------------------------------------------------------

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host "ERROR: 'docker' is not on PATH. Install Docker Desktop (or Docker Engine" -ForegroundColor Red
    Write-Host "with the Compose plugin) before running this script." -ForegroundColor Red
    exit 1
}

Write-Step "Preparing environment files in $Root"

if (-not (Test-Path -LiteralPath $EnvPath)) {
    if (-not (Test-Path -LiteralPath $EnvExample)) {
        Write-Host "ERROR: .env.example is missing; cannot create .env" -ForegroundColor Red
        exit 1
    }
    Copy-Item -LiteralPath $EnvExample -Destination $EnvPath
    Write-Host "Created .env from .env.example" -ForegroundColor Green
    Write-Note "Review .env and set a real SECRET_KEY before any shared deployment."
} else {
    Write-Note ".env already exists - left untouched."
}

# A stale Grafana credential in the root .env is a hard stop: it would be
# injected into every service that reads that file.
Assert-NoStaleGrafanaCredentials -Path $EnvPath

if ($Monitoring) {
    if (-not (Test-Path -LiteralPath $GrafanaEnvPath)) {
        if (-not (Test-Path -LiteralPath $GrafanaEnvExample)) {
            Write-Host "ERROR: docker/grafana.env.example is missing" -ForegroundColor Red
            exit 1
        }
        Copy-Item -LiteralPath $GrafanaEnvExample -Destination $GrafanaEnvPath
        Write-Host "Created docker/grafana.env from docker/grafana.env.example" -ForegroundColor Green
        Write-Note "Change GF_SECURITY_ADMIN_USER / GF_SECURITY_ADMIN_PASSWORD in it before use."
    } else {
        Write-Note "docker/grafana.env already exists - left untouched."
    }

    # The result is wrapped in an array so that zero, one or two discovered
    # key names behave identically: without the wrapper an empty result
    # arrives as $null and the membership test below would throw instead of
    # reporting the missing key.
    $grafanaKeys = @(Get-ActiveGrafanaKeyNames -Path $GrafanaEnvPath)
    foreach ($required in @("GF_SECURITY_ADMIN_USER", "GF_SECURITY_ADMIN_PASSWORD")) {
        if ($grafanaKeys -notcontains $required) {
            Write-Host "ERROR: docker/grafana.env does not assign $required" -ForegroundColor Red
            Write-Host "The monitoring profile needs both Grafana credentials." -ForegroundColor Red
            exit 1
        }
    }
    Write-Note "Grafana environment file validated (credential values are not displayed)."
}

# ---------------------------------------------------------------------------
# 2. Profiles and services
# ---------------------------------------------------------------------------

$Profiles = @()
$Services = $null

if ($Core) {
    # Core only: the API and the two datastores it depends on. The `ai`
    # profile is never activated, so no model is downloaded.
    $Services = @("api")
    Write-Note "Mode: core API only (no Ollama, no model download, no workers)."
} else {
    # Full development mode: the AI stack and the workers.
    $Profiles += @("--profile", "ai")
    $Profiles += @("--profile", "workers")
    Write-Note "Mode: full development stack (ai + workers profiles)."
}

if ($Monitoring) {
    $Profiles += @("--profile", "monitoring")
    Write-Note "Monitoring profile enabled (prometheus, grafana)."
    if ($Core) {
        # Naming the API service explicitly would start the API alone, so
        # the monitoring services have to be named too.
        $Services = @("api", "prometheus", "grafana")
    }
}

# ---------------------------------------------------------------------------
# 3. Build
# ---------------------------------------------------------------------------

if ($Build) {
    $env:CACHEBUST = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds().ToString()
    Write-Step "Building application images..."
    # Naming a service activates only the profile that carries THAT service;
    # it never activates the profile of a dependency. The workers must not be
    # named in core mode: the workers profile requires the ai profile (the
    # `ollama` dependency of worker-processing), and core mode never
    # activates the ai profile, so the start would fail.
    if ($Core) {
        $BuildServices = @("api")
    } else {
        $BuildServices = $AppServices
    }
    $rc = Invoke-Compose -ComposeArgs (@("build") + $BuildServices)
    if ($rc -ne 0) { Write-Host "ERROR: image build failed (exit $rc)" -ForegroundColor Red; exit $rc }
}

# ---------------------------------------------------------------------------
# 4. Model pull (opt-in, never part of the monitoring path)
# ---------------------------------------------------------------------------

if ($PullModels) {
    if ($Core -or $Monitoring) {
        Write-Note "Skipping the model pull: the core/monitoring path never downloads an embedding model."
    } else {
        Write-Step "Pulling the pinned Ollama embedding model (this may take a while)..."
        $rc = Invoke-Compose -ComposeArgs @("--profile", "ai", "run", "--rm", "ollama-pull")
        if ($rc -ne 0) { Write-Host "ERROR: model pull failed (exit $rc)" -ForegroundColor Red; exit $rc }
    }
}

# ---------------------------------------------------------------------------
# 5. Start
# ---------------------------------------------------------------------------

Write-Step "Starting the stack (project: $ProjectName)..."
if ($Services) {
    $rc = Invoke-Compose -ComposeArgs (@("up", "-d") + $Services)
} else {
    $rc = Invoke-Compose -ComposeArgs @("up", "-d")
}
if ($rc -ne 0) { Write-Host "ERROR: 'docker compose up' failed (exit $rc)" -ForegroundColor Red; exit $rc }

# ---------------------------------------------------------------------------
# 6. Wait for the API process to answer (liveness, not readiness)
# ---------------------------------------------------------------------------

Write-Step "Waiting for the API process to answer on /metrics..."
$apiUp = $false
for ($i = 0; $i -lt 60; $i++) {
    try {
        $r = Invoke-WebRequest -Uri "http://localhost:8000/metrics" -UseBasicParsing -TimeoutSec 3
        if ($r.StatusCode -eq 200) { $apiUp = $true; break }
    } catch {
        # The API is not answering yet. Keep waiting.
    }
    Start-Sleep -Seconds 2
}

if (-not $apiUp) {
    Write-Host "WARNING: the API did not answer /metrics within the wait window." -ForegroundColor Yellow
    Write-Note "Check: docker compose --project-name $ProjectName --env-file $EnvPath -f $ComposeFile ps"
    Write-Note "and ... logs api"
}

# ---------------------------------------------------------------------------
# 7. Report
# ---------------------------------------------------------------------------

Write-Host ""
Write-Host "SOCoPilot is running (project: $ProjectName)" -ForegroundColor Green
Write-Host "  API:        http://localhost:8000/docs"
Write-Host "  API health: http://localhost:8000/api/v1/health"
if (-not $Core) {
    # nginx serves the frontend and is not a dependency of the API, so it is
    # only running outside the core-only mode.
    Write-Host "  Frontend:   http://localhost:3000"
}
if ($Monitoring) {
    Write-Host "  Prometheus: http://localhost:9090"
    Write-Host "  Grafana:    http://localhost:3001  (credentials live in docker/grafana.env)"
}

Write-Host ""
Write-Note "/api/v1/health reports the celery subsystem separately. Without the worker"
Write-Note "profile it answers 503 with checks.celery = error, which is expected: the"
Write-Note "database and redis checks are the ones that describe core readiness."

Write-Host ""
Write-Note "Run scripts/verify.ps1 for a subsystem-by-subsystem check."
