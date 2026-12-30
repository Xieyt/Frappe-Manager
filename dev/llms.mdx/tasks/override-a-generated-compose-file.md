# Overriding a generated compose file (/tasks/override-a-generated-compose-file)

fmx regenerates three compose files per bench, and reads an **override** file beside each one, named by adding `.override` before the extension:

| fmx generates | your override |
| --- | --- |
| `docker-compose.yml` | `docker-compose.override.yml` |
| `docker-compose.workers.yml` | `docker-compose.workers.override.yml` |
| `docker-compose.admin-tools.yml` | `docker-compose.admin-tools.override.yml` |

fmx never writes, reads for its own purposes, or removes this file: it is yours, and it survives every `fmx start`/`update`/`restart` that regenerates the file beside it. Docker deep-merges it over the base **after** fmx's own file, so a key you set there adds to or replaces that one setting on a service fmx already defines; everything else on that service (image, command, volumes) is untouched, and a service you do not name is untouched entirely.

## Example: pinning a worker to a GPU [#pin-a-worker-to-a-gpu]

```yaml
services:
  transcoder-worker: &gpu
    deploy:
      resources:
        reservations:
          devices: [{driver: nvidia, count: all, capabilities: [gpu]}]
    environment:
      NVIDIA_VISIBLE_DEVICES: all
      NVIDIA_DRIVER_CAPABILITIES: all
  transcoder_long-worker: *gpu
  media_hash-worker: *gpu
```

Saved as `docker-compose.workers.override.yml` beside a bench's own `docker-compose.workers.yml`, this reserves a GPU for three worker queues and leaves their image, command, and volumes exactly as fmx rendered them. An anchor (`&gpu`/`*gpu`) applies the whole block to every service that references it, so one change here updates all three.

## What happens if you name a service fmx does not generate [#naming-a-service-fmx-does-not-generate]

Every queue, service, and container name in the override has to match one fmx actually generates. One that does not makes **every** command against that compose file fail (`up`, `restart`, `logs`, all of them) with Docker's own error:

```
service transcoder-worker has neither an image nor a build context specified: invalid compose project
```

fmx catches this before it reaches Docker for the workers compose file specifically: naming a queue the config does not declare refuses with the override file's name, the stale name, and the queue names fmx does generate, instead of Docker's error above. `fmx info` for a bench also names any override file in effect and the services it mentions, so you can see one is active without opening it; it never shows those services' contents, since those are yours to keep private.

## Before you start [#before-you-start]

- An empty override (`services: {}`, or the file not existing) is a harmless no-op.
- Measured against Docker 29.10.1 / Compose v5.3.1: `deploy` and `environment` merge onto the generated service's existing settings; a service the override does not mention is untouched; reusing a YAML anchor across several services applies the same block to each.
- Removing a worker queue, or renaming one in `common_site_config.json`, leaves a now-stale entry in your override; nothing clears it for you, so update it alongside the change.

---

See [`fmx info`](/lookup/commands/info) for where an override in effect is reported.