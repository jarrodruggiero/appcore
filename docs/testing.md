# Testing an application on the shell

For the applications. appcore's own suite follows the same rules.

```sh
uv run pytest                     # SQLite
uv run pytest --cov               # and the coverage gate, which is 100
uv run pytest -m hostile          # every field of every route, sent rubbish
uv run pytest -m visual           # every page in a real browser, at three widths
uv run ruff check app tests
```

## The test comes first

```text
1. RED     write the test. Run it. Watch it fail, and read the failure.
2. GREEN   write the smallest code that passes it.
3. BREAK   break the code on purpose. Watch the same test fail again.
```

**A test has to fail on its assertion**, with a message that describes the
behaviour you want and don't have. One that fails with `ImportError` has only
said you haven't written the function yet.

**Step 3 is not optional.** Delete the guard, invert the comparison, drop the
`where`, and see it go red. Each of these was once a real, passing test:

| What it looked like | What it did |
| --- | --- |
| A test of the longest a session may last | Passed with the limit deleted: something else masked it |
| A test that a cache was emptied | Could not fail: the session held a stale object either way |
| A test that the tenancy filter was installed | Passed with the install removed: the fixture installed its own |

Coverage found none of them. It says a line ran, not that anything would notice
if the line were wrong. A test written after the code tends to say what the code
does; one written before says what you meant.

Reproducing a reported bug? The failing test first is the cheapest way to show
you have understood it.

## Both databases, every time

The applications ship on SQLite and claim to run on Postgres:

```sh
docker run -d --name suite-pg -e POSTGRES_PASSWORD=postgres \
  -e POSTGRES_DB=suite_test -p 55432:5432 postgres:16-alpine

<APP>_TEST_DB=postgres PGHOST=localhost PGPORT=55432 \
  PGDATABASE=suite_test PGUSER=postgres PGPASSWORD=postgres uv run pytest
```

What catches people is always SQLite allowing what Postgres refuses: a timestamp
that comes back without its zone (use `appcore.ensure_utc()`), the 81st character
of an 80-character column, a NUL.

**The schema comes from the migrations**, never from `create_all`, which would
test one that production doesn't have. It is built empty, though, and an install
that takes a migration has rows in it: `testing.walk` runs each one over some.

## Made-up examples only

Names, amounts and dates in tests, docs and placeholders are invented: `ALPHA`,
`BETAX`, `GAMMA`, `OMEGA`, `ZULU` for tickers, Sam and Kit for people, RFC 5737's
ranges for addresses, `example.com` for hosts. A suite that reaches for its
author's own holdings publishes them one commit at a time.

## What comes from appcore

An application's `tests/conftest.py` takes the fixtures (`client`, `owner`,
`people`, `signed_in`, `others`), and `tests/test_guards.py` takes the checks:

- `testing.guards` reads the code and the running application;
- `testing.repository` reads the image, the workflows and the docs;
- `testing.deployment` reads the chart, the manifest, the NAS templates and the
  alert rules;
- `testing.walk` visits every route, as everybody, with good values and bad.

[`shell.md`](shell.md#testing) has the list, and how to call each.

## What will otherwise cost you an afternoon

- **Jinja escapes apostrophes.** `"don't match" in page.text` never matches.
- **`Numeric` columns come back as `Decimal`.** Compare with `Decimal("1.23")`.
- **Settings priority is environment, then the file, then keyword arguments.**
  Passing one in a test doesn't override the file.
- **Two writers on one SQLite file deadlock.** Read with `reading(...)` rather than
  holding a second session open beside `client`.
- **The suite never touches the network.** Stand in for another application with
  `others`, for an identity provider with `FakeIdp`, and for a file from Pay Calculator
  with `pay_calculator`.
- **`# pragma: no cover` needs its reason in the three lines above it**: why it
  can't be tested, not that it is inconvenient.
