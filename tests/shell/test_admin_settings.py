"""The admin settings page, and the config file it edits.

Two behaviours matter more than the form itself. A read-only configuration file
is a *normal* deployment (a ConfigMap, a read-only mount, a baked image), so the
page has to stay useful and explain itself rather than failing at the point of
saving. And a save must keep the file's comments — they are what makes the file
editable by hand, and stripping them on the first save would be a poor trade.
"""

from __future__ import annotations

import datetime as dt
import os
import stat
from pathlib import Path

import pytest
from demo.main import shell as demo
from demo.settings import DemoSettings

from appcore.shell import configfile, lifecycle
from appcore.shell.testing import as_sent, said

HTML = {"accept": "text/html"}

DOCUMENTED = """\
# The application's configuration. Every option is documented here.
app_name: garden

# Every date decision is made in this zone.
timezone: Australia/Melbourne

watering:
  hour: 18       # after the heat of the day
  minute: 30

auth:
  session_ttl_days: 30
  rate_limit:
    max_attempts: 8   # per email and address
"""


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    """A real config file on disk, pointed at by the module under test."""
    path = tmp_path / "config.yaml"
    path.write_text(DOCUMENTED, encoding="utf-8")
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(path))
    return path


# --------------------------------------------------------------------------- #
# Can we write it?
# --------------------------------------------------------------------------- #

def test_a_normal_file_is_writable(config_file):
    assert configfile.writability().writable is True


def test_a_missing_file_is_reported_rather_than_crashing(tmp_path, monkeypatch):
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(tmp_path / "absent.yaml"))

    state = configfile.writability()

    assert state.writable is False
    assert "No configuration file" in state.reason


def test_a_read_only_directory_is_detected(config_file, monkeypatch):
    """The ConfigMap case: saving replaces the file through a neighbouring
    temporary file, so an unwritable directory means no save is possible even
    when the file's own bits look fine."""
    directory = config_file.parent
    original = stat.S_IMODE(os.stat(directory).st_mode)
    os.chmod(directory, 0o500)   # r-x: readable, not writable
    try:
        state = configfile.writability()
    finally:
        os.chmod(directory, original)

    assert state.writable is False
    assert "read-only" in state.reason
    # The explanation has to name the shapes this actually happens in, or an
    # administrator is left guessing at their own deployment.
    assert "ConfigMap" in state.reason
    assert str(config_file) in state.reason


def test_the_read_only_explanation_says_what_to_do_instead(config_file, monkeypatch):
    directory = config_file.parent
    original = stat.S_IMODE(os.stat(directory).st_mode)
    os.chmod(directory, 0o500)
    try:
        reason = configfile.writability().reason
    finally:
        os.chmod(directory, original)

    assert "restart" in reason.lower()


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def test_saving_keeps_every_comment(config_file):
    """The whole point of a documented config file is that it survives being
    written to. A plain YAML dump would strip all of this."""
    demo.config.save({"watering.hour": 9})

    written = config_file.read_text(encoding="utf-8")
    assert "# The application's configuration. Every option is documented here." in written
    assert "# Every date decision is made in this zone." in written
    assert "# after the heat of the day" in written
    assert "# per email and address" in written


def test_saving_changes_only_what_was_given(config_file):
    demo.config.save({"watering.hour": 9})

    data = configfile.load()
    assert data["watering"]["hour"] == 9
    assert data["watering"]["minute"] == 30          # untouched
    assert data["auth"]["session_ttl_days"] == 30      # untouched
    assert data["timezone"] == "Australia/Melbourne"   # untouched


def test_a_nested_value_can_be_written(config_file):
    demo.config.save({"auth.rate_limit.max_attempts": 4})

    assert configfile.load()["auth"]["rate_limit"]["max_attempts"] == 4


def test_a_key_absent_from_the_file_is_created(config_file):
    # `maintenance` is not in this file at all.
    demo.config.save({"maintenance.enabled": False})

    assert configfile.load()["maintenance"]["enabled"] is False


def test_a_date_is_written_as_a_plain_string(config_file):
    demo.config.save({"watering.since": dt.date(2015, 6, 1)})

    assert "2015-06-01" in config_file.read_text(encoding="utf-8")
    assert str(configfile.load()["watering"]["since"]) == "2015-06-01"


def test_the_file_is_replaced_atomically(config_file):
    """No half-written config if the process dies mid-save, and no temporary
    file left behind afterwards."""
    demo.config.save({"watering.hour": 7})

    leftovers = [p.name for p in config_file.parent.iterdir() if p.name != "config.yaml"]
    assert leftovers == []


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #

