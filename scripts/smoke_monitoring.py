#!/usr/bin/env python3
"""Bounded runtime smoke test for the SOCoPilot `monitoring` profile.

The test starts the core API stack plus Prometheus and Grafana in an
ISOLATED Compose project, proves that the stack comes up and that the
monitoring path really works, and then removes only that project again.

It never downloads an embedding model, never starts a worker, never calls an
external provider and never touches a production or persistent database.

Standard library only, so the same file runs on Linux/WSL and on Windows.

    python scripts/smoke_monitoring.py

`--timeout` is the deadline of EVERY stage: each stage gets its own finite
budget, every subprocess and HTTP request inside it is bounded by the time
that is left, and a result that arrives after the deadline is never accepted.

Exit status 0 means every required check passed.
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import math
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
import uuid
from collections.abc import Callable, Iterable, Sequence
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
GRAFANA_ENV_EXAMPLE = REPO_ROOT / "docker" / "grafana.env.example"

MONITORING_PROFILE = "monitoring"
REQUESTED_SERVICES = ("api", "prometheus", "grafana")

# The default PREFIX of the isolated Compose project. The final project name
# is the prefix plus a per-invocation suffix, so it is never shared.
DEFAULT_PROJECT_PREFIX = "socopilot-d1-smoke"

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

# Fixed host ports the core monitoring topology is expected to publish.
API_HOST_PORT = 8000
PROMETHEUS_HOST_PORT = 9090

DASHBOARD_UIDS = ("socopilot-overview", "socopilot-phase2")
DATASOURCE_UID = "socopilot-prometheus"

GRAFANA_BASE = "http://127.0.0.1:{port}"
POSTGRES_HOST_PORT_ENV = "SOCOPILOT_POSTGRES_HOST_PORT"
DEFAULT_POSTGRES_HOST_PORT = 5432
REDIS_HOST_PORT_ENV = "SOCOPILOT_REDIS_HOST_PORT"
DEFAULT_REDIS_HOST_PORT = 6379
GRAFANA_HOST_PORT_ENV = "SOCOPILOT_GRAFANA_HOST_PORT"
DEFAULT_GRAFANA_HOST_PORT = 3001

# The health and readiness routes the traffic proof is constrained to. The
# instrumentator labels the counter with the matched route path, so these
# are the handler label values that must exist in the exposition.
API_HEALTH_ROUTE = "/api/v1/health"
API_READY_ROUTE = "/api/v1/ready"
API_PROBE_ROUTES = (API_HEALTH_ROUTE, API_READY_ROUTE)

BOUNDED_BODY_CHARS = 800
BOUNDED_LOG_LINES = 40

# The largest response body the smoke test reads. A health document, a
# Prometheus exposition and a dashboard are kilobytes; anything beyond this
# limit is a runaway server, not an answer this test needs.
MAX_RESPONSE_BYTES = 8 * 1024 * 1024

# The Compose model uses `env_file` with `required: false`, which only the
# long env_file syntax supports. That syntax arrived with Docker Compose
# v2.24.0 (compose-go v2.0.0-beta.3); v2.23.x only knows a plain string.
MIN_COMPOSE_VERSION = (2, 24, 0)

# Per-operation maximums. Every one of them is additionally bounded by the
# time that is left in the current stage.
STARTUP_TIMEOUT_SECONDS = 900.0
TEARDOWN_TIMEOUT_SECONDS = 300.0
COMMAND_TIMEOUT_SECONDS = 60.0
HTTP_TIMEOUT_SECONDS = 30.0
POLL_INTERVAL_SECONDS = 3.0
GRAFANA_POLL_INTERVAL_SECONDS = 3.0

# Time budgets for the separated phases (measured in Phase 3-4).
PULL_TIMEOUT_SECONDS = 300.0
BUILD_TIMEOUT_SECONDS = 300.0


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


def validate_timeout(value: str) -> float:
    """A stage deadline must be a finite, positive number of seconds."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(
            f"the timeout must be a number of seconds, got {value!r}"
        ) from None
    if not math.isfinite(seconds):
        raise argparse.ArgumentTypeError(
            f"the timeout must be a finite number of seconds, got {value!r}"
        )
    if seconds <= 0:
        raise argparse.ArgumentTypeError(f"the timeout must be greater than zero, got {value!r}")
    return seconds


def parse_version(text: str) -> tuple[int, int, int] | None:
    """The first `major.minor.patch` in a version string."""
    match = re.search(r"v?(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0))


@dataclass
class Deadline:
    """A finite, monotonic deadline for one stage.

    `time.monotonic()` is used on purpose: it never moves backwards, so a
    wall-clock adjustment cannot extend or shorten a stage.
    """

    seconds: float
    stage: str
    started: float = field(default_factory=time.monotonic)

    def __post_init__(self) -> None:
        if not math.isfinite(self.seconds) or self.seconds <= 0:
            raise ValueError(f"a stage deadline must be finite and positive, got {self.seconds!r}")

    def remaining(self) -> float:
        """The seconds that are left in this stage."""
        return max(0.0, self.seconds - (time.monotonic() - self.started))

    def expired(self) -> bool:
        return self.remaining() <= 0.0

    def budget(self, cap: float) -> float:
        """The timeout of a single operation.

        It is the operation's own maximum, bounded by the time that is left
        in the stage: a 60 second command can never run inside a one second
        stage. The result is never LARGER than the time that is left - the
        operation may not extend the budget it is bound to.
        """
        remaining = self.remaining()
        if remaining <= 0:
            raise SmokeFailure(
                self.stage,
                f"the '{self.stage}' stage exceeded its {self.seconds:g}s deadline",
            )
        return min(cap, remaining)

    def sleep(self, seconds: float) -> None:
        """Sleep, but never longer than the time that is left."""
        remaining = self.remaining()
        if remaining <= 0:
            return
        time.sleep(max(0.0, min(seconds, remaining)))

    def assert_fresh(self) -> None:
        """Reject a result that arrives after the deadline."""
        if self.expired():
            raise SmokeFailure(
                self.stage,
                f"the '{self.stage}' stage exceeded its {self.seconds:g}s deadline",
            )


@dataclass
class CommandResult:
    argv: Sequence[str]
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    timeout_seconds: float | None = None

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
    env: dict[str, str] | None = None,
) -> CommandResult:
    """Run a command and capture its output. Never raises on a non-zero exit."""
    try:
        completed = subprocess.run(
            list(argv),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=str(cwd) if cwd else None,
            input=input_text,
            env=env,
            check=False,
        )
    except FileNotFoundError as exc:
        return CommandResult(argv, 127, "", str(exc), timed_out=False, timeout_seconds=None)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if exc.stdout is not None else ""
        err = exc.stderr if exc.stderr is not None else ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", errors="replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", errors="replace")
        return CommandResult(argv, 124, out, err, timed_out=True, timeout_seconds=timeout)
    return CommandResult(argv, completed.returncode, completed.stdout or "", completed.stderr or "", timed_out=False, timeout_seconds=None)


