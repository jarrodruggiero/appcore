"""The words an app gives the shell, and what the shell makes of them."""

from __future__ import annotations

import pytest

from appcore.shell import Words


@pytest.mark.parametrize("count, word, said", [
    (1, "trade", "1 trade"), (2, "trade", "2 trades"), (0, "row", "0 rows"),
    ("3", "duplicate", "3 duplicates"),
])
def test_a_count_agrees_with_its_noun(app_shell, count, word, said):
    assert app_shell.templates.env.filters["plural"](count, word) == said


def test_a_noun_says_the_rest():
    words = Words("garden")
    assert (words.tenants, words.Tenant, words.Tenants) == ("gardens", "Garden", "Gardens")
    assert (words.param, words.collection) == ("garden", "gardens")


def test_every_role_has_a_name_and_says_what_it_does():
    words = Words("garden", member="adds beds")
    assert set(words.role_labels) == set(words.role_blurbs) == {"owner", "member", "viewer"}
    assert words.role_labels["owner"] == "Garden admin"
    assert words.role_blurbs["member"] == "adds beds"
