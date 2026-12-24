# Command line

Two commands, run from inside the container or the app's folder. In Docker:
`docker compose exec app python -m app.recover --list`. In Kubernetes:
`kubectl exec deploy/[[ key ]] -- python -m app.recover --list`.

## `python -m app.recover` — get back into a locked account

The escape hatch for the case with no in-app answer: the **only** administrator
loses their password or their authenticator. Nobody else needs this: an
administrator can reset a password and clear two-factor from Admin → Accounts.

```sh
python -m app.recover --list
python -m app.recover --email you@example.com --password 'a new password'
python -m app.recover --email you@example.com --clear-2fa
python -m app.recover --email you@example.com --make-admin
python -m app.recover --email you@example.com --activate
```

Flags combine: `--password … --make-admin --activate` in one run is fine.

- The password is hashed exactly as the app hashes it, works immediately, and is
  replaced by the person at their next sign-in. **Do not set passwords by editing
  the database directly**: you would be writing plaintext into a column that
  expects a hash, and nobody could sign in with it.
- `--password` also clears two-factor, because somebody locked out has usually
  lost both. Add `--keep-2fa` when you know they still have theirs.
- **Every run signs that account out everywhere** and logs a warning.
- It needs shell access to the machine holding the database. That is not an
  extra privilege: anyone with that access can already read everything (see
  [the security model](../about/security.md)).

## `alembic upgrade head` — migrate by hand

Not normally needed: the app migrates itself at startup. Useful to migrate
before starting, or to see where a database is:

```sh
alembic -c alembic.ini current
alembic -c alembic.ini history
alembic -c alembic.ini upgrade head
```

Migrations only ever roll forward. Going back to an older version after one has
run is not supported: [take a backup](../deploy/index.md#backing-up-and-restoring)
before upgrading.
