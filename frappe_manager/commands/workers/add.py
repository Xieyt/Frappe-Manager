from typing import Annotated

import typer
from typer._click.core import ParameterSource
from typer_examples import example

from frappe_manager.commands import check_bench_migration_required
from frappe_manager.commands.arguments import (
    JsonFieldsOption,
    JsonResultOption,
    RequiredBenchNameArgument,
    _apply_fields,
)
from frappe_manager.commands.workers._shared import (
    DEFAULT_TIMEOUT,
    apply_workers_sync,
    build_entry,
    custom_workers,
    validate_queue_name,
)
from frappe_manager.output_manager import get_global_output_handler
from frappe_manager.site_manager.site import Bench
from frappe_manager.utils.process_lock import bench_lock

_PANEL_WORKERS = "Worker Options"


@example(
    "Add a custom queue with one worker and the default timeout",
    "{benchname} reports",
)
@example(
    "Declare a queue without starting it on this machine",
    "{benchname} reports --count 0",
    detail="The queue is written to common_site_config.json; nothing is started here until fmx workers update raises its count or fmx workers apply regenerates the compose.",
)
@example(
    "See the plan without changing anything",
    "{benchname} reports --dry-run",
)
@bench_lock(param="benchname", operation="workers add")
def add_worker(
    ctx: typer.Context,
    benchname: RequiredBenchNameArgument,
    queue: Annotated[
        str,
        typer.Argument(
            metavar="QUEUE",
            help="Name of the RQ queue to add, e.g. reports.",
            callback=validate_queue_name,
        ),
    ],
    count: Annotated[
        int,
        typer.Option(
            "--count",
            help="Background worker processes this machine runs for the queue. 0 declares the queue without starting anything here.",
            rich_help_panel=_PANEL_WORKERS,
        ),
    ] = 1,
    timeout: Annotated[
        int,
        typer.Option(
            "--timeout",
            help="RQ queue timeout in seconds; also the worker's supervisor stop grace.",
            rich_help_panel=_PANEL_WORKERS,
        ),
    ] = DEFAULT_TIMEOUT,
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
    Add a custom RQ queue to a bench, and run it here

    Writes the queue to common_site_config.json's workers key, then drains the bench's existing workers and starts the new queue's container, unless --count 0 asked for nothing to run here. Refuses a queue already configured, naming fmx workers update.
    """
    output = get_global_output_handler()
    if json_result:
        output.set_json_results()
        _apply_fields(fields)
    if count < 0:
        raise typer.BadParameter("--count cannot be negative.")
    if timeout < 1:
        raise typer.BadParameter("--timeout must be at least 1 second.")
    check_bench_migration_required(benchname)

    services_manager = ctx.obj["services"]
    bench = Bench.get_object(benchname, services_manager, output_handler=output)

    existing = custom_workers(bench)
    if queue in existing:
        output.display_error(
            f"'{queue}' is already configured on {bench.name}; use 'fmx workers update {bench.name} {queue}' to change it."
        )
        raise typer.Exit(2)

    timeout_was_given = ctx.get_parameter_source("timeout") == ParameterSource.COMMANDLINE
    entry = build_entry(count=count, timeout=timeout)

    if dry_run:
        output.data_raw(
            f"Would add '{queue}' to {bench.name}: count={count}, timeout={timeout}s"
            + ("" if timeout_was_given else " (default, --timeout not given)")
        )
        if json_result:
            output.print_data(
                {"bench": bench.name, "queue": queue, "count": count, "timeout": timeout, "applied": False}
            )
        return

    bench.set_common_bench_config({"workers": {**existing, queue: entry}})
    if not timeout_was_given:
        output.info(f"No --timeout given; defaulted to {DEFAULT_TIMEOUT}s")

    if count > 0:
        apply_workers_sync(bench, output, action=f"workers add {queue}", drain=drain)
        output.effect(f"Added '{queue}' to {bench.name} and started it ({count} worker process(es))")
    else:
        output.effect(f"Added '{queue}' to {bench.name}; this machine runs none of it (--count 0)")

    if json_result:
        output.print_data(
            {"bench": bench.name, "queue": queue, "count": count, "timeout": timeout, "applied": count > 0}
        )
