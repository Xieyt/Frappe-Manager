from unittest.mock import MagicMock, patch

import pytest
import typer

from frappe_manager.commands.ssl import schedule_helpers
from frappe_manager.commands.ssl.schedule.disable import disable
from frappe_manager.commands.ssl.schedule.enable import enable
from frappe_manager.commands.ssl.schedule.status import status
from frappe_manager.output_manager.silent_output import SilentOutputHandler
from frappe_manager.ssl_manager import renewal_schedule as schedule

ENABLE_MODULE = "frappe_manager.commands.ssl.schedule.enable"
DISABLE_MODULE = "frappe_manager.commands.ssl.schedule.disable"
STATUS_MODULE = "frappe_manager.commands.ssl.schedule.status"
HELPERS_MODULE = "frappe_manager.commands.ssl.schedule_helpers"


def _ctx():
    ctx = MagicMock(name="ctx")
    ctx.obj = {"services": MagicMock(name="services_manager")}
    return ctx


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
        entries = schedule_helpers.wanted_entries(None, 3, 17, current="")
        assert [marker for marker, _, _, _ in entries] == [schedule.BENCH_MARKER]

    def test_a_host_with_external_domains_gets_the_second_entry_at_the_same_times(self, monkeypatch):
        external = [{"status": "issued", "certificate_type": "letsencrypt"}]
        monkeypatch.setattr(schedule_helpers, "renewable_rows", lambda _ctx: ([], external))
        monkeypatch.setattr(schedule, "fmx_binary", lambda: "/opt/fmx")
        entries = schedule_helpers.wanted_entries(None, 3, 17, current="")
        assert [marker for marker, _, _, _ in entries] == [schedule.BENCH_MARKER, schedule.STANDALONE_MARKER]
        assert {(hours, minute) for _, hours, minute, _ in entries} == {((3, 15), 17)}

    def test_an_existing_external_entry_survives_even_when_nothing_is_renewable_right_now(self, monkeypatch):
        """A swallowed read failure or every external cert turning non-renewable must rebuild the
        existing entry, not delete it: plain `enable` never removes what the operator scheduled."""
        monkeypatch.setattr(schedule_helpers, "renewable_rows", lambda _ctx: ([], []))
        monkeypatch.setattr(schedule, "fmx_binary", lambda: "/opt/fmx")
        current = schedule.render_entry(schedule.STANDALONE_MARKER, (3, 15), 17, "/opt/fmx ssl renew external") + "\n"
        entries = schedule_helpers.wanted_entries(None, 3, 17, current=current)
        assert {marker for marker, _, _, _ in entries} == {schedule.BENCH_MARKER, schedule.STANDALONE_MARKER}


@pytest.mark.unit
class TestScheduleScopeCallback:
    def test_an_unknown_scope_value_is_refused_with_exit_code_2(self):
        output = MagicMock(name="output")
        with (
            patch(f"{HELPERS_MODULE}.get_output_handler", return_value=output),
            pytest.raises(typer.Exit) as exc,
        ):
            schedule_helpers.schedule_scope_callback(_ctx(), "notexternal")
        assert exc.value.exit_code == 2


@pytest.mark.unit
class TestEnableDryRun:
    def test_dry_run_prints_the_entry_and_never_writes(self):
        output = MagicMock(name="output")
        with (
            patch(f"{ENABLE_MODULE}.get_output_handler", return_value=output),
            patch.object(schedule, "read_crontab", return_value=""),
            patch.object(schedule, "write_crontab") as write_mock,
            patch.object(schedule, "pick_minute", return_value=17),
            patch(
                f"{ENABLE_MODULE}.wanted_entries",
                return_value=[(schedule.BENCH_MARKER, (3, 15), 17, "/opt/fmx ssl renew all")],
            ),
        ):
            enable(_ctx(), dry_run=True)
        write_mock.assert_not_called()
        assert output.print.called


