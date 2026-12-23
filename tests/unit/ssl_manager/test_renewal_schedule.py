import subprocess
import sys
from unittest.mock import patch

import pytest

from frappe_manager.ssl_manager import renewal_schedule as schedule
from frappe_manager.utils import process_lock

OTHERS = "SHELL=/bin/sh\n# nightly backup\n0 5 * * * /usr/bin/backup.sh\n"
FMX_BLOCK = f"{schedule.BENCH_MARKER}\n17 3,15 * * * /opt/fmx ssl renew all >> /home/f/fm.log 2>&1\n"


def _completed(returncode, stdout="", stderr=""):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


@pytest.mark.unit
class TestReadingWhatIsScheduled:
    def test_a_marked_entry_is_read_back_with_its_times_and_binary(self):
        entry = schedule.read_entries(OTHERS + FMX_BLOCK)[schedule.BENCH_MARKER]
        assert entry.times == ["03:17", "15:17"]
        assert entry.binary == "/opt/fmx"

    def test_a_crontab_with_no_fmx_entry_reads_as_nothing_scheduled(self):
        assert schedule.read_entries(OTHERS) == {}

    def test_a_marker_whose_next_line_is_not_a_cron_entry_is_not_reported_as_scheduled(self):
        """A truncated block must read as absent, never as a schedule with garbage times."""
        assert schedule.read_entries(f"{schedule.BENCH_MARKER}\n# someone deleted the line\n") == {}


@pytest.mark.unit
class TestReadCrontab:
    def test_an_empty_result_with_no_crontab_message_is_an_empty_crontab_not_a_failure(self):
        """The first `enable` on a host must not be refused over a plain `no crontab for X`."""
        with patch.object(schedule.subprocess, "run", return_value=_completed(1, stderr="no crontab for alok\n")):
            assert schedule.read_crontab() == ""

    def test_a_successful_run_returns_its_stdout(self):
        with patch.object(schedule.subprocess, "run", return_value=_completed(0, stdout=FMX_BLOCK)):
            assert schedule.read_crontab() == FMX_BLOCK

    def test_a_failure_that_is_not_about_a_missing_crontab_raises_a_handled_error(self):
        """`/etc/cron.deny` and similar must raise something every verb catches, not a bare
        RuntimeError that escapes as an unhandled traceback."""
        with (
            patch.object(schedule.subprocess, "run", return_value=_completed(1, stderr="permission denied\n")),
            pytest.raises(schedule.CrontabReadError),
        ):
            schedule.read_crontab()


@pytest.mark.unit
class TestWriteCrontab:
    def test_a_nonzero_exit_raises_runtime_error_naming_the_failure(self):
        with (
            patch.object(schedule.subprocess, "run", return_value=_completed(1, stderr="broken pipe\n")),
            pytest.raises(RuntimeError, match="broken pipe"),
        ):
            schedule.write_crontab("content")


@pytest.mark.unit
class TestFmxBinaryResolution:
    def test_argv_zero_named_fmx_and_present_is_used_as_is_never_resolved(self, monkeypatch, tmp_path):
        """No `.resolve()`: the shim survives a reinstall, what it currently points at does not."""
        shim = tmp_path / "fmx"
        shim.write_text("")
        monkeypatch.setattr(sys, "argv", [str(shim)])
        assert schedule.fmx_binary() == str(shim)

    def test_falls_back_to_which_when_argv_zero_is_not_fmx(self, monkeypatch):
        monkeypatch.setattr(sys, "argv", ["pytest"])
        monkeypatch.setattr(schedule.shutil, "which", lambda name: "/usr/local/bin/fmx" if name == "fmx" else None)
        assert schedule.fmx_binary() == "/usr/local/bin/fmx"

    def test_refuses_rather_than_writing_the_module_fallback_when_nothing_is_found(self, monkeypatch):
        """`<python> -m frappe_manager` can never run: `frappe_manager` has no `__main__.py`."""
        monkeypatch.setattr(sys, "argv", ["pytest"])
        monkeypatch.setattr(schedule.shutil, "which", lambda name: None)
        with pytest.raises(schedule.NoFmxBinaryError):
            schedule.fmx_binary()


