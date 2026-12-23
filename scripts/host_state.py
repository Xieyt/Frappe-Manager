#!/usr/bin/env python3
"""Record everything about an fm host that a migration must not change, as JSON.

Run it before the upgrade and again after, then `--diff` the two files: what changed is the
answer, and what is missing from the capture is invisible forever, so this errs towards
recording too much.

Reads files, the Docker daemon and HTTP only -- never fm's own output. fm is the thing being
upgraded: its command names, its table shapes and its JSON all move across the versions this
check spans, so a capture built on them cannot compare the two sides.

Runs on the host, with no dependencies beyond python3, docker and openssl.

    python3 host_state.py > before.json          # on the host, before
    python3 host_state.py > after.json           # on the host, after
    python3 host_state.py --diff before.json after.json

Secrets are recorded as a digest, never a value: a capture is pasted into tickets and diffs.
A digest still answers the question that matters -- did this password change -- without
carrying the password.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SECRET_KEY = re.compile(
    r"pass|secret|token|key$|_key|encryption|credential|auth_pass|admin_pass",
    re.IGNORECASE,
)
# Keys whose value is a secret's NAME or PATH, not the secret: recorded in full, because a
# changed path is exactly the kind of breakage this capture exists to catch.
PATHLIKE = re.compile(r"path$|_dir$|file$", re.IGNORECASE)


def digest(value: object) -> str:
    return "sha256:" + hashlib.sha256(str(value).encode()).hexdigest()[:16]


def redact(data):
    """Recursively replace secret-looking values with a digest of themselves."""
    if isinstance(data, dict):
        out = {}
        for key, value in data.items():
            if isinstance(value, (dict, list)):
                out[key] = redact(value)
            elif SECRET_KEY.search(str(key)) and not PATHLIKE.search(str(key)) and value not in (None, "", False):
                out[key] = digest(value)
            else:
                out[key] = value
        return out
    if isinstance(data, list):
        return [redact(item) for item in data]
    return data


def run(*args: str, timeout: int = 60) -> str:
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"<error: {e}>"
    return (proc.stdout or proc.stderr).strip()


def run_json(*args: str, timeout: int = 60):
    raw = run(*args, timeout=timeout)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"<unparsed>": raw[:400]}


def read_toml(path: Path):
    if not path.exists():
        return None
    try:
        import tomllib

        with path.open("rb") as handle:
            return redact(tomllib.load(handle))
    except Exception as e:  # a config this probe cannot read is itself a finding
        return {"<unreadable>": str(e)}


def read_json_file(path: Path):
    if not path.exists():
        return None
    try:
        return redact(json.loads(path.read_text()))
    except Exception as e:
        return {"<unreadable>": str(e)}


def fm_root() -> Path:
    """The bench folder, under either name: 1.0.0 renamed `sites` to `benches`."""
    home = Path(os.environ.get("FMX_HOME") or os.environ.get("FRAPPE_MANAGER_HOME") or Path.home() / "frappe")
    benches = home / "benches"
    return benches if benches.is_dir() else home / "sites"


def containers() -> dict:
    """Every container's image, state, restart policy, ports and binds, keyed by name.

    The restart policy is read off the DAEMON, not the compose file: a container keeps the
    policy it was created with, so the file can say one thing while a reboot does another.
    """
    names = run("docker", "ps", "-a", "--format", "{{.Names}}").splitlines()
    out = {}
    for name in sorted(n for n in names if n and not n.startswith("<")):
        info = run_json(
            "docker",
            "inspect",
            "-f",
            "{{json .}}",
            name,
        )
        if not isinstance(info, dict) or "State" not in info:
            out[name] = {"<uninspectable>": True}
            continue
        config = info.get("Config") or {}
        host_config = info.get("HostConfig") or {}
        env = config.get("Env") or []
        out[name] = {
            "image": config.get("Image"),
            "image_id": (info.get("Image") or "")[:19],
            "state": (info.get("State") or {}).get("Status"),
            "health": ((info.get("State") or {}).get("Health") or {}).get("Status"),
            "restart_policy": (host_config.get("RestartPolicy") or {}).get("Name"),
            "binds": sorted(host_config.get("Binds") or []),
            "ports": {
                port: [f"{b.get('HostIp')}:{b.get('HostPort')}" for b in (bindings or [])]
                for port, bindings in sorted((host_config.get("PortBindings") or {}).items())
            },
            "virtual_host": next((v.split("=", 1)[1] for v in env if v.startswith("VIRTUAL_HOST=")), None),
            "entrypoint": config.get("Entrypoint"),
        }
    return out


# The proxy's certificate links are written for the container, so their targets are absolute
# paths INSIDE it. From the host they look broken; this is where that prefix really lives.
CONTAINER_SSL = "/usr/share/nginx/"


def _on_host(crt: Path, services_dir: Path) -> Path | None:
    """The file a certificate link actually names, read from the host."""
    if crt.exists():
        return crt
    if not crt.is_symlink():
        return None
    target = str(crt.readlink())
    if target.startswith(CONTAINER_SSL):
        candidate = services_dir / "nginx-proxy" / target[len(CONTAINER_SSL) :]
        return candidate if candidate.exists() else None
    return None


def certificates(services_dir: Path) -> dict:
    """Every certificate the proxy can serve, by file: who it is for and when it dies."""
    out = {}
    for crt in sorted(services_dir.rglob("*.crt")):
        key = str(crt.relative_to(services_dir))
        real = _on_host(crt, services_dir)
        if real is None:
            # A link nothing resolves is itself worth recording: the proxy still names it.
            out[key] = {"<unresolvable link>": str(crt.readlink()) if crt.is_symlink() else None}
            continue
        text = run("openssl", "x509", "-in", str(real), "-noout", "-subject", "-enddate", "-ext", "subjectAltName")
        names = sorted(set(re.findall(r"DNS:([^\s,]+)", text)))
        end = re.search(r"notAfter=(.+)", text)
        issuer = run("openssl", "x509", "-in", str(real), "-noout", "-issuer")
        out[key] = {
            "domains": names,
            "not_after": end.group(1).strip() if end else None,
            "issuer": issuer.replace("issuer=", "").strip() or None,
            "fingerprint": digest(real.read_bytes()),
            "via_container_path": real != crt,
        }
    return out


def http_probe(domain: str) -> dict:
    """What a visitor gets, asked of the proxy on this host rather than through DNS.

    `--resolve`, not a Host header: TLS picks the certificate from SNI, and a Host header leaves
    SNI as the literal address, which a vhost proxy answers by closing the connection. Measured:
    every https probe read 000 until this changed.
    """
    out = {}
    for scheme, port in (("http", 80), ("https", 443)):
        for path in ("/api/method/ping", "/login"):
            out[f"{scheme}{path}"] = run(
                "curl",
                "-s",
                "-o",
                "/dev/null",
                "-k",
                "-m",
                "15",
                "-w",
                "%{http_code}",
                "--resolve",
                f"{domain}:{port}:127.0.0.1",
                f"{scheme}://{domain}:{port}{path}",
                timeout=25,
            )
    out["ping_body"] = run(
        "curl",
        "-s",
        "-k",
        "-m",
        "15",
        "--resolve",
        f"{domain}:443:127.0.0.1",
        f"https://{domain}/api/method/ping",
        timeout=25,
    )[:120]
    out["cert_served"] = run(
        "sh",
        "-c",
        f"echo | openssl s_client -connect 127.0.0.1:443 -servername {domain} 2>/dev/null "
        f"| openssl x509 -noout -subject -enddate 2>/dev/null | tr '\\n' ' '",
        timeout=25,
    )
    return out


def app_commits(bench_dir: Path) -> dict:
    """Each app's checked-out commit: the only honest statement of what a mount bench runs."""
    apps_dir = bench_dir / "workspace" / "frappe-bench" / "apps"
    out = {}
    if not apps_dir.is_dir():
        return out
    for app in sorted(p for p in apps_dir.iterdir() if p.is_dir()):
        out[app.name] = {
            "commit": run("git", "-C", str(app), "rev-parse", "HEAD")[:12],
            "branch": run("git", "-C", str(app), "rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(run("git", "-C", str(app), "status", "--porcelain")),
        }
    return out


def compose_services(path: Path) -> list[str]:
    """Service names only: a two-space key also matches `networks:`, `volumes:` and `secrets:`
    entries, which is how a capture ends up claiming a bench runs a service called
    `global-backend-network`."""
    if not path.exists():
        return []
    names, inside = [], False
    for line in path.read_text(errors="replace").splitlines():
        if re.match(r"^[a-zA-Z0-9_-]+:", line):
            inside = line.startswith("services:")
            continue
        if inside:
            match = re.match(r"^  ([a-zA-Z0-9._-]+):", line)
            if match:
                names.append(match.group(1))
    return sorted(names)


def nginx_effective(bench_dir: Path) -> dict:
    """What the bench's own nginx actually enforces, not what the config asked for.

    The bench's nginx lives at `<bench>/configs/nginx/conf`, beside the workspace rather than
    inside it -- the upload limit, the server names and the listen lines are all there.
    """
    out = {}
    for conf_dir in (bench_dir / "configs" / "nginx" / "conf", bench_dir / "workspace" / "frappe-bench" / "config"):
        if not conf_dir.is_dir():
            continue
        for conf in sorted(conf_dir.rglob("*.conf")):
            text = conf.read_text(errors="replace")
            for key in ("client_max_body_size", "server_name", "listen", "proxy_read_timeout"):
                for match in re.findall(rf"^\s*{key}\s+([^;]+);", text, re.MULTILINE):
                    out.setdefault(key, []).append(match.strip())
    return {k: sorted(set(v)) for k, v in out.items()}


def site_state(bench_dir: Path) -> dict:
    sites_dir = bench_dir / "workspace" / "frappe-bench" / "sites"
    out = {}
    if not sites_dir.is_dir():
        return out
    for site in sorted(p for p in sites_dir.iterdir() if p.is_dir() and (p / "site_config.json").exists()):
        config = read_json_file(site / "site_config.json") or {}
        files_public = site / "public" / "files"
        files_private = site / "private" / "files"
        out[site.name] = {
            "site_config": config,
            "site_config_keys": sorted(config.keys()),
            "files_public_count": sum(1 for _ in files_public.rglob("*")) if files_public.is_dir() else 0,
            "files_private_count": sum(1 for _ in files_private.rglob("*")) if files_private.is_dir() else 0,
            "assets_is_symlink": (sites_dir / "assets").is_symlink(),
        }
    return out


def bench_state(bench_dir: Path) -> dict:
    workspace = bench_dir / "workspace" / "frappe-bench"
    return {
        "bench_config": read_toml(bench_dir / "bench_config.toml"),
        "common_site_config": read_json_file(workspace / "sites" / "common_site_config.json"),
        "apps_txt": (workspace / "sites" / "apps.txt").read_text().split()
        if (workspace / "sites" / "apps.txt").exists()
        else [],
        "app_commits": app_commits(bench_dir),
        "sites": site_state(bench_dir),
        "nginx_effective": nginx_effective(bench_dir),
        "compose_services": compose_services(bench_dir / "docker-compose.yml"),
        "workers_compose_services": compose_services(bench_dir / "docker-compose.workers.yml"),
        "supervisor_confs": sorted(p.name for p in (workspace / "config").glob("*.conf"))
        if (workspace / "config").is_dir()
        else [],
        # Everything else sitting in the bench directory: deployer overlays, recovery logs,
        # whatever a person left there. A file fm does not write is a file fm will not carry.
        "bench_dir_files": sorted(
            p.name
            for p in bench_dir.iterdir()
            if p.name not in {"workspace", "backups", "logs", "configs", "bench_config.toml"}
        ),
        "bench_config_dir_files": sorted(p.name for p in (workspace / "config").iterdir())
        if (workspace / "config").is_dir()
        else [],
        "nginx_custom": sorted(p.name for p in (bench_dir / "configs" / "nginx" / "conf" / "custom").iterdir())
        if (bench_dir / "configs" / "nginx" / "conf" / "custom").is_dir()
        else [],
        "disk": run("du", "-sb", str(bench_dir), timeout=600).split("\t")[0],
    }


def host_scripts(home: Path) -> dict:
    """Shell scripts around the host, and whether each names the bench folder by its old name.

    These are the host's own automation -- backups, pruning, log rotation -- and nothing in fm
    updates them. A script that spells out `frappe/sites` keeps running after the folder is
    renamed and silently does its work on a path that no longer exists.
    """
    out = {}
    maintenance = home / "maintenance"
    found = list(maintenance.glob("*.sh")) if maintenance.is_dir() else []
    found += list(home.parent.glob("*.sh"))
    for script in sorted(found):
        try:
            text = script.read_text(errors="replace")
        except OSError as e:
            out[str(script)] = {"<unreadable>": str(e)}
            continue
        out[str(script)] = {
            "digest": digest(text),
            "lines": text.count("\n") + 1,
            "names_sites_folder": "frappe/sites" in text,
            "names_benches_folder": "frappe/benches" in text,
        }
    return out


def domains_of(state: dict) -> list[str]:
    """Every name this bench answers to.

    Four places hold one, and a name missing from the capture is a name nobody checks after the
    migration: the site directories, the bench's `alias_domains`, each `[[ssl_certificates]]`
    entry, and the site's own `domains` list.
    """
    names = set(state.get("sites", {}))
    config = state.get("bench_config") or {}
    # Both shapes, because this file is read on both sides of the 1.0.0 migration: before it,
    # aliases sit at the top level and certificates in `ssl_certificates`; after it, aliases move
    # under each `[sites]` entry and certificates into `[ssl].certificates`. Reading only one
    # shape makes a domain that merely MOVED look like a domain that disappeared.
    names.update(config.get("alias_domains") or [])
    for site_entry in (config.get("sites") or {}).values():
        if isinstance(site_entry, dict):
            names.update(site_entry.get("alias_domains") or [])
    certs = [*(config.get("ssl_certificates") or []), *((config.get("ssl") or {}).get("certificates") or [])]
    for cert in certs:
        if isinstance(cert, dict):
            names.add(cert.get("domain"))
            names.update(cert.get("alias_domains") or [])
    for site in state.get("sites", {}).values():
        site_config = site.get("site_config") or {}
        for key in ("host_name", "domains"):
            value = site_config.get(key)
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, str):
                    names.add(item.replace("https://", "").replace("http://", "").rstrip("/"))
    return sorted(n for n in names if n)


