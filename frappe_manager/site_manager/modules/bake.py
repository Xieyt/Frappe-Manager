"""Image bake for `fm bake` (image-based deploy, Phase 3).

Builds an immutable app image from a bench configuration:

1. Provision the bench's apps into a temporary build-context via plain
   ``docker run`` (image runner, see ``BenchAppManager._run_in_provision_image``)
   rather than a live compose service.
2. ``COPY`` the provisioned ``frappe-bench`` tree into a runtime image on top of
   the same base image, one layer per app, keeping the existing supervisor
   entrypoint. The Dockerfile is rendered per bake (:meth:`BakeManager._render_runtime_dockerfile`).

The provisioning step is the exact same shared path used by ``fm create``
(:func:`frappe_manager.site_manager.provisioner.provision`); only the
``BenchAppManager`` runner seam differs (``provision_image`` set -> docker run).
"""

import json
import os
import shutil
import stat
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Iterator

from frappe_manager import (
    BAKED_LABEL,
    CLI_DIR,
    CLI_PROVISION_CACHE_DIRECTORY,
    COMMON_SITE_CONFIG_FILE,
    CONTAINER_BENCH_DIR,
)
from frappe_manager.docker import DOCKER_LINE_NOISE, DockerClient
from frappe_manager.exceptions import FrappeManagerException
from frappe_manager.logger import get_logger
from frappe_manager.output_manager import OutputHandler, get_global_output_handler
from frappe_manager.site_manager.bench_config import AppConfig, BenchConfig
from frappe_manager.site_manager.modules.bench_app import BenchAppManager
from frappe_manager.site_manager.modules.transport import push_images
from frappe_manager.site_manager.provisioner import provision
from frappe_manager.utils.docker import host_run_cp, run_command_with_exit_code
from frappe_manager.utils.helpers import ImageRef
from frappe_manager.utils.site import (
    host_bench_dir,
    read_bench_app_refs,
    read_bench_node_version,
    read_bench_python_version,
)


class BakeError(FrappeManagerException):
    """Raised when a bake cannot proceed or fails."""


# Every staged file is stamped with this before the build. A layer's identity includes each
# file's mtime, not just its bytes (measured: the same 50 files, touched and rebuilt --no-cache,
# produced a different layer digest), and every bake clones fresh -- so without this an app
# nobody changed would still get a new layer every time and the split below would buy nothing.
# BuildKit's own SOURCE_DATE_EPOCH does not do it: passed as a build arg it left the file times
# untouched (measured, buildx v0.39.1), since clamping is an image-output option, not a COPY one.
# The cost is 773 stale .pyc in a real ten-app tree against 42,449 .py files that ship with no
# bytecode at all -- Python recompiles those on first import today, so this adds nothing new.
STAGED_MTIME = 946684800  # 2000-01-01, far enough back to be obviously deliberate


def _bake_tempdir_base() -> str | None:
    """Base directory for bake's large temp trees, or ``None`` to use the system default.

    Bake writes the whole provisioned ``frappe-bench`` (code, venv, built assets) into one temp
    tree and a second copy of the assets into another for the nginx image -- several GB for a real
    app. ``/tmp`` is commonly a RAM-backed tmpfs (systemd sizes it near half of RAM), so the
    default location overflows with a misleading ``[Errno 122] Disk quota exceeded`` on a host with
    tens of GB free elsewhere. Default instead to a directory on fm's own data filesystem
    (``CLI_DIR``), which is sized for benches and images by definition.

    An explicit ``TMPDIR`` wins (return ``None`` so ``tempfile`` honours it): an operator who set
    it is pointing bake at scratch space of their own.
    """
    if os.environ.get("TMPDIR"):
        return None
    base = CLI_DIR / "cache" / "bake"
    base.mkdir(parents=True, exist_ok=True)
    return str(base)


def _provision_cache_dir() -> Path:
    """Where provisioning containers keep what they download and build, across bakes.

    On fm's own data filesystem, beside the staging trees: a cache on another filesystem makes
    uv copy every file instead of hard-linking it. Nothing here reaches the image -- it is
    mounted outside the bench, and the staged tree's own `.uv/cache` is emptied before packaging.
    """
    cache = CLI_PROVISION_CACHE_DIRECTORY
    cache.mkdir(parents=True, exist_ok=True)
    return cache


def _clear_uv_cache(frappe_bench_dir: Path) -> None:
    """Empty `.uv/cache` inside a staged bench, keeping the directory present and writable.

    `UV_CACHE_DIR` points every bench's uv at this directory (bench_app.py), so runtime needs
    it to exist -- but it is pure download scratch, hundreds of MB that a provisioned or
    snapshotted bench otherwise drags into every baked image verbatim. The base image chmods
    it 777 so any runtime UID can write into it; recreate that here rather than inherit
    whatever mode the staging copy happened to leave behind.
    """
    uv_cache = frappe_bench_dir / ".uv" / "cache"
    shutil.rmtree(uv_cache, ignore_errors=True)
    uv_cache.mkdir(parents=True, exist_ok=True)
    os.chmod(uv_cache, 0o777)


def _materialize_bench_dirs(frappe_bench_dir: Path) -> None:
    """Make `config`, `config/pids` and `logs` real directories in a staged bench.

    `bench` decides whether it is inside a bench at all by `os.path.exists` on apps, sites,
    config, config/pids and logs (`is_bench_directory`); failing it silently drops every
    frappe-provided subcommand, so `bench version`/`migrate` become "No such command". A
    frappe-deployer bench points config and logs at `../deployment-data/*`, OUTSIDE the tree
    `_copy_workspace` copies, so `symlinks=True` lands them in the image dangling and
    `os.path.exists` on a dangling link is False. Running the image under fm hides this --
    both paths are bind-mounted over -- so it surfaces only where the image runs bare, as in
    `fmx switch`'s pre-flight boot check. Replace a link that does not resolve; leave a real
    directory, and a link that does resolve, alone.
    """
    for relative in ("config", "config/pids", "logs"):
        path = frappe_bench_dir / relative
        if path.is_dir() and not path.is_symlink():
            continue
        if path.is_symlink() and not path.exists():
            path.unlink()
        path.mkdir(parents=True, exist_ok=True)