# The environment keys whose VALUES are credentials. Compose renders them
# into the resolved model, and a failing `docker compose` can echo the
# environment file it could not parse.
#
# The redaction below is the SECOND line of defence and it does not need to
# know the value, only the key: it therefore also covers a credential that
# was never registered - for example one that leaked BEFORE the resolved
# model was parsed, which is exactly what the Compose preflight does.
#
# The keys of this repository are covered by the pattern: `GF_*` (the
# Grafana credentials), `*_PASSWORD` (`POSTGRES_PASSWORD`), `*_API_KEY`
# (`ABUSEIPDB_API_KEY`, `VIRUSTOTAL_API_KEY`, ...) and `SECRET_KEY` - the
# signing key of the application itself, which the bare word `SECRET`
# would NOT cover, because the underscore behind it is a word character
# and there is no word boundary there.
#
# The VALUE is matched in these shapes, and the order matters:
#
#   1. a TERMINATED quoted value: `"alpha beta"` - the whole content is
#      masked. An escaped quote inside it (`\"`) belongs to the value, so
#      the mask never stops in the middle of the secret;
#   2. an UNTERMINATED quoted value: `"alpha beta gamma` - the quote is
#      never closed, so the value runs to the end of the line. This is the
#      FAIL-CLOSED case: without it a regex that stops at the first
#      whitespace would mask `"alpha` and leave `beta gamma` - most of
#      the secret - in the output;
#   3. an UNQUOTED value: `alpha`. It is masked up to the next strong
#      delimiter or to the end of the line, because an unquoted value
#      that contains spaces cannot be delimited: `PASSWORD=alpha beta`
#      is `alpha` for a dotenv parser and `alpha beta` for a human, and
#      the redaction has to be right for the second one as well.
#
# A value that cannot be delimited is therefore masked TO THE END OF ITS
# LINE, because there is no way to tell where the value ends.
SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)"
    r"(?P<key>\b(?:GF_[A-Z0-9_]+|[A-Z0-9_.-]*(?:PASSWORD|PASSWD|SECRET_?KEY|SECRET|TOKEN|API_?KEY|PRIVATE_KEY|CREDENTIALS?)\b))"
    r"(?P<separator>[\"']?\s*[=:]\s*)"
    r"(?:"
    r"\"(?P<double>(?:[^\"\\\n]|\\.)*)\""
    r"|'(?P<single>(?:[^'\\\n]|\\.)*)'"
    r"|\"(?P<double_open>(?:[^\"\\\n]|\\.)*)"
    r"|'(?P<single_open>(?:[^'\\\n]|\\.)*)"
    r"|(?P<bare>[^\n,;)\]}]*)"
    r")"
)


def redact_sensitive_assignments(text: str) -> str:
    """Mask the VALUE of every sensitive environment key in `text`.

    The key is kept, because the key NAME is the useful part of a
    diagnostic; the value is replaced. Both the `KEY=value` form of an
    environment file and the `"KEY": "value"` form of a rendered Compose
    model are covered.

    A value that cannot be delimited - an unterminated quote, or an
    unquoted value with spaces - is masked to the end of its line: the
    whole remainder is treated as the value.
    """
    if not text:
        return ""

    def _mask(match: re.Match[str]) -> str:
        if match.group("double") is not None:
            replacement = '"***REDACTED***"'
        elif match.group("single") is not None:
            replacement = "'***REDACTED***'"
        elif match.group("double_open") is not None:
            # Unterminated: the value runs to the end of the line.
            replacement = '"***REDACTED***'
        elif match.group("single_open") is not None:
            replacement = "'***REDACTED***"
        else:
            replacement = "***REDACTED***"
        return f"{match.group('key')}{match.group('separator')}{replacement}"

    return SENSITIVE_ASSIGNMENT.sub(_mask, text)


# The note that replaces the raw output of a failed Compose command.
#
# Every Compose command resolves the environment files before it does
# anything else, and a file it cannot parse is echoed back WITH ITS
# CONTENT. The preflight runs before the resolved model - and with it the
# known credentials - exists, so there is nothing to redact BY VALUE
# there. The raw output of a Compose command is therefore never printed,
# and the failure says so instead of pretending that it printed nothing.
SUPPRESSED_OUTPUT_NOTE = (
    "suppressed: the raw output of the command is not shown. Every Compose "
    "command resolves the environment files before it does anything else, "
    "and a file it cannot parse is echoed back with its content, so the "
    "output is REDACTED away instead of being printed."
)


class DeadlineExpired(Exception):
    """The absolute deadline of an HTTP operation has passed.

    It is deliberately NOT an `OSError`: `http.client` catches `OSError`
    while it parses the status line and the headers, and it would replace
    the real cause with a generic "Bad Status Line". The real cause has to
    survive, because it is the difference between "the server is slow" and
    "the stage ran out of time".
    """


