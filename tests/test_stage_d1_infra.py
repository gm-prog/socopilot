"""Static checks for the Stage D1 reproducible-core and monitoring work.

These tests are deliberately *static*: they read the tracked Compose model,
the tracked environment examples, the Prometheus/Grafana provisioning and the
developer scripts. They never start a container, never download a model and
never touch a database, so they are safe to run on every pull request.

They exist because the failure modes they guard against are silent: a
monitoring startup that quietly drags Ollama in, a Grafana credential that
leaks into the API container, a fixed `container_name` that makes two Compose
projects collide, or a dashboard whose PromQL no longer parses.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent

COMPOSE_FILE = REPO_ROOT / "docker" / "docker-compose.yml"
ROOT_ENV_EXAMPLE = REPO_ROOT / ".env.example"
ROOT_ENV = REPO_ROOT / ".env"
GRAFANA_ENV_EXAMPLE = REPO_ROOT / "docker" / "grafana.env.example"
GRAFANA_ENV = REPO_ROOT / "docker" / "grafana.env"
GITIGNORE = REPO_ROOT / ".gitignore"

PROMETHEUS_CONFIG = REPO_ROOT / "infra" / "prometheus" / "prometheus.yml"
GRAFANA_DATASOURCE = (
    REPO_ROOT / "infra" / "grafana" / "provisioning" / "datasources" / "datasource.yml"
)
GRAFANA_DASHBOARD_PROVIDER = (
    REPO_ROOT / "infra" / "grafana" / "provisioning" / "dashboards" / "dashboard.yml"
)
DASHBOARD_JSON_DIR = REPO_ROOT / "infra" / "grafana" / "provisioning" / "dashboards" / "json"

DEV_SCRIPT = REPO_ROOT / "scripts" / "dev.ps1"
VERIFY_SCRIPT = REPO_ROOT / "scripts" / "verify.ps1"
SMOKE_SCRIPT = REPO_ROOT / "scripts" / "smoke_monitoring.py"
VERIFY_CONTRACT_TESTS = REPO_ROOT / "scripts" / "tests" / "verify_contract.tests.ps1"
README = REPO_ROOT / "README.md"

MONITORING_PROFILE = "monitoring"
AI_PROFILE = "ai"
WORKERS_PROFILE = "workers"

DATASOURCE_UID = "socopilot-prometheus"
DASHBOARD_UIDS = ("socopilot-overview", "socopilot-phase2")

GRAFANA_KEYS = ("GF_SECURITY_ADMIN_USER", "GF_SECURITY_ADMIN_PASSWORD")

# Services that must never be reachable from a monitoring-only startup.
AI_AND_WORKER_SERVICES = {
    "ollama",
    "ollama-pull",
    "worker-ingest",
    "worker-processing",
    "worker-enrichment",
    "celery-beat",
}

APPLICATION_SERVICES = (
    "api",
    "worker-ingest",
    "worker-processing",
    "worker-enrichment",
    "celery-beat",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def compose_model() -> dict:
    model = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))
    assert isinstance(model, dict), "the Compose file must parse into a mapping"
    grafana = model["services"]["grafana"]
    defaults = {
        "${SOCOPILOT_POSTGRES_HOST_PORT:-5432}": "5432",
        "${SOCOPILOT_REDIS_HOST_PORT:-6379}": "6379",
        "${SOCOPILOT_GRAFANA_HOST_PORT:-3001}": "3001",
    }
    for service in model["services"].values():
        service["ports"] = [
            next(
                (
                    mapping.replace(variable, default)
                    for variable, default in defaults.items()
                    if variable in mapping
                ),
                mapping,
            )
            if isinstance(mapping, str)
            else mapping
            for mapping in service.get("ports") or []
        ]
    return model


@pytest.fixture(scope="module")
def services(compose_model: dict) -> dict:
    return compose_model.get("services") or {}


def depends_on(service: dict) -> set[str]:
    raw = service.get("depends_on") or {}
    if isinstance(raw, dict):
        return set(raw.keys())
    if isinstance(raw, list):
        return set(raw)
    return set()


def active_assignments(path: Path) -> dict[str, str]:
    """The active KEY=VALUE assignments of an environment file."""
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


def git_check_ignore(path: str) -> bool:
    """True when git would exclude `path`."""
    result = subprocess.run(
        ["git", "check-ignore", "-q", "--no-index", path],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def dashboard_expressions() -> list[tuple[str, str]]:
    """Every (dashboard uid, PromQL expression) pair in the provisioned dashboards."""
    found: list[tuple[str, str]] = []
    for path in sorted(DASHBOARD_JSON_DIR.glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        uid = document.get("uid", "")
        stack = list(document.get("panels") or [])
        while stack:
            panel = stack.pop()
            if not isinstance(panel, dict):
                continue
            for target in panel.get("targets") or []:
                if isinstance(target, dict) and target.get("expr"):
                    found.append((uid, str(target["expr"])))
            stack.extend(panel.get("panels") or [])
    return found


# ---------------------------------------------------------------------------
# Compose: structure
# ---------------------------------------------------------------------------


def test_compose_file_parses(services: dict) -> None:
    assert set(services) >= {
        "postgres",
        "redis",
        "api",
        "nginx",
        "opensearch",
        "ollama",
        "ollama-pull",
        "worker-ingest",
        "worker-processing",
        "worker-enrichment",
        "celery-beat",
        "prometheus",
        "grafana",
    }


def test_every_depends_on_target_exists(services: dict) -> None:
    for name, service in services.items():
        for dependency in depends_on(service):
            assert dependency in services, (
                f"service '{name}' depends on '{dependency}', which the Compose file "
                "does not define"
            )


def test_monitoring_services_belong_to_the_monitoring_profile(services: dict) -> None:
    for name in ("prometheus", "grafana"):
        assert services[name].get("profiles") == [MONITORING_PROFILE], (
            f"'{name}' must carry the '{MONITORING_PROFILE}' profile and no other"
        )


def test_ai_services_belong_to_the_ai_profile(services: dict) -> None:
    for name in ("ollama", "ollama-pull"):
        assert services[name].get("profiles") == [AI_PROFILE]


def test_worker_services_belong_to_the_workers_profile(services: dict) -> None:
    for name in (
        "worker-ingest",
        "worker-processing",
        "worker-enrichment",
        "celery-beat",
    ):
        assert services[name].get("profiles") == [WORKERS_PROFILE]


def test_default_profile_services_have_no_profile(services: dict) -> None:
    for name in ("postgres", "redis", "api", "nginx", "opensearch"):
        assert not services[name].get("profiles"), f"'{name}' must stay in the default profile"


# ---------------------------------------------------------------------------
# Compose: the API must not drag the AI stack in
# ---------------------------------------------------------------------------


def test_api_does_not_depend_on_ollama(services: dict) -> None:
    dependencies = depends_on(services["api"])
    assert "ollama" not in dependencies
    assert "ollama-pull" not in dependencies


def test_api_keeps_healthy_datastore_dependencies(services: dict) -> None:
    api_depends = services["api"].get("depends_on") or {}
    assert api_depends["postgres"]["condition"] == "service_healthy"
    assert api_depends["redis"]["condition"] == "service_healthy"


def test_monitoring_only_dependency_closure_excludes_ai_and_workers(
    services: dict,
) -> None:
    """The transitive closure of api+prometheus+grafana must stay core-only."""
    selected: set[str] = set()
    pending = ["api", "prometheus", "grafana"]
    while pending:
        name = pending.pop()
        if name in selected:
            continue
        selected.add(name)
        pending.extend(depends_on(services[name]))

    assert selected == {"postgres", "redis", "api", "prometheus", "grafana"}
    assert not selected & AI_AND_WORKER_SERVICES


def test_only_the_embedding_worker_keeps_the_ai_dependency(services: dict) -> None:
    """worker-processing embeds; the other workers and beat do not."""
    assert "ollama-pull" in depends_on(services["worker-processing"])
    assert "ollama" in depends_on(services["worker-processing"])

    for name in ("worker-ingest", "worker-enrichment", "celery-beat"):
        assert not depends_on(services[name]) & {"ollama", "ollama-pull"}, (
            f"'{name}' performs no embedding and must not depend on the AI profile"
        )


def test_cross_profile_dependencies_are_only_the_documented_ones(services: dict) -> None:
    """A required dependency across profiles is a hard Compose error.

    Compose refuses to start a service whose *required* `depends_on` target
    belongs to a profile that is not active
    ("service X is required by Y but is disabled"). The only such coupling in
    this stack is worker-processing -> ollama/ollama-pull, and it is
    documented as "the `workers` profile requires the `ai` profile".
    """
    profiles = {name: set(service.get("profiles") or []) for name, service in services.items()}
    coupling: set[tuple[str, str]] = set()
    for name, service in services.items():
        for target in depends_on(service):
            if profiles[name] & profiles[target]:
                continue
            if profiles[name] and profiles[target]:
                coupling.add((name, target))

    assert coupling == {("worker-processing", "ollama"), ("worker-processing", "ollama-pull")}, (
        f"an undocumented cross-profile dependency would break the documented commands: {coupling}"
    )


def test_the_workers_profile_requires_the_ai_profile_in_the_documentation() -> None:
    """The pairing must be stated where a developer will meet it."""
    compose_text = COMPOSE_FILE.read_text(encoding="utf-8")
    assert "must be enabled TOGETHER WITH" in compose_text, (
        "the Compose header must state that the workers profile requires the ai profile"
    )

    readme_text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "--profile workers` requires `--profile ai`" in readme_text, (
        "the README must state that --profile workers requires --profile ai"
    )


def test_grafana_depends_on_a_healthy_prometheus(services: dict) -> None:
    grafana_depends = services["grafana"].get("depends_on") or {}
    assert grafana_depends["prometheus"]["condition"] == "service_healthy"


# ---------------------------------------------------------------------------
# Compose: project isolation and port exposure
# ---------------------------------------------------------------------------


def test_no_fixed_container_names(services: dict) -> None:
    """A fixed container_name is a global registry entry and defeats project isolation."""
    offenders = [name for name, service in services.items() if service.get("container_name")]
    assert not offenders, (
        f"these services declare a fixed container_name: {offenders}. Fixed names make a "
        "developer project and an isolated smoke-test project collide."
    )


def test_all_published_ports_are_loopback_only(services: dict) -> None:
    for name, service in services.items():
        for mapping in service.get("ports") or []:
            assert str(mapping).startswith("127.0.0.1:"), (
                f"service '{name}' publishes '{mapping}'; every host port must be bound "
                "to the loopback interface"
            )


def test_monitoring_ports_are_the_documented_ones(services: dict) -> None:
    assert "127.0.0.1:5432:5432" in [str(p) for p in services["postgres"]["ports"]]
    assert "127.0.0.1:6379:6379" in [str(p) for p in services["redis"]["ports"]]
    assert "127.0.0.1:9090:9090" in [str(p) for p in services["prometheus"]["ports"]]
    assert "127.0.0.1:3001:3000" in [str(p) for p in services["grafana"]["ports"]]


def test_datastore_host_port_overrides_keep_container_ports_fixed() -> None:
    services = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))["services"]
    assert services["postgres"]["ports"] == [
        "127.0.0.1:${SOCOPILOT_POSTGRES_HOST_PORT:-5432}:5432"
    ]
    assert services["redis"]["ports"] == [
        "127.0.0.1:${SOCOPILOT_REDIS_HOST_PORT:-6379}:6379"
    ]


def test_no_external_network_is_declared(compose_model: dict) -> None:
    assert "networks" not in compose_model, (
        "the stack must use the default Compose project network, not an external one"
    )


# ---------------------------------------------------------------------------
# Compose: environment files
# ---------------------------------------------------------------------------


def test_api_and_workers_read_the_repository_root_env(services: dict) -> None:
    for name in APPLICATION_SERVICES:
        env_files = services[name].get("env_file") or []
        assert "../.env" in env_files, (
            f"'{name}' must read the repository-root .env through `env_file: ../.env`"
        )


def test_api_and_workers_never_receive_the_grafana_file(services: dict) -> None:
    for name in APPLICATION_SERVICES:
        env_files = [str(entry) for entry in (services[name].get("env_file") or [])]
        assert not any("grafana" in entry for entry in env_files), (
            f"'{name}' must not receive the Grafana-only environment file"
        )


def test_only_grafana_receives_the_grafana_file(services: dict) -> None:
    receivers = []
    for name, service in services.items():
        for entry in service.get("env_file") or []:
            path = entry.get("path") if isinstance(entry, dict) else entry
            if path and "grafana" in str(path):
                receivers.append(name)
    assert receivers == ["grafana"], (
        f"the Grafana-only file must reach exactly one service, got {receivers}"
    )


def test_application_services_blank_the_grafana_keys(services: dict) -> None:
    """A stale root .env must not leak Grafana credentials into these containers.

    `env_file` injects EVERY assignment of the file it points at. The Compose
    specification gives the `environment` attribute precedence over
    `env_file`, so an explicit empty value structurally overrides any
    GF_SECURITY_ADMIN_* assignment the developer's root .env may still carry
    - even when the startup script is bypassed.
    """
    for name in APPLICATION_SERVICES:
        environment = services[name].get("environment") or {}
        for key in GRAFANA_KEYS:
            assert key in environment, (
                f"'{name}' must explicitly blank '{key}': without it, a stale root "
                ".env would inject that credential into the container"
            )
            assert environment[key] == "", (
                f"'{name}' must blank '{key}', not set it to {environment[key]!r}"
            )


def test_grafana_is_not_blanked(services: dict) -> None:
    """Grafana is the one service that MUST receive the real credentials."""
    environment = services["grafana"].get("environment") or {}
    for key in GRAFANA_KEYS:
        assert key not in environment, (
            f"'{key}' must not be blanked on the grafana service: it is the only "
            "service that is supposed to receive the credential"
        )


def test_grafana_env_file_is_optional_for_the_default_profile(services: dict) -> None:
    """A missing Grafana file must not make the core stack unloadable."""
    entries = services["grafana"].get("env_file") or []
    assert len(entries) == 1
    entry = entries[0]
    assert isinstance(entry, dict)
    assert entry.get("required") is False
    assert str(entry.get("path")) == "./grafana.env"


def test_tracked_environment_examples_exist() -> None:
    assert ROOT_ENV_EXAMPLE.is_file(), "the root .env.example must be tracked"
    assert GRAFANA_ENV_EXAMPLE.is_file(), "docker/grafana.env.example must be tracked"


def test_grafana_provisioning_mounts_are_read_only(services: dict) -> None:
    volumes = [str(v) for v in services["grafana"].get("volumes") or []]
    provisioning = [v for v in volumes if "provisioning" in v]
    assert provisioning, "the Grafana provisioning directory must be mounted"
    for volume in provisioning:
        assert volume.endswith(":ro"), f"'{volume}' must be mounted read-only"


def test_grafana_uses_a_persistent_named_volume(compose_model: dict, services: dict) -> None:
    volumes = compose_model.get("volumes") or {}
    assert "grafana_data" in volumes
    grafana_volumes = [str(v) for v in services["grafana"].get("volumes") or []]
    assert any(v.startswith("grafana_data:") for v in grafana_volumes)


def test_prometheus_configuration_is_mounted_read_only(services: dict) -> None:
    volumes = [str(v) for v in services["prometheus"].get("volumes") or []]
    config = [v for v in volumes if "prometheus.yml" in v]
    assert config, "the Prometheus configuration must be mounted"
    assert all(v.endswith(":ro") for v in config)


def test_monitoring_images_are_pinned_to_explicit_versions(services: dict) -> None:
    for name in ("prometheus", "grafana"):
        image = str(services[name].get("image", ""))
        assert ":" in image, f"'{name}' must use an explicit version tag"
        assert not image.endswith(":latest"), f"'{name}' must not use the 'latest' tag"
        assert image.startswith(("prom/prometheus:", "grafana/grafana:"))


def test_monitoring_services_have_healthchecks(services: dict) -> None:
    for name in ("prometheus", "grafana"):
        assert services[name].get("healthcheck"), f"'{name}' needs a healthcheck"


# ---------------------------------------------------------------------------
# Environment security
# ---------------------------------------------------------------------------


def test_root_env_example_has_no_grafana_credentials() -> None:
    assignments = active_assignments(ROOT_ENV_EXAMPLE)
    for key in GRAFANA_KEYS:
        assert key not in assignments, (
            f"'{key}' must not be assigned in the root .env.example: the root file is "
            "read by the API and the workers"
        )


def test_root_env_example_only_mentions_the_grafana_keys_in_a_comment() -> None:
    text = ROOT_ENV_EXAMPLE.read_text(encoding="utf-8")
    for line in text.splitlines():
        if any(key in line for key in GRAFANA_KEYS):
            assert line.strip().startswith("#"), (
                f"the root .env.example mentions a Grafana key on a non-comment line: {line!r}"
            )


def test_grafana_example_contains_only_placeholders() -> None:
    assignments = active_assignments(GRAFANA_ENV_EXAMPLE)
    for key in GRAFANA_KEYS:
        assert key in assignments, f"'{key}' must be present in docker/grafana.env.example"
        value = assignments[key]
        assert value, f"'{key}' must not be empty"
        assert "change-me" in value or value == "admin", (
            f"the example value of '{key}' must be an obvious placeholder, got {value!r}"
        )


def test_grafana_example_contains_no_other_secret_looking_keys() -> None:
    assignments = active_assignments(GRAFANA_ENV_EXAMPLE)
    assert set(assignments) == set(GRAFANA_KEYS), (
        f"docker/grafana.env.example must contain only {GRAFANA_KEYS}, got {sorted(assignments)}"
    )


def test_local_grafana_env_is_ignored() -> None:
    assert git_check_ignore("docker/grafana.env"), (
        "docker/grafana.env must be excluded by .gitignore"
    )


def test_grafana_env_example_is_not_ignored() -> None:
    assert not git_check_ignore("docker/grafana.env.example"), (
        "docker/grafana.env.example must stay trackable"
    )


def test_root_env_is_ignored() -> None:
    assert git_check_ignore(".env"), "the root .env must stay excluded by .gitignore"


def test_no_local_grafana_env_is_committed() -> None:
    tracked = subprocess.run(
        ["git", "ls-files", "--error-unmatch", "docker/grafana.env"],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
    )
    assert tracked.returncode != 0, "docker/grafana.env must not be a tracked file"


# ---------------------------------------------------------------------------
# Monitoring provisioning
# ---------------------------------------------------------------------------


def test_prometheus_scrapes_the_api_metrics_endpoint() -> None:
    config = yaml.safe_load(PROMETHEUS_CONFIG.read_text(encoding="utf-8"))
    jobs = {job["job_name"]: job for job in config.get("scrape_configs") or []}
    assert "socopilot-api" in jobs
    api_job = jobs["socopilot-api"]
    assert api_job.get("metrics_path") == "/metrics"
    targets = api_job["static_configs"][0]["targets"]
    assert "api:8000" in targets


def test_grafana_datasource_points_at_prometheus_with_a_fixed_uid() -> None:
    datasource = yaml.safe_load(GRAFANA_DATASOURCE.read_text(encoding="utf-8"))
    entries = datasource.get("datasources") or []
    assert len(entries) == 1
    entry = entries[0]
    assert entry.get("url") == "http://prometheus:9090"
    assert entry.get("uid") == DATASOURCE_UID, (
        "the datasource needs a deterministic UID so the smoke test can address it"
    )
    assert entry.get("type") == "prometheus"


def test_grafana_dashboard_provider_points_at_the_json_directory() -> None:
    provider = yaml.safe_load(GRAFANA_DASHBOARD_PROVIDER.read_text(encoding="utf-8"))
    providers = provider.get("providers") or []
    assert providers
    assert providers[0]["options"]["path"] == "/etc/grafana/provisioning/dashboards/json"


@pytest.mark.parametrize("uid", DASHBOARD_UIDS)
def test_dashboard_json_parses_and_carries_the_expected_uid(uid: str) -> None:
    matching = [
        path
        for path in DASHBOARD_JSON_DIR.glob("*.json")
        if json.loads(path.read_text(encoding="utf-8")).get("uid") == uid
    ]
    assert matching, f"no dashboard JSON with the uid '{uid}'"


def test_dashboard_expressions_are_extractable() -> None:
    expressions = dashboard_expressions()
    assert len(expressions) == 6, (
        f"expected the six documented dashboard expressions, found {len(expressions)}: "
        f"{expressions}"
    )
    for _, expression in expressions:
        assert expression.strip()
        assert "\n" not in expression


def test_dashboard_expressions_parse_as_promql() -> None:
    """Every dashboard expression must be syntactically valid PromQL.

    `promtool check config` validates the Prometheus CONFIGURATION, not the
    PromQL embedded in a Grafana dashboard. `promql-parser` is the Rust
    engine Prometheus itself uses, so this is the same parser, without
    starting a container.
    """
    parser = pytest.importorskip(
        "promql_parser",
        reason="promql-parser is not installed (pip install promql-parser)",
    )
    for uid, expression in dashboard_expressions():
        try:
            parser.parse(expression)
        except Exception as error:  # noqa: BLE001 - the parser's type is a detail
            pytest.fail(
                f"the expression of dashboard '{uid}' is not valid PromQL: "
                f"{expression!r} -> {error}"
            )


def test_prometheus_configuration_is_well_formed() -> None:
    """The scrape configuration must be a complete, self-consistent job."""
    config = yaml.safe_load(PROMETHEUS_CONFIG.read_text(encoding="utf-8"))
    assert config.get("global", {}).get("scrape_interval"), "a global scrape interval must be set"
    jobs = config.get("scrape_configs") or []
    assert jobs, "at least one scrape job must be configured"
    for job in jobs:
        assert job.get("job_name"), "every scrape job needs a name"
        assert job.get("scrape_interval") or config.get("global", {}).get("scrape_interval"), (
            f"the job '{job.get('job_name')}' has no scrape interval"
        )
        for static in job.get("static_configs") or []:
            assert static.get("targets"), (
                f"the job '{job.get('job_name')}' has a static config without targets"
            )


@pytest.mark.skipif(
    not os.environ.get("SOCOPILOT_PROMETHEUS_URL", "").strip(),
    reason="no Prometheus endpoint configured (set SOCOPILOT_PROMETHEUS_URL)",
)
def test_dashboard_expressions_execute_against_prometheus() -> None:
    """Execute every dashboard expression against a real Prometheus parser.

    `promtool check config` validates the Prometheus CONFIGURATION; it does
    not validate the PromQL embedded in a Grafana dashboard. This test does
    that, against a running Prometheus.

    An empty result set is a valid outcome: the expression executed. It is
    NOT evidence that the panel carries data.
    """
    import urllib.parse
    import urllib.request

    base = os.environ["SOCOPILOT_PROMETHEUS_URL"].rstrip("/")
    for uid, expression in dashboard_expressions():
        url = f"{base}/api/v1/query?" + urllib.parse.urlencode({"query": expression})
        with urllib.request.urlopen(url, timeout=30) as response:
            document = json.loads(response.read().decode("utf-8"))
        assert document.get("status") == "success", (
            f"the expression of dashboard '{uid}' did not execute: {expression!r} -> "
            f"{document.get('error') or document.get('status')}"
        )


def test_dashboard_expressions_reference_only_application_metrics() -> None:
    """No tenant, alert, user or IOC identity may become a metric label."""
    forbidden = ("tenant_id", "alert_id", "user_id", "ioc_id", "ioc_value", "tenant=")
    for _, expression in dashboard_expressions():
        lowered = expression.lower()
        for token in forbidden:
            assert token not in lowered, (
                f"the dashboard expression {expression!r} references the identity token "
                f"{token!r}; no tenant, alert, user or IOC identity may become a label"
            )


# ---------------------------------------------------------------------------
# Developer scripts
# ---------------------------------------------------------------------------


def test_dev_script_exists_and_uses_the_repository_root() -> None:
    text = DEV_SCRIPT.read_text(encoding="utf-8")
    assert "Split-Path -Parent $PSScriptRoot" in text
    assert "--env-file" in text, "every Compose call must pass an explicit --env-file"


def test_dev_script_does_not_reference_nonexistent_services(compose_model: dict) -> None:
    """No Compose command may name a service that the Compose file lacks."""
    text = DEV_SCRIPT.read_text(encoding="utf-8")
    known = set(compose_model["services"])
    # Compose sub-commands are not service names.
    subcommands = {"build", "up", "run", "exec", "ps", "down", "config"}

    # Every service name that appears inside a Compose argument list.
    for call in re.finditer(r"Invoke-Compose -ComposeArgs @\(([^)]*)\)", text):
        literals = re.findall(r'"([^"]+)"', call.group(1))
        skip_next = False
        for literal in literals:
            if skip_next:
                # The value of a flag, e.g. the profile name after "--profile".
                skip_next = False
                continue
            if literal.startswith("-"):
                skip_next = literal in {"--profile"}
                continue
            assert literal in known or literal in subcommands, (
                f"dev.ps1 names the non-existent service '{literal}'"
            )

    # "worker" only as a prefix of the real worker service names.
    for match in re.finditer(r"\bworker\b(?!-)", text):
        line = text[: match.start()].splitlines()[-1]
        assert "worker-" in line or "worker " not in line.split(match.group(0))[0][-40:], (
            f"dev.ps1 references the non-existent service 'worker': {line.strip()!r}"
        )


def _strip_powershell(source: str) -> str:
    """Remove string literals and comments so delimiters can be counted."""
    out: list[str] = []
    index = 0
    length = len(source)
    while index < length:
        char = source[index]
        if char == "@" and index + 1 < length and source[index + 1] in "'\"":
            # A HERE-STRING: its content is literal, and it ends with the
            # quote and an `@` at the start of a line. Without this the
            # quotes inside the content would be read as the end of a
            # string, and the delimiters of the content would be counted.
            quote = source[index + 1]
            line_end = source.find("\n", index + 2)
            if line_end == -1:
                line_end = length
            if source[index + 2 : line_end].strip() == "":
                terminator = "\n" + quote + "@"
                end = source.find(terminator, line_end)
                if end == -1:
                    index = length
                else:
                    index = end + len(terminator)
                out.append('""')
                continue
        if char == '"':
            index += 1
            while index < length:
                if source[index] == "`":  # the PowerShell escape character
                    index += 2
                    continue
                if source[index] == '"':
                    index += 1
                    break
                index += 1
            out.append('""')
            continue
        if char == "'":
            index += 1
            while index < length:
                if source[index] == "'":
                    if index + 1 < length and source[index + 1] == "'":
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            out.append("''")
            continue
        if char == "#":
            while index < length and source[index] != "\n":
                index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


@pytest.mark.parametrize("script", ["dev.ps1", "verify.ps1", "tests/verify_contract.tests.ps1"])
def test_the_powershell_scripts_are_structurally_balanced(script: str) -> None:
    """Neither CI nor this environment can run PowerShell, so the delimiters
    are checked statically instead."""
    source = _strip_powershell((REPO_ROOT / "scripts" / script).read_text(encoding="utf-8"))
    pairs = {"}": "{", ")": "(", "]": "["}
    stack: list[tuple[str, int]] = []
    line = 1
    for char in source:
        if char == "\n":
            line += 1
        elif char in "{([":
            stack.append((char, line))
        elif char in "})]":
            assert stack, f"{script}: line {line}: unmatched '{char}'"
            opener, opened_at = stack.pop()
            assert opener == pairs[char], (
                f"{script}: line {line}: '{char}' closes the '{opener}' opened at line {opened_at}"
            )
    assert not stack, f"{script}: unclosed {stack}"


@pytest.mark.parametrize("script", ["dev.ps1", "verify.ps1"])
def test_the_powershell_scripts_pass_the_arguments_explicitly(script: str) -> None:
    """A Compose call must pass its arguments as one array.

    `ValueFromRemainingArguments` plus the `+` operator in command mode
    silently turns `@("build") + $Services` into the literal arguments
    `@("build")`, `+` and the services, so `docker compose` receives a `+`
    as a service name. The array parameter binds element-wise, so the
    explicit `-ComposeArgs @(...)` form is the only safe one.
    """
    source = (REPO_ROOT / "scripts" / script).read_text(encoding="utf-8")
    assert "ValueFromRemainingArguments" not in source, (
        f"{script} must not use ValueFromRemainingArguments: it mis-binds an array argument"
    )
    for call in re.finditer(r"Invoke-Compose(?!\s+-ComposeArgs)(?!\s*\{)", source):
        raise AssertionError(
            f"{script}: every Compose call must use 'Invoke-Compose -ComposeArgs "
            f"@(...)': {source[call.start() : call.start() + 80]!r}"
        )


def test_dev_script_builds_only_the_api_in_core_mode() -> None:
    """Naming a service activates only the profile that carries it.

    The workers profile requires the ai profile, so a core-mode build must
    not name the worker services: naming them activates the workers profile
    in a stack that never activates the ai profile, and the start then fails
    on the disabled `ollama` dependency.
    """
    text = DEV_SCRIPT.read_text(encoding="utf-8")
    assert 'if ($Core) {\n        $BuildServices = @("api")' in text, (
        "core mode must build only the API image"
    )
    assert "$BuildServices = $AppServices" in text, (
        "the full mode must still build every application image"
    )


def test_dev_script_activates_the_ai_and_workers_profiles() -> None:
    text = DEV_SCRIPT.read_text(encoding="utf-8")
    assert '"--profile", "ai"' in text
    assert '"--profile", "workers"' in text
    assert '"--profile", "monitoring"' in text


def test_dev_script_builds_the_real_service_names() -> None:
    text = DEV_SCRIPT.read_text(encoding="utf-8")
    for name in APPLICATION_SERVICES:
        assert name in text, f"dev.ps1 must reference the real service '{name}'"


def test_dev_script_never_prints_grafana_credentials() -> None:
    text = DEV_SCRIPT.read_text(encoding="utf-8")
    assert "admin /" not in text, "dev.ps1 must not print the Grafana credentials"
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if "Write-Host" not in stripped and "Write-Note" not in stripped:
            continue
        # A credential VALUE must never reach the terminal. Key NAMES may.
        for value_variable in ("$value", "$Values", "$Password", "$grafanaValues", "$Secret"):
            assert value_variable not in stripped, (
                f"dev.ps1 prints what looks like a credential value: {stripped!r}"
            )


def test_dev_script_detects_stale_grafana_credentials() -> None:
    text = DEV_SCRIPT.read_text(encoding="utf-8")
    for key in GRAFANA_KEYS:
        assert key in text, f"dev.ps1 must detect a stale '{key}' assignment"
    assert "Assert-NoStaleGrafanaCredentials" in text
    # The detection must never echo a value.
    assert ".Value" not in text
    assert "Get-Content" not in text or "ReadAllLines" in text


def test_dev_script_creates_environment_files_only_when_missing() -> None:
    text = DEV_SCRIPT.read_text(encoding="utf-8")
    for source, target in (
        (".env.example", ".env"),
        ("docker/grafana.env.example", "docker/grafana.env"),
    ):
        assert source in text and target in text
    assert text.count("Copy-Item") == 2
    assert "Copy-Item" in text
    # Every copy must be guarded by an existence check.
    for index, line in enumerate(text.splitlines()):
        if "Copy-Item" in line:
            window = "\n".join(text.splitlines()[max(0, index - 4) : index])
            assert "if (-not (Test-Path" in window, (
                f"a Copy-Item must be guarded by an existence check: {line.strip()!r}"
            )


def test_verify_script_has_no_nonexistent_service_checks() -> None:
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert "Flower" not in text and "flower" not in text
    assert "5555" not in text, "verify.ps1 must not probe the non-existent Flower port"
    assert '"worker"' not in text, "verify.ps1 must not exec into the non-existent 'worker' service"


def test_verify_script_separates_the_subsystem_checks() -> None:
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    for probe in (
        "API process liveness",
        "PostgreSQL health",
        "Redis health",
        "Celery worker availability",
        "Overall API readiness",
        "Monitoring health",
    ):
        assert probe in text, f"verify.ps1 must report '{probe}' separately"


def test_verify_script_uses_the_real_worker_service_names() -> None:
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    for name in ("worker-ingest", "worker-processing", "worker-enrichment"):
        assert name in text


def test_verify_script_treats_monitoring_as_optional() -> None:
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert "if (-not $Monitoring)" in text, (
        "the monitoring checks must be skipped unless they are asked for"
    )


def test_verify_script_does_not_call_a_celeryless_api_ready() -> None:
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert "expected: no worker is running" in text, (
        "verify.ps1 must report the expected celery-unavailable condition explicitly"
    )
    assert "The application is NOT fully ready" in text


def test_smoke_script_uses_a_unique_project_name_and_never_deletes_volumes() -> None:
    text = SMOKE_SCRIPT.read_text(encoding="utf-8")
    assert "socopilot-d1-smoke" in text
    assert "--project-name" in text
    assert '"down"' in text
    assert "--remove-orphans" in text
    for forbidden in ('"--volumes"', '"down", "-v"', "volume prune", "prune"):
        assert forbidden not in text, (
            f"the smoke test must never run '{forbidden}': it could delete the user's volumes"
        )


def test_smoke_script_uses_the_same_project_and_env_for_every_call(smoke_module) -> None:
    """Every Compose invocation must go through one helper, so the arguments agree."""
    import ast

    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    functions = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }

    assert "compose_cmd" in functions
    helper = ast.get_source_segment(source, functions["compose_cmd"]) or ""
    assert "--project-name" in helper
    assert "--env-file" in helper

    # No other function may assemble a Compose command line itself. The
    # check runs on the EXECUTABLE argument lists: the string literals are
    # part of the command and have to be inspected. A printed recovery hint
    # is not a command, so the print() calls are exempt - but nothing else
    # is.
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not isinstance(node.func, ast.Name) or node.func.id != "run":
            continue
        arguments = [
            argument.value
            for argument in node.args
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
        ]
        arguments += [
            keyword.value.value
            for keyword in node.keywords
            if isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str)
        ]
        flattened = " ".join(arguments)
        assert "--project-name" not in flattened, (
            "a command builds its own Compose command line; the project name must "
            "come from the single helper so every call agrees"
        )

    # The recovery hint is a printed command, not an executed one: it may
    # name the project, but it must carry the same arguments as the
    # automatic teardown.
    hints = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "print"
    ]
    hint_sources = [ast.get_source_segment(source, hint) or "" for hint in hints]
    recovery = [text for text in hint_sources if "remove it with" in text]
    assert recovery, "the teardown must print a recovery command"

    # The recovery command is built from the same helper as the automatic
    # teardown, so the two can never disagree.
    cleanup_source = _smoke_functions(smoke_module)["cleanup"]
    assert "compose_cmd" in cleanup_source, (
        "the recovery command must be built from the same helper as the automatic "
        "teardown, so the two can never disagree"
    )
    assert "shlex.quote" in cleanup_source, (
        "every argument of the recovery command must be quoted, so a path with a "
        "space stays one argument"
    )


def test_smoke_script_never_prints_grafana_credentials() -> None:
    text = SMOKE_SCRIPT.read_text(encoding="utf-8")
    assert "GF_SECURITY_ADMIN_PASSWORD" in text
    for line in text.splitlines():
        stripped = line.strip()
        if "print(" in stripped and "GF_SECURITY" in stripped:
            assert "self.grafana_auth" in stripped and "not displayed" not in stripped
            pytest.fail(f"the smoke test prints a Grafana credential: {stripped!r}")


# ---------------------------------------------------------------------------
# The smoke test's own topology logic (executed here, without Docker)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def smoke_module():
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location("socopilot_smoke_monitoring", SMOKE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # The module must be registered before it is executed: its dataclasses
    # resolve their (postponed) annotations through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _smoke_instance(smoke_module, compose_model: dict, argv: list[str] | None = None):
    """Build the smoke test from the REAL argument parser.

    Hand-building a namespace hides attribute-name mismatches between the
    parser and the constructor: argparse derives the attribute name from the
    option (`--grafana-env` becomes `grafana_env`), so a constructor that
    reads a different name raises an AttributeError at runtime and never in
    a test that supplies the namespace by hand.
    """
    args = smoke_module.build_parser().parse_args(argv or [])
    instance = smoke_module.MonitoringSmokeTest(args)
    instance.compose_model = compose_model
    instance.services = compose_model.get("services") or {}
    return instance


def test_smoke_script_accepts_the_real_argument_namespace(smoke_module) -> None:
    """Every attribute the constructor reads must come from the parser."""
    args = smoke_module.build_parser().parse_args([])
    # This must not raise: it is the exact construction the CLI performs.
    smoke_module.MonitoringSmokeTest(args)

    for option, attribute in (
        ("--repo-root", "repo_root"),
        ("--compose-file", "compose_file"),
        ("--env-file", "env_file"),
        ("--project", "project"),
        ("--skip-api-build", "skip_api_build"),
        ("--timeout", "timeout"),
        ("--keep", "keep"),
    ):
        assert hasattr(args, attribute), (
            f"the parser must produce '{attribute}' for the option '{option}'"
        )


def test_smoke_script_has_no_grafana_env_override(smoke_module) -> None:
    """The Grafana credentials must come from the resolved Compose model.

    A separate `--grafana-env` option would let the credentials the smoke
    test authenticates with diverge from the ones the container actually
    receives, so the override is gone rather than being kept in sync by
    hand.
    """
    args = smoke_module.build_parser().parse_args([])
    assert not hasattr(args, "grafana_env"), (
        "the Grafana credentials come from the resolved Compose model; a "
        "--grafana-env override would let them diverge from the container"
    )
    assert "--grafana-env" not in SMOKE_SCRIPT.read_text(encoding="utf-8")


def test_smoke_script_defaults_grafana_host_port_to_3001(
    smoke_module, monkeypatch
) -> None:
    monkeypatch.delenv("SOCOPILOT_POSTGRES_HOST_PORT", raising=False)
    monkeypatch.delenv("SOCOPILOT_REDIS_HOST_PORT", raising=False)
    monkeypatch.delenv("SOCOPILOT_GRAFANA_HOST_PORT", raising=False)

    instance = _smoke_instance(smoke_module, {"services": {}})

    assert instance.postgres_host_port == 5432
    assert instance.redis_host_port == 6379
    assert instance.api_base == "http://127.0.0.1:8000"
    assert instance.prometheus_base == "http://127.0.0.1:9090"
    assert instance.grafana_host_port == 3001
    assert instance.grafana_base == "http://127.0.0.1:3001"
    assert instance.expected_ports == {5432, 6379, 8000, 9090, 3001}


def test_smoke_script_uses_shared_grafana_host_port_override(
    smoke_module, compose_model, monkeypatch
) -> None:
    monkeypatch.delenv("SOCOPILOT_POSTGRES_HOST_PORT", raising=False)
    monkeypatch.delenv("SOCOPILOT_REDIS_HOST_PORT", raising=False)
    monkeypatch.setenv("SOCOPILOT_GRAFANA_HOST_PORT", "3002")
    instance = _smoke_instance(smoke_module, compose_model)

    assert instance.grafana_host_port == 3002
    assert instance.grafana_base == "http://127.0.0.1:3002"
    assert instance.expected_ports == {5432, 6379, 8000, 9090, 3002}

    rendered = {
        "services": {
            "api": {"ports": [{"published": "8000"}]},
            "postgres": {"ports": [{"published": "5432"}]},
            "redis": {"ports": [{"published": "6379"}]},
            "prometheus": {"ports": [{"published": "9090"}]},
            "grafana": {"ports": [{"published": "3002"}]},
        }
    }
    instance.services = rendered["services"]
    assert instance.published_ports() == instance.expected_ports

    grafana_mapping = yaml.safe_load(
        COMPOSE_FILE.read_text(encoding="utf-8")
    )["services"]["grafana"]["ports"][0]
    variable = "${SOCOPILOT_GRAFANA_HOST_PORT:-3001}"
    assert grafana_mapping == f"127.0.0.1:{variable}:3000"
    assert smoke_module.GRAFANA_HOST_PORT_ENV in grafana_mapping
    assert (
        grafana_mapping.replace(variable, os.environ["SOCOPILOT_GRAFANA_HOST_PORT"])
        == "127.0.0.1:3002:3000"
    )


def test_smoke_script_uses_postgres_host_port_override(
    smoke_module, compose_model, monkeypatch
) -> None:
    monkeypatch.setenv("SOCOPILOT_POSTGRES_HOST_PORT", "55432")
    monkeypatch.delenv("SOCOPILOT_REDIS_HOST_PORT", raising=False)
    monkeypatch.delenv("SOCOPILOT_GRAFANA_HOST_PORT", raising=False)
    instance = _smoke_instance(smoke_module, compose_model)

    assert instance.postgres_host_port == 55432
    assert instance.expected_ports == {55432, 6379, 8000, 9090, 3001}
    instance.services = {
        **instance.services,
        "postgres": {
            **instance.services["postgres"],
            "ports": [{"published": "55432", "target": 5432}],
        },
    }
    assert instance.published_ports() == instance.expected_ports

    compose = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))
    mapping = compose["services"]["postgres"]["ports"][0]
    assert mapping == "127.0.0.1:${SOCOPILOT_POSTGRES_HOST_PORT:-5432}:5432"
    assert mapping.replace(
        "${SOCOPILOT_POSTGRES_HOST_PORT:-5432}",
        os.environ["SOCOPILOT_POSTGRES_HOST_PORT"],
    ) == "127.0.0.1:55432:5432"


def test_smoke_script_uses_redis_host_port_override(
    smoke_module, compose_model, monkeypatch
) -> None:
    monkeypatch.delenv("SOCOPILOT_POSTGRES_HOST_PORT", raising=False)
    monkeypatch.setenv("SOCOPILOT_REDIS_HOST_PORT", "16379")
    monkeypatch.delenv("SOCOPILOT_GRAFANA_HOST_PORT", raising=False)
    instance = _smoke_instance(smoke_module, compose_model)

    assert instance.redis_host_port == 16379
    assert instance.expected_ports == {5432, 16379, 8000, 9090, 3001}
    instance.services = {
        **instance.services,
        "redis": {
            **instance.services["redis"],
            "ports": [{"published": "16379", "target": 6379}],
        },
    }
    assert instance.published_ports() == instance.expected_ports

    compose = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))
    mapping = compose["services"]["redis"]["ports"][0]
    assert mapping == "127.0.0.1:${SOCOPILOT_REDIS_HOST_PORT:-6379}:6379"
    assert mapping.replace(
        "${SOCOPILOT_REDIS_HOST_PORT:-6379}",
        os.environ["SOCOPILOT_REDIS_HOST_PORT"],
    ) == "127.0.0.1:16379:6379"


def test_smoke_script_uses_one_base_for_all_grafana_requests(
    smoke_module, monkeypatch
) -> None:
    monkeypatch.setenv("SOCOPILOT_GRAFANA_HOST_PORT", "3002")
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.grafana_auth = ("admin", "test-password")
    requested_urls = []

    def fake_poll_http(url, *args, **kwargs):
        requested_urls.append(url)
        return 200, "{}"

    def fake_http_get(url, **kwargs):
        requested_urls.append(url)
        if "/api/datasources/uid/" in url:
            return 200, '{"url":"http://prometheus:9090"}'
        if "/api/dashboards/uid/" in url:
            return 200, "{}"
        return 200, '{"status":"success"}'

    monkeypatch.setattr(instance, "poll_http", fake_poll_http)
    monkeypatch.setattr(instance, "dashboard_expressions", lambda: ["up"])
    monkeypatch.setattr(smoke_module, "http_get", fake_http_get)

    instance.step_grafana()

    assert len(requested_urls) == 5
    assert all(url.startswith(f"{instance.grafana_base}/") for url in requested_urls)
    assert any(url.endswith("/api/health") for url in requested_urls)
    assert any("/api/datasources/uid/" in url for url in requested_urls)
    assert sum("/api/dashboards/uid/" in url for url in requested_urls) == 2
    assert any("/api/datasources/proxy/uid/" in url for url in requested_urls)


@pytest.mark.parametrize(
    "value",
    ["", "not-a-port", "0", "65536", "٣"],
)
def test_smoke_script_rejects_invalid_grafana_host_port_before_docker(
    smoke_module, monkeypatch, capsys, value
) -> None:
    monkeypatch.setenv("SOCOPILOT_GRAFANA_HOST_PORT", value)
    monkeypatch.setattr(
        smoke_module,
        "run",
        lambda *args, **kwargs: pytest.fail("Docker command ran before port validation"),
    )
    monkeypatch.setattr(
        smoke_module.shutil,
        "which",
        lambda *_: pytest.fail("Docker lookup ran before port validation"),
    )

    assert smoke_module.main([]) == 2
    assert "SOCOPILOT_GRAFANA_HOST_PORT" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("environment_name", "value"),
    [
        ("SOCOPILOT_POSTGRES_HOST_PORT", "invalid"),
        ("SOCOPILOT_POSTGRES_HOST_PORT", "0"),
        ("SOCOPILOT_REDIS_HOST_PORT", "65536"),
        ("SOCOPILOT_REDIS_HOST_PORT", "٣"),
    ],
)
def test_smoke_script_rejects_invalid_datastore_ports_before_docker(
    smoke_module, monkeypatch, capsys, environment_name: str, value: str
) -> None:
    monkeypatch.setenv(environment_name, value)
    monkeypatch.setattr(
        smoke_module,
        "run",
        lambda *args, **kwargs: pytest.fail("Docker command ran before port validation"),
    )
    monkeypatch.setattr(
        smoke_module.shutil,
        "which",
        lambda *_: pytest.fail("Docker lookup ran before port validation"),
    )

    assert smoke_module.main([]) == 2
    assert environment_name in capsys.readouterr().err


def test_smoke_script_reads_the_host_port_from_a_rendered_compose_object(
    smoke_module,
) -> None:
    """`docker compose config --format json` renders ports as objects.

    The host port is `published`; `target` is the CONTAINER port. Reading the
    wrong one would publish the wrong expectation.
    """
    rendered = {
        "mode": "ingress",
        "target": 3000,
        "published": "3001",
        "protocol": "tcp",
        "host_ip": "127.0.0.1",
    }
    assert smoke_module.parse_host_port(rendered) == 3001

    # The raw YAML short syntax must keep working too.
    assert smoke_module.parse_host_port("127.0.0.1:5432:5432") == 5432
    assert smoke_module.parse_host_port("5432:5432") == 5432
    assert smoke_module.parse_host_port("127.0.0.1:9090:9090/tcp") == 9090
    assert smoke_module.parse_host_port("5432") is None
    assert smoke_module.parse_host_port({"target": 5432}) is None


def test_smoke_script_redacts_known_credentials(smoke_module) -> None:
    """A captured command output must never carry a credential value."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.remember_secret("s3cr3t-password")
    assert "s3cr3t-password" not in instance.redact("failed with s3cr3t-password here")
    assert "REDACTED" in instance.redact("failed with s3cr3t-password here")
    assert instance.redact("") == ""


