"""Disk-hygiene engine shared by `fm prune` and `fm services prune`.

Three kinds of reclaimable state, one vocabulary:

- **Backup sessions**: the timestamped directories BackupManager groups one run's backups
  under (`backups/migrations/<ts>/`, `backups/workers/<ts>/`, and the host-tier equivalents).
  Ordered by directory mtime, NEVER by name: the ``DD-Mon-YY--HH-MM-SS`` format sorts by
  day-of-month lexically, so a name sort would prune the wrong sessions twelve months a year.
  A live engine-upgrade park marker (`utils.datadir_park`) protects the one session it still
  points into, past the keep count.
- **Rollback-ladder volumes**: the `<volume>-pre-upgrade/upgraded/restored-mismatch-<ts>`
  copies an engine upgrade's rollback ladder leaves on the daemon (utils/uninstall.py sweeps
  these wholesale; this module sweeps only the ones no live park marker still names).
- **Log rotation**: gzip-copy then TRUNCATE IN PLACE. The writing processes (gunicorn,
  workers, nginx) hold their log files open and never reopen them, so renaming a file out
  from under them silently stops the logging -- the same reason the documented logrotate
  config mandates ``copytruncate``. Archives are `<name>.<ts>.gz` beside the live file,
  kept to a count, oldest deleted first.
- Nothing here decides WHEN to run: cleanup is command-triggered only (`fm prune`,
  `fm services prune`), never a side effect of another operation. Migrations print a
  size-aware hint instead of pruning.

Every function is dry-run capable and returns what it did (or would do) with sizes, so the
commands can report before-the-fact and deletions are never silent.
"""

import gzip
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([KMGT]?)B?\s*$", re.IGNORECASE)
_SIZE_UNITS = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}


def parse_size(text: str) -> int:
    """`'10M'` -> bytes. Accepts bare bytes, K/M/G/T suffixes, optional trailing B."""
    match = _SIZE_RE.match(str(text))
    if not match:
        raise ValueError(f"Not a size: {text!r} (expected e.g. '500K', '10M', '1G')")
    number, unit = match.groups()
    return int(float(number) * _SIZE_UNITS[unit.upper()])


def format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def dir_size(path: Path) -> int:
    """Recursive byte size; missing paths and races read as 0."""
    total = 0
    try:
        for entry in path.rglob("*"):
            try:
                if entry.is_file() and not entry.is_symlink():
                    total += entry.stat().st_size
            except OSError:
                continue
    except OSError:
        return total
    return total



@dataclass
class SessionPrune:
    """One backups root's plan/result: the stale session dirs beyond the newest ``keep``, and
    any of those a live park marker still needs (``protected``), which survive the sweep too."""

    root: Path
    kept: int
    stale: list[Path]  # oldest first
    size: int  # bytes across all stale sessions
    protected: list[Path] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.stale)


def stale_sessions(root: Path, keep: int) -> list[Path]:
    """Session dirs under ``root`` beyond the newest ``keep``, oldest first, by mtime.

    Only directories are sessions; stray files neither consume a keep slot nor get deleted.
    """
    if not root.is_dir():
        return []
    sessions = [p for p in root.iterdir() if p.is_dir()]
    sessions.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return list(reversed(sessions[keep:]))


def _names_run(candidate: str, protect: str) -> bool:
    """True when `protect` (a live park marker's `parked_to`) names the SAME run `candidate`
    belongs to: an exact path segment (the datadir-tier shape, a real path through the session
    directory) or a `-<candidate>` suffix (the volume-tier shape, `<volume>-<stage>-<ts>`, no
    path at all). A bare substring check would also fire on a session whose short name happens
    to appear inside an unrelated path component (a temp-dir name, another session's name).
    """
    return candidate in Path(protect).parts or protect.endswith(f"-{candidate}")


def plan_session_prune(root: Path, keep: int, *, protect: str | None = None) -> SessionPrune:
    candidates = stale_sessions(root, keep)
    stale, protected = [], []
    for session in candidates:
        # A live park marker's `parked_to` embeds the migration run's timestamp, which is
        # exactly this session directory's name -- so a session the marker still points into
        # survives past the keep count instead of deleting the one copy a rollback needs.
        if protect and _names_run(session.name, protect):
            protected.append(session)
        else:
            stale.append(session)
    kept = 0
    if root.is_dir():
        kept = sum(1 for p in root.iterdir() if p.is_dir()) - len(stale)
    return SessionPrune(root=root, kept=kept, stale=stale, protected=protected, size=sum(dir_size(p) for p in stale))


