"""Which files in a log directory fm treats as its own.

Frappe logs through `logging.handlers.RotatingFileHandler`, which rolls `database.log` to
`database.log.1 .. .N` with no compression and no date. Those matched neither `*.log` nor fm's
own `<name>.<ts>.gz`, so they accumulated unseen: 165 MB against 42 MB of live logs on one
measured bench, with `fmx prune` reporting nothing to do.
"""

import gzip
import os
import time
from pathlib import Path

from frappe_manager.utils.prune import managed_log_bytes, plan_log_prune

OVER = 10 * 1024 * 1024


def _write(path: Path, size: int, *, age_days: float = 0) -> Path:
    path.write_bytes(b"x" * size)
    if age_days:
        stamp = time.time() - age_days * 86400
        os.utime(path, (stamp, stamp))
    return path


def _gz(path: Path, size: int) -> Path:
    with gzip.open(path, "wb") as handle:
        handle.write(b"x" * size)
    return path


def test_frappes_numbered_rotations_count_as_archives_of_their_log(tmp_path):
    """`database.log.1` is an archive of `database.log`, so retention applies to it."""
    _write(tmp_path / "database.log", 1000)
    # RotatingFileHandler shifts every archive up on each roll, so `.1` is the NEWEST and the
    # highest number the oldest. fm orders archives by mtime, which agrees with that.
    for index in range(1, 6):
        _write(tmp_path / f"database.log.{index}", 2000, age_days=index)

    plan = plan_log_prune([tmp_path], OVER, keep_archives=3)

    assert plan.drop_count == 2
    assert {p.name for p in plan.archives_to_drop} == {"database.log.4", "database.log.5"}


def test_fm_archives_and_frappe_rotations_share_one_retention(tmp_path):
    """A file rotated by both must not keep `keep_archives` of each kind."""
    _write(tmp_path / "web.log", 1000)
    _gz(tmp_path / "web.log.20261201-000000.gz", 500)
    for index in range(1, 5):
        _write(tmp_path / f"web.log.{index}", 2000, age_days=index)

    plan = plan_log_prune([tmp_path], OVER, keep_archives=3)

    assert plan.drop_count == 2


def test_a_log_named_file_that_is_not_a_rotation_is_left_alone(tmp_path):
    """`access.log.conf` is somebody's config, not an archive, and retention must skip it."""
    _write(tmp_path / "access.log", 1000)
    for index in range(1, 6):
        _write(tmp_path / f"access.log.{index}", 2000, age_days=index)
    kept = _write(tmp_path / "access.log.conf", 300, age_days=99)

    plan = plan_log_prune([tmp_path], OVER, keep_archives=3)

    assert kept not in plan.archives_to_drop
    assert plan.drop_count == 2


def test_managed_bytes_separate_what_a_prune_can_free_from_what_it_cannot(tmp_path):
    """`have` sits beside `reclaim` on one row, so it may only count files fm acts on."""
    _write(tmp_path / "worker.log", 1000)
    _write(tmp_path / "worker.log.1", 2000)
    _write(tmp_path / "core.12345", 9000)

    live, archived, unmanaged = managed_log_bytes(tmp_path)

    assert (live, archived, unmanaged) == (1000, 2000, 9000)


def test_managed_bytes_of_an_absent_directory_are_zero(tmp_path):
    """A bench that has never started has no log directory, and that is not an error."""
    assert managed_log_bytes(tmp_path / "never-created") == (0, 0, 0)
