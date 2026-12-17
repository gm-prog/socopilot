# Contract tests for scripts/verify.ps1.
#
# The verification script is the tool a developer runs after scripts/dev.ps1,
# and its EXIT CODE is its contract: a stack that is not fully ready must
# never exit 0. These tests therefore run the REAL script as a child
# PowerShell process and assert the exit code and the output categories a
# user really gets.
#
# Nothing here re-implements the logic of verify.ps1 in another language:
# the script under test is executed, with
#
#   * a stub `docker` on the PATH that answers the few `docker compose`
#     subcommands the script uses, according to the scenario, and
#   * a stub HTTP endpoint that answers /metrics and the two health routes.
#
# Every helper runs in its OWN process and is killed explicitly: a helper
# that blocks in a native call (a socket accept, for example) can not be
# stopped from here, and a hanging test is worse than a failing one.
#
# Usage:
#
#   pwsh -NoProfile -File scripts/tests/verify_contract.tests.ps1
#
# The harness exits 0 when every scenario passed and 1 otherwise. It needs
# no Docker daemon, no PowerShell module from the gallery and a POSIX shell
# for the stub of `docker`.

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$VerifyScript = Join-Path $RepoRoot "scripts/verify.ps1"

# The script under test is started with the SAME PowerShell runtime that
# runs this harness, so the runtime that is tested is the runtime that
# exists.
$script:PowerShellExe = "pwsh"
$currentProcess = Get-Process -Id $PID -ErrorAction SilentlyContinue
if ($currentProcess -and $currentProcess.Path) {
    $script:PowerShellExe = $currentProcess.Path
}

# How long the script under test may take. It is a generous bound: the
# script itself answers in seconds. The bound exists so that a stuck run
# FAILS instead of hanging the job.
$script:ScenarioTimeoutMilliseconds = 60000

$script:Passed = 0
$script:Failed = 0
$script:Skipped = 0
$script:OriginalPath = $env:PATH

# Escapes the text of a workflow command: a percent sign, a carriage
# return and a newline have to be encoded, or the command ends at the
# wrong place and the rest of the text is lost.
function ConvertTo-AnnotationText {
    param([string]$Text)

    if ($null -eq $Text) { return "" }
    return $Text.Replace("%", "%25").Replace("`r", "%0D").Replace("`n", "%0A")
}

function Write-Check {
    param([string]$Name, [bool]$Ok, [string]$Detail = "", [string]$Output = "")

    if ($Ok) {
        $script:Passed = $script:Passed + 1
        Write-Host "ok   - $Name"
    } else {
        $script:Failed = $script:Failed + 1
        Write-Host "FAIL - $Name"
        if ($Detail -ne "") {
            Write-Host "       $Detail"
        }
        else {
            $Detail = "the scenario did not pass"
        }
        # A failed scenario is published as a CHECK ANNOTATION as well.
        # The job log is not reachable from every client, and a CI failure
        # that cannot be read without the log is a CI failure that has to
        # be reproduced locally - where a PowerShell runtime and a Docker
        # daemon may not even exist.
        Write-Host ("::error title=" + (ConvertTo-AnnotationText $Name) + "::" + (ConvertTo-AnnotationText $Detail))
        if ($Output -ne "") {
            Write-Host ("::error title=" + (ConvertTo-AnnotationText ("the output of " + $Name)) + "::" + (ConvertTo-AnnotationText $Output))
        }
    }
}

function Get-FreePort {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $port = ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port
    $listener.Stop()
    return $port
}

# Writes a file with Unix line endings and without a byte order mark. A
# shebang and a POSIX shell script need both.
function Write-TextFile {
    param([string]$Path, [string]$Content)

    $content = $Content.Replace("`r`n", "`n")
    $encoding = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $content, $encoding)
}

