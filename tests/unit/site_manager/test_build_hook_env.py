"""A variable an app's hooks declare reaches the hook wherever it runs, and an unset one
refuses the build instead of expanding to empty.

The bug this defends: a host hook is a subprocess and inherited fm's whole environment, while
a container hook was handed three fixed values -- so the same hook text worked in one place and
silently wrote an empty file in the other, with a green build either way.
"""

from unittest.mock import MagicMock, patch

import pytest

from frappe_manager.site_manager.bench_config import AppBuildHooks, BuildHookScripts
from frappe_manager.site_manager.provisioner import ProvisionHookError, provision


def _app(hooks):
    app = MagicMock()
    app.name = "godam_core"
    app.hooks = hooks
    return app


def _app_manager(tmp_path, captured):
    am = MagicMock()
    am.bench_config.python_version = None
    am.bench_config.node_version = None
    am.frappe_bench_dir = tmp_path

    def container_run(command, **kwargs):
        captured["container"] = (tmp_path / "logs" / command.split("/")[-1]).read_text()
        return MagicMock(combined=[])

    am._container_run.side_effect = container_run
    return am


def _run(am, app, captured):
    def host_run(cmd, **kwargs):
        captured["host"] = open(cmd[1]).read()  # noqa: SIM115, PTH123
        return iter(())

    with patch("frappe_manager.site_manager.provisioner.run_command_with_exit_code", host_run):
        provision(am, [app], output=MagicMock(), use_run=True, detect_versions=False)


def test_declared_variable_reaches_both_locations(tmp_path, monkeypatch):
    """The same hook text gets the same value on the host and in the container."""
    monkeypatch.setenv("GODAM_CORE_APP_ENV", "VITE_API=https://godam.example")
    captured: dict[str, str] = {}
    hooks = AppBuildHooks(
        env=["GODAM_CORE_APP_ENV"],
        before_build="echo $GODAM_CORE_APP_ENV > frontend/.env",
        host=BuildHookScripts(before_build="echo $GODAM_CORE_APP_ENV > frontend/.env"),
    )

    _run(_app_manager(tmp_path, captured), _app(hooks), captured)

    for where in ("host", "container"):
        assert "VITE_API=https://godam.example" in captured[where], where


def test_unset_declared_variable_refuses_before_any_hook_runs(tmp_path, monkeypatch):
    """An undeclared value never reaches a build: the bake stops, naming app and variable."""
    monkeypatch.delenv("GODAM_CORE_APP_ENV", raising=False)
    captured: dict[str, str] = {}
    am = _app_manager(tmp_path, captured)
    hooks = AppBuildHooks(env=["GODAM_CORE_APP_ENV"], before_build="echo $GODAM_CORE_APP_ENV")

    with pytest.raises(ProvisionHookError) as err:
        _run(am, _app(hooks), captured)

    assert "godam_core" in str(err.value)
    assert "GODAM_CORE_APP_ENV" in str(err.value)
    assert captured == {}
    am.build.assert_not_called()


def test_an_app_without_declared_env_is_unchanged(tmp_path, monkeypatch):
    """Hooks that declare nothing still run, and still see the three values they always had."""
    monkeypatch.setenv("UNRELATED_SECRET", "nope")
    captured: dict[str, str] = {}
    hooks = AppBuildHooks(before_build="echo hi")

    _run(_app_manager(tmp_path, captured), _app(hooks), captured)

    assert "export APP=godam_core" in captured["container"]
    assert "UNRELATED_SECRET" not in captured["container"]
