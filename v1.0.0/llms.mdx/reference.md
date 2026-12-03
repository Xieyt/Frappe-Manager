# Reference (/reference)

Lookup, not learning. These pages are written to be searched and deep-linked rather than read front to back. For the mental model start at [How fmx works](/concepts); for workflows see the [Guides](/guides) and [Deployment](/deploy).

<Cards>
<Card title="Configuration files" href="/reference/configuration">
Every key in `fm_config.toml` and `bench_config.toml`: default, type, the environment variable that overrides it, and the command that changes it. One named anchor per key, for example [`restart_policy`](/reference/configuration#restart-policy) and [`[workers]`](/reference/configuration#workers).
</Card>

<Card title="Logs and debugging" href="/reference/logs">
Where every log lives, what `fm.log` and `fmx logs` each show you, the JSON access log both nginx hops share, the console verbosity flags, and how to rotate the logs nothing rotates for you.
</Card>

<Card title="Migrations" href="/reference/migrations">
How the two migration tiers behave: why `fmx migrate` refuses a stale services tier, why a stale bench is refused rather than used, what `--on-failure` decides, and which backups can be skipped.
</Card>

<Card title="Migration history" href="/reference/migration-history">
What each shipped migration actually changed, version by version, plus the extra backup artifacts individual versions take. The archaeology page for installs that sat out several releases.
</Card>

<Card title="Process locks" href="/reference/locks">
How fmx processes on one host keep out of each other's way: the host-wide migration lock, the per-bench lock behind `switch` and `bake` refusals, and why observation commands are never fenced.
</Card>

<Card title="What fmx writes" href="/reference/state-changes">
Which files fmx regenerates without asking, which ones it shares with you through markers, and which are yours. Also when a write actually takes effect, since a reload, a restart and a recreate apply different things.
</Card>

<Card title="Architecture" href="/reference/architecture">
The runtime topology: which containers exist in each tier, the shared networks and volumes, the on-disk layout of a bench, and which process serves what inside the bench container.
</Card>

<Card title="Inside the bench container" href="/reference/bench-container">
The second program also called `fmx`: the service manager that runs inside a bench container. Restart one process, drain jobs before a migration, or debug a stuck service without touching the rest of the bench.
</Card>

<Card title="Driving fmx from a script" href="/reference/scripting">
The machine-readable surface: `--help --json` to discover commands, a command's own `--json` for its result, `--events json` to watch a run live, addresses, exit codes, and what still isn't scriptable.
</Card>
</Cards>

Command flags are documented per command under [Commands](/commands).