def option(name: str) -> configfile.Option:
    return demo.config.by_name[name]


def test_a_bad_timezone_is_refused_with_a_usable_message():
    with pytest.raises(ValueError, match="not a known timezone"):
        configfile.coerce(option("timezone"), "Australia/Nowhere")


def test_a_timezone_too_long_for_the_filesystem_is_refused_the_same_way():
    """ZoneInfo looks the name up as a file, so one too long is an OSError
    rather than not-found, and it was a 500 from the settings page."""
    with pytest.raises(ValueError, match="not a known timezone"):
        configfile.coerce(option("timezone"), "x" * 5000)


def test_a_good_timezone_passes():
    assert configfile.coerce(option("timezone"), "Europe/Dublin") == "Europe/Dublin"


@pytest.mark.parametrize("raw", ["not-a-number", "", "9.5"])
def test_a_non_integer_is_refused(raw):
    with pytest.raises(ValueError, match="whole number"):
        configfile.coerce(option("watering.hour"), raw)


@pytest.mark.parametrize("raw,message", [("24", "at most"), ("-1", "at least")])
def test_an_out_of_range_integer_is_refused(raw, message):
    with pytest.raises(ValueError, match=message):
        configfile.coerce(option("watering.hour"), raw)


def test_a_checkbox_is_read_as_a_boolean():
    assert configfile.coerce(option("auth.cookie_secure"), "on") is True
    assert configfile.coerce(option("auth.cookie_secure"), "") is False


def test_an_unknown_choice_is_refused():
    with pytest.raises(ValueError, match="must be one of"):
        configfile.coerce(option("log_level"), "CHATTY")


@pytest.mark.parametrize("raw", [
    "nursery.example.test", "nursery:8000", "ftp://nursery.example.test", "http://", "http://:8000",
    "http://nursery.example.test:port", "http://nursery.example.test:99999", "http://[2001:db8::1",
    "http://nursery.example.test?shop=1", "http://nursery.example.test/?",
    "http://nursery.example.test/#shops",
    # Every administrator is shown what is in this box.
    "http://somebody@nursery.example.test", "http://:a-password@nursery.example.test",
])
def test_an_address_nothing_could_be_asked_at_is_refused(raw):
    with pytest.raises(ValueError, match="Nursery address must be a web address, such as"):
        configfile.coerce(option("links.nursery"), raw)


@pytest.mark.parametrize("raw, kept", [
    ("http://192.0.2.10:8000", "http://192.0.2.10:8000"),
    (" http://192.0.2.10:8000/ ", "http://192.0.2.10:8000"),
    ("https://example.test/nursery/", "https://example.test/nursery"),
    ("http://[2001:db8::1]:8000", "http://[2001:db8::1]:8000"),
    ("", None),
])
def test_an_address_is_kept_as_it_will_be_used(raw, kept):
    assert configfile.coerce(option("links.nursery"), raw) == kept


def test_a_malformed_date_is_refused():
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        configfile.coerce(option("watering.since"), "01/06/2015")


# --------------------------------------------------------------------------- #
# What the page shows
# --------------------------------------------------------------------------- #

def test_an_environment_override_is_detected(monkeypatch):
    """Saving the file would change nothing an environment variable already
    decides, and the page says so rather than implying a save took effect."""
    monkeypatch.setenv("APP_AUTH__RATE_LIMIT__MAX_ATTEMPTS", "9")

    assert configfile.overridden_by_environment(option("auth.rate_limit.max_attempts"))
    assert not configfile.overridden_by_environment(option("watering.hour"))


def test_effective_values_come_from_the_running_settings():
    settings = DemoSettings()

    # tests/config.test.yaml sets 3; the field default is 8.
    assert configfile.effective(settings, option("auth.rate_limit.max_attempts")) == 3


def test_applying_live_updates_the_running_settings_and_the_clock():
    from appcore.shell import clock

    settings = DemoSettings()
    try:
        pending = demo.config.apply_live(settings, {
            "timezone": "Europe/Dublin",
            "auth.rate_limit.max_attempts": 7,
        })

        assert settings.timezone == "Europe/Dublin"
        assert settings.auth.rate_limit.max_attempts == 7
        assert str(clock.zone()) == "Europe/Dublin"
        assert pending == []   # neither of those needs a restart
    finally:
        clock.configure("Australia/Melbourne")


