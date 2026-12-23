import pytest
import typer

from frappe_manager.commands.ssl import schedule_helpers
from frappe_manager.ssl_manager import renewal_schedule as schedule


@pytest.mark.unit
class TestTheHourFlagIsADecisionNotAPermission:
    def test_an_hour_minute_time_schedules_on_that_hour(self):
        assert schedule_helpers.parse_at("04:00") == 4
        assert schedule_helpers.parse_at("23:45") == 23

    def test_a_bare_hour_works_too(self):
        assert schedule_helpers.parse_at("7") == 7

    @pytest.mark.parametrize("value", ["99", "-1", "24", "teatime", ""])
    def test_an_hour_outside_the_day_is_refused_rather_than_wrapped(self, value):
        """A silently wrapped hour would schedule renewal at a time nobody asked for."""
        with pytest.raises(typer.BadParameter):
            schedule_helpers.parse_at(value)


@pytest.mark.unit
class TestOnlyRenewableCertificatesCount:
    @pytest.mark.parametrize(
        ("row", "counted"),
        [
            ({"status": "issued", "certificate_type": "letsencrypt"}, True),
            ({"status": "issued", "certificate_type": "custom"}, False),
            ({"status": "issued", "certificate_type": "dev"}, False),
            ({"status": "none", "certificate_type": "none"}, False),
            ({"status": "not_issued", "certificate_type": "letsencrypt"}, False),
        ],
    )
    def test_an_imported_or_development_certificate_is_never_at_risk(self, row, counted):
        """fmx cannot renew either, so counting them would train an operator to ignore the warning."""
        assert schedule_helpers._is_renewable(row) is counted

    def test_the_soonest_expiry_is_the_smallest_days_left(self):
        rows = [{"days_until_expiry": 62}, {"days_until_expiry": 9}, {"days_until_expiry": None}]
        assert schedule_helpers.soonest_expiry(rows) == 9

    def test_no_certificates_means_no_soonest_expiry(self):
        assert schedule_helpers.soonest_expiry([]) is None


@pytest.mark.unit
class TestTheStandaloneEntryIsWrittenOnlyWhenItWouldRenewSomething:
    def test_a_host_with_no_external_domains_gets_one_entry(self, monkeypatch):
        monkeypatch.setattr(schedule_helpers, "renewable_rows", lambda _ctx: ([], []))
        monkeypatch.setattr(schedule, "fmx_binary", lambda: "/opt/fmx")
        entries = schedule_helpers.wanted_entries(None, 3, 17)
        assert [marker for marker, _, _, _ in entries] == [schedule.BENCH_MARKER]

    def test_a_host_with_external_domains_gets_the_second_entry_at_the_same_times(self, monkeypatch):
        external = [{"status": "issued", "certificate_type": "letsencrypt"}]
        monkeypatch.setattr(schedule_helpers, "renewable_rows", lambda _ctx: ([], external))
        monkeypatch.setattr(schedule, "fmx_binary", lambda: "/opt/fmx")
        entries = schedule_helpers.wanted_entries(None, 3, 17)
        assert [marker for marker, _, _, _ in entries] == [schedule.BENCH_MARKER, schedule.STANDALONE_MARKER]
        assert {(hours, minute) for _, hours, minute, _ in entries} == {((3, 15), 17)}
