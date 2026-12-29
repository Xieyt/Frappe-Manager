"""`fmx services prune --only cache`: the bake provisioning cache, which nothing else bounds.

The cache lives outside every staged tree so a bake's own cleanup cannot reach it; this command
is the only thing that empties it.
"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from frappe_manager.commands.services.prune import prune_services
from frappe_manager.output_manager import set_global_output_handler
from frappe_manager.output_manager.base import OutputHandler

pytestmark = pytest.mark.timeout(15)

_FM_PRUNE = SimpleNamespace(keep_backup_sessions=5, keep_log_archives=5, rotate_logs_over="10M")


def _cache(tmp_path: Path, files: dict[str, int]) -> Path:
    cache = tmp_path / "cache" / "provision"
    cache.mkdir(parents=True, exist_ok=True)
    for name, size in files.items():
        entry = cache / name
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_bytes(b"x" * size)
    return cache


def _run(tmp_path: Path, cache: Path, **kwargs):
    output = MagicMock(spec=OutputHandler)
    set_global_output_handler(output)
    ctx = SimpleNamespace(obj={"fm_config_manager": SimpleNamespace(prune=_FM_PRUNE)})
    with (
        patch("frappe_manager.commands.services.prune.CLI_DIR", tmp_path),
        patch("frappe_manager.commands.services.prune.CLI_PROVISION_CACHE_DIRECTORY", cache),
    ):
        prune_services(ctx, only="cache", yes=True, json_result=True, **kwargs)
    return output


def _payload(output):
    return output.print_data.call_args.args[0]


def test_dry_run_sizes_the_cache_and_leaves_every_file_where_it_was(tmp_path: Path):
    """--dry-run reports the bytes it would reclaim and deletes nothing."""
    cache = _cache(tmp_path, {"wheels/a.whl": 1000, "archive/b.tar.gz": 2000})

    output = _run(tmp_path, cache, dry_run=True)

    category = next(c for c in _payload(output)["categories"] if c["category"] == "cache")
    assert category["bytes"] == 3000
    assert category["path"] == str(cache)
    assert (cache / "wheels" / "a.whl").exists()


def test_a_real_run_empties_the_cache_but_keeps_the_directory_itself(tmp_path: Path):
    """bake bind-mounts this path; a missing one is recreated root-owned and breaks the next bake."""
    cache = _cache(tmp_path, {"wheels/a.whl": 1000, "sdists/b.tar.gz": 2000})

    output = _run(tmp_path, cache, dry_run=False)

    assert _payload(output)["reclaimed_bytes"] == 3000
    assert cache.is_dir()
    assert list(cache.iterdir()) == []


def test_an_empty_cache_reports_nothing_to_reclaim(tmp_path: Path):
    """A host that has never baked must not be told it can reclaim anything."""
    cache = _cache(tmp_path, {})

    output = _run(tmp_path, cache, dry_run=False)

    assert _payload(output)["reclaimed_bytes"] == 0
