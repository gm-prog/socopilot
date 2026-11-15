# SOCoPilot Architecture

See the project [README](../README.md) for current status, [AGENTS.md](../AGENTS.md)
for the authoritative AI-agent instructions, and the
[documentation index](README.md) in this directory. Source code, database
migrations, and actual configuration (Compose files, workflows, package
manifests) take precedence over prose.

Note: Prometheus/Grafana provisioning exists under `infra/`, but no Compose
file starts those services.

The phase list below is historical framing from the project's early planning,
not a description of the current stack.

Phase 0 delivered: FastAPI, PostgreSQL, Redis, Celery, Ollama connectivity, React frontend.

Phase 1+: Generic JSON ingest, alert pipeline.
Phase 2+: Elasticsearch, threat intel providers.

Current implementation note: OpenSearch indexing is implemented behind a disabled-by-default feature flag; the Elasticsearch client currently raises `NotImplementedError`.
Phase 3+: AI triage agent, Qdrant.