def test_settings_needing_a_restart_are_reported_as_such():
    settings = DemoSettings()
    try:
        pending = demo.config.apply_live(settings, {"log_level": "DEBUG"})

        # Logging is configured once at startup, so the value is stored but
        # will not change what is written until the app restarts. Saying
        # "saved" without saying that would be a lie.
        assert pending == ["Log level"]
    finally:
        clock_reset = __import__("appcore.shell.clock", fromlist=["clock"])
        clock_reset.configure("Australia/Melbourne")


def test_every_option_resolves_against_the_real_settings_object():
    """A typo in an option's path would render an empty field and silently
    write to the wrong key — so every declared path is walked."""
    settings = DemoSettings()

    for opt in demo.config.options:
        configfile.effective(settings, opt)   # raises AttributeError if wrong


# --------------------------------------------------------------------------- #
# The page itself
# --------------------------------------------------------------------------- #

def test_an_admin_sees_the_settings_page(client, session_factory):
    from factories import make_login

    make_login(client, session_factory, admin=True)

    page = client.get("/admin/settings", headers={"accept": "text/html"})

    assert page.status_code == 200
    assert "Timezone" in page.text
    assert "Failed sign-ins allowed" in page.text


def test_a_non_admin_cannot_reach_it(client, session_factory):
    from factories import make_login

    make_login(client, session_factory, admin=False)

    assert client.get("/admin/settings",
                      headers={"accept": "text/html"}).status_code == 403


def test_a_read_only_deployment_shows_the_values_but_no_save_button(client, session_factory,
                                                                   monkeypatch, tmp_path):
    """Read-only is normal, so the page must still be worth opening: every
    value visible, the reason stated, and nothing offering to save."""
    from factories import make_login

    # Its own directory: tmp_path also holds this test's database, and making
    # that read-only would break the app rather than just the config file.
    conf_dir = tmp_path / "config"
    conf_dir.mkdir()
    path = conf_dir / "config.yaml"
    path.write_text(DOCUMENTED, encoding="utf-8")
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(path))
    make_login(client, session_factory, admin=True)
    original = stat.S_IMODE(os.stat(conf_dir).st_mode)
    os.chmod(conf_dir, 0o500)
    try:
        page = client.get("/admin/settings", headers={"accept": "text/html"})
    finally:
        os.chmod(conf_dir, original)

    assert page.status_code == 200
    assert "read here but not changed" in page.text
    assert "ConfigMap" in page.text
    assert "disabled" in page.text          # the controls are greyed out
    assert "Save settings" not in page.text  # and there is nothing to press
    assert "Australia/Melbourne" in page.text  # …but the values are all there


def test_saving_through_a_read_only_file_is_refused(client, session_factory,
                                                    monkeypatch, tmp_path):
    """The page hides the controls, so a POST arriving anyway is refused rather
    than raising an unhandled write error."""
    from factories import make_login, session_csrf

    conf_dir = tmp_path / "config"
    conf_dir.mkdir()
    path = conf_dir / "config.yaml"
    path.write_text(DOCUMENTED, encoding="utf-8")
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(path))
    make_login(client, session_factory, admin=True)
    csrf = session_csrf(session_factory)
    original = stat.S_IMODE(os.stat(conf_dir).st_mode)
    os.chmod(conf_dir, 0o500)
    try:
        resp = client.post("/admin/settings",
                           data={"timezone": "Europe/Dublin", "_csrf": csrf},
                           headers={"accept": "text/html"})
    finally:
        os.chmod(conf_dir, original)

    assert resp.status_code == 409


# --------------------------------------------------------------------------- #
# Restarting
# --------------------------------------------------------------------------- #

def test_kubernetes_is_recognised_as_certain_to_restart(monkeypatch):
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.96.0.1")

    state = lifecycle.supervision()

    assert (state.restarts, state.certain) == (True, True)
    assert state.platform == "Kubernetes"


def test_a_container_is_recognised_but_only_probably(monkeypatch, tmp_path):
    """Nothing inside a container can see whether it was given a restart
    policy, so the wording must not promise one."""
    monkeypatch.delenv("KUBERNETES_SERVICE_HOST", raising=False)
    monkeypatch.setattr(lifecycle, "_in_container", lambda: True)

    state = lifecycle.supervision()

    assert state.restarts is True
    assert state.certain is False          # inferred, not known
    assert "restart policy" in state.detail


def test_a_plain_process_is_told_it_will_not_come_back(monkeypatch):
    monkeypatch.delenv("KUBERNETES_SERVICE_HOST", raising=False)
    monkeypatch.setattr(lifecycle, "_in_container", lambda: False)

    state = lifecycle.supervision()

    assert state.restarts is False
    assert "start it yourself" in state.detail


