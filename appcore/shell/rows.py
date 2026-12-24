"""A list somebody keeps: adding to it, changing one, and taking one away.

    class Beds(Rows):
        model, path, listed_on, nav = Bed, "/beds", "/", "home"
        form, add_label = "_bed_form.html", "Add a bed"

        def read(self, form, given, row):
            return {"name": typed.needed(typed.words(form.get("name"), Bed.name, "Name"), "Name")}

        def boxes(self, row, given):
            return {"name": row.name if row else ""}

    rows.keep(shell, BEDS := Beds())

Every list works the one way. Adding is a dialog on the page that lists them, and
a page of its own for a browser without scripting; changing is a page. Whatever is
refused comes back on that page, with the reason and what was typed. The template
an app writes is the fields and nothing else: `_row_form.html` puts the token, the
buttons and the rest around them.

On the page that lists them, with `beds` the object and `given` what `given` gave:

    {% with rows = beds %}{% include "_row_add.html" %}{% endwith %}      the button
    {% with rows = beds %}{% include "_row_dialog.html" %}{% endwith %}   once, at the end
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import Form, HTTPException, Request

from . import auth, submissions, typed
from .shell import require_write
from .tables import RowId


class Rows:
    """One kind of thing. What an app says about its own is what it overrides."""

    model: type
    path: str                       # where one is: "/beds"
    listed_on: str                  # the page they are listed on
    nav: str                        # and that page's entry in the nav
    form: str                       # the template with its fields
    add_label: str                  # "Add a bed": the button, and the page's heading
    back_label: str = ""            # "Beds": what the way back is called
    after: str = ""                 # a template for under the form, once there is a row

    def given(self, db, ctx) -> dict[str, Any]:
        """What its form needs besides the row, read once for each request."""
        return {}

    def boxes(self, row, given: dict) -> dict:
        """A row as its form shows it, or with None the form as it starts."""
        raise NotImplementedError

    def read(self, form: Mapping, given: dict, row) -> dict:
        """What was typed, as the columns to save. Refuses with `typed.Refused`."""
        raise NotImplementedError

    def add(self, db, form: Mapping, given: dict) -> None:
        db.add(self.model(**self.read(form, given, None)))

    def change(self, db, row, form: Mapping, given: dict) -> None:
        for column, value in self.read(form, given, row).items():
            setattr(row, column, value)

    def called(self, row) -> str:
        return row.name

    def asks(self, row, given: dict) -> str | None:
        """The question before one is removed, or None for one that cannot be."""
        return f"Remove {self.called(row)}?"


def keep(shell, rows: Rows) -> None:
    """The five routes one list has."""
    app = shell.app

    def page(request: Request, ctx, given: dict, row, boxes: Mapping, error: str = ""):
        return shell.render(request, ctx, "row.html", {
            "active_nav": rows.nav, "rows": rows, "row": row, "boxes": boxes, "error": error,
            "asks": rows.asks(row, given) if row else None, **given},
            status_code=400 if error else 200)

    def found(db, row_id: int):
        # Somebody else's is not found either: the session only sees one tenant.
        row = db.get(rows.model, row_id)
        if row is None:
            raise HTTPException(404)
        return row

    @app.get(f"{rows.path}/new")
    def new(request: Request):
        with shell.scoped(request) as (ctx, db):
            require_write(ctx)
            given = rows.given(db, ctx)
            return page(request, ctx, given, None, rows.boxes(None, given))

    @app.post(rows.path)
    async def add(request: Request, submission: str = Form("")):
        if answered := await submissions.claim(submission):
            return shell.redirect(answered)
        try:
            with shell.scoped(request) as (ctx, db):
                await auth.verify_csrf(request, db)
                require_write(ctx)
                form, given = await request.form(), rows.given(db, ctx)
                try:
                    rows.add(db, form, given)
                except typed.Refused as exc:
                    submissions.release(submission)
                    return page(request, ctx, given, None, dict(form), str(exc))
        except BaseException:
            submissions.release(submission)
            raise
        submissions.finish(submission, rows.listed_on)
        return shell.redirect(rows.listed_on)

    @app.get(f"{rows.path}/{{row_id}}")
    def one(request: Request, row_id: RowId):
        with shell.scoped(request) as (ctx, db):
            require_write(ctx)
            row, given = found(db, row_id), rows.given(db, ctx)
            return page(request, ctx, given, row, rows.boxes(row, given))

    @app.post(f"{rows.path}/{{row_id}}")
    async def change(request: Request, row_id: RowId):
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            require_write(ctx)
            form, row, given = await request.form(), found(db, row_id), rows.given(db, ctx)
            try:
                rows.change(db, row, form, given)
            except typed.Refused as exc:
                return page(request, ctx, given, row, dict(form), str(exc))
        return shell.redirect(rows.listed_on)

    @app.post(f"{rows.path}/{{row_id}}/remove")
    async def remove(request: Request, row_id: RowId):
        with shell.scoped(request) as (ctx, db):
            await auth.verify_csrf(request, db)
            require_write(ctx)
            row = found(db, row_id)
            if rows.asks(row, rows.given(db, ctx)) is None:
                raise HTTPException(400, f"{rows.called(row)} can't be removed here.")
            db.delete(row)
        return shell.redirect(rows.listed_on)

    # So that `testing.walk` can tell an app's lists from the shell's own pages, and
    # read their fields off the template.
    for route in (new, add, one, change, remove):
        route.rows = rows