@pytest.mark.unit
class TestBuildCommandIsCronSafe:
    def test_a_percent_in_a_path_is_backslash_escaped(self):
        """An unescaped `%` is rewritten by cron into a newline, truncating the command."""
        command = schedule.build_command("/home/100%-done/fmx", standalone=False)
        assert r"100\%-done" in command
        assert "100%-done" not in command.replace(r"100\%-done", "")

    def test_a_space_in_a_path_is_shell_quoted(self):
        command = schedule.build_command("/home/a b/fmx", standalone=False)
        assert "'/home/a b/fmx'" in command


@pytest.mark.unit
class TestApplyEntriesHandlesAdjacentMarkers:
    def test_two_markers_with_no_command_between_them_strands_nothing(self):
        """A marker immediately followed by another marker owns no command line; the second
        marker's OWN cron line must not be misread as the first marker's and left as a stranded
        duplicate fmx no longer owns."""
        content = f"{schedule.BENCH_MARKER}\n{schedule.STANDALONE_MARKER}\n17 3,15 * * * /opt/fmx ssl renew all\n"
        assert schedule.apply_entries(content, []) == ""

    def test_a_real_line_after_the_second_of_two_adjacent_markers_is_also_removed(self):
        content = (
            OTHERS
            + f"{schedule.BENCH_MARKER}\n{schedule.STANDALONE_MARKER}\n17 3,15 * * * /opt/fmx ssl renew external\n"
        )
        result = schedule.apply_entries(content, [])
        assert result == OTHERS


@pytest.mark.unit
class TestFmxOnlyEverTouchesItsOwnLines:
    def test_writing_a_schedule_leaves_every_other_line_exactly_as_it_was(self):
        result = schedule.apply_entries(
            OTHERS + FMX_BLOCK,
            [(schedule.BENCH_MARKER, (4, 16), 9, "/opt/fmx ssl renew all")],
        )
        assert "0 5 * * * /usr/bin/backup.sh" in result
        assert "SHELL=/bin/sh" in result
        assert "9 4,16 * * * /opt/fmx ssl renew all" in result
        assert "17 3,15" not in result

    def test_removing_the_schedule_leaves_the_rest_of_the_crontab_intact(self):
        assert schedule.apply_entries(OTHERS + FMX_BLOCK, []) == OTHERS

    def test_a_hand_written_renewal_line_is_reported_rather_than_owned(self):
        """fmx must never rewrite or remove a renewal entry it did not write."""
        hand = "0 2 * * * /usr/local/bin/fmx ssl renew all\n"
        assert schedule.unmarked_fmx_lines(hand) == [hand.strip()]
        assert schedule.unmarked_fmx_lines(FMX_BLOCK) == []


@pytest.mark.unit
class TestWhenItRuns:
    def test_the_two_daily_runs_are_twelve_hours_apart(self):
        assert schedule.hours_for(3) == (3, 15)
        assert schedule.hours_for(0) == (0, 12)

    def test_an_hour_late_in_the_day_wraps_instead_of_overflowing(self):
        assert schedule.hours_for(20) == (8, 20)

    def test_the_minute_is_not_fixed(self):
        """A fixed minute would put every fmx host on Let's Encrypt's door at the same second."""
        assert len({schedule.pick_minute() for _ in range(60)}) > 1