def test_the_restart_button_asks_the_process_to_stop(client, session_factory, monkeypatch):
    from factories import make_login, session_csrf

    asked = []
    monkeypatch.setattr(lifecycle, "request_stop", lambda reason: asked.append(reason))
    make_login(client, session_factory, admin=True)

    resp = client.post("/admin/settings/restart",
                       data={"_csrf": session_csrf(session_factory)},
                       headers={"accept": "text/html"})

    assert resp.status_code == 200
    assert len(asked) == 1
    assert "Restarting" in resp.text


def test_a_non_admin_cannot_restart_the_application(client, session_factory, monkeypatch):
    from factories import make_login, session_csrf

    asked = []
    monkeypatch.setattr(lifecycle, "request_stop", lambda reason: asked.append(reason))
    make_login(client, session_factory, admin=False)

    resp = client.post("/admin/settings/restart",
                       data={"_csrf": session_csrf(session_factory)},
                       headers={"accept": "text/html"})

    assert resp.status_code == 403
    assert asked == []


def test_restarting_needs_the_csrf_token(client, session_factory, monkeypatch):
    from factories import make_login

    asked = []
    monkeypatch.setattr(lifecycle, "request_stop", lambda reason: asked.append(reason))
    make_login(client, session_factory, admin=True)

    assert client.post("/admin/settings/restart").status_code == 403
    assert asked == []


def test_save_and_restart_does_both(client, session_factory, monkeypatch, tmp_path):
    """The point of the combined button: a setting that only applies at startup
    should not need two visits to take effect."""
    from factories import make_login, session_csrf

    conf_dir = tmp_path / "config"
    conf_dir.mkdir()
    path = conf_dir / "config.yaml"
    path.write_text(DOCUMENTED, encoding="utf-8")
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(path))
    asked = []
    monkeypatch.setattr(lifecycle, "request_stop", lambda reason: asked.append(reason))
    make_login(client, session_factory, admin=True)

    resp = client.post("/admin/settings",
                       data={"watering.hour": "7", "restart": "1",
                             "_csrf": session_csrf(session_factory)},
                       headers={"accept": "text/html"})

    assert resp.status_code == 200
    assert "Settings saved" in resp.text
    assert len(asked) == 1                              # …and it restarted
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(path))
    assert configfile.load()["watering"]["hour"] == 7  # …having saved first


def test_saving_without_the_restart_flag_does_not_restart(client, session_factory,
                                                          monkeypatch, tmp_path):
    from factories import make_login, session_csrf

    conf_dir = tmp_path / "config"
    conf_dir.mkdir()
    path = conf_dir / "config.yaml"
    path.write_text(DOCUMENTED, encoding="utf-8")
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(path))
    asked = []
    monkeypatch.setattr(lifecycle, "request_stop", lambda reason: asked.append(reason))
    make_login(client, session_factory, admin=True)

    client.post("/admin/settings",
                data={"watering.hour": "7", "_csrf": session_csrf(session_factory)},
                headers={"accept": "text/html"})

    assert asked == []


def test_restart_is_offered_even_when_the_config_is_read_only(client, session_factory,
                                                              monkeypatch, tmp_path):
    """A read-only config file is exactly the deployment where changes arrive
    from outside — so that is when a restart is most useful, not least."""
    from factories import make_login

    conf_dir = tmp_path / "config"
    conf_dir.mkdir()
    path = conf_dir / "config.yaml"
    path.write_text(DOCUMENTED, encoding="utf-8")
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(path))
    make_login(client, session_factory, admin=True)
    original = stat.S_IMODE(os.stat(conf_dir).st_mode)
    os.chmod(conf_dir, 0o500)
    try:
        page = client.get("/admin/settings", headers={"accept": "text/html"})
    finally:
        os.chmod(conf_dir, original)

    assert "Save settings" not in page.text   # nothing to save
    assert "Restart now" in page.text         # but restarting still makes sense


# --------------------------------------------------------------------------- #
# Saving the page as it is drawn
# --------------------------------------------------------------------------- #
# The tests above post the one field they are about. A browser posts every
# field on the page, so a save of one thing must not write down the rest.

def _as_sent(page: str) -> dict:
    """What a browser submits for the settings form as drawn: every field,
    a checkbox only when ticked, a list as its text."""
    return as_sent(page, "/admin/settings")


@pytest.fixture
def live_settings(monkeypatch, tmp_path):
    """The running settings and the clock, put back afterwards: a save
    applies every value to both."""
    from demo import main as main_mod

    from appcore.shell import clock

    conf_dir = tmp_path / "config"
    conf_dir.mkdir()
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(conf_dir / "config.yaml"))
    monkeypatch.setattr(lifecycle, "request_stop", lambda reason: None)
    live = main_mod.settings
    before = live.model_copy(deep=True)
    yield live, conf_dir / "config.yaml"
    for name in type(live).model_fields:
        setattr(live, name, getattr(before, name))
    clock.configure(before.timezone)