def execute_session_prune(plan: SessionPrune) -> tuple[int, list[Path]]:
    """Delete every stale session; return (bytes reclaimed, sessions that would not go).

    Each session's size is measured before its delete and only counted toward the total when
    the delete actually took: ``shutil.rmtree(ignore_errors=True)`` swallows its own failures,
    so checking the path afterward is the only way to tell a removed session from one still
    sitting there (permissions, a file still open, ...).
    """
    reclaimed = 0
    failed: list[Path] = []
    for stale in plan.stale:
        size = dir_size(stale)
        shutil.rmtree(stale, ignore_errors=True)
        if stale.exists():
            failed.append(stale)
        else:
            reclaimed += size
    return reclaimed, failed

# The pair utils/uninstall.py's GLOBAL_VOLUMES names -- duplicated rather than imported so the
# two modules don't import each other (uninstall.py already imports dir_size from here).
ROLLBACK_VOLUME_BASES = ("fm-mariadb-data", "fm-postgres-data")
ROLLBACK_VOLUME_STAGES = ("pre-upgrade", "upgraded", "restored-mismatch")
_ROLLBACK_VOLUME_RE = re.compile(
    rf"^(?:{'|'.join(re.escape(b) for b in ROLLBACK_VOLUME_BASES)})-"
    rf"(?:{'|'.join(ROLLBACK_VOLUME_STAGES)})-(.+)$"
)


def rollback_volume_timestamp(name: str) -> str | None:
    """``None`` unless ``name`` is one of migrate_1_0_0.py's engine-upgrade rollback volumes, in
    which case the run-identifying suffix after ``<volume>-<stage>-`` -- the same string a live
    park marker's ``parked_to`` embeds, which is what lets a sweep and the marker agree on which
    run a volume belongs to without either tracking run identity explicitly.
    """
    match = _ROLLBACK_VOLUME_RE.match(name)
    return match.group(1) if match else None


@dataclass
class RollbackVolumePrune:
    stale: list[str]
    protected: list[str]


def plan_rollback_volume_prune(volumes: list[str], *, protect: str | None = None) -> RollbackVolumePrune:
    """No ``keep N`` here, unlike a backup session: an engine upgrade makes at most one set of
    these volumes, so once nothing protects one the upgrade it was for is already resolved.
    ``protect`` is a live park marker's raw ``parked_to`` (``utils.datadir_park.read_marker``),
    or ``None`` when nothing on this host claims to be mid-rollback -- in which case every match
    is stale.
    """
    stale, protected = [], []
    for name in volumes:
        timestamp = rollback_volume_timestamp(name)
        if timestamp is None:
            continue
        if protect and _names_run(timestamp, protect):
            protected.append(name)
        else:
            stale.append(name)
    return RollbackVolumePrune(stale=sorted(stale), protected=sorted(protected))



@dataclass
class LogRotation:
    """One live log file's plan/result."""

    path: Path
    size: int
    archives_to_drop: list[Path] = field(default_factory=list)


@dataclass
class LogPrune:
    """A whole run's log plan: files to rotate plus stale archives of already-small files."""

    rotations: list[LogRotation] = field(default_factory=list)
    # Archives beyond keep for files NOT being rotated this run (they were rotated before).
    archives_to_drop: list[Path] = field(default_factory=list)

    @property
    def rotate_size(self) -> int:
        return sum(r.size for r in self.rotations)

    @property
    def drop_count(self) -> int:
        return len(self.archives_to_drop) + sum(len(r.archives_to_drop) for r in self.rotations)

    @property
    def drop_size(self) -> int:
        """Bytes the dropped archives free. Separate from `rotate_size`, which counts the LIVE
        files being archived: those shrink rather than disappear, so summing only that reported
        "~0 B reclaimed" for a run whose whole job was deleting old archives."""
        return sum(p.stat().st_size for p in self._all_drops() if p.exists())

    def _all_drops(self) -> list[Path]:
        return [*self.archives_to_drop, *(a for r in self.rotations for a in r.archives_to_drop)]


# Frappe logs through `logging.handlers.RotatingFileHandler` (frappe/utils/logger.py), which
# rolls `database.log` to `database.log.1 .. .N` with no compression and no date. Those are
# archives of the same file by any reading, but they match neither `*.log` nor fm's own
# `<name>.<ts>.gz`, so a bench accumulated them unseen: 165 MB against 42 MB of live logs on
# one measured host, with `fmx prune` reporting nothing to do.
_NUMBERED_ROTATION = re.compile(r"\.[0-9]+$")


def _archives_of(log_file: Path) -> list[Path]:
    """This file's rotation archives, fm's own and Frappe's, newest first by mtime."""
    archives = [
        p
        for p in log_file.parent.glob(f"{log_file.name}.*")
        if p.is_file() and (p.name.endswith(".gz") or _NUMBERED_ROTATION.search(p.name))
    ]
    archives.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return archives


