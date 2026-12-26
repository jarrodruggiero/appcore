# Building an application on the shell

The shell is everything a self-hosted application needs around what it is
actually for: accounts and invitations, sign-in with a second factor, passkeys
and an identity provider, several tenants and who may do what in each, a profile
page with themes, an admin page with every setting on it, a first-run wizard,
API keys, metrics, and a stylesheet.

```toml
dependencies = ["appcore[shell]"]
```

`tests/shell/demo` is a complete application on it, in about two hundred lines.

## The one object

```python
shell = Shell(
    key="demo", name="Demo", app_dir=Path(__file__).parent,
    settings=load_config(DemoSettings),
    words=Words("garden", about="One for each patch of ground."),
    brand=Brand(name="demo", mark='<path class="top" d="M4 20h16"/>…'),
    nav=(NavItem("home", "Garden", "/", "M4 20h16M12 20V8"),),
    docs_url="https://example.com/demo/docs", key_prefix="dmo",
)
app = shell.app


@app.post("/beds")
async def add_bed(request: Request, name: str = Form(...)):
    with shell.scoped(request) as (ctx, db):      # signed in, and one garden's rows
        await allow_write(request, ctx, db)       # from this page, by somebody who may
        db.add(Bed(name=name))
    return shell.redirect("/")
```

`words` is the noun for a tenant. It names the tables, the addresses and every
sentence, so nothing in the shell says "tenant" to anybody.

## Tables

```python
tables = declare("garden", tenant=GardenColumns)

class Bed(tables.Scoped, Base):                   # that is the whole registration
    __tablename__ = "bed"
```

A model with `Scoped` belongs to a tenant. Every query on a bound session is
filtered to it, updates and deletes too, and a session bound to nothing refuses
to read one. The application writes its own migrations: `migrations/env.py` is a
call to `migrating.run`.

## What an application may add