def test_saving_one_setting_leaves_the_others_as_they_were(client, session_factory,
                                                           live_settings):
    from factories import make_login

    live, path = live_settings
    path.write_text(DOCUMENTED, encoding="utf-8")
    make_login(client, session_factory, admin=True)
    before = {o.name: configfile.effective(live, o) for o in demo.config.options}

    _save_as_drawn(client, {"auth.session_ttl_days": "14"})

    after = {o.name: configfile.effective(live, o) for o in demo.config.options}
    assert after == {**before, "auth.session_ttl_days": 14}


def test_only_what_was_changed_is_written_down(client, session_factory, live_settings):
    """In the file a default is a comment and a line is a decision. A save that wrote
    the whole page pinned every default of the day, and kept what the environment says
    after the environment stopped saying it."""
    from factories import make_login

    live, path = live_settings
    path.write_text(DOCUMENTED, encoding="utf-8")
    make_login(client, session_factory, admin=True)
    live.auth.session_idle_minutes = 5          # as an environment variable would

    page = _save_as_drawn(client, {"auth.session_ttl_days": "14"})

    assert path.read_text(encoding="utf-8") == DOCUMENTED.replace(
        "session_ttl_days: 30", "session_ttl_days: 14")
    assert "Settings saved. Applied immediately." in said(page)


def test_a_save_says_what_still_waits_for_a_restart(client, session_factory, live_settings):
    from factories import make_login

    live, path = live_settings
    path.write_text(DOCUMENTED, encoding="utf-8")
    make_login(client, session_factory, admin=True)

    page = _save_as_drawn(client, {"log_level": "ERROR", "auth.session_ttl_days": "14"})

    assert "Settings saved. Log level takes effect when the application is next" in said(page)


def _save_as_drawn(client, change: dict, *, saved: bool = True):
    form = _as_sent(client.get("/admin/settings", headers={"accept": "text/html"}).text)
    assert "timezone" in form and "watering.since" in form, "the form was not read"
    form.update(change)
    resp = client.post("/admin/settings", data=form, headers={"accept": "text/html"})
    assert resp.status_code == 200 and ("Settings saved" in resp.text) is saved
    return resp


# --------------------------------------------------------------------------- #
# When a save reaches the background jobs
# --------------------------------------------------------------------------- #

# 13:00 in Melbourne, 22:00 the evening before in New York.
NOW = dt.datetime(2026, 10, 12, 2, 0, tzinfo=dt.timezone.utc)


class _Stop(Exception):
    """Ends a background loop at its second wait."""


def test_metrics_switched_on_from_the_page_serve_at_once(client, live_settings):
    live, _ = live_settings
    live.metrics.enabled = False
    assert client.get("/metrics").status_code == 404

    demo.config.apply_live(live, {"metrics.enabled": True})

    assert client.get("/metrics").status_code == 200


def test_single_sign_on_set_up_from_the_page_is_offered_at_once(client, session_factory,
                                                                 live_settings):
    import factories as fac

    live, _ = live_settings
    live.auth.oidc.enabled = False
    with session_factory() as s:
        fac.make_user(s, "someone@example.test")       # past the first-run wizard
        s.commit()
    assert "Sign in with Home" not in client.get("/login", headers=HTML).text

    demo.config.apply_live(live, {
        "auth.oidc.enabled": True, "auth.oidc.issuer": "https://id.example.test",
        "auth.oidc.client_id": "demo", "auth.oidc.client_auth": "none",
        "auth.oidc.redirect_uri": "https://demo.example.test/auth/oidc/callback",
        "auth.oidc.button_label": "Sign in with Home"})

    assert "Sign in with Home" in client.get("/login", headers=HTML).text


def test_passkeys_switched_on_from_the_page_are_offered_at_once(client, session_factory,
                                                                live_settings):
    from factories import make_login

    live, _ = live_settings
    live.auth.webauthn.enabled = False
    make_login(client, session_factory)
    before = client.get("/profile", headers=HTML).text

    demo.config.apply_live(live, {
        "auth.webauthn.enabled": True, "auth.webauthn.rp_id": "demo.example.test",
        "auth.webauthn.origins": ["https://demo.example.test"]})

    after = client.get("/profile", headers=HTML).text
    assert "Turn on passkeys in Admin" in before
    assert "Turn on passkeys in Admin" not in after and "available via HTTPS" in after


