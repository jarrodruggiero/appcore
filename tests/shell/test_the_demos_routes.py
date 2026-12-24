"""The demo, tested as an app tests itself: the shared walks over its routes."""

from __future__ import annotations

from demo.main import shell
from demo.models import Bed

from appcore.shell.testing.walk import Walk


def furnish(db, tenant_id):
    bed = Bed(name="north")
    db.add(bed)
    db.flush()
    return {"bed_id": bed.id}


WALK = Walk(shell, furnish=furnish, files={"/beds/import": ("beds.txt", b"east\nwest\n")})

test_every_page_opens = WALK.pages()
test_a_viewer_changes_nothing = WALK.viewers()
test_a_viewer_is_offered_nothing_they_would_be_refused = WALK.offers()
test_nothing_is_written_without_the_token = WALK.tokens()
test_hostile_input_breaks_nothing = WALK.hostile()
test_no_page_has_a_layout_fault = WALK.layout()