| | |
| --- | --- |
| `options` | its own settings, on the admin page beside the shared ones |
| `features` | parts that can be switched off; their pages answer 410 and delete nothing |
| `siblings` | the other applications it reads from ([links](#reading-from-another-application)) |
| `housekeeping` | steps for the nightly run |
| `series` | its own metrics |
| `tenant_form`, `tenant_context` | extra fields on the tenant, with `_tenant_fields.html` |
| `_endpoints.html` | its API, listed on the profile page |
| `static/app.css` | its own styles, loaded after the shared ones |

## A list somebody keeps

Accounts, one-off costs, deductions: add one, change it, remove it. `rows.Rows`
is the four routes and the dialog; the application says which columns and what
happens afterwards, and writes a template that is only the fields:

```python
class Beds(rows.Rows):
    model, path, listed_on, nav = Bed, "/beds", "/", "home"
    form, add_label = "_bed_form.html", "Add a bed"

    def read(self, form, given, row):
        return {"name": typed.needed(typed.words(form.get("name"), Bed.name, "Name"), "Name")}

    def boxes(self, row, given):
        return {"name": row.name if row else ""}

rows.keep(shell, BEDS := Beds())
```

`typed` reads what somebody typed, or says why not in words that name the field.
A list too long for one page says which of them a row is on, with `where`, and
every way back goes there. `nav_query="?fy=2026"` on a page keeps the navigation in
the year being looked at. The form can have a file in it: `form.getlist("photo")`, in
`add` and `change`. A route of your own that takes one reads its form with
`refusals.read_form`, because nothing looks through a form like that before then.

A form can be filled in from a file somebody has already. The list names what reads
one and says which boxes it fills, and its template includes `_fill_from.html` beside
them:

```python
    fills_from = paycalculator                    # appcore's, or a module like it

    def fill(self, pay, given):
        return {"salary": typed.shown(pay.salary)}
```

Choosing the file is enough. It saves nothing: the form comes back with those boxes
filled in and the rest as they were typed, for somebody to check.

## Tiles, tables and downloads

`{% from "_tiles.html" import tiles %}` draws a row of `Tile(label, big, sub)`.
`spreadsheet.download(name, headings, rows)` writes a CSV in which nothing is a
formula. The filters `pct`, `rate`, `shown` and `said` write a figure the same way
everywhere. In a table whose heading names the currency, `money` writes an amount and
`whole_money` one to the dollar; anywhere else it is `cash` and `whole`, with the
symbol. All four are blurred on a page left idle, and an amount written any other way
goes through `covered` so that it is too. The walk refuses a page with one that isn't.

Times are kept in UTC. A page is given `clock.local` of one, and "today" is
`clock.today()`: both go by the timezone in the settings.

A `<select data-shows-kinds>` shows only the fields marked with the kind chosen. The
cell marked `words` says what a row is, with a `.sub` in it
on a second line. It wraps, so that the figures and buttons beside it stay on the screen.

## Charts

A chart is described once, and drawn and written out as a table from that:

```python
Chart("nest", labels=years, series=(
    Series("Expected", expected),
    Series("Poor to good run", poor, top=good, form="band")),
    marks=(Mark(12, "Age Pension"),))
```

```jinja
{% from "_chart.html" import chart, chart_scripts %}
{{ chart(nest, "Where it's heading") }}
{% block scripts %}{{ chart_scripts() }}{% endblock %}
```

The colours are the theme's three, and a test measures how far apart every two are to
each kind of colour vision. A person can change them, so two series are told apart by
shape as well: `band`, `missing` or `dashed`. `chart_colours` on the shell says how many
the application uses, and that many are offered.

## Reading from another application

A `Sibling` says what to ask another application for, and how to save it. Whoever
runs the install sets the address, because this server makes a request to it; the
owner of a tenant pastes a read key, because the figures are theirs. Answers are
saved with their date, so a page never waits on another application and never goes
blank because one is down. They are saved one at a time, so `store` can replace the
rows it holds. `keys` is where a key is made in that application, when it isn't under
Settings: the linking page and the guide both send people there.
`connect_offer(auth)` is what a button on an empty page says, naming whichever
aren't connected yet, and nothing when there is none or for somebody who can't.

In a test, `others` stands in for them. Give it what the real one answers, copied
from it once rather than written from memory.

## The repository

Much of a repository is the same for every application: its workflows, the guides
to invitations and single sign-on, how it is configured, the security policy, the
icon, and everything it is deployed with: a Helm chart, a Kubernetes manifest,
templates for Unraid and CasaOS, alert rules. One command writes them, and a check
says when they are stale:

```sh
python -m appcore.shell.scaffold app.main:shell --pictures
```

It reads the application itself (its name, its steps in the wizard, its settings
and features), so the pages, and the annotated `config.yaml`, say what is true of
that one. The Dockerfile is
the application's own, because Dependabot moves its digests, and is held to the
rules in `testing.repository` instead. [`app-ci.md`](app-ci.md) is about the
workflows.

## Without the shell

An application with accounts and pages of its own can still use some of what is here:

- `appcore.sibling` asks another application for its figures;
- `shell.refusals` has the headers on every response, refuses a NUL character wherever
  text can hold one, and turns every refusal and fault into a page drawn by the
  application;
- `scaffold.deployment` writes the chart, the manifest and the rest, from what the
  application says of itself in a `scaffold.Deployed`, and the functions in
  `testing.deployment` hold them to it;
- `shell.migrating.run` is all there is to write in `migrations/env.py`, and leaves
  nothing behind on SQLite when a migration fails partway;
- `appcore.testing.keeps_rows` takes each migration down and up again over the rows a
  test has made.

## Testing

`appcore[testing]` brings the fixtures, what reads a page (`said`, `alert`,
`as_sent`), and five modules of checks:

- `shell.testing.guards` reads the repository and the running application: the pin,
  the images, the settings and where they are documented, tables nobody scoped,
  routes that check nothing, templates with what went wrong before.
- `shell.testing.repository` reads the image, the workflows and the docs: how the
  image is built, what the workflows may do, links that go nowhere, shared files
  that are out of date.
- `shell.testing.deployment` reads what it is deployed with: that the chart and the
  manifest would run it with settings it accepts, and that every alert watches
  something the application publishes. Helm renders the chart, where there is one.
- `shell.testing.walk` visits every route, as an owner, a member, a viewer and
  nobody: that pages open, that a viewer changes nothing and is offered nothing
  they would be refused, that nothing is written without the token, that no input
  breaks anything, the page it leads to included, that what is kept is on the API or
  says why it isn't, and that each migration keeps the rows already there. `furnish`
  makes the application's rows again for every request, and the walk clears the last ones
  first. A handler that reads its form itself lists the fields in `by_hand`, and the walk
  stops until it does.
- `shell.testing.browser` measures pages in a real browser, at three widths.

```python
# tests/test_guards.py: the whole of it, for an application with nothing to excuse
from appcore.shell.testing.deployment import *  # noqa: F403
from appcore.shell.testing.guards import *      # noqa: F403
from appcore.shell.testing.repository import *  # noqa: F403

@pytest.fixture(scope="session")
def guarded(app_shell):
    return Guarded(app_shell, root=Path(__file__).parents[1])
```

Each guard is shown the thing it refuses in `tests/shell/test_guards.py`. The
shell's own routes are walked there too, so an application only walks its own, and
the fields it adds to a tenant's settings.

[`testing.md`](testing.md) and [`style.md`](style.md) are for people working on
any of the applications. Theirs link to these.
