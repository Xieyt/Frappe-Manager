"""The deploy parks the site Frappe actually reads, and leaves its config as it found it.

Frappe merges common_site_config.json UNDER site_config.json, so a site carrying
`maintenance_mode` at all shadows anything written bench-wide. Measured on a real bench:
written bench-wide the site answered 200 right through an active maintenance window -- the
deploy believing the site was parked while it still took writes -- and written on the site it
answered 503 at once. Per site is also the honest scope: a bench serving three sites used to
park all three to deploy one.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock

from frappe_manager.site_manager.modules.deploy_orchestrator import (
    ALLOW_READS_DURING_MAINTENANCE_KEY,
    DeployOrchestrator,
)


def _orchestrator(tmp_path: Path, site_config: dict) -> tuple[DeployOrchestrator, list[str]]:
    sites = tmp_path / "workspace" / "frappe-bench" / "sites" / "shop.example.com"
    sites.mkdir(parents=True)
    (sites / "site_config.json").write_text(json.dumps(site_config))

    orchestrator = DeployOrchestrator.__new__(DeployOrchestrator)
    orchestrator.site = "shop.example.com"
    orchestrator.bench_path = tmp_path
    orchestrator.output = MagicMock()
    orchestrator.logger = MagicMock()
    orchestrator.bench = MagicMock()
    orchestrator.bench.get_common_bench_config.return_value = {}

    commands: list[str] = []

    def exec_frappe(command: str, **_kwargs):
        commands.append(command)
        return MagicMock(stdout=["FM_MAINTENANCE_CODE:503"])

    orchestrator._exec_frappe = exec_frappe
    orchestrator._reload_frappe_web = lambda: True
    orchestrator._wait_for_maintenance_state = lambda enabled: True
    orchestrator._in_progress = lambda: None
    orchestrator.set_scheduler_paused = lambda value: None
    return orchestrator, commands


def test_parking_writes_both_keys_to_the_site_not_the_bench(tmp_path):
    orchestrator, commands = _orchestrator(tmp_path, {"db_name": "x"})

    orchestrator.set_maintenance_mode(1)

    assert any("set-config maintenance_mode 1" in c for c in commands)
    assert any(f"set-config {ALLOW_READS_DURING_MAINTENANCE_KEY} 0" in c for c in commands)
    assert not any(" -g " in c for c in commands)
    orchestrator.bench.set_common_bench_config.assert_not_called()


def test_unparking_removes_what_was_never_there(tmp_path):
    orchestrator, _ = _orchestrator(tmp_path, {"db_name": "x"})

    orchestrator.set_maintenance_mode(1)
    orchestrator.set_maintenance_mode(0)

    left = json.loads((orchestrator._site_config_path()).read_text())
    assert "maintenance_mode" not in left
    assert ALLOW_READS_DURING_MAINTENANCE_KEY not in left


def test_unparking_restores_a_value_the_operator_had_set(tmp_path):
    orchestrator, commands = _orchestrator(tmp_path, {"db_name": "x", ALLOW_READS_DURING_MAINTENANCE_KEY: 1})

    orchestrator.set_maintenance_mode(1)
    orchestrator.set_maintenance_mode(0)

    assert any(f"set-config {ALLOW_READS_DURING_MAINTENANCE_KEY} 1" in c for c in commands)


def test_an_operators_own_flag_is_seen_on_the_site(tmp_path):
    orchestrator, _ = _orchestrator(tmp_path, {"db_name": "x", "maintenance_mode": 1})

    assert orchestrator.maintenance_mode_already_on() is True