@pytest.mark.unit
class TestEnableChangeConfirmation:
    def _current(self):
        return schedule.render_entry(schedule.BENCH_MARKER, (3, 15), 10, "/opt/fmx ssl renew all") + "\n"

    def test_changing_the_hour_without_yes_asks_and_names_the_flag_when_declined(self):
        output = MagicMock(name="output")
        output.prompt_ask.return_value = "no"
        with (
            patch(f"{ENABLE_MODULE}.get_output_handler", return_value=output),
            patch.object(schedule, "read_crontab", return_value=self._current()),
            patch.object(schedule, "write_crontab") as write_mock,
            patch(
                f"{ENABLE_MODULE}.wanted_entries",
                return_value=[(schedule.BENCH_MARKER, (4, 16), 10, "/opt/fmx ssl renew all")],
            ),
        ):
            enable(_ctx(), at="04:00")
        write_mock.assert_not_called()
        assert output.prompt_ask.call_args.kwargs["required_flag"] == "--yes or -y"

    def test_yes_skips_the_confirmation_and_replaces_the_schedule(self):
        output = MagicMock(name="output")
        with (
            patch(f"{ENABLE_MODULE}.get_output_handler", return_value=output),
            patch.object(schedule, "read_crontab", return_value=self._current()),
            patch.object(schedule, "write_crontab") as write_mock,
            patch(
                f"{ENABLE_MODULE}.wanted_entries",
                return_value=[(schedule.BENCH_MARKER, (4, 16), 10, "/opt/fmx ssl renew all")],
            ),
        ):
            enable(_ctx(), at="04:00", yes=True)
        output.prompt_ask.assert_not_called()
        write_mock.assert_called_once()


@pytest.mark.unit
class TestDisableScenarios:
    def test_yes_removes_without_prompting(self):
        current = schedule.render_entry(schedule.BENCH_MARKER, (3, 15), 10, "/opt/fmx ssl renew all") + "\n"
        output = MagicMock(name="output")
        with (
            patch(f"{DISABLE_MODULE}.get_output_handler", return_value=output),
            patch.object(schedule, "read_crontab", return_value=current),
            patch.object(schedule, "write_crontab") as write_mock,
        ):
            disable(_ctx(), yes=True)
        output.prompt_ask.assert_not_called()
        assert schedule.read_entries(write_mock.call_args.args[0]) == {}

    def test_no_fmx_entries_but_an_unmarked_line_refuses_rather_than_touching_it(self):
        hand_written = "0 2 * * * /usr/local/bin/fmx ssl renew all\n"
        output = MagicMock(name="output")
        with (
            patch(f"{DISABLE_MODULE}.get_output_handler", return_value=output),
            patch.object(schedule, "read_crontab", return_value=hand_written),
            patch.object(schedule, "write_crontab") as write_mock,
            pytest.raises(typer.Exit) as exc,
        ):
            disable(_ctx(), yes=True)
        assert exc.value.exit_code == 1
        write_mock.assert_not_called()
        assert "did not write" in output.display_error.call_args.args[0]

    def test_nothing_scheduled_and_no_unmarked_lines_is_a_no_op(self):
        output = MagicMock(name="output")
        with (
            patch(f"{DISABLE_MODULE}.get_output_handler", return_value=output),
            patch.object(schedule, "read_crontab", return_value=""),
            patch.object(schedule, "write_crontab") as write_mock,
        ):
            disable(_ctx(), yes=True)
        write_mock.assert_not_called()