def capture(probe_http: bool, probe_db: bool) -> dict:
    home = Path(os.environ.get("FMX_HOME") or os.environ.get("FRAPPE_MANAGER_HOME") or Path.home() / "frappe")
    root = fm_root()
    services_dir = home / "services"

    benches = {}
    for bench_dir in sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []:
        state = bench_state(bench_dir)
        state["domains"] = domains_of(state)
        if probe_http:
            state["http"] = {d: http_probe(d) for d in state["domains"]}
        benches[bench_dir.name] = state

    return {
        "schema": 1,
        "host": {
            "hostname": run("hostname"),
            "kernel": run("uname", "-sr"),
            "docker": run("docker", "--version"),
            "disk": run("df", "-h", "/").splitlines()[-1].split(),
            "crontab": [
                line for line in run("crontab", "-l").splitlines() if line.strip() and not line.strip().startswith("#")
            ],
            "scripts": host_scripts(home),
        },
        "fm": {
            "bench_root": str(root),
            "bench_root_name": root.name,
            "fm_config": read_toml(home / "fm_config.toml"),
            # `command -v`, not `a || b`: a pipeline's status is its LAST command's, so
            # `fmx --version | tail -1` succeeds on a host with no fmx at all and the fallback
            # never runs. Measured: this field read empty on a host carrying fm 0.19.0.
            # ~/.local/bin is named because an ssh command's PATH does not include it.
            "version_on_path": run(
                "sh",
                "-c",
                'PATH="$HOME/.local/bin:$PATH"; for b in fmx fm; do command -v "$b" >/dev/null 2>&1 && { "$b" --version 2>&1 | tail -1; break; }; done',
            ),
        },
        "services": {
            "compose_services": compose_services(services_dir / "docker-compose.yml"),
            # Both spellings: 1.0.0 writes `vhost.d`/`conf.d`, the version before it `vhostd`/`confd`.
            "vhostd": sorted(
                p.name
                for d in ("vhost.d", "vhostd")
                if (services_dir / "nginx-proxy" / d).is_dir()
                for p in (services_dir / "nginx-proxy" / d).iterdir()
            ),
            "confd": sorted(
                p.name
                for d in ("conf.d", "confd")
                if (services_dir / "nginx-proxy" / d).is_dir()
                for p in (services_dir / "nginx-proxy" / d).iterdir()
            ),
            "external_domains": read_toml(services_dir / "nginx-proxy" / "external_domains.toml"),
            "certificates": certificates(services_dir) if services_dir.is_dir() else {},
        },
        "containers": containers(),
        "database": database_census(home) if probe_db else {"<skipped>": True},
        "benches": benches,
    }


