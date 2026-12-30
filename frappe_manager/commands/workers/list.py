import typer
from typer_examples import example

from frappe_manager.commands import check_bench_migration_required
from frappe_manager.commands.arguments import BenchNameArgument, JsonFieldsOption, JsonResultOption, _apply_fields
from frappe_manager.commands.workers._shared import normalized_custom_workers, running_queue_names
from frappe_manager.output_manager import get_global_output_handler
from frappe_manager.site_manager.site import Bench


@example(
    "List a bench's custom worker queues",
    "{benchname}",
    detail="Each queue's declared worker count, its timeout, and whether its container is running on this machine. The built-in default, short, long and schedule queues always run and are not listed here.",
)
@example(
    "See the same rows as data",
    "{benchname} --json",
)
def list_workers(
    ctx: typer.Context,
    benchname: BenchNameArgument = None,
    json_result: JsonResultOption = False,
    fields: JsonFieldsOption = None,
):
    """
    List a bench's custom RQ queues: declared worker count, timeout, and running state

    A queue present in common_site_config.json with no running container, or a running container with no config entry, is the mismatch 'fmx workers apply' repairs.
    """
    output = get_global_output_handler()
    if json_result:
        output.set_json_results()
        _apply_fields(fields)
    check_bench_migration_required(benchname)

    services_manager = ctx.obj["services"]
    bench = Bench.get_object(benchname, services_manager, output_handler=output)

    configured = normalized_custom_workers(bench, output)
    running = running_queue_names(bench)

    rows = [
        {
            "queue": queue,
            "count": (configured[queue].get("background_workers") if queue in configured else None),
            "timeout": (configured[queue].get("timeout") if queue in configured else None),
            "running": queue in running,
            "configured": queue in configured,
        }
        for queue in sorted(set(configured) | running)
    ]

    if json_result:
        output.print_data(rows)
        return

    if not rows:
        output.data_raw(f"{bench.name} has no custom worker queues configured")
        return

    width = max(len(row["queue"]) for row in rows)
    for row in rows:
        state = "running" if row["running"] else "not running"
        if not row["configured"]:
            output.data_raw(f"{row['queue']:<{width}}  {state}  (no config entry: an orphaned container)")
            continue
        count = row["count"] if row["count"] is not None else "default"
        output.data_raw(f"{row['queue']:<{width}}  count={count}  timeout={row['timeout']}s  {state}")
