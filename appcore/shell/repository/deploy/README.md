# Deploying [[ app ]]

| | For | Database |
| --- | --- | --- |
| [`compose/`](compose/) | One machine, a home server | SQLite |
| [`nas/`](nas/) | Unraid · CasaOS · TrueNAS · HexOS · Synology · QNAP · Proxmox | SQLite |
| [`kubernetes/`](kubernetes/) | A cluster, without Helm | SQLite |
| [`helm/[[ key ]]/`](helm/[[ key ]]/) | A cluster, with Helm | SQLite, or your Postgres |
| [`monitoring/`](monitoring/) | Alert rules, if you run Prometheus | |

**All of them run the same image.** What differs is only how each one takes a
container definition, and most take the Compose file as it is.

[The deployment guide](../docs/deploy/index.md) has what every one of them needs to
know: [the timezone and a reverse proxy](../docs/deploy/index.md#[[ "four-things-everyone-gets-wrong" if cookie_secure else "three-things-everyone-gets-wrong" ]]),
[who has to own the volume](../docs/deploy/index.md#storage-permissions),
[backing up and restoring](../docs/deploy/index.md#backing-up-and-restoring), and
[upgrading](../docs/deploy/index.md#upgrading).