def test_smoke_script_only_tears_down_a_project_it_owns(smoke_module) -> None:
    """The teardown must be impossible for a project this run did not create."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    assert instance.owns_project is False

    torn_down, volumes = instance.cleanup()
    assert torn_down is True, "an unowned project must not be reported as a failure"
    assert volumes == []
    assert instance.owns_project is False


def _fake_docker(monkeypatch, smoke_module, *, down_fails: bool = False):
    """Replace the command runner with a recorded, scripted Docker."""
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        if argv[:2] == ["docker", "ps"]:
            return smoke_module.CommandResult(argv, 0, "", "")
        if "down" in argv:
            code = 1 if down_fails else 0
            return smoke_module.CommandResult(argv, code, "", "daemon unreachable")
        return smoke_module.CommandResult(argv, 0, "", "")

    monkeypatch.setattr(smoke_module, "run", fake_run)
    return calls


def test_smoke_script_never_tears_down_an_unowned_project(smoke_module, monkeypatch) -> None:
    """`--project` must not let the smoke test stop somebody else's stack."""
    calls = _fake_docker(monkeypatch, smoke_module)
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.project = "socopilot-core"

    instance.cleanup()

    assert not [c for c in calls if "down" in c], (
        "the teardown must not run for a project this run did not create"
    )


