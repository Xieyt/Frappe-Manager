"""--rewrite-site-name turns the copied database's own hostname into the target's."""

from pathlib import Path
from unittest.mock import MagicMock

from frappe_manager.site_manager.modules.site_seed import _REWRITE_SCRIPT, _rewrite_site_name


def _bench(tmp_path: Path):
    bench = MagicMock()
    bench.path = tmp_path
    bench.app_manager._container_run.return_value = MagicMock(combined=["REWROTE 42 rows across 3 tables"])
    return bench


def test_the_script_runs_in_the_target_with_both_names(tmp_path):
    """The container is told which site to open and which name to replace with which."""
    bench = _bench(tmp_path)

    _rewrite_site_name(bench, "qa.example.com", "tmpl.example.com", MagicMock())

    command = bench.app_manager._container_run.call_args.args[0]
    assert command.endswith("qa.example.com tmpl.example.com qa.example.com")
    assert "env/bin/python" in command


def test_the_script_is_removed_afterwards(tmp_path):
    """It is written into a bench workspace anyone with that directory can read."""
    bench = _bench(tmp_path)
    written = {}

    def capture(command, **kwargs):
        path = Path(command.split()[1])
        written["body"] = (tmp_path / "workspace" / path.relative_to("/workspace")).read_text()
        return MagicMock(combined=[])

    bench.app_manager._container_run.side_effect = capture

    _rewrite_site_name(bench, "qa.example.com", "tmpl.example.com", MagicMock())

    assert written["body"] == _REWRITE_SCRIPT
    assert not list(tmp_path.rglob("rewrite-site-name.py"))


def test_a_failure_warns_and_keeps_the_copy(tmp_path):
    """The data is already in place, so a failed rewrite is reported, never raised."""
    bench = _bench(tmp_path)
    bench.app_manager._container_run.side_effect = RuntimeError("container gone")
    output = MagicMock()

    _rewrite_site_name(bench, "qa.example.com", "tmpl.example.com", output)

    output.warning.assert_called_once()
    assert "still name 'tmpl.example.com'" in output.warning.call_args.args[0]
    assert not list(tmp_path.rglob("rewrite-site-name.py"))


def test_the_script_compiles():
    """It runs under the bench's own python, where a syntax error would surface as a bare traceback."""
    compile(_REWRITE_SCRIPT, "rewrite-site-name.py", "exec")
