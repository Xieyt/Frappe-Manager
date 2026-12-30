"""`fmx workers add/update/remove/apply/list`: a bench's custom RQ queues.

What is pinned here:

* `add` refuses a queue already in common_site_config.json's `workers` key, naming `workers update`;
  `--count 0` persists a literal 0 -- which `setup_supervisor` drops before rendering, so the queue
  gets no program and no container -- and never calls the drain/regen path, so nothing is started
  here. Omitting the key instead would mean "use the bench default" and the next regeneration would
  start workers nobody asked for;
* `update` on a 0-count queue keeps it at 0 when only `--timeout` is given, and syncs when it
  leaves 0, because that pass is what removes the queue's conf and container;
* `update` refuses a queue fmx does not know about, naming `workers add`;
* `remove` drains the bench's workers BEFORE writing the config or touching compose, so a drain
  timeout would leave the queue and its containers untouched (`rq_suspended`'s own gate, mocked
  here as the single `drain_gate` call site, enforces the order);
* `--dry-run` on every mutating leaf changes nothing: no config write, no drain, no sync;
* `apply` is where `--reconfigure-workers` and its two scope flags moved: same mutual-exclusion
  guard and message, same drain-then-regenerate-and-recreate call.
"""

from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest
import typer
from typer.testing import CliRunner

from frappe_manager.commands.workers.add import add_worker
from frappe_manager.commands.workers.apply import apply_workers
from frappe_manager.commands.workers.list import list_workers
from frappe_manager.commands.workers.remove import remove_worker
from frappe_manager.commands.workers.update import update_worker

pytestmark = pytest.mark.timeout(15)

runner = CliRunner()

BENCH = "x.localhost"


@pytest.fixture
def cli(tmp_path):
    app = typer.Typer()

    @app.callback()
    def _root(ctx: typer.Context):
        ctx.obj = {"services": MagicMock(), "site": None}

    app.command("add")(add_worker)
    app.command("update")(update_worker)
    app.command("remove")(remove_worker)
    app.command("apply")(apply_workers)
    app.command("list")(list_workers)

    benches = tmp_path / "sites"
    (benches / BENCH).mkdir(parents=True)
    with patch("frappe_manager.utils.callbacks.CLI_BENCHES_DIRECTORY", benches):
        yield app


@contextmanager
def wired(module: str, *, workers: dict | None = None):
    bench = MagicMock(name="Bench")
    bench.name = BENCH
    bench.get_common_bench_config.return_value = {"workers": dict(workers or {})}

    orchestrator = MagicMock(name="DeployOrchestrator")
    orchestrator.rq_already_suspended.return_value = False

    with (
        patch(f"frappe_manager.commands.workers.{module}.check_bench_migration_required"),
        patch("frappe_manager.site_manager.site.Bench.get_object", return_value=bench),
        patch("frappe_manager.commands.workers._shared.DeployOrchestrator", return_value=orchestrator),
        patch("frappe_manager.site_manager.modules.worker_drain.drain_gate", return_value=True) as drain_gate_mock,
    ):
        yield bench, orchestrator, drain_gate_mock


class TestAdd:
    def test_refuses_an_existing_queue_naming_update(self, cli):
        with wired("add", workers={"reports": {"timeout": 60}}) as (bench, _orchestrator, _drain):
            result = runner.invoke(cli, ["add", BENCH, "reports"])

        assert result.exit_code == 2
        assert "fmx workers update" in result.output
        bench.set_common_bench_config.assert_not_called()

    def test_count_zero_writes_the_queue_and_starts_nothing(self, cli):
        with wired("add", workers={}) as (bench, _orchestrator, drain_gate_mock):
            result = runner.invoke(cli, ["add", BENCH, "reports", "--count", "0"])

        assert result.exit_code == 0, result.output
        bench.set_common_bench_config.assert_called_once_with(
            {"workers": {"reports": {"timeout": 300, "background_workers": 0}}}
        )
        bench.sync_workers_compose.assert_not_called()
        drain_gate_mock.assert_not_called()

    def test_a_positive_count_writes_and_starts_it_after_a_drain(self, cli):
        with wired("add", workers={}) as (bench, _orchestrator, drain_gate_mock):
            result = runner.invoke(cli, ["add", BENCH, "reports", "--count", "2", "--timeout", "60"])

        assert result.exit_code == 0, result.output
        bench.set_common_bench_config.assert_called_once_with(
            {"workers": {"reports": {"timeout": 60, "background_workers": 2}}}
        )
        drain_gate_mock.assert_called_once()
        bench.sync_workers_compose.assert_called_once_with(
            force_recreate=True, include_default_workers=True, include_custom_workers=True
        )

    def test_dry_run_changes_nothing(self, cli):
        with wired("add", workers={}) as (bench, _orchestrator, drain_gate_mock):
            result = runner.invoke(cli, ["add", BENCH, "reports", "--dry-run"])

        assert result.exit_code == 0, result.output
        bench.set_common_bench_config.assert_not_called()
        bench.sync_workers_compose.assert_not_called()
        drain_gate_mock.assert_not_called()


