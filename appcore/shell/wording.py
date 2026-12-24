"""How things are said: counts, and what an app calls what it shares out."""

from __future__ import annotations

from dataclasses import dataclass


def plural(count, word: str, words: str | None = None) -> str:
    """`count` and the noun that agrees with it: "1 trade", "2 trades", never
    "2 trade(s)". `words` for a plural that is not the word plus "s". A count
    that is not a number is shown as given."""
    try:
        one = int(count) == 1
    except (TypeError, ValueError):
        one = False
    return f"{count} {word if one else (words or word + 's')}"


@dataclass(frozen=True)
class Words:
    """What this app calls its tenant, for the pages and messages that name it.

    `tenant` is one lower-case word, "plan" or "taxpayer": it is said in
    sentences, and it is also the API's query parameter.
    """

    tenant: str
    tenants: str = ""
    # Why anybody would have a second one, as a sentence, and what they might
    # call it.
    about: str = "You can have more than one."
    example: str = ""
    # What a key with write access lets another app do, after "and with write
    # access". Empty where the API only reads, and then no key is offered it.
    writing: str = ""
    # What each role may do here, after "Viewer: ". The names are the same in
    # every app; what recording and reading mean is not.
    owner: str = "manages the settings and people"
    member: str = "records and edits"
    viewer: str = "reads everything, changes nothing"

    def __post_init__(self) -> None:
        if not self.tenants:
            object.__setattr__(self, "tenants", f"{self.tenant}s")

    @property
    def Tenant(self) -> str:  # noqa: N802 - the word, capitalised
        return self.tenant.capitalize()

    @property
    def Tenants(self) -> str:  # noqa: N802
        return self.tenants.capitalize()

    @property
    def param(self) -> str:
        return self.tenant

    @property
    def collection(self) -> str:
        return self.tenants

    @property
    def role_labels(self) -> dict[str, str]:
        """`user.is_admin` and `role == "owner"` are different powers that both
        sound like "admin", so the label names the scope — stocktake
        decisions.md #34. Stored values stay owner/member/viewer."""
        return {"owner": f"{self.Tenant} admin", "member": "Member", "viewer": "Viewer"}

    @property
    def role_blurbs(self) -> dict[str, str]:
        return {"owner": self.owner, "member": self.member, "viewer": self.viewer}
