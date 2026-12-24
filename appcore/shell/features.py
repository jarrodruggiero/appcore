"""Optional features: the ones an install can switch off.

A feature is one entry in the app's list — key, name, description, what it
hides — and the nav entry, route guard, wizard tickbox and settings row all read
that list. Four places that must agree on what a feature is called is how the
fourth gets missed.

Off means hidden, not deleted: its pages say so rather than 404, and nothing
stored is touched, so switching it back on restores what was there
(stocktake decisions.md #87).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Feature:
    key: str            # the settings field name under `features:`
    name: str           # what the wizard and the settings page call it
    blurb: str          # what it does, for somebody deciding
    doc: str = ""       # docs path for "More information", relative to docs_url
    # Nav entries this feature owns. Hidden when it is off, so the bar never
    # offers a way to a page that will only tell you it is unavailable.
    nav_keys: tuple[str, ...] = ()
    # Route prefixes it owns, for the guard: "/goals" covers "/goals/new".
    routes: tuple[str, ...] = ()


class Features:
    """The features an app declares, against the settings it is running on."""

    def __init__(self, declared, settings) -> None:
        self.all: tuple[Feature, ...] = tuple(declared)
        self._settings = settings
        for feature in self.all:
            if not hasattr(settings.features, feature.key):
                raise ValueError(f"the feature {feature.key!r} has no setting under features:")

    def enabled(self, key: str) -> bool:
        """Whether a feature is on. Unknown keys are on, because a feature
        nobody has declared cannot have been switched off."""
        return bool(getattr(self._settings.features, key, True))

    def hidden_nav_keys(self) -> set[str]:
        """Nav entries to leave out, because the feature that owns them is off."""
        return {nav_key for feature in self.all if not self.enabled(feature.key)
                for nav_key in feature.nav_keys}

    def owning(self, path: str) -> Feature | None:
        """The feature that owns a request path, if any.

        Prefix matching with a boundary check: `/goals` owns `/goals/new` but
        must not own a future `/goalposts`.
        """
        for feature in self.all:
            for route in feature.routes:
                if path == route or path.startswith(route + "/"):
                    return feature
        return None
