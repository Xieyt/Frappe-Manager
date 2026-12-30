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
from frappe_manager.commands.workers._shared import (
    DEFAULT_COUNT,
    DEFAULT_TIMEOUT,
    apply_workers_sync,
    build_entry,
    custom_workers,
)
from frappe_manager.output_manager import get_global_output_handler
from frappe_manager.site_manager.site import Bench
from frappe_manager.utils.process_lock import bench_lock

_PANEL_WORKERS = "Worker Options"


@example(
    "Raise a queue's worker count",
    "{benchname} reports --count 4",
)
@example(
    "Change only the timeout, keeping the count",
    "{benchname} reports --timeout 600",
)
@bench_lock(param="benchname", operation="workers update")
def update_worker(
    ctx: typer.Context,
    benchname: RequiredBenchNameArgument,
    queue: Annotated[str, typer.Argument(metavar="QUEUE", help="Name of the configured RQ queue to change.")],
    count: Annotated[
        int | None,
        typer.Option(
            "--count",
            help="New background worker process count for this machine. Omit to keep the current value.",
            show_default=False,
            rich_help_panel=_PANEL_WORKERS,
        ),
    ] = None,
    timeout: Annotated[
        int | None,
        typer.Option(
            "--timeout",
            help="New RQ queue timeout in seconds. Omit to keep the current value.",
            show_default=False,
            rich_help_panel=_PANEL_WORKERS,
        ),
    ] = None,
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
    Change an existing custom RQ queue's worker count and/or timeout

    Give --count and/or --timeout; whichever is omitted keeps its current value. Refuses a queue fmx does not know about, naming fmx workers add.
    """
    output = get_global_output_handler()
    if json_result:
        output.set_json_results()
        _apply_fields(fields)
    if count is not None and count < 0:
        raise typer.BadParameter("--count cannot be negative.")
    if timeout is not None and timeout < 1:
        raise typer.BadParameter("--timeout must be at least 1 second.")
    if count is None and timeout is None:
        raise typer.BadParameter("Give --count and/or --timeout: nothing to update.")
    check_bench_migration_required(benchname)

    services_manager = ctx.obj["services"]
    bench = Bench.get_object(benchname, services_manager, output_handler=output)

    existing = custom_workers(bench)
    if queue not in existing:
        output.display_error(
            f"'{queue}' is not configured on {bench.name}; use 'fmx workers add {bench.name} {queue}' to create it."
        )
        raise typer.Exit(2)

    current = existing[queue] if isinstance(existing[queue], dict) else {}
    # `or` would read a stored 0 as absent and resurrect the queue at the default count, so a
    # `--timeout`-only update on a queue this machine deliberately does not run would start it.
    stored_count = current.get("background_workers")
    new_count = count if count is not None else (DEFAULT_COUNT if stored_count is None else stored_count)
    new_timeout = timeout if timeout is not None else current.get("timeout", DEFAULT_TIMEOUT)
    entry = build_entry(count=new_count, timeout=new_timeout)

    if dry_run:
        output.data_raw(f"Would update '{queue}' on {bench.name}: count={new_count}, timeout={new_timeout}s")
        if json_result:
            output.print_data(
                {"bench": bench.name, "queue": queue, "count": new_count, "timeout": new_timeout, "applied": False}
            )
        return

    bench.set_common_bench_config({"workers": {**existing, queue: entry}})

    # Dropping to 0 has to sync too: that is the pass which removes the queue's supervisor conf
    # and its container. Only 0 -> 0 leaves the container set untouched and can skip the drain.
    if new_count > 0 or (stored_count or 0) > 0:
        apply_workers_sync(bench, output, action=f"workers update {queue}", drain=drain)
    if new_count > 0:
        output.effect(f"Updated '{queue}' on {bench.name}: count={new_count}, timeout={new_timeout}s")
    else:
        output.effect(f"Updated '{queue}' on {bench.name}; this machine runs none of it (--count 0)")

    if json_result:
        output.print_data(
            {"bench": bench.name, "queue": queue, "count": new_count, "timeout": new_timeout, "applied": new_count > 0}
        )