def test_smoke_script_reports_a_failed_teardown(smoke_module, monkeypatch) -> None:
    """A teardown that fails must not be reported as a successful run."""
    _fake_docker(monkeypatch, smoke_module, down_fails=True)
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.owns_project = True

    torn_down, _ = instance.cleanup()
    assert torn_down is False, "a failed `down` must be reported as a failure"


def test_smoke_script_tears_the_project_down_after_an_unexpected_error(
    smoke_module, monkeypatch
) -> None:
    """The CLI itself must tear the project down after an unexpected error.

    The test drives `main()`, not the internals: it would still pass if
    `main()` stopped cleaning up after an unexpected error.
    """
    calls = _fake_docker(monkeypatch, smoke_module)
    # The CLI refuses to run without a Docker CLI; the fake runner stands in
    # for it.
    monkeypatch.setattr(smoke_module.shutil, "which", lambda name: "/usr/bin/docker")

    def boom(self) -> None:
        # The startup was attempted, so the teardown has to be armed.
        self.owns_project = True
        raise IndexError("unexpected")

    monkeypatch.setattr(smoke_module.MonitoringSmokeTest, "run_all", boom)

    exit_code = smoke_module.main([])
    assert exit_code != 0, "an unexpected error must be a failed run"
    assert [c for c in calls if "down" in c], (
        "the teardown must still run after an unexpected error"
    )


def test_smoke_script_reports_a_failed_teardown_through_the_cli(smoke_module, monkeypatch) -> None:
    """A failed `down` after successful checks must make the CLI exit 1."""
    calls = _fake_docker(monkeypatch, smoke_module, down_fails=True)
    # The CLI refuses to run without a Docker CLI; the fake runner stands in
    # for it.
    monkeypatch.setattr(smoke_module.shutil, "which", lambda name: "/usr/bin/docker")

    def fake_run_all(self) -> None:
        # The checks passed and the startup was attempted, so the teardown
        # has to be armed.
        self.owns_project = True

    monkeypatch.setattr(smoke_module.MonitoringSmokeTest, "run_all", fake_run_all)

    exit_code = smoke_module.main([])
    assert exit_code == 1, (
        "a failed teardown after successful checks must be reported as a failed run"
    )
    assert [c for c in calls if "down" in c]


def test_smoke_script_accepts_the_real_topology(smoke_module, compose_model: dict) -> None:
    """The smoke test's own dependency-graph check must accept this Compose file.

    It raises SmokeFailure when the closure is not exactly the expected core
    topology or when it reaches into the ai/workers profiles.
    """
    instance = _smoke_instance(smoke_module, compose_model)
    instance.step_dependency_graph()


def test_smoke_script_computes_the_expected_ports(smoke_module, compose_model: dict) -> None:
    instance = _smoke_instance(smoke_module, compose_model)
    assert instance.published_ports() == instance.expected_ports


def test_smoke_script_reads_the_ports_of_a_rendered_compose_model(
    smoke_module, compose_model: dict
) -> None:
    """The port check must work on the RENDERED model, not only on the YAML.

    `docker compose config --format json` normalizes the short port syntax
    into objects whose `published` field is the host port and whose `target`
    field is the container port. The smoke test reads that rendered model, so
    the expectation has to be verified against the same shape.
    """
    rendered = {"services": {}}
    for name, service in compose_model["services"].items():
        ports = []
        for mapping in service.get("ports") or []:
            text = str(mapping).split("/", 1)[0]
            parts = text.split(":")
            if len(parts) == 3:
                host_ip, published, target = parts
            elif len(parts) == 2:
                host_ip, published, target = "0.0.0.0", parts[0], parts[1]
            else:
                host_ip, published, target = "0.0.0.0", "", parts[0]
            ports.append(
                {
                    "mode": "ingress",
                    "host_ip": host_ip,
                    "target": int(target),
                    "published": published,
                    "protocol": "tcp",
                }
            )
        rendered["services"][name] = {"ports": ports}

    instance = _smoke_instance(smoke_module, rendered)
    assert instance.published_ports() == instance.expected_ports


def test_smoke_script_reads_the_dashboard_expressions(smoke_module) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    expressions = instance.dashboard_expressions()
    assert len(expressions) == 6


def test_smoke_script_generates_a_unique_project_name(smoke_module, compose_model: dict) -> None:
    first = _smoke_instance(smoke_module, compose_model)
    second = _smoke_instance(smoke_module, compose_model)
    assert first.project.startswith("socopilot-d1-smoke-")
    assert first.project != second.project


def test_smoke_script_rejects_the_removed_exact_project_name_option(
    smoke_module, compose_model: dict
) -> None:
    with pytest.raises(SystemExit):
        smoke_module.build_parser().parse_args(
            ["--project-name", "socopilot-d1-api-build-20261217"]
        )
    args = smoke_module.build_parser().parse_args([])
    assert not hasattr(args, "project_name"), (
        "the CLI must not expose an exact project-name override"
    )
    assert "--project-name" not in smoke_module.build_parser().format_help()
    assert "--project-name" in smoke_module.MonitoringSmokeTest(args).compose_cmd("config")


def test_smoke_script_same_project_prefix_cannot_share_retained_volumes(
    smoke_module, compose_model: dict
) -> None:
    first = _smoke_instance(smoke_module, compose_model, ["--project", "shared-prefix"])
    second = _smoke_instance(smoke_module, compose_model, ["--project", "shared-prefix"])

    assert first.project.startswith("shared-prefix-")
    assert second.project.startswith("shared-prefix-")
    assert first.project != second.project
    assert first.api_image != second.api_image

    first_down = first.compose_cmd("down", "--remove-orphans")
    second_down = second.compose_cmd("down", "--remove-orphans")
    assert first_down[first_down.index("--project-name") + 1] == first.project
    assert second_down[second_down.index("--project-name") + 1] == second.project
    assert first_down[first_down.index("--project-name") + 1] != (
        second_down[second_down.index("--project-name") + 1]
    )
    assert "--volumes" not in first_down and "--volumes" not in second_down

    with pytest.raises(SystemExit):
        smoke_module.build_parser().parse_args(["--project-name", first.project])


def test_smoke_script_explicit_api_image_is_independent_of_the_generated_project(
    smoke_module, compose_model: dict
) -> None:
    instance = _smoke_instance(
        smoke_module,
        compose_model,
        ["--project", "api-build", "--api-image", "registry.example/socopilot/api:verified"],
    )
    assert instance.project.startswith("api-build-")
    assert instance.project != "api-build"
    assert instance.api_image == "registry.example/socopilot/api:verified"
    assert instance.compose_env["SOCOPILOT_API_IMAGE"] == instance.api_image
    assert instance.compose_cmd("config")[:4] == [
        "docker",
        "compose",
        "--project-name",
        instance.project,
    ]


@pytest.mark.parametrize(
    ("command_kind", "conflict"),
    [("ps", "existing-container"), ("network", "existing-network"), ("volume", "existing-volume")],
)
def test_smoke_script_rejects_an_existing_selected_project(
    smoke_module, monkeypatch, command_kind: str, conflict: str
) -> None:
    instance = _smoke_instance(
        smoke_module,
        {"services": {}},
        ["--project", "prebuilt"],
    )
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        matches = command_kind == "ps" and argv[1] == "ps"
        matches = matches or (
            command_kind == "network" and argv[1:3] == ["network", "ls"]
        )
        matches = matches or (
            command_kind == "volume" and argv[1:3] == ["volume", "ls"]
        )
        return smoke_module.CommandResult(argv, 0, conflict if matches else "", "")

    monkeypatch.setattr(smoke_module, "run", fake_run)

    with pytest.raises(smoke_module.SmokeFailure, match="already exists"):
        instance.step_project_ownership(smoke_module.Deadline(30, "preflight"))
    assert instance.project.startswith("prebuilt-")
    assert all(
        f"label=com.docker.compose.project={instance.project}" in call for call in calls
    )


def test_smoke_script_skip_build_verifies_the_selected_api_image(
    smoke_module, monkeypatch
) -> None:
    instance = _smoke_instance(
        smoke_module,
        {"services": {}},
        ["--api-image", "prebuilt-project-api:latest", "--skip-api-build"],
    )
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        return smoke_module.CommandResult(argv, 0, "sha256:image-id\n", "")

    monkeypatch.setattr(smoke_module, "run", fake_run)
    instance.step_prebuilt_api_image(smoke_module.Deadline(30, "preflight"))
    assert calls == [
        [
            "docker",
            "image",
            "inspect",
            "--format",
            "{{.Id}}",
            "prebuilt-project-api:latest",
        ]
    ]


def test_smoke_script_fails_closed_when_prebuilt_image_is_missing(
    smoke_module, monkeypatch
) -> None:
    instance = _smoke_instance(
        smoke_module,
        {"services": {}},
        ["--api-image", "missing-project-api:latest", "--skip-api-build"],
    )
    monkeypatch.setattr(
        smoke_module,
        "run",
        lambda argv, **kwargs: smoke_module.CommandResult(argv, 1, "", "not found"),
    )

    with pytest.raises(smoke_module.SmokeFailure, match="local API image"):
        instance.step_prebuilt_api_image(smoke_module.Deadline(30, "preflight"))


def test_smoke_script_skip_build_does_not_invoke_api_build(
    smoke_module, monkeypatch
) -> None:
    instance = _smoke_instance(
        smoke_module, {"services": {}}, ["--skip-api-build"]
    )
    monkeypatch.setattr(instance, "step_preflight", lambda: None)
    monkeypatch.setattr(instance, "step_pull_images", lambda deadline: None)
    monkeypatch.setattr(
        instance,
        "step_build_api",
        lambda deadline: pytest.fail("API build ran in reuse mode"),
    )
    for name in (
        "step_start",
        "step_wait_healthy",
        "step_datastores",
        "step_api",
        "step_prometheus",
        "step_http_metric_has_data",
        "step_grafana",
    ):
        monkeypatch.setattr(instance, name, lambda: None)
    monkeypatch.setattr(instance, "step_container_inventory", lambda deadline: None)

    instance.run_all()