class TestUpdate:
    def test_refuses_a_missing_queue_naming_add(self, cli):
        with wired("update", workers={}) as (bench, _orchestrator, _drain):
            result = runner.invoke(cli, ["update", BENCH, "reports", "--count", "2"])

        assert result.exit_code == 2
        assert "fmx workers add" in result.output
        bench.set_common_bench_config.assert_not_called()

    def test_changes_only_the_given_field(self, cli):
        with wired("update", workers={"reports": {"timeout": 60, "background_workers": 1}}) as (
            bench,
            _orchestrator,
            _drain,
        ):
            result = runner.invoke(cli, ["update", BENCH, "reports", "--count", "3"])

        assert result.exit_code == 0, result.output
        bench.set_common_bench_config.assert_called_once_with(
            {"workers": {"reports": {"timeout": 60, "background_workers": 3}}}
        )

    def test_a_timeout_only_update_leaves_a_zero_count_at_zero(self, cli):
        """A queue this machine deliberately does not run stays that way: reading 0 as absent
        would restart it at the default count on an edit that never mentioned --count."""
        with wired("update", workers={"reports": {"timeout": 60, "background_workers": 0}}) as (
            bench,
            _orchestrator,
            drain_gate_mock,
        ):
            result = runner.invoke(cli, ["update", BENCH, "reports", "--timeout", "90"])

        assert result.exit_code == 0, result.output
        bench.set_common_bench_config.assert_called_once_with(
            {"workers": {"reports": {"timeout": 90, "background_workers": 0}}}
        )
        drain_gate_mock.assert_not_called()

    def test_dropping_to_zero_syncs_so_the_container_goes(self, cli):
        """Writing the config is not enough to stop a running queue: the regen pass is what
        removes its supervisor conf, and the conf is what the container set is derived from."""
        with wired("update", workers={"reports": {"timeout": 60, "background_workers": 2}}) as (
            bench,
            _orchestrator,
            drain_gate_mock,
        ):
            result = runner.invoke(cli, ["update", BENCH, "reports", "--count", "0"])

        assert result.exit_code == 0, result.output
        bench.set_common_bench_config.assert_called_once_with(
            {"workers": {"reports": {"timeout": 60, "background_workers": 0}}}
        )
        drain_gate_mock.assert_called_once()

    def test_no_drain_skips_the_gate_but_still_syncs(self, cli):
        """The drain wait is bounded by [workers].drain_timeout, so a bench holding a job longer
        than that could never be repaired without this; it interrupts the job instead of waiting."""
        with wired("update", workers={"reports": {"timeout": 60, "background_workers": 1}}) as (
            bench,
            _orchestrator,
            drain_gate_mock,
        ):
            result = runner.invoke(cli, ["update", BENCH, "reports", "--count", "3", "--no-drain"])

        assert result.exit_code == 0, result.output
        drain_gate_mock.assert_not_called()
        bench.sync_workers_compose.assert_called_once()

    def test_dry_run_changes_nothing(self, cli):
        with wired("update", workers={"reports": {"timeout": 60, "background_workers": 1}}) as (
            bench,
            _orchestrator,
            drain_gate_mock,
        ):
            result = runner.invoke(cli, ["update", BENCH, "reports", "--count", "3", "--dry-run"])

        assert result.exit_code == 0, result.output
        bench.set_common_bench_config.assert_not_called()
        drain_gate_mock.assert_not_called()


