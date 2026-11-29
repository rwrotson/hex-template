from collections.abc import Iterator
from typing import Literal, Self

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, SettingsConfigDict


class AuthSettings(BaseModel):
    """Request authentication; requests fail with 401 unless authentication is configured.

    Bearer JWT verification (extra `jwt`) is configured by setting `issuer`, `jwks_url` and
    `audience` together. Tokens must be signed with RS256; no other algorithm is accepted.
    """

    disabled: bool = Field(
        default=False,
        description="Grant each request a local principal with all scopes; forbidden in production",
    )
    issuer: str | None = Field(
        default=None,
        min_length=1,
        description="Expected `iss` claim, exactly as the identity provider issues it",
    )
    jwks_url: str | None = Field(
        default=None,
        description="URL of the issuer's JWKS; may use a different host than the issuer",
    )
    audience: str | None = Field(
        default=None,
        min_length=1,
        description="Expected `aud` claim: the identifier of this API in the identity provider",
    )
    jwks_timeout: float = Field(
        default=5.0,
        gt=0,
        description="Seconds allowed for one JWKS request",
    )
    jwks_max_age: float = Field(
        default=300.0,
        gt=0,
        description="Seconds the cached signing keys are trusted before they are fetched again",
    )
    jwks_unknown_key_interval: float = Field(
        default=2.0,
        ge=0,
        description="Minimum seconds between JWKS fetches caused by a token with an unknown `kid`",
    )

    @field_validator("jwks_url")
    @classmethod
    def check_jwks_url(cls, url: str | None) -> str | None:
        """Require an HTTP(S) URL."""
        if url is not None and not url.startswith(("http://", "https://")):
            raise ValueError("the JWKS URL must start with http:// or https://")
        return url

    @property
    def jwt_configured(self) -> bool:
        """Report whether bearer JWT verification is configured."""
        return None not in (self.issuer, self.jwks_url, self.audience)

    @model_validator(mode="after")
    def check_jwt(self) -> Self:
        """Require the three JWT identifiers together and keep them apart from `disabled`."""
        given = [value is not None for value in (self.issuer, self.jwks_url, self.audience)]
        if any(given) and not all(given):
            raise ValueError(
                "APP_AUTH__ISSUER, APP_AUTH__JWKS_URL and APP_AUTH__AUDIENCE must be set together"
            )
        if self.disabled and self.jwt_configured:
            raise ValueError("APP_AUTH__DISABLED cannot be combined with JWT verification settings")
        return self


class PostgresSettings(BaseModel):
    """PostgreSQL through SQLAlchemy's async engine; the connection opens on first use."""

    dsn: SecretStr = Field(
        description="SQLAlchemy URL with the psycopg driver, postgresql+psycopg://user:pass@host/db",
    )
    pool_size: int = Field(default=5, ge=1, description="Persistent connections in the pool")
    max_overflow: int = Field(default=10, ge=0, description="Extra connections above pool_size")
    pool_timeout: float = Field(
        default=10.0,
        gt=0,
        description="Seconds to wait for a pooled connection",
    )
    connect_timeout: int = Field(default=5, gt=0, description="Seconds to establish a connection")

    @field_validator("dsn")
    @classmethod
    def check_driver(cls, dsn: SecretStr) -> SecretStr:
        """Require the psycopg driver, which is the one the postgres extra installs."""
        if not dsn.get_secret_value().startswith("postgresql+psycopg://"):
            raise ValueError("the DSN must start with postgresql+psycopg://")
        return dsn


class RedisSettings(BaseModel):
    """redis.asyncio client with a connection pool; the connection opens on first use."""

    dsn: SecretStr = Field(description="Redis URL, for example redis://host:6379/0")
    max_connections: int | None = Field(
        default=None,
        ge=1,
        description="Connection pool limit; unbounded when unset",
    )
    socket_timeout: float = Field(default=5.0, gt=0, description="Seconds per Redis command")
    socket_connect_timeout: float = Field(
        default=5.0,
        gt=0,
        description="Seconds to connect to Redis",
    )
    cache_ttl: int = Field(default=60, ge=1, description="Seconds a cached entry stays valid")


