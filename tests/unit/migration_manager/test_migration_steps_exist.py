"""The migration gate asks whether there is work, not whether the number went up."""

from unittest.mock import MagicMock, patch

import pytest

from frappe_manager.migration_manager.migration_base import MigrationBase
from frappe_manager.migration_manager.migration_discovery import migration_steps_exist
from frappe_manager.migration_manager.version import Version


@pytest.fixture
def output():
    return MagicMock()


def test_a_release_shipping_no_migration_has_no_steps(output):
    """1.1.0 carries no migration module, so a 1.0.0 host has nothing to run.

    Asking the version alone told every such host to migrate, which drained its queues and
    raised a maintenance page to perform zero steps.
    """
    assert not migration_steps_exist(Version("1.0.0"), Version("1.1.0.dev0"), output)


def test_a_release_shipping_a_migration_has_steps(output):
    """0.19.0 to 1.0.0 crosses two migration modules: the gate must still fire."""
    assert migration_steps_exist(Version("0.19.0"), Version("1.1.0.dev0"), output)


def test_a_host_already_at_the_installed_version_has_no_steps(output):
    assert not migration_steps_exist(Version("1.0.0"), Version("1.0.0"), output)


def test_a_dev_build_of_a_release_still_sees_that_release_s_migration(output):
    """PEP 440 puts 1.0.0.dev0 before 1.0.0, so a dev build must normalize to its base version
    or it would skip the very migration it is developing."""
    assert migration_steps_exist(Version("0.20.0"), Version("1.0.0.dev0"), output)


def test_the_gate_never_runs_migration_work_while_answering(output):
    """The check builds migrations with no executor attached, so anything that tried to do
    migration work inside a gate would raise instead of quietly running it."""
    with patch.object(MigrationBase, "up", side_effect=AssertionError("a gate ran a migration")):
        assert migration_steps_exist(Version("0.19.0"), Version("1.0.0"), output)
