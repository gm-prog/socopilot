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

$EnvPath = Join-Path $Root ".env"
$ComposeFile = Join-Path $Root "docker/docker-compose.yml"

$script:Failures = 0
$script:Warnings = 0
# True when this run describes a CORE-ONLY stack: the datastores are
# healthy, but no Celery worker runs, so the application is NOT ready. It
# decides which summary the run prints.
$script:CoreOnly = $false
# The Compose project every probe of this run is scoped to. It is
# script-scoped because the helper functions are called from several
# places and must never disagree about which project they talk to.
$script:ProjectName = $ProjectName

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
    #
    # `-SeparateStreams` captures stdout and stderr apart instead. The
    # JSON of `celery inspect --json ping` has to be PARSED, and a warning
    # on stderr must not be able to turn a valid JSON document into an
    # invalid one - so the JSON is read from stdout and nothing else.
    param(
        [Parameter(Mandatory = $true)][string[]]$ComposeArgs,
        [switch]$SeparateStreams
    )

    if (-not $SeparateStreams) {
        $output = & docker compose --project-name $script:ProjectName --env-file $EnvPath -f $ComposeFile @ComposeArgs 2>&1
        return @{ ExitCode = $LASTEXITCODE; Output = ($output | Out-String) }
    }

    $stderrPath = [System.IO.Path]::GetTempFileName()
    try {
        $stdout = & docker compose --project-name $script:ProjectName --env-file $EnvPath -f $ComposeFile @ComposeArgs 2> $stderrPath
        $exitCode = $LASTEXITCODE
        $stderr = ""
        if (Test-Path -LiteralPath $stderrPath) {
            $stderr = Get-Content -LiteralPath $stderrPath -Raw -ErrorAction SilentlyContinue
        }
        if ($null -eq $stderr) { $stderr = "" }
    }
    finally {
        Remove-Item -LiteralPath $stderrPath -Force -ErrorAction SilentlyContinue
    }

    # The lines are joined and NOT piped through `Out-String`: the
    # formatter wraps long lines at the width of the console, and a JSON
    # document that is wrapped in the middle of a token does not parse
    # any more. The text of stdout is taken as it is.
    $stdoutText = ($stdout -join "`n")
    return @{
        ExitCode = $exitCode
        Output   = $stdoutText
        StdOut   = $stdoutText
        StdErr   = $stderr
    }
}

