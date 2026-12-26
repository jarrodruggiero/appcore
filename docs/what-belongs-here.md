# What belongs in appcore, and what belongs in an application

The line is not about size, and it is not about how many applications happen to
want something today. It is this:

> **appcore may not know what the application is for.**

If a module here would have to learn about portfolios, budgets, households or
trades to do its job, it is in the wrong repository — however much duplication
that leaves behind.

## The test to apply

Ask: *could a second application, doing something completely different, use
this unchanged?*

- **Yes** → it belongs here.
- **Only if I add a hook for its models** → it belongs in the application.
- **Only if I rename its settings** → it belongs in the application.

The third case is the one that catches people. A function that works fine
except that its error message says `auth.oidc.client_secret` is not reusable —
it is specific to one application and merely *looks* general.

## Worked example: OIDC

This is the split done properly, and it is worth copying.

| appcore | The application |
| --- | --- |
| Discovery, PKCE, the code exchange | Which account an identity signs in as |
| Verifying an ID token — signature, issuer, audience, expiry, nonce | Whether an unknown subject may create an account |
| Returning an `Identity` | Storing it, linking it, provisioning it |
| Verifying a `logout_token` — and refusing an ID token dressed as one | Which sessions that ends, and the endpoint it arrives at |
| A provider to test against | Fixtures about that application's users |

`oidc.complete()` returns a verified `Identity` and **stops**. Everything after
that point is a decision about an application's users:

- **Matching** — an application decides an identity belongs to an account. That
  it matches on `(issuer, subject)` and never on email is a rule about *its*
  account model, so it lives with the account model.
- **Provisioning** — off, invite-only or open is a statement about who a
  household's directory contains. appcore has no opinion.
- **Sessions** — appcore does not know what a session is here.

Back-channel logout is the same split seen from the other end, and a useful
test of whether the line is real. `verify_logout_token()` does the protocol —
the signature, the issuer and audience, the `events` claim, and the two checks
that stop an *ID token* being accepted as an instruction to log somebody out.
It returns a `LogoutNotice` saying what the provider named and **stops**.

Everything past that is the application's, and none of it could live here:
which sessions a `sid` corresponds to, whether a `sub` should end all of them,
what the endpoint's path is, and — the one that matters most — that a logout
must **not** deactivate the account. That last is a policy about how much
authority a provider holds over a local login, which is exactly the kind of
answer appcore may provide the mechanism for and must not choose.

The tell: none of `models`, `User`, `Session` or any application's settings
class appears in any of these modules. The one package where they do is the
next section.

## What is here now

| Module | Why it qualifies |
| --- | --- |
| `config` | Layered settings. Knows the *shape* of configuration, never a key |
| `db` | Engine, session factory, the pragmas SQLite and Postgres each need |
| `migrate` | Runs Alembic to head. Knows nothing about the migrations themselves |
| `app` | FastAPI factory: templates, static files, health endpoints |
| `oidc` | The protocol, and nothing beyond it |
| `sibling` | How any application here is asked. What to ask for, and what the answer means, are the caller's |
| `testing` | What stands in for a provider and for the other applications, and what empties a database or migrates a full one |
| `au` | Published figures, the same for whoever asks. What an application makes of them is its own |
| `paycalculator` | What a file from paycalculator.com.au says. Which boxes it fills in is the caller's |
| `shell` | The exception: see below |

## The shell

`appcore.shell` is a whole application with nothing in it: accounts, tenancy,
sign-in, the settings page, the setup wizard, the top bar, the stylesheet. Four
applications in one suite are meant to look and work the same, and a household
that has set one up should already know the other three. Copied, those pages
would drift, and the parts nobody looks at (a lockout, a CSRF check, a tenancy
filter) would drift first.

It is an **extra**, `appcore[shell]`, and nothing outside it imports it. The
line still holds, and the shell is written to it: it does not know what the
application is *for*. An application hands it a noun ("garden", "plan"), a mark,
its places, its settings and its features, and the shell never learns what any
of them mean.

What goes in the shell:

- something every application in the suite shows or does **the same way**, and
  that a person would notice being different;
- the checks each of them should run on itself (`shell.testing`).

What stays in the application, however similar it looks: its tables, its
figures, its words, and any page about what the application is for. The bar is
the same as everywhere else on this page: the *same thing*, not two things that
look alike today.

[`shell.md`](shell.md) is how to build on it.

## Things that look shared and are not

These are about the rest of appcore, which an application with its own accounts
can use as it is.

**Authentication.** Sessions, passwords, CSRF, lockout and second factors are
inseparable from a user model, its tables and an idea of a tenant. So they are
the shell's, which has all three, and never the core's. Only the *protocol* half
of federation is portable on its own.

**Anything with a table.** The shell declares its tables into the application's
own metadata, and the application writes the migration: there is no shared
migration history to inherit. A column added here is a migration in every
application that moves its pin, so it is worth a great deal more thought than
one added there.

**Anything user-facing.** The shell's pages are the ones every application has
word for word. A component that would have to be configured to suit each of them
is harder to use than writing it twice.

**Anything with a policy in it.** "Who may sign in", "how long a session
lasts", "what counts as activity" are decisions an application makes about its
own users. appcore may provide the *mechanism* and must not choose the answer.

## Duplication is sometimes the right answer

Two applications needing the same fifteen lines is not, on its own, a reason to
move them here. Ask what happens when one of them needs the sixteenth line to
behave differently: if the answer is a flag, and then a second flag, the
abstraction was wrong and the duplication was cheaper.

The bar for moving something here is that it is the *same thing*, not that it
looks similar today.

## When it turns out to be wrong

Moving code out of appcore later is cheap — consumers pin a revision, so
nothing breaks until somebody moves a pin deliberately. Moving it *in* is what
is expensive, because every consumer then depends on a shape that was chosen
for one of them.

So when it is genuinely unclear: leave it in the application. Wait until a
second consumer needs it and see whether it needs the *same* thing.