def database_census(home: Path) -> dict:
    """Tables and users per schema, straight out of the running engine.

    The one check that says the DATA came through, not just the containers: an engine upgrade
    that lost a schema, or a site whose user is gone, looks perfectly healthy from outside.
    """
    config = read_toml(home / "fm_config.toml") or {}
    container = next(
        (
            name
            for name in run("docker", "ps", "--format", "{{.Names}}").splitlines()
            if "global-db" in name or "mariadb" in name
        ),
        None,
    )
    if not container:
        return {"<no database container running>": True}

    # The password is read from the file the host already keeps it in, never from the capture,
    # which carries only its digest.
    password = None
    secret = home / "services" / "secrets" / "db_root_password.txt"
    if secret.exists():
        password = secret.read_text().strip()
    else:
        try:
            import tomllib

            with (home / "fm_config.toml").open("rb") as handle:
                raw = tomllib.load(handle)
            for section in raw.values():
                if isinstance(section, dict):
                    for key, value in section.items():
                        if "password" in key.lower() and value:
                            password = value
                            break
                if password:
                    break
        except Exception as e:
            return {"<password unreadable>": str(e)}
    if not password:
        return {"<no database password found>": sorted(config)}

    sql = (
        "select table_schema, count(*) from information_schema.tables "
        "where table_schema not in ('mysql','information_schema','performance_schema','sys') "
        "group by 1 order by 1;"
    )
    tables = run("docker", "exec", container, "mariadb", "-uroot", f"-p{password}", "-N", "-B", "-e", sql, timeout=120)
    users = run(
        "docker",
        "exec",
        container,
        "mariadb",
        "-uroot",
        f"-p{password}",
        "-N",
        "-B",
        "-e",
        "select concat(user,'@',host) from mysql.user order by 1;",
        timeout=120,
    )
    version = run(
        "docker",
        "exec",
        container,
        "mariadb",
        "-uroot",
        f"-p{password}",
        "-N",
        "-B",
        "-e",
        "select version();",
        timeout=60,
    )
    return {
        "engine_version": version,
        "schema_table_counts": dict(
            line.split("\t", 1) for line in tables.splitlines() if "\t" in line and not line.startswith("<")
        ),
        "grant_names": [u for u in users.splitlines() if u and not u.startswith("<")],
    }