# Writes the stub `docker` into $Directory. The stub is a POSIX shell
# script: the script under test only needs an executable named `docker`
# on the PATH, and a shell script has no dependency on the PowerShell
# runtime that starts it.
function New-StubDocker {
    param([string]$Directory)

    $stub = @'
#!/bin/sh
# Stub `docker` for the verify.ps1 contract tests. It answers the few
# `docker compose` subcommands that scripts/verify.ps1 uses, according to
# the scenario in the PR25_STUB_* environment variables.
set -u

if [ "${1:-}" = "compose" ]; then
    shift
fi

# The global options of `docker compose` take a value each.
while [ $# -gt 0 ]; do
    case "$1" in
        --project-name|--env-file|-f|--profile)
            shift 2
            ;;
        *)
            break
            ;;
    esac
done

command="${1:-}"
if [ $# -gt 0 ]; then
    shift
fi

# The service is the first argument that is neither a flag nor the
# `exec` keyword itself.
service=""
for argument in "$@"; do
    case "$argument" in
        exec)
            continue
            ;;
        -*)
            continue
            ;;
        *)
            service="$argument"
            break
            ;;
    esac
done

# in_list <needle> <comma separated list>
in_list() {
    case ",$2," in
        *",$1,"*) return 0 ;;
        *) return 1 ;;
    esac
}

case "$command" in
    port)
        if [ "$service" = "api" ]; then
            if [ -n "${PR25_STUB_PORT_WARNING:-}" ]; then
                echo "$PR25_STUB_PORT_WARNING"
            fi
            echo "127.0.0.1:${PR25_STUB_API_PORT:-0}"
            exit 0
        fi
        exit 1
        ;;
    ps)
        echo "api"
        echo "postgres"
        echo "redis"
        for worker in $(printf '%s' "${PR25_STUB_WORKERS:-}" | tr ',' ' '); do
            if [ "$worker" = "none" ]; then continue; fi
            echo "$worker"
        done
        exit 0
        ;;
    exec)
        case "$service" in
            celery-beat)
                # `celery-beat` is a scheduler, not a queue consumer: it
                # never answers a ping, so the verification only reports
                # whether its container is up.
                if [ "${PR25_STUB_BEAT:-none}" = "running" ]; then
                    echo "5.3.6"
                    exit 0
                fi
                echo "the service $service is not running" >&2
                exit 1
                ;;
            postgres)
                if [ "${PR25_STUB_DB:-ok}" = "fail" ]; then
                    echo "pg_isready: no response" >&2
                    exit 2
                fi
                echo "/var/run/postgresql:5432 - accepting connections"
                exit 0
                ;;
            redis)
                if [ "${PR25_STUB_REDIS:-ok}" = "fail" ]; then
                    echo "Could not connect to Redis" >&2
                    exit 1
                fi
                echo "PONG"
                exit 0
                ;;
            worker-*)
                # The container of this worker has to be up.
                if ! in_list "$service" "${PR25_STUB_WORKERS:-}"; then
                    echo "the service $service is not running" >&2
                    exit 1
                fi
                for argument in "$@"; do
                    if [ "$argument" = "ping" ]; then
                        # The verification has to ask for the JSON output
                        # of `celery inspect`. The human-readable output is
                        # TERMINAL output - a header with the status of the
                        # node, the reply on a line of its own and a
                        # summary of the nodes that are online - and it is
                        # not a contract. The JSON is.
                        json=0
                        for option in "$@"; do
                            if [ "$option" = "--json" ]; then json=1; fi
                        done
                        if [ "$json" != "1" ]; then
                            echo "the inspect command has to request the JSON output (--json)" >&2
                            exit 1
                        fi

                        case "${PR25_STUB_PING_MODE:-json}" in
                            no-reply)
                                # What Celery really does when no node
                                # answers: exit code 69 (EX_UNAVAILABLE),
                                # nothing on stdout and the reason on
                                # stderr.
                                echo "Error: No nodes replied within time constraint" >&2
                                exit 69
                                ;;
                            empty)
                                # A command that succeeds and answers
                                # nothing at all.
                                exit 0
                                ;;
                            malformed)
                                # A broken JSON document.
                                echo '{"celery@worker-ingest": {"ok": "pong"'
                                exit 0
                                ;;
                        esac

                        # The JSON that `celery inspect --json ping`
                        # really answers with: ONE object that maps every
                        # node that replied to its reply.
                        first=1
                        printf '{'
                        for node in $(printf '%s' "${PR25_STUB_PING:-}" | tr ',' ' '); do
                            if [ "$node" = "none" ]; then continue; fi
                            if [ "$first" = "1" ]; then first=0; else printf ', '; fi
                            printf '"celery@%s": {"ok": "pong"}' "$node"
                        done
                        for node in $(printf '%s' "${PR25_STUB_PING_ERROR:-}" | tr ',' ' '); do
                            if [ "$node" = "none" ]; then continue; fi
                            if [ "$first" = "1" ]; then first=0; else printf ', '; fi
                            printf '"celery@%s": {"error": "the worker is not answering"}' "$node"
                        done
                        printf '}'
                        printf '\n'
                        exit 0
                    fi
                done
                echo "5.3.6"
                exit 0
                ;;
        esac
        exit 1
        ;;
