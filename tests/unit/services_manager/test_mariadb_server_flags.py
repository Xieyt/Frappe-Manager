"""Snapshot isolation must be off on every host, not only freshly built ones."""

import platform

import pytest

from frappe_manager.docker.compose_file import ComposeFile
from frappe_manager.services_manager.services import ServicesManager

FLAG = "--loose-innodb-snapshot-isolation=0"


def _template_name() -> str:
    return "docker-compose.services.osx.tmpl" if platform.system() == "Darwin" else "docker-compose.services.tmpl"


@pytest.fixture
def services(tmp_path):
    manager = ServicesManager.__new__(ServicesManager)
    manager.path = tmp_path
    manager.compose_path = tmp_path / "docker-compose.yml"
    return manager


def _seed(compose_path, command):
    compose = ComposeFile(compose_path, template_name=_template_name())
    compose.yml["services"]["mariadb"]["command"] = command
    compose.write_to_file()
    return compose


def test_new_compose_disables_snapshot_isolation(tmp_path):
    """A compose rendered from the template carries the flag without any reconcile."""
    compose = ComposeFile(tmp_path / "docker-compose.yml", template_name=_template_name())

    assert FLAG in compose.yml["services"]["mariadb"]["command"]


def test_existing_compose_gains_the_flag(services):
    """A host built before the flag existed keeps its own compose, so it has to be amended."""
    _seed(services.compose_path, ["--character-set-server=utf8mb4"])
    services.compose_file_manager = ComposeFile(services.compose_path, template_name=_template_name())

    services.ensure_mariadb_server_flags()

    command = ComposeFile(services.compose_path, template_name=_template_name()).yml["services"]["mariadb"]["command"]
    assert command == ["--character-set-server=utf8mb4", FLAG]


def test_operator_flags_survive(services):
    """Appended, never rewritten: an operator's own server flags stay where they are."""
    _seed(services.compose_path, ["--max-connections=500", FLAG, "--character-set-server=utf8mb4"])
    services.compose_file_manager = ComposeFile(services.compose_path, template_name=_template_name())
    before = services.compose_path.read_text()

    services.ensure_mariadb_server_flags()

    assert services.compose_path.read_text() == before
