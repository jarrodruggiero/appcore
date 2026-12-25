# Docker Compose

```sh
docker compose up -d
```

Open <http://localhost:[[ port ]]>, and the setup wizard takes it from there.

| Volume | Holds |
| --- | --- |
| `[[ key ]]-data` | The database. **Back this up** |
[% if on_shell %]
| `[[ key ]]-config` | `config.yaml`, which the wizard writes |
[% endif %]

Docker makes [[ "both" if on_shell else "it" ]] with the right owner. For a folder on the host instead, run
`chown -R 1000:1000` on it first: the app runs as uid 1000.

[% if on_shell %]
The `config.yaml` here is there to read: every setting there is, with its default. Most
can be changed from **Admin → Settings**.
[% else %]
The `config.yaml` here has every setting there is, with its default. To change one, edit
it and take the `#` off its line in `docker-compose.yml`.
[% endif %]

Before anybody else can reach it, see
[the deployment guide](../../docs/deploy/index.md#[[ "four-things-everyone-gets-wrong" if cookie_secure else "three-things-everyone-gets-wrong" ]]),
which has backing up and upgrading as well.
