"""The deploy's maintenance gate reads the site's LAST answer, not its first.

A Frappe site whose root redirects -- `/` to `/web` is the common one -- answers an unfollowed
probe with a 301 forever: never the 503 that means maintenance is on, never the 200/404 that
means the site is serving. Measured on a real bench, that timed the gate out and aborted a
switch that was otherwise fine, 30 seconds after enabling maintenance and before anything
schema-level ran. So the probe follows redirects, bounded, and the matching happens on the code
the chain ends with.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

from frappe_manager.site_manager.modules.deploy_orchestrator import DeployOrchestrator


def _orchestrator(code: str, body: str = "") -> tuple[DeployOrchestrator, list[str]]:
    orchestrator = DeployOrchestrator.__new__(DeployOrchestrator)
    orchestrator.site = "shop.example.com"
    orchestrator.logger = MagicMock()
    commands: list[str] = []

    def exec_frappe(command: str, **_kwargs):
        commands.append(command)
        lines = [*body.splitlines(), f"FM_MAINTENANCE_CODE:{code}"]
        return SimpleNamespace(stdout=lines)

    orchestrator._exec_frappe = exec_frappe
    return orchestrator, commands


def test_the_probe_follows_redirects_within_a_bound():
    orchestrator, commands = _orchestrator("200")

    orchestrator._curl_maintenance_probe()

    assert "-L" in commands[0]
    assert "--max-redirs 5" in commands[0]
    assert "-H 'Host: shop.example.com'" in commands[0]


def test_a_chain_ending_in_503_reads_as_maintenance_on():
    orchestrator, _ = _orchestrator("503")

    assert orchestrator._wait_for_maintenance_state(enabled=True) is True


def test_a_chain_ending_in_200_reads_as_serving():
    orchestrator, _ = _orchestrator("200")

    assert orchestrator._wait_for_maintenance_state(enabled=False) is True


def test_a_chain_ending_in_404_reads_as_serving():
    orchestrator, _ = _orchestrator("404")

    assert orchestrator._wait_for_maintenance_state(enabled=False) is True