class BakeManager:
    """Bakes an immutable app image from a bench configuration."""

    def __init__(
        self,
        bench_config: BenchConfig,
        output_handler: OutputHandler | None = None,
    ):
        self.bench_config = bench_config
        self.output = output_handler or get_global_output_handler()
        self.logger = get_logger(component="bake")
        self.docker_client = DockerClient()

    def resolve_base_image(self) -> str:
        """Base image for provisioning and the runtime ``FROM``."""
        if self.bench_config.build and self.bench_config.build.base_image:
            return self.bench_config.build.base_image
        from frappe_manager.utils.helpers import fm_image

        return fm_image("frappe")

    @staticmethod
    def apply_build_overrides(bench_config, output=None) -> None:
        """Apply ``[build].python_version``/``node_version`` onto the bench config
        so provisioning bakes with them (they take precedence over the
        create-time / auto-detected versions)."""
        build = bench_config.build
        if not build:
            return
        if build.python_version:
            bench_config.python_version = build.python_version
        if build.node_version:
            bench_config.node_version = build.node_version

    @staticmethod
    def resolve_target_platform(
        platform: str | None, daemon_arch: str | None, source: str
    ) -> tuple[str | None, str | None]:
        """``(platform, cross_info)`` for a bake.

        ``None`` = build native (no --platform, no message). Otherwise honored;
        when it differs from the daemon's arch the bake cross-builds under
        emulation -- only valid with the ``provision`` source (a ``workspace``
        snapshot contains host-arch binaries) and requires binfmt/Rosetta on
        the daemon.

        More than one platform is refused. fm loads each built image into the local
        daemon so the pre-flight boot check and a same-host ``fm switch`` can find it,
        and docker cannot load a multi-platform manifest list.
        """
        if not platform:
            return None, None
        if "," in platform:
            raise BakeError(
                f"build.platform={platform} names more than one platform. fmx loads the built "
                f"image into the local daemon so the pre-flight boot check and a same-host "
                f"fmx switch can find it, and docker cannot load a multi-platform manifest "
                f"list. Bake one platform at a time, or push a manifest list yourself from a "
                f"container-driver buildx builder.",
            )
        cross = daemon_arch is not None and platform.split("/")[-1] != daemon_arch
        if not cross:
            return platform, None
        if source == "workspace":
            raise BakeError(
                f"build.platform={platform} differs from the daemon arch (linux/{daemon_arch}) "
                f"but build.source='workspace' snapshots host-arch binaries. Cross-arch bakes "
                f"need source='provision'.",
            )
        return platform, (
            f"Cross-building for {platform} on a linux/{daemon_arch} daemon via emulation "
            f"(slower; requires binfmt/QEMU or Rosetta on the build daemon)."
        )

    def _daemon_arch(self) -> str | None:
        """The build daemon's native architecture (e.g. 'amd64', 'arm64'), or None."""
        try:
            return self.docker_client.version().get("Server", {}).get("Arch")
        except Exception:
            return None

    def resolve_tag(self) -> str:
        """``<repo>:<UTC timestamp>-<git short sha|nogit>``.

        ``<repo>`` comes from the top-level ``image`` and is required, and must be a
        BARE repo: this generates the tag, so a value that already carries one
        (``:tag`` or ``@digest``) would silently produce ``repo:tag:ts-sha`` --
        refused instead, since that is a config that only ever looked like it worked.
        """
        repo = self.bench_config.image
        if not repo:
            raise BakeError(
                "No image configured. Set top-level image (or pass --app-image) before baking.",
            )
        ref = ImageRef.parse(repo)
        if ref.is_pinned:
            raise BakeError(
                f"top-level image must be a bare repository, not {repo!r}: fmx bake generates its "
                f"own tag from a timestamp and git sha, so a value already carrying a ':tag' or "
                f"'@digest' would silently produce '{repo}:<timestamp>-<sha>'. Drop the tag/digest, "
                f"or pass a full reference to fmx bake's --app-image instead.",
            )
        timestamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
        return f"{repo}:{timestamp}-{self._git_short_sha()}"

    def _git_short_sha(self) -> str:
        try:
            result = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
                cwd=str(self._repo_root()),
                capture_output=True,
                text=True,
                check=False,
            )
            sha = result.stdout.strip()
            if result.returncode == 0 and sha:
                return sha
        except Exception as e:
            self.logger.debug(f"git short sha unavailable: {e}")
        return "nogit"

    @staticmethod
    def _repo_root() -> Path:
        return Path(__file__).resolve().parents[3]

    def _resolve_bake_apps(self) -> list[AppConfig]:
        """Apps to bake: an explicit ``apps_list`` (standalone bake / config) wins;
        otherwise reconstruct it from the live bench's cloned repos."""
        return self.bench_config.apps_list or self._derive_apps_list()

    def _derive_apps_list(self, *, require_git: bool = True) -> list[AppConfig]:
        """Reconstruct the app clone specs from the live bench.

        ``apps_list`` is not persisted to ``bench_config.toml``; the source of
        truth for an existing bench is the cloned git repos under
        ``apps/`` (ordered by ``sites/apps.txt``, frappe first). Each app's
        origin URL + current ref (branch, or -- on a detached HEAD -- the
        exact tag/commit) become a reproducible clone spec.

        ``require_git`` is False for a ``workspace`` source, where the code is COPIED rather
        than cloned and git only supplies provenance for the image's labels. Refusing there
        contradicted the flag's own promise to bake what is on disk, and broke two real shapes:
        a bench restored from a backup that excluded `.git`, and a deployer-built bench, since
        frappe-deployer clones `--depth=1`. An app with no history is baked with its ref left
        unknown rather than claimed.
        """
        bench_dir = Path(self.bench_config.root_path).parent
        frappe_bench = host_bench_dir(bench_dir)
        apps_dir = frappe_bench / "apps"
        if not apps_dir.is_dir():
            raise BakeError(f"Bench apps directory not found: {apps_dir}")

        names: list[str] = []
        apps_txt = frappe_bench / "sites" / "apps.txt"
        if apps_txt.exists():
            names = [n.strip() for n in apps_txt.read_text().splitlines() if n.strip()]
        for child in sorted(apps_dir.iterdir()):
            if child.name in names or not child.is_dir():
                continue
            if (child / ".git").exists() or not require_git:
                names.append(child.name)
        if "frappe" in names:
            names = ["frappe"] + [n for n in names if n != "frappe"]

        apps: list[AppConfig] = []
        unknown: list[str] = []
        for name in names:
            app_path = apps_dir / name
            if not app_path.is_dir():
                continue
            if not (app_path / ".git").exists():
                if require_git:
                    self.output.warning(f"Skipping app '{name}': not a git repository")
                    continue
                unknown.append(name)
                apps.append(AppConfig.from_string(name))
                continue
            url = self._git_output(app_path, "config", "--get", "remote.origin.url")
            if not url:
                # Falling back to the bare NAME changes which repository gets baked: fm resolves
                # it against its own defaults rather than the checkout in front of it.
                self.output.warning(
                    f"Could not read {name}'s origin URL from {app_path}; baking it by name, which may "
                    "resolve to a different repository than your checkout."
                )
            branch = self._git_output(app_path, "rev-parse", "--abbrev-ref", "HEAD")
            ref = self._derive_app_ref(app_path, name, branch)
            spec = url or name
            if ref:
                spec = f"{spec}:{ref}"
            apps.append(AppConfig.from_string(spec))

        if unknown:
            # Said once, naming them: the image's `fm.apps` label carries no ref for these, so a
            # later `fmx switch` cannot report what it is deploying for them.
            self.output.warning(f"{len(unknown)} app(s) have no git history; version unknown: {', '.join(unknown)}")

        if not apps:
            what = "git-backed apps" if require_git else "apps"
            raise BakeError(f"No {what} found under {apps_dir} to bake.")
        return apps

    def _derive_app_ref(self, app_path: Path, name: str, branch: str | None) -> str | None:
        """Clone ref for app ``name``: the checked-out branch, or -- on a detached HEAD, where
        ``rev-parse --abbrev-ref HEAD`` returns the literal string ``"HEAD"`` -- the exact tag
        or commit, so a tag/commit checkout no longer silently bakes the app's default branch.
        """
        if branch and branch != "HEAD":
            self._warn_unpushed_commits(app_path, name, branch)
            return branch
        tag = self._git_output(app_path, "describe", "--tags", "--exact-match")
        if tag:
            return tag
        sha = self._git_output(app_path, "rev-parse", "HEAD")
        if not sha:
            raise BakeError(f"Could not resolve a ref for detached app '{name}' at {app_path}")
        self.output.warning(
            f"App '{name}' is on a detached HEAD with no tag pointing at it; baking the exact "
            f"commit {sha[:8]} instead of a branch."
        )
        return sha

    def _warn_unpushed_commits(self, app_path: Path, name: str, branch: str) -> None:
        """Local commits on ``branch`` that origin lacks are invisible to a clone-source bake
        (it clones ``origin/<branch>``), so baking from them would silently drop that work.
        """
        count = self._git_output(app_path, "rev-list", f"origin/{branch}..HEAD", "--count")
        if count and count.isdigit() and int(count) > 0:
            self.output.warning(
                f"App '{name}' has {count} local commit(s) on '{branch}' not pushed to origin; "
                f"the baked image will not include them."
            )

    @staticmethod
    def _git_output(app_path: Path, *args: str) -> str | None:
        try:
            result = subprocess.run(  # noqa: S603
                ["git", "-C", str(app_path), *args],  # noqa: S607
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode == 0:
                return result.stdout.strip() or None
        except Exception:
            return None
        return None

    @staticmethod
    def _packaged_docker_dir() -> Path:
        """The build context shipped INSIDE the package, which is the only copy an installed fm
        has: `_repo_root` resolves to site-packages there, and `Docker/` is not a python package
        so it only arrives via the wheel's force-include. The packaged name is `_docker_build`,
        NOT `Docker`: on a case-insensitive filesystem (macOS) `frappe_manager/Docker` and the
        real `frappe_manager/docker` package collapse into one directory, and import of
        `frappe_manager.docker` then fails the case check."""
        return Path(__file__).resolve().parents[2] / "_docker_build"

    def _build_context_file(self, *parts: str) -> Path:
        """Locate one file under `Docker/`: the packaged copy, then a checkout, then CWD."""
        candidates = [
            self._packaged_docker_dir().joinpath(*parts),
            self._repo_root() / "Docker" / Path(*parts),
            Path.cwd() / "Docker" / Path(*parts),
        ]
        for candidate in candidates:
            if candidate.exists():
                return candidate
        raise BakeError(
            f"Could not find Docker/{'/'.join(parts)} (looked in: {', '.join(str(c) for c in candidates)}).",
        )

    @staticmethod
    def _strip_bytecode(frappe_bench_dir: Path) -> int:
        """Delete every ``__pycache__`` from the staged tree, and report how many.

        A ``.pyc`` records the modification time its source had when it was compiled, so one
        written DURING this bake pins that bake's clock and no two bakes agree. Measured across
        two bakes of the same commit: 20,380 of 20,769 files in the virtual environment were
        identical and 389 were not, nearly all of them bytecode -- enough to give a 1.27 GB layer
        a new identity for nothing. Python rebuilds them on first import, which it already does
        for the 42,449 source files a real ten-app image ships with no bytecode at all.
        """
        removed = 0
        for path in sorted(frappe_bench_dir.rglob("__pycache__"), reverse=True):
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)
                removed += 1
        return removed

    @staticmethod
    def _stage_volatile_paths_aside(frappe_bench_dir: Path, context_dir: Path) -> dict[str, str]:
        """Move the two things in an app that never come back the same -- its built
        ``public/dist`` and its ``.git`` -- into the context's own ``aside/`` tree, and return
        ``{context path: image path}`` so each gets a layer of its own.

        Both land back in the image at their real place; they are held apart only so an app's
        SOURCE keeps one identity across bakes, which is the entire point of the split. Measured
        across two bakes of one commit: 51 files out of 113,762 in one app differed, 48 of them
        right-to-left CSS (esbuild names each bundle after its own content) and 3 of them the git
        packfile, which a fresh clone never reproduces byte for byte. Three megabytes and twenty
        megabytes respectively, each enough to re-stamp a 1.99 GB layer.

        Moved AFTER the group share so the tree it walks is still whole, and because a move keeps
        the mode and time that walk just set. Moved after the image labels are read, too: those
        come from the refs inside ``.git``.
        """
        moved: dict[str, str] = {}
        apps_dir = frappe_bench_dir / "apps"
        if not apps_dir.is_dir():
            return moved
        for app in sorted(apps_dir.iterdir()):
            if not app.is_dir() or app.is_symlink():
                continue
            volatiles = [*sorted(app.glob("*/public/dist")), app / ".git"]
            for volatile in volatiles:
                if not volatile.is_dir() or volatile.is_symlink():
                    continue
                rel = volatile.relative_to(frappe_bench_dir)
                target = context_dir / "workspace" / "aside" / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(volatile), str(target))
                moved[f"./aside/{rel}"] = f"{CONTAINER_BENCH_DIR}/{rel}"
        for record in BakeManager._volatile_install_records(frappe_bench_dir):
            rel = record.relative_to(frappe_bench_dir)
            target = context_dir / "workspace" / "aside" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(record), str(target))
            moved[f"./aside/{rel}"] = f"{CONTAINER_BENCH_DIR}/{rel}"
        # Removing an entry re-stamps the directory that held it, and that directory rides in
        # the big layer: measured, `site-packages` came out 11:54:04 in one bake and 11:58:23 in
        # the next, which is all it takes to give a 1.26 GB layer a new identity.
        for source in moved:
            rel = Path(source.removeprefix("./aside/"))
            for root in (frappe_bench_dir, context_dir / "workspace" / "aside"):
                for parent in (root / rel).parents:
                    if root not in parent.parents and parent != root:
                        break
                    os.utime(parent, (STAGED_MTIME, STAGED_MTIME))
        return moved

    @staticmethod
    def _rehydrate_sorted(root: Path) -> None:
        """Rebuild ``root`` so every directory's entries were created in sorted order.

        A layer's tar is written in the order the filesystem hands entries back, not sorted:
        measured, 200 files with identical content, modes and times, created in the opposite
        order, produced a different layer digest. Packages install in parallel, so their
        directory order varies from bake to bake, and that alone -- with every file, mode, owner
        and timestamp identical -- gave a 1.26 GB layer a new identity every time.

        Files are hardlinked rather than copied, and the original tree is removed afterwards, so
        nothing is duplicated on disk and no file reaches the image carrying a second link.
        """
        staged = root.with_name(root.name + ".sorted")
        shutil.rmtree(staged, ignore_errors=True)
        for parent, dirs, files in os.walk(root):
            dirs.sort()
            source = Path(parent)
            target = staged / source.relative_to(root)
            target.mkdir(parents=True, exist_ok=True)
            for name in sorted(dirs + files):
                entry = source / name
                landing = target / name
                if entry.is_symlink():
                    landing.symlink_to(entry.readlink())
                    os.utime(landing, (STAGED_MTIME, STAGED_MTIME), follow_symlinks=False)
                elif entry.is_dir():
                    landing.mkdir(exist_ok=True)
                    landing.chmod(stat.S_IMODE(entry.lstat().st_mode))
                else:
                    os.link(entry, landing)
        staged.chmod(stat.S_IMODE(root.lstat().st_mode))
        # Last: creating an entry re-stamps the directory that gained it, so every directory
        # above has just been restamped by the walk that filled it.
        for parent, dirs, _ in os.walk(staged):
            for name in [*dirs, ""]:
                os.utime(Path(parent) / name, (STAGED_MTIME, STAGED_MTIME), follow_symlinks=False)
        shutil.rmtree(root)
        staged.rename(root)

    @staticmethod
    def _volatile_install_records(frappe_bench_dir: Path) -> list[Path]:
        """Every ``.dist-info`` the installer wrote from a source tree rather than a wheel.

        Held apart for the same reason as an app's git history: these carry the wall-clock time
        of the install that wrote them, and a re-cloned source never hits the installer's cache,
        so they are rewritten on every bake. Measured: two installs of identical content, with
        identical file times, still produced different records -- the cache key sees more than
        content and times. Six such files were enough to re-stamp a 1.26 GB layer.

        Found by the ``uv_cache.json`` beside them, not by app name: a package installed from
        source need not be one of the bench's apps (frappe pulls one of its own dependencies
        that way, measured), and a package installed from a wheel never carries that file.
        """
        return [
            record.parent
            for record in sorted((frappe_bench_dir / "env" / "lib").glob("*/site-packages/*.dist-info/uv_cache.json"))
        ]

    @staticmethod
    def _restore_built_assets(frappe_bench_dir: Path, context_dir: Path, dist: dict[str, str]) -> None:
        """Put every moved ``public/dist`` back once the app image has been built.

        The companion image resolves each ``assets/<app>`` symlink into real files out of
        ``apps/<app>/.../public`` (:meth:`_materialize_assets`), so the staged tree has to be
        whole again before it runs -- otherwise the companion ships without a single bundle it
        exists to serve.
        """
        for source in dist:
            rel = source.removeprefix("./aside/")
            moved = context_dir / "workspace" / "aside" / rel
            if not moved.exists():
                continue
            target = frappe_bench_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(moved), str(target))

    @staticmethod
    def _split_copy_targets(frappe_bench_dir: Path) -> list[str]:
        """Paths, relative to the bench root, to give one ``COPY`` each: every app on its own,
        then one per remaining top-level entry, in a stable order.

        A layer is addressed by its own contents, so an app nobody touched is skipped on the
        push, on the download and -- the expensive part -- on the unpack. Measured on a test
        host: a one-file change in one of three pieces re-sent only that piece, and a server
        holding the previous image pulled the new one in 5s against 9s cold; the same tree built
        as ONE piece reused nothing and took as long as a cold pull. On the real ten-app image
        (7,149 MB over 434,173 files) the product's own app is 7% of the bytes.

        Sorted, because the order decides the layer order and a stable image is worth more than
        any arrangement: dedup works on content, not position, so nothing is gained by putting
        the volatile apps last.
        """
        targets: list[str] = []
        for entry in sorted(frappe_bench_dir.iterdir(), key=lambda p: p.name):
            if entry.name == "apps" and entry.is_dir() and not entry.is_symlink():
                apps = sorted(p.name for p in entry.iterdir())
                targets.extend(f"apps/{name}" for name in apps)
                if not apps:
                    targets.append("apps")
                continue
            targets.append(entry.name)
        return targets

    def _render_runtime_dockerfile(
        self, frappe_bench_dir: Path, out_dir: Path, dist: dict[str, str] | None = None
    ) -> Path:
        """Write this bake's runtime Dockerfile, rendered from the staged tree.

        Written OUTSIDE the build context (``out_dir`` is the context's parent): a Dockerfile
        inside it would be part of the context and change its hash on every bake.

        ``COPY`` creates the destination directory itself fresh -- 0755 and owned by the build,
        never carrying the staged directory's mode or owner, measured on a real bake where
        ``apps/frappe`` arrived 0755 and a container in gid 1000 could not write in it -- so
        EVERY destination, not only the parents invented along the way, needs its own
        ``chown``/``chmod g=u``. The two RUN lines touch directory inodes only, so neither copies
        the tree up on overlayfs the way a recursive one would.
        """
        targets = self._split_copy_targets(frappe_bench_dir)
        copies = [f"COPY --chown=frappe:frappe ./frappe-bench/{t} {CONTAINER_BENCH_DIR}/{t}" for t in targets]
        fixups = {"/workspace", CONTAINER_BENCH_DIR}
        for target in targets:
            fixups.add(f"{CONTAINER_BENCH_DIR}/{target}")
            if "/" in target:
                fixups.add(f"{CONTAINER_BENCH_DIR}/{target.rsplit('/', 1)[0]}")
        for source, destination in sorted((dist or {}).items()):
            copies.append(f"COPY --chown=frappe:frappe {source} {destination}")
            fixups.add(destination)
        fixed = " ".join(sorted(fixups))
        lines = [
            "ARG BASE_IMAGE=ghcr.io/rtcamp/frappe-manager-frappe:latest",
            "FROM ${BASE_IMAGE}",
            *copies,
            f"WORKDIR {CONTAINER_BENCH_DIR}",
            f"RUN chown frappe:frappe {fixed} && chmod g=u {fixed}",
            "RUN touch /etc/fm-group-shared",
            'ENTRYPOINT ["/bin/bash","/entrypoint.sh"]',
        ]
        path = out_dir / "runtime.Dockerfile"
        path.write_text("\n".join(lines) + "\n")
        return path

    def _nginx_dockerfile(self) -> Path:
        return self._build_context_file("nginx", "Dockerfile")

    @staticmethod
    def default_nginx_image(image: str) -> str:
        """The companion reference bake uses when the operator does not name one.

        ``name:tag`` -> ``name-nginx:tag``. Docker's ``name`` already folds in any domain and
        leading path segments, and they pass through untouched.

        This is bake CHOOSING a name for an image it is about to create, which is the one place
        in fm that may: everywhere downstream reads the pair that was recorded (the
        ``fm.nginx.image`` label, or ``[deployments]``) instead of reconstructing it, because a
        name reconstructed from another image's name is a guess about somebody else's artifact.

        A digest cannot be an output -- it is a hash of content that does not exist until the
        image is built -- so bake refuses one before it ever reaches here; a reference with no
        version has nothing for the companion to share.
        """
        ref = ImageRef.parse(image)
        if not ref.has_tag:
            raise BakeError(
                f"Cannot name a companion for {image!r}: it carries no version for the companion "
                f"to share. Pass --nginx-image to name one outright.",
            )
        return f"{ref.name}-nginx:{ref.tag}"

    def _seed_bench_skeleton(self, frappe_bench_dir: Path, base_image: str) -> None:
        """Create the minimal frappe-bench skeleton provisioning expects.

        Mirrors ``BenchDockerManager.create_compose_dirs`` (sans compose/nginx):
        base directories, ``apps.txt`` + ``common_site_config.json`` seeds, and
        the prebaked ``.uv``/``.fnm`` runtimes copied out of the base image.
        """
        for sub in ("sites", "apps", "logs", "config", "config/pids"):
            (frappe_bench_dir / sub).mkdir(parents=True, exist_ok=True)

        apps_txt = frappe_bench_dir / "sites" / "apps.txt"
        if not apps_txt.exists():
            apps_txt.write_text("frappe\n")

        common_site_config = frappe_bench_dir / "sites" / COMMON_SITE_CONFIG_FILE
        if not common_site_config.exists():
            # Frappe's own studio frontend does `import { socketio_port } from
            # "../../../../sites/common_site_config.json"`, so `{}` fails the asset build
            # outright with [MISSING_EXPORT] and no image is produced. The values must match
            # what a bench gets at runtime (bench_config.py), because the port is compiled
            # into the bundle this build emits.
            common_site_config.write_text(json.dumps({"webserver_port": 80, "socketio_port": 80}))

        uv_dir = frappe_bench_dir / ".uv"
        if not uv_dir.exists():
            host_run_cp(
                base_image,
                source=f"{CONTAINER_BENCH_DIR}/.uv",
                destination=str(uv_dir.absolute()),
                docker=self.docker_client,
            )

        fnm_dir = frappe_bench_dir / ".fnm"
        if not fnm_dir.exists():
            host_run_cp(
                base_image,
                source=f"{CONTAINER_BENCH_DIR}/.fnm",
                destination=str(fnm_dir.absolute()),
                docker=self.docker_client,
            )

    def _populate_context_from_workspace(self, dest_frappe_bench: Path) -> list[AppConfig]:
        """Snapshot the bench's on-disk frappe-bench into the build context (source=workspace).

        Copies code + venv + built assets as-is (no clone/install), excluding dev/site
        state (per-site data, logs, pids, sockets, caches, .git) so the image stays
        code+assets. Relies on fm's constant ``/workspace/frappe-bench`` container path,
        so the relocatable uv venv keeps working after the copy.
        """
        src = host_bench_dir(Path(self.bench_config.root_path).parent)
        if not src.is_dir():
            raise BakeError(f"Workspace not found for source=workspace: {src}")
        apps = self._derive_apps_list(require_git=False)  # provenance only; the copy below is the code
        self._copy_workspace(src, dest_frappe_bench)
        return apps

    @staticmethod
    def _copy_workspace(src: Path, dest: Path) -> None:
        """Filtered copy of a frappe-bench tree for a workspace-source bake.

        A site's own directory under ``sites/`` can hold gigabytes of uploads, private files
        and DB backups. Excluding it in copytree's ``ignore`` callback -- not with a post-copy
        ``rmtree`` -- means that data is never read off disk at all, so peak staging disk use
        during a bake is the code+assets size, never the whole bench.
        """
        sites_dir = src / "sites"
        logs_dir = src / "logs"
        pids_dir = src / "config" / "pids"
        uv_cache_dir = src / ".uv" / "cache"
        base_ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.sock", ".cache", ".git")
        keep_in_sites = ("assets", "apps.txt", "apps.json")

        def ignore(dirpath: str, names: list[str]) -> set[str]:
            skip = set(base_ignore(dirpath, names))
            path = Path(dirpath)
            if path == sites_dir:
                skip |= {n for n in names if n not in keep_in_sites}
            elif path in (logs_dir, pids_dir, uv_cache_dir):
                skip |= set(names)
            return skip

        shutil.copytree(
            src,
            dest,
            symlinks=True,  # preserve the relocatable venv's /workspace/... symlinks
            ignore=ignore,
        )
        sites = dest / "sites"
        if not sites.is_dir():
            sites.mkdir(parents=True, exist_ok=True)
        _materialize_bench_dirs(dest)
        # B124: `ignore` above skips .uv/cache's CONTENTS (never read off disk, same reasoning
        # as sites/logs/pids), but the directory itself needs to exist whether or not the source
        # bench had ever used uv -- runtime points UV_CACHE_DIR at it unconditionally.
        _clear_uv_cache(dest)
        # Reseed minimal sites files (the real ones are volume-mounted at runtime).
        apps_txt = sites / "apps.txt"
        if not apps_txt.exists():
            apps_txt.write_text("frappe\n")
        (sites / COMMON_SITE_CONFIG_FILE).write_text("{}")

    def _relocate_assets(self, frappe_bench_dir: Path) -> None:
        """Move built assets from ``sites/assets`` to bench-root ``assets/``, leaving
        ``sites/assets`` a symlink to it.

        Frappe's atomic config writer (temp file + ``os.replace``) needs an image bench's
        ``sites/`` to be a plain directory a mount bind can cover wholesale; real asset files
        baked INSIDE it would be masked by that bind. Moving them to the bench root and
        symlinking back keeps the app image self-consistent when run without binds too (the
        symlink resolves to the image's own copy). The per-app symlink farm inside stays valid
        untouched: it targets ``apps/<app>/...``, which does not move.
        """
        sites_assets = frappe_bench_dir / "sites" / "assets"
        assets_dir = frappe_bench_dir / "assets"
        if sites_assets.is_dir() and not sites_assets.is_symlink():
            shutil.move(str(sites_assets), str(assets_dir))
        else:
            assets_dir.mkdir(parents=True, exist_ok=True)
            if sites_assets.exists() or sites_assets.is_symlink():
                sites_assets.unlink()
        sites_assets.symlink_to(f"{CONTAINER_BENCH_DIR}/assets")

    def _apply_includes(self, frappe_bench_dir: Path, includes: list[str]) -> None:
        """Copy extra host paths into the build context (``[build].include``).

        Each entry is ``src`` or ``src:dest``; ``dest`` is relative to
        ``/workspace/frappe-bench`` (defaults to the src basename). Applied after
        the source populates the tree, so includes override existing files.
        """
        for entry in includes:
            src_str, _, dest_str = entry.partition(":")
            src = Path(src_str).expanduser()
            if not src.exists():
                raise BakeError(f"--include source not found: {src_str}")
            dest_rel = dest_str or src.name
            if dest_rel.startswith("/") or ".." in Path(dest_rel).parts:
                raise BakeError(
                    f"--include destination must be relative and inside the bench (no '..'): {dest_rel!r}",
                )
            dest = frappe_bench_dir / dest_rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dest, symlinks=True, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dest)
            self.output.info(f"Included {src_str} -> frappe-bench/{dest_rel}")

    def _apply_group_share(self, frappe_bench_dir: Path) -> None:
        """Make the staged tree group-writable (``g=u``) so a container running under a host
        uid with no account in the image can write through its supplementary gid-1000 group
        instead of ``update_uid_gid``'s per-file chown walk, and stamp every entry with
        :data:`STAGED_MTIME` on the same walk so an unchanged app keeps its layer identity.

        Run on the STAGING copy, before ``_buildx``, so the modes ride inside the
        ``COPY --chown=frappe:frappe`` layers of the rendered Dockerfile. A ``RUN chmod`` done inside
        the image instead would copy up the whole baked tree into its own layer on overlayfs
        (measured: 4.65GB for one layer) -- the same cost this is meant to remove.

        The bench ROOT itself is chmod'd too, not just its contents, for every build that reads
        the staged tree directly (`[build].source = "workspace"` reuses it on disk, and it is
        what a manual inspection of the context would see). The image's own
        `/workspace/frappe-bench` and every parent a nested COPY invents are set separately, in
        the rendered Dockerfile instead: COPY creates those destination directories fresh rather
        than carrying the staging parent's own mode onto them (measured), unlike everything
        copied INTO them, which does keep the mode set here.

        ``.ssh`` is pruned outright, directories and contents: OpenSSH refuses a
        group-accessible private key outright, and ``[build].include`` is how deploy keys land
        in the tree. A FILE outside ``.ssh`` that already carries zero group bits (an included
        deploy key or ``.pem`` dropped elsewhere) is left alone for the same reason: there is
        nothing to widen yet, only a new permission to invent. A directory is always widened
        regardless, since its mode guards traversal rather than secret content.
        """
        self._share_one(frappe_bench_dir)
        for root, dirs, files in os.walk(frappe_bench_dir):
            if ".ssh" in dirs:
                dirs.remove(".ssh")
            for name in dirs + files:
                self._share_one(Path(root) / name)

    @staticmethod
    def _share_one(path: Path) -> None:
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return
        # Symlinks carry no mode of their own worth widening, but their time is in the layer
        # exactly like a file's, so they are stamped before the mode check returns.
        os.utime(path, (STAGED_MTIME, STAGED_MTIME), follow_symlinks=False)
        if stat.S_ISLNK(mode):
            return
        current = stat.S_IMODE(mode)
        if not stat.S_ISDIR(mode) and not current & stat.S_IRWXG:
            return
        shared = (current & ~stat.S_IRWXG) | ((current & stat.S_IRWXU) >> 3)
        if shared != current:
            path.chmod(shared)

    @staticmethod
    def parse_manifest_architectures(manifest_json: str) -> set[str] | None:
        """Architectures offered by a ``docker manifest inspect`` output.

        None when undeterminable (single image manifest, garbage) -- callers
        must treat that as "cannot prove unsupported", never as a failure.
        Buildx attestation entries (architecture "unknown") are ignored.
        """
        try:
            data = json.loads(manifest_json)
        except (ValueError, TypeError):
            return None
        manifests = data.get("manifests") if isinstance(data, dict) else None
        if not manifests:
            return None
        arches = {entry.get("platform", {}).get("architecture") for entry in manifests if isinstance(entry, dict)}
        arches -= {None, "unknown"}
        return arches or None

    def _ensure_base_image(self, base_image: str) -> None:
        """Put ``base_image`` on the daemon before anything runs it.

        Every later step assumes it is there: the skeleton seed and the provisioning containers
        run it with `--pull never` (the loaded-not-pulled trap that default exists for), and the
        runtime build takes it as its FROM. On a machine that has never run a bench -- every CI
        runner, which is what a bake is FOR -- the first of those fails with docker's own
        `No such image`, which names no registry, no login state and no next command.
        """
        from frappe_manager.site_manager.modules.transport import TransportError, fetch_one

        try:
            fetch_one(self.docker_client, base_image, output=self.output)
        except TransportError as e:
            raise BakeError(str(e)) from e

    def _check_base_image_platform(self, base_image: str, platform: str) -> None:
        """Fail fast when the base image provably lacks the target platform.

        A local copy of the right arch satisfies (offline-friendly). Otherwise
        the registry manifest list decides: target arch missing -> BakeError
        BEFORE provisioning starts, instead of docker's mid-bake 'no matching
        manifest' error. Inspection failures stay silent (docker will enforce
        reality later anyway).
        """
        want = platform.rsplit("/", maxsplit=1)[-1]
        try:
            result = run_command_with_exit_code(
                ["docker", "image", "inspect", base_image, "--format", "{{.Architecture}}"],
                stream=False,
            )
            if "".join(result.stdout).strip() == want:
                return
        except Exception:
            pass
        try:
            result = run_command_with_exit_code(["docker", "manifest", "inspect", base_image], stream=False)
            arches = self.parse_manifest_architectures("".join(result.stdout))
        except Exception:
            return
        if arches and want not in arches:
            raise BakeError(
                f"Base image {base_image} is not available for {platform} "
                f"(published architectures: {', '.join(sorted(arches))}). "
                f"Every bake starts FROM this image, so a {platform} build of it must exist first: "
                f"either target one of the published architectures via build.platform, or build/push "
                f"the base for {platform} yourself and point build.base_image at it.",
            )

    def bake(
        self, tag: str | None = None, push: bool | None = None, nginx_tag: str | None = None, load: bool = True
    ) -> str:
        """Provision -> build the runtime image (+ optional registry push). Returns the built tag.

        ``tag`` overrides the auto-generated ``<repo>:<ts>-<sha>`` when given, ``nginx_tag`` the
        companion's ``<repo>-nginx:<tag>``. ``push`` forces (``True``) or suppresses (``False``)
        the registry push; ``None`` (default) falls back to ``[build].push``.

        ``load=False`` sends the build straight to the registry instead of through the local
        daemon. Measured on a 6.5 GB bench tree: 287 s loading then pushing, 248 s going straight
        there, the difference being the unpack every layer gets on its way into the daemon and
        the re-read the push then performs. It leaves nothing on the builder, so it is only
        available with a push.

        Bake is the ONE place that may choose the companion's name, because it is naming
        something it is about to create. What it must not do is leave that choice to be
        reconstructed later from the name: the chosen reference is stamped onto the app image as
        ``fm.nginx.image``, so every consumer reads the pair instead of deriving it.
        """
        if not load and not self._should_push(push):
            raise BakeError(
                "--no-load sends the build straight to the registry, so without a push the image "
                "would land nowhere. Add --push, or set [build].push.",
            )
        base_image = self.resolve_base_image()
        self._assert_buildx()
        self._ensure_base_image(base_image)
        tag = tag or self.resolve_tag()
        # Before the app image is built, because it is stamped INTO that image.
        nginx_tag = nginx_tag or self.default_nginx_image(tag)
        # Exposed so a caller (fmx bake --json) reports the companion bake actually chose, instead
        # of re-deriving it from the app tag -- which would silently diverge from --nginx-image.
        self.nginx_tag = nginx_tag

        self.output.info(f"Baking image {tag}")
        self.output.info(f"Companion image: {nginx_tag}")
        self.output.info(f"Base image: {base_image}")

        build_config = self.bench_config.build
        source_kind = (build_config.source if build_config else None) or "provision"
        configured = build_config.platform if build_config else None
        platform, cross_info = self.resolve_target_platform(configured, self._daemon_arch(), source_kind)
        if platform:
            self.output.info(f"Target platform: {platform} (from config)")
        if cross_info:
            self.output.warning(cross_info)
        if platform:
            self._check_base_image_platform(base_image, platform)

        # The two image builds get --platform explicitly. This env var is still set
        # because it also steers the PROVISIONING containers that run before them, which
        # take no platform argument of their own. Restored in finally.
        prior_platform = os.environ.get("DOCKER_DEFAULT_PLATFORM")
        if platform:
            os.environ["DOCKER_DEFAULT_PLATFORM"] = platform

        context_dir = Path(tempfile.mkdtemp(prefix="fm-bake-", dir=_bake_tempdir_base()))
        try:
            frappe_bench_dir = host_bench_dir(context_dir)
            source = (self.bench_config.build.source if self.bench_config.build else None) or "provision"

            if source == "workspace":
                self.output.change_head("Snapshotting bench workspace")
                apps = self._populate_context_from_workspace(frappe_bench_dir)
                self.bench_config.apps_list = apps
                self.output.info(f"Baking apps (workspace snapshot): {', '.join(a.name for a in apps)}")
            else:
                frappe_bench_dir.mkdir(parents=True, exist_ok=True)

                self.output.change_head("Resolving bench apps")
                apps = self._resolve_bake_apps()
                self.bench_config.apps_list = apps
                self.output.info(f"Baking apps: {', '.join(a.name for a in apps)}")

                # B158: every one of these gets a fresh clone below (the build context is a brand
                # new temp dir, never a workspace with apps already on disk), so all of them need
                # checking -- an unreachable or private repo must refuse here, before the base
                # image is pulled apart for .uv/.fnm or any container runs.
                self.output.change_head(f"Validating {len(apps)} app repositories")
                validation_result = AppConfig.validate_repos_batch(apps, self.bench_config.github_token)
                for result in validation_result.results:
                    if result.success:
                        self.output.info(result.display_message, emoji_code=":white_check_mark:")
                    else:
                        self.output.display_error(result.display_message, emoji_code=":cross_mark:")
                if not validation_result.all_valid:
                    raise BakeError(validation_result.failure_summary)

                self.output.change_head("Preparing build context")
                self._seed_bench_skeleton(frappe_bench_dir, base_image)

                app_manager = BenchAppManager(
                    bench_name=self.bench_config.name,
                    bench_path=context_dir,
                    docker_client=self.docker_client,
                    bench_config=self.bench_config,
                    output_handler=self.output,
                    provision_image=base_image,
                    provision_cache_dir=_provision_cache_dir(),
                )

                self.apply_build_overrides(self.bench_config, self.output)
                self.output.change_head("Provisioning apps into build context")
                provision(
                    app_manager,
                    apps,
                    output=self.output,
                    use_uv=self.bench_config.use_uv,
                    github_token=self.bench_config.github_token,
                    use_run=True,
                )
                # B124: UV_CACHE_DIR (bench_app.py) points straight at this bind-mounted
                # directory, so `provision`'s pip/uv installs leave their wheel cache sitting in
                # the build context -- hundreds of MB that would otherwise ride into the image.
                _clear_uv_cache(frappe_bench_dir)
            self.output.change_head("Relocating built assets")
            self._relocate_assets(frappe_bench_dir)

            includes = (self.bench_config.build.include if self.bench_config.build else None) or []
            if includes:
                self.output.change_head("Applying extra includes")
                self._apply_includes(frappe_bench_dir, includes)

            self.output.change_head("Sharing staged tree by group")
            self._strip_bytecode(frappe_bench_dir)
            self._apply_group_share(frappe_bench_dir)

            self.output.change_head(f"Building runtime image {tag}")
            py_version = read_bench_python_version(frappe_bench_dir)
            node_version = read_bench_node_version(frappe_bench_dir)
            # Written into image labels and nowhere an operator reads: "which Python and Node did
            # this image get?" meant docker inspect.
            self.output.info(f"Baking with Python {py_version}, Node {node_version}")
            git_src = (
                host_bench_dir(Path(self.bench_config.root_path).parent) if source == "workspace" else frappe_bench_dir
            )
            app_refs = read_bench_app_refs(git_src)
            labels = {
                "fm.python.version": py_version,
                "fm.node.version": node_version,
                "fm.apps": json.dumps(app_refs, separators=(",", ":")) if app_refs else None,
                # The pair, recorded on the artifact itself. It is the only carrier that crosses
                # machines: a CI bake and a switch on another host share no state but the image.
                "fm.nginx.image": nginx_tag,
                # Ownership, asked of the daemon later. A baked image's NAME is whatever the
                # operator chose, so nothing in the reference identifies it as fm's -- which is why
                # `fm self uninstall` kept every baked image while claiming to remove what fm built.
                BAKED_LABEL: "true",
                # WHICH bench built it, on the same terms as ownership above. `fm.baked` says the
                # image is fm's; without this nothing says whose, so deleting a bench could not
                # offer its images without guessing from the reference. A standalone bake belongs
                # to no bench and carries no name here.
                "fm.bench": getattr(getattr(self, "bench_config", None), "name", None),
            }
            extra = ["--build-arg", f"BASE_IMAGE={base_image}"]
            for _k, _v in labels.items():
                if _v:
                    extra += ["--label", f"{_k}={_v}"]
            # After the labels above: those are read from the refs inside each app's `.git`,
            # which this moves out of the app directory.
            aside = self._stage_volatile_paths_aside(frappe_bench_dir, context_dir)
            self._rehydrate_sorted(context_dir / "workspace")
            dockerfile = self._render_runtime_dockerfile(frappe_bench_dir, context_dir, aside)
            # Exposed alongside nginx_tag: fmx bake --json reports whether THIS run reached the
            # registry rather than re-deriving it from [build].push.
            self.pushed = self._should_push(push)
            direct = self.pushed and not load
            self._buildx(
                dockerfile=dockerfile,
                tag=tag,
                context=context_dir / "workspace",
                platform=platform,
                extra=extra,
                load=load,
            )

            self.output.effect(f"Built image: {tag}", emoji_code=":white_check_mark:")

            self._restore_built_assets(frappe_bench_dir, context_dir, aside)
            self._build_nginx_image(frappe_bench_dir, nginx_tag, platform=platform, load=load)

            if self.pushed and not direct:
                self._push_images([tag, nginx_tag])
            elif direct:
                for pushed_tag in (tag, nginx_tag):
                    self.output.effect(f"Pushed {pushed_tag}", emoji_code=":white_check_mark:")
                self.output.info("Not on this host: the build went straight to the registry")
            else:
                # The next host's `fm switch` depends on this, and the silence after "Built
                # image: X" read exactly like a push that had happened.
                self.output.info(f"Not pushed: {tag} exists only on this host")

            # NOTE: local tag pruning is opt-in via `fm prune` / `--keep N` on deploy/switch.
            return tag
        finally:
            if platform:
                if prior_platform is None:
                    os.environ.pop("DOCKER_DEFAULT_PLATFORM", None)
                else:
                    os.environ["DOCKER_DEFAULT_PLATFORM"] = prior_platform
            shutil.rmtree(context_dir, ignore_errors=True)

    def _should_push(self, push: bool | None) -> bool:
        """Resolve the push decision: the explicit flag wins, else ``[build].push``.

        The registry host is encoded in the top-level ``image`` (e.g.
        ``localhost:5000/rtest``), and authenticating to it is docker's job, not fm's:
        ``~/.docker/config.json`` already holds credentials, with helpers fm cannot reach.
        """
        if push is not None:
            return push
        build = self.bench_config.build
        return bool(build and build.push)

    def _push_images(self, tags: list[str]) -> None:
        push_images(self.docker_client, tags, output=self.output)

    def _assert_buildx(self) -> None:
        """Fail early and clearly when the buildx plugin is absent."""
        try:
            run_command_with_exit_code(["docker", "buildx", "version"], stream=False, capture_output=True)
        except Exception as e:
            raise BakeError(
                "docker buildx is not available, and fmx builds images with it. It ships with "
                "current Docker Engine and Docker Desktop; on a slim install add the "
                "docker-buildx-plugin package.",
            ) from e

    def _buildx(
        self, *, dockerfile: Path, tag: str, context: Path, platform: str | None, extra: list[str], load: bool = True
    ) -> None:
        """Run one ``docker buildx build``, loading the result or pushing it straight to a registry.

        An output is not optional here, and it is the one thing to know about buildx
        versus ``docker build``: buildx does not guess where the image goes, so without
        an explicit output the tag would exist nowhere afterwards. Loading is the default
        because everything downstream expects the image on the daemon: the pre-flight
        ``docker run`` on the new tag, the ``image_present`` check that lets a same-host
        ``fm switch`` skip the registry, and the push step that follows a bake. A bake that
        only feeds a registry gives all three up and gets the unpack back.

        That is also why a multi-platform bake is refused rather than attempted (see
        ``resolve_target_platform``): docker cannot load a manifest list into a daemon,
        so multi-arch has to be pushed straight to a registry from a container-driver
        builder, which fm does not manage.
        """
        cmd = ["docker", "buildx", "build", "--load" if load else "--push", "-f", str(dockerfile), "-t", tag]
        if platform:
            cmd += ["--platform", platform]
        cmd += extra
        cmd.append(str(context))
        # `auto` hands the terminal to buildkit, which is the only way to keep its live, in-place
        # progress -- and the only way its output reaches nothing but the screen. Any other mode
        # says nobody is watching a redraw, so the build is read through fm and lands in the file.
        if self.output.progress_mode == "auto":
            run_command_with_exit_code(cmd, stream=False, capture_output=False)
            return
        self.output.live_lines(
            cast("Iterator[tuple[str, bytes]]", run_command_with_exit_code(cmd, stream=True)),
            line_filters=DOCKER_LINE_NOISE,
        )

    def _build_nginx_image(
        self, frappe_bench_dir: Path, nginx_tag: str, platform: str | None = None, load: bool = True
    ) -> str:
        """Build the app-nginx assets image under the reference ``bake`` already chose.

        Every baked app image gets one, unconditionally: ``ImageShape.image("nginx")``
        derives this exact tag and an image-mode deploy pins compose to it before
        checking anything exists, so a companion this build skipped would leave compose
        pinned to an image that was never built (and the deploy's health-gate rollback
        never sees a "no such image" failure to catch, because that throws before the
        gate runs). A bench with no built assets at all (``--bench-only``, or a
        ``[build].source = "workspace"`` snapshot that never ran ``bench build``) still
        gets a real companion; the Dockerfile's ``COPY assets ...`` just resolves
        an empty staged directory, and nginx serves nothing under ``/assets`` rather
        than the image not existing.

        The nginx Dockerfile's ``app-assets`` target COPYs the built ``assets/`` tree (bench
        root, NOT ``sites/assets``: the app image keeps real asset files there and only a
        symlink at ``sites/assets``) into the image at ``/workspace/frappe-bench/assets``.
        nginx's doc root stays ``sites/``; a mount's or the app image's own
        ``sites/assets -> .../assets`` symlink resolves the request once the whole ``sites/``
        directory is bind-mounted in. We build with the provisioned ``frappe-bench`` tree as
        the context and stage the small nginx build files
        (template.conf/502.html/entrypoint.sh) into it so the base-stage COPYs resolve from
        the same single context.
        """
        assets_dir = frappe_bench_dir / "assets"
        nginx_dockerfile = self._nginx_dockerfile()
        # Build from a staging context with app assets resolved to REAL files. Each
        # `assets/<app>` symlinks into `apps/<app>/.../public`, but the nginx image
        # has no `apps/`, so the symlink would dangle at runtime (assets 404).
        staging = Path(tempfile.mkdtemp(prefix="fm-bake-nginx-", dir=_bake_tempdir_base()))
        try:
            if assets_dir.is_dir():
                self._materialize_assets(assets_dir, frappe_bench_dir, staging / "assets")
            else:
                # No built assets at all: stage an empty dir anyway so the Dockerfile's
                # `COPY assets ...` has something to resolve. nginx's `try_files` under
                # `/assets` falls through to the webserver per-request either way, so an empty
                # root at boot is harmless.
                (staging / "assets").mkdir(parents=True, exist_ok=True)
            for fname in ("template.conf", "502.html", "entrypoint.sh"):
                src = nginx_dockerfile.parent / fname
                if not src.exists():
                    raise BakeError(f"Missing nginx build file: {src}")
                shutil.copy2(src, staging / fname)

            self.output.change_head(f"Building app-nginx image {nginx_tag}")
            companion_labels = ["--label", f"{BAKED_LABEL}=true"]
            # The owner goes on the companion as well as the app image. Reading it off the app
            # image's `fm.nginx.image` is the normal route, but that route disappears the moment
            # someone removes the app image by hand, and an unattributable companion is exactly
            # what nothing can reclaim.
            bench_name = getattr(getattr(self, "bench_config", None), "name", None)
            if bench_name:
                companion_labels += ["--label", f"fm.bench={bench_name}"]
            self._buildx(
                dockerfile=nginx_dockerfile,
                tag=nginx_tag,
                context=staging,
                platform=platform,
                extra=["--target", "app-assets", *companion_labels],
                load=load,
            )
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        self.output.effect(f"Built image: {nginx_tag}", emoji_code=":white_check_mark:")
        return nginx_tag

    def _materialize_assets(self, assets_dir: Path, frappe_bench_dir: Path, dest: Path) -> None:
        """Copy bench-root ``assets/`` into ``dest`` with app symlinks resolved to real files.

        Each ``assets/<app>`` is a symlink to an absolute *container* path
        (``/workspace/frappe-bench/apps/<app>/.../public``) that does not exist on the
        host, so a naive dereference yields nothing. Remap that container path back to the
        provisioned host tree so the built bundles land as real files (the nginx image has
        no ``apps/`` for the symlink to resolve at runtime).
        """
        container_root = CONTAINER_BENCH_DIR
        dest.mkdir(parents=True, exist_ok=True)
        for entry in assets_dir.iterdir():
            out = dest / entry.name
            if entry.is_symlink():
                link = str(entry.readlink())
                if link.startswith(container_root):
                    real = frappe_bench_dir / link[len(container_root) :].lstrip("/")
                elif Path(link).is_absolute():
                    real = Path(link)
                else:
                    real = entry.parent / link
                if not real.exists():
                    # Dropped silently, this app's /assets/<name> 404s in production after a bake
                    # whose output was all success lines.
                    self.output.warning(
                        f"Asset link {entry.name} points at {real}, which does not exist; it is not in the "
                        "image, so that app's static files will 404."
                    )
                    continue
                if real.is_dir():
                    shutil.copytree(real, out, symlinks=False, ignore_dangling_symlinks=True)
                else:
                    shutil.copy2(real, out)
            elif entry.is_dir():
                shutil.copytree(entry, out, symlinks=False, ignore_dangling_symlinks=True)
            else:
                shutil.copy2(entry, out)