def test_smoke_script_startup_never_builds_or_pulls(
    smoke_module, monkeypatch
) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    calls = []
    monkeypatch.setattr(
        instance,
        "compose",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    monkeypatch.setattr(instance, "step_container_inventory", lambda deadline: None)

    instance.step_start()

    args, kwargs = calls[0]
    assert args == ("up", "--no-build", "--pull", "never", "-d", "api", "prometheus", "grafana")
    assert kwargs["profiles"] == (smoke_module.MONITORING_PROFILE,)
    assert instance.owns_project is True


def test_smoke_script_cleanup_remains_scoped_to_the_generated_project(
    smoke_module, monkeypatch
) -> None:
    instance = _smoke_instance(
        smoke_module, {"services": {}}, ["--project", "cleanup"]
    )
    instance.owns_project = True
    calls = _fake_docker(monkeypatch, smoke_module)

    torn_down, _ = instance.cleanup()

    assert torn_down is True
    down = next(call for call in calls if "down" in call)
    assert instance.project.startswith("cleanup-")
    assert down[down.index("--project-name") + 1] == instance.project
    assert "--remove-orphans" in down
    assert "--volumes" not in down


def test_smoke_script_never_deletes_a_volume(smoke_module) -> None:
    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    for forbidden in ("volume prune", "docker volume rm", "-v\n", '"-v"'):
        assert forbidden not in source


# ---------------------------------------------------------------------------
# Documentation
# ---------------------------------------------------------------------------


def test_readme_documents_the_explicit_env_file_commands() -> None:
    text = README.read_text(encoding="utf-8")
    assert "--env-file .env" in text
    assert "-f docker/docker-compose.yml" in text


def test_readme_documents_the_three_startup_commands() -> None:
    text = README.read_text(encoding="utf-8")
    assert "--profile monitoring" in text
    assert text.count("--profile ai") >= 2


def test_readme_documents_the_monitoring_profile_services() -> None:
    text = README.read_text(encoding="utf-8")
    for name in ("prometheus", "grafana"):
        assert name in text


# ===========================================================================
# Stage D1 second pass: the false-success and correctness regressions
#
# Every test in this section guards one specific way the D1 tooling could
# report a success it did not earn.
# ===========================================================================


CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
DOCS_README = REPO_ROOT / "docs" / "README.md"


def _powershell_section(text: str, heading: str) -> str:
    """The body of a `Write-Section "<heading>"` block of a PowerShell script."""
    marker = f'Write-Section "{heading}"'
    assert marker in text, f"the script must contain the section '{heading}'"
    rest = text[text.index(marker) + len(marker) :]
    end = rest.find('Write-Section "')
    return rest if end == -1 else rest[:end]


def _smoke_class(smoke_module, name: str) -> str:
    """The source of a class of the smoke script."""
    import ast

    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return ast.get_source_segment(source, node) or ""
    raise AssertionError(f"the smoke script has no class '{name}'")


def _smoke_functions(smoke_module) -> dict:
    import ast

    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    return {
        node.name: ast.get_source_segment(source, node) or ""
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
    }


# ---------------------------------------------------------------------------
# scripts/verify.ps1: required datastores, project-scoped probes, the
# health contract
# ---------------------------------------------------------------------------


def test_verify_script_treats_postgres_and_redis_as_required() -> None:
    """A missing or broken datastore must fail the run, not warn about it."""
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    for heading in ("PostgreSQL health", "Redis health"):
        section = _powershell_section(text, heading)
        assert "Write-Fail" in section, f"the '{heading}' check is required and must fail the run"
        assert "Write-Warn" not in section, (
            f"the '{heading}' check must not be downgraded to a warning"
        )
        assert "it is required" in section, f"the '{heading}' check must say that it is required"


def test_verify_script_scopes_every_probe_to_the_selected_project() -> None:
    """A foreign stack on the same port must never make this project pass."""
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert "Get-ComposePublishedPort" in text, (
        "verify.ps1 must resolve the published ports from the selected project"
    )
    assert '"port"' in text, "the published port has to be resolved with `docker compose port`"
    for literal in (
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost:9090",
        "http://127.0.0.1:9090",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
    ):
        assert literal not in text, (
            f"verify.ps1 must not probe the hard-coded endpoint {literal!r}: the "
            "endpoint has to come from the selected Compose project"
        )


def test_verify_script_enforces_the_health_contract() -> None:
    """Both halves of the contract are checked, and a violation is fatal."""
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert '$overall -ne "down"' in text, "a failed subsystem check must require status='down'"
    assert "$probe.StatusCode -ne 503" in text, "a failed subsystem check must require HTTP 503"
    assert '$overall -ne "ok"' in text, "an all-healthy answer must require status='ok'"
    assert "$probe.StatusCode -ne 200" in text, "an all-healthy answer must require HTTP 200"
    assert "The application is NOT fully ready" in text, (
        "a core-only stack must never be described as ready"
    )
    assert '$db -eq "ok"' in text and '$rd -eq "ok"' in text, (
        "the database and redis checks must be required"
    )


def test_verify_script_exits_non_zero_when_a_check_fails() -> None:
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert "if ($script:Failures -eq 0)" in text
    assert "exit 1" in text, "a failed check must produce a non-zero exit code"


def test_verify_script_never_probes_a_foreign_port() -> None:
    """The literal container ports are the ones the Compose model declares."""
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert "-ContainerPort 8000" in text
    assert "-ContainerPort 9090" in text
    assert "-ContainerPort 3000" in text


# ---------------------------------------------------------------------------
# scripts/smoke_monitoring.py: true per-stage deadlines
# ---------------------------------------------------------------------------


def test_smoke_script_rejects_a_non_positive_or_non_finite_timeout(smoke_module) -> None:
    """A stage deadline must be a finite number of seconds greater than zero."""
    import argparse

    for value in ("0", "-1", "-0.5", "nan", "inf", "-inf", "1e999", "not-a-number"):
        with pytest.raises(argparse.ArgumentTypeError):
            smoke_module.validate_timeout(value)
    assert smoke_module.validate_timeout("1") == 1.0
    assert smoke_module.validate_timeout("0.5") == 0.5


def test_smoke_script_measures_the_stages_with_a_monotonic_clock(smoke_module) -> None:
    """A wall-clock reading must never be used for a deadline."""
    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    assert "time.monotonic()" in source, (
        "the stage deadlines must be measured with time.monotonic()"
    )
    assert "time.time()" not in source, (
        "a wall-clock reading must never be used for a stage deadline"
    )


def test_smoke_script_deadline_is_finite_and_positive(smoke_module) -> None:
    for value in (0, -1, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            smoke_module.Deadline(value, "grafana")


def test_smoke_script_deadline_budget_is_bounded_by_the_remaining_time(smoke_module) -> None:
    deadline = smoke_module.Deadline(10.0, "api")
    assert deadline.budget(60.0) <= 10.0, (
        "an operation may never be allowed to run past the end of its stage"
    )
    assert deadline.budget(1.0) <= 1.0, "an operation may never run longer than its own maximum"
    deadline.started -= 9.5
    assert deadline.remaining() <= 0.5
    assert deadline.budget(60.0) <= 0.5
    assert deadline.expired() is False


def test_smoke_script_deadline_names_the_timed_out_stage(smoke_module) -> None:
    deadline = smoke_module.Deadline(1.0, "grafana")
    deadline.started -= 5.0
    assert deadline.expired() is True
    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        deadline.budget(10.0)
    assert excinfo.value.stage == "grafana"
    assert "grafana" in str(excinfo.value), (
        "the failure message must name the stage that ran out of time"
    )


def test_smoke_script_bounds_every_subprocess_and_http_call(smoke_module) -> None:
    """Every command and every request must carry a timeout."""
    import ast

    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id not in ("run", "http_get"):
            continue
        assert any(keyword.arg == "timeout" for keyword in node.keywords), (
            f"'{node.func.id}' is called at line {node.lineno} without a timeout; "
            "every operation must be bounded by the stage deadline"
        )


def test_smoke_script_never_sleeps_outside_the_stage_budget(smoke_module) -> None:
    import ast

    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    # `Deadline.sleep` is the one place that may call time.sleep: it clamps
    # the sleep to the time that is left in the stage.
    allowed = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "Deadline":
            for child in node.body:
                if isinstance(child, ast.FunctionDef) and child.name == "sleep":
                    allowed.update(id(item) for item in ast.walk(child))

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "sleep":
            continue
        if id(node) in allowed:
            continue
        if isinstance(node.func.value, ast.Name) and node.func.value.id == "time":
            pytest.fail(
                "time.sleep must be called through Deadline.sleep so that a sleep "
                "can never outlive its stage"
            )


def test_smoke_script_runs_every_stage_under_a_deadline(smoke_module) -> None:
    functions = _smoke_functions(smoke_module)
    for name in (
        "step_preflight",
        "step_start",
        "step_wait_healthy",
        "step_datastores",
        "step_api",
        "step_prometheus",
        "step_http_metric_has_data",
        "step_grafana",
    ):
        assert "Deadline(" in functions[name], f"'{name}' must run under a finite stage deadline"


def test_smoke_script_rejects_a_success_that_arrives_after_the_deadline(
    smoke_module, monkeypatch
) -> None:
    """A late success is a timeout, not a success."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    deadline = smoke_module.Deadline(30.0, "grafana")

    def fake_http_get(url, *, timeout=15.0, basic_auth=None, **kwargs):
        # The request consumed the whole remaining budget.
        deadline.started -= deadline.seconds + 1.0
        return 200, '{"database":"ok"}'

    monkeypatch.setattr(smoke_module, "http_get", fake_http_get)

    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.poll_http(
            f"{instance.grafana_base}/api/health",
            deadline,
            stage="grafana",
            accept=lambda code, text: code == 200,
        )
    assert excinfo.value.stage == "grafana"
    assert "deadline" in str(excinfo.value)


def test_smoke_script_keeps_the_last_response_for_diagnostics(smoke_module, monkeypatch) -> None:
    """A polling failure must carry the last response it saw."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    deadline = smoke_module.Deadline(5.0, "grafana")

    def fake_http_get(url, *, timeout=15.0, basic_auth=None, **kwargs):
        return 502, "grafana is not ready yet"

    def fake_sleep(seconds):
        deadline.started -= deadline.seconds + 1.0

    monkeypatch.setattr(smoke_module, "http_get", fake_http_get)
    monkeypatch.setattr(smoke_module.time, "sleep", fake_sleep)

    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.poll_http(
            f"{instance.grafana_base}/api/health",
            deadline,
            stage="grafana",
            accept=lambda code, text: code == 200,
        )
    assert excinfo.value.stage == "grafana"
    assert excinfo.value.detail.get("http_status") == 502
    assert "grafana is not ready yet" in str(excinfo.value.detail.get("body"))


def test_smoke_script_polls_grafana_health_until_it_answers(smoke_module) -> None:
    """Grafana needs a moment after `up`; a single request is not enough."""
    functions = _smoke_functions(smoke_module)
    assert "/api/health" in functions["step_grafana"]
    assert "poll_http" in functions["step_grafana"], (
        "the Grafana health endpoint must be polled until it answers"
    )
    assert "code == 200" in functions["step_grafana"]


# ---------------------------------------------------------------------------
# scripts/smoke_monitoring.py: the exact PostgreSQL health contract
# ---------------------------------------------------------------------------


def test_smoke_script_reads_the_container_health_field_exactly(smoke_module) -> None:
    services = smoke_module.parse_compose_ps("postgres\trunning\thealthy\n")
    assert services["postgres"]["health"] == "healthy"

    unhealthy = smoke_module.parse_compose_ps("postgres\trunning\tunhealthy\n")
    assert unhealthy["postgres"]["health"] == "unhealthy"
    assert unhealthy["postgres"]["health"] != "healthy", (
        "'unhealthy' must never be mistaken for 'healthy'"
    )

    starting = smoke_module.parse_compose_ps("postgres\tstarting\t\n")
    assert starting["postgres"]["health"] == ""


def test_smoke_script_requires_an_exactly_healthy_postgres(smoke_module) -> None:
    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    assert 'health == "healthy"' in source, "the PostgreSQL health must be compared exactly"
    for forbidden in ('"healthy" in ', "'healthy' in ", '"unhealthy" not in '):
        assert forbidden not in source, (
            f"the PostgreSQL health must not be matched by substring: {forbidden!r}"
        )


# ---------------------------------------------------------------------------
# scripts/smoke_monitoring.py: the strict health contract for both endpoints
# ---------------------------------------------------------------------------


def test_smoke_script_validates_the_full_health_relationship(smoke_module) -> None:
    functions = _smoke_functions(smoke_module)
    body = functions["step_api"]
    assert 'database != "ok"' in body, "the database check must be required"
    assert 'redis != "ok"' in body, "the redis check must be required"
    assert 'celery == "ok"' in body, (
        "the celery check must decide which of the two contracts applies"
    )
    assert 'overall != "ok" or status != 200' in body, (
        "an all-healthy answer must be status='ok' with HTTP 200"
    )
    assert 'overall != "down" or status != 503' in body, (
        "a core-only answer must be status='down' with HTTP 503"
    )


def test_smoke_script_never_calls_a_core_only_instance_ready(smoke_module) -> None:
    body = _smoke_functions(smoke_module)["step_api"]
    assert "NOT fully ready" in body, "the core-only answer must never be described as ready"
    assert "the application is fully ready" in body


def test_smoke_script_checks_both_health_endpoints(smoke_module) -> None:
    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    assert 'API_HEALTH_ROUTE = "/api/v1/health"' in source
    assert 'API_READY_ROUTE = "/api/v1/ready"' in source
    body = _smoke_functions(smoke_module)["step_api"]
    assert "for endpoint in API_PROBE_ROUTES" in body, (
        "both /api/v1/health and /api/v1/ready must be checked"
    )


# ---------------------------------------------------------------------------
# scripts/smoke_monitoring.py: dashboard validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("{not json", "is not valid JSON"),
        ("[1, 2, 3]", "is not a JSON object"),
        ('"a string"', "is not a JSON object"),
        (json.dumps({"panels": "not a list"}), "'panels' of"),
        (json.dumps({"panels": ["not an object"]}), "panel 0 of"),
        (json.dumps({"panels": [{"targets": "not a list"}]}), "'targets' of"),
        (json.dumps({"panels": [{"targets": ["not an object"]}]}), "target 0 of"),
        (json.dumps({"panels": [{"targets": [{"expr": ""}]}]}), "empty or non-string"),
        (json.dumps({"panels": [{"targets": [{"expr": 42}]}]}), "empty or non-string"),
        (json.dumps({"panels": [{"panels": "not a list"}]}), "nested 'panels' of"),
    ],
)
def test_smoke_script_rejects_a_malformed_dashboard(
    smoke_module, tmp_path, content, expected
) -> None:
    """Every dashboard file is validated, and the path is reported."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.repo_root = tmp_path
    dashboards = tmp_path / "infra" / "grafana" / "provisioning" / "dashboards" / "json"
    dashboards.mkdir(parents=True)
    (dashboards / "broken.json").write_text(content, encoding="utf-8")

    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.dashboard_expressions()

    assert excinfo.value.stage == "grafana"
    assert expected in str(excinfo.value), f"the failure must name the problem: {excinfo.value}"
    assert str(dashboards / "broken.json") in str(excinfo.value.detail.get("path")), (
        "the failure must carry the exact path of the offending file"
    )


def test_smoke_script_reports_a_missing_dashboard_directory(smoke_module, tmp_path) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.repo_root = tmp_path
    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.dashboard_expressions()
    assert excinfo.value.stage == "grafana"


def test_smoke_script_extracts_every_real_dashboard_expression(smoke_module) -> None:
    """The extraction must still find the six expressions of the two files."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    expressions = instance.dashboard_expressions()
    assert len(expressions) == 6
    assert all(expression.strip() for expression in expressions)


# ---------------------------------------------------------------------------
# scripts/smoke_monitoring.py: the counter-based traffic proof
# ---------------------------------------------------------------------------


def test_smoke_script_constrains_the_counter_to_the_verified_job_and_handler(
    smoke_module,
) -> None:
    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    assert 'job="' in source, "the counter must be constrained to the verified scrape job"
    assert "handler=~" in source, "the counter must be constrained to the verified health handler"
    assert "/api/v1/health" in source and "/api/v1/ready" in source

    # The job name is resolved from the tracked Prometheus configuration
    # instead of being hard-coded, so the proof follows the real scrape job.
    instance = _smoke_instance(smoke_module, {"services": {}})
    assert instance.prometheus_api_job() == "socopilot-api"


def test_smoke_script_fails_when_the_prometheus_configuration_does_not_scrape_the_api(
    smoke_module, tmp_path
) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.repo_root = tmp_path
    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.prometheus_api_job()
    assert excinfo.value.stage == "prometheus"


def test_smoke_script_proves_the_counter_grows_after_a_traffic_burst(
    smoke_module, monkeypatch
) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})

    queries: list[str] = []
    counter = {"value": 1.0}

    def fake_query(query, dl):
        queries.append(query)
        return counter["value"]

    def fake_http_get(url, *, timeout=15.0, basic_auth=None, **kwargs):
        counter["value"] += 1.0
        return 200, "{}"

    monkeypatch.setattr(instance, "query_prometheus", fake_query)
    monkeypatch.setattr(
        instance,
        "discover_http_metric",
        lambda dl: ("http_requests_total", ["/api/v1/health", "/api/v1/ready"]),
    )
    monkeypatch.setattr(smoke_module, "http_get", fake_http_get)
    monkeypatch.setattr(smoke_module.time, "sleep", lambda seconds: None)

    instance.step_http_metric_has_data()

    assert len(queries) >= 2, "the counter must be read before and after the burst"
    assert queries[0] == queries[-1], "the same query must be used before and after"
    assert 'job="socopilot-api"' in queries[0]
    assert "handler=~" in queries[0]
    assert "/api/v1/health" in queries[0]
    assert "/api/v1/ready" in queries[0]


def test_smoke_script_fails_when_the_counter_does_not_grow(smoke_module, monkeypatch) -> None:
    """`/metrics` answering 200 is not a traffic proof."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.args.timeout = 0.2

    monkeypatch.setattr(instance, "query_prometheus", lambda query, dl: 1.0)
    monkeypatch.setattr(
        instance,
        "discover_http_metric",
        lambda dl: ("http_requests_total", ["/api/v1/health", "/api/v1/ready"]),
    )
    monkeypatch.setattr(smoke_module, "http_get", lambda *a, **k: (200, "{}"))
    monkeypatch.setattr(smoke_module.time, "sleep", lambda seconds: None)

    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.step_http_metric_has_data()
    assert excinfo.value.stage == "prometheus"


def test_smoke_script_reads_the_counter_name_from_the_exposition(smoke_module) -> None:
    """The `_created` bookkeeping series must not be mistaken for the counter."""
    body = (
        "# HELP http_requests_total Total number of requests\n"
        "# TYPE http_requests_total counter\n"
        'http_requests_total{handler="/api/v1/health",method="GET",status="503"} 4.0\n'
        'http_requests_total{handler="/api/v1/ready",method="GET",status="503"} 2.0\n'
        'http_requests_created{handler="/api/v1/health",method="GET",status="503"} 1.0\n'
    )
    instance = _smoke_instance(smoke_module, {"services": {}})
    deadline = smoke_module.Deadline(30.0, "prometheus")

    original = smoke_module.http_get

    def fake_http_get(url, *, timeout=15.0, basic_auth=None, **kwargs):
        return 200, body

    smoke_module.http_get = fake_http_get
    try:
        metric, routes = instance.discover_http_metric(deadline)
    finally:
        smoke_module.http_get = original

    assert metric == "http_requests_total"
    assert routes == ["/api/v1/health", "/api/v1/ready"]


def test_smoke_script_fails_when_the_health_routes_are_not_counted(
    smoke_module, monkeypatch
) -> None:
    body = (
        "# HELP http_requests_total Total number of requests\n"
        'http_requests_total{handler="/metrics",method="GET",status="200"} 4.0\n'
    )
    instance = _smoke_instance(smoke_module, {"services": {}})
    deadline = smoke_module.Deadline(30.0, "prometheus")

    original = smoke_module.http_get
    smoke_module.http_get = lambda *a, **k: (200, body)
    try:
        with pytest.raises(smoke_module.SmokeFailure) as excinfo:
            instance.discover_http_metric(deadline)
    finally:
        smoke_module.http_get = original
    assert excinfo.value.stage == "prometheus"


# ---------------------------------------------------------------------------
# scripts/smoke_monitoring.py: the Grafana credentials
# ---------------------------------------------------------------------------


def test_smoke_script_takes_the_grafana_credentials_from_the_resolved_model(
    smoke_module,
) -> None:
    model = {
        "services": {
            "grafana": {
                "environment": {
                    "GF_SECURITY_ADMIN_USER": "admin",
                    "GF_SECURITY_ADMIN_PASSWORD": "s3cr3t-value",
                }
            }
        }
    }
    instance = _smoke_instance(smoke_module, model)
    instance.step_grafana_credentials()
    assert instance.grafana_auth == ("admin", "s3cr3t-value")
    assert "s3cr3t-value" not in instance.redact("the value is s3cr3t-value")


def test_smoke_script_fails_when_the_resolved_model_has_no_grafana_credentials(
    smoke_module,
) -> None:
    model = {"services": {"grafana": {"environment": {"GF_SECURITY_ADMIN_USER": "admin"}}}}
    instance = _smoke_instance(smoke_module, model)
    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.step_grafana_credentials()
    assert excinfo.value.stage == "preflight"
    assert "GF_SECURITY_ADMIN_PASSWORD" in str(excinfo.value)


def test_smoke_script_has_no_hand_written_dotenv_parser(smoke_module) -> None:
    """Compose owns the dotenv rules; the smoke test must not re-implement them."""
    import ast

    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    functions = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for forbidden in (
        "read_env_assignments",
        "read_env",
        "parse_env",
        "parse_dotenv",
        "load_env",
    ):
        assert forbidden not in functions, (
            f"the Grafana credentials must come from the resolved Compose model, "
            f"not from a hand-written parser ({forbidden!r})"
        )
    # `shlex.quote` is used to quote the recovery command; the dotenv
    # parsers that this test forbids would use `shlex` to SPLIT a line.
    for forbidden in (
        "shlex.split",
        "shlex.shlex",
        "shlex.lexer",
        'line.startswith("export ")',
        "line.startswith('export ')",
    ):
        assert forbidden not in source, (
            f"the Grafana credentials must come from the resolved Compose model, "
            f"not from a hand-written parser ({forbidden!r})"
        )


def test_smoke_script_redacts_the_credentials_it_reports(smoke_module) -> None:
    """Redaction covers the failure details and the exception path too."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.remember_secret("s3cr3t-value")

    failure = smoke_module.SmokeFailure("api", "boom s3cr3t-value", {"body": "s3cr3t-value"})
    assert "s3cr3t-value" not in instance.redact(failure.message)
    assert "s3cr3t-value" not in instance.redact(str(failure.detail))

    functions = _smoke_functions(smoke_module)
    main = functions["main"]
    assert "redact" in main, "the failure report must redact the credential values"
    # Every path that prints a message must redact it: the failure message,
    # the failure details, the diagnostics error and the unexpected error.
    assert "test.redact(failure.message)" in main
    assert "test.redact(str(value))" in main
    assert "test.redact(str(error))" in main


