"""`fm services prune`: the host tier's disk hygiene.

The bench-tier counterpart is `fm prune BENCH`; this one covers what belongs to fm itself
and to the shared services:

- backups:    host-tier migration backup sessions (~/frappe/backups/migrations/<ts>/), the
  wholesale `services_<date>` directory backups a services recreate leaves in
  ~/frappe/backups/, and engine-upgrade rollback-ladder volumes (both kept to
  [prune].keep_backup_sessions / resolved-migration status)
- logs:       the shared services' log files (~/frappe/services/mariadb/logs/,
  ~/frappe/services/nginx-proxy/logs/), gzip + truncate-in-place like the bench command.
  fm.log is excluded: it rotates itself.
- containers: `docker compose run --rm` containers under the services directory that the
  compose CLI never got to remove (utils/uninstall.py's `leaked_run_containers`)

Path-based for backups/logs, so both still work on a stopped stack and on an install whose
services tier is behind (whitelisted from the migration gate for exactly that reason -- a full
disk is when you cannot migrate); containers and the rollback-volume sweep need the daemon and
are skipped, not refused, when it is unreachable. Holds the ordinary SHARED host grip like any
command, so a running migration (exclusive) refuses it and it refuses to start mid-migration,
with no machinery of its own.

A live park marker (`utils.datadir_park`, set while an engine-upgrade rollback is moving a
datadir or volume aside) protects whatever it still names: the backup session its `parked_to`
points into, and any rollback volume sharing that run's timestamp, both survive the sweep even
past retention -- deleting either would strand a rollback mid-recovery.
"""

from pathlib import Path
from typing import Annotated, Literal

import typer
from typer_examples import example

from frappe_manager import CLI_DIR, CLI_PROVISION_CACHE_DIRECTORY, CLI_SERVICES_DIRECTORY
from frappe_manager.commands.arguments import JsonFieldsOption, JsonResultOption, _apply_fields
from frappe_manager.docker import DockerClient
from frappe_manager.metadata_manager import FMConfigManager
from frappe_manager.output_manager import blocks, get_global_output_handler, spinner
from frappe_manager.utils.datadir_park import read_marker
from frappe_manager.utils.prune import (
    execute_log_prune,
    execute_session_prune,
    format_size,
    parse_size,
    plan_log_prune,
    plan_rollback_volume_prune,
    plan_session_prune,
)
from frappe_manager.utils.uninstall import leaked_run_containers


def _legacy_services_dirs(backups_root: Path, keep: int) -> list[Path]:
    """`services_<date>` wholesale backups beyond the newest ``keep``, oldest first.

    A services recreate renames the whole services directory here; nothing else manages
    those dirs, so they are retained like sessions of their own group.
    """
    if not backups_root.is_dir():
        return []
    dirs = [p for p in backups_root.iterdir() if p.is_dir() and p.name.startswith("services_")]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return list(reversed(dirs[keep:]))


