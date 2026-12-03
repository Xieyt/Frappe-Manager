# Guides (/guides)

Your bench already exists, dev or prod, laptop or server. These pages are task-shaped: pick the thing you're trying to do. If you haven't read [How fmx works](/concepts) yet, start there instead: most of what follows assumes you already know what a runtime and an environment are.

For immutable releases and rolling swaps, see [Deployment](/deploy) instead.

## The daily loop [#the-daily-loop]

<Cards>
<Card title="App management" href="/guides/app-management">
Install, update and pin Frappe apps at create time or later with `fmx apps add`, private repos and monorepo subdirectories included.
</Card>

<Card title="Python and Node versions" href="/guides/python-node-versions">
Pin toolchain versions per bench, or let fmx auto-detect them from Frappe's requirements.
</Card>

<Card title="VS Code integration" href="/guides/vscode">
Attach VS Code to a bench's running container: fmx's extension set, and a Frappe debug config that steps into framework code.
</Card>

<Card title="Admin tools" href="/guides/admin-tools">
Mailpit for mail and Adminer for the database, plus the `fmx auth` basic auth prompt that can front either the tools or the whole site.
</Card>
</Cards>

## Domains, security and data [#domains-security-and-data]

<Cards>
<Card title="Domains and remote access" href="/guides/domains">
How routing works, serving a bench on multiple domains, and tunneling a local bench to the internet.
</Card>

<Card title="Customizing the bench's nginx" href="/guides/nginx-customization">
Add your own nginx directives, server blocks, or take over a domain completely, without fmx's own render overwriting what you wrote.
</Card>

<Card title="HTTPS certificates" href="/guides/ssl">
Let's Encrypt over HTTP-01 or Cloudflare DNS-01, fmx's own CA for locally trusted development certificates, or a certificate you bring yourself.
</Card>

<Card title="Hosting on a server" href="/guides/hosting">
The end-to-end runbook: fresh server to HTTPS-served production benches, one domain per client.
</Card>

<Card title="Backup and restore" href="/guides/backup-restore">
Three tools, three jobs: `bench` owns site data, fmx owns its own safety nets around migrations and deploys, the host filesystem gets copies off the machine. Which is which, and how to restore.
</Card>

<Card title="External database" href="/guides/external-database">
Point a site at your own MariaDB server instead of fmx's `mariadb`. Declared per site, not per bench.
</Card>
</Cards>

## Elsewhere [#elsewhere]

A few tasks are documented where the thing they change lives:

| I want to | Page |
|---|---|
| Switch a bench between `dev` and `prod` | [Environments](/concepts/environments) |
| Raise the file upload limit | [`upload_limit` reference](/reference/configuration#upload-limit) |
| Run fmx on Windows | [Installation](/getting-started/installation#windows) |
| Run bench commands, or get a shell in a bench | [`fmx shell` command](/commands/shell) |
| Restart or drain a single process without touching the whole bench | [Inside the bench container](/reference/bench-container) |