def test_smoke_script_never_prints_a_grafana_credential(smoke_module) -> None:
    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    for line in source.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if "print(" not in stripped:
            continue
        for forbidden in (
            "grafana_auth",
            "GF_SECURITY_ADMIN_PASSWORD",
            "GF_SECURITY_ADMIN_USER",
            "secrets",
        ):
            assert forbidden not in stripped, (
                f"the smoke test prints something that carries a credential: {stripped!r}"
            )


# ---------------------------------------------------------------------------
# scripts/dev.ps1: the array wrapper
# ---------------------------------------------------------------------------


def test_dev_script_wraps_the_grafana_key_lookup_in_an_array() -> None:
    """An empty result must arrive as an empty array, never as $null."""
    text = DEV_SCRIPT.read_text(encoding="utf-8")
    assert text.count("@(Get-ActiveGrafanaKeyNames") == 2, (
        "every use of Get-ActiveGrafanaKeyNames must be wrapped in @()"
    )
    assert "-notcontains" in text, (
        "the membership test must use -notcontains, which is safe for an empty array"
    )


def test_dev_script_never_overwrites_an_existing_environment_file() -> None:
    text = DEV_SCRIPT.read_text(encoding="utf-8")
    assert text.count("Copy-Item") == 2
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if "Copy-Item" not in line:
            continue
        window = "\n".join(lines[max(0, index - 4) : index])
        assert "if (-not (Test-Path" in window, (
            f"a Copy-Item must be guarded by an existence check: {line.strip()!r}"
        )


# ---------------------------------------------------------------------------
# Documentation
# ---------------------------------------------------------------------------


def test_readme_documents_the_minimum_compose_version() -> None:
    text = README.read_text(encoding="utf-8")
    assert "v2.24.0" in text, "the minimum Docker Compose version must be documented"
    assert "2.24.0" in text


def test_smoke_script_enforces_the_minimum_compose_version(smoke_module) -> None:
    assert smoke_module.MIN_COMPOSE_VERSION == (2, 24, 0)
    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    assert "version < MIN_COMPOSE_VERSION" in source, (
        "the preflight must refuse an unsupported Compose version"
    )
    functions = _smoke_functions(smoke_module)
    assert "step_compose_version" in functions
    assert "docker" in functions["step_compose_version"]


def test_readme_documents_the_worker_metric_limitation() -> None:
    text = README.read_text(encoding="utf-8")
    assert "Worker activity is not collected" in text, (
        "the README must state that worker activity is not collected"
    )
    assert "api:8000/metrics" in text, "the README must name the single scrape target"


def test_readme_does_not_claim_that_an_empty_panel_proves_no_enrichment() -> None:
    text = " ".join(README.read_text(encoding="utf-8").split())
    assert "proves nothing about enrichment" in text
    assert "no data was ever scraped" in text
    assert "An empty panel means *no data was produced*" not in text, (
        "an empty panel cannot prove that no enrichment happened"
    )


def test_the_documentation_never_implies_that_naming_a_service_activates_a_profile() -> None:
    """Naming a service activates only ITS OWN profile, never a dependency's."""
    for path in (
        README,
        DOCS_README,
        COMPOSE_FILE,
        DEV_SCRIPT,
    ):
        text = " ".join(path.read_text(encoding="utf-8").split())
        for forbidden in (
            "requesting this worker also activates that profile",
            "Naming a service explicitly activates the profile that carries it",
            "Naming a service activates the profile that carries it.",
        ):
            assert forbidden not in text, (
                f"{path.name} implies that naming a service activates a profile: {forbidden!r}"
            )


def test_readme_documents_the_project_name_that_verification_needs() -> None:
    """The documented project names must not send the verification elsewhere."""
    text = README.read_text(encoding="utf-8")
    assert "-ProjectName" in text, (
        "the README must tell the reader to pass the project name to verify.ps1"
    )
    assert "socopilot-core" in text
    assert "socopilot-d1-smoke-" in text


def test_readme_documents_the_health_contract() -> None:
    text = README.read_text(encoding="utf-8")
    assert "HTTP 503" in text and "HTTP 200" in text
    assert "not** call" in text or "not call" in text, (
        "the README must not describe a core-only stack as ready"
    )


def test_the_docs_do_not_claim_that_promql_parser_is_the_prometheus_engine() -> None:
    for path in (README, CI_WORKFLOW, DOCS_README):
        text = path.read_text(encoding="utf-8")
        assert "the Rust engine Prometheus itself uses" not in text, (
            f"{path.name} misattributes promql-parser to Prometheus itself"
        )


# ---------------------------------------------------------------------------
# The CI workflow
# ---------------------------------------------------------------------------


def test_only_the_infra_static_job_disables_credential_persistence() -> None:
    workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    assert "infra-static" in jobs
    for name, job in jobs.items():
        checkouts = [
            step
            for step in (job.get("steps") or [])
            if str(step.get("uses", "")).startswith("actions/checkout")
        ]
        assert checkouts, f"the '{name}' job must check the repository out"
        for step in checkouts:
            persist = (step.get("with") or {}).get("persist-credentials")
            if name == "infra-static":
                assert persist is False, (
                    "the infra-static job only reads tracked files and must not "
                    "persist the checkout credential"
                )
            else:
                assert persist is None, (
                    f"the '{name}' job must keep its checkout credential behaviour unchanged"
                )


def test_the_workflow_permissions_are_unchanged() -> None:
    workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    assert workflow.get("permissions") == {"contents": "read"}


def test_the_infra_static_job_stays_docker_free() -> None:
    """The Stage D1 brief forbids adding a Docker runtime CI job."""
    workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    job = workflow["jobs"]["infra-static"]
    assert "services" not in job, "the infra-static job must not start a service container"
    for step in job.get("steps") or []:
        run = str(step.get("run") or "")
        assert "docker " not in run and "docker compose" not in run, (
            "the infra-static job must not shell out to docker"
        )


# ---------------------------------------------------------------------------
# Stage D1 third pass: the regressions the CodeRabbit re-review of
# 76e2183 pointed at
# ---------------------------------------------------------------------------


