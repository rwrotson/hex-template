import os
import re
from pathlib import Path
from typing import Final

import pytest
from pydantic import ValidationError

from app.config import AuthSettings, Settings, load_settings
from app.config.settings import env_fields

ENV_EXAMPLE: Final[Path] = Path(__file__).parents[2] / ".env.example"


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
    production = Settings(environment="production")

    assert development.resolved_log_format == "console"
    assert development.resolved_docs_enabled is True
    assert production.resolved_log_format == "json"
    assert production.resolved_docs_enabled is False
    assert Settings(environment="production", docs_enabled=True).resolved_docs_enabled is True


def test_production_rejects_disabled_auth() -> None:
    with pytest.raises(ValidationError, match="APP_AUTH__DISABLED"):
        Settings(environment="production", auth=AuthSettings(disabled=True))

    assert Settings(environment="development", auth=AuthSettings(disabled=True)).auth.disabled


def test_env_example_documents_every_setting() -> None:
    documented = set(re.findall(r"^#? ?(APP_[A-Z_]+)=", ENV_EXAMPLE.read_text(), re.MULTILINE))
    settings = {name for name, _ in env_fields()}

    assert settings - documented == set(), "add new settings to .env.example"
    assert documented - settings == {"APP_PORT"}, "remove stale settings from .env.example"


def test_no_app_variables_leak_into_tests() -> None:
    assert not [name for name in os.environ if name.startswith("APP_")]


def test_every_setting_has_a_description() -> None:
    assert [name for name, field in env_fields() if not field.description] == []
