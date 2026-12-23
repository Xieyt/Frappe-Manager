import typer
from typer_examples import example

from frappe_manager.commands.arguments import JsonFieldsOption, JsonResultOption, _apply_fields
from frappe_manager.commands.ssl.helpers import get_output_handler
from frappe_manager.commands.ssl.schedule_helpers import renewable_rows, soonest_expiry
from frappe_manager.output_manager import railcard
from frappe_manager.ssl_manager import renewal_schedule as schedule


@example(
    "Check whether anything renews certificates on this host",
    "",
)
@example(
    "Read it from a script",
    "--json",
    detail="Reports state, the times it runs, the command it runs, and how many certificates are at risk.",
)
def status(
    ctx: typer.Context,
    json_result: JsonResultOption = False,
    fields: JsonFieldsOption = None,
):
    """
    Show whether certificate renewal is scheduled on this host

    Reads the crontab itself rather than fmx's own config, so an entry someone edited or deleted by hand is reported as it actually is.

    A schedule whose recorded binary no longer exists is reported as broken rather than enabled: that is the silent 3am failure this command exists to catch.
    """

    output = get_output_handler(ctx)
    if json_result:
        output.set_json_results()
        _apply_fields(fields)

    try:
        entries = schedule.read_entries()
        unmarked = schedule.unmarked_fmx_lines()
    except schedule.CrontabUnavailableError as error:
        output.display_error(str(error))
        raise typer.Exit(1) from error

    bench_rows, external_rows = renewable_rows(ctx)
    at_risk = bench_rows + external_rows
    soonest = soonest_expiry(at_risk)

    bench_entry = entries.get(schedule.BENCH_MARKER)
    broken = bench_entry is not None and not schedule.binary_runs(bench_entry.command)
    state = "not scheduled" if bench_entry is None else ("command missing" if broken else "enabled")

    if output.wants_structured_data:
        output.print_data(
            {
                "state": state,
                "times": bench_entry.times if bench_entry else [],
                "command": bench_entry.command if bench_entry else None,
                "standalone": schedule.STANDALONE_MARKER in entries,
                "renewable_certificates": len(at_risk),
                "soonest_expiry_days": soonest,
                "unmarked_entries": unmarked,
            }
        )
        return

    card = railcard.Card("ssl renewal schedule", state, active=state == "enabled")
    if bench_entry is not None:
        card.fact("runs", " and ".join(bench_entry.times))
        card.fact("command", bench_entry.command.split(" >>")[0])
        if schedule.STANDALONE_MARKER in entries:
            card.fact("external domains", "renewed by a second entry")
        if broken:
            card.fact("problem", f"{bench_entry.binary} is not there any more, so nothing renews")
            card.fact("fix", "fmx ssl schedule enable")
    else:
        if at_risk:
            soonest_text = f", soonest expires in {soonest} days" if soonest is not None else ""
            card.fact("at risk", f"{len(at_risk)} certificates{soonest_text}")
        else:
            card.fact("at risk", "no renewable certificates on this host yet")
        card.fact("fix", "fmx ssl schedule enable")

    if unmarked:
        card.section("not written by fmx")
        for line in unmarked:
            card.fact("entry", line)

    output.print_data(card)
