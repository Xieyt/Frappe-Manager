"""`fmx ssl schedule`: the host's automatic certificate renewal."""

import typer
from typer_examples import install as install_examples

schedule_command = typer.Typer(
    no_args_is_help=True,
    rich_markup_mode="rich",
    help="Schedule, inspect or stop automatic certificate renewal on this host.",
)

from .disable import disable
from .enable import enable
from .status import status

schedule_command.command(name="status")(status)
schedule_command.command(name="enable")(enable)
schedule_command.command(name="disable")(disable)

install_examples(schedule_command)

__all__ = ["schedule_command"]
