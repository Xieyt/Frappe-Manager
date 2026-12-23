"""Facts the three `fmx ssl schedule` verbs share: what is scheduled, and what is at risk."""

from __future__ import annotations

import typer

from frappe_manager.output_manager import blocks
from frappe_manager.ssl_manager import renewal_schedule as schedule
from frappe_manager.utils.callbacks import RESERVED_EXTERNAL_NAME, resolve_bench_targets

from .bench_helpers import _bench_certificate_data
from .external_helpers import _external_certificate_rows
from .helpers import get_output_handler

PANEL_SAFETY = "Safety"


def schedule_scope_callback(ctx: typer.Context, value: str | None) -> str | None:
    """The optional `(external)` scope on `fmx ssl schedule enable/disable/status`.

    Not a bench address: these commands schedule or report on crontab entries, not a bench's own
    certificates, so the only choice is which entry -- both (the default) or just the external
    one. Named `scope`, not `address`, so it is never mistaken for the `ssl add/remove/list/renew`
    address grammar.
    """
    if not value:
        return None
    if value != RESERVED_EXTERNAL_NAME:
        output = get_output_handler(ctx)
        output.display_error(f"'{value}' is not accepted here: only 'external' or no scope is")
        raise typer.Exit(2)
    return value


def external_entry(start_hour: int, minute: int) -> tuple[str, tuple[int, ...], int, str]:
    """The one crontab entry `schedule enable external` writes: the standalone marker, written
    unconditionally because the operator asked for it by name, unlike `wanted_entries`'s bench
    run which only adds it when the host actually has external certificates."""
    binary = schedule.fmx_binary()
    hours = schedule.hours_for(start_hour)
    return (schedule.STANDALONE_MARKER, hours, minute, schedule.build_command(binary, standalone=True))


def marker_for(scope: str | None) -> str:
    """Which marker an existing entry (for minute continuity) is read from."""
    return schedule.STANDALONE_MARKER if scope == RESERVED_EXTERNAL_NAME else schedule.BENCH_MARKER


def renewable_rows(ctx: typer.Context) -> tuple[list[dict], list[dict]]:
    """Certificates fmx can actually renew, split into bench rows and external rows.

    Imported certificates and local development ones are left out: fmx never renews an imported
    certificate, and a development one is good for 397 days, so warning about either would train
    an operator to ignore the warning that matters.
    """
    output = get_output_handler(ctx)
    services_manager = ctx.obj["services"]

    bench_rows: list[dict] = []
    for benchname in resolve_bench_targets("all"):
        try:
            rows = _bench_certificate_data(ctx, benchname)
        # A bench fmx cannot read must not take the whole report down: `ssl list all` reports such
        # a bench in place rather than failing.
        except Exception:
            output.warning(f"Could not read {benchname}'s certificates, so they are not counted here")
            continue
        bench_rows.extend(row for row in rows if _is_renewable(row))

    try:
        external_rows = [row for row in _external_certificate_rows(services_manager, output) if _is_renewable(row)]
    except Exception:
        external_rows = []

    return bench_rows, external_rows


def _is_renewable(row: dict) -> bool:
    """Only Let's Encrypt certificates are renewable.

    fmx never renews an imported certificate, and a development one is good for 397 days, so
    counting either as at risk would train an operator to ignore the warning that matters.
    """
    return row.get("status") == "issued" and (row.get("certificate_type") or "") == "letsencrypt"


def soonest_expiry(rows: list[dict]) -> int | None:
    days = [row["days_until_expiry"] for row in rows if row.get("days_until_expiry") is not None]
    return min(days) if days else None


def wanted_entries(
    ctx: typer.Context, start_hour: int, minute: int, *, current: str
) -> list[tuple[str, tuple[int, ...], int, str]]:
    """The crontab entries this host should carry.

    The standalone line is added fresh only when the host actually has external-domain
    certificates, but an ALREADY-SCHEDULED one is always kept regardless of what certificates
    exist right now: a transient read failure or every external cert turning non-renewable must
    rebuild the entry, never silently drop it, since this function feeds the ordinary (no-scope)
    `enable`, which the operator never asked to remove anything with.
    """
    binary = schedule.fmx_binary()
    hours = schedule.hours_for(start_hour)
    existing_external = schedule.read_entries(current).get(schedule.STANDALONE_MARKER)
    _, external_rows = renewable_rows(ctx)

    entries = [(schedule.BENCH_MARKER, hours, minute, schedule.build_command(binary, standalone=False))]
    if external_rows or existing_external is not None:
        entries.append((schedule.STANDALONE_MARKER, hours, minute, schedule.build_command(binary, standalone=True)))
    return entries


def parse_at(value: str) -> int:
    """`--at` accepts HH:MM but schedules on the hour.

    The minute is fmx's to choose, and randomising it is what keeps a thousand hosts off Let's
    Encrypt's door at the same second.
    """
    text = value.strip()
    hour_part = text.split(":", 1)[0]
    try:
        hour = int(hour_part)
    except ValueError as error:
        raise typer.BadParameter(f"--at takes a time like 03:00, not {value!r}.") from error
    if not 0 <= hour <= 23:
        raise typer.BadParameter(f"--at takes an hour between 00 and 23, not {hour}.")
    return hour


def offer_schedule(ctx: typer.Context, *, yes: bool) -> None:
    """After a real certificate is issued, say if nothing on this host will renew it -- or if
    something is scheduled but its recorded binary no longer runs, which is the same silent
    failure wearing a schedule that looks healthy.

    This is the one moment the operator is thinking about the certificate, and 90 days later
    nothing will remind them.
    """
    output = get_output_handler(ctx)
    try:
        with schedule.schedule_lock_scope(operation="ssl schedule offer"):
            current = schedule.read_crontab()
            entries_found = schedule.read_entries(current)
            unmarked = schedule.unmarked_fmx_lines(current)
            bench_entry = entries_found.get(schedule.BENCH_MARKER)
            external_entry_existing = entries_found.get(schedule.STANDALONE_MARKER)
            broken = (bench_entry is not None and not schedule.binary_runs(bench_entry.command)) or (
                external_entry_existing is not None and not schedule.binary_runs(external_entry_existing.command)
            )

            if (entries_found or unmarked) and not broken:
                return

            if broken:
                output.warning("Certificate renewal is scheduled, but the recorded binary no longer runs")
            else:
                output.warning("Nothing on this host renews certificates; this one expires in 90 days")

            if yes:
                blocks.hint(output, "fmx ssl schedule enable", "nothing renews it otherwise")
                return

            choice = output.prompt_ask(
                prompt="Repoint the broken schedule now?" if broken else "Schedule daily renewal now?",
                choices=["yes", "no"],
                default="no",
            )
            if choice != "yes":
                blocks.hint(output, "fmx ssl schedule enable", "when you want it scheduled")
                return

            reference = bench_entry or external_entry_existing
            minute = reference.minute if reference else schedule.pick_minute()
            start_hour = reference.hours[0] if reference else schedule.DEFAULT_HOUR

            try:
                entries = wanted_entries(ctx, start_hour, minute, current=current)
                schedule.write_crontab(schedule.apply_entries(current, entries))
            except (RuntimeError, schedule.NoFmxBinaryError) as error:
                output.display_error(str(error))
                return

            times = [f"{hour:02d}:{minute:02d}" for hour in schedule.hours_for(start_hour)]
            blocks.total(output, "scheduled", f"renewal runs {' and '.join(times)}")
    except (schedule.CrontabUnavailableError, schedule.CrontabReadError, RuntimeError):
        return