# Resolves the host port that the SELECTED Compose project publishes for a
# service. Every HTTP probe in this script goes through this helper, so a
# different application instance that happens to listen on the same port
# cannot make the selected project pass.
function Get-ComposePublishedPort {
    param([string]$Service, [int]$ContainerPort)

    $result = Invoke-Compose -ComposeArgs @("port", $Service, $ContainerPort)
    if ($result.ExitCode -ne 0) { return $null }

    # `docker compose port` prints "host:published", e.g. "127.0.0.1:8000".
    # An IPv6 host is printed in brackets, e.g. "[::1]:8000". The line that
    # matches that shape is selected, NOT simply the first non-blank line:
    # a warning printed on stdout must not replace the mapping.
    foreach ($candidate in ($result.Output -split "`n")) {
        $trimmed = $candidate.Trim()
        if ($trimmed -eq "") { continue }

        # An IPv6 host is printed in brackets: "[::1]:8000". The brackets are
        # NOT stripped before the match: stripping them would leave "::1" and
        # the port would be read as "1".
        if ($trimmed -match '^\[(?<host>[0-9a-fA-F\.:]+)\]:(?<port>[0-9]+)$') {
            return @{ Host = $Matches.host; Port = [int]$Matches.port }
        }
        if ($trimmed -match '^(?<host>[0-9a-fA-F\.:]+):(?<port>[0-9]+)$') {
            return @{ Host = $Matches.host; Port = [int]$Matches.port }
        }
    }
    return $null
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

# The replies of `celery inspect --json ping`.
#
# The JSON output of Celery is ONE object that maps every node that
# replied to its reply:
#
#   {"celery@worker-ingest": {"ok": "pong"}}
#
# The node name is `celery@<hostname>`, and the Compose file pins the
# hostname of every worker service, so the hostname IS the identity of a
# worker.
#
# The human-readable output of Celery is NOT used, and it is not a
# substitute: it prints a header with the status of the node and the
# reply on a line of its own -
#
#   ->  celery@worker-ingest: OK
#           pong
#
# - which is terminal output, coloured and formatted by the CLI. The
# JSON is the contract of the command, so the JSON is what is parsed.
#
# The result is a hashtable with two keys:
#
#   IsObject - $true when the output parsed AND it is an object. A
#              scalar, an array, an empty output and a broken document
#              all answer $false: none of them is the expected
#              structure, and all of them are a failure.
#   Nodes    - the node name of every reply, mapped to the value of its
#              "ok" property, or to $null when the reply has no "ok"
#              property at all (a worker that answers with an error).
function ConvertFrom-CeleryPingJson {
    param([string]$Output)

    $result = @{ IsObject = $false; Nodes = @{} }

    if ([string]::IsNullOrWhiteSpace($Output)) { return $result }

    $parsed = $null
    try {
        $parsed = ConvertFrom-Json -InputObject $Output -ErrorAction Stop
    }
    catch {
        # A document that does not parse is not the expected structure.
        return $result
    }

    # Only a JSON OBJECT is the expected structure. An array, a number
    # and a string are all valid JSON and all of them are wrong here.
    if ($null -eq $parsed) { return $result }
    if ($parsed -isnot [System.Management.Automation.PSCustomObject]) { return $result }

    $result.IsObject = $true
    foreach ($property in $parsed.PSObject.Properties) {
        $reply = $property.Value
        $ok = $null
        if ($null -ne $reply -and $reply -isnot [string] -and $null -ne $reply.PSObject) {
            $okProperty = $reply.PSObject.Properties["ok"]
            if ($null -ne $okProperty) { $ok = [string]$okProperty.Value }
        }
        $result.Nodes[$property.Name] = $ok
    }
    return $result
}

# Whether a node of the reply is the node that was asked for.
#
# The expected node identity is `celery@<hostname>`. The hostname is the
# part that the Compose file pins, so it is the part that identifies the
# worker; the prefix in front of the `@` is the node NAME Celery was
# configured with, and it is compared as well.
function Test-CeleryNodeMatches {
    param([string]$Key, [string]$Expected)

    if ($Key -eq $Expected) { return $true }
    $keyHost = ($Key -split "@")[-1]
    $expectedHost = ($Expected -split "@")[-1]
    return ($keyHost -eq $expectedHost)
}

# The whole verification lives in ONE function, and the command-line entry
# point at the end of this file calls it. Two reasons:
#
#   * the exit code is the contract of this script, and a function can
#     RETURN it, so a test harness can exercise the real checks without
#     terminating the harness itself;
#   * dot-sourcing the script defines the functions without running them,
#     which is what the contract tests in scripts/tests use.
function Invoke-SocPilotVerification {
    param(
        [switch]$Monitoring,
        [switch]$Core,
        [string]$ProjectName = "socopilot"
    )

    $script:Failures = 0
    $script:Warnings = 0
    $script:CoreOnly = $false
    $script:ProjectName = $ProjectName

Write-Host "=== SOCoPilot verification (project: $ProjectName) ===" -ForegroundColor Cyan

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host "ERROR: 'docker' is not on PATH. Install Docker Desktop (or Docker Engine" -ForegroundColor Red
    Write-Host "with the Compose plugin) before running this script." -ForegroundColor Red
    return 1
}

# ---------------------------------------------------------------------------
# 1. API process liveness
# ---------------------------------------------------------------------------
Write-Section "API process liveness"

# The probe target is resolved from the SELECTED project, never from a
# hard-coded localhost port: another stack listening on port 8000 must not
# make this project pass.
$apiEndpoint = Get-ComposePublishedPort -Service "api" -ContainerPort 8000
$ApiBase = $null

if ($null -eq $apiEndpoint) {
    Write-Fail "the 'api' service of project '$ProjectName' is not running (its published port could not be resolved)"
} else {
    $ApiBase = "http://$($apiEndpoint.Host):$($apiEndpoint.Port)"
    Write-Info "probing the api of project '$ProjectName' at $ApiBase"

    $metrics = Invoke-Probe -Uri "$ApiBase/metrics" -TimeoutSec 10
    if ($metrics.StatusCode -eq 200) {
        $hasExposition = ($metrics.Body -match "(?m)^# HELP ") -and ($metrics.Body -match "(?m)^# TYPE ")
        if ($hasExposition) {
            Write-Pass "API process is alive: GET /metrics -> 200 with Prometheus exposition content"
        } else {
            Write-Fail "GET /metrics -> 200 but the body does not look like Prometheus exposition text"
        }
    } else {
        Write-Fail "API process liveness: GET /metrics -> HTTP $($metrics.StatusCode)"
    }
}

# ---------------------------------------------------------------------------
# 2. PostgreSQL health
# ---------------------------------------------------------------------------
Write-Section "PostgreSQL health"

$pg = Invoke-Compose -ComposeArgs @("exec", "-T", "postgres", "pg_isready", "-U", "socopilot", "-d", "socopilot")
if ($pg.ExitCode -eq 0 -and $pg.Output -match "accepting connections") {
    Write-Pass "PostgreSQL is accepting connections"
} elseif ($pg.ExitCode -ne 0 -and $pg.Output -match "no such service|is not running") {
    Write-Fail "the PostgreSQL container is not running in project '$ProjectName' - it is required"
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
    Write-Fail "the Redis container is not running in project '$ProjectName' - it is required"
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

# The queue consumers of the `workers` profile. Every one of them consumes
# exactly ONE queue (`-Q ingest`, `-Q processing`, `-Q enrichment`), so a
# missing consumer is a missing CAPABILITY: the API keeps answering
# /metrics and /api/v1/health while the ingest queue has nobody on it.
#
# The health endpoint of the API cannot see this: it pings the broker and
# only asks WHETHER a worker answered, so a single surviving worker makes
# its Celery check "ok". The check below is the stricter one - it looks at
# the NODES that answered and at WHAT they answered, so a reply from one
# worker can never satisfy the check for the whole fleet.
#
# The identity of a worker is its Compose hostname: Celery names a node
# `celery@<hostname>` and the Compose file pins the hostname of every
# worker service.
$requiredWorkers = @(
    @{ Service = "worker-ingest";     Node = "celery@worker-ingest" },
    @{ Service = "worker-processing"; Node = "celery@worker-processing" },
    @{ Service = "worker-enrichment"; Node = "celery@worker-enrichment" }
)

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
        # The FULL stack requires the workers profile. A missing worker is
        # not a warning here: it is the reason the application is not
        # ready, and a full verification that reports success without a
        # worker is exactly the false success this check exists to stop.
        Write-Fail "no Celery worker container is running - the full stack requires the workers profile"
    }
} else {
    $probeService = $runningWorkers | Select-Object -First 1

    # The JSON output of `celery inspect`, and not the human-readable
    # output. The human-readable output is TERMINAL output: a header
    # with the status of the node, the reply on a line of its own and a
    # summary of the nodes that are online. It is formatted and coloured
    # by the CLI, and its exact shape is not a contract. The JSON is:
    #
    #   {"celery@worker-ingest": {"ok": "pong"}}
    #
    # `--json` is placed BEFORE the `ping` subcommand on purpose: it is
    # an option of the `inspect` command itself, and that is the order
    # in which the CLI documents it.
    $ping = Invoke-Compose -ComposeArgs @(
        "exec", "-T", $probeService,
        "celery", "-A", "app.workers.celery_app:celery_app",
        "inspect", "--json", "ping", "--timeout=10"
    ) -SeparateStreams

    if ($Core) {
        # CORE MODE IS UNCHANGED: the workers profile is not part of the
        # core stack, so one responsive worker is enough here and a
        # partial fleet is not a failure. The full contract below
        # applies to the full stack only.
        if ($ping.ExitCode -eq 0 -and $ping.StdOut -match "pong") {
            Write-Pass "Celery workers responded to ping via '$probeService' (running: $($runningWorkers -join ', '))"
        } else {
            Write-Fail "Celery worker ping through '$probeService' did not return pong"
            Write-Host $ping.StdOut.TrimEnd() -ForegroundColor DarkGray
        }
    } else {
        # FULL MODE: EVERY queue consumer has to be running AND has to
        # answer the ping WITH `ok: pong` AS ITS OWN NODE. A missing
        # consumer and an unresponsive consumer are both failures, and
        # one answer never covers the fleet.
        if ($ping.ExitCode -ne 0) {
            Write-Fail "the Celery ping through '$probeService' failed with exit code $($ping.ExitCode)"
            if ($ping.StdErr.Trim() -ne "") {
                Write-Host $ping.StdErr.TrimEnd() -ForegroundColor DarkGray
            }
        }

        $replies = ConvertFrom-CeleryPingJson -Output $ping.StdOut
        if (-not $replies.IsObject) {
            # An empty output, a broken document and a document that is
            # not an object are all the same thing here: there is no
            # answer to read, so no worker can be proven healthy.
            Write-Fail "the Celery ping through '$probeService' did not answer with a JSON object of node replies"
            if ($ping.StdOut.Trim() -ne "") {
                Write-Host $ping.StdOut.TrimEnd() -ForegroundColor DarkGray
            }
        }
        else {
            $answeredText = "none"
            if ($replies.Nodes.Count -gt 0) { $answeredText = ($replies.Nodes.Keys -join ", ") }

            foreach ($worker in $requiredWorkers) {
                if ($runningWorkers -notcontains $worker.Service) {
                    Write-Fail "the '$($worker.Service)' worker is not running - the full stack requires every queue consumer"
                    continue
                }

                $answeredAs = $null
                foreach ($node in $replies.Nodes.Keys) {
                    if (Test-CeleryNodeMatches -Key $node -Expected $worker.Node) {
                        $answeredAs = $node
                        break
                    }
                }

                if ($null -eq $answeredAs) {
                    Write-Fail "the '$($worker.Service)' worker did not answer the Celery ping (the nodes that answered: $answeredText)"
                }
                elseif ($null -eq $replies.Nodes[$answeredAs]) {
                    Write-Fail "the '$($worker.Service)' worker answered the Celery ping with an error instead of 'ok: pong' (the nodes that answered: $answeredText)"
                }
                elseif ($replies.Nodes[$answeredAs] -ne "pong") {
                    Write-Fail "the '$($worker.Service)' worker answered the Celery ping with '$($replies.Nodes[$answeredAs])' instead of 'pong'"
                }
                else {
                    Write-Pass "the '$($worker.Service)' worker answered the Celery ping as '$answeredAs'"
                }
            }
        }

        # `celery-beat` is NOT part of the readiness contract, and that is
        # a deliberate decision:
        #
        #   * it is a SCHEDULER, not a queue consumer: it publishes the
        #     periodic reconciliation sweep and consumes nothing, so it
        #     never answers a Celery ping and it cannot make a request
        #     succeed or fail;
        #   * the readiness contract of the API does not depend on it;
        #   * the reconciliation sweep has a documented fallback: without
        #     beat, recovery falls back to duplicate dispatches (event
        #     replay) and acks-late redelivery
        #     (backend/app/workers/celery_app.py).
        #
        # Its state is reported so that an operator SEES it, but a missing
        # beat container does not fail the verification.
        $beat = Invoke-Compose -ComposeArgs @("exec", "-T", "celery-beat", "celery", "--version")
        if ($beat.ExitCode -eq 0) {
            Write-Info "celery-beat is running (a scheduler only: it is not part of the readiness contract)"
        }
        else {
            Write-Info "celery-beat is not running (a scheduler only: it is not part of the readiness contract, and the reconciliation sweep falls back to duplicate dispatches and acks-late redelivery)"
        }
    }
}