class _DeadlineSocket(socket.socket):
    """A socket whose every read and write obeys ONE absolute deadline.

    A socket timeout is a PER-OPERATION limit: a server that sends its
    answer one byte at a time keeps every single read inside the socket
    timeout, so the total time of the operation is not bounded at all.
    Here the timeout of every operation is recomputed from the time that
    is LEFT in the stage, which shrinks with every operation, and the
    operation is refused once the deadline has passed. The sum of all
    operations is therefore bounded by the deadline itself and not by the
    number of operations.
    """

    def __init__(self, deadline: Deadline | None, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._deadline = deadline

    def _budget(self) -> float:
        """The seconds this operation may still take."""
        if self._deadline is None:
            timeout = self.gettimeout()
            return float(timeout) if timeout is not None else 0.0
        return self._deadline.remaining()

    def recv_into(self, buffer, nbytes=0, flags=0):  # type: ignore[override]
        budget = self._budget()
        if budget <= 0:
            raise DeadlineExpired(
                "the stage deadline expired while the response was read (the read timed out)"
            )
        self.settimeout(budget)
        try:
            return super().recv_into(buffer, nbytes, flags)
        except TimeoutError as exc:
            raise DeadlineExpired(
                "the stage deadline expired while the response was read (the read timed out)"
            ) from exc

    def sendall(self, data, flags=0):  # type: ignore[override]
        budget = self._budget()
        if budget <= 0:
            raise DeadlineExpired(
                "the stage deadline expired while the request was sent (the write timed out)"
            )
        self.settimeout(budget)
        try:
            return super().sendall(data, flags)
        except TimeoutError as exc:
            raise DeadlineExpired(
                "the stage deadline expired while the request was sent (the write timed out)"
            ) from exc


class _DeadlineConnection(http.client.HTTPConnection):
    """An HTTP connection whose every read and write obeys one deadline.

    The protocol handling stays with `http.client`: the response framing
    (chunked transfer encoding, `Content-Length`, a body that ends with
    the connection) and the status-line parsing are exactly what this
    script has to understand, and they are not re-implemented here. Only
    the socket underneath is replaced, so that the deadline covers the
    connection, the request, the status line, the headers and the body.
    """

    def __init__(
        self,
        host: str,
        port: int,
        *,
        deadline: Deadline | None,
        timeout: float,
    ) -> None:
        super().__init__(host, port=port, timeout=timeout)
        self._deadline = deadline

    def _budget(self) -> float:
        if self._deadline is None:
            return float(self.timeout or 0.0)
        return self._deadline.remaining()

    def connect(self) -> None:
        """Connect with the deadline in force.

        `socket.create_connection` is mirrored here because it always
        creates a plain socket, and the deadline has to live in the socket
        itself.
        """
        last_error: OSError | None = None
        for family, socktype, proto, _canonname, address in socket.getaddrinfo(
            self.host, self.port, 0, socket.SOCK_STREAM
        ):
            sock = _DeadlineSocket(self._deadline, family, socktype, proto)
            try:
                sock.settimeout(self._budget())
                sock.connect(address)
            except TimeoutError as exc:
                sock.close()
                raise DeadlineExpired(
                    "the stage deadline expired while the connection was established "
                    "(the connection timed out)"
                ) from exc
            except OSError as error:
                last_error = error
                sock.close()
                continue
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            if self._deadline is not None and self._deadline.expired():
                sock.close()
                raise DeadlineExpired(
                    "the stage deadline expired while the connection was established "
                    "(the connection timed out)"
                )
            self.sock = sock
            return
        if last_error is not None:
            raise last_error
        raise OSError("getaddrinfo returned an empty list")


def http_get(
    url: str,
    *,
    timeout: float = 15.0,
    basic_auth: tuple[str, str] | None = None,
    deadline: Deadline | None = None,
) -> tuple[int, str]:
    """GET a URL over a DIRECT connection. Returns (status, body).

    The connection is made with `http.client` rather than with
    `urllib`, for three reasons:

    * an ambient `HTTP_PROXY`/`HTTPS_PROXY` environment variable can never
      intercept the request - the Grafana credentials would travel through
      that proxy;
    * ONE absolute deadline covers the WHOLE operation (connect, request,
      status line, headers and body). A socket timeout alone would only
      bound every single read, and a server that answers one byte at a
      time would keep the operation alive far beyond the deadline;
    * a redirect is never followed, so the `Authorization` header can not
      be forwarded to another origin.

    A status of 0 means the request itself failed.
    """
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "http" or not parsed.hostname:
        return 0, f"unsupported URL: {url}"

    budget = timeout
    if deadline is not None:
        budget = min(budget, deadline.remaining())
    if budget <= 0:
        return 0, "the stage deadline expired before the request could start"

    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    connection = None
    try:
        connection = _DeadlineConnection(
            parsed.hostname,
            parsed.port or 80,
            deadline=deadline,
            timeout=budget,
        )
        headers = {"Accept": "*/*", "Connection": "close"}
        if basic_auth is not None:
            token = base64.b64encode(f"{basic_auth[0]}:{basic_auth[1]}".encode()).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        connection.request("GET", path, headers=headers)
        # Every read of the response - the status line, the headers and
        # the body - is bounded by the time that is left in the stage: the
        # socket underneath recomputes its timeout from the deadline
        # before every single operation, so a server that answers one
        # byte at a time can not outlive the deadline either.
        response = connection.getresponse()

        chunks: list[bytes] = []
        received = 0
        while True:
            chunk = response.read1(65536)
            if not chunk:
                break
            received += len(chunk)
            if received > MAX_RESPONSE_BYTES:
                return 0, (
                    f"the response is larger than the {MAX_RESPONSE_BYTES} byte limit of this test"
                )
            chunks.append(chunk)
        return int(response.status), b"".join(chunks).decode("utf-8", "replace")
    except DeadlineExpired as exc:
        # The stage ran out of time. The message says so, and the result is
        # NOT a response: a late answer is never accepted.
        return 0, str(exc)
    except Exception as exc:  # noqa: BLE001 - the smoke test must report, never crash
        return 0, f"{type(exc).__name__}: {exc}"
    finally:
        if connection is not None:
            connection.close()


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


def validate_host_port(value: str, environment_name: str) -> int:
    """Validate a host port environment setting before any Docker command."""
    message = (
        f"{environment_name} must be an ASCII decimal TCP port from 1 to 65535"
    )
    if not value or not value.isascii() or not value.isdecimal():
        raise ValueError(message)
    normalized = value.lstrip("0") or "0"
    if len(normalized) > 5:
        raise ValueError(message)
    port = int(normalized)
    if not 1 <= port <= 65535:
        raise ValueError(message)
    return port


def validate_grafana_host_port(value: str) -> int:
    """Validate the shared Grafana host port environment setting."""
    return validate_host_port(value, GRAFANA_HOST_PORT_ENV)


def parse_compose_ps(output: str) -> dict[str, dict[str, str]]:
    """Parse `docker compose ps --format "{{.Service}}\\t{{.State}}\\t{{.Health}}"`.

    The service name, the state and the health status are read
    independently, so `unhealthy` can never be mistaken for `healthy`.
    """
    services: dict[str, dict[str, str]] = {}
    for line in output.splitlines():
        if "\t" not in line:
            continue
        fields = line.split("\t")
        if not fields[0].strip():
            continue
        services[fields[0].strip()] = {
            "state": fields[1].strip() if len(fields) > 1 else "",
            "health": fields[2].strip() if len(fields) > 2 else "",
        }
    return services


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
        self.postgres_host_port = validate_host_port(
            os.environ.get(
                POSTGRES_HOST_PORT_ENV, str(DEFAULT_POSTGRES_HOST_PORT)
            ),
            POSTGRES_HOST_PORT_ENV,
        )
        self.redis_host_port = validate_host_port(
            os.environ.get(REDIS_HOST_PORT_ENV, str(DEFAULT_REDIS_HOST_PORT)),
            REDIS_HOST_PORT_ENV,
        )
        self.grafana_host_port = validate_grafana_host_port(
            os.environ.get(
                GRAFANA_HOST_PORT_ENV, str(DEFAULT_GRAFANA_HOST_PORT)
            )
        )
        self.api_base = f"http://127.0.0.1:{API_HOST_PORT}"
        self.prometheus_base = f"http://127.0.0.1:{PROMETHEUS_HOST_PORT}"
        self.grafana_base = GRAFANA_BASE.format(port=self.grafana_host_port)
        self.expected_ports = {
            self.postgres_host_port,
            self.redis_host_port,
            API_HOST_PORT,
            PROMETHEUS_HOST_PORT,
            self.grafana_host_port,
        }
        self.args = args
        self.repo_root = Path(args.repo_root).resolve()
        self.compose_file = Path(args.compose_file).resolve()
        self.env_file = Path(args.env_file).resolve()
        # argparse derives the attribute name from the option name, so every
        # attribute this constructor reads has to be produced by the parser
        # below. Reading a name the parser does not produce raises an
        # AttributeError before the first stage ran.
        # An explicit project name is reserved for intentional reuse of a
        # project-derived prebuilt image. Otherwise, each run remains unique.
        self.project = args.project_name or (
            f"{args.project or DEFAULT_PROJECT_PREFIX}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        )
        self.api_image = args.api_image or f"{self.project}-api:latest"
        self.compose_env = os.environ.copy()
        self.compose_env["SOCOPILOT_API_IMAGE"] = self.api_image
        self.compose_model: dict[str, Any] = {}
        self.services: dict[str, Any] = {}
        self.grafana_auth: tuple[str, str] | None = None
        # Every credential value this run knows about. They are used to
        # authenticate and to redact, and they are never printed.
        self.secrets: list[str] = []
        # Teardown is only ever performed for a project this run created.
        self.owns_project = False
        self.evidence: list[str] = []

    # -- credential hygiene ------------------------------------------------

    def remember_secret(self, value: str) -> None:
        """Remember a credential value so that it can be redacted."""
        if value and value not in self.secrets:
            self.secrets.append(value)

    def redact(self, text: str) -> str:
        """Remove every credential value from a piece of text.

        A Compose failure that resolves an environment file can echo the
        offending content. Nothing this script prints may ever carry a
        credential value.

        Two layers of defence:

        * every credential value this run knows about is replaced
          literally;
        * every ASSIGNMENT of a sensitive environment key is masked, even
          when the value was never registered. The Compose preflight can
          fail BEFORE the resolved model was parsed, and at that moment
          no credential is known yet - the key-based redaction is what
          keeps the diagnostics of that failure free of credentials.
        """
        if not text:
            return ""
        for secret in self.secrets:
            if secret and secret in text:
                text = text.replace(secret, "***REDACTED***")
        return redact_sensitive_assignments(text)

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
        result = run(argv, timeout=timeout, cwd=self.repo_root, env=self.compose_env)
        if check and result.returncode != 0:
            # The diagnostic carries the stage, the CATEGORY of the command
            # and its exit code - and NOT the output of the command.
            #
            # Every Compose command resolves the environment files before
            # it does anything else, and a file it cannot parse is echoed
            # back WITH ITS CONTENT. The preflight runs before the
            # resolved model - and with it the known credentials - exists,
            # so there is nothing to redact BY VALUE here, and a key based
            # redaction is the last line of defence rather than the first.
            # The raw output is therefore suppressed, and the failure says
            # that it was suppressed instead of silently dropping it.
            raise SmokeFailure(
                stage or "compose",
                self.redact(f"`{' '.join(argv)}` exited {result.returncode}"),
                {
                    "command": result.redacted(),
                    "command_category": args[0] if args else "compose",
                    "exit_code": result.returncode,
                    "output": SUPPRESSED_OUTPUT_NOTE,
                    "timed_out": result.timed_out,
                    "timeout_seconds": result.timeout_seconds,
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

    # -- polling -----------------------------------------------------------

    def poll_http(
        self,
        url: str,
        deadline: Deadline,
        *,
        stage: str,
        accept: Callable[[int, str], bool],
        interval: float = POLL_INTERVAL_SECONDS,
    ) -> tuple[int, str]:
        """Poll a URL until `accept` is satisfied or the deadline expires.

        A successful response that arrives after the deadline is rejected:
        the stage really did run out of time.
        """
        last_status, last_body = 0, ""
        while True:
            if deadline.expired():
                self.fail(
                    stage,
                    f"the stage exceeded its {deadline.seconds:g}s deadline while polling {url}",
                    http_status=last_status,
                    body=bounded(self.redact(last_body)),
                )
            last_status, last_body = http_get(
                url,
                timeout=deadline.budget(HTTP_TIMEOUT_SECONDS),
                deadline=deadline,
            )
            if accept(last_status, last_body):
                if deadline.expired():
                    self.fail(
                        stage,
                        f"a successful response arrived after the {deadline.seconds:g}s "
                        "stage deadline",
                        url=url,
                        http_status=last_status,
                    )
                return last_status, last_body
            deadline.sleep(interval)

    # -- preflight ---------------------------------------------------------

    def step_compose_version(self, deadline: Deadline) -> None:
        """The Compose model needs the long env_file syntax."""
        text = ""
        version = None
        for argv in (
            ["docker", "compose", "version", "--short"],
            ["docker", "compose", "version"],
        ):
            result = run(argv, timeout=deadline.budget(COMMAND_TIMEOUT_SECONDS))
            text = (result.stdout or "") + "\n" + (result.stderr or "")
            version = parse_version(text)
            if version is not None:
                break

        if version is None:
            self.fail(
                "preflight",
                "could not determine the Docker Compose version",
                output=bounded(self.redact(text), 500),
                remedy="Install Docker Compose and make sure `docker compose version` works.",
            )
        if version < MIN_COMPOSE_VERSION:
            required = ".".join(str(part) for part in MIN_COMPOSE_VERSION)
            found = ".".join(str(part) for part in version)
            self.fail(
                "preflight",
                f"Docker Compose {found} is too old; {required} or later is required",
                remedy=(
                    "The Compose model uses `env_file` with `required: false`, which only "
                    f"the long env_file syntax of Docker Compose {required} and later "
                    "supports. Upgrade Docker Compose, or remove the long syntax."
                ),
            )
        found = ".".join(str(part) for part in version)
        self.ok(
            f"Docker Compose {found} satisfies the minimum v{MIN_COMPOSE_VERSION[0]}.{MIN_COMPOSE_VERSION[1]}.{MIN_COMPOSE_VERSION[2]}"
        )

    def step_project_ownership(self, deadline: Deadline) -> None:
        """Refuse to continue when the project already exists.

        The teardown runs `docker compose down --remove-orphans` on the
        project. That is only safe for a project this run created: applying
        it to a running development stack would stop and remove it.

        By default, the project name is unique per invocation. An explicit
        --project-name can intentionally select a fixed name, so this check
        refuses to touch any containers or networks already carrying it.

        Containers, networks, and volumes are all a hard stop. Volumes are
        retained during cleanup, so reusing a project name would reuse state.
        """
        containers = self._project_resources(
            ["docker", "ps", "-a", "--format", "{{.ID}}"], deadline
        )
        networks = self._project_resources(
            ["docker", "network", "ls", "--format", "{{.Name}}"], deadline
        )
        volumes = self._project_resources(
            ["docker", "volume", "ls", "--format", "{{.Name}}"], deadline
        )

        if containers or networks or volumes:
            self.fail(
                "preflight",
                f"the Compose project '{self.project}' already exists",
                containers=bounded(containers, 500),
                networks=bounded(networks, 500),
                volumes=bounded(volumes, 500),
                remedy=(
                    "The smoke test only creates and removes a project of its own. "
                    "Remove that project first, or pass a different --project/--project-name."
                ),
            )
        self.ok(f"the project '{self.project}' does not exist yet")

    def step_prebuilt_api_image(self, deadline: Deadline) -> None:
        """Fail closed unless the selected project's API image is local."""
        if not self.args.skip_api_build:
            return
        self.stage(f"preflight: verifying local API image {self.api_image}")
        result = run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", self.api_image],
            timeout=deadline.budget(COMMAND_TIMEOUT_SECONDS),
        )
        if result.returncode != 0 or not result.stdout.strip():
            self.fail(
                "preflight",
                f"the requested local API image '{self.api_image}' is unavailable",
                remedy=(
                    "Build the API image with the selected Compose project name, or "
                    "omit --skip-api-build to let the harness build it."
                ),
            )
        self.ok(f"the local API image '{self.api_image}' is available")

    def _project_resources(self, argv: Sequence[str], deadline: Deadline) -> str:
        """The resources of this project that carry its Compose label."""
        result = run(
            [
                *argv,
                "--filter",
                f"label=com.docker.compose.project={self.project}",
            ],
            timeout=deadline.budget(COMMAND_TIMEOUT_SECONDS),
        )
        if result.returncode != 0:
            self.fail(
                "preflight",
                "could not inspect the Docker daemon to claim the project",
                output=bounded(self.redact(result.output), 1000),
                remedy="The smoke test needs a working Docker daemon.",
            )
        return result.stdout.strip()

    def step_preflight(self) -> None:
        self.stage("preflight: environment files, ports and Compose model")

        deadline = Deadline(self.args.timeout, "preflight")

        if not self.env_file.exists():
            self.fail(
                "preflight",
                f"the root .env file is missing: {self.env_file}",
                remedy=(
                    "Create it from the tracked example before running the smoke test:\n"
                    f"  cp {REPO_ROOT / '.env.example'} {self.env_file}"
                ),
            )
        self.ok(f"the root .env file is present: {self.env_file}")

        self.step_compose_version(deadline)
        self.step_project_ownership(deadline)
        self.step_prebuilt_api_image(deadline)

        result = self.compose(
            "config",
            "--format",
            "json",
            profiles=(MONITORING_PROFILE,),
            timeout=deadline.budget(COMMAND_TIMEOUT_SECONDS),
            stage="preflight",
        )
        deadline.assert_fresh()
        model = parse_json(result.stdout)
        if not isinstance(model, dict):
            self.fail(
                "preflight",
                "docker compose config did not return a JSON model",
                # The output of this command is the resolved model, and a
                # model that does not parse is reported with its raw
                # output. It is suppressed like the output of every other
                # Compose command.
                output=SUPPRESSED_OUTPUT_NOTE,
                remedy="Use a Docker Compose v2 build that supports `config --format json`.",
            )
        self.compose_model = model
        self.services = model.get("services") or {}
        resolved_api_image = str((self.services.get("api") or {}).get("image") or "")
        if resolved_api_image and resolved_api_image != self.api_image:
            self.fail(
                "preflight",
                "the resolved API image does not match the selected image",
                remedy="Use one --api-image value and ensure Compose interpolation is not overridden.",
            )
        self.ok("Compose configuration renders with the selected API image")

        # The Grafana credentials are read from the RESOLVED Compose model,
        # not from a hand-written dotenv parser: Compose owns the quoting,
        # the comments, the interpolation and the escaping rules, and the
        # model is exactly what the container will receive.
        self.step_grafana_credentials()

        self.step_dependency_graph()

        effective_ports = self.service_host_ports()
        self.postgres_host_port = effective_ports["postgres"]
        self.redis_host_port = effective_ports["redis"]
        self.grafana_host_port = effective_ports["grafana"]
        self.grafana_base = GRAFANA_BASE.format(port=self.grafana_host_port)
        effective_host_ports = {
            "PostgreSQL": self.postgres_host_port,
            "Redis": self.redis_host_port,
            "API": API_HOST_PORT,
            "Prometheus": PROMETHEUS_HOST_PORT,
            "Grafana": self.grafana_host_port,
        }
        self.validate_distinct_host_ports(effective_host_ports)
        self.expected_ports = set(effective_host_ports.values())
        expected_ports = self.published_ports()
        if expected_ports != self.expected_ports:
            self.fail(
                "preflight",
                "the selected topology does not publish the expected host ports",
                expected=sorted(self.expected_ports),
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

    def step_pull_images(self, deadline: Deadline) -> None:
        """Pull external images needed for the monitoring topology.

        This stage pulls the PostgreSQL, Redis, Prometheus and Grafana images
        from their registries. The API image is handled separately by the
        build or local-image verification stages, so it is not included here.
        """
        self.stage("pull: external images for postgres, redis, prometheus, grafana")
        self.compose(
            "pull",
            "postgres",
            "redis",
            "prometheus",
            "grafana",
            profiles=(MONITORING_PROFILE,),
            timeout=deadline.budget(PULL_TIMEOUT_SECONDS),
            stage="pull",
        )
        deadline.assert_fresh()
        self.ok("external images pulled")

    def step_build_api(self, deadline: Deadline) -> None:
        """Build the API image separately.

        This stage builds the API container image from the tracked Dockerfile.
        No `--no-cache` is used so that existing layers are leveraged when
        running repetitively.
        """
        self.stage("build: API image from Dockerfile")
        self.compose(
            "build",
            "api",
            timeout=deadline.budget(BUILD_TIMEOUT_SECONDS),
            stage="build",
        )
        deadline.assert_fresh()
        self.ok("API image built")

    def step_grafana_credentials(self) -> None:
        """Take the Grafana credentials from the resolved Compose model."""
        grafana = self.services.get("grafana") or {}
        environment = grafana.get("environment") or {}
        if not isinstance(environment, dict):
            self.fail(
                "preflight",
                "the resolved Grafana service has no environment",
                remedy=("The Compose model must declare the grafana service with its environment."),
            )

        missing = [
            key
            for key in ("GF_SECURITY_ADMIN_USER", "GF_SECURITY_ADMIN_PASSWORD")
            if not str(environment.get(key) or "").strip()
        ]
        if missing:
            self.fail(
                "preflight",
                f"the resolved Grafana environment does not assign: {', '.join(missing)}",
                remedy=(
                    f"Create {GRAFANA_ENV_FILE} from {GRAFANA_ENV_EXAMPLE} and assign both "
                    "Grafana credentials. The Compose model reads that file for the "
                    "grafana service only."
                ),
            )

        user = str(environment["GF_SECURITY_ADMIN_USER"])
        password = str(environment["GF_SECURITY_ADMIN_PASSWORD"])
        # The values are used to authenticate and to redact, never printed.
        self.grafana_auth = (user, password)
        self.remember_secret(user)
        self.remember_secret(password)
        self.ok(
            "the resolved Compose model assigns both Grafana credentials (values not displayed)"
        )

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

    def validate_distinct_host_ports(self, ports_by_service: dict[str, int]) -> None:
        """Reject ambiguous host bindings before any pull/build/start operation."""
        owners: dict[int, list[str]] = {}
        for service, port in ports_by_service.items():
            owners.setdefault(port, []).append(service)
        conflicts = {
            str(port): services
            for port, services in owners.items()
            if len(services) > 1
        }
        if conflicts:
            summary = "; ".join(
                f"port {port}: {', '.join(services)}"
                for port, services in conflicts.items()
            )
            self.fail(
                "preflight",
                f"host port collision(s): {summary}",
                conflicts=conflicts,
                remedy="Configure a distinct host port for each core service.",
            )

    def service_host_ports(self) -> dict[str, int]:
        """Return validated host ports from Compose's resolved model."""
        result: dict[str, int] = {}
        for service, variable in (("postgres", POSTGRES_HOST_PORT_ENV),
                                  ("redis", REDIS_HOST_PORT_ENV),
                                  ("grafana", GRAFANA_HOST_PORT_ENV)):
            mappings = (self.services.get(service) or {}).get("ports") or []
            host = next((parse_host_port(item) for item in mappings
                         if parse_host_port(item) is not None), None)
            if host is None:
                self.fail("preflight", f"the {service} host port is unresolved")
            result[service] = validate_host_port(str(host), variable)
        return result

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

    # -- startup -----------------------------------------------------------

    def step_start(self) -> None:
        deadline = Deadline(self.args.timeout, "start")
        self.stage("start: core API plus monitoring")
        # The teardown is armed HERE and not earlier: this is the first
        # moment this invocation creates anything, so from here on a
        # partially failed `up` still leaves a project this run may remove.
        self.owns_project = True
        self.compose(
            "up",
            "--no-build",
            "--pull",
            "never",
            "-d",
            *REQUESTED_SERVICES,
            profiles=(MONITORING_PROFILE,),
            timeout=deadline.budget(STARTUP_TIMEOUT_SECONDS),
            stage="start",
        )
        deadline.assert_fresh()
        self.ok(
            f"docker compose up --no-build --pull never -d {' '.join(REQUESTED_SERVICES)} accepted"
        )

        self.step_container_inventory(deadline)

    def step_container_inventory(self, deadline: Deadline) -> None:
        """Inspect every container of this project, including stopped ones."""
        result = run(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                f"label=com.docker.compose.project={self.project}",
                "--format",
                '{{.Label "com.docker.compose.service"}}',
            ],
            timeout=deadline.budget(COMMAND_TIMEOUT_SECONDS),
        )
        if result.returncode != 0:
            self.fail(
                "start",
                "could not list the containers of the smoke project",
                output=bounded(self.redact(result.output), 1000),
            )
        # The listing must still be inside the stage: a `docker ps` that
        # returns after the deadline is a timeout, not a success. The
        # command is bounded by the time that was left when it started, so
        # a slow daemon can still answer inside the last moments of the
        # stage - and that answer must not be accepted as a topology.
        deadline.assert_fresh()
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

    # -- datastores --------------------------------------------------------

    def step_wait_healthy(self) -> None:
        deadline = Deadline(self.args.timeout, "wait")
        self.stage("wait: PostgreSQL healthy")

        last = ""
        while True:
            if deadline.expired():
                self.fail(
                    "wait",
                    f"the PostgreSQL container did not become healthy within {deadline.seconds:g}s",
                    container_state=bounded(last),
                    remedy="Check `docker compose logs postgres` for the project.",
                )
            result = self.compose(
                "ps",
                "--all",
                "--format",
                "{{.Service}}\t{{.State}}\t{{.Health}}",
                profiles=(MONITORING_PROFILE,),
                timeout=deadline.budget(COMMAND_TIMEOUT_SECONDS),
                check=False,
                stage="wait",
            )
            if result.returncode != 0:
                # The command itself failed: that is not a health state.
                last = f"`compose ps` exited {result.returncode}"
            else:
                services = parse_compose_ps(result.stdout)
                postgres = services.get("postgres") or {}
                # The health field is read on its own and compared exactly:
                # "unhealthy" contains "healthy" and must never be accepted.
                health = postgres.get("health", "")
                last = f"state={postgres.get('state', '')} health={health or '(none)'}"
                if health == "healthy":
                    # The result must still be inside the stage: a health
                    # state that arrives after the deadline is a timeout,
                    # not a success.
                    deadline.assert_fresh()
                    self.ok("the PostgreSQL container reports healthy")
                    return
            deadline.sleep(POLL_INTERVAL_SECONDS)

    def step_datastores(self) -> None:
        deadline = Deadline(self.args.timeout, "datastores")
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
            timeout=deadline.budget(COMMAND_TIMEOUT_SECONDS),
            check=False,
            stage="datastores",
        )
        if select_one.returncode != 0 or select_one.stdout.strip() != "1":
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
            timeout=deadline.budget(COMMAND_TIMEOUT_SECONDS),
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
            timeout=deadline.budget(COMMAND_TIMEOUT_SECONDS),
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

    # -- API ----------------------------------------------------------------

    def step_api(self) -> None:
        deadline = Deadline(self.args.timeout, "api")
        self.stage("API: process liveness, exposition content and honest health")

        status, body = self.poll_http(
            f"{self.api_base}/metrics",
            deadline,
            stage="api",
            accept=lambda code, text: code == 200,
        )
        if "# HELP" not in body or "# TYPE" not in body:
            self.fail(
                "api",
                "GET /metrics returned 200 but not Prometheus exposition content",
                body=bounded(self.redact(body)),
                remedy="Check that prometheus_fastapi_instrumentator is still mounted.",
            )
        self.ok("GET /metrics returns HTTP 200 with Prometheus exposition content")

        for endpoint in API_PROBE_ROUTES:
            status, body = http_get(
                f"{self.api_base}{endpoint}",
                timeout=deadline.budget(HTTP_TIMEOUT_SECONDS),
                deadline=deadline,
            )
            deadline.assert_fresh()
            document = parse_json(body)
            if not isinstance(document, dict) or not isinstance(document.get("checks"), dict):
                self.fail(
                    "api",
                    f"GET {endpoint} did not return the health document",
                    http_status=status,
                    body=bounded(self.redact(body)),
                    remedy="Inspect the API logs for the project.",
                )
            checks = document["checks"]
            database = str(checks.get("database"))
            redis = str(checks.get("redis"))
            celery = str(checks.get("celery"))
            overall = str(document.get("status"))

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

            # The API answers HTTP 503 with status 'down' as soon as one
            # subsystem is not ok, and HTTP 200 with status 'ok' only when
            # every subsystem is ok. Both relationships are part of the
            # contract and are checked here.
            if celery == "ok":
                if overall != "ok" or status != 200:
                    self.fail(
                        "api",
                        f"GET {endpoint} reports every subsystem ok but status="
                        f"'{overall}' with HTTP {status} (expected 'ok' with HTTP 200)",
                        http_status=status,
                        body=bounded(self.redact(body)),
                    )
                self.ok(
                    f"GET {endpoint} -> HTTP 200, status='ok', database=ok, redis=ok, "
                    "celery=ok - the application is fully ready"
                )
            else:
                if overall != "down" or status != 503:
                    self.fail(
                        "api",
                        f"GET {endpoint} reports celery={celery} but status='{overall}' "
                        f"with HTTP {status} (expected 'down' with HTTP 503)",
                        http_status=status,
                        body=bounded(self.redact(body)),
                        remedy=(
                            "No worker runs in this project, so the API must report the "
                            "core-mode contract: HTTP 503 with status 'down'."
                        ),
                    )
                self.ok(
                    f"GET {endpoint} -> HTTP 503, status='down', database=ok, redis=ok, "
                    f"celery={celery} - the expected core-mode answer, the application is "
                    "NOT fully ready"
                )

    # -- Prometheus ---------------------------------------------------------

    def query_prometheus(self, query: str, deadline: Deadline) -> float:
        """Run an instant query and return the single scalar it produced."""
        url = f"{self.prometheus_base}/api/v1/query?" + urllib.parse.urlencode({"query": query})
        status, body = http_get(
            url, timeout=deadline.budget(HTTP_TIMEOUT_SECONDS), deadline=deadline
        )
        deadline.assert_fresh()
        if status != 200:
            self.fail(
                "prometheus",
                f"the Prometheus query returned HTTP {status}",
                query=query,
                body=bounded(self.redact(body)),
            )
        document = parse_json(body)
        if not isinstance(document, dict) or document.get("status") != "success":
            self.fail(
                "prometheus",
                "the Prometheus query did not succeed",
                query=query,
                body=bounded(self.redact(body)),
            )
        results = (document.get("data") or {}).get("result") or []
        if not results:
            return 0.0
        value = results[0].get("value") or []
        if len(value) < 2:
            return 0.0
        try:
            return float(value[1])
        except (TypeError, ValueError):
            return 0.0

    def prometheus_api_job(self) -> str:
        """The scrape job that collects the API's exposition.

        The job name is read from the tracked Prometheus configuration
        instead of being hard-coded, so the traffic proof is constrained to
        the job that really scrapes `api:8000/metrics`.
        """
        path = self.repo_root / "infra" / "prometheus" / "prometheus.yml"
        try:
            content = path.read_text(encoding="utf-8")
        except OSError as error:
            self.fail(
                "prometheus",
                f"the Prometheus configuration {path} could not be read",
                path=str(path),
                error=str(error),
            )

        # A tiny, targeted reader: the file is a flat list of scrape jobs,
        # and only the job that scrapes the API's /metrics matters here. The
        # fields of a job are collected FIRST and the job is evaluated
        # afterwards, so the order of the keys in the YAML can never decide
        # whether a valid job qualifies.
        jobs: list[dict[str, str]] = []
        current: dict[str, str] = {}
        for raw in content.splitlines():
            stripped = raw.strip()
            if stripped.startswith("- "):
                stripped = stripped[2:].strip()
            if stripped.startswith("job_name:"):
                if current:
                    jobs.append(current)
                current = {"job_name": stripped.split(":", 1)[1].strip().strip("'\"")}
                continue
            if not current:
                continue
            if stripped.startswith("metrics_path:"):
                current["metrics_path"] = stripped.split(":", 1)[1].strip().strip("'\"")
                continue
            if stripped.startswith("targets:"):
                # EVERY target line of the job is collected: a job may have
                # several static_configs and only the last one may carry
                # the API.
                current.setdefault("targets", []).append(stripped.split(":", 1)[1])
        if current:
            jobs.append(current)

        # The path AND the target have to belong to the SAME job, so an
        # unrelated job can never take over the name that the `up` and the
        # counter queries use.
        matching = [
            job["job_name"]
            for job in jobs
            if job.get("metrics_path") == "/metrics"
            and "api:8000" in " ".join(job.get("targets", []))
        ]
        if not matching:
            self.fail(
                "prometheus",
                "the Prometheus configuration does not scrape api:8000/metrics",
                path=str(path),
                remedy=(
                    "The traffic proof is constrained to the job that scrapes the API's "
                    "exposition endpoint."
                ),
            )
        if len(matching) > 1:
            self.fail(
                "prometheus",
                "the Prometheus configuration scrapes api:8000/metrics from several jobs",
                path=str(path),
                jobs=matching,
                remedy="Exactly one scrape job may collect the API's exposition.",
            )
        return matching[0]

    def step_prometheus(self) -> None:
        deadline = Deadline(self.args.timeout, "prometheus")
        self.stage("Prometheus: scrape target up")

        job = self.prometheus_api_job()
        query = f'up{{job="{job}"}}'
        last: Any = None
        while True:
            if deadline.expired():
                self.fail(
                    "prometheus",
                    f'Prometheus never reported up{{job="{job}"}} == 1 '
                    f"within {deadline.seconds:g}s",
                    last_response=bounded(json.dumps(last) if last is not None else "", 1500),
                    remedy="Check the Prometheus container logs and the scrape configuration.",
                )
            url = f"{self.prometheus_base}/api/v1/query?" + urllib.parse.urlencode({"query": query})
            status, body = http_get(
                url, timeout=deadline.budget(HTTP_TIMEOUT_SECONDS), deadline=deadline
            )
            if status == 200:
                document = parse_json(body)
                last = document
                if isinstance(document, dict) and document.get("status") == "success":
                    results = (document.get("data") or {}).get("result") or []
                    if results:
                        value = results[0].get("value") or [None, "0"]
                        if len(value) > 1 and str(value[1]) == "1":
                            # The scrape result must still be inside the
                            # stage; a late answer is a timeout.
                            deadline.assert_fresh()
                            self.ok(f'Prometheus reports up{{job="{job}"}} == 1')
                            return
            deadline.sleep(POLL_INTERVAL_SECONDS)

    def discover_http_metric(self, deadline: Deadline) -> tuple[str, list[str]]:
        """The request counter and the health route handlers, read from the
        actual instrumentator exposition.

        Nothing is assumed: the metric name and the handler label values are
        taken from what the API really exposes, so a counter that only
        carries the /metrics route can never satisfy the traffic check.
        """
        status, body = http_get(
            f"{self.api_base}/metrics",
            timeout=deadline.budget(HTTP_TIMEOUT_SECONDS),
            deadline=deadline,
        )
        deadline.assert_fresh()
        if status != 200:
            self.fail(
                "prometheus",
                f"GET /metrics returned HTTP {status}",
                body=bounded(self.redact(body)),
            )

        metric_names: set[str] = set()
        handlers: set[str] = set()
        for line in body.splitlines():
            if not line.startswith("http_requests") or "{" not in line:
                continue
            metric_names.add(line.split("{", 1)[0].strip())
            match = re.search(r'handler="([^"]*)"', line)
            if match:
                handlers.add(match.group(1))

        # prometheus_client also exposes the `_created` bookkeeping series of
        # a counter. Only the `_total` series counts requests.
        counters = {name for name in metric_names if name.endswith("_total")}
        if not counters:
            self.fail(
                "prometheus",
                "the API exposition carries no http_requests counter",
                remedy="Check that prometheus_fastapi_instrumentator is still mounted.",
            )

        missing = [route for route in API_PROBE_ROUTES if route not in handlers]
        if missing:
            self.fail(
                "prometheus",
                "the API exposition carries no counter for the verified health route(s)",
                missing=missing,
                handlers=sorted(handlers),
                remedy=(
                    "The traffic check is constrained to the health/readiness routes, so "
                    "their counters must exist in the exposition."
                ),
            )
        return min(counters), list(API_PROBE_ROUTES)

    def step_http_metric_has_data(self) -> None:
        deadline = Deadline(self.args.timeout, "prometheus")
        self.stage("Prometheus: the health route counter grows with real traffic")

        metric, routes = self.discover_http_metric(deadline)
        job = self.prometheus_api_job()
        pattern = "|".join(re.escape(route) for route in routes)
        query = f'sum({metric}{{job="{job}",handler=~"{pattern}"}})'
        self.ok(f"the request counter is {metric} with the handlers {routes}")

        before = self.query_prometheus(query, deadline)
        self.ok(f"the counter for {routes} is {before} before the traffic burst")

        # Real traffic to the very routes the counter is constrained to.
        # Every response that actually reached the API counts: an HTTP 503
        # is the EXPECTED answer in core mode, and only a request that never
        # arrived (status 0) failed to be counted.
        completed = 0
        for _ in range(5):
            for route in routes:
                burst_status, _ = http_get(
                    f"{self.api_base}{route}",
                    timeout=deadline.budget(HTTP_TIMEOUT_SECONDS),
                    deadline=deadline,
                )
                deadline.assert_fresh()
                if burst_status != 0:
                    completed += 1
        if completed == 0:
            self.fail(
                "prometheus",
                "not a single request of the traffic burst reached the API",
                remedy=(
                    "The counter can only grow when the generated traffic really "
                    "arrives. Check that the API is reachable on the published port."
                ),
            )
        self.ok(f"sent 5 request(s) to each of {routes}; {completed} of them reached the API")

        # Prometheus scrapes the API on its own interval; wait for the counter
        # to grow, bounded by the stage deadline. The growth has to cover
        # every completed request of the burst, so a counter that only moved
        # because of the earlier health probes cannot satisfy the proof.
        after = before
        while True:
            if deadline.expired():
                self.fail(
                    "prometheus",
                    f"the counter for {routes} did not grow within {deadline.seconds:g}s",
                    query=query,
                    before=before,
                    after=after,
                    completed_requests=completed,
                    remedy=(
                        "Allow one Prometheus scrape interval to elapse and re-run the smoke test."
                    ),
                )
            deadline.sleep(POLL_INTERVAL_SECONDS)
            after = self.query_prometheus(query, deadline)
            if after - before >= completed:
                self.ok(
                    f"the counter for {routes} grew from {before} to {after} after the "
                    f"traffic burst ({completed} completed request(s) were counted)"
                )
                return

    # -- Grafana ------------------------------------------------------------

    def dashboard_expressions(self) -> list[str]:
        """Extract every PromQL expression from the provisioned dashboard JSON.

        A file that cannot be parsed, or whose structure is not what a
        Grafana dashboard looks like, is a failure - never a silent skip.
        """
        expressions: list[str] = []
        json_dir = self.repo_root / "infra" / "grafana" / "provisioning" / "dashboards" / "json"
        files = sorted(json_dir.glob("*.json"))
        if not files:
            self.fail(
                "grafana",
                f"no dashboard JSON was found in {json_dir}",
                path=str(json_dir),
            )
        for path in files:
            try:
                raw = path.read_text(encoding="utf-8")
            except OSError as error:
                self.fail(
                    "grafana",
                    f"the dashboard file {path} could not be read",
                    path=str(path),
                    error=str(error),
                )
            document = parse_json(raw)
            if document is None:
                self.fail(
                    "grafana",
                    f"the dashboard file {path} is not valid JSON",
                    path=str(path),
                )
            if not isinstance(document, dict):
                self.fail(
                    "grafana",
                    f"the dashboard file {path} is not a JSON object",
                    path=str(path),
                )
            # A dashboard document has to carry the dashboard structure. A
            # file without a 'panels' key is not a dashboard with no panels,
            # it is not a dashboard at all, and accepting it would hide a
            # broken provisioning file. A panel without 'targets' stays
            # valid: it simply has no query.
            if "panels" not in document:
                self.fail(
                    "grafana",
                    f"the dashboard file {path} has no 'panels' structure",
                    path=str(path),
                )
            expressions.extend(self._panel_expressions(path, document.get("panels")))
        return expressions

    def _panel_expressions(self, path: Path, panels: Any, *, nested: bool = False) -> list[str]:
        if panels is None:
            return []
        if not isinstance(panels, list):
            label = "the nested 'panels'" if nested else "the 'panels'"
            self.fail(
                "grafana",
                f"{label} of {path} is not a list",
                path=str(path),
            )

        found: list[str] = []
        for index, panel in enumerate(panels):
            if not isinstance(panel, dict):
                self.fail(
                    "grafana",
                    f"panel {index} of {path} is not a JSON object",
                    path=str(path),
                    panel=index,
                )
            targets = panel.get("targets")
            if targets is not None:
                if not isinstance(targets, list):
                    self.fail(
                        "grafana",
                        f"the 'targets' of panel {index} of {path} is not a list",
                        path=str(path),
                        panel=index,
                    )
                for target_index, target in enumerate(targets):
                    if not isinstance(target, dict):
                        self.fail(
                            "grafana",
                            f"target {target_index} of panel {index} of {path} is not a "
                            "JSON object",
                            path=str(path),
                            panel=index,
                            target=target_index,
                        )
                    expression = target.get("expr")
                    if expression is None:
                        continue
                    if not isinstance(expression, str) or not expression.strip():
                        self.fail(
                            "grafana",
                            f"target {target_index} of panel {index} of {path} has an "
                            "empty or non-string 'expr'",
                            path=str(path),
                            panel=index,
                            target=target_index,
                        )
                    found.append(expression)
            child_panels = panel.get("panels")
            if child_panels is not None:
                found.extend(self._panel_expressions(path, child_panels, nested=True))
        return found

    def step_grafana(self) -> None:
        deadline = Deadline(self.args.timeout, "grafana")
        self.stage("Grafana: health, datasource and dashboards")

        # Grafana needs a moment after a detached `up`; a single request
        # right after the startup would fail on a connection refusal.
        status, body = self.poll_http(
            f"{self.grafana_base}/api/health",
            deadline,
            stage="grafana",
            accept=lambda code, text: code == 200,
            interval=GRAFANA_POLL_INTERVAL_SECONDS,
        )
        self.ok("Grafana /api/health returns HTTP 200")

        status, body = http_get(
            f"{self.grafana_base}/api/datasources/uid/{DATASOURCE_UID}",
            timeout=deadline.budget(HTTP_TIMEOUT_SECONDS),
            basic_auth=self.grafana_auth,
            deadline=deadline,
        )
        deadline.assert_fresh()
        datasource = parse_json(body)
        if status in (401, 403):
            # An authentication failure is a DIFFERENT problem from a
            # missing datasource, and it needs a different remedy: the
            # Grafana volume is persistent, so a saved installation can
            # still hold the credentials of an earlier run.
            self.fail(
                "grafana",
                f"Grafana rejected the credentials (HTTP {status})",
                http_status=status,
                body=bounded(self.redact(body)),
                remedy=(
                    "The Grafana admin credentials of docker/grafana.env do not match "
                    "the ones the running Grafana instance was initialised with. The "
                    "grafana_data volume is persistent and is NOT deleted by this run, "
                    "so either point docker/grafana.env at the saved credentials or "
                    "re-run with a fresh project."
                ),
            )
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
                f"{self.grafana_base}/api/dashboards/uid/{uid}",
                timeout=deadline.budget(HTTP_TIMEOUT_SECONDS),
                basic_auth=self.grafana_auth,
                deadline=deadline,
            )
            deadline.assert_fresh()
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
                f"{self.grafana_base}/api/datasources/proxy/uid/{DATASOURCE_UID}/api/v1/query?"
                + urllib.parse.urlencode({"query": expression})
            )
            status, body = http_get(
                url,
                timeout=deadline.budget(HTTP_TIMEOUT_SECONDS),
                basic_auth=self.grafana_auth,
                deadline=deadline,
            )
            deadline.assert_fresh()
            document = parse_json(body)
            if (
                status != 200
                or not isinstance(document, dict)
                or document.get("status") != "success"
            ):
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

    # -- failure diagnostics ------------------------------------------------

    def diagnostics(self) -> None:
        deadline = Deadline(self.args.timeout, "diagnostics")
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
                '{{.Names}}\t{{.Label "com.docker.compose.service"}}\t{{.State}}\t{{.Status}}',
            ],
            timeout=deadline.budget(COMMAND_TIMEOUT_SECONDS),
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
                timeout=deadline.budget(COMMAND_TIMEOUT_SECONDS),
                check=False,
            )
            if logs.stdout.strip():
                print(flush=True)
                print(f"-- logs (tail {BOUNDED_LOG_LINES}): {service} --", flush=True)
                # Only the STDOUT of the command is the output of the
                # containers. Its STDERR is what Compose itself says -
                # and what Compose says when it cannot read an
                # environment file is the CONTENT of that file. The
                # stderr of a Compose command is therefore never printed.
                print(bounded(self.redact(logs.stdout), 3000), flush=True)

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

        # The teardown gets its own fresh budget: it runs after a stage
        # deadline may already have expired, and it must still be able to
        # remove what this run created.
        deadline = Deadline(self.args.timeout, "cleanup")

        result = self.compose(
            "down",
            "--remove-orphans",
            profiles=(MONITORING_PROFILE,),
            timeout=deadline.budget(TEARDOWN_TIMEOUT_SECONDS),
            check=False,
        )
        torn_down = result.returncode == 0
        if not torn_down:
            print(
                f"warning: `docker compose down` exited {result.returncode}; the project "
                f"'{self.project}' may still exist.",
                flush=True,
            )
            # The recovery command is built from the SAME helper as the
            # automatic teardown, so the two can never disagree. It carries
            # the monitoring profile - without it, `down` would not stop
            # Prometheus and Grafana - and it never carries --volumes. Every
            # argument is quoted, so a path with a space stays one argument.
            recovery = " ".join(
                shlex.quote(argument)
                for argument in self.compose_cmd(
                    "down", "--remove-orphans", profiles=(MONITORING_PROFILE,)
                )
            )
            print(f"  remove it with: {recovery}", flush=True)
        print(
            "note: `down` was run WITHOUT --volumes; the project's named volumes are preserved.",
            flush=True,
        )

        # The volume inventory is BEST EFFORT. It must never replace the
        # teardown result and must never let an exception escape the
        # `finally` block of main(): a failure here only means the list of
        # preserved volumes is unknown.
        remaining: list[str] = []
        inventory_available = True
        try:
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
                timeout=deadline.budget(COMMAND_TIMEOUT_SECONDS),
            )
            if volumes.returncode != 0:
                inventory_available = False
            else:
                remaining = [line.strip() for line in volumes.stdout.splitlines() if line.strip()]
        except SmokeFailure as failure:
            inventory_available = False
            print(
                f"note: the volume inventory is unavailable ({self.redact(failure.message)}); "
                "the teardown result is unaffected.",
                flush=True,
            )
        if not inventory_available:
            print(
                "note: the volume inventory is unavailable; the teardown result is unaffected.",
                flush=True,
            )
        elif remaining:
            print("preserved named volumes:", flush=True)
            for name in remaining:
                print(f"  - {name}", flush=True)
        else:
            print("preserved named volumes: (none reported)", flush=True)
        return torn_down, remaining

    # -- orchestration -------------------------------------------------------

    def run_all(self) -> None:
        self.step_preflight()
        self.step_pull_images(
            Deadline(self.args.timeout, "pull"),
        )
        if self.args.skip_api_build:
            self.ok(f"reusing the local API image '{self.api_image}' without building")
        else:
            self.step_build_api(
                Deadline(self.args.timeout, "build"),
            )
        self.step_start()
        self.step_wait_healthy()
        self.step_datastores()
        self.step_api()
        self.step_prometheus()
        self.step_http_metric_has_data()
        self.step_grafana()
        # Re-check the inventory at the very end: the whole run must have
        # created nothing beyond the core monitoring topology.
        self.step_container_inventory(Deadline(self.args.timeout, "start"))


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
    project_options = parser.add_mutually_exclusive_group()
    project_options.add_argument(
        "--project",
        default="",
        help=(
            "prefix of the Compose project name (default: socopilot-d1-smoke). A "
            "per-invocation suffix is always appended, so the project name is never "
            "shared with another run or with a development stack."
        ),
    )
    project_options.add_argument(
        "--project-name",
        default="",
        help=(
            "use this exact Compose project name instead of a generated unique name; "
            "required to reuse the matching project-derived API image."
        ),
    )
    parser.add_argument(
        "--api-image",
        default="",
        help="explicit API image reference to build/use; independent of the runtime project name",
    )
    parser.add_argument(
        "--skip-api-build",
        action="store_true",
        help=(
            "reuse the selected --api-image (or generated project image) locally; "
            "fail before startup if it is absent."
        ),
    )
    parser.add_argument(
        "--timeout",
        type=validate_timeout,
        default=600.0,
        help=(
            "the deadline of every stage in seconds (default: 600). It must be a "
            "finite number greater than zero."
        ),
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="leave the smoke project running after the test",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        test = MonitoringSmokeTest(args)
    except ValueError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    if not shutil.which("docker"):
        print(
            "ERROR: the `docker` command is not available on this machine.",
            file=sys.stderr,
        )
        return 2

    exit_code = 0
    try:
        test.run_all()
    except SmokeFailure as failure:
        print(file=sys.stderr)
        print(
            f"FAILED at stage '{failure.stage}': {test.redact(failure.message)}",
            file=sys.stderr,
        )
        for key, value in failure.detail.items():
            print(f"  {key}: {test.redact(str(value))}", file=sys.stderr)
        try:
            test.diagnostics()
        except Exception as error:  # noqa: BLE001 - diagnostics must never mask the cause
            print(
                f"  (diagnostics failed: {type(error).__name__}: {test.redact(str(error))})",
                file=sys.stderr,
            )
        exit_code = 1
    except KeyboardInterrupt:
        print(file=sys.stderr)
        print("interrupted", file=sys.stderr)
        exit_code = 130
    except Exception as error:  # noqa: BLE001 - an unexpected error must still tear down
        print(file=sys.stderr)
        print(
            f"FAILED with an unexpected {type(error).__name__}: {test.redact(str(error))}",
            file=sys.stderr,
        )
        exit_code = 1
    finally:
        # The teardown always runs, whatever happened above, so a failed run
        # never leaves containers and ports behind. An exception of the
        # teardown itself must not escape this block: it would hide the
        # exit code of the run.
        if not args.keep:
            try:
                torn_down, _ = test.cleanup()
            except Exception as error:  # noqa: BLE001 - the teardown must never mask the cause
                print(
                    f"ERROR: the teardown failed: {test.redact(str(error))}",
                    file=sys.stderr,
                )
                torn_down = False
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
