#!/usr/bin/env python3
"""Convert an existing mount-runtime bench to image runtime, in place.

fmx fixes runtime at create: `fmx create --runtime` decides it, `fmx bake` refuses to hand an
image to a mount bench, and no command changes it afterwards. This does what create would have
done, for a bench that already exists and already holds data.

The two runtimes differ in exactly two things: which image each service runs, and what is bound
into it. Mount binds ./workspace whole; image binds workspace/frappe-bench's sites, logs and
config -- directories the mount bench already has, with the same content, at the same container
paths. So the site tree stays where it is and the database is never touched.

Unsupported path: this writes the bench's own record and re-renders its compose through fmx's
objects, and asks the model to validate the result rather than bypassing it. Prove it on a bench
you can lose before running it on one you cannot.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("bench", help="Bench name, as 'fmx list' shows it.")
    parser.add_argument(
        "--image",
        default=None,
        help="Image repository to bake into, without a tag. Defaults to the bench's [image], else fmx-local/<bench>.",
    )
    parser.add_argument("--tag", default=None, help="Tag to build. Default: bake's own <timestamp>-<sha>.")
    parser.add_argument(
        "--app-image",
        default=None,
        help="Skip the bake and adopt an image that already exists (repo:tag). Its companion is <repo>-nginx:<tag> unless --nginx-image says otherwise.",
    )
    parser.add_argument("--nginx-image", default=None, help="Companion assets image (repo:tag).")
    parser.add_argument(
        "--disable-developer-mode",
        action="store_true",
        help="Turn developer_mode off as part of the conversion. An image bench cannot run with it on: DocType authoring writes app files into a container layer the next deploy discards.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Say what would change and build nothing.")
    parser.add_argument(
        "--no-recreate",
        action="store_true",
        help="Write the record and the compose, but leave the containers alone. They keep running the mount shape until the next start.",
    )
    parser.add_argument(
        "--keep-release",
        action="store_true",
        help="After flattening the release layout, keep the old release directory instead of deleting it. It holds the apps and the virtualenv, which the image now carries.",
    )
    return parser.parse_args(argv)


def adopt_image(bench, output, app_image: str, nginx_image: str | None) -> tuple[str, str]:
    """Put a CI-built image pair on this daemon and return it.

    Nothing is baked here: an asset build on a live host costs minutes and gigabytes, and it is
    the step that fails first when the disk is short. The companion is READ, never derived --
    every fmx bake stamps it into the image's own `fm.nginx.image` label, which travels with the
    artifact, so a bake in CI and a conversion on the server agree without sharing anything else.
    """
    from frappe_manager.site_manager.modules.transport import (
        TransportError,
        fetch_image,
        resolve_recorded_nginx_image,
    )

    companion = nginx_image or resolve_recorded_nginx_image(bench.docker_client, app_image, output=output)
    if not companion:
        raise TransportError(
            f"'{app_image}' carries no recorded nginx companion, so it was not built by fmx or predates "
            f"the fm.nginx.image label. Pass --nginx-image to name the companion explicitly."
        )
    fetch_image(bench.docker_client, app_image, companion, output=output)
    return app_image, companion


def image_apps(docker, image: str) -> str:
    """What the image says it was built from, out of its own `fm.apps` label.

    Printed rather than enforced: the operator is adopting an image built elsewhere, and the one
    thing worth seeing before the swap is which app refs went into it.
    """
    try:
        return docker.image_labels(image).get("fm.apps") or ""
    except Exception:
        return ""


def flatten_release_layout(bench, output, keep_release: bool) -> None:
    """Make ``workspace/frappe-bench`` a real directory again.

    A bench deployed by frappe-deployer has `frappe-bench` as a symlink to `release_<stamp>`,
    and that layout exists to swap code between releases. An image bench's code lives in the
    image, so after a conversion the symlink points at a directory holding one live copy of
    apps and a virtualenv that nothing reads, and a bind that follows a symlink is resolved
    once, at container creation, so the indirection can only mislead from here on.

    The three directories an image bench binds -- sites, logs, config -- move into the real
    directory by rename, which is instant and never copies site data.

    Containers MUST be stopped first: their existing mounts resolve to the release directory's
    inode, so moving it under a running container leaves it writing into a directory nothing
    serves from.
    """
    workspace = bench.path / "workspace"
    link = workspace / "frappe-bench"
    if not link.is_symlink():
        return

    release = link.resolve()
    output.print(f"Flattening the release layout: {release.name} becomes workspace/frappe-bench")

    staging = workspace / "frappe-bench.new"
    staging.mkdir()
    for name in ("sites", "logs", "config"):
        source = release / name
        if source.exists():
            source.rename(staging / name)

    link.unlink()
    staging.rename(link)

    if keep_release:
        output.print(f"Kept {release.name}; it holds the apps and virtualenv the image now carries.")
        return
    shutil.rmtree(release, ignore_errors=True)
    output.print(f"Removed {release.name}")


def materialize_escaping_links(bench, output) -> None:
    """Move in everything the bench reaches through a symlink pointing outside its own tree.

    frappe-deployer keeps the data that must outlive a release in `workspace/deployment-data`
    and symlinks it into the bench: the site's `public`, `private`, `logs` and `locks`,
    `sites/common_site_config.json`, and the bench's `config` and `logs`. A mount bench binds
    the whole workspace, so those links resolve; an image bench binds only sites, logs and
    config, and every link reaching above them dangles INSIDE the container while still
    resolving on the host. Measured on a real conversion: the site answered 500, uploads and
    the common config were unreachable, and `bench clear-cache` died opening a log file.

    The target is moved into the link's place rather than copied: same filesystem, instant,
    and it leaves nothing behind for a later deploy to write into by mistake.
    """
    root = (bench.path / "workspace" / "frappe-bench").resolve()
    moved = 0
    for link in sorted(p for p in root.rglob("*") if p.is_symlink()):
        try:
            target = link.resolve(strict=True)
        except OSError:
            continue
        if root in target.parents or target == root:
            continue
        link.unlink()
        target.rename(link)
        moved += 1
        output.print(f"Moved in {link.relative_to(root)}, which pointed outside the bench")
    if moved:
        output.print(f"Materialised {moved} path(s) the image bench could not have reached")


def _refusal(config, bench_name: str, disable_developer_mode: bool) -> str | None:
    """Why this bench cannot be converted, or None."""
    from frappe_manager.site_manager.bench_config import BenchRuntime

    if config.runtime == BenchRuntime.image:
        return f"'{bench_name}' already runs an image. Nothing to convert."
    if config.developer_mode and not disable_developer_mode:
        return (
            f"'{bench_name}' runs with developer_mode on, which an image bench cannot: DocType "
            f"authoring writes app files into the container layer and the next deploy discards them. "
            f"Pass --disable-developer-mode to turn it off as part of the conversion, or leave this "
            f"bench on mount."
        )
    return None


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    from frappe_manager.output_manager.globals import set_global_output_handler
    from frappe_manager.output_manager.rich_output import RichOutputHandler

    output = RichOutputHandler()
    set_global_output_handler(output)

    from frappe_manager import CLI_BENCH_CONFIG_FILE_NAME, CLI_BENCHES_DIRECTORY
    from frappe_manager.services_manager.services import ServicesManager
    from frappe_manager.site_manager.bench_config import BenchConfig, BenchRuntime, Deployment, Deployments
    from frappe_manager.site_manager.site import Bench

    config_path: Path = CLI_BENCHES_DIRECTORY / args.bench / CLI_BENCH_CONFIG_FILE_NAME
    if not config_path.exists():
        output.display_error(f"Bench '{args.bench}' not found ({config_path} missing).")
        return 2

    config = BenchConfig.import_from_toml(config_path)

    refusal = _refusal(config, args.bench, args.disable_developer_mode)
    if refusal:
        output.display_error(refusal)
        return 2

    repo = args.image or config.image or f"fmx-local/{args.bench}"

    if args.dry_run:
        output.print(f"{args.bench}: mount -> image")
        output.print(f"  image      {args.app_image or f'{repo}:<baked tag>'}")
        output.print("  binds      ./workspace  ->  workspace/frappe-bench's sites, logs, config")
        link = config_path.parent / "workspace" / "frappe-bench"
        if link.is_symlink():
            kept = " (kept)" if args.keep_release else " (deleted: the image carries its apps and virtualenv)"
            output.print(f"  layout     {link.resolve().name} becomes a real workspace/frappe-bench{kept}")
        if config.developer_mode:
            output.print("  developer_mode  true -> false")
        output.print("  the site tree, the database and the certificates are untouched")
        return 0

    # init() is what builds the proxy paths and the database manager a Bench reads on
    # construction; the CLI's own callback does this before any command runs.
    services = ServicesManager(output_handler=output)
    services.init()
    bench = Bench.get_object(args.bench, services, output_handler=output)

    if args.app_image:
        from frappe_manager.site_manager.modules.transport import TransportError

        try:
            app_image, nginx_image = adopt_image(bench, output, args.app_image, args.nginx_image)
        except TransportError as e:
            output.display_error(str(e))
            return 1

        baked_apps = image_apps(bench.docker_client, app_image)
        if baked_apps:
            output.print(f"The image was built from: {baked_apps}")
    else:
        from frappe_manager.site_manager.modules.bake import BakeManager

        bench.bench_config.image = repo
        bake_manager = BakeManager(bench.bench_config, output_handler=output)
        app_image = bake_manager.bake(tag=args.tag, push=False, nginx_tag=args.nginx_image)
        nginx_image = bake_manager.nginx_tag

    now = datetime.now(UTC).isoformat()

    bench.bench_config.runtime = BenchRuntime.image
    bench.bench_config.image = repo
    if args.disable_developer_mode:
        bench.bench_config.developer_mode = False
        # bench_config alone is fmx's own record; frappe reads common_site_config.json, and the
        # bench is about to come up on an image that cannot serve developer mode at all.
        bench.set_common_bench_config({"developer_mode": False})

    deployments = bench.bench_config.deployments or Deployments()
    deployments.current = Deployment(
        app_image=app_image,
        nginx_image=nginx_image,
        deployed_at=now,
        migrate_status="skipped",
    )
    deployments.last_at = now
    deployments.history = [*deployments.history, deployments.current]
    bench.bench_config.deployments = deployments

    # The model holds the runtime rules (an image reference that names a version, no developer
    # mode); asking it here means a half-converted bench is refused before anything is written.
    bench.bench_config.assert_runtime_coherent()
    bench.save_bench_config(print_message=False)

    # Before any path is moved: a running container's binds already resolve to the release
    # directory, and the recreate at the end is what re-resolves them.
    bench.docker_ops.stop()
    flatten_release_layout(bench, output, keep_release=args.keep_release)
    materialize_escaping_links(bench, output)

    # A mount bench's sites/assets is a real directory of build output; an image bench needs
    # fmx's symlink to the assets baked OUTSIDE the sites bind. fmx refuses to replace a real
    # directory there (it may be user data), so the conversion moves it aside and lets the
    # render put the link in its place -- left alone, every asset 404s.
    sites_assets = bench.path / "workspace" / "frappe-bench" / "sites" / "assets"
    if sites_assets.exists() and not sites_assets.is_symlink():
        stale = sites_assets.with_name(f"assets.mount-{now[:19].replace(':', '')}")
        sites_assets.rename(stale)
        output.print(f"Moved the workspace's built assets to {stale.name}; the image carries its own.")

    bench.docker_ops.render_image_compose(app_image, nginx_image)
    bench.workers.generate_compose()

    if args.no_recreate:
        output.print(f"{args.bench} is recorded as an image bench; its containers still run the mount shape.")
        output.print(f"Apply it with: fmx restart {args.bench} --recreate")
        return 0

    # "missing", not "never", when the image came from a registry: fetch_image already put the
    # pair on the daemon, and anything else the compose names is stock and present -- but a
    # never-pull start turns any gap into docker's bare "No such image".
    bench.docker_ops.start(services=[], force_recreate=True, pull="missing" if args.app_image else "never")

    from frappe_manager.site_manager.modules.deploy_orchestrator import pin_workers_to_current_deployment

    # The workers live in their own compose file, which the main `up` never touches: left alone
    # they keep running the stock mount image while the web tier runs the bake -- one bench
    # split across two images, with nothing reporting it.
    if bench.workers.compose_file_manager.exists():
        pin_workers_to_current_deployment(bench.workers)
        bench.workers.docker_client.compose.up(services=[], detach=True, pull="never", force_recreate=True)

    # The bake produces new asset filenames, and Frappe serves HTML carrying the OLD ones out of
    # redis until the cache is cleared -- measured on a converted bench: the site answered 200
    # while every stylesheet it asked for 404'd. `fmx switch` clears the cache for the same
    # reason; a conversion is the first deploy and needs it just as much.
    for site in bench.bench_config.sites or {}:
        clear = " ".join([*bench.app_manager.bench_cli_cmd, "--site", site, "clear-cache"])
        try:
            bench.app_manager._container_run(clear)  # noqa: SLF001 -- the bench's own exec helper, as bench_orchestrator.py uses it
            output.print(f"Cleared the asset and route cache for {site}")
        except Exception as e:
            output.warning(
                f"Could not clear {site}'s cache ({e}). Its pages will ask for the previous build's "
                f"assets until you run: fmx shell {args.bench} -c 'bench --site {site} clear-cache'"
            )

    # Only now that the bench is up on the image: everything below is build output the image
    # carries its own copy of, and an image bench binds none of it -- the workspace caches are
    # not even reachable from inside the container any more, since the home directory is the
    # image's. Left behind they are the largest dead thing on the disk.
    workspace = bench.path / "workspace"
    freed = 0
    leftovers = [
        *(workspace / "frappe-bench" / "sites").glob("assets.mount-*"),
        workspace / ".cache",
        workspace / ".yarn",
    ]
    for path in leftovers:
        if not path.exists():
            continue
        freed += sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        shutil.rmtree(path, ignore_errors=True)
    if freed:
        output.print(f"Removed {freed / 1e9:.1f} GB of build output the image now carries.")

    bench_dir = workspace / "frappe-bench"
    output.effect(f"{args.bench} now runs {app_image}")
    if (bench_dir / "apps").exists():
        output.print(
            f"Its apps and env folders under {bench_dir} are no longer read by anything; the image carries them."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
