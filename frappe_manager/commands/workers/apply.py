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
from frappe_manager.commands.workers._shared import apply_workers_sync
from frappe_manager.output_manager import get_global_output_handler
from frappe_manager.site_manager.site import Bench
from frappe_manager.utils.process_lock import bench_lock

_PANEL_WORKERS = "Worker Options"


@example(
    "Repair a bench whose config lists a queue with no running container",
    "{benchname}",
    detail="fmx workers list shows the mismatch; this regenerates docker-compose.workers.yml from the config and recreates whatever changed, after a drain.",
)
@example(
    "Regenerate custom queues only, leaving the default short/long workers alone",
    "{benchname} --no-include-default-workers",
)
@bench_lock(param="benchname", operation="workers apply")
def apply_workers(
    ctx: typer.Context,
    benchname: RequiredBenchNameArgument,
    include_default_workers: Annotated[
        bool,
        typer.Option(help="Include the default short/long workers when regenerating.", rich_help_panel=_PANEL_WORKERS),
    ] = True,
    include_custom_workers: Annotated[
        bool,
        typer.Option(help="Include custom queues when regenerating.", rich_help_panel=_PANEL_WORKERS),
    ] = True,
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
    Regenerate a bench's workers compose from its config, and recreate whatever changed

    The repair for a bench whose fmx workers list shows a queue with no running container, or vice versa. Drains the existing workers first, then regenerates docker-compose.workers.yml and recreates only the services that changed.
    """
    output = get_global_output_handler()
    if json_result:
        output.set_json_results()
        _apply_fields(fields)
    if not include_default_workers and not include_custom_workers:
        raise typer.BadParameter(
            "--no-include-default-workers with --no-include-custom-workers regenerates an EMPTY worker set, "
            "which deletes docker-compose.workers.yml and leaves the bench with no workers at all: keep one "
            "of the two."
        )
    check_bench_migration_required(benchname)

    services_manager = ctx.obj["services"]
    bench = Bench.get_object(benchname, services_manager, output_handler=output)

    if dry_run:
        output.data_raw(
            f"Would regenerate and recreate {bench.name}'s workers compose "
            f"(default workers: {include_default_workers}, custom workers: {include_custom_workers})"
        )
        if json_result:
            output.print_data({"bench": bench.name, "applied": False})
        return

    apply_workers_sync(
        bench,
        output,
        action="workers apply",
        drain=drain,
        include_default_workers=include_default_workers,
        include_custom_workers=include_custom_workers,
    )
    output.effect(f"Regenerated and recreated {bench.name}'s workers compose")
    if json_result:
        output.print_data({"bench": bench.name, "applied": True})
