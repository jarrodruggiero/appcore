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

A list too long for one page is split up by whatever `where` says, a year for
instance, and `query` on the button takes that to the form: `query = "?fy=2026"`.

A form can also be filled in from a file made somewhere else. The list names what reads
one, `fill` says which boxes it fills, and the form includes `_fill_from.html` where
that belongs. It saves nothing: the form comes back filled in, to check.

        fills_from = paycalculator

        def fill(self, said, given):
            return {"salary": typed.shown(said.salary)}
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import File, Form, HTTPException, Request, UploadFile

from . import refusals, submissions, typed
from .shell import allow_write, require_write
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
    # What reads a file that can fill the form in: a module with what
    # `appcore.paycalculator` has, `NAME` to `LARGEST`, `read` and `NotAResult`.
    fills_from: Any = None

    def given(self, db, ctx, asked: Mapping) -> dict[str, Any]:
        """What its form needs besides the row, read once for each request. `asked`
        is what the request said: its query, or what was typed."""
        return {}

    def boxes(self, row, given: dict) -> dict:
        """A row as its form shows it, or with None the form as it starts."""
        raise NotImplementedError

    def read(self, form: Mapping, given: dict, row) -> dict:
        """What was typed, as the columns to save. Refuses with `typed.Refused`."""
        raise NotImplementedError

    def fill(self, said, given: dict) -> dict:
        """The boxes such a file fills in, from what `fills_from.read` made of it. The
        others stay as they were typed. Refuses with `typed.Refused`."""
        raise NotImplementedError

    def add(self, db, form: Mapping, given: dict):
        """The row it made."""
        row = self.model(**self.read(form, given, None))
        db.add(row)
        return row

    def change(self, db, row, form: Mapping, given: dict) -> None:
        for column, value in self.read(form, given, row).items():
            setattr(row, column, value)

    def where(self, row, given: dict) -> str:
        """The page a row is listed on, or with None the one a new one starts from.
        One of them, unless the list is split up."""
        return self.listed_on

    def called(self, row) -> str:
        return row.name

    def asks(self, row, given: dict) -> str | None:
        """The question before one is removed, or None for one that cannot be."""
        return f"Remove {self.called(row)}?"


def keep(shell, rows: Rows) -> None:
    """The five routes one list has, and two more for a file that fills its form in."""
    app, source = shell.app, rows.fills_from

    def page(request: Request, ctx, given: dict, row, boxes: Mapping, error: str = "",
             note: str = ""):
        return shell.render(request, ctx, "row.html", {
            "active_nav": rows.nav, "rows": rows, "row": row, "boxes": boxes, "error": error,
            "note": note,
            "back": rows.where(row, given),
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
            given = rows.given(db, ctx, request.query_params)
            return page(request, ctx, given, None, rows.boxes(None, given))

    @app.post(rows.path)
    async def add(request: Request, submission: str = Form("")):
        if answered := await submissions.claim(submission):
            return shell.redirect(answered)
        try:
            with shell.scoped(request) as (ctx, db):
                await allow_write(request, ctx, db)
                form = await refusals.read_form(request)
                given = rows.given(db, ctx, form)
                try:
                    back = rows.where(rows.add(db, form, given), given)
                except typed.Refused as exc:
                    submissions.release(submission)
                    return page(request, ctx, given, None, dict(form), str(exc))
        except BaseException:
            submissions.release(submission)
            raise
        submissions.finish(submission, back)
        return shell.redirect(back)

    async def filled(request: Request, ctx, db, file: UploadFile, row):
        """The form again: what was typed, and over it what the file says."""
        form = await refusals.read_form(request)
        given = rows.given(db, ctx, form)
        try:
            boxes = rows.fill(source.read(await file.read(source.LARGEST + 1)), given)
        except (*typed.Refused, source.NotAResult) as exc:
            return page(request, ctx, given, row, dict(form), str(exc))
        return page(request, ctx, given, row, {**form, **boxes},
                    note=f"Filled in from {source.NAME}. Check it, then save.")

    # Before the routes that take a row's id, or "fill" would be read as one.
    if source:
        @app.post(f"{rows.path}/fill")
        async def fill_new(request: Request, file: UploadFile = File(...)):
            with shell.scoped(request) as (ctx, db):
                await allow_write(request, ctx, db)
                return await filled(request, ctx, db, file, None)

        @app.post(f"{rows.path}/{{row_id}}/fill")
        async def fill_one(request: Request, row_id: RowId, file: UploadFile = File(...)):
            with shell.scoped(request) as (ctx, db):
                await allow_write(request, ctx, db)
                return await filled(request, ctx, db, file, found(db, row_id))

        fill_new.rows = fill_one.rows = rows

    @app.get(f"{rows.path}/{{row_id}}")
    def one(request: Request, row_id: RowId):
        with shell.scoped(request) as (ctx, db):
            require_write(ctx)
            row, given = found(db, row_id), rows.given(db, ctx, request.query_params)
            return page(request, ctx, given, row, rows.boxes(row, given))

    @app.post(f"{rows.path}/{{row_id}}")
    async def change(request: Request, row_id: RowId):
        with shell.scoped(request) as (ctx, db):
            await allow_write(request, ctx, db)
            form, row = await refusals.read_form(request), found(db, row_id)
            given = rows.given(db, ctx, form)
            try:
                rows.change(db, row, form, given)
            except typed.Refused as exc:
                return page(request, ctx, given, row, dict(form), str(exc))
            # After the change, because that may have moved it.
            back = rows.where(row, given)
        return shell.redirect(back)

    @app.post(f"{rows.path}/{{row_id}}/remove")
    async def remove(request: Request, row_id: RowId):
        with shell.scoped(request) as (ctx, db):
            await allow_write(request, ctx, db)
            row, given = found(db, row_id), rows.given(db, ctx, {})
            if rows.asks(row, given) is None:
                raise HTTPException(400, f"{rows.called(row)} can't be removed here.")
            back = rows.where(row, given)
            db.delete(row)
        return shell.redirect(back)

    # So that `testing.walk` can tell an app's lists from the shell's own pages, and
    # read their fields off the template.
    for route in (new, add, one, change, remove):
        route.rows = rows
