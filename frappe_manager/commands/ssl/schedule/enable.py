from typing import Annotated

import typer
from typer_examples import example

from frappe_manager.commands.ssl.helpers import get_output_handler
from frappe_manager.commands.ssl.schedule_helpers import (
    PANEL_SAFETY,
    external_entry,
    marker_for,
    parse_at,
    schedule_scope_callback,
    wanted_entries,
)
from frappe_manager.output_manager import blocks
from frappe_manager.ssl_manager import renewal_schedule as schedule
from frappe_manager.utils.callbacks import RESERVED_EXTERNAL_NAME


@example(
    "Schedule renewal with fmx choosing the time",
    "",
    detail="Twice a day, twelve hours apart, at a random minute so a thousand fmx hosts do not reach Let's Encrypt together.",
)
@example(
    "Schedule only the external domains",
    "external",
    detail="Writes or updates just the external-domain entry, leaving the bench entry (if any) untouched.",
)
@example(
    "Pick the hour yourself",
    "--at 04:00",
    detail="Schedules 04:xx and 16:xx. The minute stays fmx's to choose.",
)
@example(
    "See the crontab line without writing it",
    "--dry-run",
)
def enable(
    ctx: typer.Context,
    scope: Annotated[
        str | None,
        typer.Argument(
            metavar="(external)",
            help="Limit to the external-domain entry. Omit for the bench entry (and the external one automatically, if this host has external certificates).",
            callback=schedule_scope_callback,
        ),
    ] = None,
    at: Annotated[
        str | None,
        typer.Option("--at", help="Hour of the first daily run, written as HH:MM. fmx picks the minute."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Print the crontab entry and write nothing.", rich_help_panel=PANEL_SAFETY),
    ] = False,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Replace an existing schedule without asking.", rich_help_panel=PANEL_SAFETY),
    ] = False,
):
    """
    Schedule automatic certificate renewal on this host

    Writes one crontab entry that runs 'fmx ssl renew all' twice a day. A certificate that is not yet due is left alone, so the run costs nothing on the days nothing expires. A second entry covers external domains, and is written only when this host has any. 'external' writes or updates only that second entry, leaving the bench entry untouched.

    fmx owns only the entries it marked as its own. A renewal line you wrote by hand is never rewritten or removed.
    """

    output = get_output_handler(ctx)
    start_hour = parse_at(at) if at else schedule.DEFAULT_HOUR
    only_external = scope == RESERVED_EXTERNAL_NAME

    with schedule.schedule_lock_scope(operation="ssl schedule enable"):
        try:
            current = schedule.read_crontab()
        except (schedule.CrontabUnavailableError, schedule.CrontabReadError) as error:
            output.display_error(str(error))
            raise typer.Exit(1) from error

        existing = schedule.read_entries(current).get(marker_for(scope))
        minute = existing.minute if existing and at is None else schedule.pick_minute()
        new_times = [f"{hour:02d}:{minute:02d}" for hour in schedule.hours_for(start_hour)]

        try:
            if only_external:
                entries = [external_entry(start_hour, minute)]
                bench_existing = schedule.read_entries(current).get(schedule.BENCH_MARKER)
                if bench_existing:
                    entries.append(
                        (bench_existing.marker, bench_existing.hours, bench_existing.minute, bench_existing.command)
                    )
            else:
                entries = wanted_entries(ctx, start_hour, minute, current=current)
        except schedule.NoFmxBinaryError as error:
            output.display_error(str(error))
            raise typer.Exit(1) from error

        if dry_run:
            for marker, hours, entry_minute, command in entries:
                output.print(schedule.render_entry(marker, hours, entry_minute, command), emoji_code="")
            return

        changing = existing is not None and set(existing.hours) != set(schedule.hours_for(start_hour))
        if changing and not yes:
            output.warning(
                f"Renewal is already scheduled, {' and '.join(existing.times)}: "
                f"Changing it to {' and '.join(new_times)} replaces that entry"
            )
            choice = output.prompt_ask(
                prompt="Change it?",
                choices=["yes", "no"],
                default="no",
                required_flag="--yes or -y",
            )
            if choice != "yes":
                blocks.aborted(output, "the existing schedule is untouched")
                return

        try:
            schedule.write_crontab(schedule.apply_entries(current, entries))
        except RuntimeError as error:
            output.display_error(str(error))
            raise typer.Exit(1) from error

        if only_external:
            blocks.total(output, "scheduled", f"external domain renewal runs {' and '.join(new_times)}")
        else:
            blocks.total(output, "scheduled", f"renewal runs {' and '.join(new_times)}")
            if len(entries) > 1:
                blocks.row(output, "also", "external domains, on a second entry at the same times")
        blocks.fact(output, "output", str(schedule.log_path()))
