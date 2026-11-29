import sys

import typer
from pydantic import ValidationError

from app.adapters.inbound.cli.runtime import ContainerFactory
from app.adapters.inbound.cli.todos import todos_commands
from app.bootstrap.ioc import history_enabled, make_container
from app.config import Settings, load_settings
from app.core.logging import configure_logging


def create_cli(settings: Settings, factory: ContainerFactory | None = None) -> typer.Typer:
    """Build the operator CLI.

    Every command creates its own container from `settings` (or `factory`, which tests inject)
    and calls the use cases directly: a trusted local tool, so no token and no scope check.
    Only the providers of the HTTP API (`api_providers`, the JWT verifier) are left out.
    """
    cli = typer.Typer(
        help="Run use cases directly against the configured services; prints JSON.",
        no_args_is_help=True,
        pretty_exceptions_enable=False,
    )

    @cli.callback()
    def root(ctx: typer.Context) -> None:
        """Select the container for the command."""
        if factory is not None:
            ctx.obj = factory
            return
        # Keep stdout for the JSON result.
        configure_logging(settings.log_level, settings.resolved_log_format, sys.stderr)
        ctx.obj = lambda: make_container(settings)

    cli.add_typer(todos_commands(with_history=history_enabled(settings)), name="todos")
    return cli


def main() -> None:
    """Run the `hex-app` console script."""
    try:
        settings = load_settings()
    except ValidationError as error:
        raise SystemExit(f"Invalid configuration:\n{error}") from None
    create_cli(settings)()


if __name__ == "__main__":
    main()
