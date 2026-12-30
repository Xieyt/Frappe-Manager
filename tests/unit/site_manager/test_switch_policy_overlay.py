import pytest
import tomlkit

from frappe_manager.site_manager.deploy_config_overlay import ConfigOverlayError, apply_policy_overlays

BASE = """\
name = "bench1.localhost"
developer_mode = false
admin_tools = false
environment = "dev"
root_path = "/"
app_image = "ghcr.io/acme/bench1:v1"

[switch]
keep_releases = 7
migrate_timeout = 300
"""


@pytest.fixture
def bench_config(tmp_path):
    path = tmp_path / "bench_config.toml"
    path.write_text(BASE)
    return path


def test_a_policy_overlay_is_persisted_and_names_what_moved(bench_config):
    """A deploy policy lands in the bench's own config, so a later read shows what the deploy used."""
    changes = apply_policy_overlays(
        bench_config,
        ['[switch]\nkeep_releases = 2\n[switch.common_site_config]\nflow_server_manager = "supervisor"\n'],
    )

    assert changes == ["keep_releases 7 → 2", "common_site_config.flow_server_manager unset → supervisor"]
    written = tomlkit.parse(bench_config.read_text()).unwrap()
    assert written["switch"]["keep_releases"] == 2
    assert written["switch"]["common_site_config"]["flow_server_manager"] == "supervisor"
    assert written["switch"]["migrate_timeout"] == 300


def test_an_overlay_that_changes_nothing_reports_nothing_and_leaves_the_file_alone(bench_config):
    """Re-running the same policy is silent: a line per deploy saying nothing changed is noise."""
    before = bench_config.read_text()

    assert apply_policy_overlays(bench_config, ["[switch]\nkeep_releases = 7\n"]) == []
    assert bench_config.read_text() == before


@pytest.mark.parametrize(
    "overlay",
    [
        'app_image = "ghcr.io/acme/evil:v9"\n',
        "developer_mode = true\n",
        '[switch]\nkeep_releases = 2\n\n[build]\npython_version = "3.11"\n',
    ],
)
def test_a_policy_overlay_may_not_move_anything_outside_switch(bench_config, overlay):
    """The image and the apps come from the bake; a policy that could set them would leave the
    image built and the image deployed disagreeing, with nothing recording which won."""
    before = bench_config.read_text()

    with pytest.raises(ConfigOverlayError, match="only set"):
        apply_policy_overlays(bench_config, [overlay])

    assert bench_config.read_text() == before


def test_later_overlays_win_key_by_key(bench_config):
    """Two files merge rather than replace, so a per-bench file only states its differences."""
    changes = apply_policy_overlays(
        bench_config,
        ["[switch]\nkeep_releases = 2\nmigrate_timeout = 1200\n", "[switch]\nkeep_releases = 4\n"],
    )

    written = tomlkit.parse(bench_config.read_text()).unwrap()["switch"]
    assert (written["keep_releases"], written["migrate_timeout"]) == (4, 1200)
    assert changes == ["keep_releases 7 → 4", "migrate_timeout 300 → 1200"]


def test_no_overlay_is_a_no_op(bench_config):
    """Every deploy calls this; without --config it must not rewrite the file."""
    before = bench_config.read_text()

    assert apply_policy_overlays(bench_config, []) == []
    assert bench_config.read_text() == before


def test_a_policy_longer_than_a_filename_is_still_inline_toml(bench_config):
    """A real policy carries comments and several keys, which is past what a filename may be:
    the filesystem answers "name too long" rather than "no such file", and that is not an
    unreadable file."""
    overlay = (
        "# " + "why this bench keeps two images " * 12 + "\n"
        '[switch]\nkeep_releases = 2\n\n[switch.site_config]\nkey_path = "/workspace/frappe-bench/config/key"\n'
    )
    assert len(overlay) > 255

    assert apply_policy_overlays(bench_config, [overlay]) == [
        "keep_releases 7 → 2",
        "site_config.key_path unset → /workspace/frappe-bench/config/key",
    ]