class TestRemove:
    def test_refuses_a_missing_queue(self, cli):
        with wired("remove", workers={}) as (bench, _orchestrator, _drain):
            result = runner.invoke(cli, ["remove", BENCH, "reports"])

        assert result.exit_code == 2
        bench.set_common_bench_config.assert_not_called()

    def test_drains_before_removing(self, cli):
        order: list[str] = []
        with wired("remove", workers={"reports": {"timeout": 60}}) as (bench, _orchestrator, drain_gate_mock):
            drain_gate_mock.side_effect = lambda *a, **k: order.append("drain") or True
            bench.set_common_bench_config.side_effect = lambda *a, **k: order.append("write")

            result = runner.invoke(cli, ["remove", BENCH, "reports"])

        assert result.exit_code == 0, result.output
        assert order == ["drain", "write"]
        bench.set_common_bench_config.assert_called_once_with({"workers": {}})
        bench.sync_workers_compose.assert_called_once_with(
            force_recreate=True, include_default_workers=True, include_custom_workers=True
        )

    def test_dry_run_changes_nothing(self, cli):
        with wired("remove", workers={"reports": {"timeout": 60}}) as (bench, _orchestrator, drain_gate_mock):
            result = runner.invoke(cli, ["remove", BENCH, "reports", "--dry-run"])

        assert result.exit_code == 0, result.output
        bench.set_common_bench_config.assert_not_called()
        bench.sync_workers_compose.assert_not_called()
        drain_gate_mock.assert_not_called()


class TestApply:
    def test_both_scopes_disabled_is_refused_with_the_moved_message(self, cli):
        with wired("apply") as (_bench, _orchestrator, _drain):
            result = runner.invoke(cli, ["apply", BENCH, "--no-include-default-workers", "--no-include-custom-workers"])

        assert result.exit_code == 2
        assert "regenerates an EMPTY worker set" in result.output

    def test_regenerates_and_recreates_after_a_drain(self, cli):
        with wired("apply") as (bench, _orchestrator, drain_gate_mock):
            result = runner.invoke(cli, ["apply", BENCH])

        assert result.exit_code == 0, result.output
        drain_gate_mock.assert_called_once()
        bench.sync_workers_compose.assert_called_once_with(
            force_recreate=True, include_default_workers=True, include_custom_workers=True
        )

    def test_scope_flags_are_forwarded(self, cli):
        with wired("apply") as (bench, _orchestrator, _drain):
            result = runner.invoke(cli, ["apply", BENCH, "--no-include-default-workers"])

        assert result.exit_code == 0, result.output
        bench.sync_workers_compose.assert_called_once_with(
            force_recreate=True, include_default_workers=False, include_custom_workers=True
        )

    def test_dry_run_changes_nothing(self, cli):
        with wired("apply") as (bench, _orchestrator, drain_gate_mock):
            result = runner.invoke(cli, ["apply", BENCH, "--dry-run"])

        assert result.exit_code == 0, result.output
        bench.sync_workers_compose.assert_not_called()
        drain_gate_mock.assert_not_called()


class TestList:
    def test_reports_declared_count_timeout_and_running_state(self, cli):
        with wired("list", workers={"reports": {"timeout": 60, "background_workers": 2}}) as (bench, _o, _d):
            bench.workers.docker_client.compose.get_all_services_status.return_value = [
                {"Service": "reports-worker", "State": "running"}
            ]
            result = runner.invoke(cli, ["list", BENCH])

        assert result.exit_code == 0, result.output
        assert "reports" in result.output
        assert "count=2" in result.output
        assert "timeout=60s" in result.output
        assert "running" in result.output

    def test_an_orphaned_container_with_no_config_entry_is_reported(self, cli):
        with wired("list", workers={}) as (bench, _o, _d):
            bench.workers.docker_client.compose.get_all_services_status.return_value = [
                {"Service": "leftover-worker", "State": "running"}
            ]
            result = runner.invoke(cli, ["list", BENCH])

        assert result.exit_code == 0, result.output
        assert "leftover" in result.output
        assert "orphaned" in result.output

    def test_only_custom_worker_services_are_read(self, cli):
        """The workers compose shares its project with the bench's own, and a queue's service
        carries a `-worker` suffix: comparing raw service names reported a live queue as stopped,
        its container as an orphan, and nginx as a worker."""
        with wired("list", workers={"reports": {"timeout": 60, "background_workers": 2}}) as (bench, _o, _d):
            bench.workers.docker_client.compose.get_all_services_status.return_value = [
                {"Service": "reports-worker", "State": "running"},
                {"Service": "nginx", "State": "running"},
                {"Service": "frappe", "State": "running"},
                {"Service": "schedule", "State": "running"},
                {"Service": "short-worker", "State": "running"},
                {"Service": "long-worker", "State": "running"},
            ]
            result = runner.invoke(cli, ["list", BENCH, "--json"])

        assert result.exit_code == 0, result.output
        assert "orphaned" not in result.output
        for not_a_queue in ("nginx", "frappe", "schedule", "short", "long"):
            assert f'"queue": "{not_a_queue}"' not in result.output
        assert '"queue": "reports"' in result.output
        assert '"running": true' in result.output
