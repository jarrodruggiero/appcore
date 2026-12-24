# Single sign-on

[[ app ]] can hand sign-in to an identity provider you already run: Authentik,
Authelia, Keycloak, Pocket ID. It acts as an OIDC **relying party**.

It is off by default and inert when off: no request is made to anybody until
somebody presses the button.

**Local passwords keep working.** That is deliberate: an identity provider that
is down should be an inconvenience, not a lock-out from your own records.

## Setting it up

Register [[ app ]] as a confidential client in your provider, then fill in
Admin → Settings, or `config.yaml`:

```yaml
auth:
  oidc:
    enabled: true
    issuer: https://auth.example.com/application/o/[[ key ]]/
    client_id: [[ key ]]
    client_auth: basic
    client_secret: from-your-provider
    redirect_uri: https://[[ key ]].example.com/login/oidc/callback
    button_label: Sign in with Authentik
    provisioning: 'off'
```

`redirect_uri` must match what your provider has registered, **exactly**: a
trailing slash counts. It is declared here rather than taken from the request,
because a value read from a header is one the caller chose.

The client secret is the one setting not editable on the settings page: a field
that renders its own value puts a live credential on screen.

## Public clients

If your provider issued a **public** client, one with no secret, say so:

```yaml
auth:
  oidc:
    client_auth: none
```

Then `client_secret` is not needed, and is ignored if it is still there. Nothing
else changes: [[ app ]] always sends PKCE, so the proof that the code is being
redeemed by whoever asked for it is the same either way.

**It has to be said, not guessed.** A secret lost from the environment would
otherwise downgrade sign-in to an unauthenticated token request without anybody
being told. `client_auth: basic` with no secret refuses to offer sign-in and
says which setting is missing.

## Who may sign in

`provisioning` is the whole policy:

| | Who gets in |
| --- | --- |
| `off` | Only accounts already linked to the provider |
| `invite` | Those, plus anyone holding a live [invitation](invitations.md) |
| `open` | Anyone your provider authenticates |

`open` is right for a household directory. It is worth saying out loud that it
means everyone in that directory can create an account here.

## Linking an account you already have

From your profile, under **How you sign in → Single sign-on → Link**. You will
be sent to your provider and brought back.

Accounts are matched on the provider's `sub` claim, **never on the email
address**. An address is something a directory can often be told, so matching
on it would be a way to sign in as somebody else. That is why linking an
existing account is something you do while signed in, rather than something
that happens by itself.

**A provider sign-in does not ask for [[ app ]]'s two-factor code.** The
provider's own sign-in stands in for it, the same way a passkey does, so use a
provider that enforces multi-factor authentication. Signing in with a password
still asks for the code.

## Signing out

Signing out of [[ app ]] also ends your session at the provider, when you signed
in through it. A password sign-in signs out locally only.

**The directory is not the source of truth for access here.** Removing somebody
from your provider stops them signing in; it does not remove their account. To
end their access now, disable them under Admin → Accounts: that destroys every
session they hold immediately.

## Back-channel logout

Some providers can tell [[ app ]] when they end a session, so that signing out
there, or having a session ended by an administrator, signs you out here too,
without waiting for the idle window. Give your provider this address:

```text
https://your-[[ key ]]-address/oidc/backchannel-logout
```

Nothing else is needed. There is no secret to configure: the provider signs the
notification, and that signature is what proves it came from your provider.

It ends sessions. It does not disable accounts: somebody who has a password here
as well can sign straight back in with it. To stop somebody's access, disable
them under Admin → Accounts.

| Provider | |
| --- | --- |
| **Authentik** | Yes: a user logging out, an administrator deleting a session, a user being deactivated, and a session expiring or being revoked |
| **Keycloak** | Yes, including on an administrator-triggered logout |
| **Authelia** | No |
| **Pocket ID** | No back-channel support found. It publishes `end_session_endpoint`, so signing out of [[ app ]] ends the provider session |

Configuring the address on a provider that does not support it does nothing at
all: it is not an error, and nothing will ever arrive.

## Getting back in if the provider goes away

An account created by a provider has no password. It does have
[recovery codes](recovery-codes.md): a banner asks you to save a set on first
sign-in, and one of those sets a new password at `/login/recover`.

An administrator can also set one, under Admin → Accounts.

Unlinking your last provider is refused while you have no password, because an
account with no way in is not something a settings page should be able to create
quietly.
