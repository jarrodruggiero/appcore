from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from fastapi import File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import delete, select

from appcore import load_config
from appcore.shell import (
    Brand,
    Feature,
    NavItem,
    Shell,
    Sibling,
    Words,
    allow_write,
    auth,
    rows,
    submissions,
    typed,
)
from appcore.shell.charts import Chart, Mark, Series
from appcore.shell.configfile import Option
from appcore.shell.tables import RowId
from appcore.shell.tiles import Tile

from . import notebook
from .models import Bed, Harvest, Seedling
from .settings import DemoSettings

CLIMATES = ("temperate", "tropical", "arid")


def ask_nursery(client):
    return client.get("seedlings")["seedlings"]


def save_seedlings(db, link, seedlings) -> None:
    db.execute(delete(Seedling))
    db.add_all(Seedling(name=one["name"]) for one in seedlings)


def garden_form(db, garden, form) -> str | None:
    climate = form.get("climate", garden.climate)
    if climate not in CLIMATES:
        return "Choose a climate from the list."
    garden.climate = climate
    return None


shell = Shell(
    key="demo", name="Demo", app_dir=Path(__file__).parent,
    settings=load_config(DemoSettings),
    words=Words("garden", about="One for each patch of ground.", example="Back garden",
                writing="add beds"),
    brand=Brand(name="demo", mark='<path class="top" d="M4 20h16"/><path d="M12 20V8"/>',
                tagline="A garden, kept"),
    nav=(NavItem("home", "Garden", "/", "M4 20h16M12 20V8"),
         NavItem("compost", "Compost", "/compost", "M4 6h16M6 6v14h12V6")),
    docs_url="https://example.com/demo/docs", key_prefix="dmo", chart_colours=2,
    options=(Option(("watering", "hour"), "Watering hour", "int", "When the taps open.",
                    minimum=0, maximum=23),
             Option(("watering", "minute"), "Watering minute", "int", "Minutes past it.",
                    minimum=0, maximum=59),
             Option(("watering", "since"), "Watering since", "date", "The first day it ran.",
                    optional=True)),
    features=(Feature(key="compost", name="Compost", blurb="A heap to keep an eye on.",
                      nav_keys=("compost",), routes=("/compost",)),),
    siblings=(Sibling(key="nursery", name="Nursery", noun="shop",
                      blurb="What is ready to plant.",
                      fetch=ask_nursery, store=save_seedlings),),
    tenant_form=garden_form,
    tenant_context=lambda db, garden: {
        "climates": CLIMATES, "climate": garden.climate if garden else "temperate"},
)
app = shell.app
settings = shell.settings


class Harvests(rows.Rows):
    model, path, listed_on, nav = Harvest, "/harvests", "/", "home"
    form, add_label, back_label = "_harvest_form.html", "Add a harvest", "Garden"
    fills_from = notebook

    def given(self, db, ctx, asked):
        return {"suggested": db.scalars(select(Bed.name).order_by(Bed.name)).all(),
                "year": asked.get("year") or str(asked.get("picked") or "")[:4]}

    def boxes(self, row, given):
        return {"what": row.what if row else "",
                "picked": row.picked if row else f"{given['year'] or 2026}-07-01",
                "kilos": typed.shown(row.kilos) if row else ""}

    def where(self, row, given):
        """A page for each year."""
        year = row.picked.year if row else given["year"]
        return f"/?year={year}" if year else "/"

    def read(self, form, given, row):
        return {"what": typed.needed(typed.words(form.get("what"), Harvest.what, "What"), "What"),
                "picked": typed.needed(typed.day(form.get("picked"), "Picked"), "Picked"),
                "kilos": typed.figure(form.get("kilos"), Harvest.kilos, "Kilos", least=0)}

    def fill(self, said, given):
        what, kilos = said
        if what not in given["suggested"]:
            raise typed.TextError(f"There is no bed of {what[:20]}")
        return {"what": what, "kilos": kilos}

    def called(self, row):
        return row.what

    def asks(self, row, given):
        return None if row.what == "Weeds" else super().asks(row, given)


HARVESTS = Harvests()
rows.keep(shell, HARVESTS)


