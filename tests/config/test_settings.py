import os
import re
from pathlib import Path
from typing import Final

import pytest
from pydantic import SecretStr, ValidationError

from app.config import (
    AuthSettings,
    EventsSettings,
    JobsSettings,
    MongoDBSettings,
    PostgresSettings,
    RedisSettings,
    Settings,
    load_settings,
)
from app.config.settings import env_fields

ENV_EXAMPLE: Final[Path] = Path(__file__).parents[2] / ".env.example"
DSN: Final[str] = "postgresql+psycopg://app:secret@localhost/app"
REDIS_DSN: Final[str] = "redis://:secret@localhost:6379/0"


def test_settings_use_code_defaults_and_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    defaults = load_settings()
    assert defaults.name == "Hex App"
    assert defaults.log_level == "INFO"
    assert defaults.auth.disabled is False
    assert defaults.allowed_hosts == ["localhost", "127.0.0.1"]

    monkeypatch.setenv("APP_NAME", "From environment")
    monkeypatch.setenv("APP_AUTH__DISABLED", "true")
    configured = load_settings()

    assert configured.name == "From environment"
    assert configured.auth.disabled is True


def test_process_environment_overrides_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    Path(".env").write_text("APP_NAME=From file\nAPP_LOG_LEVEL=WARNING\n")
    monkeypatch.setenv("APP_NAME", "From process")

    settings = Settings()

    assert settings.name == "From process"
    assert settings.log_level == "WARNING"


def test_environment_derived_defaults() -> None:
    development = Settings()
    production = Settings(environment="production", postgres=PostgresSettings(dsn=SecretStr(DSN)))

    assert development.resolved_log_format == "console"
    assert development.resolved_docs_enabled is True
    assert production.resolved_log_format == "json"
    assert production.resolved_docs_enabled is False
    assert production.model_copy(update={"docs_enabled": True}).resolved_docs_enabled is True


def test_production_rejects_disabled_auth() -> None:
    with pytest.raises(ValidationError, match="APP_AUTH__DISABLED"):
        Settings(
            environment="production",
            auth=AuthSettings(disabled=True),
            postgres=PostgresSettings(dsn=SecretStr(DSN)),
        )

    assert Settings(environment="development", auth=AuthSettings(disabled=True)).auth.disabled


JWT: Final[dict[str, str]] = {
    "issuer": "https://idp.example.com/realms/app",
    "jwks_url": "http://idp:8080/realms/app/protocol/openid-connect/certs",
    "audience": "app-api",
}


def test_jwt_is_configured_by_issuer_jwks_url_and_audience() -> None:
    assert not AuthSettings().jwt_configured
    assert AuthSettings.model_validate(JWT).jwt_configured


@pytest.mark.parametrize("missing", ["issuer", "jwks_url", "audience"])
def test_jwt_identifiers_are_all_or_nothing(missing: str) -> None:
    partial = {name: value for name, value in JWT.items() if name != missing}

    with pytest.raises(ValidationError, match="must be set together"):
        AuthSettings.model_validate(partial)


def test_jwt_cannot_be_combined_with_disabled_auth() -> None:
    with pytest.raises(ValidationError, match="cannot be combined"):
        AuthSettings.model_validate({"disabled": True, **JWT})


def test_jwks_url_must_be_http() -> None:
    with pytest.raises(ValidationError, match="http"):
        AuthSettings.model_validate({**JWT, "jwks_url": "file:///etc/keys"})


def test_jwt_settings_load_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_AUTH__ISSUER", JWT["issuer"])
    monkeypatch.setenv("APP_AUTH__JWKS_URL", JWT["jwks_url"])
    monkeypatch.setenv("APP_AUTH__AUDIENCE", JWT["audience"])
    monkeypatch.setenv("APP_AUTH__JWKS_MAX_AGE", "60")

    auth = Settings().auth

    assert auth.jwt_configured
    assert auth.jwks_max_age == 60
    assert (auth.jwks_timeout, auth.jwks_unknown_key_interval) == (5.0, 2.0)


def test_production_allows_jwt_without_disabled_auth() -> None:
    settings = Settings(
        environment="production",
        auth=AuthSettings.model_validate(JWT),
        postgres=PostgresSettings(dsn=SecretStr(DSN)),
    )

    assert settings.auth.jwt_configured


def test_production_requires_postgres() -> None:
    with pytest.raises(ValidationError, match="APP_POSTGRES__DSN"):
        Settings(environment="production")

    assert Settings(environment="test").postgres is None


