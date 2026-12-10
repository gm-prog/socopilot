# Verify the running SOCoPilot stack, subsystem by subsystem.
#
# The checks are deliberately separate, because they answer different
# questions:
#
#   API process liveness   - does the API process answer at all? (/metrics)
#   PostgreSQL health      - is the database accepting connections?
#   Redis health           - does Redis answer PING?
#   Celery availability    - are worker processes actually registered?
#   Overall API readiness  - what does /api/v1/health and /api/v1/ready say?
#   Monitoring health      - Prometheus and Grafana (OPTIONAL)
#
# /api/v1/health checks the database, Redis AND Celery. Without the worker
# profile it answers HTTP 503 with checks.celery = "error: ..." - that is the
# honest answer for a core-only stack, and this script reports it as such
# instead of calling the application ready.
param(
    [switch]$Monitoring,
    [switch]$Core,
    [string]$ProjectName = "socopilot"
)

$ErrorActionPreference = "Continue"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root

$EnvPath = Join-Path $Root ".env"
$ComposeFile = Join-Path $Root "docker/docker-compose.yml"

$script:Failures = 0
$script:Warnings = 0

function Write-Section {
    param([string]$Message)
    Write-Host ""
    Write-Host $Message -ForegroundColor Cyan
}

function Write-Pass {
    param([string]$Message)
    Write-Host "[OK]   $Message" -ForegroundColor Green
}

function Write-Fail {
    param([string]$Message)
    Write-Host "[FAIL] $Message" -ForegroundColor Red
    $script:Failures++
}

function Write-Warn {
    param([string]$Message)
    Write-Host "[WARN] $Message" -ForegroundColor Yellow
    $script:Warnings++
}

function Write-Info {
    param([string]$Message)
    Write-Host "[INFO] $Message" -ForegroundColor DarkGray
}

function Invoke-Compose {
    # The Compose output is captured (stdout and stderr merged) so that the
    # caller can inspect it, and the exit code is captured with it. The
    # parameter is a plain array parameter on purpose: it binds one array
    # argument element-wise, which is what the call sites rely on.
    param([Parameter(Mandatory = $true)][string[]]$ComposeArgs)

    $output = & docker compose --project-name $ProjectName --env-file $EnvPath -f $ComposeFile @ComposeArgs 2>&1
    return @{ ExitCode = $LASTEXITCODE; Output = ($output | Out-String) }
}

# Performs an HTTP probe and returns the status code and body without
# throwing on a non-2xx status.
function Invoke-Probe {
    param([string]$Uri, [int]$TimeoutSec = 10)

    try {
        $resp = Invoke-WebRequest -Uri $Uri -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
        return @{ StatusCode = [int]$resp.StatusCode; Body = [string]$resp.Content; Failed = $false }
    } catch {
        $status = 0
        $body = ""
        if ($_.Exception.PSObject.Properties.Name -contains "Response" -and $_.Exception.Response) {
            $status = [int]$_.Exception.Response.StatusCode
        }
        if ($_.ErrorDetails -and $_.ErrorDetails.Message) {
            $body = [string]$_.ErrorDetails.Message
        } elseif ($_.Exception.Message) {
            $body = [string]$_.Exception.Message
        }
        return @{ StatusCode = $status; Body = $body; Failed = $true }
    }
}

Write-Host "=== SOCoPilot verification (project: $ProjectName) ===" -ForegroundColor Cyan

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host "ERROR: 'docker' is not on PATH. Install Docker Desktop (or Docker Engine" -ForegroundColor Red
    Write-Host "with the Compose plugin) before running this script." -ForegroundColor Red
    exit 1
}

# ---------------------------------------------------------------------------
# 1. API process liveness
# ---------------------------------------------------------------------------
Write-Section "API process liveness"

$metrics = Invoke-Probe -Uri "http://localhost:8000/metrics" -TimeoutSec 10
if ($metrics.StatusCode -eq 200) {
    $hasExposition = ($metrics.Body -match "(?m)^# HELP ") -and ($metrics.Body -match "(?m)^# TYPE ")
    if ($hasExposition) {
        Write-Pass "API process is alive: GET /metrics -> 200 with Prometheus exposition content"
    } else {
        Write-Warn "GET /metrics -> 200 but the body does not look like Prometheus exposition text"
    }
} else {
    Write-Fail "API process liveness: GET /metrics -> HTTP $($metrics.StatusCode)"
}

# ---------------------------------------------------------------------------
# 2. PostgreSQL health
# ---------------------------------------------------------------------------
Write-Section "PostgreSQL health"

$pg = Invoke-Compose -ComposeArgs @("exec", "-T", "postgres", "pg_isready", "-U", "socopilot", "-d", "socopilot")
if ($pg.ExitCode -eq 0 -and $pg.Output -match "accepting connections") {
    Write-Pass "PostgreSQL is accepting connections"
} elseif ($pg.ExitCode -ne 0 -and $pg.Output -match "no such service|is not running") {
    Write-Warn "PostgreSQL container is not running in project '$ProjectName'"
} else {
    Write-Fail "PostgreSQL health check failed"
    Write-Host $pg.Output.TrimEnd() -ForegroundColor DarkGray
}

# ---------------------------------------------------------------------------
# 3. Redis health
# ---------------------------------------------------------------------------
Write-Section "Redis health"

