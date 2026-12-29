# Keeping certificates renewed (/tasks/keep-certificates-renewed)

One command and every certificate on the host renews itself before it expires:

```bash
fmx ssl schedule enable
```

That writes a crontab entry running `fmx ssl renew all` twice a day, twelve hours apart, at a minute fmx picks. A host holding certificates for external domains gets a second entry for `fmx ssl renew external`, because `all` covers benches only. Check what it recorded:

```bash
fmx ssl schedule status
```

A certificate with more than 30 days left is skipped, so the run costs nothing on the days nothing is due. `fmx ssl list mybench` shows the expiry date going forward, and `fmx ssl schedule disable` removes the entries again.

Either command takes `external` to act on that half alone, `--at HH:MM` to choose the first of the two hours, and `--dry-run` to print what would be written:

```bash
fmx ssl schedule enable --at 04:00    # runs at 04:xx and 16:xx
fmx ssl schedule disable external     # leave the bench entry alone
```

`status` reports three things worth acting on: no schedule at all, external certificates that no entry covers, and a schedule whose recorded path no longer runs. The last happens when an fmx upgrade moves the binary, and it is the failure the schedule exists to prevent, so it is named rather than left to a silent 3am error.

<Callout type="warn" title="Nothing renews until you do this">
fmx schedules nothing on its own. A certificate issued today expires in ninety days unless something runs `fmx ssl renew`, so `fmx ssl add` offers to schedule renewal at the moment it issues one, and offers to repoint a schedule whose binary has moved.
</Callout>

## Before you start [#renewals]

Let's Encrypt certificates are valid for 90 days. fmx treats a certificate as due when fewer than 30 days remain; one that is not due is reported and left alone unless you pass `--force`.

A custom certificate is never renewed: `fmx ssl renew` answers with a reminder to re-import and changes nothing, whatever its age. See [Installing a certificate you already hold](/tasks/install-a-certificate-you-already-hold).

```bash
fmx ssl renew mybench                        # every certificate on one bench
fmx ssl renew all                            # every bench
```

Renewal resolves a DNS-01 certificate's credentials afresh every time, from the `dns_provider` label recorded on the certificate, so rotating a Cloudflare token means re-saving it under the same label and nothing else. See [Issuing a certificate when port 80 is closed](/tasks/issue-certificate-when-port-80-is-closed#saving-more-than-one-credential-set).

If acme.sh has no record of a certificate (its account was reset, or its files were removed by hand), renewal falls back to a full re-issue instead of failing, printing `Certificate not found in acme.sh, re-issuing`. That is a fresh ACME challenge, so it counts against the same weekly duplicate-certificate rate limit as any other issuance.

`--test-ca` rehearses a renewal against Let's Encrypt's staging CA the same way it does for `fmx ssl add`: nothing is kept, so check a suspected problem there before spending a real attempt. `FMX_LETSENCRYPT_STAGING` does the same for every issue and renew, without passing the flag each time.

<Callout type="idea" title="Why the entry names a full path">
Cron runs with a minimal `PATH`, so a bare `fmx` fails silently every night. `fmx ssl schedule enable` writes the absolute path for you. If you upgrade fmx and the binary moves, `fmx ssl schedule status` reports `command missing` rather than `enabled`; run `enable` again to repoint it.
</Callout>

Running it twice a day is safe: certificates that are not due are skipped. Two runs rather than one give a failed renewal roughly sixty attempts inside the 30-day window instead of thirty. Certificate lifetimes are also shrinking under the CA/Browser Forum schedule adopted in 2025 (200 days from March 2026, 100 from March 2027, 47 from March 2029), so manual renewal will stop being practical.

`fmx ssl renew all` continues past a bench that fails, then exits nonzero naming every bench that failed: a cron alert should watch that exit code, not just the output. A certificate that renewed but could not be linked into nginx also counts as a failure there, because the old certificate is what visitors keep seeing until that is fixed by hand.

acme.sh itself is installed with its own cron disabled (`--nocron`): left on, it would renew certificates outside fmx's bookkeeping, so nginx keeps serving a stale copy forever after. The entry `fmx ssl schedule enable` writes is the only renewal path, not a backstop for one acme.sh would otherwise run on its own.

## Orphaned certificates [#orphaned-certificates]

`fmx domain remove` drops a domain from the bench but leaves its certificate and private key on disk: nothing deletes them on its own. `fmx ssl list` flags that domain `orphaned`, and `fmx ssl remove BENCH/DOMAIN` still works on it to clear the files.

Re-adding the same domain with `fmx domain add` puts that certificate straight back into service with no issuance step, whatever its age: one that expired while orphaned comes back expired. Check `fmx ssl list` after re-adding an alias that once had a certificate, and renew or remove it if the date is stale. See [Pointing a domain at a bench](/tasks/point-a-domain-at-a-bench#alias-domains).

---

## If it does not work the first time [#if-it-does-not-work-the-first-time]

| Symptom | Cause | Fix |
|---|---|---|
| Cron ran but nothing renewed | `fmx` does not resolve in the cron environment | Run `fmx ssl schedule status`: it reports `command missing` when the recorded binary has moved. `fmx ssl schedule enable` rewrites the entry with the current path |
| A renewal fails where issuance worked | acme.sh's own bookkeeping may be out of step | Inspect it directly: `fmx ssl acme-sh --info -d example.com` |
| Cloudflare credentials were rotated | The renewal still used the old token | Re-save with `fmx ssl dns-config cloudflare --api-token NEW_TOKEN`, then `fmx ssl renew mybench --force` |
| `fmx ssl list external` shows `no_vhost` | The domain's nginx vhost went missing (container recreated, or the file was edited or deleted by hand) | `fmx ssl renew external/DOMAIN` restores it automatically before renewing; `fmx ssl renew external` does the same for every missing one in one pass |
| `NET::ERR_CERT_DATE_INVALID` in the browser | Expired, because nothing renewed it | `fmx ssl renew mybench`, then `fmx ssl schedule enable` so it cannot happen again |

`fmx ssl acme-sh` is an escape hatch straight into the bundled acme.sh, for inspection and recovery: fmx does not see what you change through it, and a bare `--renew ... --force` run there desyncs fmx's own bookkeeping. See [`fmx ssl acme-sh`](/lookup/commands/ssl#fmx-ssl-acme-sh).

Certificate file locations and the full `[ssl.dns_providers]` security notes live in [SSL certificate files](/lookup/ssl-certificate-files).