import json
import sys
from typing import TextIO

import pytest
from typer.testing import CliRunner

from app.bootstrap import cli
from app.bootstrap.cli import create_cli
from app.config import Settings


def test_commands_use_a_container_built_from_the_settings() -> None:
    runner = CliRunner()
    app = create_cli(Settings(environment="test", log_format="json"))

    result = runner.invoke(app, ["todos", "create", "Real wiring", "--description", "d"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["title"] == "Real wiring"


def test_the_operator_cli_needs_no_authentication() -> None:
    app = create_cli(Settings(environment="test"))

    result = CliRunner().invoke(app, ["todos", "list"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["items"] == []


def test_logs_leave_stdout_to_the_json_result(monkeypatch: pytest.MonkeyPatch) -> None:
    streams: list[tuple[object, object]] = []

    def record(level: str, fmt: str, stream: TextIO) -> None:
        streams.append((stream, sys.stderr))

    monkeypatch.setattr(cli, "configure_logging", record)

    CliRunner().invoke(create_cli(Settings(environment="test")), ["todos", "list"])

    assert len(streams) == 1
    assert streams[0][0] is streams[0][1]


def test_main_runs_the_cli_with_environment_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("APP_ENVIRONMENT", "test")
    monkeypatch.setattr(sys, "argv", ["hex-app", "todos", "list"])

    with pytest.raises(SystemExit) as stop:
        cli.main()

    assert stop.value.code == 0
    assert json.loads(capsys.readouterr().out)["items"] == []


def test_main_reports_invalid_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENVIRONMENT", "production")

    with pytest.raises(SystemExit, match="Invalid configuration"):
        cli.main()
