# NAS and home servers

They all run the same image. What differs is only how you hand the container over, and
most take [the Compose file](index.md#docker-compose) as it is.

Nothing to prepare on any of them: start the container, open the web page, and the
[[ "[setup wizard](../getting-started/setup.md)" if on_shell else "setup wizard" ]] does the rest.

| Platform | How |
| --- | --- |
| [Unraid](#unraid) | A Community Applications template |
| [CasaOS and ZimaOS](#casaos-and-zimaos) | An app store manifest |
| [TrueNAS SCALE](#truenas-scale) 24.10 or later, and [HexOS](#hexos) | Paste the Compose file |
| [Synology DSM](#synology-dsm) 7.2 or later | Paste the Compose file |
| [QNAP](#qnap) | Paste the Compose file |
| [Proxmox VE](#proxmox-ve) 9.1 or later | It pulls the image itself |

**What catches everyone is who owns the folder.** The app runs as uid 1000, and has to be
able to write to `/data`[% if on_shell %] and `/config`[% endif %]. A volume the platform manages just works. A
folder of your own belongs to whoever owns it, and the container starts and stops again,
because it can't make its database. Run `chown -R 1000:1000` on it once, first.

## Unraid

Copy [`[[ key ]].xml`]([[ repo ]]/blob/main/deploy/nas/unraid/[[ key ]].xml) to
`/boot/config/plugins/dockerMan/templates-user/my-[[ key ]].xml`, then **Docker → Add
Container** and pick it under *User templates*. Set the timezone and start it.

It keeps everything in `/mnt/user/appdata/[[ key ]]` and runs as that share's owner, so
there is nothing to `chown`.

## CasaOS and ZimaOS

**App Store → ⋮ → Install a customized app**, and paste
[the manifest]([[ repo ]]/blob/main/deploy/nas/casaos/docker-compose.yml).

## TrueNAS SCALE

**Apps → Discover Apps → ⋮ → Install via YAML**, name it `[[ key ]]`, and paste the Compose
file with your timezone in it.

It uses named volumes, which TrueNAS looks after. To keep the data in a dataset instead,
where ZFS can snapshot it:

```yaml
    volumes:
[% if on_shell %]
      - /mnt/tank/apps/[[ key ]]/config:/config
[% endif %]
      - /mnt/tank/apps/[[ key ]]/data:/data
```

Then `chown -R 1000:1000 /mnt/tank/apps/[[ key ]]` once, from a shell.

## HexOS

HexOS is TrueNAS SCALE underneath. Open the TrueNAS page and follow the section above.

## Synology DSM

1. Install **Container Manager** from Package Center.
2. Make a folder such as `/volume1/docker/[[ key ]]`, with `data`[% if on_shell %] and `config`[% endif %] in it.
3. **Project → Create**, name it `[[ key ]]`, choose that folder and *Create
   docker-compose.yml*, and paste the Compose file with its volumes pointing there.
4. Over SSH, `sudo chown -R 1000:1000 /volume1/docker/[[ key ]]`.

## QNAP

**Container Station → Applications → Create**, and paste the Compose file. Keep the named
volumes, or point them at `/share/Container/[[ key ]]` and `chown` it first.

## Proxmox VE

From 9.1 Proxmox runs a container image as an LXC container:

1. Your storage → **Pull from OCI Registry** → `[[ image ]]:latest`.
2. **Create CT** from it, with a mount point for `/data`[% if on_shell %] and one for `/config`[% endif %].
3. Set `TZ` under **Options → Environment**.

It is a preview there: upgrading means making the container again.[% if on_shell %] `pct enter` gives you a
shell without the image's own path, so the recovery tool is
`cd /srv/[[ key ]] && .venv/bin/python -m app.recover`.[% endif %]


Before 9.1, run Docker in a Debian VM, or in an LXC container with nesting on, and use
[Compose](index.md#docker-compose).
