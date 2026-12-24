"""The files every app's repository has, written from one place.

The workflows that call the suite's CI, the annotated config.yaml, the guides that
say the same thing in every app (setting it up, invitations, single sign-on,
running it, the security model), the icon. An app writes them with

    python -m appcore.shell.scaffold app.main:shell

and commits them, so that its repository reads like any other and its docs are
its own pages. `test_the_shared_files_are_current` in `testing/repository.py`
writes them again in memory and compares, which is how a forgotten run, or an
edit made in the wrong repository, is noticed.

What is an app's own is never here: its README, what its pages do, its
Dockerfile, which Dependabot moves on its own.
"""

from __future__ import annotations

import importlib
import sys
import tomllib
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from . import branding, configfile

TEMPLATES = Path(__file__).parent / "repository"

# The files are markdown and GitHub's YAML, where `{{ … }}` is already taken, and
# where escaping would be a mistake: only a name ending in .html or .xml gets it.
# An unknown word is an error: a page with a hole in it reads as finished.
_env = Environment(
    loader=FileSystemLoader(TEMPLATES), undefined=StrictUndefined,
    autoescape=select_autoescape(),
    variable_start_string="[[", variable_end_string="]]",
    block_start_string="[%", block_end_string="%]",
    comment_start_string="[!#", comment_end_string="#!]",
    trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)


def _where(template: str) -> str:
    """`dot-github/…` is `.github/…`: a hidden file is one a package can lose."""
    return "/".join("." + part[4:] if part.startswith("dot-") else part
                    for part in template.split("/"))


def _own_settings(shell) -> dict[str, list[tuple[str, str, str]]]:
    """The settings this app has and no other does, by the heading they are under:
    each one's key, its default as YAML writes it, and what the page says of it."""
    found: dict[str, list[tuple[str, str, str]]] = {}
    defaults = type(shell.settings).model_construct()
    for one in shell.config.options:
        if one in configfile.SHARED or one.path[0] in ("features", "links"):
            continue
        *under, key = one.path
        value = defaults
        for part in one.path:
            value = getattr(value, part)
        said = "" if value is None else " " + yaml.safe_dump(value).partition("\n")[0]
        found.setdefault(".".join(under), []).append((key, said, one.blurb))
    return found


def _words(shell, root: Path) -> dict:
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    compose = yaml.safe_load(
        (root / "deploy/compose/docker-compose.yml").read_text(encoding="utf-8"))
    repo = project["project"]["urls"]["Source"]
    return {
        "app": shell.name, "key": shell.key, "words": shell.words,
        "steps": shell.wizard.steps,
        "features": list(shell.features.all),
        "siblings": list(shell.siblings.values()), "own": _own_settings(shell),
        "repo": repo, "image": repo.replace("https://github.com/", "ghcr.io/"),
        # The revision the app pins, so its CI and its library move together.
        "appcore": project["tool"]["uv"]["sources"]["appcore"]["rev"],
        # What somebody running it from the compose file would open.
        "port": str(compose["services"]["app"]["ports"][0]).split(":")[0],
    }


def files(shell, root: Path) -> dict[str, str]:
    """What each shared file should hold, by its path in the repository."""
    words = _words(shell, root)
    # First, because the page about settings shows all of it.
    config = _env.get_template("config.yaml").render(words)
    words["config"] = config.strip()
    found = {"app/static/icon.svg": shell.brand.icon_svg(), "config.yaml": config}
    for page in sorted(TEMPLATES.rglob("*")):
        template = page.relative_to(TEMPLATES).as_posix()
        if page.is_dir() or (template.endswith("linked-apps.md") and not shell.siblings):
            continue
        found[_where(template)] = _env.get_template(template).render(words)
    return found


def stale(shell, root: Path) -> list[str]:
    """The shared files that are missing, or are not what they should be."""
    return [name for name, text in files(shell, root).items()
            if not (root / name).is_file()
            or (root / name).read_text(encoding="utf-8") != text]


def write(shell, root: Path, chrome: str | None = None) -> list[str]:
    """Write them all, and the pictures too given a Chrome to draw with."""
    changed = stale(shell, root)
    for name, text in files(shell, root).items():
        if name in changed:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding="utf-8")
    if chrome:
        changed += branding.write_files(shell.brand, root, chrome)
    return changed


def main(argv: list[str]) -> int:
    if not argv or ":" not in argv[0]:
        print("python -m appcore.shell.scaffold app.main:shell [--pictures]", file=sys.stderr)
        return 2
    module, name = argv[0].split(":")
    sys.path.insert(0, str(Path.cwd()))
    shell = getattr(importlib.import_module(module), name)
    chrome = None
    if "--pictures" in argv:
        from .testing.browser import find_chrome  # noqa: PLC0415 - a test helper

        chrome = find_chrome()
        if chrome is None:
            print("no headless Chrome on this machine to draw with", file=sys.stderr)
            return 1
    for one in write(shell, Path.cwd(), chrome):
        print(one)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