def test_the_smoke_script_uses_the_provisioned_dashboard_uids(smoke_module) -> None:
    """A wrong dashboard UID makes the smoke test fail at runtime.

    The UID of a provisioned dashboard is the `uid` field of its JSON
    document. A hard-coded typo is invisible to every static check, so the
    constant is compared with the tracked files.
    """
    provisioned = set()
    for path in sorted(DASHBOARD_JSON_DIR.glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        provisioned.add(str(document.get("uid")))

    assert set(smoke_module.DASHBOARD_UIDS) == provisioned, (
        "the smoke test must address the dashboards by their provisioned UID"
    )
    assert "socopilot-phase2" in smoke_module.DASHBOARD_UIDS


def test_the_smoke_script_makes_direct_http_connections(smoke_module) -> None:
    """No ambient proxy and no cross-origin redirect for the credentials."""
    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    assert "http.client" in source, "the HTTP calls must go through a direct connection"
    assert "urllib.request" not in source, (
        "urllib.request honours the ambient proxy environment variables; the "
        "Grafana credentials would travel through that proxy"
    )
    assert "urlopen" not in source


def test_the_http_read_is_bounded_by_the_deadline(smoke_module) -> None:
    """Every read of the response has to be bounded by the stage deadline.

    The deadline is enforced by the socket underneath the HTTP connection:
    it recomputes the timeout of every single operation from the time that
    is left in the stage, so the SUM of all operations is bounded by the
    deadline and not by the number of operations.
    """
    body = _smoke_functions(smoke_module)["http_get"]
    assert "_DeadlineConnection" in body, (
        "the request must use the connection that enforces the absolute deadline"
    )
    assert "read1" in body, (
        "the body must be read in chunks, so an oversized response is bounded too"
    )
    assert "MAX_RESPONSE_BYTES" in body, "the size of a response must be bounded"

    socket_body = _smoke_class(smoke_module, "_DeadlineSocket")
    assert "recv_into" in socket_body, (
        "the socket has to guard the reads: that is where the status line, the "
        "headers and the body are read"
    )
    assert "deadline.remaining()" in socket_body, (
        "the timeout of every operation must be recomputed from the time that is left in the stage"
    )
    assert "DeadlineExpired" in socket_body, (
        "an operation that starts after the deadline must be refused, not attempted"
    )
    assert "sendall" in socket_body, "the request itself is part of the deadline"


def test_the_deadline_budget_never_extends_the_stage(smoke_module, monkeypatch) -> None:
    """The budget has to be measured against a FIXED clock.

    A real clock reading would make the assertion a race: the stage could
    tick over between the construction of the deadline and the assertion.
    The clock is therefore frozen, the start is set explicitly, and the
    expiry is a separate, later step.
    """
    import time as time_module

    class _FixedClock:
        """A monotonic clock that only moves when the test moves it."""

        def __init__(self) -> None:
            self.now = 1000.0

        def monotonic(self) -> float:
            return self.now

        def sleep(self, seconds: float) -> None:
            self.now += seconds

    real_before = time_module.monotonic()
    clock = _FixedClock()
    monkeypatch.setattr(smoke_module, "time", clock)

    deadline = smoke_module.Deadline(10.0, "api")
    deadline.started = 1000.0

    # At a fixed instant the budget is positive and never larger than the
    # time that is left in the stage.
    assert deadline.remaining() == pytest.approx(10.0)
    assert deadline.budget(60.0) == pytest.approx(10.0)
    assert deadline.budget(1.0) == pytest.approx(1.0)
    assert deadline.expired() is False

    # Close to the expiry the budget shrinks with the clock.
    clock.now = 1009.5
    remaining = deadline.remaining()
    assert remaining == pytest.approx(0.5)
    assert deadline.budget(60.0) <= remaining, (
        "an operation may never be given more time than the stage has left"
    )
    assert deadline.budget(60.0) == pytest.approx(0.5)

    # At the expiry the budget is refused instead of being clamped to zero.
    clock.now = 1010.0
    assert deadline.expired() is True
    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        deadline.budget(60.0)
    assert excinfo.value.stage == "api"

    # The real clock is untouched: the production code still measures its
    # deadline against `time.monotonic`.
    assert smoke_module.time is clock
    assert time_module.monotonic() >= real_before


def test_the_project_name_is_unique_even_with_a_user_supplied_prefix(
    smoke_module,
) -> None:
    """Two concurrent runs must never share a Compose project."""
    args = smoke_module.build_parser().parse_args(["--project", "socopilot-core"])
    first = smoke_module.MonitoringSmokeTest(args)
    second = smoke_module.MonitoringSmokeTest(args)
    assert first.project != second.project
    assert first.project.startswith("socopilot-core-")

    default = smoke_module.build_parser().parse_args([])
    assert smoke_module.MonitoringSmokeTest(default).project.startswith("socopilot-d1-smoke-")


def test_the_teardown_is_armed_only_when_the_startup_is_attempted(
    smoke_module,
) -> None:
    """The preflight creates nothing, so it must not arm the teardown."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    assert instance.owns_project is False
    source = SMOKE_SCRIPT.read_text(encoding="utf-8")
    armed = [line.strip() for line in source.splitlines() if "self.owns_project = True" in line]
    assert len(armed) == 1, "the teardown is armed in exactly one place"
    start = source.index("def step_start")
    assert source.index("self.owns_project = True") > start, (
        "the teardown must be armed when the startup is attempted, not before"
    )


def test_the_prometheus_job_needs_the_path_and_the_target_in_one_job(
    smoke_module, tmp_path
) -> None:
    """An unrelated job must not take over the name of the API job."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.repo_root = tmp_path
    config = tmp_path / "infra" / "prometheus"
    config.mkdir(parents=True)
    # Neither job has the path AND the target: the first scrapes another
    # target, the second scrapes another path.
    (config / "prometheus.yml").write_text(
        "scrape_configs:\n"
        "  - job_name: other-job\n"
        "    metrics_path: /metrics\n"
        "    static_configs:\n"
        '      - targets: ["other:8000"]\n'
        "  - job_name: api-job\n"
        "    metrics_path: /other\n"
        "    static_configs:\n"
        '      - targets: ["api:8000"]\n',
        encoding="utf-8",
    )
    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.prometheus_api_job()
    assert excinfo.value.stage == "prometheus"


def test_a_dashboard_document_must_carry_the_dashboard_structure(smoke_module, tmp_path) -> None:
    """A JSON file without a 'panels' key is not a dashboard."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.repo_root = tmp_path
    dashboards = tmp_path / "infra" / "grafana" / "provisioning" / "dashboards" / "json"
    dashboards.mkdir(parents=True)
    (dashboards / "no-panels.json").write_text(
        json.dumps({"uid": "x", "title": "no panels"}), encoding="utf-8"
    )
    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.dashboard_expressions()
    assert excinfo.value.stage == "grafana"
    assert "panels" in str(excinfo.value)


def test_a_dashboard_panel_without_targets_stays_valid(smoke_module, tmp_path) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.repo_root = tmp_path
    dashboards = tmp_path / "infra" / "grafana" / "provisioning" / "dashboards" / "json"
    dashboards.mkdir(parents=True)
    (dashboards / "ok.json").write_text(
        json.dumps({"uid": "x", "panels": [{"title": "no targets"}]}), encoding="utf-8"
    )
    assert instance.dashboard_expressions() == []


def test_a_grafana_authentication_failure_is_reported_separately(smoke_module, monkeypatch) -> None:
    """HTTP 401 is a credential problem, not a missing datasource."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.grafana_auth = ("admin", "secret")

    def fake_http_get(url, *, timeout=15.0, basic_auth=None, **kwargs):
        # The health endpoint is fine; the authenticated datasource call is
        # the one that is rejected.
        if url.endswith("/api/health"):
            return 200, '{"database":"ok"}'
        return 401, '{"message":"invalid credentials"}'

    monkeypatch.setattr(smoke_module, "http_get", fake_http_get)
    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.step_grafana()
    assert excinfo.value.stage == "grafana"
    assert "credential" in str(excinfo.value).lower()
    assert "401" in str(excinfo.value)


def test_the_traffic_proof_requires_the_completed_request_count(smoke_module, monkeypatch) -> None:
    """The counter has to grow by at least the number of burst requests.

    The counter grows by exactly ONE while TEN requests complete. The
    increase is positive - a counter that does not move at all is a
    different failure - but it is far below the number of completed
    requests, so the proof must be rejected.
    """
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.args.timeout = 0.5

    monkeypatch.setattr(
        instance,
        "discover_http_metric",
        lambda dl: ("http_requests_total", ["/api/v1/health", "/api/v1/ready"]),
    )
    # 1.0 before the burst and 2.0 afterwards: an increase of exactly one.
    state = {"bursted": False}

    def fake_query(query, dl):
        return 2.0 if state["bursted"] else 1.0

    def fake_http_get(url, *, timeout=15.0, basic_auth=None, **kwargs):
        state["bursted"] = True
        return 503, "{}"

    monkeypatch.setattr(instance, "query_prometheus", fake_query)
    monkeypatch.setattr(smoke_module, "http_get", fake_http_get)
    monkeypatch.setattr(smoke_module.time, "sleep", lambda seconds: None)

    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.step_http_metric_has_data()
    assert excinfo.value.stage == "prometheus"

    detail = excinfo.value.detail
    assert detail["before"] == 1.0
    assert detail["after"] == 2.0
    assert detail["completed_requests"] == 10, (
        "five rounds over two routes make ten completed requests"
    )
    assert detail["after"] - detail["before"] < detail["completed_requests"], (
        "the increase of one is below the completed request count and must be rejected"
    )


def test_the_recovery_command_carries_the_monitoring_profile(smoke_module) -> None:
    """The printed recovery command must stop Prometheus and Grafana too."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    recovery = instance.compose_cmd(
        "down", "--remove-orphans", profiles=(smoke_module.MONITORING_PROFILE,)
    )
    assert "--profile" in recovery
    assert recovery[recovery.index("--profile") + 1] == "monitoring"
    assert "--volumes" not in recovery


def test_the_volume_inventory_never_replaces_the_teardown_result(
    smoke_module, monkeypatch, capsys
) -> None:
    """A failing volume inventory must not escape the teardown.

    The runner NEVER raises on a non-zero exit: a listing that timed out
    comes back as a `CommandResult` with the exit code 124 and a PARTIAL
    stdout. That partial stdout must not be reported as a list of
    preserved volumes - it is incomplete by definition - and it must not
    turn a successful teardown into a failed run.
    """
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.owns_project = True

    def fake_run(argv, **kwargs):
        if "volume" in argv:
            return smoke_module.CommandResult(
                argv,
                124,
                "socopilot-d1-smoke_prometheus\n",
                "[timeout after 30s]",
            )
        return smoke_module.CommandResult(argv, 0, "", "")

    monkeypatch.setattr(smoke_module, "run", fake_run)

    torn_down, remaining = instance.cleanup()
    assert torn_down is True, (
        "a failed volume inventory must not turn a successful teardown into a failure"
    )
    assert remaining == [], "an incomplete listing must not be reported as preserved volumes"

    printed = capsys.readouterr().out
    assert "the volume inventory is unavailable" in printed, (
        "the run has to say that the inventory is unknown"
    )
    assert "preserved named volumes" not in printed, (
        "an unknown inventory must not be presented as a list of volumes"
    )


def test_a_successful_volume_inventory_lists_the_preserved_volumes(
    smoke_module, monkeypatch, capsys
) -> None:
    """The control: a listing that worked IS reported."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.owns_project = True

    def fake_run(argv, **kwargs):
        if "volume" in argv:
            return smoke_module.CommandResult(
                argv,
                0,
                "socopilot-d1-smoke_prometheus\nsocopilot-d1-smoke_grafana\n",
                "",
            )
        return smoke_module.CommandResult(argv, 0, "", "")

    monkeypatch.setattr(smoke_module, "run", fake_run)

    torn_down, remaining = instance.cleanup()
    assert torn_down is True
    assert remaining == ["socopilot-d1-smoke_prometheus", "socopilot-d1-smoke_grafana"]

    printed = capsys.readouterr().out
    assert "preserved named volumes:" in printed
    assert "socopilot-d1-smoke_prometheus" in printed
    assert "the volume inventory is unavailable" not in printed


def test_the_ci_comment_does_not_claim_a_resolved_compose_model() -> None:
    text = CI_WORKFLOW.read_text(encoding="utf-8")
    assert "RAW" in text and "Compose YAML" in text, (
        "the schema step validates the raw Compose YAML, not a resolved model"
    )
    assert "renders the Compose model in-process" not in text


# ---------------------------------------------------------------------------
# Stage D1 fourth pass: the findings of the CodeRabbit re-review of
# 15e041b
# ---------------------------------------------------------------------------


def test_the_cli_cleans_up_after_a_partially_failed_up(smoke_module, monkeypatch) -> None:
    """A failed `up` must still be torn down.

    The real `step_start()` is executed: it is the code that arms the
    teardown, so the test does not set the ownership itself.
    """
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        if "up" in argv:
            return smoke_module.CommandResult(argv, 1, "", "the image build failed")
        return smoke_module.CommandResult(argv, 0, "", "")

    monkeypatch.setattr(smoke_module, "run", fake_run)
    monkeypatch.setattr(smoke_module.shutil, "which", lambda name: "/usr/bin/docker")
    # The preflight needs a Docker daemon and a real environment file; the
    # startup and the teardown are what this test is about.
    monkeypatch.setattr(smoke_module.MonitoringSmokeTest, "step_preflight", lambda self: None)

    exit_code = smoke_module.main([])

    assert exit_code == 1, "a failed `up` must be a failed run"
    assert any("up" in call for call in calls), "the startup must have been attempted"
    assert any("down" in call for call in calls), (
        "a partially failed startup must still be torn down"
    )


def test_the_cli_does_not_tear_down_an_unowned_project(smoke_module, monkeypatch) -> None:
    """The control case: without a startup there is nothing to remove."""
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        return smoke_module.CommandResult(argv, 0, "", "")

    monkeypatch.setattr(smoke_module, "run", fake_run)
    monkeypatch.setattr(smoke_module.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(smoke_module.MonitoringSmokeTest, "step_preflight", lambda self: None)

    def refuse_start(self) -> None:
        raise smoke_module.SmokeFailure("start", "the startup was refused")

    monkeypatch.setattr(smoke_module.MonitoringSmokeTest, "step_start", refuse_start)

    exit_code = smoke_module.main([])

    assert exit_code == 1
    assert not [call for call in calls if "down" in call], (
        "a project this run never created must not be torn down"
    )


def test_the_recovery_command_preserves_paths_with_spaces(
    smoke_module, monkeypatch, capsys
) -> None:
    """The printed recovery command must survive a path with a space.

    The command is parsed back and compared with the arguments of the
    automatic teardown, so the two can never disagree.
    """
    import shlex

    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.owns_project = True
    instance.env_file = Path("/tmp/with space/.env")
    instance.compose_file = Path("/tmp/with space/docker-compose.yml")

    def fake_run(argv, **kwargs):
        if "down" in argv:
            return smoke_module.CommandResult(argv, 1, "", "daemon unreachable")
        return smoke_module.CommandResult(argv, 0, "", "")

    monkeypatch.setattr(smoke_module, "run", fake_run)

    torn_down, _ = instance.cleanup()
    assert torn_down is False, "a failed `down` must be reported as a failure"

    printed = capsys.readouterr().out
    line = [row for row in printed.splitlines() if "remove it with" in row]
    assert line, "the teardown must print a recovery command"
    command = line[0].split("remove it with:", 1)[1].strip()

    parsed = shlex.split(command)
    assert str(instance.env_file) in parsed, "a path with a space must stay one argument"
    assert str(instance.compose_file) in parsed
    assert "--profile" in parsed and "monitoring" in parsed
    assert "--volumes" not in parsed

    expected = instance.compose_cmd(
        "down", "--remove-orphans", profiles=(smoke_module.MONITORING_PROFILE,)
    )
    assert parsed == expected, (
        "the recovery command must carry exactly the arguments of the automatic teardown"
    )


def _stalling_server(*, send_headers: bool):
    """A local socket server that stalls on purpose.

    With `send_headers` the server writes a complete response header and
    then stops in the middle of the body; without it the server never
    answers at all. Either way the client is left waiting.
    """
    import socket
    import threading
    import time

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    held: list[socket.socket] = []

    def stall():
        try:
            connection, _ = listener.accept()
            held.append(connection)
            connection.settimeout(5.0)
            if send_headers:
                connection.recv(4096)
                connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 4096\r\n\r\n")
            # Never finish the answer.
            time.sleep(20)
        except OSError:
            pass

    thread = threading.Thread(target=stall, daemon=True)
    thread.start()

    def stop():
        listener.close()
        for connection in held:
            try:
                connection.close()
            except OSError:
                pass

    return port, stop


def _drip_server(*, interval: float = 0.1):
    """A local socket server that answers ONE BYTE at a time.

    Every single byte arrives well inside any socket timeout, so a
    per-operation timeout is never reached - but the whole answer takes
    far longer than the stage deadline. This is the case a socket timeout
    can not bound and an absolute deadline has to.
    """
    import socket
    import threading
    import time

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    held: list[socket.socket] = []

    response = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"

    def drip():
        try:
            connection, _ = listener.accept()
            held.append(connection)
            connection.recv(4096)
            for index in range(len(response)):
                connection.sendall(response[index : index + 1])
                time.sleep(interval)
        except OSError:
            pass

    thread = threading.Thread(target=drip, daemon=True)
    thread.start()

    def stop():
        listener.close()
        for connection in held:
            try:
                connection.close()
            except OSError:
                pass

    return port, stop


def test_the_http_call_returns_when_the_deadline_expires(smoke_module) -> None:
    """A stalled server must not make the HTTP call hang.

    A managed local socket accepts the connection and never answers, so the
    request stalls while it waits for the response headers. The call has to
    return on its own, bounded by the stage deadline - and NOT after the
    socket timeout of 30 seconds that the caller asked for.
    """
    import time

    port, stop = _stalling_server(send_headers=False)
    try:
        deadline = smoke_module.Deadline(1.0, "api")
        started = time.monotonic()
        status, body = smoke_module.http_get(
            f"http://127.0.0.1:{port}/", timeout=30.0, deadline=deadline
        )
        elapsed = time.monotonic() - started
    finally:
        stop()

    assert status == 0, "a stalled server cannot produce a response"
    assert body
    assert "timed out" in body.lower() or "timeout" in body.lower(), (
        "the failure has to name the timeout, not hide it"
    )
    assert elapsed < 10.0, (
        "the call must return on its own when the deadline expires, not wait for "
        "the socket timeout of 30 seconds"
    )


def test_a_slow_drip_answer_cannot_outlive_the_stage_deadline(smoke_module) -> None:
    """The deadline has to be ABSOLUTE, not a limit per read.

    The server answers one byte at a time. Every single read returns well
    inside the socket timeout, so a per-operation timeout is never
    reached - and yet the answer takes far longer than the stage
    deadline. Only a deadline that is checked before EVERY operation
    bounds the sum of all operations.

    Against the previous implementation this test fails: the header
    parsing was only bounded by the socket timeout of the connection, so
    the call returned after the whole answer had been dripped in.
    """
    import time

    port, stop = _drip_server(interval=0.1)
    try:
        deadline = smoke_module.Deadline(1.0, "api")
        started = time.monotonic()
        status, body = smoke_module.http_get(
            f"http://127.0.0.1:{port}/", timeout=30.0, deadline=deadline
        )
        elapsed = time.monotonic() - started
    finally:
        stop()

    assert status == 0, "an answer that arrives after the deadline is not accepted"
    assert body
    assert elapsed <= 2.0, (
        "the call must return with the deadline and not with the answer: it took "
        f"{elapsed:.2f}s for a 1s deadline"
    )


def test_a_connection_that_is_never_established_respects_the_deadline(smoke_module) -> None:
    """The CONNECTION is part of the deadline.

    The listening socket has a backlog of one and the queue is filled
    before the call, so the connection of the client is never accepted
    and can only end in a timeout. The call has to give up with the
    deadline instead of waiting for the socket timeout of 30 seconds.
    """
    import socket
    import time

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]

    fillers = []
    try:
        # The accept queue of a listener with a backlog of one holds two
        # connections, so two fillers are enough to fill it and make the
        # kernel drop the connection of the client below. A filler that
        # can not connect any more is not a problem: the queue is full
        # then, which is exactly what this test needs.
        for _ in range(2):
            filler = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            filler.settimeout(1.0)
            try:
                filler.connect(("127.0.0.1", port))
            except OSError:
                pass
            fillers.append(filler)
        time.sleep(0.3)

        deadline = smoke_module.Deadline(1.0, "api")
        started = time.monotonic()
        status, body = smoke_module.http_get(
            f"http://127.0.0.1:{port}/", timeout=30.0, deadline=deadline
        )
        elapsed = time.monotonic() - started
    finally:
        for filler in fillers:
            try:
                filler.close()
            except OSError:
                pass
        listener.close()

    assert status == 0, "a connection that was never established has no response"
    assert body
    assert elapsed <= 5.0, f"the connect must respect the stage deadline, it took {elapsed:.2f}s"


def test_a_request_is_refused_when_the_deadline_has_already_expired(smoke_module) -> None:
    """A request that starts after the deadline is never sent."""
    import time

    deadline = smoke_module.Deadline(0.05, "api")
    time.sleep(0.15)

    status, body = smoke_module.http_get("http://127.0.0.1:9/", timeout=30.0, deadline=deadline)

    assert status == 0, "an expired deadline can not produce a response"
    assert "expired" in body.lower(), f"the failure has to name the deadline: {body!r}"


def test_the_http_call_returns_when_the_body_stalls(smoke_module) -> None:
    """A stalled BODY must not outlive the stage deadline either.

    The server sends a complete response header and then stops in the
    middle of the body. The socket timeout is refreshed against the
    deadline before every read, so the call returns with the stage budget
    and not with the caller's own timeout.
    """
    import time

    port, stop = _stalling_server(send_headers=True)
    try:
        deadline = smoke_module.Deadline(1.0, "api")
        started = time.monotonic()
        status, body = smoke_module.http_get(
            f"http://127.0.0.1:{port}/", timeout=30.0, deadline=deadline
        )
        elapsed = time.monotonic() - started
    finally:
        stop()

    assert status == 0, "an unfinished body cannot produce a complete response"
    assert body
    assert elapsed < 10.0, (
        "a stalled body must be interrupted by the stage deadline, not by the "
        "socket timeout of 30 seconds"
    )


# The two patterns the PowerShell helper uses. They are written down ONCE
# here: the behavioural test compiles them as Python patterns, and the
# structural test asserts that the script contains exactly these literals.
# The script and the mirror therefore cannot drift apart.
PS_BRACKETED_PORT = r"^\[(?<host>[0-9a-fA-F\.:]+)\]:(?<port>[0-9]+)$"
PS_PLAIN_PORT = r"^(?<host>[0-9a-fA-F\.:]+):(?<port>[0-9]+)$"


def _as_python_pattern(powershell_pattern: str) -> str:
    """`(?<name>` is the PowerShell spelling of Python's `(?P<name>`."""
    return powershell_pattern.replace("(?<", "(?P<")


def test_the_published_port_selection_ignores_a_warning_line() -> None:
    """A warning line must not replace the published-port mapping.

    The real PowerShell contract harness exercises this against
    `scripts/verify.ps1` with a warning-prefixed `docker compose port`
    response. This Python mirror additionally pins the IPv4 and IPv6
    selection patterns so they cannot drift apart from the script.
    """
    import re

    bracketed = re.compile(_as_python_pattern(PS_BRACKETED_PORT))
    plain = re.compile(_as_python_pattern(PS_PLAIN_PORT))

    def select(output: str) -> tuple[str, int] | None:
        for candidate in output.split("\n"):
            trimmed = candidate.strip()
            if trimmed == "":
                continue
            match = bracketed.match(trimmed) or plain.match(trimmed)
            if match:
                return match.group("host"), int(match.group("port"))
        return None

    assert select("WARNING: retry:42\n127.0.0.1:18000\n") == ("127.0.0.1", 18000)
    assert select("127.0.0.1:18000\n") == ("127.0.0.1", 18000)
    assert select("[::1]:18000\n") == ("::1", 18000), "a bracketed IPv6 host must keep its port"
    assert select("::1:18000\n") == ("::1", 18000)
    assert select("WARNING: retry:42\n") is None
    assert select("") is None
    assert select("\n\n") is None


def test_the_verify_script_uses_the_same_port_patterns() -> None:
    """The script has to use exactly the patterns the mirror pins down."""
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    section = text[text.index("function Get-ComposePublishedPort") :]
    section = section[: section.index("\n}\n")]

    assert PS_BRACKETED_PORT in section, (
        "the script must use the bracketed IPv6 pattern the mirror pins down"
    )
    assert PS_PLAIN_PORT in section, (
        "the script must use the plain host:port pattern the mirror pins down"
    )
    assert "-match" in section, (
        "the published port must be taken from the line that MATCHES the mapping"
    )
    assert 'if ($trimmed -eq "") { continue }' in section, "blank lines must be skipped"
    assert "foreach" in section, "every line has to be inspected, not only the first one"
    assert "break" not in section, (
        "the helper must not stop at the first line it sees: a warning printed on "
        "stdout would replace the mapping"
    )


def test_the_prometheus_job_is_found_whatever_the_field_order_is(smoke_module, tmp_path) -> None:
    """The fields of a job are collected BEFORE the job is evaluated.

    `targets:` before `metrics_path:` used to reject a perfectly valid
    scrape job: the parser gave up on the job as soon as it had seen the
    target. The order of the keys in the YAML must not decide whether the
    job qualifies.
    """
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.repo_root = tmp_path
    config = tmp_path / "infra" / "prometheus"
    config.mkdir(parents=True)
    (config / "prometheus.yml").write_text(
        "scrape_configs:\n"
        "  - job_name: api-job\n"
        "    static_configs:\n"
        '      - targets: ["api:8000"]\n'
        "    metrics_path: /metrics\n",
        encoding="utf-8",
    )
    assert instance.prometheus_api_job() == "api-job"


def test_the_prometheus_job_is_found_in_a_later_static_config(smoke_module, tmp_path) -> None:
    """Every target of a job counts, not only the first one."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.repo_root = tmp_path
    config = tmp_path / "infra" / "prometheus"
    config.mkdir(parents=True)
    (config / "prometheus.yml").write_text(
        "scrape_configs:\n"
        "  - job_name: api-job\n"
        "    metrics_path: /metrics\n"
        "    static_configs:\n"
        '      - targets: ["other:9000"]\n'
        '      - targets: ["api:8000"]\n',
        encoding="utf-8",
    )
    assert instance.prometheus_api_job() == "api-job"


def test_the_prometheus_configuration_may_not_scrape_the_api_twice(smoke_module, tmp_path) -> None:
    """Two jobs that scrape the API would make the counter ambiguous."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.repo_root = tmp_path
    config = tmp_path / "infra" / "prometheus"
    config.mkdir(parents=True)
    (config / "prometheus.yml").write_text(
        "scrape_configs:\n"
        "  - job_name: api-job\n"
        "    metrics_path: /metrics\n"
        "    static_configs:\n"
        '      - targets: ["api:8000"]\n'
        "  - job_name: api-job-again\n"
        "    metrics_path: /metrics\n"
        "    static_configs:\n"
        '      - targets: ["api:8000"]\n',
        encoding="utf-8",
    )
    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.prometheus_api_job()
    assert excinfo.value.stage == "prometheus"
    assert "several jobs" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Stage D1 fifth pass: the credential diagnostics have to fail CLOSED
# ---------------------------------------------------------------------------

# The sentinel is not a real credential: it only has to be recognisable in
# an output. A test that used a real credential would put that credential
# into the CI log the moment the assertion failed.
#
# It contains SPACES on purpose. A redaction that stops at the first
# whitespace would mask `PR25` and leave the rest of the secret - which
# is the failure this sentinel is built to catch.
SENTINEL = "PR25 SENTINEL PASSWORD NEVER PRINT"


def _cli_repository(tmp_path):
    """A repository root with the environment files the preflight needs."""
    repo = tmp_path / "repo"
    (repo / "docker").mkdir(parents=True, exist_ok=True)
    (repo / ".env").write_text("SECRET_KEY=not-a-real-secret\n", encoding="utf-8")
    (repo / "docker" / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (repo / "docker" / "grafana.env").write_text(
        "GF_SECURITY_ADMIN_USER=admin\nGF_SECURITY_ADMIN_PASSWORD=not-a-real-secret\n",
        encoding="utf-8",
    )
    return repo


def _stub_run(smoke_module, *, config=None, logs="", error=None):
    """A `run` that answers the commands of the preflight.

    `config` is the CommandResult of `docker compose config`, `logs` is
    the output of `docker compose logs` and `error` is an exception that
    every command raises instead of answering.
    """

    def fake_run(argv, **kwargs):
        if error is not None:
            raise error
        if "version" in argv:
            return smoke_module.CommandResult(argv, 0, "2.29.0", "")
        if "config" in argv:
            if config is None:
                return smoke_module.CommandResult(argv, 0, "{}", "")
            return config
        if "logs" in argv:
            return smoke_module.CommandResult(argv, 0, logs, "")
        return smoke_module.CommandResult(argv, 0, "", "")

    return fake_run


def _run_cli(smoke_module, tmp_path, monkeypatch, **stub):
    """Drive the real `main()` against a stubbed Docker."""
    repo = _cli_repository(tmp_path)
    monkeypatch.setattr(smoke_module, "run", _stub_run(smoke_module, **stub))
    monkeypatch.setattr(smoke_module.shutil, "which", lambda name: "/usr/bin/docker")
    return smoke_module.main(
        [
            "--repo-root",
            str(repo),
            "--compose-file",
            str(repo / "docker" / "docker-compose.yml"),
            "--env-file",
            str(repo / ".env"),
        ]
    )


def test_a_compose_failure_never_prints_a_credential(
    smoke_module, tmp_path, monkeypatch, capsys
) -> None:
    """The preflight fails BEFORE any credential is known.

    The credentials are read from the resolved Compose model, so a failure
    of the preflight happens while the registry of secrets is still empty.
    The output of the failed command can therefore not be printed raw: it
    can carry the content of an environment file.
    """
    failure = smoke_module.CommandResult(
        ["docker", "compose", "config"],
        1,
        "",
        f"error while loading the environment file:\nGF_SECURITY_ADMIN_PASSWORD={SENTINEL}\n",
    )

    exit_code = _run_cli(smoke_module, tmp_path, monkeypatch, config=failure)
    captured = capsys.readouterr()
    output = captured.out + captured.err

    assert exit_code == 1
    assert SENTINEL not in output, "the credential must never reach the output"
    assert "REDACTED" in output, "the value has to be masked, not silently dropped"
    assert "FAILED at stage 'preflight'" in output, (
        "the failure has to name the stage it happened in"
    )
    assert "command_category: config" in output, "the failure has to name the command category"
    assert "exit_code: 1" in output, "the failure has to name the exit code"


def test_a_compose_stdout_never_prints_a_credential(
    smoke_module, tmp_path, monkeypatch, capsys
) -> None:
    """The same holds for the stdout of a Compose command.

    The rendered model carries the credentials, and a model that does not
    parse is reported with its raw output.
    """
    failure = smoke_module.CommandResult(
        ["docker", "compose", "config"],
        0,
        f"GF_SECURITY_ADMIN_PASSWORD={SENTINEL}\n",
        "",
    )

    exit_code = _run_cli(smoke_module, tmp_path, monkeypatch, config=failure)
    captured = capsys.readouterr()
    output = captured.out + captured.err

    assert exit_code == 1
    assert SENTINEL not in output, "the credential must never reach the output"
    assert "REDACTED" in output
    assert "did not return a JSON model" in output


def test_an_unexpected_exception_never_prints_a_credential(
    smoke_module, tmp_path, monkeypatch, capsys
) -> None:
    """An unexpected exception is reported with the same policy."""
    error = RuntimeError(f"the compose plugin failed: GF_SECURITY_ADMIN_PASSWORD={SENTINEL}")

    exit_code = _run_cli(smoke_module, tmp_path, monkeypatch, error=error)
    captured = capsys.readouterr()
    output = captured.out + captured.err

    assert exit_code == 1
    assert SENTINEL not in output, "the credential must never reach the output"
    assert "REDACTED" in output
    assert "FAILED with an unexpected RuntimeError" in output


def test_a_malformed_grafana_env_file_never_prints_a_credential(
    smoke_module, tmp_path, monkeypatch, capsys
) -> None:
    """A malformed Grafana environment file fails the preflight.

    The environment of the grafana service is not a mapping, so the
    credentials are never read and never registered - and the diagnostics
    of the failure still have to be free of credentials.
    """
    import json

    model = {
        "services": {
            "grafana": {"environment": f"GF_SECURITY_ADMIN_PASSWORD={SENTINEL}"},
        }
    }
    config = smoke_module.CommandResult(["docker", "compose", "config"], 0, json.dumps(model), "")
    logs = f"grafana: GF_SECURITY_ADMIN_PASSWORD={SENTINEL}\n"

    exit_code = _run_cli(smoke_module, tmp_path, monkeypatch, config=config, logs=logs)
    captured = capsys.readouterr()
    output = captured.out + captured.err

    assert exit_code == 1
    assert SENTINEL not in output, "the credential must never reach the output"
    assert "REDACTED" in output
    assert "the resolved Grafana service has no environment" in output


def test_the_diagnostics_of_a_credential_bearing_model_never_print_the_credential(
    smoke_module, tmp_path, monkeypatch, capsys
) -> None:
    """A model that DOES carry the credentials is still never printed.

    The credentials are registered here, so the literal value is removed
    as well - and the key based redaction covers the rest.
    """
    import json

    model = {
        "services": {
            "grafana": {
                "environment": {
                    "GF_SECURITY_ADMIN_USER": "admin",
                    "GF_SECURITY_ADMIN_PASSWORD": SENTINEL,
                }
            }
        }
    }
    config = smoke_module.CommandResult(["docker", "compose", "config"], 0, json.dumps(model), "")
    logs = f"grafana: GF_SECURITY_ADMIN_PASSWORD={SENTINEL}\n"

    exit_code = _run_cli(smoke_module, tmp_path, monkeypatch, config=config, logs=logs)
    captured = capsys.readouterr()
    output = captured.out + captured.err

    assert exit_code == 1
    assert SENTINEL not in output, "the credential must never reach the output"
    assert "REDACTED" in output
    assert "the Compose file does not define the service" in output, (
        "the run has to fail on the incomplete topology, not on the credentials"
    )


def test_an_ordinary_error_still_reports_the_stage_the_command_and_the_exit_code(
    smoke_module, tmp_path, monkeypatch, capsys
) -> None:
    """The redaction must not swallow an ordinary diagnostic."""
    failure = smoke_module.CommandResult(
        ["docker", "compose", "config"],
        1,
        "",
        "the compose file could not be parsed",
    )

    exit_code = _run_cli(smoke_module, tmp_path, monkeypatch, config=failure)
    captured = capsys.readouterr()
    output = captured.out + captured.err

    assert exit_code == 1
    assert "FAILED at stage 'preflight'" in output
    assert "command_category: config" in output
    assert "exit_code: 1" in output
    assert "the compose file could not be parsed" not in output, (
        "the raw output of a Compose command is suppressed: it resolves "
        "the environment files before it does anything else"
    )
    assert "suppressed" in output, (
        "the failure has to say that the raw output was suppressed and why"
    )


def test_a_failing_run_never_modifies_the_environment_files(
    smoke_module, tmp_path, monkeypatch, capsys
) -> None:
    """The environment files of the user are read, never written."""
    repo = _cli_repository(tmp_path)
    env_file = repo / ".env"
    grafana_env = repo / "docker" / "grafana.env"
    before = (env_file.read_bytes(), grafana_env.read_bytes())

    failure = smoke_module.CommandResult(
        ["docker", "compose", "config"],
        1,
        "",
        f"GF_SECURITY_ADMIN_PASSWORD={SENTINEL}\n",
    )
    monkeypatch.setattr(smoke_module, "run", _stub_run(smoke_module, config=failure))
    monkeypatch.setattr(smoke_module.shutil, "which", lambda name: "/usr/bin/docker")

    exit_code = smoke_module.main(
        [
            "--repo-root",
            str(repo),
            "--compose-file",
            str(repo / "docker" / "docker-compose.yml"),
            "--env-file",
            str(env_file),
        ]
    )
    capsys.readouterr()

    assert exit_code == 1
    assert (env_file.read_bytes(), grafana_env.read_bytes()) == before, (
        "the smoke test must never write to the environment files of the user"
    )


# ---------------------------------------------------------------------------
# scripts/tests/verify_contract.tests.ps1: the executable contract of
# scripts/verify.ps1
# ---------------------------------------------------------------------------


def test_the_powershell_contract_harness_exists() -> None:
    """The contract tests are part of the repository, not a local scratch file."""
    assert VERIFY_CONTRACT_TESTS.exists(), (
        "the executable contract tests of verify.ps1 have to be part of the repository"
    )
    text = VERIFY_CONTRACT_TESTS.read_text(encoding="utf-8")
    assert "Invoke-SocPilotVerification" not in text, (
        "the harness must run the REAL script, not a copy of its logic"
    )
    assert "scripts/verify.ps1" in text or "verify.ps1" in text, (
        "the harness has to point at the script under test"
    )
    assert "ExitCode" in text, (
        "the harness has to assert the real exit code of the script under test"
    )
    assert "Start-Process" in text and "RedirectStandardOutput" in text, (
        "the harness has to run the script in a child process and read its exit code and its output"
    )


def test_the_contract_harness_covers_the_core_and_the_full_contract() -> None:
    """Every required scenario of the verification contract is covered."""
    text = VERIFY_CONTRACT_TESTS.read_text(encoding="utf-8")
    scenarios = {
        # The core contract is unchanged.
        "core mode: healthy datastores without a worker is a core-only pass",
        "core mode: an unhealthy database fails",
        "core mode: an unhealthy Redis fails",
        "core mode: a partial worker fleet does not fail the core verification",
        "core mode: the published API port is selected from warning-prefixed Compose output",
        # The full contract needs EVERY queue consumer.
        "full mode: healthy datastores and responsive workers pass",
        "full mode: missing workers fail",
        "full mode: no worker answers the ping",
        "full mode: only worker-ingest answers the ping",
        "full mode: only worker-processing answers the ping",
        "full mode: only worker-enrichment answers the ping",
        "full mode: worker-ingest is missing from the ping reply",
        "full mode: worker-processing is missing from the ping reply",
        "full mode: worker-enrichment is missing from the ping reply",
        "full mode: worker-ingest answers the ping with an error",
        "full mode: worker-processing answers the ping with an error",
        "full mode: worker-enrichment answers the ping with an error",
        "full mode: the ping answers with malformed JSON",
        "full mode: the ping answers with an empty output",
        "full mode: an unhealthy database fails",
        "full mode: an unhealthy Redis fails",
    }
    missing = sorted(name for name in scenarios if name not in text)
    assert not missing, f"the contract harness does not cover: {missing}"


def test_the_ci_workflow_runs_the_powershell_contract_tests() -> None:
    """The contract tests have to run in CI, in a real PowerShell runtime."""
    text = CI_WORKFLOW.read_text(encoding="utf-8")
    assert "powershell-contract:" in text, (
        "the workflow needs a job that runs the PowerShell contract tests"
    )
    assert "scripts/tests/verify_contract.tests.ps1" in text, (
        "the job has to run the contract harness"
    )
    assert "pwsh -NoProfile -File" in text, (
        "the job has to run the harness with the PowerShell runtime of the runner"
    )
    # The job must not need a Docker daemon: it drives a stub.
    job = text[text.index("powershell-contract:") :]
    for forbidden in ("docker compose", "docker run", "docker build"):
        assert forbidden not in job, (
            f"the contract job must not run '{forbidden}': it drives a stub of `docker`"
        )


def test_the_verify_script_separates_the_core_and_the_full_contract() -> None:
    """A missing worker is a warning in core mode and a failure otherwise."""
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert "Invoke-SocPilotVerification" in text, (
        "the checks have to live in a function, so a harness can call them"
    )
    assert "$Core -and $runningWorkers.Count -eq 0" in text, (
        "the HTTP 503 of a core-only stack may only be accepted in core mode"
    )
    assert (
        "no Celery worker container is running - the full stack requires the workers profile"
        in text
    ), "a missing worker has to fail the full verification"
    assert "Core checks passed" in text, (
        "the core-only summary has to say that the core checks passed"
    )
    assert "The application is NOT fully ready" in text, (
        "the core-only summary has to say that the application is not ready"
    )


# ---------------------------------------------------------------------------
# The syntax of the PowerShell files
# ---------------------------------------------------------------------------


def _powershell_syntax_errors(path: Path) -> list[str] | None:
    """Parses a PowerShell file with the real PowerShell grammar.

    Returns None when no grammar is installed, so the caller can SKIP
    instead of pretending that the file was checked.
    """
    try:
        import tree_sitter
        import tree_sitter_powershell
    except ImportError:
        return None

    try:
        language = tree_sitter.Language(tree_sitter_powershell.language())
        try:
            parser = tree_sitter.Parser(language)
        except TypeError:  # tree-sitter < 0.23
            parser = tree_sitter.Parser()
            parser.set_language(language)
    except (AttributeError, TypeError, ValueError):  # pragma: no cover
        # The installed build does not expose a usable grammar.
        return None

    source = path.read_bytes()
    tree = parser.parse(source)
    errors: list[str] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type == "ERROR" or node.is_missing:
            excerpt = source[node.start_byte : node.end_byte][:120]
            errors.append(f"line {node.start_point.row + 1}: {excerpt!r}")
        stack.extend(node.children)
    return sorted(errors)


@pytest.mark.parametrize(
    "script", ["scripts/verify.ps1", "scripts/tests/verify_contract.tests.ps1"]
)
def test_the_powershell_files_parse(script: str) -> None:
    """The PowerShell files must be syntactically valid.

    A delimiter check is not enough: a backtick inside a double-quoted
    string escapes the closing quote and silently turns the rest of the
    file into a string. The real PowerShell grammar catches that.
    """
    errors = _powershell_syntax_errors(REPO_ROOT / script)
    if errors is None:
        pytest.skip("no PowerShell grammar is installed in this environment")
    assert not errors, f"{script} does not parse:\n" + "\n".join(errors)


def test_the_contract_harness_fails_closed_on_a_skipped_scenario() -> None:
    """A skipped scenario is an unverified control, not a pass.

    The harness has to fail when a scenario did not run, otherwise a
    green job would only mean that the harness found no reason to run.
    """
    text = VERIFY_CONTRACT_TESTS.read_text(encoding="utf-8")
    assert "if ($script:Skipped -gt 0) {" in text, (
        "the harness has to fail when a scenario was skipped"
    )
    assert "the contract was not verified" in text, (
        "the harness has to say that the contract was not verified"
    )


# ---------------------------------------------------------------------------
# Stage D1 sixth pass: a malformed credential must not survive the redaction
# ---------------------------------------------------------------------------
#
# The sentinel of this section contains SPACES. A redaction that stops at
# the first whitespace masks the first word of the secret and leaves the
# rest of it in the output, so the sentinel is built to catch exactly that.


MALFORMED_ASSIGNMENTS = {
    "an unterminated double-quoted assignment": 'GF_SECURITY_ADMIN_PASSWORD="{SENTINEL}',
    "an unterminated single-quoted assignment": "GF_SECURITY_ADMIN_PASSWORD='{SENTINEL}",
    "a well-formed quoted assignment": 'GF_SECURITY_ADMIN_PASSWORD="{SENTINEL}"',
    "an unquoted assignment": "GF_SECURITY_ADMIN_PASSWORD={SENTINEL}",
    "an unterminated assignment of the application key": "SECRET_KEY={SENTINEL}",
    "an unterminated assignment in a rendered Compose model": (
        '"GF_SECURITY_ADMIN_PASSWORD": "{SENTINEL}'
    ),
}


@pytest.mark.parametrize("shape", sorted(MALFORMED_ASSIGNMENTS))
def test_a_malformed_credential_is_masked_by_its_key(smoke_module, shape: str) -> None:
    """The whole value of a malformed assignment has to be masked.

    A value that cannot be delimited - an unterminated quote, or an
    unquoted value with spaces - is masked to the end of its line.
    """
    text = MALFORMED_ASSIGNMENTS[shape].format(SENTINEL=SENTINEL)
    masked = smoke_module.redact_sensitive_assignments(text)

    assert SENTINEL not in masked, f"the {shape} leaked the credential: {masked!r}"
    assert "REDACTED" in masked, f"the {shape} has to be masked, not silently dropped: {masked!r}"


def test_the_malformed_credential_reaches_no_output_at_all(smoke_module) -> None:
    """Every shape of the same secret is masked, not only the first one."""
    text = "\n".join(shape.format(SENTINEL=SENTINEL) for shape in MALFORMED_ASSIGNMENTS.values())
    masked = smoke_module.redact_sensitive_assignments(text)

    assert SENTINEL not in masked
    assert masked.count("REDACTED") == len(MALFORMED_ASSIGNMENTS)


def test_a_compose_stderr_with_a_malformed_credential_never_prints_it(
    smoke_module, tmp_path, monkeypatch, capsys
) -> None:
    """The real `main()` path: the stderr of the preflight.

    The Compose preflight resolves the environment files BEFORE any
    credential is known, so there is nothing to redact BY VALUE. The raw
    output of the command is suppressed, and the failure reports the
    stage, the category of the command and the exit code.
    """
    failure = smoke_module.CommandResult(
        ["docker", "compose", "config"],
        1,
        "",
        f'error while loading the environment file:\nGF_SECURITY_ADMIN_PASSWORD="{SENTINEL}\n',
    )

    exit_code = _run_cli(smoke_module, tmp_path, monkeypatch, config=failure)
    captured = capsys.readouterr()
    output = captured.out + captured.err

    assert exit_code == 1
    assert SENTINEL not in output, "the credential must never reach the output"
    assert "FAILED at stage 'preflight'" in output
    assert "command_category: config" in output
    assert "exit_code: 1" in output
    assert "suppressed" in output, (
        "the failure has to say that the raw output was suppressed and why"
    )


def test_a_compose_stdout_with_a_malformed_credential_never_prints_it(
    smoke_module, tmp_path, monkeypatch, capsys
) -> None:
    """The same for the stdout of the preflight."""
    failure = smoke_module.CommandResult(
        ["docker", "compose", "config"],
        0,
        f'GF_SECURITY_ADMIN_PASSWORD="{SENTINEL}\n',
        "",
    )

    exit_code = _run_cli(smoke_module, tmp_path, monkeypatch, config=failure)
    captured = capsys.readouterr()
    output = captured.out + captured.err

    assert exit_code == 1
    assert SENTINEL not in output, "the credential must never reach the output"
    assert "did not return a JSON model" in output
    assert "suppressed" in output


def test_an_exception_with_a_malformed_credential_never_prints_it(
    smoke_module, tmp_path, monkeypatch, capsys
) -> None:
    """An unexpected exception uses the same policy."""
    error = RuntimeError(f"the compose plugin failed: SECRET_KEY={SENTINEL}")

    exit_code = _run_cli(smoke_module, tmp_path, monkeypatch, error=error)
    captured = capsys.readouterr()
    output = captured.out + captured.err

    assert exit_code == 1
    assert SENTINEL not in output, "the credential must never reach the output"
    assert "FAILED with an unexpected RuntimeError" in output
    assert "REDACTED" in output


def test_the_diagnostics_of_a_malformed_credential_never_print_it(
    smoke_module, tmp_path, monkeypatch, capsys
) -> None:
    """The resolved-model diagnostics and the container logs use it too."""
    import json

    model = {
        "services": {
            "grafana": {"environment": f"GF_SECURITY_ADMIN_PASSWORD={SENTINEL}"},
        }
    }
    config = smoke_module.CommandResult(["docker", "compose", "config"], 0, json.dumps(model), "")
    logs = f'grafana: GF_SECURITY_ADMIN_PASSWORD="{SENTINEL}\n'

    exit_code = _run_cli(smoke_module, tmp_path, monkeypatch, config=config, logs=logs)
    captured = capsys.readouterr()
    output = captured.out + captured.err

    assert exit_code == 1
    assert SENTINEL not in output, "the credential must never reach the output"
    assert "the resolved Grafana service has no environment" in output


def test_the_stderr_of_a_compose_command_is_never_printed(
    smoke_module, tmp_path, monkeypatch, capsys
) -> None:
    """Compose reports an unreadable environment file on its STDERR.

    The container logs are on the STDOUT of `compose logs`, and the
    STDERR of a Compose command is what Compose itself says - which
    includes the content of an environment file it could not read.
    """
    import json

    model = {
        "services": {
            "grafana": {
                "environment": {
                    "GF_SECURITY_ADMIN_USER": "admin",
                    "GF_SECURITY_ADMIN_PASSWORD": SENTINEL,
                }
            }
        }
    }
    config = smoke_module.CommandResult(["docker", "compose", "config"], 0, json.dumps(model), "")
    logs = f'error while loading the environment file: GF_SECURITY_ADMIN_PASSWORD="{SENTINEL}\n'

    exit_code = _run_cli(smoke_module, tmp_path, monkeypatch, config=config, logs=logs)
    captured = capsys.readouterr()
    output = captured.out + captured.err

    assert exit_code == 1
    assert SENTINEL not in output, (
        "the stderr of a Compose command must never be printed: it is where "
        "Compose echoes an environment file it could not read"
    )


def test_the_full_verification_requires_every_queue_consumer() -> None:
    """A reply from ONE worker must not satisfy the whole fleet.

    The API's own health check pings the broker and only asks WHETHER a
    worker answered, so the deployment check has to be the stricter one:
    it looks at the NODES that answered and at WHAT they answered.
    """
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")

    assert "ConvertFrom-CeleryPingJson" in text, (
        "the verification has to parse the JSON answer of `celery inspect`"
    )
    for worker in ("worker-ingest", "worker-processing", "worker-enrichment"):
        assert f'Node = "celery@{worker}"' in text, (
            f"celery@{worker} has to be a required queue consumer"
        )
    assert "the full stack requires every queue consumer" in text, (
        "a missing queue consumer has to fail the full verification"
    )
    assert "did not answer the Celery ping" in text, (
        "an unresponsive queue consumer has to fail the full verification"
    )


def test_the_verification_parses_the_json_answer_of_the_celery_cli() -> None:
    """The Celery CLI is asked for JSON, and its JSON is what is parsed.

    The human-readable output of `celery inspect ping` is TERMINAL
    output: a header with the status of the node, the reply on a line of
    its own and a summary of the nodes that are online. Celery never
    prints "replied with pong", so a parser that looks for that phrase
    reports a HEALTHY fleet as unresponsive. The JSON is the contract of
    the command, so the JSON is what the verification asks for and what
    it parses.
    """
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")

    assert '"--json"' in text, "the inspect command has to request the JSON output"
    assert "inspect" in text and "ping" in text, "the verification has to ping the workers"
    assert "replied with pong" not in text, (
        "the obsolete parser assumption has to be gone: Celery never prints that line"
    )
    assert "Get-CeleryNodeIdentities" not in text, (
        "the parser of the human-readable output has to be gone"
    )
    assert "ConvertFrom-Json" in text, "the answer has to be parsed as JSON"
    assert "ok: pong" in text, "a worker has to answer with `ok: pong`, and nothing else"
    assert "did not answer with a JSON object of node replies" in text, (
        "an empty, a broken and a wrongly shaped answer are all failures"
    )


def test_the_contract_stub_answers_with_the_json_that_celery_really_writes() -> None:
    """The stub has to speak the language of the real CLI.

    A stub that answers with a line that Celery never prints conceals
    a defect instead of testing it.
    """
    text = VERIFY_CONTRACT_TESTS.read_text(encoding="utf-8")

    assert '"celery@%s": {"ok": "pong"}' in text, (
        "the stub has to answer with the JSON of `celery inspect --json ping`"
    )
    assert "replied with pong" not in text, (
        "the stub must not answer with a line that Celery never prints"
    )
    assert "the inspect command has to request the JSON output" in text, (
        "the stub has to refuse a ping that does not ask for JSON"
    )


def test_the_core_verification_still_accepts_a_partial_fleet() -> None:
    """The core contract is unchanged: the workers profile is optional."""
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert "$Core) {" in text, "the core mode has to stay a separate branch"
    assert "no Celery worker container is running (expected in core-only mode)" in text, (
        "the core mode has to keep tolerating a missing worker"
    )


def test_the_treatment_of_celery_beat_is_documented() -> None:
    """`celery-beat` is a scheduler, and that has to be said explicitly."""
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert "celery-beat" in text, (
        "the treatment of the beat container has to be stated in the script"
    )
    assert "it is not part of the readiness contract" in text, (
        "the script has to say that the beat container is not a readiness requirement"
    )
    # The beat container is reported, but it never fails the verification.
    assert 'Write-Fail "celery-beat' not in text, (
        "the beat container must not fail the verification"
    )


def _contract_scenarios() -> list[dict[str, str]]:
    """The scenarios of the contract harness, as data.

    The harness is a PowerShell script, so the scenarios are read out of
    it: the block between `$Scenarios = @(` and the closing `)`.
    """
    text = VERIFY_CONTRACT_TESTS.read_text(encoding="utf-8")
    start = text.index("$Scenarios = @(")
    end = text.index("\n)\n", start)
    block = text[start:end]

    scenarios: list[dict[str, str]] = []
    for chunk in block.split("@{")[1:]:
        scenario: dict[str, str] = {}
        for key in (
            "Name",
            "Db",
            "Redis",
            "Workers",
            "Ping",
            "PingError",
            "PingMode",
            "Beat",
            "Api",
            "PortWarning",
        ):
            match = re.search(rf"^\s*{key} = \"(?P<value>[^\"]*)\"", chunk, re.MULTILINE)
            if match is not None:
                scenario[key] = match.group("value")
        # `Core` is a switch, so its value is $true or $false.
        core = re.search(r"^\s*Core = \$(?P<value>true|false)", chunk, re.MULTILINE)
        if core is not None:
            scenario["Core"] = core.group("value")
        scenarios.append(scenario)
    return scenarios


def test_every_contract_scenario_is_configured_the_way_its_name_says() -> None:
    """A scenario has to break the thing its name says it breaks.

    The scenario table is data, and data can contradict its own names:
    a scenario named "an unhealthy database fails" that leaves the
    database healthy asserts nothing at all - it fails to fail. The
    names are the specification of the scenario, so they are checked
    against the flags.
    """
    scenarios = _contract_scenarios()
    assert len(scenarios) == 21, (
        f"the contract harness has to keep its twenty-one scenarios, found {len(scenarios)}"
    )

    for scenario in scenarios:
        name = scenario.get("Name", "")
        if "warning-prefixed Compose output" in name:
            assert scenario.get("PortWarning") == "WARNING: retry:42", (
                f"'{name}' does not emit the warning line before the port mapping: "
                f"{scenario.get('PortWarning')!r}"
            )
        if "an unhealthy database" in name:
            assert scenario.get("Db") == "fail", (
                f"'{name}' does not fail the database: {scenario.get('Db')!r}"
            )
        if "an unhealthy Redis" in name:
            assert scenario.get("Redis") == "fail", (
                f"'{name}' does not fail Redis: {scenario.get('Redis')!r}"
            )
        if "healthy datastores" in name:
            assert scenario.get("Db") == "ok" and scenario.get("Redis") == "ok", (
                f"'{name}' claims healthy datastores: {scenario}"
            )
        if name.startswith("core mode:"):
            assert scenario.get("Core") == "true", f"'{name}' is not a core scenario"
        if name.startswith("full mode:"):
            assert scenario.get("Core") == "false", f"'{name}' is not a full scenario"


def test_the_contract_scenarios_cover_the_whole_worker_matrix() -> None:
    """Every combination of the fleet is a scenario of its own."""
    scenarios = _contract_scenarios()
    workers = ("worker-ingest", "worker-processing", "worker-enrichment")

    def find(fragment: str) -> dict[str, str]:
        for scenario in scenarios:
            if fragment in scenario.get("Name", ""):
                return scenario
        raise AssertionError(f"no scenario covers: {fragment}")

    for worker in workers:
        # Only this worker answers: the other two are missing.
        only = find(f"only {worker} answers the ping")
        assert set(only["Workers"].split(",")) == set(workers), (
            f"'{only['Name']}' has to run the whole fleet, so that the "
            f"missing answers are the reason it fails"
        )
        assert set(only["Ping"].split(",")) == {worker}
        assert only.get("PingError", "none") == "none"

        # This worker is missing from an answer of the other two.
        missing = find(f"{worker} is missing from the ping reply")
        assert set(missing["Workers"].split(",")) == set(workers)
        assert worker not in missing["Ping"].split(","), (
            f"'{missing['Name']}' answers for {worker}, so it tests nothing"
        )
        assert set(missing["Ping"].split(",")) == set(workers) - {worker}

        # This worker answers with an error instead of "ok: pong".
        error = find(f"{worker} answers the ping with an error")
        assert set(error["Workers"].split(",")) == set(workers)
        assert error.get("PingError") == worker, (
            f"'{error['Name']}' has to make {worker} answer with an error"
        )
        assert worker not in error["Ping"].split(","), (
            f"'{error['Name']}' also answers with 'pong' for {worker}, so it tests nothing"
        )


def test_the_contract_scenarios_cover_the_unusable_answers() -> None:
    """A broken answer and an empty answer are failures of their own."""
    scenarios = _contract_scenarios()
    names = [scenario.get("Name", "") for scenario in scenarios]

    for fragment in (
        "the ping answers with malformed JSON",
        "the ping answers with an empty output",
        "no worker answers the ping",
    ):
        assert any(fragment in name for name in names), f"no scenario covers: {fragment}"

    modes = {scenario.get("Name", ""): scenario.get("PingMode") for scenario in scenarios}
    assert modes["full mode: the ping answers with malformed JSON"] == "malformed"
    assert modes["full mode: the ping answers with an empty output"] == "empty"
    assert modes["full mode: no worker answers the ping"] == "no-reply"


def test_the_contract_harness_publishes_a_failure_as_a_check_annotation() -> None:
    """A CI failure has to be readable without the job log."""
    text = VERIFY_CONTRACT_TESTS.read_text(encoding="utf-8")
    assert "::error title=" in text, (
        "a failed scenario has to be published as a check annotation: the "
        "job log is not reachable from every client"
    )


# ---------------------------------------------------------------------------
# Stage D1 seventh pass: the container inventory must not outlive its stage
# ---------------------------------------------------------------------------
#
# `docker ps` is bounded by the time that was left when it started, so it can
# still answer inside the last moments of the stage. An answer that arrives
# after the deadline is a timeout, not a topology: the smoke test must not
# report a successful container inventory that it received too late.


# The container inventory of a healthy monitoring-only startup: the three
# requested services plus the two datastores they depend on. It is a VALID
# inventory - it is neither empty nor does it contain a forbidden service -
# so only the freshness of the answer can reject it.
VALID_INVENTORY = "api\ngrafana\npostgres\nprometheus\nredis\n"


def test_a_container_inventory_that_arrives_after_the_deadline_is_a_timeout(
    smoke_module, monkeypatch
) -> None:
    """A late `docker ps` must not be reported as a successful topology."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    deadline = smoke_module.Deadline(30.0, "start")

    def fake_run(argv, **kwargs):
        # The command consumed the whole remaining budget of the stage and
        # still answered successfully.
        deadline.started -= deadline.seconds + 1.0
        return smoke_module.CommandResult(argv, 0, VALID_INVENTORY, "")

    monkeypatch.setattr(smoke_module, "run", fake_run)

    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.step_container_inventory(deadline)

    assert excinfo.value.stage == "start", (
        "the failure has to name the stage whose deadline was missed"
    )
    assert "deadline" in str(excinfo.value), (
        f"the failure has to say that the deadline was missed: {excinfo.value}"
    )
    assert not [message for message in instance.evidence if "containers created" in message], (
        f"a late inventory must not be recorded as a success: {instance.evidence!r}"
    )


def test_a_container_inventory_inside_the_deadline_is_accepted(
    smoke_module, monkeypatch
) -> None:
    """The control case: the very same inventory is accepted while the stage lasts."""
    instance = _smoke_instance(smoke_module, {"services": {}})
    deadline = smoke_module.Deadline(30.0, "start")

    def fake_run(argv, **kwargs):
        return smoke_module.CommandResult(argv, 0, VALID_INVENTORY, "")

    monkeypatch.setattr(smoke_module, "run", fake_run)

    instance.step_container_inventory(deadline)

    recorded = list(instance.evidence)
    assert len(recorded) == 1, (
        f"the inventory must be recorded exactly once, got {recorded!r}"
    )
    message = recorded[0]
    assert message.startswith("containers created: "), message
    for service in ("api", "grafana", "postgres", "prometheus", "redis"):
        assert f"'{service}'" in message, (
            f"the evidence has to name the service '{service}': {message!r}"
        )


def test_smoke_run_invalid_utf8_stdout(smoke_module) -> None:
    result = smoke_module.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.stdout.buffer.write(b'\\xff')",
        ]
    )

    assert result.returncode == 0
    assert result.stdout == "\ufffd"


def test_smoke_run_invalid_utf8_stderr(smoke_module) -> None:
    result = smoke_module.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.stderr.buffer.write(b'\\xff')",
        ]
    )

    assert result.returncode == 0
    assert result.stderr == "\ufffd"


def test_smoke_run_python_timeout(smoke_module, monkeypatch) -> None:
    timeout = 0.25

    def fake_subprocess_run(argv, **kwargs):
        assert kwargs["timeout"] == timeout
        raise subprocess.TimeoutExpired(
            argv, timeout, output=b"partial out \xff", stderr=b"partial err \xff"
        )

    monkeypatch.setattr(smoke_module.subprocess, "run", fake_subprocess_run)

    result = smoke_module.run([sys.executable, "-c", "wait"], timeout=timeout)

    assert result.returncode == 124
    assert result.timed_out is True
    assert result.timeout_seconds == timeout
    assert result.stdout == "partial out \ufffd"
    assert result.stderr == "partial err \ufffd"


def test_smoke_run_child_exit_124(smoke_module, monkeypatch) -> None:
    def fake_subprocess_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 124, stdout="", stderr="child exit")

    monkeypatch.setattr(smoke_module.subprocess, "run", fake_subprocess_run)

    result = smoke_module.run([sys.executable, "-c", "exit 124"])

    assert result.returncode == 124
    assert result.timed_out is False
    assert result.timeout_seconds is None


def test_smoke_run_missing_executable(smoke_module, monkeypatch) -> None:
    def fake_subprocess_run(argv, **kwargs):
        raise FileNotFoundError("executable not found")

    monkeypatch.setattr(smoke_module.subprocess, "run", fake_subprocess_run)

    result = smoke_module.run(["missing-executable-for-test"])

    assert result.returncode == 127
    assert result.timed_out is False
    assert "executable not found" in result.stderr


def test_smoke_failure_detail_has_timeout_metadata(smoke_module, monkeypatch) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    timeout = 0.25

    def fake_run(argv, **kwargs):
        return smoke_module.CommandResult(
            argv, 124, "", "", timed_out=True, timeout_seconds=timeout
        )

    monkeypatch.setattr(smoke_module, "run", fake_run)

    with pytest.raises(smoke_module.SmokeFailure) as excinfo:
        instance.compose("pull", "postgres", timeout=timeout, stage="pull")

    assert excinfo.value.detail["timed_out"] is True
    assert excinfo.value.detail["timeout_seconds"] == timeout


def test_smoke_run_all_orders_the_phases_and_checks(smoke_module, monkeypatch) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    calls: list[str] = []
    methods = (
        ("step_preflight", "preflight"),
        ("step_pull_images", "pull"),
        ("step_build_api", "build"),
        ("step_start", "start"),
        ("step_wait_healthy", "wait"),
        ("step_datastores", "datastores"),
        ("step_api", "api"),
        ("step_prometheus", "prometheus"),
        ("step_http_metric_has_data", "http_metric"),
        ("step_grafana", "grafana"),
        ("step_container_inventory", "inventory"),
    )

    for method_name, call_name in methods:
        def fake_step(self, *args, _call_name=call_name):
            calls.append(_call_name)

        monkeypatch.setattr(smoke_module.MonitoringSmokeTest, method_name, fake_step)

    instance.run_all()

    assert calls == [
        "preflight",
        "pull",
        "build",
        "start",
        "wait",
        "datastores",
        "api",
        "prometheus",
        "http_metric",
        "grafana",
        "inventory",
    ]


def test_smoke_pull_uses_the_monitoring_profile_and_exact_images(
    smoke_module, monkeypatch
) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        return smoke_module.CommandResult(argv, 0, "", "")

    monkeypatch.setattr(smoke_module, "run", fake_run)

    instance.step_pull_images(smoke_module.Deadline(30.0, "pull"))

    assert len(calls) == 1
    argv = calls[0]
    assert argv[argv.index("pull") + 1 :] == [
        "postgres",
        "redis",
        "prometheus",
        "grafana",
    ]
    assert [
        argv[index + 1]
        for index, value in enumerate(argv[:-1])
        if value == "--profile"
    ] == ["monitoring"]


def test_smoke_build_builds_only_api_without_build_overrides(
    smoke_module, monkeypatch
) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        return smoke_module.CommandResult(argv, 0, "", "")

    monkeypatch.setattr(smoke_module, "run", fake_run)

    instance.step_build_api(smoke_module.Deadline(30.0, "build"))

    assert len(calls) == 1
    argv = calls[0]
    assert argv[argv.index("build") + 1 :] == ["api"]
    assert "--no-cache" not in argv
    assert "--pull" not in argv


def test_smoke_start_uses_no_build_never_pull_and_expected_services(
    smoke_module, monkeypatch
) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        stdout = VALID_INVENTORY if argv[:2] == ["docker", "ps"] else ""
        return smoke_module.CommandResult(argv, 0, stdout, "")

    monkeypatch.setattr(smoke_module, "run", fake_run)

    instance.step_start()

    compose_calls = [argv for argv in calls if argv[:2] == ["docker", "compose"]]
    assert len(compose_calls) == 1
    argv = compose_calls[0]
    assert argv[argv.index("up") :] == [
        "up",
        "--no-build",
        "--pull",
        "never",
        "-d",
        "api",
        "prometheus",
        "grafana",
    ]
    assert [
        argv[index + 1]
        for index, value in enumerate(argv[:-1])
        if value == "--profile"
    ] == ["monitoring"]


def test_smoke_phases_share_compose_configuration_and_api_build_is_core_only(
    smoke_module, compose_model, monkeypatch
) -> None:
    instance = _smoke_instance(smoke_module, compose_model)
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        stdout = VALID_INVENTORY if argv[:2] == ["docker", "ps"] else ""
        return smoke_module.CommandResult(argv, 0, stdout, "")

    monkeypatch.setattr(smoke_module, "run", fake_run)

    instance.step_pull_images(smoke_module.Deadline(30.0, "pull"))
    instance.step_build_api(smoke_module.Deadline(30.0, "build"))
    instance.step_start()

    compose_calls = [argv for argv in calls if argv[:2] == ["docker", "compose"]]
    assert len(compose_calls) == 3
    for argv in compose_calls:
        assert argv[argv.index("--project-name") + 1] == instance.project
        assert argv[argv.index("--env-file") + 1] == str(instance.env_file)
        assert argv[argv.index("-f") + 1] == str(instance.compose_file)

    profile_sets = {
        argv[argv.index("pull")]: [
            argv[index + 1]
            for index, value in enumerate(argv[:-1])
            if value == "--profile"
        ]
        for argv in compose_calls
        if "pull" in argv
    }
    assert profile_sets == {"pull": ["monitoring"]}
    start_call = next(argv for argv in compose_calls if "up" in argv)
    assert [
        start_call[index + 1]
        for index, value in enumerate(start_call[:-1])
        if value == "--profile"
    ] == ["monitoring"]

    services = compose_model["services"]
    assert depends_on(services["api"]) == {"postgres", "redis"}
    assert all(not services[name].get("profiles") for name in ("postgres", "redis"))


def test_smoke_cleanup_for_owned_project_preserves_volumes(
    smoke_module, monkeypatch
) -> None:
    calls = _fake_docker(monkeypatch, smoke_module)
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.owns_project = True

    torn_down, _ = instance.cleanup()

    down_calls = [argv for argv in calls if "down" in argv]
    assert torn_down is True
    assert len(down_calls) == 1
    assert "--volumes" not in down_calls[0]
    assert "-v" not in down_calls[0]


def test_explicit_api_image_is_independent_of_runtime_project(smoke_module) -> None:
    instance = _smoke_instance(
        smoke_module,
        {"services": {}},
        ["--api-image", "registry.example/socopilot/api:verified", "--skip-api-build"],
    )
    assert instance.project != "registry.example/socopilot/api:verified"
    assert instance.api_image == "registry.example/socopilot/api:verified"
    assert instance.compose_env["SOCOPILOT_API_IMAGE"] == instance.api_image


def test_cleanup_never_removes_named_volumes(smoke_module, monkeypatch) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}}, ["--project", "owned"])
    instance.owns_project = True
    calls = _fake_docker(monkeypatch, smoke_module)
    instance.cleanup()
    down = next(call for call in calls if "down" in call)
    assert "--volumes" not in down and "-v" not in down
    assert instance.project.startswith("owned-")
    assert down[down.index("--project-name") + 1] == instance.project


def test_compose_host_ports_are_authoritative(smoke_module) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.services = {
        "postgres": {"ports": [{"published": "55432", "target": 5432}]},
        "redis": {"ports": [{"published": "16379", "target": 6379}]},
        "grafana": {"ports": [{"published": "3302", "target": 3000}]},
    }
    ports = instance.service_host_ports()
    assert ports == {"postgres": 55432, "redis": 16379, "grafana": 3302}
    instance.grafana_host_port = ports["grafana"]
    instance.grafana_base = smoke_module.GRAFANA_BASE.format(port=ports["grafana"])
    assert instance.grafana_base.endswith(":3302")
    assert "postgres:5432" in "postgresql+asyncpg://socopilot:socopilot_dev@postgres:5432/socopilot"
    assert "redis:6379" in "redis://redis:6379/0"


def test_api_image_override_is_injected_into_compose_commands(smoke_module, monkeypatch) -> None:
    instance = _smoke_instance(
        smoke_module,
        {"services": {}},
        ["--api-image", "example/api:stable"],
    )
    seen = {}
    def fake_run(argv, **kwargs):
        seen.update(kwargs)
        return smoke_module.CommandResult(argv, 0, "ok", "")
    monkeypatch.setattr(smoke_module, "run", fake_run)
    instance.compose("config", check=False)
    assert seen["env"]["SOCOPILOT_API_IMAGE"] == "example/api:stable"


@pytest.mark.parametrize(
    ("ports", "services", "port"),
    [
        ({"PostgreSQL": 5432, "Redis": 5432, "API": 8000,
          "Prometheus": 9090, "Grafana": 3001}, ("PostgreSQL", "Redis"), 5432),
        ({"PostgreSQL": 8000, "Redis": 6379, "API": 8000,
          "Prometheus": 9090, "Grafana": 3001}, ("PostgreSQL", "API"), 8000),
        ({"PostgreSQL": 9090, "Redis": 6379, "API": 8000,
          "Prometheus": 9090, "Grafana": 3001}, ("PostgreSQL", "Prometheus"), 9090),
    ],
)
def test_host_port_collisions_fail_preflight_before_runtime_phases(
    smoke_module, monkeypatch, ports, services, port
) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    later_phases = []

    def preflight_with_collision():
        instance.validate_distinct_host_ports(ports)

    monkeypatch.setattr(instance, "step_preflight", preflight_with_collision)
    for stage in ("step_pull_images", "step_build_api", "step_start"):
        monkeypatch.setattr(
            instance,
            stage,
            lambda *args, stage=stage: later_phases.append(stage),
        )

    with pytest.raises(smoke_module.SmokeFailure) as caught:
        instance.run_all()

    failure = caught.value
    assert failure.stage == "preflight"
    assert str(port) in failure.message
    assert all(service in failure.message for service in services)
    assert later_phases == []


def test_distinct_host_port_overrides_pass_validation(smoke_module) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.validate_distinct_host_ports(
        {"PostgreSQL": 55432, "Redis": 16379, "API": 8000,
         "Prometheus": 9090, "Grafana": 3302}
    )