def plan_log_prune(log_dirs: list[Path], over_bytes: int, keep_archives: int) -> LogPrune:
    """Plan rotation for every ``*.log`` in ``log_dirs`` larger than ``over_bytes``.

    Archive retention counts the archive ABOUT to be created: a file being rotated with
    ``keep_archives`` existing archives drops its oldest so the total stays at the limit.
    """
    plan = LogPrune()
    for log_dir in log_dirs:
        if not log_dir.is_dir():
            continue
        for log_file in sorted(log_dir.glob("*.log")):
            if log_file.is_symlink() or not log_file.is_file():
                continue
            archives = _archives_of(log_file)
            size = log_file.stat().st_size
            if size > over_bytes:
                # The new archive takes one slot.
                overflow = archives[max(keep_archives - 1, 0) :]
                plan.rotations.append(LogRotation(path=log_file, size=size, archives_to_drop=list(reversed(overflow))))
            elif len(archives) > keep_archives:
                plan.archives_to_drop.extend(reversed(archives[keep_archives:]))
    return plan


def execute_log_prune(plan: LogPrune) -> tuple[int, list[Path]]:
    """Rotate and trim; return (bytes reclaimed by dropped archives, archives that would not go).

    gzip-copy + in-place truncate, never rename: see the module docstring. The live file's own
    bytes are archived, not freed, so only the archives this run actually drops count toward the
    total -- a failed unlink must not be reported as space back.
    """
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    reclaimed = 0
    failed: list[Path] = []

    def _drop(old: Path) -> None:
        nonlocal reclaimed
        size = old.stat().st_size if old.exists() else 0
        try:
            old.unlink(missing_ok=True)
        except OSError:
            failed.append(old)
            return
        if old.exists():
            failed.append(old)
        else:
            reclaimed += size

    for rotation in plan.rotations:
        archive = rotation.path.parent / f"{rotation.path.name}.{stamp}.gz"
        with rotation.path.open("rb") as plain, gzip.open(archive, "wb") as compressed:
            shutil.copyfileobj(plain, compressed)
        # Truncate the SAME inode the writers hold open; a rename would orphan their fd.
        with rotation.path.open("r+b") as live:
            live.truncate(0)
        for old in rotation.archives_to_drop:
            _drop(old)
    for old in plan.archives_to_drop:
        _drop(old)

    return reclaimed, failed



def host_prune_settings():
    """The host `[prune]` table, for callers with no FMConfigManager in hand (the bench
    info card). Falls back to the model defaults when the file is unreadable, because a
    status row must never be the thing that breaks `fm info`."""
    from frappe_manager.metadata_manager import FMConfigManager, FMPruneConfig

    try:
        return FMConfigManager.import_from_toml().prune
    except Exception:
        return FMPruneConfig()


@dataclass
class DiskRow:
    """``have``/``reclaim`` of ``None`` render as a dash: the releases row counts images, whose
    bytes only docker knows, and an info card may never call docker."""

    label: str
    have: int | None
    reclaim: int | None
    limit: str
    detail: str
    approximate: bool = False


def managed_log_bytes(log_dir: Path) -> tuple[int, int, int]:
    """``(live bytes, archive bytes, unmanaged bytes)`` for one log directory.

    `have` must be comparable to `reclaim` on the same row, so it counts only what a prune can
    act on: the `*.log` files and their archives. Anything else in the directory is reported
    separately rather than folded into a total that implies fm could free it.
    """
    if not log_dir.is_dir():
        return 0, 0, 0
    live = archived = 0
    for log_file in log_dir.glob("*.log"):
        if log_file.is_symlink() or not log_file.is_file():
            continue
        live += log_file.stat().st_size
        archived += sum(a.stat().st_size for a in _archives_of(log_file))
    unmanaged = dir_size(log_dir) - live - archived
    return live, archived, max(unmanaged, 0)


