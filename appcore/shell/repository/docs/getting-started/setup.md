[% set said = {
  "welcome": "what it detected: which database, whether it can write a configuration file, and whether stopping would result in starting again.",
  "database": "only if nothing configured one. SQLite (a file) or Postgres, with a **Test connection** button that really connects. Nothing is written until it works.",
  "account": "the first account, and the administrator. There is no default password to change and no seeded user.",
  "recovery": "how you get back in if you lose your password or your second factor. Save them before going on: they are not shown again.",
  "2fa": "a QR to scan, if you ticked it on the account step. It can also be turned on later from your profile, along with passkeys, which need HTTPS.",
  "tenant": "its name, and your timezone (it can read that from your browser).",
  "features": "the parts you can leave out: " ~ features | map(attribute="name") | join(", ") ~ ". Switching one off later hides it and deletes nothing.",
  "environment": "the address people use, your reverse proxy" ~ (", and where " ~ siblings | map(attribute="name") | join(" and ") ~ (" are" if siblings | length > 1 else " is") if siblings else "") ~ ". All optional.",
  "finish": "it shows you the configuration before writing it, and says which settings need a restart.",
} %]
# Setting it up

This assumes [[ app ]] is running: see [Deployment](../deploy/index.md) if it is
not.

The first visit goes to `/setup`, and there is nothing to prepare before it:
with no configuration the app asks, then writes one. **Whoever gets there first
becomes the administrator**, so run it before anyone else can reach the app.

The wizard skips the steps your deployment has already answered:

[% for key, label in steps %]
[[ loop.index ]]. **[[ label ]]** — [[ said[key] ]]
[% endfor %]

If someone else has already run it, the wizard is closed and you need them to
[invite you](../guides/invitations.md).

## Afterwards

**Turn on two-factor.** From the menu under your name: **Settings → Two-factor
authentication → Set up**. Scan the QR with any authenticator app and type the
code it shows. This app shows everything you put in it, and it is worth the
ninety seconds.

**Sessions end.** After an hour of inactivity you get a warning with a
countdown, and after seven days you sign in again regardless. Both are
[settings](../reference/configuration.md).
