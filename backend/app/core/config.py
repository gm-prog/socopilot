"""Application configuration via environment variables."""

from functools import lru_cache
import os
from pathlib import Path
from typing import Literal

from pydantic import Field, computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url


_ENV_FILES = tuple(
    str(candidate)
    for parent in Path(__file__).resolve().parents
    for candidate in [parent / ".env"]
    if candidate.exists()
)


class Settings(BaseSettings):
    # Browser-origin allowlist shared by CORS middleware and the WebSocket
    # handshake. Keep in one place so both entry points cannot drift.
    cors_origins: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://frontend:3000",
    ]

    model_config = SettingsConfigDict(
        env_file=_ENV_FILES or ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = Field(default="SOCoPilot", alias="APP_NAME")
    app_env: str = Field(default="development", alias="APP_ENV")
    debug: bool = Field(default=False, alias="DEBUG")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    api_host: str = Field(default="0.0.0.0", alias="API_HOST")
    api_port: int = Field(default=8000, alias="API_PORT")
    build_version: str = Field(default="0.2.0", alias="BUILD_VERSION")

    secret_key: str = Field(alias="SECRET_KEY")
    access_token_expire_minutes: int = Field(default=60, alias="ACCESS_TOKEN_EXPIRE_MINUTES")
    refresh_token_expire_days: int = Field(default=7, alias="REFRESH_TOKEN_EXPIRE_DAYS")
    algorithm: Literal["HS256"] = "HS256"

    postgres_host: str = Field(default="localhost", alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5432, alias="POSTGRES_PORT")
    postgres_user: str = Field(default="socopilot", alias="POSTGRES_USER")
    postgres_password: str = Field(default="socopilot_dev", alias="POSTGRES_PASSWORD")
    postgres_db: str = Field(default="socopilot", alias="POSTGRES_DB")
    database_url_override: str | None = Field(default=None, alias="DATABASE_URL")

    redis_host: str = Field(default="localhost", alias="REDIS_HOST")
    redis_port: int = Field(default=6379, alias="REDIS_PORT")
    redis_db: int = Field(default=0, alias="REDIS_DB")
    redis_url_override: str | None = Field(default=None, alias="REDIS_URL")

    celery_broker_url: str | None = Field(default=None, alias="CELERY_BROKER_URL")
    celery_result_backend: str | None = Field(default=None, alias="CELERY_RESULT_BACKEND")

    ollama_host: str = Field(default="http://localhost:11434", alias="OLLAMA_HOST")
    ollama_llm_model: str = Field(default="mistral:7b-instruct", alias="OLLAMA_LLM_MODEL")
    # The embedding model is pinned exactly: the tag is part of the
    # identity of the vector space, so a different tag is a different
    # (incompatible) profile and forces a re-index.
    ollama_embed_model: str = Field(
        default="nomic-embed-text:v1.5", alias="OLLAMA_EMBED_MODEL"
    )
    # The dimension of the configured embedding model. `None` means "use the
    # dimension documented for the configured model family"; a model family
    # without a documented dimension has to be configured explicitly here,
    # because guessing it would create a second, incompatible vector space.
    embedding_dimensions: int | None = Field(default=None, alias="EMBEDDING_DIMENSIONS")
    # The maximum number of characters that are handed to the embedding
    # provider. The same bound applies to alert documents and to analyst
    # queries, so the two paths cannot drift apart.
    embedding_max_input_chars: int = Field(
        default=8000, alias="EMBEDDING_MAX_INPUT_CHARS"
    )
    # The timeout of one embedding request.
    embedding_timeout_seconds: float = Field(
        default=30.0, alias="EMBEDDING_TIMEOUT_SECONDS"
    )
    # The maximum number of characters an analyst query may have.
    semantic_search_max_query_chars: int = Field(
        default=2000, alias="SEMANTIC_SEARCH_MAX_QUERY_CHARS"
    )
    # The maximum number of results one semantic search may return.
    semantic_search_max_limit: int = Field(
        default=50, alias="SEMANTIC_SEARCH_MAX_LIMIT"
    )

    elasticsearch_enabled: bool = Field(default=False, alias="ELASTICSEARCH_ENABLED")
    elasticsearch_url: str = Field(default="http://opensearch:9200", alias="ELASTICSEARCH_URL")
    opensearch_enabled: bool = Field(default=False, alias="OPENSEARCH_ENABLED")
    opensearch_url: str = Field(default="http://opensearch:9200", alias="OPENSEARCH_URL")
    opensearch_index_alerts: str = Field(default="socopilot-alerts", alias="OPENSEARCH_INDEX_ALERTS")
    opensearch_index_iocs: str = Field(default="socopilot-iocs", alias="OPENSEARCH_INDEX_IOCS")

    qdrant_host: str = Field(default="localhost", alias="QDRANT_HOST")
    qdrant_port: int = Field(default=6333, alias="QDRANT_PORT")

    abuseipdb_api_key: str = Field(default="", alias="ABUSEIPDB_API_KEY")
    virustotal_api_key: str = Field(default="", alias="VIRUSTOTAL_API_KEY")
    greynoise_api_key: str = Field(default="", alias="GREYNOISE_API_KEY")
    shodan_api_key: str = Field(default="", alias="SHODAN_API_KEY")

    dedup_time_bucket_minutes: int = Field(default=15, alias="DEDUP_TIME_BUCKET_MINUTES")
    ingest_default_source: str = Field(default="webhook", alias="INGEST_DEFAULT_SOURCE")
    ingest_default_tenant_id: str | None = Field(default=None, alias="INGEST_DEFAULT_TENANT_ID")

    enrichment_timeout_seconds: int = Field(default=15, alias="ENRICHMENT_TIMEOUT_SECONDS")
    # Worker claim lease: must comfortably exceed the provider timeout above
    # (default 4x) so a live provider call is never reclaimed mid-flight.
    enrichment_lease_seconds: int = Field(default=60, alias="ENRICHMENT_LEASE_SECONDS")
    # Dispatch-outbox reconciliation: how long a pending outbox row must age
    # before the sweep republishes it, the publish-claim window used to
    # deduplicate concurrent dispatchers, and the attempt ceiling before a
    # row is marked exhausted.
    enrichment_reconcile_grace_seconds: int = Field(default=60, alias="ENRICHMENT_RECONCILE_GRACE_SECONDS")
    enrichment_publish_lease_seconds: int = Field(default=30, alias="ENRICHMENT_PUBLISH_LEASE_SECONDS")
    enrichment_dispatch_max_attempts: int = Field(default=5, alias="ENRICHMENT_DISPATCH_MAX_ATTEMPTS")
    enrichment_reconcile_interval_seconds: float = Field(default=60.0, alias="ENRICHMENT_RECONCILE_INTERVAL_SECONDS")
    enrichment_max_retries: int = Field(default=3, alias="ENRICHMENT_MAX_RETRIES")
    # How long a published outbox delivery for a still-pending job is given
    # to reach begin_enrichment_claim before the sweep treats it as lost
    # (queue backlog + worker latency are normal; must exceed the worker
    # claim lease and normal broker queue latency).
    enrichment_stale_delivery_grace_seconds: int = Field(
        default=300, alias="ENRICHMENT_STALE_DELIVERY_GRACE_SECONDS"
    )
    # Ceiling for AUTOMATIC redispatches of one job per path (worker-crash
    # re-arm and stale-published recovery are counted separately). At the
    # ceiling the dispatch row is marked exhausted (operator-visible);
    # redrive is the audited way back. Distinct from the provider retry
    # ceiling (ENRICHMENT_MAX_RETRIES) and broker publish attempts
    # (outbox.attempts).
    enrichment_max_auto_redispatches: int = Field(
        default=10, alias="ENRICHMENT_MAX_AUTO_REDISPATCHES"
    )

    _INSECURE_SECRET_KEYS = frozenset({
        "change-me-in-production-use-openssl-rand-hex-32",
        "changeme",
        "secret",
    })

    @field_validator("secret_key")
    @classmethod
    def validate_secret_key(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("SECRET_KEY must not be empty")
        if len(normalized) < 16:
            raise ValueError("SECRET_KEY must be at least 16 characters")
        return normalized

    @model_validator(mode="after")
    def reject_insecure_secret_key_in_production(self) -> "Settings":
        if self.app_env not in ("development", "test") and self.secret_key in self._INSECURE_SECRET_KEYS:
            raise ValueError(
                "SECRET_KEY is set to a well-known insecure value. "
                "Generate a strong key: python -c \"import secrets; print(secrets.token_hex(32))\""
            )
        return self

    @computed_field
    @property
    def search_enabled(self) -> bool:
        return self.opensearch_enabled or self.elasticsearch_enabled

    @computed_field
    @property
    def search_url(self) -> str:
        return self.opensearch_url if self.opensearch_enabled else self.elasticsearch_url

    @computed_field
    @property
    def database_url(self) -> str:
        url = self.database_url_override or URL.create(
            drivername="postgresql",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        ).render_as_string(hide_password=False)
        parsed = make_url(url)
        if parsed.drivername in {"postgresql", "postgres"}:
            parsed = parsed.set(drivername="postgresql+asyncpg")
        return parsed.render_as_string(hide_password=False)

    @computed_field
    @property
    def database_url_sync(self) -> str:
        url = self.database_url_override or URL.create(
            drivername="postgresql",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        ).render_as_string(hide_password=False)
        parsed = make_url(url)
        if parsed.drivername in {
            "postgresql",
            "postgres",
            "postgresql+asyncpg",
            "postgres+asyncpg",
        }:
            # Explicit sync dialect for every supported configuration path:
            # the generic scheme's default DBAPI is SQLAlchemy-version-
            # dependent (2.0: psycopg2; 2.1: psycopg 3), so resolving through
            # it would silently change drivers between environments. The
            # project's verified synchronous driver is psycopg2-binary
            # (requirements.txt / pyproject.toml); SQLAlchemy 2.1.x + psycopg
            # 3.3.x additionally crash on first connect (verified against
            # PostgreSQL 16.2), which is why that combination is rejected
            # below instead of being left as a broken supported path.
            parsed = parsed.set(drivername="postgresql+psycopg2")
        elif parsed.drivername in {"postgresql+psycopg", "postgres+psycopg"}:
            raise ValueError(
                "postgresql+psycopg:// (psycopg 3) is not a supported synchronous "
                "driver: SQLAlchemy 2.1.x with psycopg 3.3.x fails on first connect "
                "(verified against PostgreSQL 16.2). Use postgresql+psycopg2:// for "
                "synchronous workers, or postgresql+asyncpg:// for the async API."
            )
        return parsed.render_as_string(hide_password=False)

    @computed_field
    @property
    def redacted_database_url(self) -> str:
        return make_url(self.database_url).render_as_string(hide_password=True)

    @computed_field
    @property
    def redacted_database_url_sync(self) -> str:
        return make_url(self.database_url_sync).render_as_string(hide_password=True)

    @computed_field
    @property
    def redis_url(self) -> str:
        if self.redis_url_override:
            return self.redis_url_override
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"

    @computed_field
    @property
    def broker_url(self) -> str:
        return self.celery_broker_url or self.redis_url

    @computed_field
    @property
    def result_backend_url(self) -> str:
        return self.celery_result_backend or f"redis://{self.redis_host}:{self.redis_port}/1"

    @computed_field
    @property
    def secret_key_source(self) -> str:
        if "SECRET_KEY" in os.environ:
            return "environment"

        for env_file in _ENV_FILES:
            try:
                for line in Path(env_file).read_text(encoding="utf-8").splitlines():
                    if line.strip().startswith("SECRET_KEY="):
                        return "env_file"
            except OSError:
                continue

        return "unknown"


@lru_cache
def get_settings() -> Settings:
    return Settings()