def flatten(data, prefix: str = "") -> dict:
    out = {}
    if isinstance(data, dict):
        for key, value in data.items():
            out.update(flatten(value, f"{prefix}.{key}" if prefix else str(key)))
    elif isinstance(data, list):
        out[prefix] = json.dumps(data)
    else:
        out[prefix] = data
    return out


# Values that differ between two honest captures of the same healthy host.
VOLATILE = re.compile(
    r"\.disk$|host\.disk|image_id|\.state$|\.health$|last_migration_date|deployed_at|last_at|^fm\.version_on_path$"
)


def diff(before_path: str, after_path: str, show_volatile: bool) -> int:
    before = flatten(json.loads(Path(before_path).read_text()))
    after = flatten(json.loads(Path(after_path).read_text()))

    changed, gone, added = [], [], []
    for key in sorted(set(before) | set(after)):
        if not show_volatile and VOLATILE.search(key):
            continue
        if key not in after:
            gone.append((key, before[key]))
        elif key not in before:
            added.append((key, after[key]))
        elif before[key] != after[key]:
            changed.append((key, before[key], after[key]))

    for key, old, new in changed:
        print(f"CHANGED {key}\n    before: {old}\n    after:  {new}")
    for key, old in gone:
        print(f"GONE    {key} (was {old})")
    for key, new in added:
        print(f"NEW     {key} = {new}")

    print(f"\n{len(changed)} changed, {len(gone)} gone, {len(added)} new")
    return 1 if (changed or gone) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--diff", nargs=2, metavar=("BEFORE", "AFTER"), help="Compare two captures.")
    parser.add_argument("--volatile", action="store_true", help="With --diff: keep the fields that always move.")
    parser.add_argument("--no-http", action="store_true", help="Skip the HTTP probes (faster, proves less).")
    parser.add_argument(
        "--no-db",
        action="store_true",
        help="Skip the database census. It reads the engine as root through the running container.",
    )
    args = parser.parse_args(argv)

    if args.diff:
        return diff(args.diff[0], args.diff[1], args.volatile)

    json.dump(
        capture(probe_http=not args.no_http, probe_db=not args.no_db),
        sys.stdout,
        indent=2,
        sort_keys=True,
        default=str,
    )
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
