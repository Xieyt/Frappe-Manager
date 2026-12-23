"""Contract test for B272: `fmx bake` puts its base image on the daemon before anything runs
it, rather than leaving the first provisioning container to fail with docker's own
`No such image`. A CI runner is the machine that has never pulled it, and a bake is what CI
runs."""

from unittest.mock import MagicMock

import pytest

from frappe_manager.site_manager.bench_config import BenchConfig, FMBenchEnvType
from frappe_manager.site_manager.modules.bake import BakeError, BakeManager


def _manager(tmp_path) -> BakeManager:
    bc = BenchConfig(
        name="x.localhost",
        developer_mode=False,
        admin_tools=False,
        environment_type=FMBenchEnvType.prod,
        root_path=tmp_path / "bench_config.toml",
        image="ghcr.io/acme/mysite",
    )
    mgr = BakeManager(bc, output_handler=MagicMock())
    mgr.docker_client = MagicMock()
    return mgr


def test_the_base_image_is_fetched_before_the_build_starts(tmp_path, monkeypatch):
    mgr = _manager(tmp_path)
    fetched: list[str] = []
    monkeypatch.setattr(
        "frappe_manager.site_manager.modules.transport.fetch_one",
        lambda docker, image, output=None, force=False: fetched.append(image),
    )

    mgr._ensure_base_image("ghcr.io/rtcamp/frappe-manager-frappe:v1.0.0")

    assert fetched == ["ghcr.io/rtcamp/frappe-manager-frappe:v1.0.0"]


def test_an_unfetchable_base_image_refuses_as_a_bake_failure(tmp_path, monkeypatch):
    from frappe_manager.site_manager.modules.transport import TransportError

    mgr = _manager(tmp_path)

    def refuse(docker, image, output=None, force=False):
        raise TransportError("not logged in to ghcr.io")

    monkeypatch.setattr("frappe_manager.site_manager.modules.transport.fetch_one", refuse)

    with pytest.raises(BakeError, match=r"not logged in to ghcr\.io"):
        mgr._ensure_base_image("ghcr.io/rtcamp/frappe-manager-frappe:v1.0.0")
