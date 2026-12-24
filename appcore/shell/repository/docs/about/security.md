# Security model

## What the app protects

- **Passwords** are hashed with argon2id and never stored or logged in any
  other form.
- **Sessions** are server-side. The cookie holds a 256-bit random token; the
  database stores only its SHA-256. It is `HttpOnly`, `SameSite=Lax`, and
  `Secure` when you enable `auth.cookie_secure`.
- **Session lifetime** is bounded three ways: an idle window (default one
  hour), an absolute cap from creation (default seven days) that activity
  cannot extend, and the stored expiry. A page left open warns you and then
  signs you out.
- **CSRF**: every request that changes something must echo a session-bound token.
- **Login lockout** counts failures per account, from every address together, so
  spreading guesses across many machines gains nothing. It covers the two-factor
  code step as well as the password. The trade-off: anyone who knows your email
  address can keep the password sign-in locked by failing on purpose. Passkeys
  and single sign-on still work while it lasts.
- **Two-factor authentication** (TOTP) with single-use
  [recovery codes](../guides/recovery-codes.md). A correct password alone reaches
  no page at all.
- **Between [[ words.tenants ]]**, every query for personal data is filtered
  automatically, writes included. A query that does not know whose data it wants
  raises rather than returning everything.
- **API keys** belong to the person who made them, are stored as hashes, reach
  only the [[ words.tenants ]] chosen for them, and are read-only unless granted write.
  A key never does more than its creator can do now: deactivate them and their
  keys stop; remove them from a [[ words.tenant ]] and their keys stop reaching it.

## What it does not protect against, and why

This is the part worth reading.

### Anyone who can reach the database can read everything

Every figure, the hashes of session tokens, TOTP secrets[% if siblings %], the keys to
[[ siblings | map(attribute="name") | join(" and ") ]][% endif %]. A copy of the volume, a backup or a shell in the container
all bypass every control above.

This is not a bug to be fixed later. Real separation would need encryption keyed
on your password, which would lock out the nightly run, the links between apps
and the backups, since none of those have your password. The trade was made
deliberately.

**The boundary is "can reach the machine or its storage", not "has an
account".** Secure the machine accordingly.

### People you share a [[ words.tenant ]] with are trusted

Roles stop accidents, not adversaries. An instance is for one household, or
people who trust each other. It is not multi-tenant hosting.

### Plain HTTP is plain

Over HTTP on a LAN, session cookies and page contents are readable by anyone on
that network. If that matters, put TLS in front of it and set
`auth.cookie_secure: true` and `auth.trusted_proxies`.

Passkeys and security keys *require* HTTPS: a browser rule, not ours. They are
offered once `auth.webauthn` names your domain.

A passkey signs you in **on its own**, with no password and no authenticator
code. Unlocking one takes a fingerprint, face or PIN, so the sign-in already
proves both that you hold the device and that it is you. The app enforces that:
an authenticator that reports only "someone was present" is refused.

### An administrator can reset anyone

They can reset passwords and clear another person's two-factor. Anyone with
shell access can do the same with [`python -m app.recover`](../reference/cli.md).
That is the intended recovery path for a self-hosted app; it also means the
administrator is trusted.

## Reporting a vulnerability

Please report privately rather than opening a public issue. The
[security policy]([[ repo ]]/security/policy) says how, what happens next, and
which versions get fixes.

## Hardening checklist

- [ ] TLS in front, `auth.cookie_secure: true`, `auth.trusted_proxies` set to
      your proxy
- [ ] Two-factor enabled on every account
- [ ] Recovery codes stored somewhere that is not the phone with the
      authenticator on it
- [ ] The database backed up, and the backup protected as carefully as the
      database
- [ ] Not exposed to the internet unless you meant to