@example("See what a prune would remove, without removing it", "--dry-run")
@example(
    "Reclaim host-tier disk: old backup sessions, oversized service logs",
    "",
    detail="Shows the full plan (every path) first, then asks. A bare Enter aborts; type y to proceed, or pass --yes.",
)
@example("Only sweep leaked run containers", "--only containers")
@example(
    "Only empty the bake provisioning cache",
    "--only cache",
    detail="Everything in it is re-downloadable; the next bake refetches and recompiles what it needs.",
)
def prune_services(
    ctx: typer.Context,
    only: Annotated[
        Literal["backups", "logs", "containers", "cache"] | None,
        typer.Option(
            "--only",
            help="Run only this category: backups, logs, containers, or cache. Default: all four.",
            show_default=False,
        ),
    ] = None,
    keep_backups: Annotated[
        int | None,
        typer.Option(
            "--keep-backups",
            metavar="N",
            help="Backup sessions to keep per location instead of \\[prune].keep_backup_sessions.",
            show_default=False,
        ),
    ] = None,
    keep_logs: Annotated[
        int | None,
        typer.Option(
            "--keep-logs",
            metavar="N",
            help="Rotated archives to keep per log file instead of \\[prune].keep_log_archives.",
            show_default=False,
        ),
    ] = None,
    rotate_over: Annotated[
        str | None,
        typer.Option(
            "--rotate-over",
            metavar="SIZE",
            help="Rotate log files larger than this instead of \\[prune].rotate_logs_over.",
            show_default=False,
        ),
    ] = None,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Prune without asking for confirmation."),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Print the plan and exit without deleting anything; never prompts."),
    ] = False,
    json_result: JsonResultOption = False,
    fields: JsonFieldsOption = None,
):
    """
    Reclaim the host tier's disk: fmx's own backup sessions, engine-upgrade rollback volumes, the shared services' logs, leaked run containers, and the bake provisioning cache

    Plan-first: the full plan (every path that would be touched) is printed, then one confirmation covers it; a bare Enter aborts, --yes skips the question, --dry-run stops after the plan. Covers ~/frappe/backups (migration sessions and services_<date> wholesale backups), engine-upgrade rollback-ladder volumes, the shared services' log files, `docker compose run` containers a killed CLI left running under the services directory, and ~/frappe/cache/provision, where every bake keeps the packages it downloaded and the wheels it compiled. That cache has no retention setting and grows with every distinct package version ever built; emptying it costs the next bake a full refetch and recompile. Staging trees under ~/frappe/cache/bake are NOT touched: a bake in flight is working inside one. Retention comes from the \\[prune] table in fm_config.toml; flags override for one run. fm.log is not touched: it rotates itself. A live engine-upgrade rollback marker protects its own session and volumes from this sweep. The bench tier has its own command, fmx prune BENCH.
    """
    output = get_global_output_handler()
    if json_result:
        output.set_json_results()
        _apply_fields(fields)
    fm_config: FMConfigManager = ctx.obj["fm_config_manager"]
    keep_sessions = keep_backups if keep_backups is not None else fm_config.prune.keep_backup_sessions
    keep_archives = keep_logs if keep_logs is not None else fm_config.prune.keep_log_archives
    over_bytes = parse_size(rotate_over if rotate_over is not None else fm_config.prune.rotate_logs_over)

    from frappe_manager.utils.prune import dir_size

    backups_root = CLI_DIR / "backups"

    docker = DockerClient()
    if not docker.server_running():
        output.warning("Docker is not running: leaked containers and rollback volumes will be left as they are.")
        docker = None

    marker = read_marker(CLI_SERVICES_DIRECTORY)

    total = 0
    backups_bytes = 0
    plan = None
    legacy: list = []
    rollback = None
    if only in (None, "backups"):
        # Each wholesale services_<date> backup is walked in full to size it.
        with spinner(output, "Measuring services backups"):
            plan = plan_session_prune(
                backups_root / "migrations", keep_sessions, protect=marker.parked_to if marker else None
            )
            legacy = _legacy_services_dirs(backups_root, keep_sessions)
            legacy_size = sum(dir_size(p) for p in legacy)
        parts = []
        if plan.count:
            parts.append(f"migrations: {plan.count} session(s) beyond keep {plan.kept} ({format_size(plan.size)})")
            backups_bytes += plan.size
        if legacy:
            parts.append(f"services_*: {len(legacy)} old dir(s) ({format_size(legacy_size)})")
            backups_bytes += legacy_size
        if docker is not None:
            rollback = plan_rollback_volume_prune(docker.volume_ls(), protect=marker.parked_to if marker else None)
            if rollback.stale:
                parts.append(f"rollback volumes: {len(rollback.stale)}")
        total += backups_bytes
        if parts:
            blocks.total(output, "Backups", "would remove " + " · ".join(parts))
            for stale in plan.stale:
                blocks.row(output, "session", stale)
            for stale in legacy:
                blocks.row(output, "session", stale)
            if rollback is not None:
                for name in rollback.stale:
                    blocks.row(output, "volume rm", name)
        else:
            blocks.total(output, "Backups", "nothing beyond retention")
        for stale in plan.protected:
            blocks.total(output, "Kept", f"{stale}  (a live rollback marker still points into it)")
        if rollback is not None:
            for name in rollback.protected:
                blocks.total(output, "Kept", f"{name}  (a live rollback marker still points at it)")

    log_plan = None
    logs_bytes = 0
    if only in (None, "logs"):
        from frappe_manager.commands.prune import report_log_plan

        log_dirs = [
            CLI_SERVICES_DIRECTORY / "mariadb" / "logs",
            CLI_SERVICES_DIRECTORY / "nginx-proxy" / "logs",
        ]
        log_plan = plan_log_prune(log_dirs, over_bytes, keep_archives)
        logs_bytes = report_log_plan(output, log_plan, dry_run=True)
        total += logs_bytes

    cache_bytes = 0
    if only in (None, "cache"):
        with spinner(output, "Measuring the bake provisioning cache"):
            cache_bytes = dir_size(CLI_PROVISION_CACHE_DIRECTORY) if CLI_PROVISION_CACHE_DIRECTORY.is_dir() else 0
        if cache_bytes:
            blocks.total(output, "Caches", f"would empty the bake provisioning cache ({format_size(cache_bytes)})")
            blocks.row(output, "empty", CLI_PROVISION_CACHE_DIRECTORY)
            total += cache_bytes
        else:
            blocks.total(output, "Caches", "nothing cached")

    leaked_containers: list[str] = []
    if only in (None, "containers"):
        if docker is not None:
            existing = set(docker.container_names("fm_"))
            known = {name for name in ("fm_mariadb", "fm_postgres", "fm_nginx-proxy") if name in existing}
            leaked_containers = leaked_run_containers(docker, [str(CLI_SERVICES_DIRECTORY)], known=known)
            if leaked_containers:
                blocks.total(output, "Containers", f"{len(leaked_containers)}  leaked 'docker compose run' container(s)")
                for name in leaked_containers:
                    blocks.row(output, "rm", name)
            else:
                blocks.total(output, "Containers", "none leaked")
        else:
            blocks.total(output, "Containers", "docker is not reachable, skipped")

    if total:
        blocks.total(output, "Total", f"~{format_size(total)} reclaimable")

    from frappe_manager.commands.prune import log_plan_payload, session_plan_rows

    plan_payload: dict = {"kind": "plan", "categories": [], "total_bytes": total}
    if only in (None, "backups"):
        plan_payload["categories"].append(
            {
                "category": "backups",
                "sessions": session_plan_rows([plan]) if plan is not None else [],
                "legacy": [str(p) for p in legacy],
                "legacy_bytes": legacy_size if legacy else 0,
                "rollback_volumes": rollback.stale if rollback is not None else [],
                "bytes": backups_bytes,
            }
        )
    if only in (None, "logs"):
        plan_payload["categories"].append({"category": "logs", **log_plan_payload(log_plan)})
    if only in (None, "containers"):
        plan_payload["categories"].append({"category": "containers", "stale": leaked_containers})
    if only in (None, "cache"):
        plan_payload["categories"].append(
            {"category": "cache", "path": str(CLI_PROVISION_CACHE_DIRECTORY), "bytes": cache_bytes}
        )

    nothing_to_do = (
        (plan is None or not plan.count)
        and not legacy
        and (rollback is None or not rollback.stale)
        and (log_plan is None or (not log_plan.rotations and not log_plan.drop_count))
        and not leaked_containers
        and not cache_bytes
    )
    if dry_run:
        if output.wants_structured_data:
            output.print_data(plan_payload)
        return
    if nothing_to_do:
        if output.wants_structured_data:
            output.print_data({"reclaimed_bytes": 0, "failed_paths": []})
        return

    if not yes:
        choice = output.prompt_ask(
            prompt="Proceed with the deletions and rotations listed above? (default: no)",
            choices=["yes", "no"],
            default="no",
            required_flag="--yes",
        )
        if choice != "yes":
            blocks.aborted(output)
            raise typer.Exit(1)

    reclaimed = 0
    failed_paths: list[Path] = []
    if plan is not None:
        with spinner(output, "Removing backup sessions"):
            freed, failed = execute_session_prune(plan)
        reclaimed += freed
        failed_paths += failed
    if rollback is not None and rollback.stale:
        for name in rollback.stale:
            if not docker.volume_rm(name):
                failed_paths.append(f"volume {name}: could not be removed")
    if leaked_containers:
        with spinner(output, "Removing leaked containers"):
            for name in leaked_containers:
                output.change_head(f"Removing container {name}")
                try:
                    docker.rm(name, force=True, volumes=True, stream=False)
                except Exception as e:
                    failed_paths.append(f"container {name}: {e}")
    if legacy:
        import shutil

        # Each of these is the whole services tree from one migration, so the delete is minutes.
        with spinner(output, "Removing old services backups"):
            for stale in legacy:
                output.change_head(f"Removing {stale.name}")
                size = dir_size(stale)
                shutil.rmtree(stale, ignore_errors=True)
                if stale.exists():
                    failed_paths.append(stale)
                else:
                    reclaimed += size
    if log_plan is not None:
        with spinner(output, "Rotating and compressing logs"):
            freed, failed = execute_log_prune(log_plan)
        reclaimed += freed + log_plan.rotate_size
        failed_paths += failed

    if cache_bytes:
        import shutil

        # Emptied, not removed: bake mounts this path into every provisioning container, and a
        # bind mount of a missing path makes docker create it root-owned, which the container's
        # unprivileged user then cannot write into.
        with spinner(output, "Emptying the bake provisioning cache"):
            for entry in CLI_PROVISION_CACHE_DIRECTORY.iterdir():
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
        leftover = dir_size(CLI_PROVISION_CACHE_DIRECTORY)
        reclaimed += cache_bytes - leftover
        if leftover:
            failed_paths.append(CLI_PROVISION_CACHE_DIRECTORY)

    for path in failed_paths:
        output.info(f"Could not remove {path}")

    if failed_paths:
        output.effect(
            f"Done     : ~{format_size(reclaimed)} reclaimed; could not remove {len(failed_paths)} path(s) (see -v)",
            emoji_code="",
        )
    else:
        output.effect(f"Done     : ~{format_size(reclaimed)} reclaimed", emoji_code="")

    if output.wants_structured_data:
        output.print_data({"reclaimed_bytes": reclaimed, "failed_paths": [str(p) for p in failed_paths]})