@app.get("/")
def home(request: Request, year: str = ""):
    with shell.scoped(request) as (ctx, db):
        picked = [one for one in db.scalars(select(Harvest).order_by(Harvest.picked, Harvest.id))
                  if year in ("", str(one.picked.year))]
        return shell.render(request, ctx, "home.html", {
            "active_nav": "home", "nav_query": f"?year={year}" if year else "",
            "harvests": HARVESTS,
            "given": HARVESTS.given(db, ctx, request.query_params),
            "picked": picked, "tiles_shown": [
                Tile("Picked", f"{sum(one.kilos or 0 for one in picked)} kg", "this year", way=1),
                Tile("Beds", "2")] if picked else [],
            "beds": db.scalars(select(Bed).order_by(Bed.name)).all(),
            "seedlings": db.scalars(select(Seedling).order_by(Seedling.name)).all()})


@app.post("/beds")
async def add_bed(request: Request, name: str = Form(..., max_length=40),
                  submission: str = Form("")):
    # One bed per form, however many times the button is pressed.
    if answered := await submissions.claim(submission):
        return shell.redirect(answered)
    try:
        with shell.scoped(request) as (ctx, db):
            await allow_write(request, ctx, db)
            if not name.strip():
                raise HTTPException(400, "a bed needs a name")
            db.add(Bed(name=name.strip()))
    except BaseException:
        submissions.release(submission)
        raise
    submissions.finish(submission, "/")
    return shell.redirect("/")


@app.post("/beds/import")
async def import_beds(request: Request, file: UploadFile = File(...)):
    """One name a line."""
    with shell.scoped(request) as (ctx, db):
        await allow_write(request, ctx, db)
        names = (await file.read()).replace(b"\0", b"").decode(errors="replace").splitlines()
        db.add_all(Bed(name=name.strip()[:40]) for name in names if name.strip())
    return shell.redirect("/")


@app.get("/beds/{bed_id}")
def one_bed(request: Request, bed_id: RowId):
    with shell.scoped(request) as (ctx, db):
        bed = db.get(Bed, bed_id)
        if bed is None:
            raise HTTPException(404, "no such bed")
        return shell.render(request, ctx, "home.html", {"active_nav": "home", "beds": [bed]})


DAYS = [str(day) for day in range(1, 13)]
HEAT = Chart(
    "heat", DAYS, (
        Series("Expected", [40 + 9 * day - day * day / 2 for day in range(12)]),
        Series("Cold to hot spell", [30 + 6 * day for day in range(12)], form="band",
               top=[50 + 9 * day for day in range(12)]),
        Series("Measured", [41, 52, 58, None, 71, 74, *[None] * 6], colour=2, dashed=True)),
    marks=(Mark(5, "Turned"), Mark(6, "Rained on")), unit="number", along="Day",
    titles=[f"Day {day}" for day in DAYS], says="The heap warms for ten days, then cools.")
ADDED = Chart(
    "added", DAYS, (
        Series("Leaves", [5, 3, 0, 4, 6, 2, 0, 1, 3, 2, 4, 1], form="bar"),
        Series("Peelings", [1, 2, 2, 1, 2, 2, 3, 1, 1, 2, 2, 2], form="bar", colour=2),
        Series("Not enough", [0, 1, 4, 1, 0, 2, 3, 4, 2, 2, 0, 3], form="missing")),
    unit="percent", along="Day", stacked=True)


@app.get("/compost")
def compost(request: Request):
    with shell.scoped(request) as (ctx, _db):
        return shell.render(request, ctx, "compost.html", {
            "active_nav": "compost", "heat": HEAT, "added": ADDED})


@app.get("/api/v1/beds")
def api_beds(request: Request):
    with auth.api_session(request) as (_access, db):
        return {"beds": [bed.name for bed in db.scalars(select(Bed).order_by(Bed.id))]}


class NewBed(BaseModel):
    name: str
    metres: Decimal = Decimal(1)


@app.post("/api/v1/beds")
def api_add_bed(request: Request, body: NewBed):
    with auth.api_session(request, write=True) as (_access, db):
        db.add(Bed(name=body.name[:40]))
        return {"added": 1}
