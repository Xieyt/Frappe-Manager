"""The `external` address namespace that replaced `--standalone` on the `fmx ssl` commands.

`external` is reserved the same way `all` is: it names every external domain (or, with a second
segment, one of them) rather than a bench. These tests pin the shared parser, the bench-name
reservation, each command's refusal of a malformed external address, and that `schedule enable
external` writes only the standalone crontab entry.
"""

from unittest.mock import MagicMock, patch

import pytest
import typer

from frappe_manager.commands.ssl.add import add_certificate
from frappe_manager.commands.ssl.helpers import split_ssl_address
from frappe_manager.commands.ssl.list import list_certificates
from frappe_manager.commands.ssl.remove import remove_certificate
from frappe_manager.commands.ssl.schedule.disable import disable
from frappe_manager.commands.ssl.schedule.enable import enable
from frappe_manager.ssl_manager import renewal_schedule as schedule
from frappe_manager.utils.callbacks import RESERVED_EXTERNAL_NAME, create_command_sitename_callback

ADD_MODULE = "frappe_manager.commands.ssl.add"
REMOVE_MODULE = "frappe_manager.commands.ssl.remove"
LIST_MODULE = "frappe_manager.commands.ssl.list"
ENABLE_MODULE = "frappe_manager.commands.ssl.schedule.enable"
DISABLE_MODULE = "frappe_manager.commands.ssl.schedule.disable"


# --------------------------------------------------------------------------- split_ssl_address


class TestSplitSslAddress:
    def test_bare_external_is_external_with_no_remainder(self):
        assert split_ssl_address("external") == (True, None)

    def test_external_with_a_domain_carries_it_as_the_remainder(self):
        assert split_ssl_address("external", "example.com") == (True, "example.com")

    def test_anything_else_is_bench_mode_unchanged(self):
        assert split_ssl_address("mybench") == (False, "mybench")
        assert split_ssl_address("mybench", "shop.example.com") == (False, "mybench")


# ----------------------------------------------------------------- 'external' reserved as a bench name


def test_external_is_refused_as_a_bench_name_at_create_time():
    ctx = MagicMock(name="ctx")
    with pytest.raises(typer.BadParameter) as exc:
        create_command_sitename_callback(ctx, "external")
    assert "external" in str(exc.value)
    assert "reserved" in str(exc.value)


def test_external_slash_site_is_also_refused():
    """`external/anything` names the reserved bench, not a real bench to seed a first site on."""
    ctx = MagicMock(name="ctx")
    with pytest.raises(typer.BadParameter):
        create_command_sitename_callback(ctx, "external/erp.localhost")


# ------------------------------------------------------- each command refuses a malformed address


def _add_ctx(domain=None):
    ctx = MagicMock(name="ctx")
    ctx.obj = {"services": MagicMock(name="services_manager"), "domain": domain}
    return ctx


def test_add_refuses_a_bare_external_with_no_domain():
    with patch(f"{ADD_MODULE}.get_output_handler") as get_output:
        output = MagicMock(name="output")
        get_output.return_value = output

        with pytest.raises(typer.Exit) as exc:
            add_certificate(_add_ctx(), address="external")

    assert exc.value.exit_code == 2
    message = output.display_error.call_args.args[0]
    assert "external/DOMAIN" in message


def test_remove_refuses_a_bare_external_with_no_domain():
    with patch(f"{REMOVE_MODULE}.get_output_handler") as get_output:
        output = MagicMock(name="output")
        get_output.return_value = output

        with pytest.raises(typer.Exit) as exc:
            remove_certificate(_add_ctx(), address="external")

    assert exc.value.exit_code == 2
    message = output.display_error.call_args.args[0]
    assert "external/DOMAIN" in message


def test_list_refuses_external_with_a_domain_segment():
    """`fmx ssl list` reports per address and never narrows to one domain, external included."""
    with patch(f"{LIST_MODULE}.get_output_handler") as get_output:
        output = MagicMock(name="output")
        get_output.return_value = output

        with pytest.raises(typer.Exit) as exc:
            list_certificates(_add_ctx(domain="example.com"), address="external")

    assert exc.value.exit_code == 2
    assert "takes a bench, not a single domain" in output.display_error.call_args.args[0]


# ---------------------------------------------- 'schedule enable external' touches one marker only


def _schedule_ctx():
    ctx = MagicMock(name="ctx")
    ctx.obj = {"services": MagicMock(name="services_manager")}
    return ctx


def test_schedule_enable_external_writes_only_the_standalone_marker(monkeypatch):
    bench_line = schedule.render_entry(
        schedule.BENCH_MARKER, (3, 15), 10, "/opt/fmx ssl renew all >> /tmp/fm.log 2>&1"
    )
    current = bench_line + "\n"
    written = {}

    with (
        patch(f"{ENABLE_MODULE}.get_output_handler", return_value=MagicMock(name="output")),
        patch.object(schedule, "read_crontab", return_value=current),
        patch.object(schedule, "write_crontab", side_effect=lambda content: written.__setitem__("content", content)),
        patch.object(schedule, "pick_minute", return_value=42),
    ):
        enable(_schedule_ctx(), scope=RESERVED_EXTERNAL_NAME)

    entries = schedule.read_entries(written["content"])

    # The bench entry fmx already wrote must survive untouched.
    assert entries[schedule.BENCH_MARKER].minute == 10
    assert entries[schedule.BENCH_MARKER].hours == (3, 15)

    assert schedule.STANDALONE_MARKER in entries
    assert "ssl renew external" in entries[schedule.STANDALONE_MARKER].command


def test_schedule_enable_external_with_no_existing_schedule_writes_only_one_entry(monkeypatch):
    written = {}

    with (
        patch(f"{ENABLE_MODULE}.get_output_handler", return_value=MagicMock(name="output")),
        patch.object(schedule, "read_crontab", return_value=""),
        patch.object(schedule, "write_crontab", side_effect=lambda content: written.__setitem__("content", content)),
        patch.object(schedule, "pick_minute", return_value=5),
    ):
        enable(_schedule_ctx(), scope=RESERVED_EXTERNAL_NAME)

    entries = schedule.read_entries(written["content"])
    assert set(entries) == {schedule.STANDALONE_MARKER}


def test_schedule_disable_external_removes_only_the_standalone_marker(monkeypatch):
    bench_line = schedule.render_entry(
        schedule.BENCH_MARKER, (3, 15), 10, "/opt/fmx ssl renew all >> /tmp/fm.log 2>&1"
    )
    standalone_line = schedule.render_entry(
        schedule.STANDALONE_MARKER, (3, 15), 10, "/opt/fmx ssl renew external >> /tmp/fm.log 2>&1"
    )
    current = bench_line + "\n" + standalone_line + "\n"
    written = {}

    with (
        patch(f"{DISABLE_MODULE}.get_output_handler", return_value=MagicMock(name="output")),
        patch.object(schedule, "read_crontab", return_value=current),
        patch.object(schedule, "write_crontab", side_effect=lambda content: written.__setitem__("content", content)),
    ):
        disable(_schedule_ctx(), scope=RESERVED_EXTERNAL_NAME, yes=True)

    entries = schedule.read_entries(written["content"])
    assert set(entries) == {schedule.BENCH_MARKER}
