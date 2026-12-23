"""Contract test: an app that vendors part of itself as a submodule gets that submodule, and
one that declares none is not asked for it. frappe/helpdesk carries its entire frontend as a
submodule, and a build hook cannot stand in -- hooks run in a container where the app directory
is no longer a git repository."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from frappe_manager.site_manager.bench_config import AppConfig
from frappe_manager.site_manager.modules.app_cloner import AppCloner


def _clone(tmp_path: Path, declares_submodules: bool) -> MagicMock:
    clone_path = tmp_path / "helpdesk"
    clone_path.mkdir()
    if declares_submodules:
        (clone_path / ".gitmodules").write_text('[submodule "frappe-ui"]\n\tpath = frappe-ui\n')

    cloner = AppCloner.__new__(AppCloner)
    cloner.logger = MagicMock()

    repo = MagicMock()
    with patch("git.Repo.clone_from", return_value=repo):
        cloner._git_clone(
            "https://github.com/frappe/helpdesk", clone_path, AppConfig(name="helpdesk", repo="frappe/helpdesk")
        )
    return repo


def test_a_submodule_is_fetched_with_the_app(tmp_path):
    repo = _clone(tmp_path, declares_submodules=True)

    repo.git.submodule.assert_called_once_with("update", "--init", "--recursive", "--depth", "1")


def test_an_app_without_submodules_is_not_asked_for_any(tmp_path):
    repo = _clone(tmp_path, declares_submodules=False)

    repo.git.submodule.assert_not_called()
