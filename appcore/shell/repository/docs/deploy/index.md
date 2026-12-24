# Deployment

One container and somewhere to write. The setup wizard writes the configuration,
the database is a file unless you want Postgres, and there is no Redis, no queue
and no secrets service.

## Docker Compose

```sh
cd deploy/compose
docker compose up -d
```

The files are in [`deploy/compose/`]([[ repo ]]/tree/main/deploy/compose). Open
<http://localhost:[[ port ]]> and the [setup wizard](../getting-started/setup.md) takes
it from there.

```sh
docker compose logs -f app
docker compose pull && docker compose up -d            # upgrade, after a backup
docker compose exec app python -m app.recover --list   # locked out
```

Without Compose:

```sh
docker run -d --name [[ key ]] -p [[ port ]]:8000 --restart unless-stopped \
  -v [[ key ]]-config:/config \
  -v [[ key ]]-data:/data \
  -e TZ=Australia/Melbourne \
  [[ image ]]:latest
```

## Four things everyone gets wrong

Each one causes a failure that looks like something else.

**Finish setup before anyone else can reach it.** Until the first account
exists, whoever opens the app first runs the setup wizard and becomes its
administrator.

**Set the timezone.** Containers run UTC, and every date decision is made in the
configured zone. Left unset, the app is a day behind for most of an Australian
morning.

**Set `auth.trusted_proxies` behind a reverse proxy.** It is how the app learns
what a proxy hides: whether the visitor's connection was encrypted, and which
address it came from. Without it, a proxy that terminates TLS makes every request
look like plain HTTP, so the login page warns about it and passkeys are not
offered. Set it to your proxy's address and nothing wider: a caller whose
address is believed can choose the address recorded against their sign-ins.

**Set `auth.cookie_secure: true` once TLS is in front.** Until then the session
cookie travels in clear.

```yaml
auth:
  cookie_secure: true
  trusted_proxies:
    - 172.18.0.5      # your proxy
```

## Storage permissions

The image runs as **uid 1000**, and `/data` and `/config` must be writable by it.

- **Compose**: a **named** volume inherits the image's ownership and just works.
  A **bind** mount does not: run `chown -R 1000:1000` on the folders first.
- **Kubernetes**: set `fsGroup: 1000` on the pod.

## Kubernetes

There is no chart or manifest here yet. What one needs:

- **One replica, with `strategy: Recreate`.** What the app fetches and the forms
  it has already answered live in its one process, and SQLite takes one writer:
  two pods on one file is corruption, not contention.
- A PersistentVolume at `/data`, and `fsGroup: 1000`.
- `config.yaml` at `/config/config.yaml`, from a ConfigMap; or leave `/config`
  on a volume and let the wizard write it.
- `/healthz` for liveness, which needs no database, and `/readyz` for readiness,
  which checks it.

## Postgres

Choose it when you already run one and would rather keep everything in it.
Otherwise SQLite is simpler and enough. It is still one replica.

```yaml
database:
  type: postgres
  host: postgres.example.com
  name: [[ key ]]
  user: [[ key ]]
```

The password comes from `APP_DATABASE__PASSWORD`, never from the file. The
database and its user need to exist first; the app makes its own tables.

[% if siblings %]
## Beside the other apps

Each app is its own container with its own volumes, and they
[read from each other](../guides/linked-apps.md) over their APIs. In one Compose
file they reach each other by service name:

```yaml
services:
  [[ key ]]:
    image: [[ image ]]:latest
    ports: ["[[ port ]]:8000"]
    volumes: ["[[ key ]]-config:/config", "[[ key ]]-data:/data"]
    environment:
      TZ: Australia/Melbourne
      APP_LINKS__[[ siblings[0].key | upper ]]: http://[[ siblings[0].key ]]:8000
  [[ siblings[0].key ]]:
    image: ghcr.io/jarrodruggiero/[[ siblings[0].key ]]:latest
    ports: ["8000:8000"]
    volumes: ["[[ siblings[0].key ]]-config:/config", "[[ siblings[0].key ]]-data:/data"]
    environment:
      TZ: Australia/Melbourne
volumes:
  [[ key ]]-config:
  [[ key ]]-data:
  [[ siblings[0].key ]]-config:
  [[ siblings[0].key ]]-data:
```

[% endif %]
## Backing up and restoring

Two things, on every platform, and nothing else:

| What | Where |
| --- | --- |
| The database | `/data/[[ key ]].db` on SQLite, or the Postgres database you named |
| The configuration | `/config/config.yaml`, which the setup wizard wrote |

### SQLite

Copy the database with SQLite's backup API, which gives a consistent copy while
the app runs. The image has no `sqlite3` command, so Python does it:

```sh
docker compose exec app python -c "import sqlite3; sqlite3.connect('/data/[[ key ]].db').backup(sqlite3.connect('/data/backup.db'))"
docker compose cp app:/data/backup.db ./[[ key ]]-backup.db
docker compose cp app:/config/config.yaml ./[[ key ]]-config.yaml
```

Don't copy `[[ key ]].db` itself while the app runs: its newest changes can still be
in `[[ key ]].db-wal` beside it. A snapshot of the whole volume is fine, because it
takes both at the same moment.

To restore, stop the app, then:

1. Put the copy back as `/data/[[ key ]].db`.
2. Delete any `[[ key ]].db-wal` and `[[ key ]].db-shm` beside it. They belong to the
   database you replaced, and SQLite would apply them to the one you restored.
3. Put the configuration back, and start the app.

### Postgres

```sh
pg_dump --format=custom --file=[[ key ]].dump [[ key ]]
```

Restore into an empty database with the app stopped
(`pg_restore --no-owner --dbname=[[ key ]] [[ key ]].dump`), then start it.

Test a restore. An untested backup is a hope.

## Upgrading

The app migrates its own database at startup. **Back up first**: migrations roll
forward, and going back to an older version after one has run is not supported.

**The configuration and the version are a matched pair.** The app refuses
settings it does not know, so a configuration written for a newer version is
refused by an older one. Move them together.

## Reverse proxies

Nothing here terminates TLS, and the app will not pretend otherwise. Put Caddy,
Traefik or nginx in front, then set `cookie_secure` and `trusted_proxies` as
above.

If you terminate TLS at a tunnel service, note that it sees your traffic in
clear at its edge. That is fine for many people, and worth knowing for an app
that shows everything you put in it.

Passkeys and security keys additionally **require** HTTPS: a browser rule, not
ours. Internal-only HTTPS is fine: a real domain resolved internally with DNS-01
certificates satisfies it with no inbound exposure.

## Monitoring

The app never alerts you about anything: it sends no mail and talks to no push
service. It has a `/metrics` endpoint, **off by default**:

```yaml
metrics:
  enabled: true
```

It publishes the app's own health, such as sessions[% if siblings %], when linked figures were last
fetched[% endif %] and whether the database answers, and deliberately none of your
figures. It is unauthenticated, because a scraper has nothing to log in with,
which is exactly why it is opt-in.

**An unauthenticated request to this app must be refused**, so a healthy probe
of `/` answers `401`, and a `200` means the login gate has broken open.