def test_a_proxy_trusted_from_the_page_is_believed_at_once(client, session_factory,
                                                           live_settings):
    """The next request through it is taken as HTTPS, so signing in with
    HTTPS-only cookies stops being refused. (`client` points the app at the
    test database; the requests come from the proxy's address instead.)"""
    import factories as fac
    from demo import main as main_mod
    from fastapi.testclient import TestClient

    live, _ = live_settings
    live.auth.cookie_secure, live.auth.trusted_proxies = True, []
    with session_factory() as s:
        fac.make_user(s, "someone@example.test")
        s.commit()
    proxied = TestClient(main_mod.app, client=("10.0.0.5", 50000))
    headers = {**HTML, "x-forwarded-proto": "https"}
    assert "cookie_secure" in proxied.get("/login", headers=headers).text

    demo.config.apply_live(live, {"auth.trusted_proxies": ["10.0.0.0/8"]})

    assert "cookie_secure" not in proxied.get("/login", headers=headers).text


# --------------------------------------------------------------------------- #
# Reading a field, and writing the file: what a mutation run found unchecked
# --------------------------------------------------------------------------- #

def test_a_pasted_value_loses_the_spaces_around_it():
    """An issuer pasted with a trailing space is not the issuer."""
    assert configfile.coerce(option("auth.oidc.issuer"),
                             "  https://id.example.com/realms/home \t") == \
        "https://id.example.com/realms/home"


@pytest.mark.parametrize("raw", ["on", "ON", "true", "True", "1", "yes", "Yes"])
def test_every_way_of_saying_yes_is_yes(raw):
    assert configfile.coerce(option("auth.cookie_secure"), raw) is True


@pytest.mark.parametrize("opt", [o for o in demo.config.options if o.kind == "int"],
                         ids=lambda o: o.name)
def test_each_whole_number_takes_its_own_limits_and_nothing_past_them(opt):
    assert configfile.coerce(opt, str(opt.minimum)) == opt.minimum
    assert configfile.coerce(opt, str(opt.maximum)) == opt.maximum
    with pytest.raises(ValueError, match="at least"):
        configfile.coerce(opt, str(opt.minimum - 1))
    with pytest.raises(ValueError, match="at most"):
        configfile.coerce(opt, str(opt.maximum + 1))


def test_a_list_is_one_entry_per_line_with_blank_lines_dropped():
    """Blank between entries, whether empty or spaces: the box is stripped as
    a whole first, so only a line inside it tests the line's own check."""
    assert configfile.coerce(option("auth.trusted_proxies"),
                             " 10.0.0.0/8 \n\n   \n  ::1\n \n") == ["10.0.0.0/8", "::1"]


def test_a_trusted_proxy_the_next_start_would_refuse_is_not_saved(
        client, session_factory, live_settings):
    """Refused here, to whoever typed it. In the file it would be found by an app
    that doesn't come back from its restart."""
    from factories import make_login

    live, path = live_settings
    path.write_text(DOCUMENTED, encoding="utf-8")
    make_login(client, session_factory, admin=True)

    page = _save_as_drawn(client, {"auth.trusted_proxies": "10.0.0.0/8\nmy-proxy.local"},
                          saved=False)

    assert "'my-proxy.local' is not an IP address or CIDR range" in said(page)
    assert path.read_text(encoding="utf-8") == DOCUMENTED
    assert live.auth.trusted_proxies == []


@pytest.mark.parametrize("opt", [o for o in demo.config.options if o.kind == "choice"],
                         ids=lambda o: o.name)
def test_every_offered_choice_is_accepted(opt):
    for choice in opt.choices:
        assert configfile.coerce(opt, choice) == choice


def test_saving_into_an_empty_file_works(config_file):
    config_file.write_text("", encoding="utf-8")

    demo.config.save({"watering.hour": 9})

    assert configfile.load() == {"watering": {"hour": 9}}


def test_saving_under_a_section_left_empty_works(config_file):
    """The shipped file leaves `oidc:` with every line under it commented
    out, which YAML reads as nothing at all."""
    config_file.write_text("auth:\n  oidc:\n    # enabled: true\n", encoding="utf-8")

    demo.config.save({"auth.oidc.button_label": "Sign in with Home"})

    assert configfile.load()["auth"]["oidc"]["button_label"] == "Sign in with Home"