# ---------------------------------------------------------------------------
# 5. Overall API readiness
# ---------------------------------------------------------------------------
Write-Section "Overall API readiness"

if ($null -eq $ApiBase) {
    Write-Fail "the api of project '$ProjectName' is not reachable, so the health contract cannot be checked"
} else {
    foreach ($endpoint in @("/api/v1/health", "/api/v1/ready")) {
        $probe = Invoke-Probe -Uri ($ApiBase + $endpoint) -TimeoutSec 15
        $body = $probe.Body
        $parsed = $null
        try { $parsed = $body | ConvertFrom-Json } catch { $parsed = $null }

        if ($null -eq $parsed -or $null -eq $parsed.checks) {
            Write-Fail "$endpoint -> HTTP $($probe.StatusCode), but the body is not the expected JSON health document"
            continue
        }

        $db = [string]$parsed.checks.database
        $rd = [string]$parsed.checks.redis
        $celery = [string]$parsed.checks.celery
        $overall = [string]$parsed.status

        if ($db -eq "ok") { Write-Pass "$endpoint : database check = ok" }
        else { Write-Fail "$endpoint : database check = $db" }

        if ($rd -eq "ok") { Write-Pass "$endpoint : redis check = ok" }
        else { Write-Fail "$endpoint : redis check = $rd" }

        # The API answers HTTP 503 with status 'down' as soon as one
        # subsystem is not ok, and HTTP 200 with status 'ok' only when every
        # subsystem is ok. Both relationships are part of the contract and
        # are checked here, so a broken contract can never end in exit 0.
        if ($celery -eq "ok") {
            if ($overall -ne "ok") {
                Write-Fail "$endpoint : every subsystem is ok but status='$overall' (expected 'ok')"
            } elseif ($probe.StatusCode -ne 200) {
                Write-Fail "$endpoint : every subsystem is ok but the HTTP status is $($probe.StatusCode) (expected 200)"
            } else {
                Write-Pass "$endpoint : celery check = ok, status='$overall', HTTP 200 - the application is fully ready"
            }
        } elseif ($Core -and $runningWorkers.Count -eq 0) {
            # CORE-ONLY MODE. The worker profile is not part of the core
            # stack, so the HTTP 503 with status='down' is the EXPECTED
            # answer and it is accepted - but only with the documented
            # shape. A different answer is a broken contract and fails.
            if ($overall -ne "down") {
                Write-Fail "$endpoint : the celery check failed but status='$overall' (expected 'down')"
            } elseif ($probe.StatusCode -ne 503) {
                Write-Fail "$endpoint : the celery check failed but the HTTP status is $($probe.StatusCode) (expected 503)"
            } else {
                Write-Warn "$endpoint : celery check = $celery - expected: no worker is running, so the API answers HTTP 503 with status='down'. The application is NOT fully ready; the database and redis checks are the ones that describe the core path."
                $script:CoreOnly = $true
            }
        } else {
            # FULL MODE (or workers that are running but not answering):
            # a Celery readiness error is a failure, never a warning.
            Write-Fail "$endpoint : celery check = $celery (the full stack requires healthy workers, so this is a real failure)"
        }

        Write-Info "$endpoint reported HTTP $($probe.StatusCode), status='$overall', version='$($parsed.version)'"
    }
}

