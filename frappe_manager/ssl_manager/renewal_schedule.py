"""Reading and writing fmx's own renewal entries in the user's crontab."""

from __future__ import annotations

import os
import random
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from frappe_manager.exceptions import FrappeManagerException

# fmx finds and rewrites its own entries by matching these literals; an unmarked line belongs to
# somebody else and is never touched. Changing one strands every entry already written.
BENCH_MARKER = "# fm:ssl-renew"
STANDALONE_MARKER = "# fm:ssl-renew-standalone"
MARKERS = (BENCH_MARKER, STANDALONE_MARKER)

# Two runs twelve hours apart: a renewal that fails gets ~60 attempts inside the 30-day window
# instead of 30. certbot's own installer makes the same choice for the same reason.
RUNS_PER_DAY = 2
HOURS_APART = 12

DEFAULT_HOUR = 3

_SCHEDULE_RE = re.compile(r"^(\S+)\s+(\S+)\s+\S+\s+\S+\s+\S+\s+(.*)$")


class CrontabUnavailableError(FrappeManagerException):
    """Raised when no `crontab` binary exists on this host."""


@dataclass(frozen=True)
class ScheduleEntry:
    marker: str
    hours: tuple[int, ...]
    minute: int
    command: str

    @property
    def binary(self) -> str:
        return self.command.split()[0]

    @property
    def times(self) -> list[str]:
        return [f"{hour:02d}:{self.minute:02d}" for hour in sorted(self.hours)]


def _crontab_bin() -> str:
    found = shutil.which("crontab")
    if not found:
        raise CrontabUnavailableError("No 'crontab' command on this host, so fmx cannot schedule renewal.")
    return found


def read_crontab() -> str:
    # `crontab -l` exits 1 with "no crontab for <user>" when the user has none. That is an empty
    # crontab, not a failure, and treating it as one makes the first `enable` on a host impossible.
    result = subprocess.run([_crontab_bin(), "-l"], capture_output=True, text=True, check=False)  # noqa: S603
    if result.returncode != 0:
        if "no crontab" in (result.stderr or "").lower():
            return ""
        raise RuntimeError(f"Could not read the crontab: {(result.stderr or '').strip()}")
    return result.stdout


def write_crontab(content: str) -> None:
    body = content if (content.endswith("\n") or not content) else content + "\n"
    result = subprocess.run([_crontab_bin(), "-"], input=body, capture_output=True, text=True, check=False)  # noqa: S603
    if result.returncode != 0:
        raise RuntimeError(f"Could not write the crontab: {(result.stderr or '').strip()}")


def _parse_entry(marker: str, line: str) -> ScheduleEntry | None:
    match = _SCHEDULE_RE.match(line.strip())
    if not match:
        return None
    raw_minute, raw_hours, command = match.groups()
    try:
        minute = int(raw_minute)
        hours = tuple(int(part) for part in raw_hours.split(","))
    except ValueError:
        return None
    return ScheduleEntry(marker=marker, hours=hours, minute=minute, command=command.strip())


def read_entries(content: str | None = None) -> dict[str, ScheduleEntry]:
    lines = (read_crontab() if content is None else content).splitlines()
    entries: dict[str, ScheduleEntry] = {}
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped not in MARKERS or index + 1 >= len(lines):
            continue
        parsed = _parse_entry(stripped, lines[index + 1])
        if parsed is not None:
            entries[stripped] = parsed
    return entries


def unmarked_fmx_lines(content: str | None = None) -> list[str]:
    """Hand-written cron lines that already renew fmx certificates.

    `disable` refuses rather than removing one of these: fmx did not write it, so removing it would
    be editing somebody else's crontab entry.
    """
    lines = (read_crontab() if content is None else content).splitlines()
    marked = {index + 1 for index, line in enumerate(lines) if line.strip() in MARKERS}
    found = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if index in marked or not stripped or stripped.startswith("#"):
            continue
        if "ssl renew" in stripped:
            found.append(stripped)
    return found


def fmx_binary() -> str:
    """The absolute path cron must run.

    cron runs with a nearly empty PATH, so a bare `fmx` fails every night without ever reaching a
    log the operator reads. That is the failure this whole command exists to prevent.
    """
    argv_zero = Path(sys.argv[0])
    if argv_zero.name in {"fmx", "fm"} and argv_zero.exists():
        return str(argv_zero.resolve())
    found = shutil.which("fmx") or shutil.which("fm")
    if found:
        return str(Path(found).resolve())
    return f"{Path(sys.executable).resolve()} -m frappe_manager"


def log_path() -> Path:
    from frappe_manager import CLI_DIR

    return CLI_DIR / "logs" / "fm.log"


def build_command(binary: str, *, standalone: bool) -> str:
    args = "ssl renew all --standalone" if standalone else "ssl renew all"
    return f"{binary} {args} >> {log_path()} 2>&1"


def pick_minute() -> int:
    """A random minute, never :00.

    Every fmx host writing the same minute would reach Let's Encrypt together. acme.sh and certbot
    both randomise for this reason.
    """
    return random.randint(0, 59)  # noqa: S311


def hours_for(start_hour: int) -> tuple[int, ...]:
    return tuple(sorted((start_hour + offset * HOURS_APART) % 24 for offset in range(RUNS_PER_DAY)))


def render_entry(marker: str, hours: tuple[int, ...], minute: int, command: str) -> str:
    hour_field = ",".join(str(hour) for hour in sorted(hours))
    return f"{marker}\n{minute} {hour_field} * * * {command}"


def apply_entries(content: str, entries: list[tuple[str, tuple[int, ...], int, str]]) -> str:
    """Replace fmx's marked entries, leaving every other line exactly as it was."""
    kept: list[str] = []
    skip_next = False
    for line in content.splitlines():
        if skip_next:
            skip_next = False
            continue
        if line.strip() in MARKERS:
            skip_next = True
            continue
        kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()

    rendered = [render_entry(marker, hours, minute, command) for marker, hours, minute, command in entries]
    if not rendered:
        return "\n".join(kept) + ("\n" if kept else "")
    body = kept + ([""] if kept else []) + rendered
    return "\n".join(body) + "\n"


def binary_runs(command: str) -> bool:
    """Whether the recorded binary still exists and is executable.

    0.20.0 renamed the command, so a schedule written before an upgrade can point at a path that no
    longer exists. It would fail at 3am in silence, which is the failure this command exists to
    stop, so `status` reports it rather than claiming the schedule is healthy.
    """
    binary = command.split(maxsplit=1)[0]
    return Path(binary).is_file() and os.access(binary, os.X_OK)
