"""A successful deploy prunes its own releases unless the operator opts out.

An image bench's release IS an image, so a host that never prunes grows by one image per
deploy; measured on a real host, four unreferenced 8 GB images left by earlier deploys had
filled the disk to 87%. The prune used to run only when `--keep N` was passed, which no
deploy pipeline passes, so on that host it had never run at all.
"""

import pytest
import typer

from tests.unit.commands.test_update_and_deploy_contract import ship  # noqa: F401 - fixture


class TestDeployPrunesItsOwnReleases:
    def test_a_plain_deploy_asks_for_a_prune(self, ship):  # noqa: F811
        """No flag at all: prune runs, retention left to `[switch].keep_releases`."""
        ship.switch(image="local/mybench:t9")

        kwargs = ship.orchestrator.deploy.call_args.kwargs
        assert kwargs["prune_after"] is True
        assert kwargs["prune_keep"] is None

    def test_no_prune_leaves_every_release(self, ship):  # noqa: F811
        ship.switch(image="local/mybench:t9", prune=False)

        kwargs = ship.orchestrator.deploy.call_args.kwargs
        assert kwargs["prune_after"] is False
        assert kwargs["prune_keep"] is None

    def test_keep_sets_the_retention_for_that_prune(self, ship):  # noqa: F811
        ship.switch(image="local/mybench:t9", keep=2)

        kwargs = ship.orchestrator.deploy.call_args.kwargs
        assert kwargs["prune_after"] is True
        assert kwargs["prune_keep"] == 2

    def test_keep_with_no_prune_is_refused(self, ship):  # noqa: F811
        """Silently ignoring one of the two would keep whichever the reader did not expect."""
        with pytest.raises(typer.Exit) as exc:
            ship.switch(image="local/mybench:t9", keep=2, prune=False)

        assert exc.value.exit_code == 2
        ship.orchestrator.deploy.assert_not_called()
