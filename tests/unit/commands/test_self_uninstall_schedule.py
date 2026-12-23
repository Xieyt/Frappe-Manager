"""`fmx self uninstall` removes fmx's own crontab renewal entries, so a deleted host stops firing
twice a day against a path that no longer exists.
"""

from unittest.mock import MagicMock, patch

import pytest
import typer
from typer.testing import CliRunner

from frappe_manager.commands.self.uninstall import _print_plan, uninstall
from frappe_manager.ssl_manager import renewal_schedule as schedule
from frappe_manager.utils.uninstall import TeardownPlan

runner = CliRunner()


@pytest.fixture
def cli():
    test_app = typer.Typer()
    test_app.command("uninstall")(uninstall)
    return test_app


@pytest.mark.unit
def test_the_plan_names_each_marked_entry_before_removal(tmp_path):
    """A plan-first command may not remove a crontab entry it never showed."""
    output = MagicMock()
    plan = TeardownPlan(schedule=["bench renewal (03:17 and 15:17)"])

    with patch("frappe_manager.commands.self.uninstall.CLI_DIR", tmp_path):
        _print_plan(output, plan, keep_backups=False, keep_images=False)

    printed = "\n".join(str(call.args[0]) for call in output.print.call_args_list)
    assert "bench renewal (03:17 and 15:17)" in printed


def _run(cli, tmp_path, plan):
    with (
        patch("frappe_manager.commands.self.uninstall.DockerClient") as docker_cls,
        patch("frappe_manager.commands.self.uninstall.plan_teardown", return_value=plan),
        patch("frappe_manager.commands.self.uninstall.CLI_DIR", tmp_path),
    ):
        docker_cls.return_value.server_running.return_value = True
        return runner.invoke(cli, ["--yes", "--keep-backups"])


@pytest.mark.unit
def test_a_real_teardown_clears_the_marked_entries(cli, tmp_path):
    """The crontab entry outlives a deleted ~/frappe unless uninstall strips it: a real run must
    rewrite the crontab to the content `apply_entries` returns with no entries."""
    plan = TeardownPlan(schedule=["bench renewal (03:17 and 15:17)"])
    with (
        patch("frappe_manager.commands.self.uninstall.schedule.read_crontab", return_value="before\n"),
        patch("frappe_manager.commands.self.uninstall.schedule.apply_entries", return_value="after\n") as apply_entries,
        patch("frappe_manager.commands.self.uninstall.schedule.write_crontab") as write_crontab,
    ):
        result = _run(cli, tmp_path, plan)

    assert result.exit_code == 0, result.output
    apply_entries.assert_called_once_with("before\n", [])
    write_crontab.assert_called_once_with("after\n")


@pytest.mark.unit
def test_a_host_with_no_crontab_binary_is_not_a_failed_uninstall(cli, tmp_path):
    """`CrontabUnavailableError` means there is nothing to remove, not a reason to exit non-zero:
    the uninstall must finish even where cron itself was never installed."""
    plan = TeardownPlan(schedule=["bench renewal (03:17 and 15:17)"])
    with patch(
        "frappe_manager.commands.self.uninstall.schedule.read_crontab",
        side_effect=schedule.CrontabUnavailableError("no crontab command"),
    ):
        result = _run(cli, tmp_path, plan)

    assert result.exit_code == 0, result.output


@pytest.mark.unit
def test_no_schedule_entries_means_no_crontab_write(cli, tmp_path):
    """An uninstall where nothing was ever scheduled must never touch the crontab at all."""
    plan = TeardownPlan()
    with patch("frappe_manager.commands.self.uninstall.schedule.write_crontab") as write_crontab:
        result = _run(cli, tmp_path, plan)

    assert result.exit_code == 0, result.output
    write_crontab.assert_not_called()
