"""A plan may not mint the config file it is only planning against.

Measured on a bare FMX_HOME: `delete --dry-run` and `self uninstall --dry-run` each wrote an
fm_config.toml while the other plan commands did not, because both were left out of
DRY_RUN_PLAN_COMMANDS on the reasoning that they already skip the host checks. They do, but that
set also gates the config write-back.
"""

import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
PUBLISHED_IMAGE_TAG = "v1.0.0"
FMX = str(REPO / ".venv" / "bin" / "fmx")

PLANS = [
    ["create", "planbench", "--dry-run"],
    ["delete", "planbench", "--dry-run"],
    ["prune", "planbench", "--dry-run"],
    ["update", "planbench", "--dry-run"],
    ["migrate", "planbench", "--dry-run"],
    ["self", "uninstall", "--dry-run"],
    ["services", "prune", "--dry-run"],
    ["services", "migrate", "--dry-run"],
]


@pytest.mark.parametrize("argv", PLANS, ids=lambda argv: " ".join(argv))
def test_a_plan_leaves_no_config_behind(argv, tmp_path):
    home = tmp_path / "home"

    subprocess.run(
        [FMX, *argv],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=180,
        stdin=subprocess.DEVNULL,
        # Without a published tag the callback aborts at the image pull, and a run that never
        # reached the plan writes no config either: the assertion below would pass on an abort
        # that proves nothing. fm publishes images for released versions only.
        env={**os.environ, "FMX_HOME": str(home), "FMX_DOCKER_IMAGE_TAG": PUBLISHED_IMAGE_TAG},
    )

    assert not (home / "fm_config.toml").exists()
    assert not (home / "services").exists()
