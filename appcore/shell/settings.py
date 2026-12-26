"""What an app with accounts can be configured to do.

An app subclasses `ShellSettings` and adds its own blocks. The keys here are the
same in every app in the suite, so somebody who has set one up has set them all
up, and one page in the documentation can describe them.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, field_validator, model_validator

from appcore.config import BaseAppSettings

# Every date decision is made in this zone (clock.py). Australian by default,
# because the suite's financial years and tax rules are.
DEFAULT_TIMEZONE = "Australia/Melbourne"


class Block(BaseModel):
    """A heading in config.yaml, and the settings under it.

    A heading whose every line is commented out parses as null, not as an absent
    key, which is exactly what happens when somebody comments out the last
    option under one, and so does a key with nothing after it. Both mean "use
    the default", because the alternative is a config file that breaks by being
    tidied. A key nobody reads is an error, as it is at the top level: a typo
    should not be a silent no-op.
    """

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _empty_means_defaults(cls, value):
        if value is None:
            return {}
        if isinstance(value, dict):
            return {key: given for key, given in value.items() if given is not None}
        return value


def proxies(given: list[str]) -> list[str]:
    """Trusted proxies as they were written, each an address or a range of them.

    Anything else matches nobody and says nothing, while the app looks set up for
    its proxy: so the wizard, the Settings page and the start all refuse it here.
    """
    for one in given:
        try:
            ipaddress.ip_network(one, strict=False)
        except ValueError:
            raise ValueError(f"{one!r} is not an IP address or CIDR range. Use something "
                             "like 172.18.0.0/16 or 192.0.2.10.") from None
    return given


# For an application whose settings are its own: `auth.client_ip` and
# `auth.is_secure_request` read the setting, and take it as checked.
Proxies = Annotated[list[str], AfterValidator(proxies)]


class RateLimitSettings(Block):
    max_attempts: int = 8       # failures per account, any address, before lockout
    window_minutes: int = 15
    lockout_minutes: int = 15


class WebauthnSettings(Block):
    """Passkeys and security keys, read by `passkeys.py`.

    A credential binds permanently to the `rp_id` it was created under, so
    changing it after anyone has enrolled invalidates every passkey. Needs
    HTTPS (a browser rule) and a canonical domain; public reachability is not
    required.

    `rp_id` is declared HERE and never read off Host or X-Forwarded-Host —
    stocktake decisions.md #96.
    """

    enabled: bool = False
    rp_id: str | None = None      # e.g. "app.example.com"
    rp_name: str | None = None    # what the browser prompt calls this site
    origins: list[str] = []       # e.g. ["https://app.example.com"]


class OidcSettings(Block):
    """Sign-in delegated to an external identity provider.

    Off by default and inert when off: nothing here is read, and no request is
    made, until somebody presses the button. Local accounts always remain a way
    in, so an IdP that is down is an inconvenience rather than a lock-out.

    `provisioning` is the whole of the "who may sign in" policy:

    * `off`    — only accounts already linked to this provider. An unknown
                 subject is refused, however happily the IdP authenticated it.
    * `invite` — an unknown subject may create an account, but only when it
                 arrives holding a valid invite.
    * `open`   — anyone the IdP authenticates gets an account. Right for a
                 household directory, and a real statement about who that is.

    `client_auth` is how the token request proves who it is: `basic` sends the
    client secret, `none` makes this a public client and leaves PKCE to prove
    the redemption. It is stated rather than inferred from a missing secret, so
    a secret dropped from the environment refuses to start instead of quietly
    going anonymous — stocktake decisions.md #121.

    Matching is on `(issuer, subject)` and never on the email address.
    """

    enabled: bool = False
    issuer: str | None = None
    client_id: str | None = None
    client_secret: str | None = None   # not needed when client_auth is none
    # Declared rather than derived from the request: it must match what the
    # provider has registered exactly, and a value taken from the Host header
    # would be one the caller chose.
    redirect_uri: str | None = None
    # What the button says. A household knows its provider by name, and "Sign
    # in with OIDC" names a protocol rather than the thing they recognise.
    button_label: str = "Sign in with your identity provider"
    provisioning: str = "off"          # off | invite | open
    client_auth: str = "basic"         # basic | none
    scopes: list[str] = ["openid", "email", "profile"]


class AuthSettings(Block):
    session_ttl_days: int = 30   # sliding expiry
    # Two independent limits, and the absolute one cannot be extended by the
    # sliding renewal — stocktake decisions.md #44.
    session_idle_minutes: int = 60
    session_absolute_days: int = 7
    # How long before the idle cutoff the browser warns, in seconds. The overlay
    # blurs the page and counts down; see auth.SLIDING_EXEMPT for why a
    # background poll must not reset the clock behind it.
    idle_warning_seconds: int = 120
    cookie_secure: bool = False  # LAN is http; flip true behind TLS
    # Unset, `<app_name>_session`. A cookie ignores the port, so two apps on one
    # host with one name between them would sign each other out.
    cookie_name: str = ""
    # Which peers may be believed when they send X-Forwarded-For, as a list of
    # addresses or CIDR ranges. EMPTY BY DEFAULT, which means never: anyone can
    # set that header. Set it to your reverse proxy once there is one in front.
    trusted_proxies: Proxies = []
    rate_limit: RateLimitSettings = RateLimitSettings()
    webauthn: WebauthnSettings = WebauthnSettings()
    oidc: OidcSettings = OidcSettings()


class MaintenanceSettings(Block):
    """Daily housekeeping, on its own schedule."""

    enabled: bool = True
    hour: int = 3
    minute: int = 30
    # How long failed sign-in attempts are kept. They exist for lockout, not as
    # an audit log, so there is nothing to gain from keeping them for long.
    attempt_retention_days: int = 30


class MetricsSettings(Block):
    """A Prometheus endpoint at /metrics.

    **Off by default, and that is the deliberate part.** Every other route needs
    a session; this one cannot have one, because a scraper has no cookie and
    nothing to log in with. What it publishes is health, never figures — see
    `metrics.py`.
    """

    enabled: bool = False


class FeatureSettings(Block):
    """Parts of the app an install can switch off.

    An app subclasses this with one field for each `features.Feature` it
    declares. Default them ON: an install that has never heard of a setting
    keeps every feature it had before the setting existed.
    """


class LinkSettings(Block):
    """Where the other apps in the suite are — `links.py`.

    An app subclasses this with one address for each sibling it can read from,
    named by the sibling's key. The address is configuration rather than
    something a signed-in person types, because this server makes a request to
    it: whoever can set it can make the server ask anything it can reach.
    """

    # How often linked figures are fetched. 0 is only when somebody asks.
    refresh_hours: int = 6


class ShellSettings(BaseAppSettings):
    # `log_level` and `database` come from BaseAppSettings, where `app_name` is
    # REQUIRED. An app defaults it, which is what lets it boot with no config
    # file at all so the setup wizard can run — stocktake decisions.md #33.
    timezone: str = DEFAULT_TIMEZONE
    auth: AuthSettings = AuthSettings()
    maintenance: MaintenanceSettings = MaintenanceSettings()
    metrics: MetricsSettings = MetricsSettings()
    features: FeatureSettings = FeatureSettings()
    links: LinkSettings = LinkSettings()

    # As `Block` does for the rest. An empty `database:` is the exception that
    # is refused, by `database.start`.
    _empty_database_is_reported_later = field_validator("database", mode="before")(
        lambda v: {} if v is None else v)

    @model_validator(mode="after")
    def _name_the_cookie(self) -> ShellSettings:
        if not self.auth.cookie_name:
            self.auth.cookie_name = f"{cookie_prefix(self.app_name)}_session"
        return self


def cookie_prefix(app_name: str) -> str:
    """The app's name as something a cookie may be called."""
    return re.sub(r"[^A-Za-z0-9]+", "_", app_name).strip("_").lower() or "app"