esac

exit 0
'@

    $path = Join-Path $Directory "docker"
    Write-TextFile -Path $path -Content $stub

    if (Get-Command chmod -ErrorAction SilentlyContinue) {
        & chmod +x $path
    }
    return $path
}

# The source of the stub HTTP endpoint. It answers /metrics with
# Prometheus exposition content and the two health routes with the health
# document of the requested mode:
#
#   ready - HTTP 200, status ok, every subsystem ok
#   core  - HTTP 503, status down, only the celery check failed
#   down  - HTTP 503, status down, the database check failed
#
# The endpoint is a raw TCP server that writes a minimal HTTP/1.1
# response, so it has no dependency on an HTTP stack of the host. The
# accept is POLLED and never blocks, so the process stays interruptible.
$script:StubApiSource = @'
param(
    [Parameter(Mandatory = $true)][int]$Port,
    [Parameter(Mandatory = $true)][string]$Mode
)

$listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
$listener.Start()
try {
    while ($true) {
        if (-not $listener.Pending()) {
            Start-Sleep -Milliseconds 50
            continue
        }

        $client = $null
        try {
            $client = $listener.AcceptTcpClient()
            $stream = $client.GetStream()
            $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::ASCII)
            $requestLine = $reader.ReadLine()
            if ($null -eq $requestLine) { continue }
            while ($true) {
                $line = $reader.ReadLine()
                if ($null -eq $line -or $line -eq "") { break }
            }

            $path = ""
            $parts = $requestLine -split " "
            if ($parts.Count -ge 2) { $path = $parts[1] }

            $status = 404
            $reason = "Not Found"
            $body = "{}"
            if ($path -eq "/metrics") {
                $status = 200
                $reason = "OK"
                $body = '# HELP http_requests_total The number of requests.' + "`n" +
                        '# TYPE http_requests_total counter' + "`n"
            }
            elseif ($path -eq "/api/v1/health" -or $path -eq "/api/v1/ready") {
                if ($Mode -eq "ready") {
                    $status = 200
                    $reason = "OK"
                    $body = '{"status":"ok","version":"contract-test","checks":{"database":"ok","redis":"ok","celery":"ok"}}'
                }
                elseif ($Mode -eq "core") {
                    $status = 503
                    $reason = "Service Unavailable"
                    $body = '{"status":"down","version":"contract-test","checks":{"database":"ok","redis":"ok","celery":"error: no workers"}}'
                }
                else {
                    $status = 503
                    $reason = "Service Unavailable"
                    $body = '{"status":"down","version":"contract-test","checks":{"database":"error","redis":"ok","celery":"ok"}}'
                }
            }

            $bytes = [System.Text.Encoding]::UTF8.GetBytes($body)
            $header = "HTTP/1.1 $status $reason`r`nContent-Type: application/json`r`nContent-Length: $($bytes.Length)`r`nConnection: close`r`n`r`n"
            $headerBytes = [System.Text.Encoding]::ASCII.GetBytes($header)
            $stream.Write($headerBytes, 0, $headerBytes.Length)
            $stream.Write($bytes, 0, $bytes.Length)
            $stream.Flush()
        }
        catch {
            # A client that goes away must not stop the endpoint.
        }
        finally {
            if ($null -ne $client) { $client.Close() }
        }
    }
}
finally {
    $listener.Stop()
}
'@

