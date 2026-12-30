import typer
from typer_examples import install

workers_app = typer.Typer(no_args_is_help=True, rich_markup_mode="rich")

install(workers_app)

from .add import add_worker
from .apply import apply_workers
from .list import list_workers
from .remove import remove_worker
from .update import update_worker

workers_app.command(name="list")(list_workers)
workers_app.command(name="add")(add_worker)
workers_app.command(name="update")(update_worker)
workers_app.command(name="remove")(remove_worker)
workers_app.command(name="apply")(apply_workers)

__all__ = ["workers_app"]
