# fmx ssl (/lookup/commands/ssl)

Issue, import, renew, list and remove certificates, and manage DNS credentials and the dev CA

## Usage [#usage]

```console
$ fmx ssl COMMAND [ARGS]...
```

| Command | Description |
|---|---|
| [`fmx ssl renew`](#fmx-ssl-renew) | Renew SSL certificates before they expire |
| [`fmx ssl list`](#fmx-ssl-list) | List SSL certificates with their expiry and renewal status |
| [`fmx ssl add`](#fmx-ssl-add) | Issue or import an SSL certificate for a domain and point nginx at it |
| [`fmx ssl remove`](#fmx-ssl-remove) | Delete an SSL certificate and go back to serving the domain over plain HTTP |
| [`fmx ssl acme-sh`](#fmx-ssl-acme-sh) | Run the bundled acme.sh directly, against fmx's certificate home |
| [`fmx ssl dns-config`](#fmx-ssl-dns-config) | Store DNS provider credentials for DNS-01 challenges. |
| [`fmx ssl ca`](#fmx-ssl-ca) | Inspect, install or remove fmx's dev CA in this host's trust stores. |
| [`fmx ssl schedule`](#fmx-ssl-schedule) | Schedule, inspect or stop automatic certificate renewal on this host. |

## `fmx ssl renew` [#fmx-ssl-renew]

### Usage [#usage_1]

```console
$ fmx ssl renew BENCH(/DOMAIN)|all|external [OPTIONS]
```

Renew SSL certificates before they expire

Renews every certificate of one bench by default, or a single one when the address names a domain. 'all' covers every bench, and 'external' switches to the external Docker project domains.

A certificate that is not yet due is reported and left alone, unless you pass --force.

A failing bench does not stop the run: the failure is reported, the remaining benches still renew, and the command exits nonzero naming every bench that failed, which is what a scheduled run should check. 'external' reports and exits the same way across the external domains.

### Examples [#examples]

#### Renew every certificate on a bench [#renew-every-certificate-on-a-bench]

```bash
fmx ssl renew mybench
```

#### Renew one domain [#renew-one-domain]

```bash
fmx ssl renew mybench/example.com
```

#### Renew every certificate on one bench, named explicitly [#renew-every-certificate-on-one-bench-named-explicitly]

```bash
fmx ssl renew mybench/all
```

#### Renew every bench [#renew-every-bench]

'all' goes where a bench name goes. One bench failing is reported and the rest still renew.

```bash
fmx ssl renew all
```

#### Renew every external domain [#renew-every-external-domain]

A bare external domain belongs to no bench, so it is named through the reserved 'external' address instead of a bench.

```bash
fmx ssl renew external
```

#### Renew one external domain [#renew-one-external-domain]

```bash
fmx ssl renew external/example.com
```

#### Renew one that is not due yet [#renew-one-that-is-not-due-yet]

```bash
fmx ssl renew mybench/example.com --force
```

### Arguments [#arguments]

<ArgList>
<Arg name="BENCH(/DOMAIN)|all|external">
Bench, BENCH/DOMAIN for one hostname, 'BENCH/all' for every domain of that bench, 'all' for every bench, or 'external(/DOMAIN)' for an external domain.
</Arg>
</ArgList>

### Options [#options]

<OptionList>
<Option flag="--test-ca" default="false">
Renew against Let's Encrypt's test CA (staging): real challenges and issuance, no production rate-limit cost; the live certificate and system stay untouched.
</Option>

<Option flag="--force" default="false">
Renew even when the certificate is not due.
</Option>

<Option flag="--json" default="false">
Emit this command's result as JSON on clean stdout.
</Option>

<Option flag="--fields" placeholder="FIELD...">
Keys to keep in the --json result, comma-separated or repeated, e.g. --fields name,status. Ignored without --json.
</Option>
</OptionList>

## `fmx ssl list` [#fmx-ssl-list]

### Usage [#usage_2]

```console
$ fmx ssl list BENCH|all|external [OPTIONS]
```

List SSL certificates with their expiry and renewal status

Lists one bench by default, including its domains that have no certificate yet. The bench argument is required: name one, or pass 'all' to list every bench and the external domains together. 'external' lists only the external Docker project domains.

A DNS-01 certificate's card carries a "dns provider" fact naming the \[ssl.dns_providers] credential set it authenticates with, "default" for the unlabelled account, and "(missing)" when the label or the default account is not stored at either scope; every other domain's card omits that fact.

### Examples [#examples_1]

#### List a bench's certificates [#list-a-benchs-certificates]

```bash
fmx ssl list mybench
```

#### List every certificate fmx manages [#list-every-certificate-fmx-manages]

Every bench and the external domains together. A bench fmx cannot read is reported in place, not fatal.

```bash
fmx ssl list all
```

#### List the external domains [#list-the-external-domains]

```bash
fmx ssl list external
```

### Arguments [#arguments_1]

<ArgList>
<Arg name="BENCH|all|external">
Bench, or 'all' for every bench and the external domains together. Required: there is no default bench to fall back on. Naming a single domain is refused: this reports every certificate the bench holds.
</Arg>
</ArgList>

### Options [#options_1]

<OptionList>
<Option flag="--json" default="false">
Emit this command's result as JSON on clean stdout.
</Option>

<Option flag="--fields" placeholder="FIELD...">
Keys to keep in the --json result, comma-separated or repeated, e.g. --fields name,status. Ignored without --json.
</Option>
</OptionList>

## `fmx ssl add` [#fmx-ssl-add]

### Usage [#usage_3]

```console
$ fmx ssl add BENCH(/DOMAIN)|external [OPTIONS]
```

Issue or import an SSL certificate for a domain and point nginx at it

Bench mode takes a bench name and one of its configured domains (add new ones with fmx domain add BENCH DOMAIN). Naming just the bench offers its domains to pick from, but only with an interactive terminal attached; a script or a --json run must name BENCH/DOMAIN, or BENCH/all for every domain the bench serves. 'external/DOMAIN' issues for an external Docker project instead.

--dev also installs fmx's dev CA into the host's trust stores, which needs sudo; that step can fail without failing the command, since the certificate is already issued by the time it runs, and fmx ssl ca install redoes just the trust-store step on its own.

### Examples [#examples_2]

#### Issue a certificate for a bench domain [#issue-a-certificate-for-a-bench-domain]

Naming just the bench with no domain offers its configured domains to pick from, but only with a terminal attached; a script or a --json run must name BENCH/DOMAIN, or BENCH/all for every domain the bench serves.

```bash
fmx ssl add mybench/example.com
```

#### Issue one when the domain has no public A record [#issue-one-when-the-domain-has-no-public-a-record]

DNS-01 needs provider credentials, see fmx ssl dns-config.

```bash
fmx ssl add mybench/example.com --challenge dns01
```

#### Rehearse against the staging server first [#rehearse-against-the-staging-server-first]

```bash
fmx ssl add mybench/example.com --test-ca
```

#### Issue for every domain the bench serves [#issue-for-every-domain-the-bench-serves]

One certificate per hostname, each site's own name and its aliases. Bare 'all' is refused here: issuing across every bench at once can cross Let's Encrypt's rate limit.

```bash
fmx ssl add mybench/all
```

#### Issue for an external Docker project [#issue-for-an-external-docker-project]

```bash
fmx ssl add external/example.com
```

#### Import an operator-issued certificate [#import-an-operator-issued-certificate]

No issuance: fmx copies the files in, links them into the global proxy, and restarts it. Add --ca to also trust a private CA for outbound self-calls once you run 'fmx start BENCH' to apply the updated compose.

```bash
fmx ssl add mybench/example.com --custom \
    --cert ./example.com.crt --key ./example.com.key
```

#### Validate through a delegated zone [#validate-through-a-delegated-zone]

acme.sh looks for _acme-challenge.acme.example.net instead of the bench's own zone.

```bash
fmx ssl add mybench/example.com --challenge dns01 --cname acme.example.net
```

#### Authenticate DNS-01 against a second Cloudflare account [#authenticate-dns-01-against-a-second-cloudflare-account]

acct-b is a label stored by fmx ssl dns-config cloudflare --name acct-b, at either global or bench scope.

```bash
fmx ssl add mybench/example.com --challenge dns01 --dns-provider acct-b
```

### Arguments [#arguments_2]

<ArgList>
<Arg name="BENCH(/DOMAIN)|external">
Bench, or BENCH/DOMAIN to act on one hostname it serves. 'BENCH/all' means every domain of that bench; 'external/DOMAIN' is for a domain with no bench.
</Arg>
</ArgList>

### Options [#options_2]

<OptionList>
<Option flag="-c, --challenge" placeholder="[dns01|http01]" default="http01">
ACME validation method.
</Option>

<Option flag="--cname" placeholder="DOMAIN">
Delegated zone for _acme-challenge. dns01 only.
</Option>

<Option flag="--dns-provider" placeholder="TEXT">
Label of the \[ssl.dns_providers] credential set that authenticates this domain, from fmx ssl dns-config cloudflare --name. Omit for the default account. dns01 only.
</Option>

<Option flag="--test-ca" default="false">
Rehearse against Let's Encrypt staging. Nothing is kept: no certificate, no nginx change.
</Option>

<Option flag="--dev" default="false">
Issue from fmx's local CA, so no internet or public DNS is needed.
</Option>

<Option flag="--skip-dns-check" default="false">
Skip the DNS pre-check. An external/DOMAIN issuance, or a bench dns01 issuance with --cname.
</Option>

<Option flag="--wait-for-dns" default="false">
Wait up to 5 min for the CNAME. An external/DOMAIN issuance, or a bench dns01 issuance with --cname.
</Option>

<Option flag="--custom" default="false">
Import an operator-supplied certificate instead of issuing one. Needs --cert and --key.
</Option>

<Option flag="--cert" placeholder="PATH">
Certificate file (PEM). --custom only.
</Option>

<Option flag="--key" placeholder="PATH">
Private key file (PEM), unencrypted. --custom only.
</Option>

<Option flag="--ca" placeholder="PATH">
CA bundle file (PEM). Optional; when given, bench containers trust it for outbound self-calls once you run 'fmx start BENCH' to apply the updated compose. --custom only.
</Option>

<Option flag="-y, --yes" default="false">
Replace an existing custom certificate without asking for confirmation.
</Option>

<Option flag="--json" default="false">
Emit this command's result as JSON on clean stdout.
</Option>

<Option flag="--fields" placeholder="FIELD...">
Keys to keep in the --json result, comma-separated or repeated, e.g. --fields name,status. Ignored without --json.
</Option>
</OptionList>

## `fmx ssl remove` [#fmx-ssl-remove]

### Usage [#usage_4]

```console
$ fmx ssl remove BENCH(/DOMAIN)|external [OPTIONS]
```

Delete an SSL certificate and go back to serving the domain over plain HTTP

Naming just the bench offers the domains it serves to pick from. Asks for confirmation unless you pass --yes. 'external/DOMAIN' deletes an external Docker project's certificate and nginx config instead of a bench's.

### Examples [#examples_3]

#### Delete a bench certificate [#delete-a-bench-certificate]

Naming just the bench with no domain offers its domains to pick from interactively.

```bash
fmx ssl remove mybench/example.com
```

#### Delete without the confirmation prompt [#delete-without-the-confirmation-prompt]

```bash
fmx ssl remove mybench/example.com --yes
```

#### Delete every certificate the bench holds [#delete-every-certificate-the-bench-holds]

Back to plain HTTP on every domain of that bench. Bare 'all' is refused here.

```bash
fmx ssl remove mybench/all
```

#### Delete an external domain's certificate [#delete-an-external-domains-certificate]

```bash
fmx ssl remove external/example.com
```

### Arguments [#arguments_3]

<ArgList>
<Arg name="BENCH(/DOMAIN)|external">
Bench, or BENCH/DOMAIN to act on one hostname it serves. 'BENCH/all' means every domain of that bench; 'external/DOMAIN' is for a domain with no bench.
</Arg>
</ArgList>

### Options [#options_3]

<OptionList>
<Option flag="-y, --yes" default="false">
Delete without asking for confirmation.
</Option>
</OptionList>

## `fmx ssl acme-sh` [#fmx-ssl-acme-sh]

### Usage [#usage_5]

```console
$ fmx ssl acme-sh
```

Run the bundled acme.sh directly, against fmx's certificate home

An escape hatch for inspection and recovery. fmx does not see what you change this way, so use fmx ssl add, renew and remove for normal work.

acme.sh is installed the first time fmx ssl add issues a Let's Encrypt certificate, and this command refuses to run until then. An fmx ssl add --dev certificate comes from fmx's own CA and does not install it.

### Examples [#examples_4]

#### Show acme.sh's own help [#show-acmeshs-own-help]

```bash
fmx ssl acme-sh
```

#### List the certificates acme.sh holds [#list-the-certificates-acmesh-holds]

```bash
fmx ssl acme-sh --list
```

#### Inspect one certificate [#inspect-one-certificate]

```bash
fmx ssl acme-sh --info -d example.com
```

#### Force a renewal acme.sh's own way [#force-a-renewal-acmeshs-own-way]

Bypasses fmx's not-due check and its bookkeeping. fmx ssl renew --force is the supported route.

```bash
fmx ssl acme-sh --renew -d example.com --force
```

## `fmx ssl dns-config` [#fmx-ssl-dns-config]

Store DNS provider credentials for DNS-01 challenges.

### Usage [#usage_6]

```console
$ fmx ssl dns-config COMMAND [ARGS]...
```

| Command | Description |
|---|---|
| [`fmx ssl dns-config cloudflare`](#fmx-ssl-dns-config-cloudflare) | Store Cloudflare API credentials for DNS-01 certificate issuance |

### `fmx ssl dns-config cloudflare` [#fmx-ssl-dns-config-cloudflare]

#### Usage [#usage_7]

```console
$ fmx ssl dns-config cloudflare BENCH [OPTIONS]
```

Store Cloudflare API credentials for DNS-01 certificate issuance

Credentials are global; pass a bench name to override them for that bench alone. An API token needs Zone > DNS > Edit, created at https://dash.cloudflare.com/profile/api-tokens

A --name stores the credentials as a labelled set, so one host or bench can hold several Cloudflare accounts (or several least-privilege tokens) at once. A certificate picks one with fmx ssl add --dns-provider LABEL; certificates that name no label keep using the unlabelled default.

#### Examples [#examples_5]

##### Store a global API token [#store-a-global-api-token]

```bash
fmx ssl dns-config cloudflare --api-token cf_AbCdEf1234567890
```

##### Store a second account under a label [#store-a-second-account-under-a-label]

Labelled sets go to [ssl.dns_providers.acct-b]; bind one with fmx ssl add BENCH/DOMAIN --challenge dns01 --dns-provider acct-b.

```bash
fmx ssl dns-config cloudflare --api-token cf_ZyXwVu0987654321 --name acct-b
```

##### Override the token for one bench [#override-the-token-for-one-bench]

```bash
fmx ssl dns-config cloudflare mybench --api-token cf_ZyXwVu0987654321
```

##### Store a labelled set for one bench only [#store-a-labelled-set-for-one-bench-only]

```bash
fmx ssl dns-config cloudflare mybench --api-token cf_QqRrSs1122334455 --name acct-b
```

##### Use a legacy Global API Key instead [#use-a-legacy-global-api-key-instead]

```bash
fmx ssl dns-config cloudflare --api-key 1234567890abcdef1234 --email admin@example.com
```

##### Show what is stored [#show-what-is-stored]

Lists every labelled set at both scopes, secrets masked. With a bench name, prints that bench's sets as well as the global ones, and --name narrows to one label.

```bash
fmx ssl dns-config cloudflare --show
```

##### Drop one labelled set [#drop-one-labelled-set]

Without --name, a scope holding more than one set is refused rather than guessed at.

```bash
fmx ssl dns-config cloudflare --remove --name acct-b
```

#### Arguments [#arguments_4]

<ArgList>
<Arg name="BENCH">
Bench to configure. Omit for global credentials.
</Arg>
</ArgList>

#### Options [#options_4]

<OptionList>
<Option flag="--api-token" placeholder="TEXT">
Cloudflare API token, scoped to the zones you issue for.
</Option>

<Option flag="--api-key" placeholder="TEXT">
Legacy Global API Key, which grants full account access. Requires --email.
</Option>

<Option flag="--email" placeholder="TEXT">
Cloudflare account email. Required with --api-key only.
</Option>

<Option flag="-n, --name" placeholder="TEXT">
Label for this credential set, e.g. an account name. Omit for the default account.
</Option>

<Option flag="-s, --show" default="false">
Print the stored credentials, secrets masked. Writes nothing.
</Option>

<Option flag="-r, --remove" default="false">
Delete the stored credentials.
</Option>
</OptionList>

## `fmx ssl ca` [#fmx-ssl-ca]

Inspect, install or remove fmx's dev CA in this host's trust stores.

### Usage [#usage_8]

```console
$ fmx ssl ca COMMAND [ARGS]...
```

| Command | Description |
|---|---|
| [`fmx ssl ca status`](#fmx-ssl-ca-status) | Show fmx's dev CA and every trust store on this host that currently trusts it |
| [`fmx ssl ca install`](#fmx-ssl-ca-install) | Install fmx's dev CA into this host's OS and browser trust stores |
| [`fmx ssl ca remove`](#fmx-ssl-ca-remove) | Remove fmx's dev CA from every trust store on this host that has it |

### `fmx ssl ca status` [#fmx-ssl-ca-status]

#### Usage [#usage_9]

```console
$ fmx ssl ca status [OPTIONS]
```

Show fmx's dev CA and every trust store on this host that currently trusts it

Each store is asked directly (the keychain, the system CA directories, each browser's NSS database), never the .installed marker fmx writes next to the CA: that marker records only that one install once succeeded, not where, and not whether it is still there. A CA fmx believes it installed but no store actually holds is the case this command exists to surface, and `fmx ssl ca install` is the fix.

#### Examples [#examples_6]

##### Is fmx's dev CA trusted on this host? [#is-fmxs-dev-ca-trusted-on-this-host]

Which of this host's trust stores carry fmx's development CA, and where the certificate itself lives.

```bash
fmx ssl ca status
```

##### Check it as data [#check-it-as-data]

trusted_stores is the same list the plain-text view calls trusted, but the JSON result skips the prose warnings: on a host with Firefox installed and no certutil, fmx silently skipped the NSS store, so Firefox still shows an untrusted-certificate page even though this JSON reports every other store as trusting the CA.

```bash
fmx ssl ca status --json
```

#### Options [#options_5]

<OptionList>
<Option flag="--json" default="false">
Emit this command's result as JSON on clean stdout.
</Option>

<Option flag="--fields" placeholder="FIELD...">
Keys to keep in the --json result, comma-separated or repeated, e.g. --fields name,status. Ignored without --json.
</Option>
</OptionList>

### `fmx ssl ca install` [#fmx-ssl-ca-install]

#### Usage [#usage_10]

```console
$ fmx ssl ca install
```

Install fmx's dev CA into this host's OS and browser trust stores

fmx installs the CA by itself the first time it issues a dev certificate, and only once. This command is the way back when that one attempt did not stick or no longer covers everything: a sudo prompt that was declined, a browser profile created afterwards, a restored machine. It is safe to run repeatedly.

A CA that does not exist yet is not created here: it is minted the first time a bench asks for a dev certificate.

#### Examples [#examples_7]

##### Trust the dev CA on this host [#trust-the-dev-ca-on-this-host]

Only THIS host's stores: its keychain, its CA directories, its own NSS databases. Reaching the bench over SSH and browsing from a laptop leaves the laptop untouched, which is why it still warns -- copy the certificate ('fmx ssl ca status' prints its path) and trust it there too.

```bash
fmx ssl ca install
```

### `fmx ssl ca remove` [#fmx-ssl-ca-remove]

#### Usage [#usage_11]

```console
$ fmx ssl ca remove [OPTIONS]
```

Remove fmx's dev CA from every trust store on this host that has it

Certificates signed by this CA stop being trusted the moment it is removed, so every dev bench served over https will warn until the CA is installed again. Nothing else is affected: the certificates themselves, the benches and their data are untouched.

The CA key and certificate stay on disk unless --delete-ca is passed, which is what lets `fmx ssl ca install` put the same CA back. Deleting them means the next dev certificate is signed by a NEW CA that every client must be told to trust again.

#### Examples [#examples_8]

##### Stop trusting the dev CA [#stop-trusting-the-dev-ca]

```bash
fmx ssl ca remove
```

##### See which stores would be touched, change nothing [#see-which-stores-would-be-touched-change-nothing]

```bash
fmx ssl ca remove --dry-run
```

#### Options [#options_6]

<OptionList>
<Option flag="-y, --yes" default="false">
Remove without asking for confirmation.
</Option>

<Option flag="--dry-run" default="false">
Print the stores that would be touched and exit; never prompts.
</Option>

<Option flag="--delete-ca" default="false">
Also delete the CA key and certificate from disk.
</Option>

<Option flag="--json" default="false">
Emit this command's result as JSON on clean stdout.
</Option>

<Option flag="--fields" placeholder="FIELD...">
Keys to keep in the --json result, comma-separated or repeated, e.g. --fields name,status. Ignored without --json.
</Option>
</OptionList>

## `fmx ssl schedule` [#fmx-ssl-schedule]

Schedule, inspect or stop automatic certificate renewal on this host.

### Usage [#usage_12]

```console
$ fmx ssl schedule COMMAND [ARGS]...
```

| Command | Description |
|---|---|
| [`fmx ssl schedule status`](#fmx-ssl-schedule-status) | Show whether certificate renewal is scheduled on this host |
| [`fmx ssl schedule enable`](#fmx-ssl-schedule-enable) | Schedule automatic certificate renewal on this host |
| [`fmx ssl schedule disable`](#fmx-ssl-schedule-disable) | Stop the scheduled certificate renewal on this host |

### `fmx ssl schedule status` [#fmx-ssl-schedule-status]

#### Usage [#usage_13]

```console
$ fmx ssl schedule status (external) [OPTIONS]
```

Show whether certificate renewal is scheduled on this host

Reads the crontab itself rather than fmx's own config, so an entry someone edited or deleted by hand is reported as it actually is. 'external' reports the external-domain entry alone.

A schedule whose recorded binary no longer exists is reported as broken rather than enabled: that is the silent 3am failure this command exists to catch.

#### Examples [#examples_9]

##### Check whether anything renews certificates on this host [#check-whether-anything-renews-certificates-on-this-host]

```bash
fmx ssl schedule status
```

##### Check only the external-domain entry [#check-only-the-external-domain-entry]

```bash
fmx ssl schedule status external
```

##### Read it from a script [#read-it-from-a-script]

Reports state, the times it runs, the command it runs, and how many certificates are at risk.

```bash
fmx ssl schedule status --json
```

#### Arguments [#arguments_5]

<ArgList>
<Arg name="(external)">
Limit to the external-domain entry. Omit to report the bench entry.
</Arg>
</ArgList>

#### Options [#options_7]

<OptionList>
<Option flag="--json" default="false">
Emit this command's result as JSON on clean stdout.
</Option>

<Option flag="--fields" placeholder="FIELD...">
Keys to keep in the --json result, comma-separated or repeated, e.g. --fields name,status. Ignored without --json.
</Option>
</OptionList>

### `fmx ssl schedule enable` [#fmx-ssl-schedule-enable]

#### Usage [#usage_14]

```console
$ fmx ssl schedule enable (external) [OPTIONS]
```

Schedule automatic certificate renewal on this host

Writes one crontab entry that runs 'fmx ssl renew all' twice a day. A certificate that is not yet due is left alone, so the run costs nothing on the days nothing expires. A second entry covers external domains, and is written only when this host has any. 'external' writes or updates only that second entry, leaving the bench entry untouched.

fmx owns only the entries it marked as its own. A renewal line you wrote by hand is never rewritten or removed.

#### Examples [#examples_10]

##### Schedule renewal with fmx choosing the time [#schedule-renewal-with-fmx-choosing-the-time]

Twice a day, twelve hours apart, at a random minute so a thousand fmx hosts do not reach Let's Encrypt together.

```bash
fmx ssl schedule enable
```

##### Schedule only the external domains [#schedule-only-the-external-domains]

Writes or updates just the external-domain entry, leaving the bench entry (if any) untouched.

```bash
fmx ssl schedule enable external
```

##### Pick the hour yourself [#pick-the-hour-yourself]

Schedules 04:xx and 16:xx. The minute stays fmx's to choose.

```bash
fmx ssl schedule enable --at 04:00
```

##### See the crontab line without writing it [#see-the-crontab-line-without-writing-it]

```bash
fmx ssl schedule enable --dry-run
```

#### Arguments [#arguments_6]

<ArgList>
<Arg name="(external)">
Limit to the external-domain entry. Omit for the bench entry (and the external one automatically, if this host has external certificates).
</Arg>
</ArgList>

#### Options [#options_8]

<OptionList>
<Option flag="--at" placeholder="TEXT">
Hour of the first daily run, written as HH:MM. fmx picks the minute.
</Option>

<Option flag="--dry-run" default="false">
Print the crontab entry and write nothing.
</Option>

<Option flag="-y, --yes" default="false">
Replace an existing schedule without asking.
</Option>
</OptionList>

### `fmx ssl schedule disable` [#fmx-ssl-schedule-disable]

#### Usage [#usage_15]

```console
$ fmx ssl schedule disable (external) [OPTIONS]
```

Stop the scheduled certificate renewal on this host

Removes the crontab entries fmx wrote and nothing else. A renewal line someone added by hand is named and left in place: fmx did not write it, so fmx does not remove it. 'external' removes only the external-domain entry, leaving the bench entry untouched.

Certificates keep working until they expire. Nothing renews them afterwards.

#### Examples [#examples_11]

##### Stop renewing certificates automatically [#stop-renewing-certificates-automatically]

```bash
fmx ssl schedule disable
```

##### Stop renewing only the external domains [#stop-renewing-only-the-external-domains]

Removes just the external-domain entry, leaving the bench entry (if any) untouched.

```bash
fmx ssl schedule disable external
```

#### Arguments [#arguments_7]

<ArgList>
<Arg name="(external)">
Limit to the external-domain entry. Omit to remove everything fmx scheduled.
</Arg>
</ArgList>

#### Options [#options_9]

<OptionList>
<Option flag="-y, --yes" default="false">
Remove the schedule without asking.
</Option>
</OptionList>

## See also [#see-also]

- [Issuing a certificate](/tasks/issue-https-certificate)