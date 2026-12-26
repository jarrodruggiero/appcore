"""Reading and writing config.yaml from inside the app.

Admin -> Settings edits it, under three constraints (stocktake decisions.md #78): the
file may not be writable and that is normal; comments must survive, so this
round-trips rather than dumps; and `database` and `app_name` are shown
read-only because changing either from a web form is a way to lose a database.

Everything editable records whether it applies immediately or needs a restart.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import tempfile
import urllib.parse
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from appcore.config import CONFIG_FILE

from . import clock
from .settings import proxies


@dataclass(frozen=True)
class Option:
    """One editable setting, and everything the page needs to render it."""

    path: tuple[str, ...]      # where it sits in the YAML, e.g. ("auth", "cookie_secure")
    label: str
    kind: str                  # text | url | int | bool | date | choice | list
    blurb: str
    restart: bool = False      # does a change wait for a restart?
    optional: bool = False     # a text field that may be left empty, which means unset
    # An authoritative reference, where one exists and beats explaining. The
    # blurb is escaped in the template, so a link cannot live inside it.
    link: str = ""
    link_text: str = ""
    choices: tuple[str, ...] = ()
    minimum: int | None = None
    maximum: int | None = None

    @property
    def name(self) -> str:
        """The form field name — the YAML path, flattened."""
        return ".".join(self.path)


# What every app offers, in the order the page shows it. An app adds its own
# after these. Anything in neither is deliberately not editable from the web:
# see the module docstring.
SHARED: tuple[Option, ...] = (
    Option(("timezone",), "Timezone", "text",
           "The zone every date decision is made in. An IANA name, e.g. "
           "Australia/Melbourne.",
           link="https://en.wikipedia.org/wiki/List_of_tz_database_time_zones",
           link_text="List of IANA time zones"),
    Option(("log_level",), "Log level", "choice",
           "How much the application writes to its log.",
           restart=True, choices=("DEBUG", "INFO", "WARNING", "ERROR")),

    Option(("auth", "session_ttl_days"), "Session length (days)", "int",
           "How long a session lasts. Every request pushes the expiry out again.", minimum=1, maximum=365),
    Option(("auth", "cookie_secure"), "HTTPS-only cookie", "bool",
           "Send the session cookie only over HTTPS. Turning this on without TLS "
           "stops anyone signing in."),
    Option(("auth", "rate_limit", "max_attempts"), "Failed sign-ins allowed", "int",
           "Failures on one account, from any address, before it is locked out.", minimum=1, maximum=100),
    Option(("auth", "rate_limit", "window_minutes"), "Counting window (minutes)", "int",
           "How long failures count towards a lockout.",
           minimum=1, maximum=1440),
    Option(("auth", "rate_limit", "lockout_minutes"), "Lockout (minutes)", "int",
           "How long a lockout lasts.", minimum=1, maximum=1440),

    Option(("auth", "session_idle_minutes"), "Idle timeout (minutes)", "int",
           "How long a session survives with no requests.", minimum=1, maximum=10080),
    Option(("auth", "session_absolute_days"), "Maximum session age (days)", "int",
           "How long a session lasts however active it is. This is the cap a "
           "stolen cookie runs into.", minimum=1, maximum=365),
    Option(("auth", "idle_warning_seconds"), "Idle warning (seconds)", "int",
           "How long before the timeout to warn, and blur the figures on "
           "screen.", minimum=0, maximum=3600),
    Option(("auth", "trusted_proxies"), "Trusted proxies", "list",
           "Addresses or ranges whose X-Forwarded-For and X-Forwarded-Proto "
           "headers are believed. One per line."),

    Option(("auth", "webauthn", "enabled"), "Passkeys", "bool",
           "Whether passkeys can be added and used to sign in. Needs HTTPS and "
           "the two settings below."),
    Option(("auth", "webauthn", "rp_id"), "Passkey domain", "text",
           "The domain passkeys are bound to. Change it and every existing passkey "
           "stops working.",
           optional=True),
    Option(("auth", "webauthn", "rp_name"), "Passkey prompt name", "text",
           "What the browser's passkey prompt calls this site.",
           optional=True),
    Option(("auth", "webauthn", "origins"), "Passkey origins", "list",
           "The full URLs passkeys may be used from. One per line."),

    Option(("auth", "oidc", "enabled"), "Single sign-on", "bool",
           "Whether sign-in can be handed to an external identity provider."),
    Option(("auth", "oidc", "issuer"), "Provider URL", "text",
           "The provider's issuer URL. Its configuration is read from here.",
           optional=True),
    Option(("auth", "oidc", "client_id"), "Client ID", "text",
           "The client ID the provider issued for this app.",
           optional=True),
    Option(("auth", "oidc", "client_auth"), "Client authentication", "choice",
           "How the token request proves who it is. Basic sends the client "
           "secret; none is a public client, which has no secret and relies on "
           "PKCE alone.", choices=("basic", "none")),
    Option(("auth", "oidc", "redirect_uri"), "Redirect URL", "text",
           "Where the provider sends people back to. Must match what it has "
           "registered.", optional=True),
    Option(("auth", "oidc", "button_label"), "Sign-in button", "text",
           "What the button on the login page says.", optional=True),
    Option(("auth", "oidc", "provisioning"), "Who may sign in", "choice",
           "Linked accounts only, holders of an invite, or anyone the provider "
           "authenticates.", choices=("off", "invite", "open")),
    Option(("auth", "oidc", "scopes"), "Scopes", "list",
           "Requested at sign-in. One per line."),

    Option(("maintenance", "enabled"), "Daily housekeeping", "bool",
           "Whether the nightly sweep runs: expired sessions, old sign-in "
           "attempts.", restart=True),
    Option(("maintenance", "hour"), "Housekeeping hour", "int",
           "Hour of the nightly sweep.",
           minimum=0, maximum=23),
    Option(("maintenance", "minute"), "Housekeeping minute", "int",
           "Minute of the nightly sweep.", minimum=0, maximum=59),
    Option(("maintenance", "attempt_retention_days"), "Keep sign-in attempts (days)",
           "int", "How long failed sign-ins are kept. They drive lockout; they "
           "are not an audit log.", minimum=1, maximum=365),

    Option(("metrics", "enabled"), "Prometheus metrics", "bool",
           "Whether /metrics is served. It publishes machine health only — no "
           "figures."),
)


def config_path() -> Path:
    return Path(CONFIG_FILE)


# --------------------------------------------------------------------------- #
# Can we write it?
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Writability:
    writable: bool
    reason: str = ""


def writability() -> Writability:
    """Whether this process can actually save the config file.

    Probed by writing, not by inspecting permission bits: the common case is a
    read-only *mount* (a ConfigMap, or a volume mounted ro), where the bits can
    look fine and the write still fails with EROFS. Saving replaces the file
    atomically via a neighbouring temporary file, so the directory has to be
    writable too — which is exactly what this probes.
    """
    path = config_path()
    if not path.exists():
        return Writability(False, f"No configuration file at {path}.")
    try:
        handle = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".config-probe-",
                                             delete=True)
        handle.close()
    except OSError as exc:
        return Writability(False, _explain(path, exc))
    if not os.access(path, os.W_OK):
        return Writability(False, _explain(path, None))
    return Writability(True)


def _explain(path: Path, exc: OSError | None) -> str:
    """Say why the file cannot be written, in terms of how it got there."""
    detail = f" ({exc.strerror})" if exc is not None and exc.strerror else ""
    return (
        f"The configuration file at {path} is presented to the application as "
        f"read-only{detail}, which is normal for a container: it is typically "
        "supplied by a Kubernetes ConfigMap, a read-only volume mount, or baked "
        "into the image. Nothing on this page can be saved from here. Change "
        "these values wherever that file is defined, then restart the "
        "application."
    )


# --------------------------------------------------------------------------- #
# Reading and writing
# --------------------------------------------------------------------------- #

def _yaml():
    from ruamel.yaml import YAML

    yaml = YAML()
    yaml.preserve_quotes = True
    # Keep the shipped file's indentation so a save produces a minimal diff.
    yaml.indent(mapping=2, sequence=4, offset=2)
    return yaml


def load() -> dict:
    """The file's own contents — what is *written down*, which is not always
    what the app is running (an environment variable silently wins)."""
    path = config_path()
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        return _yaml().load(handle) or {}


def _dig(data: Any, path: tuple[str, ...]) -> Any:
    for key in path:
        if not isinstance(data, dict) or key not in data:
            return None
        data = data[key]
    return data


def effective(settings, option: Option) -> Any:
    """The value the app is actually using, from the live settings object."""
    value: Any = settings
    for key in option.path:
        value = getattr(value, key)
    return value


def overridden_by_environment(option: Option) -> bool:
    """Whether an environment variable is winning over the file for this option.

    Worth surfacing: saving the file would change nothing a reader can see, and
    a page that pretended otherwise would be lying.
    """
    return f"APP_{'__'.join(p.upper() for p in option.path)}" in os.environ


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #

def coerce(option: Option, raw: str) -> Any:
    """Turn one submitted form value into a typed one, or raise ValueError with
    a message meant for the person who typed it."""
    raw = (raw or "").strip()
    if option.kind == "bool":
        return raw.lower() in ("1", "true", "on", "yes")
    if option.kind == "int":
        try:
            number = int(raw)
        except ValueError:
            raise ValueError(f"{option.label} must be a whole number.") from None
        if option.minimum is not None and number < option.minimum:
            raise ValueError(f"{option.label} must be at least {option.minimum}.")
        if option.maximum is not None and number > option.maximum:
            raise ValueError(f"{option.label} must be at most {option.maximum}.")
        return number
    if option.kind == "date":
        if not raw and option.optional:
            return None
        try:
            return dt.date.fromisoformat(raw)
        except ValueError:
            raise ValueError(f"{option.label} must be a date, as YYYY-MM-DD.") from None
    if option.kind == "list":
        # One per line. Split here rather than on commas because an IPv6 range
        # and a URL both contain characters a comma-split would ruin.
        entries = [line.strip() for line in raw.splitlines() if line.strip()]
        return proxies(entries) if option.path == ("auth", "trusted_proxies") else entries
    if option.kind == "choice":
        if raw not in option.choices:
            raise ValueError(f"{option.label} must be one of {', '.join(option.choices)}.")
        return raw
    if option.path == ("timezone",):
        try:
            ZoneInfo(raw)
        # OSError: a name too long for the filesystem, which ZoneInfo looks up.
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise ValueError(
                f"{raw!r} is not a known timezone. Use an IANA name such as "
                "Australia/Melbourne."
            ) from None
    if not raw:
        if option.optional:
            return None
        raise ValueError(f"{option.label} cannot be empty.")
    if option.kind == "url":
        return _address(option.label, raw)
    return raw


def _address(label: str, raw: str) -> str:
    """Another server's address, as this one will use it: a scheme, a host, and
    at most a path. Credentials in it would be shown to every administrator."""
    try:
        parts = urllib.parse.urlsplit(raw)
        parts.port  # noqa: B018 - read for the ValueError a bad one raises
    except ValueError:
        parts = None
    if (parts is None or parts.scheme not in ("http", "https") or not parts.hostname
            or any(mark in raw for mark in "@?#")):
        raise ValueError(f"{label} must be a web address, such as http://192.0.2.10:8000.")
    return raw.rstrip("/")


def not_yet_provided(values: dict[str, Any]) -> dict[str, Any]:
    """The subset of `values` this installation does not already supply.

    The wizard applies its choices to the RUNNING settings before the summary
    is drawn, so comparing against those would say everything matches. This
    compares against what survives a restart instead: the file on disk, and any
    environment variable for the same path — an env var wins at load, so a
    value it provides needs nothing written down.

    Without this, somebody whose config.yaml already set their timezone and
    turned the feed on was told to go and set both — issue #18.
    """
    try:
        on_disk = load()
    except OSError:
        # Unreadable is not "absent": telling somebody to add settings when we
        # simply could not look would be worse than saying nothing.
        return dict(values)

    def walk(wanted: dict, existing: Any, path: tuple[str, ...]) -> dict:
        out: dict[str, Any] = {}
        for key, value in wanted.items():
            here = path + (key,)
            current = existing.get(key) if isinstance(existing, dict) else None
            if isinstance(value, dict):
                nested = walk(value, current, here)
                if nested:
                    out[key] = nested
            elif not _already(here, value, current):
                out[key] = value
        return out

    return walk(values, on_disk, ())


def _already(path: tuple[str, ...], wanted: Any, current: Any) -> bool:
    """Whether this installation already provides this value after a restart."""
    if f"APP_{'__'.join(p.upper() for p in path)}" in os.environ:
        return True
    if current is None:
        return False
    # Compared as text: YAML gives back `True` where the form gave "true", and
    # a date where the draft holds one. Both mean the same to a reader.
    return str(current).strip().lower() == str(wanted).strip().lower()


def creatable() -> Writability:
    """Whether a config file could be *created* here — the wizard's question.

    `writability()` answers "can I change the file that exists", and reports a
    missing file as unwritable, which is right for the admin page and wrong
    here: on a fresh container the file is supposed to be missing. What matters
    is the directory.
    """
    path = config_path()
    if path.exists():
        return writability()
    parent = path.parent
    if not parent.exists():
        try:
            parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return Writability(False, _cannot_create(parent, exc))
    try:
        handle = tempfile.NamedTemporaryFile(dir=parent, prefix=".config-probe-",
                                             delete=True)
        handle.close()
    except OSError as exc:
        return Writability(False, _cannot_create(parent, exc))
    return Writability(True)


def _cannot_create(parent: Path, exc: OSError) -> str:
    detail = f" ({exc.strerror})" if exc.strerror else ""
    return (
        f"The application cannot create a configuration file in {parent}"
        f"{detail}. That is normal in Kubernetes, where the file comes from a "
        f"read-only ConfigMap. Everything chosen here will still be applied to "
        f"the running application, and the last step will show you the YAML to "
        f"save wherever that file is defined."
    )


# Words YAML 1.1 reads as booleans or null. We WRITE with ruamel, which is
# YAML 1.2 and treats them as plain strings; the app READS through
# pydantic-settings, which uses PyYAML and does not. So writing `off` unquoted
# produces a file this application cannot start from — a settings page able to
# stop the next boot. Quoting on the way out is what makes the two agree.
_AMBIGUOUS = frozenset({
    "y", "n", "yes", "no", "on", "off", "true", "false",
    "null", "none", "~",
})


def _quoted(value: Any) -> Any:
    """A string that YAML 1.1 would misread, wrapped so it cannot be.

    The words above, and anything else PyYAML's own resolver takes for
    something other than text: base 60 above all, where `12:30` is 750 and an
    IPv6 address written out in full is a number, which a text setting then
    refuses at boot.
    """
    if not isinstance(value, str):
        return value
    from yaml.nodes import ScalarNode  # noqa: PLC0415 - writer only
    from yaml.resolver import Resolver  # noqa: PLC0415 - writer only

    as_read = Resolver().resolve(ScalarNode, value, (True, False))
    if value.strip().lower() in _AMBIGUOUS or as_read != "tag:yaml.org,2002:str":
        from ruamel.yaml.scalarstring import (  # noqa: PLC0415 - writer only
            SingleQuotedScalarString,
        )

        return SingleQuotedScalarString(value)
    return value


def _merge(target: Any, values: dict[str, Any]) -> None:
    """Set the given keys, leaving every other line — and every comment — alone.

    Recursive so that writing `auth.trusted_proxies` does not replace the whole
    `auth:` block and take its documentation with it.
    """
    for key, value in values.items():
        if isinstance(value, dict):
            if not isinstance(target.get(key), dict):
                target[key] = {}
            _merge(target[key], value)
        elif isinstance(value, list):
            target[key] = [_quoted(item) for item in value]
        elif isinstance(value, dt.date):
            # As text: a bare date reads back as one, or as a string, by loader.
            target[key] = value.isoformat()
        else:
            target[key] = _quoted(value)


# A line that names a setting, commented out or not. A commented one's depth is where
# its key starts once the `# ` is taken off: `#   hour: 3` is one level down.
KEY_LINE = re.compile(r"^(\s*)(#\s)?(\s*)([a-z_][a-z0-9_]*):(?:\s+(.*?))?(?:\s+#.*)?$")


@dataclass(frozen=True)
class Line:
    at: int                    # which line of the file, from 0
    path: tuple[str, ...]
    depth: int
    commented: bool
    value: str | None          # as written; None for a heading


def lines(config: str) -> Iterator[Line]:
    """Every line of the file that names a setting."""
    above: list[tuple[int, str]] = []
    for at, raw in enumerate(config.splitlines()):
        found = KEY_LINE.match(raw)
        if not found:
            continue
        lead, hashed, extra, key, value = found.groups()
        depth = len(lead) + (len(extra) if hashed else 0)
        while above and above[-1][0] >= depth:
            above.pop()
        yield Line(at, (*(one for _, one in above), key), depth, bool(hashed), value or None)
        if not value:
            above.append((depth, key))


def _paths(values: dict[str, Any], above: tuple[str, ...] = ()) -> Iterator[tuple[str, ...]]:
    """Each setting and the headings over it, a heading before what is under it."""
    for key, value in values.items():
        yield (*above, key)
        if isinstance(value, dict):
            yield from _paths(value, (*above, key))


def _opened(config: str, values: dict[str, Any]) -> str:
    """`config`, with a line for each of these settings where it already explains it.

    A commented default is uncommented; what the file has never heard of goes first
    under its heading, or last in the file.
    """
    out = config.splitlines()
    for path in _paths(values):
        # Read again each time: a line put in moves the ones after it.
        found = {one.path: one for one in lines("\n".join(out))}
        mine, over = found.get(path), found.get(path[:-1])
        if mine and mine.commented:
            before, after = out[mine.at].split("#", 1)
            out[mine.at] = before + after[1:]
        elif not mine and over:
            out.insert(over.at + 1, f"{' ' * (over.depth + 2)}{path[-1]}:")
        elif not mine:
            out += ["", f"{path[-1]}:"]
    return "\n".join(out) + "\n"


def _with(config: str, values: dict[str, Any]) -> str:
    data = _yaml().load(config) or {}
    _merge(data, values)
    return render(data)


def written(config: str, values: dict[str, Any]) -> str:
    """`config` with these set, each where the file already explains it.

    Left to itself ruamel puts a new setting after its section's last comment, which is
    under the next section's heading, and a new section above the comments of the one
    before. So a line is opened for each first. That works on the text, so it is held to
    what ruamel alone would have written: the same settings, or its version is kept.
    """
    import yaml as as_read  # noqa: PLC0415 - writer only
    from ruamel.yaml.error import YAMLError  # noqa: PLC0415 - writer only

    plain = _with(config, values)
    try:
        placed = _with(_opened(config, values), values)
    except YAMLError:
        return plain
    return placed if as_read.safe_load(placed) == as_read.safe_load(plain) else plain


def render(values: dict[str, Any]) -> str:
    """The YAML the wizard would have written, as text.

    For the read-only case: the page cannot save it, so it shows it, and
    someone pastes it into wherever their ConfigMap lives.
    """
    import io

    buffer = io.StringIO()
    _yaml().dump(values, buffer)
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# The editor
# --------------------------------------------------------------------------- #

class ConfigFile:
    """One app's options, and writing them down."""

    def __init__(self, options, app_dir: Path) -> None:
        self.options: tuple[Option, ...] = tuple(options)
        self.by_name = {option.name: option for option in self.options}
        self._app_dir = Path(app_dir)

    def template(self) -> Path | None:
        """The documented config to base a new file on, if it shipped.

        The Dockerfile copies the repository's config.yaml beside the app;
        running from a source checkout, that same file is the fallback.
        """
        for name in ("config.default.yaml", "config.yaml"):
            candidate = self._app_dir.parent / name
            if candidate.is_file():
                return candidate
        return None

    def save(self, values: dict[str, Any]) -> None:
        """Write the given `{option name: typed value}` back to config.yaml.

        Only the settings named are touched; every other line, comment and blank
        keeps its place.
        """
        tree: dict[str, Any] = {}
        for name, value in values.items():
            *over, key = self.by_name[name].path
            section = tree
            for heading in over:
                section = section.setdefault(heading, {})
            section[key] = value
        self._write(config_path().read_text(encoding="utf-8"), tree)

    def write_tree(self, values: dict[str, Any]) -> None:
        """Merge a nested dict into config.yaml, creating the file if it is absent.

        Distinct from `save()`, which edits the fixed set of options the admin page
        exposes. The wizard writes keys that page deliberately does not offer —
        `database` above all — and has to be able to produce the file from nothing.

        A new file starts from the shipped annotated default, so what the wizard
        creates is the documented config with a few values filled in rather than a
        stub. That matters more than it sounds: the file is the main documentation
        anybody reads, and one born without its comments never grows them back.
        """
        path = config_path()
        source = path if path.exists() else self.template()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._write(source.read_text(encoding="utf-8") if source else "", values)

    def _write(self, config: str, values: dict[str, Any]) -> None:
        """Beside the file and then over it, so an interrupted save cannot leave a
        half-written one."""
        path = config_path()
        tmp = path.with_name(f".{path.name}.new")
        try:
            tmp.write_text(written(config, values), encoding="utf-8")
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def apply_live(self, settings, values: dict[str, Any]) -> list[str]:
        """Push saved values onto the running settings object.

        Returns the labels of any that will NOT take effect until a restart, so the
        page can say so instead of implying everything is live.
        """
        pending: list[str] = []
        for name, value in values.items():
            option = self.by_name[name]
            target = settings
            for key in option.path[:-1]:
                target = getattr(target, key)
            # Emptied is unset, and unset is the default: what the next start
            # would read from the file.
            if value is None:
                field = type(target).model_fields[option.path[-1]]
                value = field.get_default(call_default_factory=True)
            setattr(target, option.path[-1], value)
            if option.restart:
                pending.append(option.label)

        clock.configure(settings.timezone)
        return pending