@pytest.mark.unit
class TestTheCommandCronRuns:
    def test_the_entry_runs_an_absolute_path(self):
        """cron's PATH is nearly empty, so a bare `fmx` fails nightly in silence."""
        command = schedule.build_command("/opt/fmx", standalone=False)
        assert " /opt/fmx ssl renew all " in f" {command} "

    def test_the_standalone_entry_renews_external_domains(self):
        command = schedule.build_command("/opt/fmx", standalone=True)
        assert command.endswith(f"/opt/fmx ssl renew external >> {schedule.log_path()} 2>&1")

    def test_a_recorded_binary_that_no_longer_exists_is_reported_as_broken(self):
        """An upgrade can move the binary; the failure is otherwise invisible until a cert dies."""
        assert not schedule.binary_runs("/opt/gone-after-upgrade ssl renew all")

    def test_a_binary_that_is_there_passes(self, tmp_path):
        binary = tmp_path / "fmx"
        binary.write_text("#!/bin/sh\n")
        binary.chmod(0o755)
        assert schedule.binary_runs(f"{binary} ssl renew all")

    def test_a_binary_that_exists_but_fails_to_run_is_reported_as_broken(self, tmp_path):
        """Existing on disk is not enough: the command must actually execute, not just resolve --
        the gap that let a pre-fix `<python> -m frappe_manager` entry read as healthy."""
        binary = tmp_path / "fmx"
        binary.write_text("#!/bin/sh\nexit 1\n")
        binary.chmod(0o755)
        assert not schedule.binary_runs(f"{binary} ssl renew all")

    def test_a_dangling_symlink_shim_is_reported_as_broken(self, tmp_path):
        """Dropping `.resolve()` keeps the shim itself in cron; a shim whose target was removed
        by a reinstall must still be caught, not reported as healthy because the shim exists."""
        shim = tmp_path / "fmx"
        shim.symlink_to(tmp_path / "moved-away")
        assert not schedule.binary_runs(f"{shim} ssl renew all")

    def test_a_legacy_module_fallback_entry_is_broken_even_though_the_interpreter_exists(self):
        """The pre-fix fallback wrote `<python> -m frappe_manager`; the interpreter existing and
        being executable is not proof the MODULE it names can run -- it cannot, since
        `frappe_manager` carries no `__main__.py`."""
        assert not schedule.binary_runs(f"{sys.executable} -m frappe_manager ssl renew all")


@pytest.mark.unit
class TestScheduleLockScope:
    def test_the_lock_is_held_for_the_whole_scope_and_released_on_exit(self):
        """Two fmx processes racing a read-modify-write must not both win: the second must wait,
        not interleave and erase the first's write."""
        with schedule.schedule_lock_scope(operation="test"):
            contender = process_lock.acquire(schedule.schedule_lock_path(), exclusive=True)
            assert contender is None

        released = process_lock.acquire(schedule.schedule_lock_path(), exclusive=True)
        assert released is not None
        released.close()


def test_the_entry_carries_a_path_that_reaches_docker():
    """fmx shells out to docker, and cron's default PATH is /usr/bin:/bin.

    MEASURED on macOS: Docker Desktop installs /usr/local/bin/docker, outside that PATH, so an
    entry without this dies nightly with "No such file or directory: 'docker'".
    """
    with patch("shutil.which", return_value="/opt/colima/bin/docker"):
        command = schedule.build_command("/usr/local/bin/fmx", standalone=False)

    assert command.startswith("PATH=")
    path_value = command.split("PATH=", 1)[1].split(" ", 1)[0].strip("'\"")
    assert "/opt/colima/bin" in path_value.split(":")
    assert "/usr/bin" in path_value.split(":")


def test_a_path_prefixed_entry_is_still_recognised_as_runnable():
    """binary_runs must read past the PATH assignment to the binary, or every entry it writes
    would report itself broken."""
    command = schedule.build_command(sys.executable, standalone=False)

    assert schedule.binary_runs(command.replace("ssl renew all", "-c pass all"))


def test_an_entry_written_before_the_path_prefix_is_still_judged_on_its_binary():
    """Entries already in an operator's crontab carry no PATH= and must not be read as broken."""
    assert not schedule.binary_runs("/gone/fmx ssl renew all >> /tmp/l 2>&1")
