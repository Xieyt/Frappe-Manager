"""Shared helpers for the `fmx workers` leaf commands.

A custom RQ queue lives under `workers.<queue>` in common_site_config.json, validated by
`bench_supervisor.validate_custom_workers` (the same function `setup_supervisor` runs before
rendering the per-queue supervisor conf). Every write here goes through that validator FIRST, so
a bad queue name or setting is refused here rather than surfacing later as a
`BenchOperationException` out of a regen neither this command nor the operator asked for.

`--count 0` is persisted as a literal `background_workers: 0`, which `setup_supervisor` drops
before rendering so the queue gets no program and no container. Omitting the key instead would
mean "use the bench default", so the next regeneration -- a restart, an ssl add, a migration --
would start workers the operator asked not to run, with nothing saying it had happened.
"""

from collections.abc import Iterator
from contextlib import contextmanager

import typer

from frappe_manager.site_manager.modules.bench_supervisor import validate_custom_workers
from frappe_manager.site_manager.modules.deploy_orchestrator import DeployOrchestrator
from frappe_manager.site_manager.modules.worker_drain import rq_suspended
from frappe_manager.site_manager.site import Bench
from frappe_manager.utils.site import is_default_worker

# Mirrors `CustomWorkerSpec.timeout`'s own default (bench_supervisor.py), so a queue added
# without `--timeout` gets the exact value the config would have defaulted to anyway.
DEFAULT_TIMEOUT = 300

# What a queue carrying no `background_workers` renders as: the supervisor template falls back to
# the bench's own `background_workers`, which `setup_supervisor` defaults to 1.
DEFAULT_COUNT = 1

# `BenchWorkers.get_expected_workers` derives a queue's service name the same way, by stripping
# this suffix off the supervisor conf's own file name.
WORKER_SERVICE_SUFFIX = "-worker"


def validate_queue_name(value: str) -> str:
    """Typer callback: refuse a reserved or malformed queue NAME before it reaches any file,
    reusing `validate_custom_workers`'s own rule so the CLI and the regen path can never
    disagree about what counts as a valid queue name."""
    try:
        validate_custom_workers({value: {}})
    except ValueError as e:
        raise typer.BadParameter(str(e)) from e
    return value


def custom_workers(bench: Bench) -> dict:
    """The bench's raw `workers` key from common_site_config.json, or `{}` if absent or
    malformed -- callers that need the VALIDATED, normalized form want
    :func:`normalized_custom_workers` instead."""
    raw = bench.get_common_bench_config().get("workers")
    return raw if isinstance(raw, dict) else {}


def normalized_custom_workers(bench: Bench, output) -> dict:
    """The same mapping, validated and defaulted. Never raises: a malformed `workers` key is
    reported and treated as empty, the same degrade-don't-raise rule every other config reader
    in this family follows (bench_config.py's `extra=\"allow\"` note) -- a listing command must
    not crash on a hand-edited file a mutating command would refuse."""
    raw = custom_workers(bench)
    try:
        return validate_custom_workers(raw)
    except ValueError as e:
        output.warning(f"common_site_config.json 'workers' is invalid ({e}); reporting none")
        return {}


def build_entry(*, count: int, timeout: int) -> dict:
    """One queue's `workers.<queue>` entry."""
    return {"timeout": timeout, "background_workers": count}


def running_queue_names(bench: Bench) -> set[str]:
    """QUEUE names with a worker container currently up.

    The workers compose shares its project with the bench's own, so `get_all_services_status()`
    answers for `frappe`/`nginx`/`schedule` too; and a queue's service is `<queue>-worker`, never
    the bare queue name. Comparing raw service names against config keys therefore reported every
    configured queue as stopped, every live worker as an orphan, and nginx as a worker.
    Degrades to empty on a docker error: a listing command must still print the config side even
    when docker cannot answer."""
    try:
        statuses = bench.workers.docker_client.compose.get_all_services_status()
    except Exception:
        return set()
    return {
        status["Service"].removesuffix(WORKER_SERVICE_SUFFIX)
        for status in statuses
        if status.get("State") == "running"
        and status["Service"].endswith(WORKER_SERVICE_SUFFIX)
        and not is_default_worker(status["Service"])
    }


@contextmanager
def drained(bench: Bench, output, *, action: str, drain: bool = True) -> Iterator[None]:
    """Drain the bench's workers, run the block, then let `rq_suspended` resume them. The one
    gate every mutating leaf (`add`/`update`/`remove`/`apply`) funnels its container work
    through -- it runs at context-manager ENTRY, before the block's own body, so a drain timeout
    leaves the block never entered at all and the bench untouched.

    `drain=False` is `--no-drain`: a recreated container never gets the SIGINT courtesy, so the
    in-flight job dies. It exists because the wait is bounded by `[workers].drain_timeout` and a
    bench whose queue holds a job longer than that could otherwise never be repaired at all."""
    if not drain:
        yield
        return
    orchestrator = DeployOrchestrator(bench, output_handler=output)
    with rq_suspended(orchestrator, output, action=action):
        yield


def apply_workers_sync(
    bench: Bench,
    output,
    *,
    action: str,
    drain: bool = True,
    include_default_workers: bool = True,
    include_custom_workers: bool = True,
) -> None:
    """Drain, then regenerate and recreate the workers compose."""
    with drained(bench, output, action=action, drain=drain):
        bench.sync_workers_compose(
            force_recreate=True,
            include_default_workers=include_default_workers,
            include_custom_workers=include_custom_workers,
        )