function Wait-StubApi {
    param([int]$Port, [int]$TimeoutSeconds = 20)

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $client = New-Object System.Net.Sockets.TcpClient
        try {
            $client.Connect("127.0.0.1", $Port)
            return $true
        }
        catch {
            Start-Sleep -Milliseconds 200
        }
        finally {
            $client.Close()
        }
    }
    return $false
}

# Runs the real script in a child process and returns its exit code and
# its combined output. The child process is started with redirected
# streams, so the exit code is the one of the script itself and the
# output is the output a user really gets.
function Invoke-Verification {
    param([hashtable]$Scenario)

    $port = Get-FreePort
    $stubDirectory = Join-Path ([System.IO.Path]::GetTempPath()) ("socopilot-verify-stub-" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $stubDirectory -Force | Out-Null
    New-StubDocker -Directory $stubDirectory | Out-Null

    $stubApiPath = Join-Path $stubDirectory "stub_api.ps1"
    Write-TextFile -Path $stubApiPath -Content $script:StubApiSource

    $env:PR25_STUB_DB = $Scenario.Db
    $env:PR25_STUB_REDIS = $Scenario.Redis
    # The workers whose CONTAINER is up, and the workers whose NODE
    # answers a ping. The two are independent: a worker whose container is
    # up but whose node does not answer is an UNRESPONSIVE worker.
    $env:PR25_STUB_WORKERS = $Scenario.Workers
    # The nodes that answer the ping with `ok: pong`, and the nodes that
    # answer it with an ERROR instead.
    $env:PR25_STUB_PING = $Scenario.Ping
    $env:PR25_STUB_PING_ERROR = $Scenario.PingError
    # How the ping answers at all: the JSON of Celery, nothing at all, a
    # broken document, or the "no nodes replied" answer of Celery.
    $env:PR25_STUB_PING_MODE = $Scenario.PingMode
    $env:PR25_STUB_BEAT = $Scenario.Beat
    $env:PR25_STUB_API_PORT = "$port"
    $portWarning = ""
    if ($Scenario.ContainsKey("PortWarning")) { $portWarning = [string]$Scenario.PortWarning }
    $env:PR25_STUB_PORT_WARNING = $portWarning
    $env:PATH = $stubDirectory + [System.IO.Path]::PathSeparator + $script:OriginalPath

    $apiProcess = $null
    try {
        Write-Host "  starting the stub API endpoint on port $port"
        $apiProcess = Start-Process -FilePath $script:PowerShellExe `
            -ArgumentList @("-NoProfile", "-File", $stubApiPath, "-Port", "$port", "-Mode", $Scenario.Api) `
            -NoNewWindow -PassThru `
            -RedirectStandardOutput (Join-Path $stubDirectory "api-out.txt") `
            -RedirectStandardError (Join-Path $stubDirectory "api-err.txt")

        if (-not (Wait-StubApi -Port $port)) {
            return @{ ExitCode = -1; Output = "the stub API endpoint did not start" }
        }
        if ($apiProcess.HasExited) {
            $why = Get-Content -LiteralPath (Join-Path $stubDirectory "api-err.txt") -Raw -ErrorAction SilentlyContinue
            return @{ ExitCode = -1; Output = "the stub API endpoint died: $why" }
        }

        $arguments = @("-NoProfile", "-File", $VerifyScript, "-ProjectName", "socopilot-contract")
        if ($Scenario.Core) { $arguments = $arguments + "-Core" }
        $quoted = @()
        foreach ($argument in $arguments) {
            if ($argument -match "\s") { $quoted = $quoted + ('"' + $argument + '"') } else { $quoted = $quoted + $argument }
        }

        Write-Host "  running the script under test"
        $stdoutFile = Join-Path $stubDirectory "stdout.txt"
        $stderrFile = Join-Path $stubDirectory "stderr.txt"
        $process = Start-Process -FilePath $script:PowerShellExe -ArgumentList $quoted -NoNewWindow -PassThru `
            -RedirectStandardOutput $stdoutFile -RedirectStandardError $stderrFile

        if (-not $process.WaitForExit($script:ScenarioTimeoutMilliseconds)) {
            try { $process.Kill($true) } catch { }
            return @{ ExitCode = -2; Output = "the script under test did not finish in time" }
        }
        # The second, unbounded wait makes sure that the redirected output
        # is completely flushed before it is read.
        $process.WaitForExit()
        $code = $process.ExitCode
        Write-Host "  the script under test exited with $code"

        $output = ""
        if (Test-Path -LiteralPath $stdoutFile) { $output = $output + (Get-Content -LiteralPath $stdoutFile -Raw -ErrorAction SilentlyContinue) }
        if (Test-Path -LiteralPath $stderrFile) { $output = $output + (Get-Content -LiteralPath $stderrFile -Raw -ErrorAction SilentlyContinue) }
        return @{ ExitCode = $code; Output = $output; ApiBase = "http://127.0.0.1:$port" }
    }
    finally {
        $env:PATH = $script:OriginalPath
        Remove-Item Env:\PR25_STUB_DB -ErrorAction SilentlyContinue
        Remove-Item Env:\PR25_STUB_REDIS -ErrorAction SilentlyContinue
        Remove-Item Env:\PR25_STUB_WORKERS -ErrorAction SilentlyContinue
        Remove-Item Env:\PR25_STUB_PING -ErrorAction SilentlyContinue
        Remove-Item Env:\PR25_STUB_PING_ERROR -ErrorAction SilentlyContinue
        Remove-Item Env:\PR25_STUB_PING_MODE -ErrorAction SilentlyContinue
        Remove-Item Env:\PR25_STUB_BEAT -ErrorAction SilentlyContinue
        Remove-Item Env:\PR25_STUB_API_PORT -ErrorAction SilentlyContinue
        Remove-Item Env:\PR25_STUB_PORT_WARNING -ErrorAction SilentlyContinue
        if ($null -ne $apiProcess) {
            Stop-Process -Id $apiProcess.Id -Force -ErrorAction SilentlyContinue
        }
        Remove-Item -LiteralPath $stubDirectory -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# The contract of scripts/verify.ps1. Every scenario asserts the REAL exit
# code of the script and the categories of its output.
# The contract of scripts/verify.ps1. Every scenario asserts the REAL exit
# code of the script and the categories of its output.
#
# The `Ping`, `PingError` and `PingMode` keys describe the ANSWER of
# `celery inspect --json ping`:
#
#   Ping      - the nodes that answer with {"ok": "pong"}
#   PingError - the nodes that answer with an error instead
#   PingMode  - "json" (the real answer), "no-reply" (Celery's exit code
#               69 and its message on stderr), "empty" (a command that
#               succeeds and answers nothing) or "malformed" (a broken
#               JSON document)
$Scenarios = @(
    @{
        Name = "core mode: healthy datastores without a worker is a core-only pass"
        Core = $true
        Db = "ok"
        Redis = "ok"
        Workers = "none"
        Ping = "none"
        PingError = "none"
        PingMode = "json"
        Beat = "none"
        Api = "core"
        ExitCode = 0
        ExpectOutput = @("Core checks passed", "The application is NOT fully ready", "[OK]")
        RejectOutput = @("[FAIL]", "All required checks passed.")
    }

    @{
        Name = "core mode: an unhealthy database fails"
        Core = $true
        Db = "fail"
        Redis = "ok"
        Workers = "none"
        Ping = "none"
        PingError = "none"
        PingMode = "json"
        Beat = "none"
        Api = "core"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "PostgreSQL")
        RejectOutput = @("Core checks passed")
    }

    @{
        Name = "core mode: an unhealthy Redis fails"
        Core = $true
        Db = "ok"
        Redis = "fail"
        Workers = "none"
        Ping = "none"
        PingError = "none"
        PingMode = "json"
        Beat = "none"
        Api = "core"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "Redis")
        RejectOutput = @("Core checks passed")
    }

    @{
        Name = "core mode: a partial worker fleet does not fail the core verification"
        Core = $true
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest"
        Ping = "worker-ingest"
        PingError = "none"
        PingMode = "json"
        Beat = "none"
        Api = "ready"
        ExitCode = 0
        ExpectOutput = @("[OK]")
        RejectOutput = @("[FAIL]", "every queue consumer")
    }

    @{
        Name = "core mode: the published API port is selected from warning-prefixed Compose output"
        Core = $true
        Db = "ok"
        Redis = "ok"
        Workers = "none"
        Ping = "none"
        PingError = "none"
        PingMode = "json"
        Beat = "none"
        Api = "core"
        PortWarning = "WARNING: retry:42"
        ExitCode = 0
        ExpectOutput = @("probing the api of project 'socopilot-contract' at {api_base}", "GET /metrics -> 200 with Prometheus exposition content", "Core checks passed", "The application is NOT fully ready")
        RejectOutput = @("[FAIL]", "All required checks passed.")
    }

    @{
        Name = "full mode: healthy datastores and responsive workers pass"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-ingest,worker-processing,worker-enrichment"
        PingError = "none"
        PingMode = "json"
        Beat = "running"
        Api = "ready"
        ExitCode = 0
        ExpectOutput = @("All required checks passed.", "fully ready", "the 'worker-ingest' worker answered the Celery ping as 'celery@worker-ingest'", "the 'worker-processing' worker answered the Celery ping as 'celery@worker-processing'", "the 'worker-enrichment' worker answered the Celery ping as 'celery@worker-enrichment'")
        RejectOutput = @("[FAIL]")
    }

    @{
        Name = "full mode: missing workers fail"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "none"
        Ping = "none"
        PingError = "none"
        PingMode = "json"
        Beat = "running"
        Api = "core"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "no Celery worker container is running")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: no worker answers the ping"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "none"
        PingError = "none"
        PingMode = "no-reply"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "the Celery ping through", "failed with exit code 69", "did not answer with a JSON object of node replies")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: only worker-ingest answers the ping"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-ingest"
        PingError = "none"
        PingMode = "json"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "the 'worker-processing' worker did not answer the Celery ping", "the 'worker-enrichment' worker did not answer the Celery ping")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: only worker-processing answers the ping"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-processing"
        PingError = "none"
        PingMode = "json"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "the 'worker-ingest' worker did not answer the Celery ping", "the 'worker-enrichment' worker did not answer the Celery ping")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: only worker-enrichment answers the ping"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-enrichment"
        PingError = "none"
        PingMode = "json"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "the 'worker-ingest' worker did not answer the Celery ping", "the 'worker-processing' worker did not answer the Celery ping")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: worker-ingest is missing from the ping reply"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-processing,worker-enrichment"
        PingError = "none"
        PingMode = "json"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "the 'worker-ingest' worker did not answer the Celery ping", "the 'worker-processing' worker answered the Celery ping as 'celery@worker-processing'", "the 'worker-enrichment' worker answered the Celery ping as 'celery@worker-enrichment'")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: worker-processing is missing from the ping reply"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-ingest,worker-enrichment"
        PingError = "none"
        PingMode = "json"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "the 'worker-processing' worker did not answer the Celery ping", "the 'worker-ingest' worker answered the Celery ping as 'celery@worker-ingest'", "the 'worker-enrichment' worker answered the Celery ping as 'celery@worker-enrichment'")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: worker-enrichment is missing from the ping reply"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-ingest,worker-processing"
        PingError = "none"
        PingMode = "json"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "the 'worker-enrichment' worker did not answer the Celery ping", "the 'worker-ingest' worker answered the Celery ping as 'celery@worker-ingest'", "the 'worker-processing' worker answered the Celery ping as 'celery@worker-processing'")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: worker-ingest answers the ping with an error"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-processing,worker-enrichment"
        PingError = "worker-ingest"
        PingMode = "json"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "the 'worker-ingest' worker answered the Celery ping with an error instead of 'ok: pong'")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: worker-processing answers the ping with an error"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-ingest,worker-enrichment"
        PingError = "worker-processing"
        PingMode = "json"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "the 'worker-processing' worker answered the Celery ping with an error instead of 'ok: pong'")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: worker-enrichment answers the ping with an error"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-ingest,worker-processing"
        PingError = "worker-enrichment"
        PingMode = "json"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "the 'worker-enrichment' worker answered the Celery ping with an error instead of 'ok: pong'")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: the ping answers with malformed JSON"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-ingest,worker-processing,worker-enrichment"
        PingError = "none"
        PingMode = "malformed"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "did not answer with a JSON object of node replies")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: the ping answers with an empty output"
        Core = $false
        Db = "ok"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-ingest,worker-processing,worker-enrichment"
        PingError = "none"
        PingMode = "empty"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "did not answer with a JSON object of node replies")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: an unhealthy database fails"
        Core = $false
        Db = "fail"
        Redis = "ok"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-ingest,worker-processing,worker-enrichment"
        PingError = "none"
        PingMode = "json"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "PostgreSQL")
        RejectOutput = @("All required checks passed.")
    }

    @{
        Name = "full mode: an unhealthy Redis fails"
        Core = $false
        Db = "ok"
        Redis = "fail"
        Workers = "worker-ingest,worker-processing,worker-enrichment"
        Ping = "worker-ingest,worker-processing,worker-enrichment"
        PingError = "none"
        PingMode = "json"
        Beat = "running"
        Api = "ready"
        ExitCode = 1
        ExpectOutput = @("[FAIL]", "Redis")
        RejectOutput = @("All required checks passed.")
    }
)

Write-Host "=== verify.ps1 contract tests ==="

if (-not (Test-Path -LiteralPath $VerifyScript)) {
    Write-Host "FAIL - the script under test is missing: $VerifyScript"
    $script:Failed = $script:Failed + 1
}
elseif (-not (Get-Command chmod -ErrorAction SilentlyContinue)) {
    # The stub of `docker` is a POSIX shell script, so the harness needs a
    # POSIX shell. The CI job runs it on ubuntu.
    Write-Host 'skipped - the harness needs a POSIX shell for the stub of `docker`'
    $script:Skipped = $script:Skipped + 1
}
else {
    foreach ($scenario in $Scenarios) {
        Write-Host "running: $($scenario.Name)"
        $result = $null
        $failureReason = ""
        try {
            $result = Invoke-Verification -Scenario $scenario
        }
        catch {
            # A scenario that cannot run at all is a FAILURE of that
            # scenario, not the end of the harness: the other scenarios
            # still have to run and to report.
            $failureReason = $_.Exception.Message
        }

        $ok = $true
        $detail = ""
        $output = ""
        if ($null -eq $result) {
            $ok = $false
            $detail = "the scenario could not run: $failureReason"
        }
        else {
            if ($result.ExitCode -ne $scenario.ExitCode) {
                $ok = $false
                $detail = "expected exit code $($scenario.ExitCode), got $($result.ExitCode)"
            }
            $apiBase = ""
            if ($result.ContainsKey("ApiBase")) { $apiBase = [string]$result.ApiBase }
            foreach ($needle in $scenario.ExpectOutput) {
                $expected = $needle.Replace("{api_base}", $apiBase)
                if (-not $result.Output.Contains($expected)) {
                    $ok = $false
                    $detail = "$detail; the output does not contain '$expected'"
                }
            }
            foreach ($needle in $scenario.RejectOutput) {
                $rejected = $needle.Replace("{api_base}", $apiBase)
                if ($result.Output.Contains($rejected)) {
                    $ok = $false
                    $detail = "$detail; the output must not contain '$rejected'"
                }
            }
            if (-not $ok) {
                # The output of the script under test, so that the reason
                # of the failure is readable without the job log. It is
                # bounded: the output of a verification is a report, not a
                # log file.
                $output = $result.Output
                if ($output.Length -gt 4000) {
                    $output = $output.Substring($output.Length - 4000)
                }
            }
        }
        Write-Check -Name $scenario.Name -Ok $ok -Detail $detail -Output $output
    }
}

Write-Host ""
Write-Host "$script:Passed passed, $script:Failed failed, $script:Skipped skipped."
if ($script:Failed -gt 0) {
    exit 1
}
if ($script:Skipped -gt 0) {
    # A skipped scenario is an UNVERIFIED control: the contract of
    # verify.ps1 is only proven when every scenario really ran.
    Write-Host "the contract was not verified: at least one scenario was skipped."
    exit 1
}
exit 0