def test_a_save_changes_its_own_line_and_no_other(config_file):
    """Quotes, list indentation and comments elsewhere are left as written,
    so a save is a one-line diff."""
    before = ("timezone: 'Australia/Melbourne'   # quoted on purpose\n"
              "auth:\n"
              "  trusted_proxies:\n"
              "    - 10.0.0.0/8\n"
              "    - \"192.168.0.0/16\"\n"
              "  session_ttl_days: 30\n")
    config_file.write_text(before, encoding="utf-8")

    demo.config.save({"auth.session_ttl_days": 14})

    assert config_file.read_text(encoding="utf-8") == before.replace("session_ttl_days: 30",
                                                     "session_ttl_days: 14")


def test_a_setting_the_file_has_never_heard_of_goes_under_its_heading(config_file):
    """A file from before the setting existed. At the end of its section it would be
    under the next one's heading."""
    config_file.write_text("auth:\n"
                           "  # How long a session lasts.\n"
                           "  session_ttl_days: 30\n"
                           "\n"
                           "# -- Watering --\n"
                           "watering:\n"
                           "  hour: 18\n", encoding="utf-8")

    demo.config.save({"auth.rate_limit.max_attempts": 3, "metrics.enabled": True})

    assert config_file.read_text(encoding="utf-8") == ("auth:\n"
                                                       "  rate_limit:\n"
                                                       "    max_attempts: 3\n"
                                                       "  # How long a session lasts.\n"
                                                       "  session_ttl_days: 30\n"
                                                       "\n"
                                                       "# -- Watering --\n"
                                                       "watering:\n"
                                                       "  hour: 18\n"
                                                       "\n"
                                                       "metrics:\n"
                                                       "  enabled: true\n")


@pytest.mark.parametrize("before", [
    "auth: {cookie_secure: true}\n",
    "auth:\n  cookie_secure: true\n# auth:\n#   session_ttl_days: 30\n",
    "auth:\n  cookie_secure: true\nnotice: |\n  # log_level: INFO\n",
], ids=["on-one-line", "explained-twice", "a-setting-in-a-sentence"])
def test_a_file_with_no_place_for_a_setting_still_takes_it(config_file, before):
    """Finding the place works on the text. What is written is what counts."""
    config_file.write_text(before, encoding="utf-8")
    already = configfile.load()

    demo.config.save({"auth.session_ttl_days": 14, "log_level": "DEBUG"})

    assert configfile.load() == {**already, "log_level": "DEBUG", "auth": {
        "cookie_secure": True, "session_ttl_days": 14}}


def test_no_file_at_all_reads_as_nothing_written(tmp_path, monkeypatch):
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(tmp_path / "absent.yaml"))

    assert configfile.load() == {}


# --------------------------------------------------------------------------- #
# Probing and writing the file, and the page's limits: the last pass's survivors
# --------------------------------------------------------------------------- #

def test_probing_leaves_nothing_behind(config_file, tmp_path, monkeypatch):
    """The settings page probes on every load, and the wizard probes a folder
    that may not exist yet. A probe left behind is litter beside somebody's
    configuration."""
    configfile.writability()
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(tmp_path / "fresh" / "config.yaml"))

    assert configfile.creatable().writable is True
    assert sorted(p.name for p in tmp_path.rglob("*")) == ["config.yaml", "fresh"]


def test_a_read_only_file_in_a_writable_folder_cannot_be_saved(config_file):
    """Its folder takes the probe, so only the file's own permission says no.
    The wizard asks the same of a file that is already there."""
    os.chmod(config_file, 0o400)
    try:
        saved, created = configfile.writability(), configfile.creatable()
    finally:
        os.chmod(config_file, 0o600)

    assert (saved.writable, created.writable) == (False, False)
    assert "read-only, which is normal" in saved.reason


@pytest.mark.parametrize("error, shown", [
    (OSError(30, "Read-only file system"), "read-only (Read-only file system), which"),
    (OSError(), "read-only, which"),
], ids=["with-words", "without"])
def test_the_reason_carries_the_systems_own_words_when_it_has_some(config_file, monkeypatch,
                                                                    error, shown):
    def refuse(*args, **kwargs):
        raise error
    monkeypatch.setattr(configfile.tempfile, "NamedTemporaryFile", refuse)

    assert shown in configfile.writability().reason


@pytest.mark.parametrize("error, detail", [
    (OSError(13, "Permission denied"), " (Permission denied)"), (OSError(), ""),
], ids=["with-words", "without"])
def test_the_wizards_reason_carries_the_systems_own_words_when_it_has_some(
        tmp_path, monkeypatch, error, detail):
    import pathlib

    folder = tmp_path / "absent"
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(folder / "config.yaml"))

    def refuse(self, *args, **kwargs):
        raise error
    monkeypatch.setattr(pathlib.Path, "mkdir", refuse)

    assert f"in {folder}{detail}. That is normal" in configfile.creatable().reason


