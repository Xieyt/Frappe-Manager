from typing import Annotated

import typer
from typer_examples import example

from frappe_manager.commands import check_bench_migration_required
from frappe_manager.commands.arguments import (
    JsonFieldsOption,
    JsonResultOption,
    RequiredBenchNameArgument,
    _apply_fields,
)
from frappe_manager.commands.workers._shared import custom_workers, drained
from frappe_manager.output_manager import get_global_output_handler
from frappe_manager.site_manager.site import Bench
from frappe_manager.utils.process_lock import bench_lock


@example(
    "Drain and remove a custom queue",
    "{benchname} reports",
)
@example(
    "See the plan without changing anything",
    "{benchname} reports --dry-run",
)
@bench_lock(param="benchname", operation="workers remove")
def remove_worker(
    ctx: typer.Context,
    benchname: RequiredBenchNameArgument,
    queue: Annotated[str, typer.Argument(metavar="QUEUE", help="Name of the configured RQ queue to remove.")],
    drain: Annotated[
        bool,
        typer.Option(
            "--drain/--no-drain",
            help="Suspend RQ workers and wait for in-flight jobs before recreating them, and abort if they outlast \\[workers].drain_timeout; --no-drain interrupts them instead.",
            show_default=True,
        ),
    ] = True,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Print what would change and exit without touching the bench; never prompts.",
            show_default=False,
        ),
    ] = False,
    json_result: JsonResultOption = False,
    fields: JsonFieldsOption = None,
):
    """
    Drain a custom RQ queue's workers, then remove it from the bench's config and containers

    Refuses a queue fmx does not know about. The drain runs before anything is written, so a timeout leaves the queue and its config untouched.
    """
    output = get_global_output_handler()
    if json_result:
        output.set_json_results()
        _apply_fields(fields)
    check_bench_migration_required(benchname)

    services_manager = ctx.obj["services"]
    bench = Bench.get_object(benchname, services_manager, output_handler=output)

    existing = custom_workers(bench)
    if queue not in existing:
        output.display_error(f"'{queue}' is not configured on {bench.name}.")
        raise typer.Exit(2)

    if dry_run:
        output.data_raw(f"Would drain and remove '{queue}' from {bench.name}")
        if json_result:
            output.print_data({"bench": bench.name, "queue": queue, "removed": False})
        return

    remaining = {name: value for name, value in existing.items() if name != queue}
    with drained(bench, output, action=f"workers remove {queue}", drain=drain):
        bench.set_common_bench_config({"workers": remaining})
        bench.sync_workers_compose(force_recreate=True, include_default_workers=True, include_custom_workers=True)

    output.effect(f"Removed '{queue}' from {bench.name}")
    if json_result:
        output.print_data({"bench": bench.name, "queue": queue, "removed": True})