def summarize_disk_rows(
    *,
    session_roots: list[Path],
    log_dirs: list[tuple[str, Path]],
    keep_sessions: int,
    keep_archives: int,
    over_bytes: int,
    releases_beyond: int | None = None,
    keep_releases: int | None = None,
) -> tuple[list[DiskRow], bool]:
    """``(rows, actionable)`` for the info cards' `disk` section, shaped like `docker system df`:
    what the directory holds against what a prune would free.

    Pure stats and globs -- no docker, no deletion, cheap enough for every `fm info`. Every row
    is emitted whether or not it has work, so a clean row reads as a check performed rather than
    one skipped. The caller labels the log directories and appends the command.
    """
    rows: list[DiskRow] = []

    backups_have = 0
    stale_count = 0
    stale_size = 0
    kept = 0
    for root in session_roots:
        plan = plan_session_prune(root, keep_sessions)
        backups_have += dir_size(root) if root.is_dir() else 0
        stale_count += plan.count
        stale_size += plan.size
        kept += plan.kept

    total = kept + stale_count
    rows.append(
        DiskRow(
            label="db backups",
            have=backups_have,
            reclaim=stale_size or None,
            limit=f"{keep_sessions} kept",
            detail=f"{total} taken before upgrades",
        )
    )

    unmanaged_total = 0
    for label, log_dir in log_dirs:
        plan = plan_log_prune([log_dir], over_bytes, keep_archives)
        live, archived, unmanaged = managed_log_bytes(log_dir)
        unmanaged_total += unmanaged
        # Zero-byte files are not candidates for "biggest": a bench that has started but logged
        # nothing has a dozen of them, and naming an arbitrary one reads as a finding.
        sized = [p for p in log_dir.glob("*.log") if p.is_file() and p.stat().st_size]
        biggest = max(sized, key=lambda p: p.stat().st_size, default=None)
        # A rotation gzips the live file and truncates it in place, so its bytes shrink rather
        # than vanish -- `execute_log_prune` deliberately counts none of them, since a failed
        # unlink must not read as space back. The row still shows them, flagged approximate: a
        # 619 MB log dir whose reclaim column reads "-" tells an operator not to bother, when a
        # prune would in fact return most of it.
        if plan.rotations:
            detail = (
                f"{plan.rotations[0].path.name} compressed"
                if len(plan.rotations) == 1
                else f"{len(plan.rotations)} compressed"
            )
        elif plan.drop_count:
            # Archives gzip to a fraction of the text they hold, so this row's `have` stays
            # small while the thing being deleted is the whole of it. Naming the live file
            # here would point at the one file the prune does NOT touch.
            noun = "archive" if plan.drop_count == 1 else "archives"
            detail = f"{plan.drop_count} old {noun}"
        elif biggest:
            detail = f"biggest {format_size(biggest.stat().st_size)}"
        else:
            detail = "no log files"
        if sized:
            detail = f"{len(sized)} {'file' if len(sized) == 1 else 'files'}, {detail}"
        rows.append(
            DiskRow(
                label=label,
                have=live + archived,
                reclaim=(plan.drop_size + plan.rotate_size) or None,
                limit=f"{format_size(over_bytes)}/file",
                detail=detail,
                approximate=bool(plan.rotations),
            )
        )

    # A stray byte or two is not a disk concern, and a row for it reads as a finding.
    if unmanaged_total >= 1024 * 1024:
        rows.append(
            DiskRow(
                label="not managed",
                have=unmanaged_total,
                reclaim=None,
                limit="",
                detail="in the log dirs, left alone",
            )
        )

    if releases_beyond is not None and keep_releases is not None:
        # An image release IS a docker image, and only docker knows what one costs; an info card
        # may never call docker. So this row carries a count and admits to no bytes.
        rows.append(
            DiskRow(
                label="releases",
                have=None,
                reclaim=None,
                limit=f"{keep_releases} kept",
                detail=f"{releases_beyond} beyond keep" if releases_beyond else "all within keep",
            )
        )

    return rows, any(row.reclaim for row in rows) or bool(releases_beyond)


_HAVE_COL = 9
_RECLAIM_COL = 11
_LIMIT_COL = 14


def disk_rows_as_facts(rows: list[DiskRow]) -> list[tuple[str, str]]:
    """``(label, value)`` pairs for a card's `disk` section. Columns are padded to the widest
    size `format_size` can print rather than to the widest value present, so two benches on the
    same screen line up instead of each sizing its own columns."""
    header = f"{'have':>{_HAVE_COL}}{'reclaim':>{_RECLAIM_COL}}{'limit':>{_LIMIT_COL}}"
    facts = [("what", f"[fm.muted]{header}[/fm.muted]")]
    for row in rows:
        have = format_size(row.have) if row.have is not None else "-"
        if row.reclaim:
            size = ("~" if row.approximate else "") + format_size(row.reclaim)
            reclaim = f"[fm.warn]{size:>{_RECLAIM_COL}}[/fm.warn]"
        else:
            reclaim = f"[fm.muted]{'-':>{_RECLAIM_COL}}[/fm.muted]"
        limit = f"[fm.muted]{row.limit:>{_LIMIT_COL}}[/fm.muted]"
        facts.append((row.label, f"{have:>{_HAVE_COL}}{reclaim}{limit}  [fm.muted]{row.detail}[/fm.muted]"))
    return facts
