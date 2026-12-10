#!/usr/bin/env python3
"""Bounded runtime smoke test for the SOCoPilot `monitoring` profile.

The test starts the core API stack plus Prometheus and Grafana in an
ISOLATED Compose project, proves that the stack comes up and that the
monitoring path really works, and then removes only that project again.

It never downloads an embedding model, never starts a worker, never calls an
external provider and never touches a production or persistent database.

Standard library only, so the same file runs on Linux/WSL and on Windows.

    python scripts/smoke_monitoring.py

Exit status 0 means every required check passed.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = REPO_ROOT / "docker" / "docker-compose.yml"
ROOT_ENV_FILE = REPO_ROOT / ".env"
GRAFANA_ENV_FILE = REPO_ROOT / "docker" / "grafana.env"

MONITORING_PROFILE = "monitoring"
REQUESTED_SERVICES = ("api", "prometheus", "grafana")

# The services the core monitoring topology is expected to contain, derived
# from the Compose dependency graph rather than assumed.
EXPECTED_SERVICES = {"postgres", "redis", "api", "prometheus", "grafana"}

# Services that must NOT be created by a monitoring-only startup.
FORBIDDEN_SERVICES = {
    "ollama",
    "ollama-pull",
    "worker-ingest",
    "worker-processing",
    "worker-enrichment",
    "celery-beat",
    "nginx",
    "opensearch",
}

# Host ports the core monitoring topology is expected to publish.
EXPECTED_PORTS = {5432, 6379, 8000, 9090, 3001}

DASHBOARD_UIDS = ("socopilot-overview", "socopilot-phase2")
DATASOURCE_UID = "socopilot-prometheus"

API_BASE = "http://127.0.0.1:8000"
PROMETHEUS_BASE = "http://127.0.0.1:9090"
GRAFANA_BASE = "http://127.0.0.1:3001"

BOUNDED_BODY_CHARS = 800
BOUNDED_LOG_LINES = 40


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def bounded(text: str, limit: int = BOUNDED_BODY_CHARS) -> str:
    """Return at most `limit` characters of `text`."""
    if text is None:
        return ""
    text = str(text)
    if len(text) <= limit:
        return text
    return text[:limit] + f"... [{len(text) - limit} more characters]"


@dataclass
class CommandResult:
    argv: Sequence[str]
    returncode: int
    stdout: str
    stderr: str

    @property
    def output(self) -> str:
        return (self.stdout or "") + (("\n" + self.stderr) if self.stderr else "")

    def redacted(self) -> str:
        return " ".join(self.argv)


@dataclass
class SmokeFailure(Exception):
    """A failed stage, with the diagnostics needed to act on it."""

    stage: str
    message: str
    detail: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        Exception.__init__(self, self.message)


def run(
    argv: Sequence[str],
    *,
    timeout: float = 120.0,
    cwd: Path | None = None,
    input_text: str | None = None,
) -> CommandResult:
    """Run a command and capture its output. Never raises on a non-zero exit."""
    try:
        completed = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(cwd) if cwd else None,
            input=input_text,
            check=False,
        )
    except FileNotFoundError as exc:
        return CommandResult(argv, 127, "", str(exc))
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        err = exc.stderr or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", "replace")
        return CommandResult(argv, 124, out, f"{err}\n[timeout after {timeout}s]")
    return CommandResult(argv, completed.returncode, completed.stdout or "", completed.stderr or "")


def http_get(
    url: str,
    *,
    timeout: float = 15.0,
    basic_auth: tuple[str, str] | None = None,
) -> tuple[int, str]:
    """GET a URL. Returns (status, body); status 0 means the request failed."""
    request = urllib.request.Request(url, method="GET")
    if basic_auth is not None:
        token = base64.b64encode(
            f"{basic_auth[0]}:{basic_auth[1]}".encode()
        ).decode("ascii")
        request.add_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
            return int(response.status), body
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")
        except (OSError, ValueError):  # pragma: no cover - defensive
            body = ""
        return int(exc.code), body
    except urllib.error.URLError as exc:
        return 0, str(getattr(exc, "reason", exc))
    except Exception as exc:  # noqa: BLE001 - the smoke test must report, never crash
        return 0, f"{type(exc).__name__}: {exc}"


def parse_json(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def parse_host_port(mapping: Any) -> int | None:
    """The host port of a Compose port mapping.

    Two shapes have to be understood:

    * the raw YAML short syntax, e.g. "127.0.0.1:5432:5432" or "5432:5432";
    * the normalized object that `docker compose config --format json`
      renders, e.g. {"target": 5432, "published": "5432", "protocol": "tcp",
      "mode": "ingress", "host_ip": "127.0.0.1"}. The host port is the
      `published` field; `target` is the CONTAINER port.

    A mapping that publishes a random host port has no checkable host port
    and is reported as unknown.
    """
    if isinstance(mapping, dict):
        published = mapping.get("published")
        if published is None:
            return None
        try:
            return int(str(published).strip())
        except ValueError:
            return None

    text = str(mapping).strip()
    if "/" in text:
        text = text.split("/", 1)[0]
    parts = text.split(":")
    try:
        if len(parts) == 3:
            return int(parts[1])
        if len(parts) == 2:
            return int(parts[0])
    except ValueError:
        return None
    return None


def read_env_assignments(path: Path) -> dict[str, str]:
    """Read the active KEY=VALUE assignments of an environment file."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export "):
            stripped = stripped[7:].strip()
        if "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        values[key.strip()] = value.strip()
    return values


