#!/usr/bin/env bash
# Group G -- SSL renewal schedule. The crontab fmx writes is a real OS resource, one per user,
# not per lane: like G1's host trust store, this case saves the crontab before touching it and
# restores it at the end, and the same race G1 already accepts (a second lane mutating the SAME
# shared trust store mid-case) is accepted here too.

describe G12 "ssl schedule enable writes a real crontab entry whose command runs clean under cron's empty environment, a second enable changes nothing, and disable removes only fmx's own entry"
case_G12() {
    command -v crontab >/dev/null 2>&1 || { skip_case "no 'crontab' binary on this host"; return 0; }

    local orig hand_line after_enable after_second after_disable cmd_line cmd rc

    orig="$(crontab -l 2>/dev/null)" || orig=""
    # A plausible hand-written renewal line, left in place by every step below: it carries no
    # fm: marker, so apply_entries() (renewal_schedule.py) must never touch it.
    hand_line="0 4 * * * /bin/true  # e2e-g12 hand-written, not fmx's, mentions ssl renew"
    printf '%s\n%s\n' "$orig" "$hand_line" | crontab -

    fmx_t 20 ssl schedule enable
    expect_rc 0 "ssl schedule enable"

    after_enable="$(crontab -l)"
    grep -qxF "$hand_line" <<<"$after_enable" || fail "enable touched a line fmx did not write"
    grep -qxF "# fm:ssl-renew" <<<"$after_enable" || fail "enable did not write the bench marker"

    cmd_line="$(awk '/^# fm:ssl-renew$/{getline; print; exit}' <<<"$after_enable")"
    if [[ "$cmd_line" =~ ^[^[:space:]]+[[:space:]]+[^[:space:]]+[[:space:]]+[^[:space:]]+[[:space:]]+[^[:space:]]+[[:space:]]+[^[:space:]]+[[:space:]]+(.*)$ ]]; then
        cmd="${BASH_REMATCH[1]}"
    else
        fail "crontab entry does not parse as 'minute hour * * * command': $cmd_line"
        cmd=""
    fi

    if [[ -n "$cmd" ]]; then
        # cron runs each entry through a shell, with almost nothing in its environment -- a bare
        # 'fmx' on PATH is exactly the failure fmx_binary() (renewal_schedule.py) writes an
        # absolute path to avoid. eval, not a direct exec: $cmd carries real shell syntax
        # ('>> log 2>&1'), the same way the written line does.
        eval "env -i $cmd"
        rc=$?
        [[ $rc -eq 0 ]] || fail "the scheduled command exited $rc under cron's empty environment: $cmd"
    fi

    # Same minute kept from the existing entry (enable.py), same hours: a second run must leave
    # the crontab byte-identical, not append a duplicate.
    fmx_t 20 ssl schedule enable
    expect_rc 0 "ssl schedule enable (second run)"
    after_second="$(crontab -l)"
    [[ "$after_second" == "$after_enable" ]] || fail "a second 'enable' changed the crontab; wanted it unchanged"

    fmx_t 20 ssl schedule disable --yes
    expect_rc 0 "ssl schedule disable"
    expect_out "were not written by fmx"

    after_disable="$(crontab -l)"
    grep -qxF "$hand_line" <<<"$after_disable" || fail "disable removed a line fmx did not write"
    grep -qxF "# fm:ssl-renew" <<<"$after_disable" && fail "disable left fmx's own marker behind"

    if [[ -z "$orig" ]]; then
        crontab -r 2>/dev/null || true
    else
        printf '%s\n' "$orig" | crontab -
    fi
}