def test_postgres_section_reads_nested_variables_and_hides_the_dsn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_POSTGRES__DSN", DSN)
    monkeypatch.setenv("APP_POSTGRES__POOL_SIZE", "7")

    postgres = load_settings().postgres

    assert postgres is not None
    assert postgres.pool_size == 7
    assert postgres.dsn.get_secret_value() == DSN
    assert "secret" not in repr(postgres)


def test_postgres_dsn_requires_the_psycopg_driver() -> None:
    with pytest.raises(ValidationError, match=r"postgresql\+psycopg://"):
        PostgresSettings(dsn=SecretStr("postgresql://app@localhost/app"))


def test_redis_and_jobs_sections_read_nested_variables_and_hide_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_REDIS__DSN", REDIS_DSN)
    monkeypatch.setenv("APP_REDIS__CACHE_TTL", "15")
    monkeypatch.setenv("APP_JOBS__TRANSPORT", "rabbitmq")
    monkeypatch.setenv("APP_JOBS__RABBITMQ_URL", "amqp://app:hidden@localhost/")

    settings = load_settings()

    assert settings.redis is not None
    assert settings.jobs is not None
    assert (settings.redis.cache_ttl, settings.jobs.transport) == (15, "rabbitmq")
    assert settings.redis.dsn.get_secret_value() == REDIS_DSN
    assert "secret" not in repr(settings.redis)
    assert "hidden" not in repr(settings.jobs)


def test_jobs_require_redis() -> None:
    with pytest.raises(ValidationError, match="APP_REDIS__DSN"):
        Settings(jobs=JobsSettings())

    settings = Settings(jobs=JobsSettings(), redis=RedisSettings(dsn=SecretStr(REDIS_DSN)))

    assert settings.jobs is not None


def test_rabbitmq_transport_requires_the_url() -> None:
    with pytest.raises(ValidationError, match="APP_JOBS__RABBITMQ_URL"):
        JobsSettings(transport="rabbitmq")

    assert JobsSettings().transport == "redis"


def test_events_and_mongodb_read_nested_variables_and_hide_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_POSTGRES__DSN", DSN)
    monkeypatch.setenv("APP_EVENTS__TRANSPORT", "rabbitmq")
    monkeypatch.setenv("APP_EVENTS__RABBITMQ_URL", "amqp://app:hidden@localhost/")
    monkeypatch.setenv("APP_MONGODB__DSN", "mongodb://app:concealed@localhost:27017")
    monkeypatch.setenv("APP_MONGODB__DATABASE", "history")

    settings = load_settings()

    assert settings.events is not None
    assert settings.mongodb is not None
    assert (settings.events.transport, settings.events.destination) == (
        "rabbitmq",
        "app.todo-events",
    )
    assert settings.mongodb.database == "history"
    assert "hidden" not in repr(settings.events)
    assert "concealed" not in repr(settings.mongodb)


def test_events_require_postgres_and_mongodb_requires_events() -> None:
    mongodb = MongoDBSettings(dsn=SecretStr("mongodb://localhost:27017"))
    postgres = PostgresSettings(dsn=SecretStr(DSN))

    with pytest.raises(ValidationError, match="APP_POSTGRES__DSN"):
        Settings(events=EventsSettings())
    with pytest.raises(ValidationError, match="APP_EVENTS__"):
        Settings(postgres=postgres, mongodb=mongodb)

    settings = Settings(postgres=postgres, events=EventsSettings(), mongodb=mongodb)

    assert settings.events is not None
    assert settings.events.transport == "kafka"


def test_rabbitmq_events_require_the_url() -> None:
    with pytest.raises(ValidationError, match="APP_EVENTS__RABBITMQ_URL"):
        EventsSettings(transport="rabbitmq")


def test_env_example_documents_every_setting() -> None:
    documented = set(re.findall(r"^#? ?(APP_[A-Z_]+)=", ENV_EXAMPLE.read_text(), re.MULTILINE))
    settings = {name for name, _ in env_fields()}

    assert settings - documented == set(), "add new settings to .env.example"
    assert documented - settings == {"APP_PORT"}, "remove stale settings from .env.example"


def test_no_app_variables_leak_into_tests() -> None:
    assert not [name for name in os.environ if name.startswith("APP_")]


def test_every_setting_has_a_description() -> None:
    assert [name for name, field in env_fields() if not field.description] == []