@pytest.mark.parametrize("failing", ["the-write", "the-swap"])
@pytest.mark.parametrize("write", ["save", "write_tree"])
def test_a_write_that_fails_leaves_no_half_written_file(config_file, monkeypatch, write, failing):
    """The new file is written beside the old and swapped in. A failure part
    way must not leave the half-written one, which holds the configuration."""
    whole = Path.write_text

    def full_disk(path, *text, **how):
        if failing == "the-write":
            whole(path, "half", encoding="utf-8")
        raise OSError(28, "No space left on device")
    if failing == "the-write":
        monkeypatch.setattr(Path, "write_text", full_disk)
    else:
        monkeypatch.setattr(configfile.os, "replace", full_disk)

    with pytest.raises(OSError):
        if write == "save":
            demo.config.save({"auth.session_ttl_days": 14})
        else:
            demo.config.write_tree({"timezone": "Asia/Tokyo"})

    assert [p.name for p in config_file.parent.iterdir()] == ["config.yaml"]
    assert config_file.read_text(encoding="utf-8") == DOCUMENTED


def test_a_file_of_nothing_but_comments_reads_as_nothing_and_takes_a_write(tmp_path,
                                                                           monkeypatch):
    """Every line commented out reads as no document at all rather than an
    empty mapping: the reader and the wizard's merge both have to see one."""
    path = tmp_path / "config.yaml"
    path.write_text("# everything here is commented out\n# timezone: Asia/Tokyo\n", encoding="utf-8")
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(path))

    assert configfile.load() == {}
    demo.config.write_tree({"timezone": "Asia/Tokyo"})
    assert configfile.load()["timezone"] == "Asia/Tokyo"


@pytest.mark.parametrize("name", ["watering.hour", "watering.minute",
                                  "maintenance.hour", "maintenance.minute"])
def test_a_time_of_day_takes_every_value_a_clock_has_and_no_other(name):
    """The loops schedule with exactly what `datetime.time` takes."""
    field = name.rsplit(".", 1)[-1]
    limit = {"hour": 24, "minute": 60}[field]

    accepted = []
    for value in range(-1, limit + 1):
        try:
            configfile.coerce(option(name), str(value))
        except ValueError:
            continue
        accepted.append(value)
        dt.time(**{field: value})                 # and the loop can schedule it

    assert accepted == list(range(limit))


@pytest.mark.parametrize("name", [
    "auth.session_ttl_days", "auth.session_absolute_days", "auth.session_idle_minutes",
    "auth.rate_limit.max_attempts", "auth.rate_limit.window_minutes",
    "auth.rate_limit.lockout_minutes", "maintenance.attempt_retention_days"])
def test_a_length_or_a_count_takes_one_and_refuses_nothing(name):
    """Nothing would sign everyone straight back out, lock them out on no
    attempts. One is the strictest setting there is."""
    assert configfile.coerce(option(name), "1") == 1
    with pytest.raises(ValueError, match="at least 1"):
        configfile.coerce(option(name), "0")


def test_no_idle_warning_at_all_is_a_choice():
    assert configfile.coerce(option("auth.idle_warning_seconds"), "0") == 0


@pytest.mark.parametrize("name", ["auth.oidc.button_label", "watering.since"])
def test_a_blank_optional_setting_goes_back_to_its_default(client, session_factory,
                                                           live_settings, name):
    """Emptied on the page, it is unset: now, and when the file is next read.
    Written down as nothing, a setting that is text and has a default used to
    stop the next start."""
    import yaml
    from factories import make_login

    live, path = live_settings
    path.write_text(DOCUMENTED, encoding="utf-8")
    was = {"auth.oidc.button_label": "Sign in with Home", "watering.since": dt.date(2015, 6, 1)}
    demo.config.save(was)
    demo.config.apply_live(live, was)
    make_login(client, session_factory, admin=True)

    _save_as_drawn(client, {name: "  "})

    fresh = DemoSettings.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    default = configfile.effective(DemoSettings.model_construct(
        auth=type(live.auth)(), watering=type(live.watering)()), option(name))
    assert configfile.effective(live, option(name)) == default
    assert configfile.effective(fresh, option(name)) == default


@pytest.mark.parametrize("name", ["auth.trusted_proxies", "auth.webauthn.origins"])
def test_a_blank_list_is_saved_as_none_at_all(name):
    assert configfile.coerce(option(name), "") == []
