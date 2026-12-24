"""A list, through the demo's harvests: added, changed, refused and taken away."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from demo.models import Harvest
from sqlalchemy import select

from appcore.shell.testing import as_sent, reading


@pytest.fixture
def one(people, session_factory):
    with reading(session_factory, people.tenant) as db:
        row = Harvest(what="Beans", picked=dt.date(2026, 7, 1), kilos=Decimal("1234.50"))
        db.add(row)
        db.commit()
        return row.id


def kept(session_factory, tenant) -> list[tuple]:
    with reading(session_factory, tenant) as db:
        return [(row.what, row.picked, row.kilos)
                for row in db.scalars(select(Harvest).order_by(Harvest.id))]


def test_adding_from_the_page_that_lists_them(signed_in, people, session_factory):
    page = signed_in.get("/").text
    assert 'href="/harvests/new" data-opens="add-harvests">Add a harvest</a>' in page
    assert '<dialog id="add-harvests">' in page
    form = as_sent(page, "/harvests")
    assert form["picked"] == "2026-07-01", "it starts as `boxes` has it"
    answer = signed_in.post("/harvests", data={**form, "what": "Peas", "kilos": "2.5"})
    assert (answer.status_code, answer.headers["location"]) == (303, "/")
    assert kept(session_factory, people.tenant) == [
        ("Peas", dt.date(2026, 7, 1), Decimal("2.50"))]
    # The same form again: a double click, or the back button.
    assert signed_in.post("/harvests", data={**form, "what": "Peas"}).status_code == 303
    assert len(kept(session_factory, people.tenant)) == 1


def test_what_was_typed_comes_back_with_the_reason(signed_in, people, session_factory):
    form = as_sent(signed_in.get("/harvests/new").text, "/harvests")
    answer = signed_in.post("/harvests", data={**form, "what": "Peas", "kilos": "a few"})
    assert answer.status_code == 400
    assert "Kilos: &#39;a few&#39; is not a number" in answer.text
    again = as_sent(answer.text, "/harvests")
    assert (again["what"], again["kilos"]) == ("Peas", "a few")
    assert kept(session_factory, people.tenant) == []
    # And the corrected form is not taken for a repeat of the refused one.
    corrected = {**again, "submission": form["submission"], "kilos": "3"}
    assert signed_in.post("/harvests", data=corrected).status_code == 303
    assert len(kept(session_factory, people.tenant)) == 1


def test_changing_one(signed_in, people, session_factory, one):
    page = signed_in.get(f"/harvests/{one}").text
    assert "<h1>Beans</h1>" in page and "&larr; Garden</a>" in page
    form = as_sent(page, f"/harvests/{one}")
    assert (form["what"], form["picked"], form["kilos"]) == ("Beans", "2026-07-01", "1,234.50")
    refused = signed_in.post(f"/harvests/{one}", data={**form, "what": ""})
    assert refused.status_code == 400 and "What is needed" in refused.text
    assert "<h1>Beans</h1>" in refused.text, "still the page for the one being changed"
    assert signed_in.post(f"/harvests/{one}", data={**form, "what": "Broad beans"}).status_code == 303
    assert kept(session_factory, people.tenant) == [
        ("Broad beans", dt.date(2026, 7, 1), Decimal("1234.50"))]


def test_taking_one_away_asks_first(signed_in, people, session_factory, one):
    page = signed_in.get(f"/harvests/{one}").text
    assert 'data-confirm="Remove Beans?"' in page
    assert 'form="removerow" class="danger apart">Remove</button>' in page
    assert signed_in.submit(f"/harvests/{one}/remove").status_code == 303
    assert kept(session_factory, people.tenant) == []
    assert signed_in.get(f"/harvests/{one}").status_code == 404


def test_one_that_cannot_be_removed_is_not_offered_it(signed_in, people, session_factory, one):
    with reading(session_factory, people.tenant) as db:
        db.get(Harvest, one).what = "Weeds"
        db.commit()
    page = signed_in.get(f"/harvests/{one}").text
    assert "removerow" not in page
    assert signed_in.submit(f"/harvests/{one}/remove").status_code == 400
    assert len(kept(session_factory, people.tenant)) == 1


def test_somebody_elses_is_not_found(signed_in, session_factory, people, one):
    with reading(session_factory, people.elsewhere) as db:
        theirs = Harvest(what="Figs", picked=dt.date(2026, 7, 1))
        db.add(theirs)
        db.commit()
        theirs = theirs.id
    assert signed_in.get(f"/harvests/{theirs}").status_code == 404
    assert signed_in.submit(f"/harvests/{theirs}", what="Mine").status_code == 404
    assert signed_in.submit(f"/harvests/{theirs}/remove").status_code == 404
    assert [row[0] for row in kept(session_factory, people.elsewhere)] == ["Figs"]


def test_the_tiles_say_which_way_without_relying_on_colour(signed_in, one):
    page = signed_in.get("/").text
    assert '<div class="tile up">' in page and "▲" in page
    assert "1234.50 kg" in page