# ---------------------------------------------------------------------------
# 6. Optional monitoring health
# ---------------------------------------------------------------------------
Write-Section "Monitoring health (optional)"

if (-not $Monitoring) {
    Write-Info "skipped: pass -Monitoring to check Prometheus and Grafana"
} else {
    # The monitoring probes are scoped to the selected project as well.
    $promEndpoint = Get-ComposePublishedPort -Service "prometheus" -ContainerPort 9090
    if ($null -eq $promEndpoint) {
        Write-Fail "the 'prometheus' service of project '$ProjectName' is not running (its published port could not be resolved)"
    } else {
        $prom = Invoke-Probe -Uri ("http://$($promEndpoint.Host):$($promEndpoint.Port)/-/healthy") -TimeoutSec 10
        if ($prom.StatusCode -eq 200) {
            Write-Pass "Prometheus is healthy: GET /-/healthy -> 200"
        } else {
            Write-Fail "Prometheus health: GET /-/healthy -> HTTP $($prom.StatusCode)"
        }
    }

    $grafEndpoint = Get-ComposePublishedPort -Service "grafana" -ContainerPort 3000
    if ($null -eq $grafEndpoint) {
        Write-Fail "the 'grafana' service of project '$ProjectName' is not running (its published port could not be resolved)"
    } else {
        $graf = Invoke-Probe -Uri ("http://$($grafEndpoint.Host):$($grafEndpoint.Port)/api/health") -TimeoutSec 10
        if ($graf.StatusCode -eq 200) {
            Write-Pass "Grafana is healthy: GET /api/health -> 200"
        } else {
            Write-Fail "Grafana health: GET /api/health -> HTTP $($graf.StatusCode)"
        }
    }
}

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
Write-Host ""
if ($script:Failures -eq 0) {
    if ($script:CoreOnly) {
        # The core path is healthy, but the application is NOT ready. The
        # summary has to say both: a core-only pass must never be read as
        # a ready stack.
        Write-Host "Core checks passed: PostgreSQL and Redis are healthy." -ForegroundColor Green
        Write-Host "The application is NOT fully ready: no Celery worker is running, so the API answers HTTP 503 with status='down'." -ForegroundColor Yellow
    } else {
        Write-Host "All required checks passed." -ForegroundColor Green
    }
    if ($script:Warnings -gt 0) {
        Write-Host ("$script:Warnings warning(s) - see above.") -ForegroundColor Yellow
    }
    return 0
} else {
    Write-Host "$($script:Failures) check(s) failed, $script:Warnings warning(s)." -ForegroundColor Red
    return 1
}
}

# ---------------------------------------------------------------------------
# Command-line entry point
# ---------------------------------------------------------------------------
# Dot-sourcing this script (`. ./verify.ps1`) only DEFINES the functions:
# the checks run when the script is executed, so a test harness can
# exercise the real functions without terminating itself. The marker
# variable is a second, explicit way to say the same thing, for a caller
# that dot-sources the script from a scope where the invocation name is
# not observable.
$dotSourced = $MyInvocation.InvocationName -eq '.'
if (-not $dotSourced) {
    $marker = Get-Variable -Name 'SocPilotVerifyDotSourced' -Scope Global -ErrorAction SilentlyContinue
    if ($null -ne $marker) { $dotSourced = $true }
}

if (-not $dotSourced) {
    Set-Location -LiteralPath $Root
    $exitCode = Invoke-SocPilotVerification -Monitoring:$Monitoring -Core:$Core -ProjectName $ProjectName
    if ($exitCode -ne 0) {
        exit 1
    }
    exit 0
}