@pytest.mark.unit
class TestStatusEndToEnd:
    def test_reads_the_crontab_exactly_once(self):
        output = MagicMock(name="output")
        output.wants_structured_data = True
        with (
            patch(f"{STATUS_MODULE}.get_output_handler", return_value=output),
            patch.object(schedule, "read_crontab", return_value="") as read_mock,
            patch(f"{STATUS_MODULE}.renewable_rows", return_value=([], [])),
        ):
            status(_ctx(), json_result=True)
        read_mock.assert_called_once()

    def test_json_reports_command_missing_when_the_binary_no_longer_runs(self):
        current = schedule.render_entry(schedule.BENCH_MARKER, (3, 15), 10, "/opt/gone ssl renew all") + "\n"
        output = MagicMock(name="output")
        output.wants_structured_data = True
        with (
            patch(f"{STATUS_MODULE}.get_output_handler", return_value=output),
            patch.object(schedule, "read_crontab", return_value=current),
            patch(f"{STATUS_MODULE}.renewable_rows", return_value=([], [])),
        ):
            status(_ctx(), json_result=True)
        payload = output.print_data.call_args.args[0]
        assert payload["state"] == "command missing"

    def test_card_reports_uncovered_external_certificates_rather_than_claiming_enabled(self):
        """B: the bench entry only runs `ssl renew all`, which never touches external domains --
        a card that says `enabled` here hides certificates that renew nowhere."""
        current = schedule.render_entry(schedule.BENCH_MARKER, (3, 15), 10, "/opt/fmx ssl renew all") + "\n"
        external_rows = [{"status": "issued", "certificate_type": "letsencrypt", "days_until_expiry": 40}]
        output = MagicMock(name="output")
        output.wants_structured_data = False
        with (
            patch(f"{STATUS_MODULE}.get_output_handler", return_value=output),
            patch.object(schedule, "read_crontab", return_value=current),
            patch.object(schedule, "binary_runs", return_value=True),
            patch(f"{STATUS_MODULE}.renewable_rows", return_value=([], external_rows)),
        ):
            status(_ctx())
        card = output.print_data.call_args.args[0]
        assert card.meta == "external domains not covered"
        assert "not covered" in card.to_dict()["facts"]["external domains"]


@pytest.mark.unit
class TestOfferSchedule:
    def test_already_healthy_schedule_is_silent(self):
        current = schedule.render_entry(schedule.BENCH_MARKER, (3, 15), 10, "/opt/fmx ssl renew all") + "\n"
        output = MagicMock(name="output")
        with (
            patch(f"{HELPERS_MODULE}.get_output_handler", return_value=output),
            patch.object(schedule, "read_crontab", return_value=current),
            patch.object(schedule, "binary_runs", return_value=True),
            patch.object(schedule, "write_crontab") as write_mock,
        ):
            schedule_helpers.offer_schedule(_ctx(), yes=False)
        output.warning.assert_not_called()
        write_mock.assert_not_called()

    def test_a_broken_entry_is_offered_for_repoint_instead_of_silently_skipped(self):
        """offer_schedule used to check only `read_entries()` truthiness: an entry that exists
        but whose binary no longer runs read as 'already handled' and was never offered again."""
        current = schedule.render_entry(schedule.BENCH_MARKER, (3, 15), 10, "/opt/gone ssl renew all") + "\n"
        output = MagicMock(name="output")
        output.prompt_ask.return_value = "yes"
        with (
            patch(f"{HELPERS_MODULE}.get_output_handler", return_value=output),
            patch.object(schedule, "read_crontab", return_value=current),
            patch.object(schedule, "binary_runs", return_value=False),
            patch.object(schedule, "write_crontab") as write_mock,
            patch.object(schedule, "fmx_binary", return_value="/opt/fmx"),
            patch(f"{HELPERS_MODULE}.renewable_rows", return_value=([], [])),
        ):
            schedule_helpers.offer_schedule(_ctx(), yes=False)
        assert "no longer runs" in output.warning.call_args.args[0]
        write_mock.assert_called_once()

    def test_no_terminal_hints_instead_of_raising_or_hanging(self):
        """Replacing `sys.stdin.isatty()` with the output handler's own interactivity question
        must still degrade to a silent hint, never crash the `ssl add` command that calls this."""
        output = SilentOutputHandler()
        with (
            patch(f"{HELPERS_MODULE}.get_output_handler", return_value=output),
            patch.object(schedule, "read_crontab", return_value=""),
        ):
            schedule_helpers.offer_schedule(_ctx(), yes=False)
