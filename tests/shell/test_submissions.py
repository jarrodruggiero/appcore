"""One thing made per form, however many times the button is pressed.

Pressing Save again while the first press is still being answered used to record
it twice. A form that creates something carries an id minted when it is rendered:
the first POST claims it, and a repeat gets the first one's answer.
"""

from __future__ import annotations

import asyncio
import re

import pytest
from demo.models import Bed
from factories import make_login, reading, session_csrf
from sqlalchemy import select

from appcore.shell import submissions

HTML = {"accept": "text/html"}


@pytest.fixture
def form(client, session_factory):
    make_login(client, session_factory)

    def fresh() -> str:
        page = client.get("/", headers=HTML).text
        return re.search(r'name="submission" value="([^"]+)"', page).group(1)

    return fresh


def _save(client, session_factory, submission, name="north"):
    return client.post("/beds", headers=HTML, follow_redirects=False, data={
        "_csrf": session_csrf(session_factory), "name": name, "submission": submission})


def _beds(session_factory) -> int:
    with reading(session_factory) as db:
        return len(db.scalars(select(Bed)).all())


def test_each_rendering_gets_its_own_id(form):
    first, second = form(), form()
    assert first != second
    assert submissions.valid(first) and submissions.valid(second)


def test_pressing_twice_makes_one(client, session_factory, form):
    submission = form()
    first = _save(client, session_factory, submission)
    second = _save(client, session_factory, submission)

    assert first.status_code == second.status_code == 303
    assert second.headers["location"] == first.headers["location"] == "/"
    assert _beds(session_factory) == 1


def test_a_refused_one_can_be_corrected_on_the_same_form(client, session_factory, form):
    """The id is spent by the thing made, not by the attempt."""
    submission = form()
    assert _save(client, session_factory, submission, name="  ").status_code == 400
    assert _save(client, session_factory, submission).status_code == 303
    assert _beds(session_factory) == 1


def test_two_forms_make_two(client, session_factory, form):
    _save(client, session_factory, form())
    _save(client, session_factory, form())
    assert _beds(session_factory) == 2


@pytest.mark.parametrize("submission", ["", "x" * 5000, "not an id", "İ" * 40])
def test_an_id_that_is_not_one_is_ignored(client, session_factory, form, submission):
    """Without a usable id the save is unguarded, and must still work."""
    assert _save(client, session_factory, submission).status_code == 303
    assert _beds(session_factory) == 1
    assert submission not in submissions._claims


def test_a_repeat_during_a_slow_save_waits_for_its_answer():
    async def scenario():
        token = submissions.mint()
        assert await submissions.claim(token) is None          # the first: go ahead
        repeat = asyncio.ensure_future(submissions.claim(token, wait=2.0))
        await asyncio.sleep(0.05)
        assert not repeat.done(), "the repeat should wait for the first"
        submissions.finish(token, "/beds/1")
        return await repeat
    assert asyncio.run(scenario()) == "/beds/1"


def test_a_repeat_after_a_failed_save_may_try_again():
    async def scenario():
        token = submissions.mint()
        assert await submissions.claim(token) is None
        submissions.release(token)
        return await submissions.claim(token)
    assert asyncio.run(scenario()) is None
