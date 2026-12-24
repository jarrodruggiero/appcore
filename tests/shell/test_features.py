"""Switching a feature off: hidden everywhere, refused by address, nothing deleted."""

from __future__ import annotations

import pytest
from demo.main import shell as demo
from factories import make_login

from appcore.shell.features import Feature, Features
from appcore.shell.settings import FeatureSettings

HTML = {"accept": "text/html"}


@pytest.fixture
def off(shell, client, session_factory):
    make_login(client, session_factory)
    shell.settings.features.compost = False
    return client


def test_the_page_and_its_nav_entry_are_there_by_default(client, session_factory):
    make_login(client, session_factory)
    assert 'href="/compost"' in client.get("/", headers=HTML).text
    assert client.get("/compost", headers=HTML).status_code == 200


def test_off_hides_the_entry_and_refuses_the_address(off):
    assert 'href="/compost"' not in off.get("/", headers=HTML).text
    refused = off.get("/compost", headers=HTML)
    # Gone, not missing: "not found" would send somebody hunting for a typo.
    assert refused.status_code == 410
    assert "Compost is switched off" in refused.text
    assert "text/plain" in off.get("/compost/heap").headers["content-type"]


def test_a_write_is_refused_as_well(off):
    assert off.post("/compost/turn", headers=HTML).status_code == 410


def test_it_is_not_offered_to_hide_what_cannot_appear(off, shell):
    assert [item.key for item in shell.nav_for_hiding()] == ["home"]


def test_a_feature_owns_its_paths_and_not_lookalikes():
    assert demo.features.owning("/compost").key == "compost"
    assert demo.features.owning("/compost/heap").key == "compost"
    assert demo.features.owning("/composting") is None


def test_an_undeclared_key_counts_as_on():
    assert demo.features.enabled("nothing of the kind") is True


def test_a_feature_with_no_setting_is_a_mistake_at_startup():
    class Settings:
        features = FeatureSettings()

    with pytest.raises(ValueError, match="no setting under features"):
        Features([Feature(key="heap", name="Heap", blurb="")], Settings())


def test_every_feature_is_on_the_settings_page_by_its_own_name():
    option = demo.config.by_name["features.compost"]
    assert (option.label, option.blurb) == ("Compost", "A heap to keep an eye on.")