class JobsSettings(BaseModel):
    """Taskiq background jobs; job state lives in Redis whichever transport carries the tasks."""

    transport: Literal["redis", "rabbitmq"] = Field(
        default="redis",
        description="Broker that delivers tasks: Redis streams or RabbitMQ (extra rabbitmq)",
    )
    rabbitmq_url: SecretStr | None = Field(
        default=None,
        description="AMQP URL, amqp://user:pass@host:5672/; required for the rabbitmq transport",
    )
    ttl: int = Field(default=86400, ge=60, description="Seconds a job and its result are kept")
    queue_name: str = Field(
        default="app.taskiq",
        min_length=1,
        description="Queue or stream that carries the tasks",
    )

    @model_validator(mode="after")
    def check_transport(self) -> Self:
        """Require the AMQP URL for RabbitMQ."""
        if self.transport == "rabbitmq" and self.rabbitmq_url is None:
            raise ValueError("APP_JOBS__RABBITMQ_URL is required for the rabbitmq transport")
        return self


class EventsSettings(BaseModel):
    """Transactional outbox, relay and event consumers; the relay publishes to one destination."""

    transport: Literal["kafka", "rabbitmq"] = Field(
        default="kafka",
        description="Event broker: Kafka (extra kafka) or RabbitMQ (extra rabbitmq)",
    )
    kafka_bootstrap_servers: str = Field(
        default="localhost:9092",
        min_length=1,
        description="Comma-separated Kafka host:port list for the kafka transport",
    )
    rabbitmq_url: SecretStr | None = Field(
        default=None,
        description="AMQP URL, amqp://user:pass@host:5672/; required for the rabbitmq transport",
    )
    destination: str = Field(
        default="app.todo-events",
        min_length=1,
        description="Kafka topic or durable RabbitMQ queue that carries the events",
    )
    consumer_group_prefix: str = Field(
        default="app",
        min_length=1,
        description="Prefix of Kafka consumer group IDs; each consumer appends its name",
    )
    publish_attempts: int = Field(
        default=10,
        ge=1,
        description="Relay attempts per outbox event before it is marked failed",
    )
    delivery_attempts: int = Field(
        default=5,
        ge=1,
        description="Handler attempts per consumed event while a dependency is unavailable",
    )

    @model_validator(mode="after")
    def check_transport(self) -> Self:
        """Require the AMQP URL for RabbitMQ."""
        if self.transport == "rabbitmq" and self.rabbitmq_url is None:
            raise ValueError("APP_EVENTS__RABBITMQ_URL is required for the rabbitmq transport")
        return self


class MongoDBSettings(BaseModel):
    """PyMongo async client for the todo history projection; it connects on first use."""

    dsn: SecretStr = Field(description="MongoDB connection string, mongodb://user:pass@host:27017")
    database: str = Field(default="app", min_length=1, description="Database of the projection")
    max_pool_size: int = Field(default=100, ge=1, description="Maximum connections per server")
    server_selection_timeout: float = Field(
        default=5.0,
        gt=0,
        description="Seconds to find an available server",
    )


class GraphQLSettings(BaseModel):
    """GraphQL endpoint at `/graphql` over the same use cases as REST (extra `graphql`)."""

    enabled: bool = Field(
        default=False,
        description="Mount /graphql; requires the graphql extra; GraphiQL follows docs_enabled",
    )
    max_depth: int = Field(
        default=10,
        ge=1,
        description="Deepest selection nesting a GraphQL query may have",
    )


