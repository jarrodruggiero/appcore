"""A list, through the demo's harvests: added, changed, refused and taken away."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from types import SimpleNamespace

import pytest
from demo import notebook
from demo.main import Harvests
from demo.models import Bed, Harvest
from fastapi import FastAPI
from sqlalchemy import select

from appcore.shell.rows import keep
from appcore.shell.testing import alert, all_routes, as_sent, reading, said


@pytest.fixture
def one(people, session_factory):
    with reading(session_factory, people.tenant) as db:
        row = Harvest(what="Beans", picked=dt.date(2026, 7, 1), kilos=Decimal("1234.50"))
        db.add(row)
        db.commit()
        return row.id


@pytest.fixture
def kept(rows):
    return lambda: [(row.what, row.picked, row.kilos) for row in rows(Harvest)]


def test_adding_from_the_page_that_lists_them(signed_in, kept):
    page = signed_in.get("/").text
    assert 'href="/harvests/new" data-opens="add-harvests">Add a harvest</a>' in page
    assert '<dialog id="add-harvests">' in page
    form = as_sent(page, "/harvests")
    assert form["picked"] == "2026-07-01", "it starts as `boxes` has it"
    answer = signed_in.post("/harvests", data={**form, "what": "Peas", "kilos": "2.5"})
    assert (answer.status_code, answer.headers["location"]) == (303, "/?year=2026")
    assert kept() == [
        ("Peas", dt.date(2026, 7, 1), Decimal("2.50"))]
    # The same form again: a double click, or the back button.
    again = signed_in.post("/harvests", data={**form, "what": "Peas"})
    assert (again.status_code, again.headers["location"]) == (303, "/?year=2026")
    assert len(kept()) == 1


def ways_back(page: str) -> list[str]:
    return re.findall(r'<a class="(?:backlink )?button secondary" href="([^"]*)">'
                      r'(?:&larr; Garden|Cancel)</a>', page)


def test_a_list_split_by_year_goes_back_to_the_one_a_row_is_in(signed_in, one):
    page = signed_in.get(f"/harvests/{one}").text
    assert ways_back(page) == ["/?year=2026"] * 2
    form = as_sent(page, f"/harvests/{one}")
    # Refused, it is still where it was. Kept, it has moved.
    refused = signed_in.post(f"/harvests/{one}", data={**form, "picked": "2024-05-01", "what": ""})
    assert ways_back(refused.text) == ["/?year=2026"] * 2
    moved = signed_in.post(f"/harvests/{one}", data={**form, "picked": "2024-05-01"})
    assert moved.headers["location"] == "/?year=2024"
    assert signed_in.submit(f"/harvests/{one}/remove").headers["location"] == "/?year=2024"


def test_a_link_can_say_where_a_new_one_starts(signed_in):
    assert 'href="/harvests/new?year=2024" data-opens' in signed_in.get("/?year=2024").text
    page = signed_in.get("/harvests/new?year=2024").text
    assert ways_back(page) == ["/?year=2024"] * 2
    form = as_sent(page, "/harvests")
    assert form["picked"] == "2024-07-01"
    # And from what was typed, once it has been.
    refused = signed_in.post("/harvests", data={**form, "picked": "2023-07-01"})
    assert refused.status_code == 400 and ways_back(refused.text) == ["/?year=2023"] * 2
    assert ways_back(signed_in.get("/harvests/new").text) == ["/"] * 2


def test_the_nav_stays_in_the_year_being_looked_at(signed_in):
    def home(address: str) -> str:
        nav = re.search(r"<nav class=\"nav-.*?</nav>", signed_in.get(address).text, re.S)[0]
        return re.search(r'<a href="([^"]*)" class="on"', nav)[1]

    assert (home("/?year=2024"), home("/")) == ("/?year=2024", "/")


def test_what_was_typed_comes_back_with_the_reason(signed_in, kept):
    form = as_sent(signed_in.get("/harvests/new").text, "/harvests")
    answer = signed_in.post("/harvests", data={**form, "what": "Peas", "kilos": "a few"})
    assert answer.status_code == 400
    assert alert(answer) == "Kilos: 'a few' is not a number"
    again = as_sent(answer.text, "/harvests")
    assert (again["what"], again["kilos"]) == ("Peas", "a few")
    assert kept() == []
    # And the corrected form is not taken for a repeat of the refused one.
    corrected = {**again, "submission": form["submission"], "kilos": "3"}
    assert signed_in.post("/harvests", data=corrected).status_code == 303
    assert len(kept()) == 1


def test_changing_one(signed_in, kept, one):
    page = signed_in.get(f"/harvests/{one}").text
    assert "<h1>Beans</h1>" in page and "&larr; Garden</a>" in page
    form = as_sent(page, f"/harvests/{one}")
    assert (form["what"], form["picked"], form["kilos"]) == ("Beans", "2026-07-01", "1,234.50")
    refused = signed_in.post(f"/harvests/{one}", data={**form, "what": ""})
    assert refused.status_code == 400 and "What is needed" in refused.text
    assert "<h1>Beans</h1>" in refused.text, "still the page for the one being changed"
    assert signed_in.post(f"/harvests/{one}", data={**form, "what": "Broad beans"}).status_code == 303
    assert kept() == [
        ("Broad beans", dt.date(2026, 7, 1), Decimal("1234.50"))]


def test_taking_one_away_asks_first(signed_in, kept, one):
    page = signed_in.get(f"/harvests/{one}").text
    assert 'data-confirm="Remove Beans?"' in page
    assert 'form="removerow" class="danger apart">Remove</button>' in page
    assert signed_in.submit(f"/harvests/{one}/remove").status_code == 303
    assert kept() == []
    assert signed_in.get(f"/harvests/{one}").status_code == 404


def test_one_that_cannot_be_removed_is_not_offered_it(signed_in, people, session_factory, one,
                                                      kept):
    with reading(session_factory, people.tenant) as db:
        db.get(Harvest, one).what = "Weeds"
        db.commit()
    page = signed_in.get(f"/harvests/{one}").text
    assert "removerow" not in page
    assert signed_in.submit(f"/harvests/{one}/remove").status_code == 400
    assert len(kept()) == 1


def test_somebody_elses_is_not_found(signed_in, session_factory, people, one):
    with reading(session_factory, people.elsewhere) as db:
        theirs = Harvest(what="Figs", picked=dt.date(2026, 7, 1))
        db.add(theirs)
        db.commit()
        theirs = theirs.id
    assert signed_in.get(f"/harvests/{theirs}").status_code == 404
    assert signed_in.submit(f"/harvests/{theirs}", what="Mine").status_code == 404
    assert signed_in.submit(f"/harvests/{theirs}/remove").status_code == 404
    with reading(session_factory, people.elsewhere) as db:
        assert db.scalars(select(Harvest.what)).all() == ["Figs"]


@pytest.fixture
def planted(people, session_factory):
    with reading(session_factory, people.tenant) as db:
        db.add(Bed(name="Peas"))
        db.commit()


def fill(client, address: str, form: dict, page: bytes):
    return client.post(address, data=form, files={"file": ("page.txt", page)})


def test_a_file_fills_the_form_in_and_saves_nothing(signed_in, planted, kept):
    page = signed_in.get("/harvests/new").text
    assert 'accept=".txt" data-fills="/harvests/fill"' in page
    assert f'{notebook.HOW} <a href="{notebook.SITE}">Open Notebook</a>' in page
    form = as_sent(page, "/harvests")
    answer = fill(signed_in, "/harvests/fill",
                  {**form, "what": "Beans", "picked": "2026-07-09"}, b"Peas, 2.5")
    assert answer.status_code == 200
    assert "Filled in from Notebook. Check it, then save." in said(answer)
    # What the file says goes over what was typed, and what it doesn't say stays.
    again = as_sent(answer.text, "/harvests")
    assert (again["what"], again["picked"], again["kilos"]) == ("Peas", "2026-07-09", "2.5")
    assert kept() == []
    assert signed_in.post("/harvests", data=again).status_code == 303
    assert kept() == [("Peas", dt.date(2026, 7, 9), Decimal("2.50"))]


def test_one_being_changed_is_filled_in_on_its_own_page(signed_in, planted, kept, one):
    page = signed_in.get(f"/harvests/{one}").text
    assert f'data-fills="/harvests/{one}/fill"' in page
    answer = fill(signed_in, f"/harvests/{one}/fill", as_sent(page, f"/harvests/{one}"),
                  b"Peas, 2.5")
    assert "<h1>Beans</h1>" in answer.text, "still the page for the one being changed"
    again = as_sent(answer.text, f"/harvests/{one}")
    assert (again["what"], again["kilos"]) == ("Peas", "2.5")
    assert kept() == [("Beans", dt.date(2026, 7, 1), Decimal("1234.50"))]
    assert fill(signed_in, "/harvests/999/fill", again, b"Peas, 2.5").status_code == 404


@pytest.mark.parametrize("page, why", [
    # By what reads the file, and by the list itself.
    (b"nothing of the kind", "That isn't a page from Notebook."),
    (b"Peas, " + b"2" * notebook.LARGEST, "That isn't a page from Notebook."),
    (b"", "That isn't a page from Notebook."),
    (b"Figs, 2", "There is no bed of Figs")])
def test_a_file_that_will_not_do_leaves_what_was_typed(signed_in, planted, page, why):
    form = {**as_sent(signed_in.get("/harvests/new").text, "/harvests"),
            "what": "Beans", "kilos": "a few"}
    answer = fill(signed_in, "/harvests/fill", form, page)
    assert (answer.status_code, alert(answer)) == (400, why)
    again = as_sent(answer.text, "/harvests")
    assert (again["what"], again["kilos"]) == ("Beans", "a few")


def test_no_more_of_a_file_is_read_than_one_could_need(signed_in, planted, monkeypatch):
    asked = []
    monkeypatch.setattr(notebook, "read", lambda data: asked.append(len(data)) or ("Peas", "1"))
    form = as_sent(signed_in.get("/harvests/new").text, "/harvests")
    fill(signed_in, "/harvests/fill", form, b"x" * 5000)
    assert asked == [notebook.LARGEST + 1]


def test_a_list_with_no_such_file_has_no_address_for_one():
    def addresses(kind: type) -> list[str]:
        shell = SimpleNamespace(app=FastAPI())
        keep(shell, kind())
        return [route.path for route in all_routes(shell.app) if route.path.endswith("/fill")]

    assert addresses(Harvests) == ["/harvests/fill", "/harvests/{row_id}/fill"]
    assert addresses(type("Plain", (Harvests,), {"fills_from": None})) == []


def test_a_form_can_carry_a_file(signed_in, kept, monkeypatch):
    """One that doesn't say so sends a file's name, nothing in it, and no complaint."""
    page = signed_in.get("/").text
    for where in (page, signed_in.get("/harvests/new").text):
        [form] = re.findall(r'<form [^>]*action="/harvests">', where)
        assert 'enctype="multipart/form-data"' in form
    came, add = [], Harvests.add

    def with_a_photo(self, db, form, given):
        came.append((form["file"].filename, form["file"].file.read()))
        return add(self, db, form, given)

    monkeypatch.setattr(Harvests, "add", with_a_photo)
    typed = {**as_sent(page, "/harvests"), "what": "Peas", "kilos": "2.5"}
    answer = signed_in.post("/harvests", data=typed, files={"file": ("peas.jpg", b"a photo")})
    assert (answer.status_code, came) == (303, [("peas.jpg", b"a photo")])
    assert kept() == [("Peas", dt.date(2026, 7, 1), Decimal("2.50"))]


def test_a_nul_is_refused_in_a_form_that_can_carry_a_file(signed_in, one, kept):
    """The edge lets one of those through, because a file is bytes. Stored, SQLite keeps
    a NUL and Postgres answers with a fault."""
    before = kept()
    for address in ("/harvests", f"/harvests/{one}"):
        page = signed_in.get("/" if address == "/harvests" else address).text
        typed = {**as_sent(page, address), "what": "Pe\x00as", "kilos": "2.5"}
        beside = {name: (None, text) for name, text in typed.items()}
        for sent in (beside, {**beside, "file": ("peas.jpg", b"a photo")}):
            answer = signed_in.post(address, files=sent)
            assert (answer.status_code, kept()) == (400, before)
            assert "contain a NUL character." in answer.text
        # And back to a form that says what it was, for the one that fills it in.
        answer = signed_in.post(f"{address}/fill", data=typed,
                                files={"file": ("page.txt", b"Beans 3")})
        assert (answer.status_code, kept()) == (400, before)
        assert "contain a NUL character." in answer.text


def test_the_tiles_say_which_way_without_relying_on_colour(signed_in, one):
    page = signed_in.get("/")
    assert '<div class="tile up">' in page.text
    assert "Picked ▲1234.50 kg this year Beds 2" in said(page)
