"""A file that fills a form in, and what reads it: `Rows.fills_from`.

One harvest on a line: "Peas, 2.5".
"""

from __future__ import annotations

NAME, SITE = "Notebook", "https://example.com/notebook"
HOW = "Write what you picked and its kilos on a line, and choose that file here."
ACCEPT, LARGEST = ".txt", 200


class NotAResult(ValueError):
    """The message is for the person who chose the file."""


def read(data: bytes) -> tuple[str, str]:
    what, comma, kilos = data.decode(errors="replace").partition(",")
    if len(data) > LARGEST or not comma:
        raise NotAResult(f"That isn't a page from {NAME}.")
    return what.strip(), kilos.strip()
