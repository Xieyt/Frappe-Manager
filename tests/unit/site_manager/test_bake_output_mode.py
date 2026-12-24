"""Contract test: where a bake sends the image it builds. Loading unpacks every layer into the
local daemon and the push then re-reads it (measured 287s against 248s on a 6.5 GB bench), so a
bake that only feeds a registry may skip the daemon -- but a bake that skips BOTH would leave the
image nowhere, and must refuse before it spends twenty minutes provisioning."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from frappe_manager.site_manager.modules.bake import BakeError, BakeManager


def _manager() -> BakeManager:
    manager = BakeManager.__new__(BakeManager)
    manager.output = MagicMock()
    manager.bench_config = MagicMock(build=None)
    return manager


def _buildx_command(load: bool) -> list[str]:
    manager = _manager()
    captured: list[list[str]] = []

    def record(cmd, **_kwargs):
        captured.append(cmd)
        return MagicMock(stdout=[], stderr=[], exit_code=0)

    manager.output.progress_mode = "auto"
    with patch("frappe_manager.site_manager.modules.bake.run_command_with_exit_code", side_effect=record):
        manager._buildx(
            dockerfile=Path("Dockerfile"), tag="img:1", context=Path("ctx"), platform=None, extra=[], load=load
        )
    return captured[0]


def test_a_loading_build_hands_the_image_to_the_local_daemon():
    assert "--load" in _buildx_command(load=True)


def test_a_registry_build_never_touches_the_local_daemon():
    cmd = _buildx_command(load=False)

    assert "--push" in cmd
    assert "--load" not in cmd


def test_skipping_both_the_daemon_and_the_registry_is_refused():
    manager = _manager()

    with pytest.raises(BakeError, match="land nowhere"):
        manager.bake(load=False, push=False)