def port_is_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """True when something already listens on (or binds) host:port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1.0)
        if probe.connect_ex((host, port)) == 0:
            return True
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((host, port))
        except OSError:
            return True
    return False


# --------------------------------------------------------------------------
# The smoke test
# --------------------------------------------------------------------------


class MonitoringSmokeTest:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.repo_root = Path(args.repo_root).resolve()
        self.compose_file = Path(args.compose_file).resolve()
        self.env_file = Path(args.env_file).resolve()
        # argparse derives the attribute name from the option: --grafana-env
        # becomes `grafana_env`. Reading a different name here would raise an
        # AttributeError before the first stage ran.
        self.grafana_env_file = Path(args.grafana_env).resolve()
        self.project = args.project or (
            f"socopilot-d1-smoke-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        )
        self.compose_model: dict[str, Any] = {}
        self.services: dict[str, Any] = {}
        self.grafana_auth: tuple[str, str] | None = None
        # Every credential value this run knows about. They are used to
        # authenticate and to redact, and they are never printed.
        self.secrets: list[str] = []
        # Teardown is only ever performed for a project this run created.
        self.owns_project = False
        self.started = False
        self.evidence: list[str] = []

    # -- credential hygiene ------------------------------------------------

    def remember_secret(self, value: str) -> None:
        """Remember a credential value so that it can be redacted."""
        if value and value not in self.secrets:
            self.secrets.append(value)

    def redact(self, text: str) -> str:
        """Remove every known credential value from a piece of text.

        A Compose failure that resolves an environment file can echo the
        offending content. Nothing this script prints may ever carry a
        credential value.
        """
        if not text:
            return ""
        for secret in self.secrets:
            if secret and secret in text:
                text = text.replace(secret, "***REDACTED***")
        return text

    # -- compose plumbing --------------------------------------------------

    def compose_cmd(self, *args: str, profiles: Iterable[str] = ()) -> list[str]:
        cmd = [
            "docker",
            "compose",
            "--project-name",
            self.project,
            "--env-file",
            str(self.env_file),
            "-f",
            str(self.compose_file),
        ]
        for profile in profiles:
            cmd += ["--profile", profile]
        cmd += list(args)
        return cmd

    def compose(
        self,
        *args: str,
        profiles: Iterable[str] = (),
        timeout: float = 180.0,
        check: bool = True,
        stage: str = "",
    ) -> CommandResult:
        argv = self.compose_cmd(*args, profiles=profiles)
        result = run(argv, timeout=timeout, cwd=self.repo_root)
        if check and result.returncode != 0:
            raise SmokeFailure(
                stage or "compose",
                f"`{' '.join(argv)}` exited {result.returncode}",
                {
                    "command": result.redacted(),
                    "output": bounded(self.redact(result.output), 2000),
                },
            )
        return result

    # -- stages ------------------------------------------------------------

    def stage(self, name: str) -> None:
        print(f"[stage] {name}", flush=True)

    def ok(self, message: str) -> None:
        print(f"[ok]   {message}", flush=True)
        self.evidence.append(message)

    def fail(self, stage: str, message: str, **detail: Any) -> None:
        raise SmokeFailure(stage, message, detail)

    def step_preflight(self) -> None:
        self.stage("preflight: environment files, ports and Compose model")

        for path, label, example in (
            (self.env_file, "root .env", REPO_ROOT / ".env.example"),
            (
                self.grafana_env_file,
                "docker/grafana.env",
                REPO_ROOT / "docker" / "grafana.env.example",
            ),
        ):
            if not path.exists():
                self.fail(
                    "preflight",
                    f"the {label} file is missing: {path}",
                    remedy=(
                        "Create it from the tracked example before running the smoke test:\n"
                        f"  cp {example} {path}"
                    ),
                )
        self.ok(f"environment files present: {self.env_file}, {self.grafana_env_file}")

        grafana_values = read_env_assignments(self.grafana_env_file)
        missing = [
            key
            for key in ("GF_SECURITY_ADMIN_USER", "GF_SECURITY_ADMIN_PASSWORD")
            if not grafana_values.get(key)
        ]
        if missing:
            self.fail(
                "preflight",
                f"docker/grafana.env does not assign: {', '.join(missing)}",
                remedy="Add both Grafana keys to docker/grafana.env.",
            )
        # The values are used to authenticate and to redact, never printed.
        self.grafana_auth = (
            grafana_values["GF_SECURITY_ADMIN_USER"],
            grafana_values["GF_SECURITY_ADMIN_PASSWORD"],
        )
        self.remember_secret(grafana_values["GF_SECURITY_ADMIN_USER"])
        self.remember_secret(grafana_values["GF_SECURITY_ADMIN_PASSWORD"])
        self.ok("docker/grafana.env assigns both Grafana credentials (values not displayed)")

        # The project must be one this run may own. Tearing down a project
        # that already exists would stop somebody else's stack.
        self.step_project_ownership()

        result = self.compose(
            "config",
            "--format",
            "json",
            profiles=(MONITORING_PROFILE,),
            timeout=90.0,
            stage="preflight",
        )
        model = parse_json(result.stdout)
        if not isinstance(model, dict):
            self.fail(
                "preflight",
                "docker compose config did not return a JSON model",
                output=bounded(self.redact(result.output), 2000),
                remedy="Use a Docker Compose v2 build that supports `config --format json`.",
            )
        self.compose_model = model
        self.services = model.get("services") or {}
        self.ok("Compose configuration renders")

        self.step_dependency_graph()

        expected_ports = self.published_ports()
        if expected_ports != EXPECTED_PORTS:
            self.fail(
                "preflight",
                "the selected topology does not publish the expected host ports",
                expected=sorted(EXPECTED_PORTS),
                actual=sorted(expected_ports),
                remedy="Reconcile docker/docker-compose.yml with the documented topology.",
            )
        self.ok(f"the selected topology publishes exactly {sorted(expected_ports)}")

        occupied = sorted(port for port in expected_ports if port_is_in_use(port))
        if occupied:
            self.fail(
                "preflight",
                f"host port(s) already in use: {occupied}",
                ports=occupied,
                remedy=(
                    "Stop whatever already owns those ports and re-run. The smoke test never "
                    "stops or kills a process or container it does not own."
                ),
            )
        self.ok(f"host ports {sorted(expected_ports)} are free")

        self.ok(f"Compose project name: {self.project}")

    def step_project_ownership(self) -> None:
        """Refuse to reuse a project that already exists.

        The teardown runs `docker compose down --remove-orphans` on the
        project. That is only safe for a project this run created: applying
        it to a running development stack would stop and remove it. The
        project name is therefore claimed exclusively before anything is
        started.
        """
        existing = run(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                f"label=com.docker.compose.project={self.project}",
                "--format",
                "{{.ID}}",
            ],
            timeout=60.0,
        )
        if existing.returncode != 0:
            self.fail(
                "preflight",
                "could not inspect the Docker daemon to claim the project",
                output=bounded(self.redact(existing.output), 1000),
                remedy="The smoke test needs a working Docker daemon.",
            )
        if existing.stdout.strip():
            self.fail(
                "preflight",
                f"the Compose project '{self.project}' already exists",
                containers=bounded(existing.stdout.strip(), 500),
                remedy=(
                    "The smoke test only creates and removes a project of its own. "
                    "Choose another name with --project, or remove that project first."
                ),
            )
        self.owns_project = True
        self.ok(f"the project '{self.project}' does not exist yet and is claimed by this run")

    def step_dependency_graph(self) -> None:
        """Derive the effective service set from the Compose dependency graph."""
        selected: set[str] = set()
        pending = list(REQUESTED_SERVICES)

        while pending:
            name = pending.pop()
            if name in selected:
                continue
            if name not in self.services:
                self.fail(
                    "preflight",
                    f"the Compose file does not define the service '{name}'",
                    remedy="Check docker/docker-compose.yml.",
                )
            selected.add(name)
            depends = self.services[name].get("depends_on") or {}
            if isinstance(depends, dict):
                pending.extend(depends.keys())
            elif isinstance(depends, list):
                pending.extend(depends)

        if selected != EXPECTED_SERVICES:
            self.fail(
                "preflight",
                "the dependency closure of the requested services is not the expected core topology",
                expected=sorted(EXPECTED_SERVICES),
                actual=sorted(selected),
                remedy="Reconcile docker/docker-compose.yml with the documented topology.",
            )

        leaked = selected & FORBIDDEN_SERVICES
        if leaked:
            self.fail(
                "preflight",
                f"the monitoring topology would start forbidden service(s): {sorted(leaked)}",
                remedy="Remove the transitive dependency on the ai/workers profiles.",
            )
        self.ok(f"dependency closure is exactly {sorted(selected)} - no ai, no workers")

    def published_ports(self) -> set[int]:
        """The host ports published by the selected core topology."""
        ports: set[int] = set()
        for name, service in self.services.items():
            if name not in EXPECTED_SERVICES:
                continue
            for mapping in service.get("ports") or []:
                port = parse_host_port(mapping)
                if port is not None:
                    ports.add(port)
        return ports

    def step_start(self) -> None:
        self.stage("start: core API plus monitoring")
        # The project was claimed in the preflight, so a partially failed
        # `up` still leaves a project this run may remove.
        self.started = True
        self.compose(
            "up",
            "-d",
            *REQUESTED_SERVICES,
            profiles=(MONITORING_PROFILE,),
            timeout=900.0,
            stage="start",
        )
        self.ok(f"docker compose up -d {' '.join(REQUESTED_SERVICES)} accepted")

        self.step_container_inventory()

    def step_container_inventory(self) -> None:
        """Inspect every container of this project, including stopped ones."""
        result = run(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                f"label=com.docker.compose.project={self.project}",
                "--format",
                "{{.Label \"com.docker.compose.service\"}}",
            ],
            timeout=60.0,
        )
        if result.returncode != 0:
            self.fail(
                "start",
                "could not list the containers of the smoke project",
                output=bounded(self.redact(result.output), 1000),
            )
        created = {line.strip() for line in result.stdout.splitlines() if line.strip()}

        leaked = created & FORBIDDEN_SERVICES
        if leaked:
            self.fail(
                "start",
                f"the monitoring startup created forbidden container(s): {sorted(leaked)}",
                created=sorted(created),
                remedy="A monitoring-only startup must never create Ollama, the model pull or a worker.",
            )
        if not created:
            self.fail(
                "start",
                "the smoke project created no containers at all",
                remedy="Inspect `docker compose ps` for the project.",
            )
        self.ok(f"containers created: {sorted(created)} - no ollama, no model pull, no worker")

    def step_wait_healthy(self) -> None:
        self.stage("wait: PostgreSQL healthy")

        deadline = time.monotonic() + self.args.timeout
        last = ""
        while time.monotonic() < deadline:
            result = self.compose(
                "ps",
                "--all",
                "--format",
                "{{.Service}}\t{{.State}}\t{{.Health}}",
                profiles=(MONITORING_PROFILE,),
                timeout=60.0,
                check=False,
            )
            lines = [line for line in result.stdout.splitlines() if line.strip()]
            state = {line.split("\t")[0]: line for line in lines if "\t" in line}
            postgres = state.get("postgres", "")
            last = postgres
            if "healthy" in postgres:
                self.ok("the PostgreSQL container reports healthy")
                return
            time.sleep(3.0)

        self.fail(
            "wait",
            "the PostgreSQL container did not become healthy in time",
            container_state=bounded(last),
            remedy="Check `docker compose logs postgres` for the project.",
        )

    def step_datastores(self) -> None:
        self.stage("datastores: SELECT 1, pgvector and Redis PING")

        select_one = self.compose(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            "socopilot",
            "-d",
            "socopilot",
            "-tAc",
            "SELECT 1",
            timeout=90.0,
            check=False,
            stage="datastores",
        )
        if select_one.returncode != 0 or "1" not in select_one.stdout:
            self.fail(
                "datastores",
                "SELECT 1 did not succeed inside the PostgreSQL container",
                output=bounded(self.redact(select_one.output)),
                remedy="Check the PostgreSQL container logs for the project.",
            )
        self.ok("SELECT 1 succeeded inside the PostgreSQL container")

        extension = self.compose(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            "socopilot",
            "-d",
            "socopilot",
            "-tAc",
            "SELECT extversion FROM pg_extension WHERE extname='vector'",
            timeout=90.0,
            check=False,
            stage="datastores",
        )
        if extension.returncode != 0 or not extension.stdout.strip():
            self.fail(
                "datastores",
                "the pgvector extension is not installed in the database",
                output=bounded(self.redact(extension.output)),
                remedy="The postgres service must use the pgvector/pgvector image.",
            )
        self.ok(f"the pgvector extension is present (version {extension.stdout.strip()})")

        ping = self.compose(
            "exec",
            "-T",
            "redis",
            "redis-cli",
            "ping",
            timeout=60.0,
            check=False,
            stage="datastores",
        )
        if ping.returncode != 0 or "PONG" not in ping.stdout.upper():
            self.fail(
                "datastores",
                "Redis did not answer PING",
                output=bounded(self.redact(ping.output)),
                remedy="Check the Redis container logs for the project.",
            )
        self.ok("Redis answered PING")

    def step_api(self) -> None:
        self.stage("API: process liveness, exposition content and honest health")

        deadline = time.monotonic() + self.args.timeout
        status, body = 0, ""
        while time.monotonic() < deadline:
            status, body = http_get(f"{API_BASE}/metrics", timeout=10.0)
            if status == 200:
                break
            time.sleep(3.0)
        if status != 200:
            self.fail(
                "api",
                f"GET /metrics returned HTTP {status}",
                body=bounded(self.redact(body)),
                remedy="Check `docker compose logs api` for the project.",
            )
        if "# HELP" not in body or "# TYPE" not in body:
            self.fail(
                "api",
                "GET /metrics returned 200 but not Prometheus exposition content",
                body=bounded(self.redact(body)),
                remedy="Check that prometheus_fastapi_instrumentator is still mounted.",
            )
        self.ok("GET /metrics returns HTTP 200 with Prometheus exposition content")

        for endpoint in ("/api/v1/health", "/api/v1/ready"):
            status, body = http_get(f"{API_BASE}{endpoint}", timeout=20.0)
            document = parse_json(body)
            if not isinstance(document, dict) or "checks" not in document:
                self.fail(
                    "api",
                    f"GET {endpoint} did not return the health document",
                    http_status=status,
                    body=bounded(self.redact(body)),
                    remedy="Inspect the API logs for the project.",
                )
            checks = document.get("checks") or {}
            database = str(checks.get("database"))
            redis = str(checks.get("redis"))
            celery = str(checks.get("celery"))

            if database != "ok":
                self.fail(
                    "api",
                    f"GET {endpoint} reports database={database}",
                    http_status=status,
                    body=bounded(self.redact(body)),
                    remedy="The API could not reach PostgreSQL.",
                )
            if redis != "ok":
                self.fail(
                    "api",
                    f"GET {endpoint} reports redis={redis}",
                    http_status=status,
                    body=bounded(self.redact(body)),
                    remedy="The API could not reach Redis.",
                )
            if celery == "ok":
                # No worker was started by this project, so a celery answer can
                # only come from a worker that shares the broker. Flag it, but
                # do not fail the test: it does not invalidate what is being
                # proven here.
                print(
                    f"[warn] GET {endpoint} reports celery=ok although no worker "
                    "was started in this project - an external worker shares the broker.",
                    flush=True,
                )
            self.ok(
                f"GET {endpoint} -> HTTP {status}, status='{document.get('status')}', "
                f"database=ok, redis=ok, celery={celery} (expected in core mode)"
            )

    def step_prometheus(self) -> None:
        self.stage("Prometheus: scrape target up")

        deadline = time.monotonic() + self.args.timeout
        last: Any = None
        while time.monotonic() < deadline:
            status, body = http_get(
                f"{PROMETHEUS_BASE}/api/v1/query?"
                + urllib.parse.urlencode({"query": 'up{job="socopilot-api"}'}),
                timeout=15.0,
            )
            if status == 200:
                document = parse_json(body)
                last = document
                if isinstance(document, dict) and document.get("status") == "success":
                    results = (document.get("data") or {}).get("result") or []
                    if results:
                        value = results[0].get("value") or [None, None]
                        if str(value[1]) == "1":
                            self.ok('Prometheus reports up{job="socopilot-api"} == 1')
                            return
            time.sleep(3.0)

        self.fail(
            "prometheus",
            'Prometheus never reported up{job="socopilot-api"} == 1',
            last_response=bounded(json.dumps(last) if last is not None else "", 1500),
            remedy="Check the Prometheus container logs and the scrape configuration.",
        )

    def step_http_metric_has_data(self) -> None:
        self.stage("Prometheus: an HTTP metric series carries data")

        # Generate real traffic. The instrumentator counts every instrumented
        # route, so the health routes are driven on purpose: the series must
        # be non-empty because of real API traffic, not only because the
        # metrics endpoint itself was scraped.
        for _ in range(5):
            http_get(f"{API_BASE}/api/v1/health", timeout=20.0)
            http_get(f"{API_BASE}/api/v1/ready", timeout=20.0)

        query = "http_requests_total"
        deadline = time.monotonic() + self.args.timeout
        last: Any = None
        while time.monotonic() < deadline:
            status, body = http_get(
                f"{PROMETHEUS_BASE}/api/v1/query?" + urllib.parse.urlencode({"query": query}),
                timeout=15.0,
            )
            if status == 200:
                document = parse_json(body)
                last = document
                if isinstance(document, dict) and document.get("status") == "success":
                    results = (document.get("data") or {}).get("result") or []
                    if results:
                        self.ok(
                            f"Prometheus holds a non-empty {query} series "
                            f"({len(results)} series) after real traffic"
                        )
                        return
            time.sleep(3.0)

        self.fail(
            "prometheus",
            f"no {query} series carried data after generating traffic",
            last_response=bounded(json.dumps(last) if last is not None else "", 1500),
            remedy="Allow one scrape interval (15s) to elapse, then re-run the smoke test.",
        )

    def step_grafana(self) -> None:
        self.stage("Grafana: health, datasource and dashboards")

        status, body = http_get(f"{GRAFANA_BASE}/api/health", timeout=20.0)
        if status != 200:
            self.fail(
                "grafana",
                f"GET /api/health returned HTTP {status}",
                body=bounded(self.redact(body)),
                remedy="Check `docker compose logs grafana` for the project.",
            )
        self.ok("Grafana /api/health returns HTTP 200")

        status, body = http_get(
            f"{GRAFANA_BASE}/api/datasources/uid/{DATASOURCE_UID}",
            timeout=20.0,
            basic_auth=self.grafana_auth,
        )
        datasource = parse_json(body)
        if status != 200 or not isinstance(datasource, dict):
            self.fail(
                "grafana",
                f"the Prometheus datasource '{DATASOURCE_UID}' is not provisioned",
                http_status=status,
                body=bounded(self.redact(body)),
                remedy="Check the Grafana provisioning logs and the datasource UID.",
            )
        url = str(datasource.get("url"))
        if url != "http://prometheus:9090":
            self.fail(
                "grafana",
                f"the provisioned datasource points at '{url}' instead of http://prometheus:9090",
                body=bounded(self.redact(body)),
            )
        self.ok(f"the Prometheus datasource '{DATASOURCE_UID}' is provisioned and points at {url}")

        for uid in DASHBOARD_UIDS:
            status, body = http_get(
                f"{GRAFANA_BASE}/api/dashboards/uid/{uid}",
                timeout=20.0,
                basic_auth=self.grafana_auth,
            )
            document = parse_json(body)
            if status != 200 or not isinstance(document, dict):
                self.fail(
                    "grafana",
                    f"the dashboard '{uid}' did not load",
                    http_status=status,
                    body=bounded(self.redact(body)),
                    remedy="Check that the dashboard JSON files are mounted and valid.",
                )
            self.ok(f"the dashboard '{uid}' loads")

        expressions = self.dashboard_expressions()
        if not expressions:
            self.fail(
                "grafana",
                "no dashboard PromQL expression could be extracted",
                remedy="Check the dashboard JSON files under infra/grafana.",
            )
        for expression in expressions:
            url = (
                f"{GRAFANA_BASE}/api/datasources/proxy/uid/{DATASOURCE_UID}/api/v1/query?"
                + urllib.parse.urlencode({"query": expression})
            )
            status, body = http_get(url, timeout=30.0, basic_auth=self.grafana_auth)
            document = parse_json(body)
            if status != 200 or not isinstance(document, dict) or document.get("status") != "success":
                self.fail(
                    "grafana",
                    "a dashboard expression did not execute through the Grafana datasource",
                    expression=expression,
                    http_status=status,
                    body=bounded(self.redact(body)),
                    remedy="The expression may be invalid PromQL or the datasource unreachable.",
                )
        self.ok(
            f"all {len(expressions)} dashboard PromQL expressions executed through the "
            "Grafana datasource proxy"
        )

    def dashboard_expressions(self) -> list[str]:
        """Extract every PromQL expression from the provisioned dashboard JSON."""
        expressions: list[str] = []
        json_dir = (
            self.repo_root / "infra" / "grafana" / "provisioning" / "dashboards" / "json"
        )
        for path in sorted(json_dir.glob("*.json")):
            document = parse_json(path.read_text(encoding="utf-8"))
            if not isinstance(document, dict):
                continue
            stack = list(document.get("panels") or [])
            while stack:
                panel = stack.pop()
                if not isinstance(panel, dict):
                    continue
                for target in panel.get("targets") or []:
                    if isinstance(target, dict) and target.get("expr"):
                        expressions.append(str(target["expr"]))
                stack.extend(panel.get("panels") or [])
        return expressions

    # -- failure diagnostics ------------------------------------------------

    def diagnostics(self) -> None:
        print()
        print("=" * 78, flush=True)
        print("SMOKE TEST FAILED - diagnostics", flush=True)
        print("=" * 78, flush=True)
        print(f"Compose project : {self.project}", flush=True)
        print(f"Compose file    : {self.compose_file}", flush=True)
        print(f"Environment file: {self.env_file}", flush=True)

        print(flush=True)
        print("-- containers of this project (all states) --", flush=True)
        result = run(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                f"label=com.docker.compose.project={self.project}",
                "--format",
                "{{.Names}}\t{{.Label \"com.docker.compose.service\"}}\t{{.State}}\t{{.Status}}",
            ],
            timeout=60.0,
        )
        print(bounded(self.redact(result.output), 3000) or "(none)", flush=True)

        for service in ("api", "prometheus", "grafana", "postgres", "redis"):
            logs = self.compose(
                "logs",
                "--no-color",
                "--tail",
                str(BOUNDED_LOG_LINES),
                service,
                profiles=(MONITORING_PROFILE,),
                timeout=60.0,
                check=False,
            )
            if logs.output.strip():
                print(flush=True)
                print(f"-- logs (tail {BOUNDED_LOG_LINES}): {service} --", flush=True)
                print(bounded(self.redact(logs.output), 3000), flush=True)

    # -- cleanup -------------------------------------------------------------

    def cleanup(self) -> tuple[bool, list[str]]:
        """Remove the project this run created.

        Returns (teardown_succeeded, preserved_volume_names). The teardown is
        only ever attempted for a project this run claimed, so it can never
        stop somebody else's stack.
        """
        print(flush=True)

        if not self.owns_project:
            print(
                "note: this run did not claim the project, so nothing is removed.",
                flush=True,
            )
            return True, []

        self.stage("cleanup: removing only the smoke project")

        result = self.compose(
            "down",
            "--remove-orphans",
            profiles=(MONITORING_PROFILE,),
            timeout=300.0,
            check=False,
        )
        torn_down = result.returncode == 0
        if not torn_down:
            print(
                f"warning: `docker compose down` exited {result.returncode}; the project "
                f"'{self.project}' may still exist.",
                flush=True,
            )
            print(
                f"  remove it with: docker compose --project-name {self.project} "
                f"--env-file {self.env_file} -f {self.compose_file} down",
                flush=True,
            )
        print(
            "note: `down` was run WITHOUT --volumes; the project's named volumes are preserved.",
            flush=True,
        )

        volumes = run(
            [
                "docker",
                "volume",
                "ls",
                "--filter",
                f"label=com.docker.compose.project={self.project}",
                "--format",
                "{{.Name}}",
            ],
            timeout=60.0,
        )
        remaining = [line.strip() for line in volumes.stdout.splitlines() if line.strip()]
        if remaining:
            print("preserved named volumes:", flush=True)
            for name in remaining:
                print(f"  - {name}", flush=True)
        else:
            print("preserved named volumes: (none reported)", flush=True)
        return torn_down, remaining

    # -- orchestration -------------------------------------------------------

    def run_all(self) -> None:
        self.step_preflight()
        self.step_start()
        self.step_wait_healthy()
        self.step_datastores()
        self.step_api()
        self.step_prometheus()
        self.step_http_metric_has_data()
        self.step_grafana()
        # Re-check the inventory at the very end: the whole run must have
        # created nothing beyond the core monitoring topology.
        self.step_container_inventory()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Bounded runtime smoke test for the SOCoPilot monitoring profile."
    )
    parser.add_argument(
        "--repo-root",
        default=str(REPO_ROOT),
        help="repository root (default: the parent of scripts/)",
    )
    parser.add_argument(
        "--compose-file",
        default=str(COMPOSE_FILE),
        help="path to the authoritative Compose file",
    )
    parser.add_argument(
        "--env-file",
        default=str(ROOT_ENV_FILE),
        help="repository-root environment file used for Compose interpolation",
    )
    parser.add_argument(
        "--grafana-env",
        default=str(GRAFANA_ENV_FILE),
        help="Grafana-only environment file",
    )
    parser.add_argument(
        "--project",
        default="",
        help="Compose project name (default: a unique socopilot-d1-smoke-* name)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=180.0,
        help="per-stage deadline in seconds (default: 180)",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="leave the smoke project running after the test",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not shutil.which("docker"):
        print(
            "ERROR: the `docker` command is not available on this machine.",
            file=sys.stderr,
        )
        return 2

    test = MonitoringSmokeTest(args)
    exit_code = 0
    try:
        test.run_all()
    except SmokeFailure as failure:
        print(file=sys.stderr)
        print(f"FAILED at stage '{failure.stage}': {failure.message}", file=sys.stderr)
        for key, value in failure.detail.items():
            print(f"  {key}: {test.redact(str(value))}", file=sys.stderr)
        try:
            test.diagnostics()
        except Exception as error:  # noqa: BLE001 - diagnostics must never mask the cause
            print(f"  (diagnostics failed: {type(error).__name__}: {error})", file=sys.stderr)
        exit_code = 1
    except KeyboardInterrupt:
        print(file=sys.stderr)
        print("interrupted", file=sys.stderr)
        exit_code = 130
    except Exception as error:  # noqa: BLE001 - an unexpected error must still tear down
        print(file=sys.stderr)
        print(f"FAILED with an unexpected {type(error).__name__}: {error}", file=sys.stderr)
        exit_code = 1
    finally:
        # The teardown always runs, whatever happened above, so a failed run
        # never leaves containers and ports behind.
        if not args.keep:
            torn_down, _ = test.cleanup()
            if not torn_down and exit_code == 0:
                print(
                    "ERROR: the smoke checks passed but the project could not be "
                    "removed; the run is reported as failed.",
                    file=sys.stderr,
                )
                exit_code = 1

    if exit_code != 0:
        print(file=sys.stderr)
        print(
            "Remediation: the stack is defined in docker/docker-compose.yml; the "
            "monitoring entry points are scripts/dev.ps1 and this smoke test.",
            file=sys.stderr,
        )
        return exit_code

    print(flush=True)
    print("All smoke checks passed.", flush=True)
    for line in test.evidence:
        print(f"  - {line}", flush=True)

    if args.keep:
        print(flush=True)
        print(f"The project '{test.project}' was left running (--keep).", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