class Settings(BaseSettings):
    """Load application and optional component settings from the environment."""

    model_config = SettingsConfigDict(
        env_prefix="APP_",
        env_file=".env",
        env_nested_delimiter="__",
        extra="ignore",
    )

    name: str = Field(default="Hex App", description="OpenAPI title and telemetry service name")
    environment: Literal["development", "production", "test"] = Field(
        default="development",
        description="Deployment environment",
    )
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(
        default="INFO",
        description="Root log level",
    )
    log_format: Literal["json", "console"] | None = Field(
        default=None,
        description="Log renderer; console in development and json otherwise",
    )
    docs_enabled: bool | None = Field(
        default=None,
        description="Serve /docs and /openapi.json; disabled in production",
    )
    cors_origins: list[str] = Field(
        default_factory=list,
        description="Browser origins allowed by CORS; empty disables CORS",
    )
    cors_allow_credentials: bool = Field(
        default=False,
        description="Allow cookies and credentials in CORS requests",
    )
    cors_allow_headers: list[str] = Field(
        default_factory=lambda: ["Authorization", "Content-Type", "X-Request-ID"],
        description="Request headers allowed by CORS",
    )
    allowed_hosts: list[str] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1"],
        description="Accepted Host headers; localhost is always allowed for probes",
    )
    otlp_endpoint: str | None = Field(
        default=None,
        description="OTLP/HTTP traces endpoint; tracing is off when unset",
    )
    readiness_timeout: float = Field(
        default=2.0,
        gt=0,
        description="Seconds allowed for each dependency readiness check",
    )
    readiness_cache_ttl: float = Field(
        default=5.0,
        ge=0,
        description="Seconds to reuse the last readiness result",
    )
    auth: AuthSettings = Field(default_factory=AuthSettings, description="Authentication")
    graphql: GraphQLSettings = Field(
        default_factory=GraphQLSettings, description="GraphQL endpoint"
    )
    postgres: PostgresSettings | None = Field(
        default=None,
        description="PostgreSQL storage; todos stay in process memory when unset",
    )
    redis: RedisSettings | None = Field(
        default=None,
        description="Redis todo cache and job state; no caching when unset",
    )
    jobs: JobsSettings | None = Field(
        default=None,
        description="Taskiq background jobs (requires redis); summaries run inline when unset",
    )
    events: EventsSettings | None = Field(
        default=None,
        description="Outbox events and their broker (requires postgres); no events when unset",
    )
    mongodb: MongoDBSettings | None = Field(
        default=None,
        description="MongoDB todo history fed by events (requires events); no history when unset",
    )

    @model_validator(mode="after")
    def check_jobs(self) -> Self:
        """Require Redis for jobs, which keep their state there."""
        if self.jobs is not None and self.redis is None:
            raise ValueError("APP_REDIS__DSN is required when APP_JOBS__* is configured")
        return self

    @model_validator(mode="after")
    def check_events(self) -> Self:
        """Require PostgreSQL for events, which are staged in its outbox."""
        if self.events is not None and self.postgres is None:
            raise ValueError("APP_POSTGRES__DSN is required when APP_EVENTS__* is configured")
        return self

    @model_validator(mode="after")
    def check_history(self) -> Self:
        """Require events for MongoDB, whose history only events feed."""
        if self.mongodb is not None and self.events is None:
            raise ValueError("APP_EVENTS__* is required when APP_MONGODB__DSN is configured")
        return self

    @model_validator(mode="after")
    def check_production(self) -> Self:
        """Reject development-only switches and missing durable storage in production."""
        if self.environment != "production":
            return self
        if self.auth.disabled:
            raise ValueError("APP_AUTH__DISABLED is not allowed in production")
        if self.postgres is None:
            raise ValueError("APP_POSTGRES__DSN is required in production")
        return self

    @property
    def resolved_log_format(self) -> Literal["json", "console"]:
        """Select the explicit log format or the environment default."""
        if self.log_format is not None:
            return self.log_format
        return "console" if self.environment == "development" else "json"

    @property
    def resolved_docs_enabled(self) -> bool:
        """Select the explicit docs setting or the environment default."""
        if self.docs_enabled is not None:
            return self.docs_enabled
        return self.environment != "production"


def nested_model(field: FieldInfo) -> type[BaseModel] | None:
    """Return the settings model of an optional nested section, if the field is one."""
    for candidate in getattr(field.annotation, "__args__", (field.annotation,)):
        if isinstance(candidate, type) and issubclass(candidate, BaseModel):
            return candidate
    return None


def env_fields(
    model: type[BaseModel] = Settings,
    prefix: str = "APP_",
) -> Iterator[tuple[str, FieldInfo]]:
    """Yield every leaf setting with its environment variable name."""
    for name, field in model.model_fields.items():
        variable = f"{prefix}{name.upper()}"
        section = nested_model(field)
        if section is None:
            yield variable, field
        else:
            yield from env_fields(section, f"{variable}__")


def load_settings() -> Settings:
    """Load environment and .env settings for one application instance."""
    return Settings()
