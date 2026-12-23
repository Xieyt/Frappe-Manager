from typing import Annotated

import typer
from typer_examples import example

from frappe_manager.commands.ssl.helpers import get_output_handler
from frappe_manager.commands.ssl.schedule_helpers import PANEL_SAFETY, schedule_scope_callback
from frappe_manager.output_manager import blocks
from frappe_manager.ssl_manager import renewal_schedule as schedule
from frappe_manager.utils.callbacks import RESERVED_EXTERNAL_NAME


@example(
    "Stop renewing certificates automatically",
    "",
)
@example(
    "Stop renewing only the external domains",
    "external",
    detail="Removes just the external-domain entry, leaving the bench entry (if any) untouched.",
)
def disable(
    ctx: typer.Context,
    scope: Annotated[
        str | None,
        typer.Argument(
            metavar="(external)",
            help="Limit to the external-domain entry. Omit to remove everything fmx scheduled.",
            callback=schedule_scope_callback,
        ),
    ] = None,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Remove the schedule without asking.", rich_help_panel=PANEL_SAFETY),
    ] = False,
):
    """
    Stop the scheduled certificate renewal on this host

    Removes the crontab entries fmx wrote and nothing else. A renewal line someone added by hand is named and left in place: fmx did not write it, so fmx does not remove it. 'external' removes only the external-domain entry, leaving the bench entry untouched.

    Certificates keep working until they expire. Nothing renews them afterwards.
    """

    output = get_output_handler(ctx)

    with schedule.schedule_lock_scope(operation="ssl schedule disable"):
        try:
            current = schedule.read_crontab()
        except (schedule.CrontabUnavailableError, schedule.CrontabReadError) as error:
            output.display_error(str(error))
            raise typer.Exit(1) from error

        entries = schedule.read_entries(current)
        unmarked = schedule.unmarked_fmx_lines(current)

        if scope == RESERVED_EXTERNAL_NAME:
            target = entries.get(schedule.STANDALONE_MARKER)
            if target is None:
                blocks.total(output, "schedule", "external domains are not scheduled, so there is nothing to remove")
                return

            if not yes:
                when = " and ".join(target.times)
                output.warning(
                    f"External domain renewal runs {when}: removing it means those certificates expire without warning"
                )
                choice = output.prompt_ask(
                    prompt="Remove it?",
                    choices=["yes", "no"],
                    default="no",
                    required_flag="--yes or -y",
                )
                if choice != "yes":
                    blocks.aborted(output, "the schedule is untouched")
                    return

            bench_entry = entries.get(schedule.BENCH_MARKER)
            kept = (
                [(bench_entry.marker, bench_entry.hours, bench_entry.minute, bench_entry.command)]
                if bench_entry
                else []
            )
            try:
                schedule.write_crontab(schedule.apply_entries(current, kept))
            except RuntimeError as error:
                output.display_error(str(error))
                raise typer.Exit(1) from error

            blocks.total(output, "removed", "nothing renews external domain certificates on this host now")
            return

        if not entries:
            if unmarked:
                output.display_error(
                    "Nothing here was scheduled by fmx, but this crontab already renews certificates:\n  "
                    + "\n  ".join(unmarked)
                    + "\nfmx will not remove an entry it did not write; edit it with 'crontab -e'"
                )
                raise typer.Exit(1)
            blocks.total(output, "schedule", "not set, so there is nothing to remove")
            return

        if not yes:
            bench_entry = entries.get(schedule.BENCH_MARKER)
            when = " and ".join(bench_entry.times) if bench_entry else "the recorded times"
            output.warning(f"Renewal runs {when}: removing it means certificates expire without warning")
            choice = output.prompt_ask(
                prompt="Remove it?",
                choices=["yes", "no"],
                default="no",
                required_flag="--yes or -y",
            )
            if choice != "yes":
                blocks.aborted(output, "the schedule is untouched")
                return

        try:
            schedule.write_crontab(schedule.apply_entries(current, []))
        except RuntimeError as error:
            output.display_error(str(error))
            raise typer.Exit(1) from error

        blocks.total(output, "removed", "nothing renews certificates on this host now")
        if unmarked:
            output.warning("These lines are still there and were not written by fmx:\n  " + "\n  ".join(unmarked))
