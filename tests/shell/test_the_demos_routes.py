"""The demo, tested as an app tests itself: the shared walks over its routes."""

from __future__ import annotations

import datetime as dt

from demo.main import shell
from demo.models import Bed, Harvest

from appcore.shell.testing.walk import Walk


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
test_hostile_input_breaks_nothing = WALK.hostile()
test_no_page_has_a_layout_fault = WALK.layout()
