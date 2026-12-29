"""Contract tests for the runtime Dockerfile bake renders.

The whole point of rendering it is the split: one `COPY` per app instead of one for the whole
tree, so an app nobody touched keeps its layer identity and is skipped on the push, the
download and the unpack. Measured on a test host: a one-file change in one of three pieces
re-sent only that piece, and a server holding the previous image pulled the new one in 5s
against 9s cold, while the same tree built as one piece reused nothing.
"""

from pathlib import Path

from frappe_manager import CONTAINER_BENCH_DIR
from frappe_manager.site_manager.modules.bake import BakeManager


def _bm() -> BakeManager:
    return object.__new__(BakeManager)  # bypass __init__ (no Docker)


def _tree(tmp_path: Path, apps: tuple[str, ...] = ("frappe", "erpnext")) -> Path:
    fb = tmp_path / "workspace" / "frappe-bench"
    for app in apps:
        (fb / "apps" / app).mkdir(parents=True)
    for top in ("env", "sites", "config", "logs", "assets", ".uv", ".fnm"):
        (fb / top).mkdir(parents=True)
    return fb


def _copies(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("COPY ")]


def test_every_app_gets_its_own_copy_and_nothing_copies_the_whole_tree(tmp_path):
    """One layer per app is what makes an unchanged app skippable; a single tree-wide COPY
    would put every app's bytes back into one blob and undo it."""
    fb = _tree(tmp_path)

    rendered = _bm()._render_runtime_dockerfile(fb, tmp_path).read_text()

    copies = _copies(rendered)
    assert f"COPY --chown=frappe:frappe ./frappe-bench/apps/frappe {CONTAINER_BENCH_DIR}/apps/frappe" in copies
    assert f"COPY --chown=frappe:frappe ./frappe-bench/apps/erpnext {CONTAINER_BENCH_DIR}/apps/erpnext" in copies
    assert not any(line.endswith(f" {CONTAINER_BENCH_DIR}") for line in copies)
    # two apps plus the seven other top-level entries, each exactly once
    assert len(copies) == 9
    assert len(set(copies)) == 9


def test_every_copy_destination_is_owned_and_group_shared(tmp_path):
    """COPY creates the destination itself fresh, 0755 and build-owned -- measured on a real
    bake where `apps/frappe` arrived 0755 and a container in gid 1000 could not write in it. So
    every destination needs fixing, not only the parents invented on the way to one."""
    fb = _tree(tmp_path)

    rendered = _bm()._render_runtime_dockerfile(fb, tmp_path).read_text()

    fixups = [line for line in rendered.splitlines() if line.startswith("RUN chown ")]
    assert len(fixups) == 1
    named = set(fixups[0].split())
    for directory in (
        "/workspace",
        CONTAINER_BENCH_DIR,
        f"{CONTAINER_BENCH_DIR}/apps",
        f"{CONTAINER_BENCH_DIR}/apps/frappe",
        f"{CONTAINER_BENCH_DIR}/env",
    ):
        assert directory in named, directory
    assert "chmod g=u" in fixups[0]


def test_built_assets_and_git_move_out_of_the_app_and_come_back_as_their_own_layers(tmp_path):
    """Neither comes back the same: right-to-left CSS is named after its own content, and a
    fresh clone never reproduces the packfile. Measured, 51 files of 113,762 in one app differed
    between two bakes of one commit, and they took a 1.99 GB layer with them."""
    fb = _tree(tmp_path)
    dist = fb / "apps" / "frappe" / "frappe" / "public" / "dist"
    dist.mkdir(parents=True)
    (dist / "desk.bundle.AAAA.css").write_text("x")
    pack = fb / "apps" / "frappe" / ".git" / "objects" / "pack"
    pack.mkdir(parents=True)
    (pack / "pack-abc.pack").write_bytes(b"\x01")

    moved = _bm()._stage_volatile_paths_aside(fb, tmp_path)

    assert moved == {
        "./aside/apps/frappe/frappe/public/dist": f"{CONTAINER_BENCH_DIR}/apps/frappe/frappe/public/dist",
        "./aside/apps/frappe/.git": f"{CONTAINER_BENCH_DIR}/apps/frappe/.git",
    }
    assert not dist.exists()
    assert not (fb / "apps" / "frappe" / ".git").exists()

    rendered = _bm()._render_runtime_dockerfile(fb, tmp_path, moved).read_text()
    assert f"COPY --chown=frappe:frappe ./aside/apps/frappe/.git {CONTAINER_BENCH_DIR}/apps/frappe/.git" in rendered

    _bm()._restore_built_assets(fb, tmp_path, moved)
    assert (dist / "desk.bundle.AAAA.css").read_text() == "x"
    assert (pack / "pack-abc.pack").read_bytes() == b"\x01"


def test_bytecode_is_stripped_from_the_staged_tree(tmp_path):
    """A .pyc pins the modification time its source had when it was compiled, so bytecode
    written during this bake gives the virtual environment a new layer identity every run."""
    fb = _tree(tmp_path)
    cache = fb / "env" / "lib" / "site-packages" / "babel" / "__pycache__"
    cache.mkdir(parents=True)
    (cache / "core.cpython-314.pyc").write_bytes(b"\x00")
    keep = fb / "env" / "lib" / "site-packages" / "babel" / "core.py"
    keep.write_text("x")

    removed = _bm()._strip_bytecode(fb)

    assert removed == 1
    assert not cache.exists()
    assert keep.exists()


def test_marker_and_entrypoint_survive_the_render(tmp_path):
    """`update_uid_gid` reads /etc/fm-group-shared to skip its per-file chown walk, and the
    supervisor entrypoint must still start as root to drop to the host uid."""
    fb = _tree(tmp_path)

    rendered = _bm()._render_runtime_dockerfile(fb, tmp_path).read_text()

    assert "RUN touch /etc/fm-group-shared" in rendered
    assert 'ENTRYPOINT ["/bin/bash","/entrypoint.sh"]' in rendered
    assert "FROM ${BASE_IMAGE}" in rendered


def test_rendered_outside_the_build_context(tmp_path):
    """The context is `<dir>/workspace`; a Dockerfile written inside it would be part of the
    context and change its hash on every bake."""
    fb = _tree(tmp_path)

    path = _bm()._render_runtime_dockerfile(fb, tmp_path)

    assert path.parent == tmp_path
    assert "workspace" not in path.relative_to(tmp_path).parts


def test_order_is_stable_across_renders(tmp_path):
    """Layer order comes from this list, and an image that reshuffles between bakes invalidates
    pieces that did not change."""
    fb = _tree(tmp_path, apps=("zz_app", "frappe", "erpnext"))

    first = _bm()._render_runtime_dockerfile(fb, tmp_path).read_text()
    second = _bm()._render_runtime_dockerfile(fb, tmp_path).read_text()

    assert first == second
    apps = [line for line in _copies(first) if "/apps/" in line]
    assert apps == sorted(apps)
