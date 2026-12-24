"""What somebody typed, as the value it stands for, or a message saying why not.

    typed.figure("$612,345.67", Balance.amount, "Balance", least=0)
    typed.day("2026-07-01", "Date", last=clock.today())
    typed.whole("65", "Age", 18, 99)
    typed.choice("super", KINDS, "Kind")

Each gives None when nothing was typed, because whether that will do is the
form's own question; `needed` asks it. Each refuses with one of `Refused`, whose
message names the field, so a route is one `try` around all of them.

A figure is taken as it is written on a statement, because that is where it is
copied from: a money box that empties itself when a dollar sign is pasted into it
makes somebody retype what they have in front of them. For the same reason such a
box is `type="text" inputmode="decimal"` and not `type="number"`.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable
from decimal import Decimal

from . import money
from .textfield import TextError, fit

Refused = (money.FigureError, TextError)

# Digits, or digits grouped in threes. A comma anywhere else may be somebody's
# decimal point, and guessing which would be out by a thousand.
_GROUPED = re.compile(r"-?[0-9]{1,3}(,[0-9]{3})+(\.[0-9]*)?")
_ISO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def figure(text, column, name: str, *, least=None, most=None) -> Decimal | None:
    raw = re.sub(r"\s", "", str(text or "")).replace(money.symbol(), "", 1).removesuffix("%")
    if not raw:
        return None
    if _GROUPED.fullmatch(raw):
        raw = raw.replace(",", "")
    value = money.parse(raw, column, name, typed=str(text))
    _between(value, name, least, most)
    return value


def whole(text, name: str, least: int, most: int) -> int | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    if not re.fullmatch(r"-?[0-9]{1,9}", raw):
        raise TextError(f"{name}: that is not a whole number")
    _between(int(raw), name, least, most)
    return int(raw)


def day(text, name: str, *, first: dt.date | None = None,
        last: dt.date | None = None) -> dt.date | None:
    """A date as a browser sends one: a year, a month and a day."""
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        # Its own check first: `fromisoformat` also reads weeks and bare digits.
        value = dt.date.fromisoformat(raw if _ISO.fullmatch(raw) else "")
    except ValueError:
        raise TextError(f"{name}: that is not a date") from None
    if first is not None and value < first:
        raise TextError(f"{name}: has to be {said(first)} or later")
    if last is not None and value > last:
        raise TextError(f"{name}: has to be {said(last)} or earlier")
    return value


def choice(text, choices: Iterable[str], name: str) -> str | None:
    raw = str(text or "").strip()
    if raw and raw not in set(choices):
        raise TextError(f"{name}: choose one from the list")
    return raw or None


def words(text, column, name: str) -> str | None:
    return fit(text, column, name)


def needed(value, name: str):
    """The value, or a refusal when there is none."""
    if value is None:
        raise TextError(f"{name} is needed")
    return value


def said(day: dt.date) -> str:
    """A date as a person writes one."""
    return f"{day.day} {day:%b %Y}"


def shown(value: Decimal | float | None) -> str:
    """A figure as it goes back in its box: grouped, and no cents unless there are
    some."""
    if value is None:
        return ""
    value = Decimal(str(value))
    return f"{value:,.0f}" if value == value.to_integral_value() else f"{value:,.2f}"


def _between(value, name: str, least, most) -> None:
    if least is not None and most is not None and not least <= value <= most:
        raise TextError(f"{name}: has to be between {least:,} and {most:,}")
    if least is not None and value < least:
        raise TextError(f"{name}: has to be {least:,} or more")
    if most is not None and value > most:
        raise TextError(f"{name}: has to be {most:,} or less")
