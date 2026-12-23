import typer

from frappe_manager.output_manager import OutputHandler, get_global_output_handler
from frappe_manager.utils.callbacks import RESERVED_EXTERNAL_NAME


def get_output_handler(ctx: typer.Context) -> OutputHandler:
    return get_global_output_handler()


def refuse_external_all(output: OutputHandler, *, accepts: str) -> None:
    """Refuse `external/all`: parsed, `all` is the domain half there, a literal hostname -- not
    the fan-out `all` means everywhere else (`BENCH/all`, bare `all`). An operator who typed it
    almost certainly meant that fan-out, not a certificate for a host literally called `all`.

    `accepts` names what the command actually takes instead, since add/remove/renew each accept a
    different address set in external mode.
    """
    output.display_error(f"'external/all' is not accepted: 'all' would name a literal domain, not a fan-out. {accepts}")
    raise typer.Exit(2)


def split_ssl_address(address: str | None, domain: str | None = None) -> tuple[bool, str | None]:
    """Route the `external` namespace before any bench logic runs.

    `bench_domain_callback` has already split `BENCH[/DOMAIN]`, so `address` is the first segment
    and `domain` the second. `external` alone means every external domain (`domain` is None);
    `external/DOMAIN` means one. Anything else is bench mode, and `address` passes through
    unchanged as the remainder, because `fmx ssl` reserves `external` as a bench name the same way
    it reserves `all`.
    """
    if address == RESERVED_EXTERNAL_NAME:
        return True, domain
    return False, address


# Shared by the bench and external certificate cards so both grammars agree on what each row's
# `status` reads as: text carries the state (mono-theme safe), the theme token only enhances it.
_CERT_STATUS_WORDS: dict[str, tuple[str, str]] = {
    "issued": ("fm.ok", "issued"),
    "not_issued": ("fm.error", "not issued"),
    "none": ("fm.muted", "no ssl"),
    "no_ssl": ("fm.muted", "no ssl"),
    "unknown": ("fm.warn", "unknown"),
    "missing": ("fm.error", "missing"),
    "orphan": ("fm.warn", "orphan"),
}


def cert_status_word(status: str) -> str:
    """A certificate row's `status` as a themed word for a card's headline meta."""
    token, word = _CERT_STATUS_WORDS[status]
    return f"[{token}]{word}[/{token}]"


def cert_expiry_words(iso_expiry: str) -> str:
    """A row's ISO 8601 `expiry` as a date a person reads.

    The row carries ISO because `--json` consumers parse it; a card is for a human, and
    `2026-11-15T12:00:37+00:00` is the machine's spelling of `2026-11-15 12:00`. Anything that
    will not parse is shown as written rather than dropped: a date fm cannot read is still the
    only expiry it has.
    """
    from datetime import datetime

    try:
        return datetime.fromisoformat(iso_expiry).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso_expiry
