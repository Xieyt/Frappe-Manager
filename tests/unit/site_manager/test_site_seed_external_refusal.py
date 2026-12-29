"""`--db-site` refuses a schema on a server fmx does not own, on BOTH sides.

The target is the destructive one -- the import drops every table, which `fmx reset` already
refuses on an external site for that reason. The source is refused too, because fmx would have
to carry that server's credentials and CA material into a dump it was not asked to take.

Untested until now: the refusal was read from the code when two sessions were deciding whether
to build a two-server fixture to exercise the external path. A guard nothing exercises is a
guard that can be removed by a refactor without anything saying so.
"""

from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from frappe_manager.site_manager.modules.site_seed import SiteSeedError, seed_site_from


def _bench(name: str, *, external: dict[str, object] | None = None):
    bench = MagicMock()
    bench.name = name
    bench.running = True
    bench.external_database_config.side_effect = lambda site=None: (external or {}).get(site)
    return bench


_EXTERNAL = SimpleNamespace(name="app_prod", host="db.example.com")


def _seed(source_bench, bench, source="src.localhost", target="dst.localhost", output=None):
    seed_site_from(
        bench=bench,
        source_bench=source_bench,
        source=source,
        target=target,
        output=output or MagicMock(),
    )


def test_an_external_source_is_refused_before_anything_is_dumped():
    source_bench = _bench("other", external={"src.localhost": _EXTERNAL})

    with pytest.raises(SiteSeedError) as refusal:
        _seed(source_bench, _bench("mybench"))

    assert "as the source" in str(refusal.value)
    assert "db.example.com" in str(refusal.value)


def test_an_external_target_is_refused_before_anything_is_dropped():
    bench = _bench("mybench", external={"dst.localhost": _EXTERNAL})

    with pytest.raises(SiteSeedError) as refusal:
        _seed(_bench("other"), bench)

    assert "as the target" in str(refusal.value)
    assert "db.example.com" in str(refusal.value)


def test_an_external_source_is_refused_even_while_it_is_stopped():
    """A stopped source is no longer a refusal, so the external check must still fire on one."""
    source_bench = _bench("other", external={"src.localhost": _EXTERNAL})
    source_bench.running = False

    with pytest.raises(SiteSeedError) as refusal:
        _seed(source_bench, _bench("mybench"))

    assert "as the source" in str(refusal.value)


def test_a_stopped_source_bench_says_so_and_carries_on():
    """A template kept stopped between refreshes dumps through a throwaway container."""
    source_bench = _bench("other")
    source_bench.running = False
    output = MagicMock()

    # The mocked bench cannot resolve a schema, so the run dies further along; what is pinned
    # is that it got past the guard at all, which used to end it here.
    with suppress(Exception):
        _seed(source_bench, _bench("mybench"), output=output)

    assert any("throwaway" in str(c) for c in output.warning.call_args_list)
