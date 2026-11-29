from collections.abc import Iterator
from typing import Literal, Self

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, SettingsConfigDict


class AuthSettings(BaseModel):
    """Request authentication; requests fail with 401 unless authentication is configured."""

    disabled: bool = Field(
        default=False,
        description="Grant each request a local principal with all scopes; forbidden in production",
    )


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
    postgres: PostgresSettings | None = Field(
        default=None,
        description="PostgreSQL storage; todos stay in process memory when unset",
    )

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
