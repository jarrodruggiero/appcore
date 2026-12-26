# appcore

The scaffold a small self-hosted web application needs before it can be about
anything: configuration, a database connection, a FastAPI app factory, and an
OpenID Connect relying party.

It knows nothing about what the application using it is *for*. That is the
point — an app brings its own models, routes and vocabulary, and takes the
parts that are the same every time from here.

```python
from appcore import BaseAppSettings, create_app, load_config

class Settings(BaseAppSettings):
    app_name: str = "Example"

settings = load_config(Settings)
app = create_app(settings)
```

## What is in it

| Module | What it does |
| --- | --- |
| `config` | Layered settings — file, environment, defaults — through pydantic-settings |
| `db` | Engine and session factory for SQLite or Postgres, with the pragmas each needs |
| `migrate` | Runs Alembic to head at startup, so a fresh volume builds itself |
| `app` | The FastAPI factory: templates, static files, health endpoints |
| `oidc` | Sign-in delegated to an identity provider, as a relying party |
| `sibling` | Asking another application in the suite for its figures, with a key made there |
| `testing` | A provider that really signs, for testing federation, a stand-in for the other applications, and migrations run over rows |
| `au` | The Australian financial year, and what tax a resident pays on an income |
| `paycalculator` | Somebody's pay, from the spreadsheet paycalculator.com.au makes of it |
| `shell` | An extra: a whole application with nothing in it. Accounts, tenancy, settings, a setup wizard and the look they share. [How to build on it](docs/shell.md) |

The workflows that test and release an application on the shell are here too:
[The applications' CI](docs/app-ci.md).

## Where the line is

[`docs/what-belongs-here.md`](docs/what-belongs-here.md) — what qualifies for
this repository and what stays in the application using it. Worth reading
before proposing an addition.

## Two things it is deliberate about

**Nothing outbound happens unless it is configured.** `oidc` performs no
discovery on import and keeps no background refresh: the first request to a
provider is made when somebody presses the sign-in button. `sibling` asks the
address it is handed, when it is called, and nowhere a redirect would send it. An
installation that leaves both off makes no requests at all.

**It names no application's configuration keys.** An error saying "set
`auth.oidc.client_secret`" is wrong the moment a different application calls
that setting something else — so this describes the *condition*, and the caller
names the setting. That rule is enforced by a test.

## Using it

Applications pin a revision rather than a released version:

```toml
dependencies = ["appcore[shell]"]

[tool.uv.sources]
appcore = { git = "https://github.com/jarrodruggiero/appcore", rev = "<full sha>" }
```

## Licence

AGPL-3.0-or-later, matching the applications built on it.
