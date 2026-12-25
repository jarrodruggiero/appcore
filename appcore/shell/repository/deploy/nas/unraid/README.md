# Unraid

`[[ key ]].xml` is a Community Applications template. Its maintainer profile,
`ca_profile.xml`, is at the top of the repository, where Community Applications looks.

## Installing it by hand

Copy the file to the server, and it appears under **Docker → Add Container → Template →
User templates**:

```sh
cp [[ key ]].xml /boot/config/plugins/dockerMan/templates-user/my-[[ key ]].xml
```

Set the timezone, start it, and open the WebUI. The setup wizard [[ "asks where to keep the\ndata, makes your account and writes the configuration" if on_shell else "makes your account" ]].

**To run what is on main** rather than the last release, put `:dev` after the image's
name in **Repository**. Back up first: a newer version changes the database, and an
older one can't open it afterwards.

While the image is private, Docker has to sign in to pull it. Do it once, from a
terminal on the server, with a GitHub token that can read packages:

```sh
docker login ghcr.io -u your-github-name
```

## Why it runs as 99:100

The image runs as uid 1000, and Unraid's appdata share belongs to `nobody:users`
(99:100), so the app couldn't make its database there. `ExtraParams` runs it as the
share's owner instead of asking everybody to `chown` a folder. Nothing outside `/data`
is written.

## Backing up

`/mnt/user/appdata/[[ key ]]` is all of it: the database[[ " and `config.yaml`" if on_shell else ", and `config.yaml` if you wrote one" ]]. Stop
the container while it is copied, or see
[backing up and restoring](../../../docs/deploy/index.md#backing-up-and-restoring).