$redis = Invoke-Compose -ComposeArgs @("exec", "-T", "redis", "redis-cli", "ping")
if ($redis.ExitCode -eq 0 -and $redis.Output -match "PONG") {
    Write-Pass "Redis answered PING"
} elseif ($redis.ExitCode -ne 0 -and $redis.Output -match "no such service|is not running") {
    Write-Warn "Redis container is not running in project '$ProjectName'"
} else {
    Write-Fail "Redis health check failed"
    Write-Host $redis.Output.TrimEnd() -ForegroundColor DarkGray
}

# ---------------------------------------------------------------------------
# 4. Celery worker availability
# ---------------------------------------------------------------------------
Write-Section "Celery worker availability"

$running = Invoke-Compose -ComposeArgs @("ps", "--services", "--status", "running")
$runningServices = @()
if ($running.ExitCode -eq 0) {
    $runningServices = @($running.Output -split "`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne "" })
} else {
    Write-Info "the service list is not available from this Compose version; the checks below use direct probes"
}
if ($runningServices.Count -gt 0) {
    Write-Info "running services in project '$ProjectName': $($runningServices -join ', ')"
}

$workerServices = @("worker-ingest", "worker-processing", "worker-enrichment")

# `docker compose ps --services --status running` depends on the Compose
# version, so it is only used for the report. The authoritative check is the
# exec probe below: `compose exec` fails when the container is not running,
# and `celery --version` needs neither the broker nor the application.
$runningWorkers = @()
foreach ($workerService in $workerServices) {
    $probe = Invoke-Compose -ComposeArgs @("exec", "-T", $workerService, "celery", "--version")
    if ($probe.ExitCode -eq 0) { $runningWorkers += $workerService }
}

if ($runningWorkers.Count -eq 0) {
    if ($Core) {
        Write-Warn "no Celery worker container is running (expected in core-only mode)"
    } else {
        Write-Warn "no Celery worker container is running (the workers profile was not started)"
    }
} else {
    $probeService = $runningWorkers | Select-Object -First 1
    $ping = Invoke-Compose -ComposeArgs @("exec", "-T", $probeService, "celery", "-A", "app.workers.celery_app:celery_app", "inspect", "ping", "--timeout=10")
    if ($ping.ExitCode -eq 0 -and $ping.Output -match "pong") {
        Write-Pass "Celery workers responded to ping via '$probeService' (running: $($runningWorkers -join ', '))"
    } else {
        Write-Fail "Celery worker ping through '$probeService' did not return pong"
        Write-Host $ping.Output.TrimEnd() -ForegroundColor DarkGray
    }
}

# ---------------------------------------------------------------------------
# 5. Overall API readiness
# ---------------------------------------------------------------------------
Write-Section "Overall API readiness"

foreach ($endpoint in @("/api/v1/health", "/api/v1/ready")) {
    $probe = Invoke-Probe -Uri ("http://localhost:8000" + $endpoint) -TimeoutSec 15
    $body = $probe.Body
    $parsed = $null
    try { $parsed = $body | ConvertFrom-Json } catch { $parsed = $null }

    if ($null -eq $parsed -or $null -eq $parsed.checks) {
        Write-Warn "$endpoint -> HTTP $($probe.StatusCode), but the body is not the expected JSON health document"
        continue
    }

    $db = [string]$parsed.checks.database
    $rd = [string]$parsed.checks.redis
    $celery = [string]$parsed.checks.celery

    if ($db -eq "ok") { Write-Pass "$endpoint : database check = ok" }
    else { Write-Fail "$endpoint : database check = $db" }

    if ($rd -eq "ok") { Write-Pass "$endpoint : redis check = ok" }
    else { Write-Fail "$endpoint : redis check = $rd" }

    if ($celery -eq "ok") {
        Write-Pass "$endpoint : celery check = ok"
    } elseif ($runningWorkers.Count -eq 0) {
        Write-Warn "$endpoint : celery check = $celery - expected: no worker is running, so the API answers HTTP $($probe.StatusCode) with status='$($parsed.status)'. The application is NOT fully ready; the database and redis checks are the ones that describe the core path."
    } else {
        Write-Fail "$endpoint : celery check = $celery (workers are running, so this is a real failure)"
    }

    Write-Info "$endpoint reported HTTP $($probe.StatusCode), status='$($parsed.status)', version='$($parsed.version)'"
}

# ---------------------------------------------------------------------------
# 6. Optional monitoring health
# ---------------------------------------------------------------------------
Write-Section "Monitoring health (optional)"

if (-not $Monitoring) {
    Write-Info "skipped: pass -Monitoring to check Prometheus and Grafana"
} else {
    $prom = Invoke-Probe -Uri "http://localhost:9090/-/healthy" -TimeoutSec 10
    if ($prom.StatusCode -eq 200) {
        Write-Pass "Prometheus is healthy: GET /-/healthy -> 200"
    } else {
        Write-Fail "Prometheus health: GET /-/healthy -> HTTP $($prom.StatusCode)"
    }

    $graf = Invoke-Probe -Uri "http://localhost:3001/api/health" -TimeoutSec 10
    if ($graf.StatusCode -eq 200) {
        Write-Pass "Grafana is healthy: GET /api/health -> 200"
    } else {
        Write-Fail "Grafana health: GET /api/health -> HTTP $($graf.StatusCode)"
    }
}

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
Write-Host ""
if ($script:Failures -eq 0) {
    Write-Host "All required checks passed." -ForegroundColor Green
    if ($script:Warnings -gt 0) {
        Write-Host ("$script:Warnings warning(s) - see above.") -ForegroundColor Yellow
    }
    exit 0
} else {
    Write-Host "$($script:Failures) check(s) failed, $script:Warnings warning(s)." -ForegroundColor Red
    exit 1
}
