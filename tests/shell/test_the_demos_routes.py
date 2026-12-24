"""The demo, tested as an app tests itself: the shared walks over its routes."""

from __future__ import annotations

import datetime as dt

from demo.main import shell
from demo.models import Bed, Harvest

from appcore.shell.testing.walk import Walk, fields_in, kept_columns, unpublished


def furnish(db, tenant_id):
    bed, picked = Bed(name="north"), Harvest(what="Beans", picked=dt.date(2026, 7, 1))
    db.add_all([bed, picked])
    db.flush()
    return {"bed_id": bed.id, "/harvests": picked.id}


WALK = Walk(shell, furnish=furnish, files={"/beds/import": ("beds.txt", b"east\nwest\n")},
            values={"picked": "2026-07-02", "kilos": "1.5"})

test_every_page_opens = WALK.pages()
test_a_viewer_changes_nothing = WALK.viewers()
test_a_viewer_is_offered_nothing_they_would_be_refused = WALK.offers()
test_nothing_is_written_without_the_token = WALK.tokens()
test_what_is_kept_is_published_or_says_why_not = WALK.published(
    {"bed.name": "beds"}, {
        "bed.id": "A surrogate key, and nothing here takes one back.",
        "garden.climate": "Shown on the admin page, and of no use to a program.",
        "harvest": "Kept to show a list that somebody edits by hand.",
        "plant": "The catalogue, which is the same for every garden.",
        "planting": "Which plant is in which garden: nothing asks for it yet.",
        "seedling": "Another app's figures, which are that app's to publish."})
test_hostile_input_breaks_nothing = WALK.hostile()
test_no_page_has_a_layout_fault = WALK.layout()


def test_what_an_app_keeps_is_its_own_and_not_the_shells():
    kept = kept_columns()
    assert {"bed.name", "plant.name", "garden.climate"} <= kept
    assert not {"garden.name", "user.email", "link.key", "bed.garden_id"} & kept


def test_every_way_the_two_can_disagree_is_found():
    seen = fields_in({"beds": [{"name": "north", "size": {"m": 1}}]})
    assert seen == {"beds", "beds[].name", "beds[].size", "beds[].size.m"}
    kept, why = {"bed.name", "bed.size", "plant.id"}, "The same for every garden there is."
    right = {"bed.name": "beds[].name", "bed.size": "beds[].size.m"}
    assert unpublished(kept, seen, right, {"plant": why}) == []
    assert unpublished(kept | {"bed.soil"}, seen, right, {"plant": why}) == [
        "bed.soil: say where it is published, or why it is withheld"]
    assert unpublished(kept, seen, {**right, "bed.name": "beds[].title"}, {"plant": why}) == [
        "bed.name: the API has no beds[].title"]
    assert unpublished(kept, seen, right, {"plant": why, "bed.name": why}) == [
        "bed.name: published and withheld"]
    assert unpublished(kept, seen, {**right, "bed.colour": "beds"}, {"plant": why}) == [
        "bed.colour: no such column any more"]
    assert unpublished(kept, seen, right, {"plant": "internal"}) == [
        "plant: say why, and not what"]
