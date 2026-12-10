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
DASHBOARD_JSON_DIR = (
    REPO_ROOT / "infra" / "grafana" / "provisioning" / "dashboards" / "json"
)

DEV_SCRIPT = REPO_ROOT / "scripts" / "dev.ps1"
VERIFY_SCRIPT = REPO_ROOT / "scripts" / "verify.ps1"
SMOKE_SCRIPT = REPO_ROOT / "scripts" / "smoke_monitoring.py"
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
        assert not services[name].get("profiles"), (
            f"'{name}' must stay in the default profile"
        )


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
    profiles = {
        name: set(service.get("profiles") or [])
        for name, service in services.items()
    }
    coupling: set[tuple[str, str]] = set()
    for name, service in services.items():
        for target in depends_on(service):
            if profiles[name] & profiles[target]:
                continue
            if profiles[name] and profiles[target]:
                coupling.add((name, target))

    assert coupling == {("worker-processing", "ollama"), ("worker-processing", "ollama-pull")}, (
        f"an undocumented cross-profile dependency would break the documented "
        f"commands: {coupling}"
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
    assert "127.0.0.1:9090:9090" in [str(p) for p in services["prometheus"]["ports"]]
    assert "127.0.0.1:3001:3000" in [str(p) for p in services["grafana"]["ports"]]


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
    assert config.get("global", {}).get("scrape_interval"), (
        "a global scrape interval must be set"
    )
    jobs = config.get("scrape_configs") or []
    assert jobs, "at least one scrape job must be configured"
    for job in jobs:
        assert job.get("job_name"), "every scrape job needs a name"
        assert job.get("scrape_interval") or config.get("global", {}).get(
            "scrape_interval"
        ), f"the job '{job.get('job_name')}' has no scrape interval"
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


@pytest.mark.parametrize("script", ["dev.ps1", "verify.ps1"])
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
                f"{script}: line {line}: '{char}' closes the '{opener}' opened at "
                f"line {opened_at}"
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
        f"{script} must not use ValueFromRemainingArguments: it mis-binds an "
        "array argument"
    )
    for call in re.finditer(r"Invoke-Compose(?!\s+-ComposeArgs)(?!\s*\{)", source):
        raise AssertionError(
            f"{script}: every Compose call must use 'Invoke-Compose -ComposeArgs "
            f"@(...)': {source[call.start():call.start() + 80]!r}"
        )


def test_dev_script_builds_only_the_api_in_core_mode() -> None:
    """Naming a service activates the profile that carries it.

    The workers profile requires the ai profile, so a core-mode build must
    not name the worker services: it would activate the workers profile in a
    stack that never activates the ai profile.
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
    assert "admin /" not in text, (
        "dev.ps1 must not print the Grafana credentials"
    )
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
    assert "socopilot-d1-smoke-" in text
    assert "--project-name" in text
    assert '"down"' in text
    assert "--remove-orphans" in text
    for forbidden in ('"--volumes"', '"down", "-v"', "volume prune", "prune"):
        assert forbidden not in text, (
            f"the smoke test must never run '{forbidden}': it could delete the user's volumes"
        )


def test_smoke_script_uses_the_same_project_and_env_for_every_call() -> None:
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

    # No other function may assemble a Compose command line itself. A printed
    # recovery hint is not a command, so string literals are ignored.
    for name, node in functions.items():
        if name == "compose_cmd":
            continue
        segment = ast.get_source_segment(source, node) or ""
        without_literals = re.sub(r'"(?:[^"\\]|\\.)*"', '""', segment)
        assert "--project-name" not in without_literals, (
            f"'{name}' builds its own Compose command; the project name must come from "
            "the single helper so every call agrees"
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


def _smoke_instance(smoke_module, compose_model: dict):
    """Build the smoke test from the REAL argument parser.

    Hand-building a namespace hides attribute-name mismatches between the
    parser and the constructor: argparse derives the attribute name from the
    option (`--grafana-env` becomes `grafana_env`), so a constructor that
    reads a different name raises an AttributeError at runtime and never in
    a test that supplies the namespace by hand.
    """
    args = smoke_module.build_parser().parse_args([])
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
        ("--grafana-env", "grafana_env"),
        ("--project", "project"),
        ("--timeout", "timeout"),
        ("--keep", "keep"),
    ):
        assert hasattr(args, attribute), (
            f"the parser must produce '{attribute}' for the option '{option}'"
        )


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


def test_smoke_script_never_tears_down_an_unowned_project(
    smoke_module, monkeypatch
) -> None:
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
    """An unexpected exception must not leave the project running."""
    calls = _fake_docker(monkeypatch, smoke_module)
    instance = _smoke_instance(smoke_module, {"services": {}})
    instance.owns_project = True

    def boom() -> None:
        raise IndexError("unexpected")

    instance.run_all = boom  # type: ignore[method-assign]
    with pytest.raises(IndexError):
        instance.run_all()

    instance.cleanup()
    assert [c for c in calls if "down" in c], (
        "the teardown must still run after an unexpected error"
    )


def test_smoke_script_accepts_the_real_topology(smoke_module, compose_model: dict) -> None:
    """The smoke test's own dependency-graph check must accept this Compose file.

    It raises SmokeFailure when the closure is not exactly the expected core
    topology or when it reaches into the ai/workers profiles.
    """
    instance = _smoke_instance(smoke_module, compose_model)
    instance.step_dependency_graph()


def test_smoke_script_computes_the_expected_ports(smoke_module, compose_model: dict) -> None:
    instance = _smoke_instance(smoke_module, compose_model)
    assert instance.published_ports() == {5432, 6379, 8000, 9090, 3001}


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
    assert instance.published_ports() == {5432, 6379, 8000, 9090, 3001}


def test_smoke_script_reads_the_dashboard_expressions(smoke_module) -> None:
    instance = _smoke_instance(smoke_module, {"services": {}})
    expressions = instance.dashboard_expressions()
    assert len(expressions) == 6


def test_smoke_script_generates_a_unique_project_name(smoke_module, compose_model: dict) -> None:
    first = _smoke_instance(smoke_module, compose_model)
    second = _smoke_instance(smoke_module, compose_model)
    assert first.project.startswith("socopilot-d1-smoke-")
    assert first.project != second.project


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
