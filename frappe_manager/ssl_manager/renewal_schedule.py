"""Reading and writing fmx's own renewal entries in the user's crontab."""

from __future__ import annotations

import contextlib
import os
import random
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from frappe_manager.exceptions import FrappeManagerException
from frappe_manager.utils import process_lock

if TYPE_CHECKING:
    from collections.abc import Iterator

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


class CrontabReadError(FrappeManagerException):
    """Raised when `crontab -l` fails for a reason other than having no crontab yet (e.g.
    `/etc/cron.deny`): every verb must report this, not let it surface as a traceback."""


class NoFmxBinaryError(FrappeManagerException):
    """Raised when fmx cannot find a binary cron could run. The old fallback,
    `<python> -m frappe_manager`, can never run: `frappe_manager` has no `__main__.py`, so writing
    it produced a crontab entry that fails silently every night."""


@dataclass(frozen=True)
class ScheduleEntry:
    marker: str
    hours: tuple[int, ...]
    minute: int
    command: str

    @property
    def binary(self) -> str:
        try:
            tokens = shlex.split(self.command)
        except ValueError:
            tokens = self.command.split()
        return tokens[0] if tokens else self.command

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
        raise CrontabReadError(f"Could not read the crontab: {(result.stderr or '').strip()}")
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
    """The path cron must run, returned AS FOUND and never `.resolve()`d: `~/.local/bin/fmx` is
    the stable interface a reinstall keeps pointing at, while what it currently resolves to (e.g.
    a uv tool shim's target) moves on every reinstall and would silently break the crontab entry.

    cron runs with a nearly empty PATH, so a bare `fmx` fails every night without ever reaching a
    log the operator reads. That is the failure this whole command exists to prevent.
    """
    argv_zero = Path(sys.argv[0])
    if argv_zero.name in {"fmx", "fm"} and argv_zero.exists():
        return str(argv_zero)
    found = shutil.which("fmx") or shutil.which("fm")
    if found:
        return found
    raise NoFmxBinaryError(
        "No installed 'fmx' (or 'fm') binary found on PATH, so there is nothing cron could run. "
        "Install fmx so it is on PATH (e.g. 'uv tool install frappe-manager') and retry."
    )


def log_path() -> Path:
    from frappe_manager import CLI_DIR

    return CLI_DIR / "logs" / "fm.log"


def _quote_for_cron(value: str) -> str:
    """Shell-quotes `value` and backslash-escapes a literal `%`. cron rewrites an unescaped `%` in
    the raw crontab line into a newline (everything after it becomes the command's stdin) BEFORE
    the shell ever sees the line, so the `%` escape must happen first and survive shell quoting."""
    return shlex.quote(value.replace("%", r"\%"))


def cron_path() -> str:
    """PATH for the entry, covering the directory `docker` is in right now.

    An absolute path to fmx is not enough: fmx shells out to `docker`, and cron's default PATH is
    `/usr/bin:/bin`. MEASURED: Docker Desktop installs `/usr/local/bin/docker`, outside that, so
    without this the renewal dies every night with "No such file or directory: 'docker'" -- the
    silent 3am failure this command exists to prevent. Linux packages land in `/usr/bin` and never
    noticed.
    """
    dirs = ["/usr/local/bin", "/usr/bin", "/bin"]
    docker = shutil.which("docker")
    if docker:
        found = str(Path(docker).parent)
        if found not in dirs:
            dirs.insert(0, found)
    return ":".join(dirs)


def build_command(binary: str, *, standalone: bool) -> str:
    args = "ssl renew external" if standalone else "ssl renew all"
    return (
        f"PATH={_quote_for_cron(cron_path())} "
        f"{_quote_for_cron(binary)} {args} >> {_quote_for_cron(str(log_path()))} 2>&1"
    )


def pick_minute() -> int:
    """A random minute across the full hour, spreading renewal load across hosts so a thousand
    fmx installs do not all reach Let's Encrypt in the same second; :00 is not special, just one
    of sixty equally likely choices."""
    return random.randint(0, 59)  # noqa: S311


def hours_for(start_hour: int) -> tuple[int, ...]:
    return tuple(sorted((start_hour + offset * HOURS_APART) % 24 for offset in range(RUNS_PER_DAY)))


def render_entry(marker: str, hours: tuple[int, ...], minute: int, command: str) -> str:
    hour_field = ",".join(str(hour) for hour in sorted(hours))
    return f"{marker}\n{minute} {hour_field} * * * {command}"


def apply_entries(content: str, entries: list[tuple[str, tuple[int, ...], int, str]]) -> str:
    """Replace fmx's marked entries, leaving every other line exactly as it was."""
    lines = content.splitlines()
    kept: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.strip() in MARKERS:
            # A marker followed by another marker owns no command line of its own: only a
            # non-marker line underneath a marker is that entry's cron line to drop with it.
            index += 2 if index + 1 < len(lines) and lines[index + 1].strip() not in MARKERS else 1
            continue
        kept.append(line)
        index += 1
    while kept and not kept[-1].strip():
        kept.pop()

    rendered = [render_entry(marker, hours, minute, command) for marker, hours, minute, command in entries]
    if not rendered:
        return "\n".join(kept) + ("\n" if kept else "")
    body = kept + ([""] if kept else []) + rendered
    return "\n".join(body) + "\n"


def binary_runs(command: str) -> bool:
    """Whether the recorded command still runs, not merely whether its first word exists on
    disk: a pre-fix `<python> -m frappe_manager` entry has a real, executable first word (the
    interpreter) yet can never run, since `frappe_manager` carries no `__main__.py`. A dangling
    symlink shim is caught by `Path.is_file()` itself, which follows the link and reports False
    when the target is gone.

    0.20.0 renamed the command, so a schedule written before an upgrade can point at a path that no
    longer exists. It would fail at 3am in silence, which is the failure this command exists to
    stop, so `status` reports it rather than claiming the schedule is healthy.
    """
    executable_part = command.split(" >> ", 1)[0]
    try:
        tokens = shlex.split(executable_part)
    except ValueError:
        return False
    # `build_command` prefixes `PATH=...` so the entry can reach `docker`; an entry written before
    # that carries none. Either way the assignment is the shell's, not the binary's.
    while tokens and "=" in tokens[0] and not tokens[0].startswith("/"):
        tokens = tokens[1:]
    # The last three tokens are always `ssl renew all`/`ssl renew external` (build_command);
    # everything before them is the recorded binary -- one token normally, several for a legacy
    # `<python> -m frappe_manager` entry written before this fix.
    if len(tokens) < 4:
        return False
    binary_tokens = tokens[:-3]
    executable = binary_tokens[0]
    if not (Path(executable).is_file() and os.access(executable, os.X_OK)):
        return False
    try:
        probe = subprocess.run([*binary_tokens, "--help"], capture_output=True, check=False, timeout=5)  # noqa: S603
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0


def schedule_lock_path() -> Path:
    return process_lock.LOCKS_DIR / "ssl-schedule.lock"


@contextlib.contextmanager
def schedule_lock_scope(*, operation: str) -> Iterator[None]:
    """Serializes a crontab read-modify-write across fmx processes: without this, two processes
    both reading the same crontab and writing back race, and the second write silently erases
    whatever the first just added."""
    handle = process_lock.acquire(schedule_lock_path(), exclusive=True, holder=operation, blocking=True)
    if handle is None:
        raise RuntimeError(f"Could not grip the ssl schedule lock for {operation!r}")
    try:
        yield
    finally:
        handle.close()
