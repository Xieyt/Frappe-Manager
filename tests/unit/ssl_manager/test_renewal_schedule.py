import pytest

from frappe_manager.ssl_manager import renewal_schedule as schedule

OTHERS = "SHELL=/bin/sh\n# nightly backup\n0 5 * * * /usr/bin/backup.sh\n"
FMX_BLOCK = f"{schedule.BENCH_MARKER}\n17 3,15 * * * /opt/fmx ssl renew all >> /home/f/fm.log 2>&1\n"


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
        assert command.startswith("/opt/fmx ")

    def test_the_standalone_entry_renews_external_domains(self):
        assert schedule.build_command("/opt/fmx", standalone=True) == "/opt/fmx ssl renew external >> " + str(
            schedule.log_path()
        ) + " 2>&1"

    def test_a_recorded_binary_that_no_longer_exists_is_reported_as_broken(self):
        """An upgrade can move the binary; the failure is otherwise invisible until a cert dies."""
        assert not schedule.binary_runs("/opt/gone-after-upgrade ssl renew all")

    def test_a_binary_that_is_there_passes(self, tmp_path):
        binary = tmp_path / "fmx"
        binary.write_text("#!/bin/sh\n")
        binary.chmod(0o755)
        assert schedule.binary_runs(f"{binary} ssl renew all")
