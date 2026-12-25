# Deployment

One container and somewhere to write. [% if on_shell %]The setup wizard writes the configuration,
the[% else %]Every setting has a default, the[% endif %]
 database is a file unless you want Postgres, and there is no Redis, no queue
and no secrets service.

| | |
| --- | --- |
| [Docker Compose](#docker-compose) | One machine |
| [Unraid, CasaOS, TrueNAS, Synology and others](nas.md) | A NAS or a home server |
| [Kubernetes](#kubernetes) and [Helm](#helm) | A cluster |

## Docker Compose

```sh
cd deploy/compose
docker compose up -d
```

The files are in [`deploy/compose/`]([[ repo ]]/tree/main/deploy/compose). Open
<http://localhost:[[ port ]]> and the [[ "[setup wizard](../getting-started/setup.md)" if on_shell else "setup wizard" ]] takes
it from there.

```sh
docker compose logs -f app
docker compose pull && docker compose up -d            # upgrade, after a backup
[% if on_shell %]
docker compose exec app python -m app.recover --list   # locked out
[% endif %]
```

Without Compose:

```sh
docker run -d --name [[ key ]] -p [[ port ]]:8000 --restart unless-stopped \
[% if on_shell %]
  -v [[ key ]]-config:/config \
[% endif %]
  -v [[ key ]]-data:/data \
  -e TZ=Australia/Melbourne \
  [[ image ]]:latest
```

## [[ "Four" if cookie_secure else "Three" ]] things everyone gets wrong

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
look like plain HTTP, so [[ "the login page warns about it" if cookie_secure else "the session cookie isn't kept to HTTPS" ]] and passkeys are not
offered. Set it to your proxy's address and nothing wider: a caller whose
address is believed can choose the address recorded against their sign-ins.

[% if cookie_secure %]
**Set `auth.cookie_secure: true` once TLS is in front.** Until then the session
cookie travels in clear.

[% endif %]
```yaml
auth:
[% if cookie_secure %]
  cookie_secure: true
[% endif %]
  trusted_proxies:
    - 172.18.0.5      # your proxy
```

## Storage permissions

The image runs as **uid 1000**, and `/data`[[ " and `/config`" if on_shell else "" ]] must be writable by it.

- **Compose**: a **named** volume inherits the image's ownership and just works.
  A **bind** mount does not: run `chown -R 1000:1000` on the folders first.
- **Kubernetes**: `fsGroup: 1000` on the pod, which the manifest and the chart both set.

## Kubernetes

One file, no Helm: [`deploy/kubernetes/[[ key ]].yaml`]([[ repo ]]/blob/main/deploy/kubernetes/[[ key ]].yaml).

```sh
kubectl create namespace [[ key ]]
# change what is marked CHANGE ME first
kubectl apply -f deploy/kubernetes/[[ key ]].yaml
kubectl -n [[ key ]] rollout status deploy/[[ key ]]
```

Upgrading is changing the release in it, after [a backup](#backing-up-and-restoring).
Delete the Ingress if you reach the Service another way.

**It is one replica, and `strategy: Recreate` is not a preference.** SQLite takes one
writer, so two pods on one file is corruption. And the volume is ReadWriteOnce, so a
rolling update waits for it until it times out.

The configuration is a ConfigMap, which the app can't write to: **Admin → Settings** shows
what is set, and you change it in the file.

## Helm

```sh
helm install [[ key ]] [[ charts ]]/[[ key ]] \
  --namespace [[ key ]] --create-namespace \
  --set timezone=Australia/Melbourne
```

Each release publishes the chart with the app's own version, and the chart runs that
release. The [values]([[ repo ]]/blob/main/deploy/helm/[[ key ]]/values.yaml) say what each one is for. Behind an ingress, these go
together, and the chart refuses to install one without the other:

```yaml
ingress:
  enabled: true
  className: nginx
  host: [[ key ]].example.com
  tls:
    - secretName: [[ key ]]-tls
      hosts: [[ "[" ]][[ key ]].example.com[[ "]" ]]
auth:
[% if cookie_secure %]
  cookieSecure: true
[% endif %]
  trustedProxies: ["10.42.0.0/16"]   # your ingress controller's pod CIDR
```

Any other setting goes under `extraConfig`, which is merged into `config.yaml`:

```yaml
extraConfig:
  metrics:
    enabled: true
```

`helm uninstall` leaves the data volume behind on purpose.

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

With the chart, the password is a Secret you make:

```sh
kubectl -n [[ key ]] create secret generic [[ key ]]-db --from-literal=password='...'
```

```yaml
database:
  type: postgres
  postgres:
    host: postgres.databases.svc
    existingSecret: [[ key ]]-db
```

[% if siblings %]
## Beside the other apps

Each app is its own container with its own volumes, and they
[[ "[read from each other](../guides/linked-apps.md)" if on_shell else "read from each other" ]] over their APIs. In one Compose
file they reach each other by service name:

```yaml
services:
  [[ key ]]:
    image: [[ image ]]:latest
    ports: ["[[ port ]]:8000"]
    volumes: [[ "[" ]][% if on_shell %]"[[ key ]]-config:/config", [% endif %]"[[ key ]]-data:/data"[[ "]" ]]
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
[% if on_shell %]
  [[ key ]]-config:
[% endif %]
  [[ key ]]-data:
  [[ siblings[0].key ]]-config:
  [[ siblings[0].key ]]-data:
```

[% endif %]
## Backing up and restoring

Two things, on every platform, and nothing else:

| What | Where |
| --- | --- |
| The database | `[[ database ]]` on SQLite, or the Postgres database you named |
| The configuration | `/config/config.yaml`, which [[ "the setup wizard wrote" if on_shell else "you wrote, if you did" ]]. On Kubernetes, your manifest or your Helm values |

### SQLite

Copy the database with SQLite's backup API, which gives a consistent copy while
the app runs. The image has no `sqlite3` command, so Python does it:

```sh
docker compose exec app python -c "import sqlite3; sqlite3.connect('[[ database ]]').backup(sqlite3.connect('/data/backup.db'))"
docker compose cp app:/data/backup.db ./[[ key ]]-backup.db
[% if on_shell %]
docker compose cp app:/config/config.yaml ./[[ key ]]-config.yaml
[% endif %]
```

On Kubernetes it is the same through `kubectl exec` and `kubectl cp`.

Don't copy `[[ file ]]` itself while the app runs: its newest changes can still be
in `[[ file ]]-wal` beside it. A snapshot of the whole volume is fine, because it
takes both at the same moment.

To restore, stop the app, then:

1. Put the copy back as `[[ database ]]`.
2. Delete any `[[ file ]]-wal` and `[[ file ]]-shm` beside it. They belong to the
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
Traefik or nginx in front, then set [[ "`cookie_secure` and " if cookie_secure else "" ]]`trusted_proxies` as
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

It publishes the app's own health, such as [% if siblings %]when linked figures were last fetched and
[% endif %]whether the database answers, and deliberately none of your
figures. It is unauthenticated, because a scraper has nothing to log in with,
which is exactly why it is opt-in.

Rules for Prometheus and for its Operator are in
[`deploy/monitoring/`]([[ repo ]]/tree/main/deploy/monitoring). The one to have whatever you use:
**a request with no session must be refused**, so a healthy probe of `/` answers
`[[ refusal ]]`, and a `200` means the login gate has broken open.
