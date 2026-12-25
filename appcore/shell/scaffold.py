"""The files every app's repository has, written from one place.

The workflows that call the suite's CI, the annotated config.yaml, the guides that
say the same thing in every app (setting it up, invitations, single sign-on,
running it, the security model), the icon, and everything it is deployed with: a
Helm chart, a Kubernetes manifest, templates for a NAS, alert rules. An app
writes them with

    python -m appcore.shell.scaffold app.main:shell

and commits them, so that its repository reads like any other and its docs are
its own pages. `test_the_shared_files_are_current` in `testing/repository.py`
writes them again in memory and compares, which is how a forgotten run, or an
edit made in the wrong repository, is noticed.

What is an app's own is never here: its README, what its pages do, its
Dockerfile, which Dependabot moves on its own.

An app that isn't built on the shell can still be deployed like the others: it
fills in a `Deployed` and writes what `deployment` gives it.
"""

from __future__ import annotations

import importlib
import re
import sys
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from . import branding, configfile

TEMPLATES = Path(__file__).parent / "repository"
# What `deployment` writes, which needs no more of an app than `Deployed` says.
DEPLOYMENT = ("ca_profile.xml", "deploy/", "docs/deploy/")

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


@dataclass(frozen=True)
class Deployed:
    """An app, as the files that deploy it see it."""

    key: str
    name: str
    tenant: str               # what it calls one: "plan"
    config: str               # the config.yaml that ships
    series: tuple             # metrics.Series: what /metrics publishes
    siblings: tuple = ()      # links.Sibling: the apps it reads from
    docs_url: str = ""        # its site, where it has one
    refusal: int = 401        # what somebody with no session is answered
    # Whether the wizard writes config.yaml and `app.recover` lets people back in.
    on_shell: bool = True


def _templates() -> Iterator[str]:
    """Each template's name, in order. A `.part` is a piece of the others."""
    for page in sorted(TEMPLATES.rglob("*")):
        if page.is_file() and page.suffix != ".part":
            yield page.relative_to(TEMPLATES).as_posix()


def _where(template: str, key: str) -> str:
    """Where a template's file goes. `dot-github/…` is `.github/…`, because a
    hidden file is one a package can lose, and KEY is the app's."""
    return "/".join("." + part[4:] if part.startswith("dot-") else part.replace("KEY", key)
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


def _introduction(readme: str) -> str:
    """What the README says before its first heading, warning or list, in one
    paragraph and without its marks: the few lines a store shows of an app."""
    said = re.split(r"(?m)^(?:>|#{2,} |[-|] )", re.sub(r"(?s)<picture>.*?</picture>", "", readme))
    text = re.sub(r"(?m)^# .*$", "", said[0])
    return " ".join(re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).replace("*", "").split())


def _project(root: Path) -> dict:
    """What the repository says of itself."""
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    compose = yaml.safe_load(
        (root / "deploy/compose/docker-compose.yml").read_text(encoding="utf-8"))
    repo = project["project"]["urls"]["Source"]
    owner, _, _name = repo.removeprefix("https://github.com/").partition("/")
    return {
        "about": project["project"]["description"],
        "overview": _introduction((root / "README.md").read_text(encoding="utf-8")),
        "repo": repo, "image": repo.replace("https://github.com/", "ghcr.io/"),
        "charts": f"oci://ghcr.io/{owner}/charts",
        "raw": repo.replace("github.com", "raw.githubusercontent.com") + "/main",
        # The revision the app pins, so its CI and its library move together.
        "appcore": project["tool"]["uv"]["sources"]["appcore"]["rev"],
        # What somebody running it from the compose file would open.
        "port": str(compose["services"]["app"]["ports"][0]).split(":")[0],
    }


def deployment(app: Deployed, root: Path) -> dict[str, str]:
    """What it is deployed with, by path: a chart, a manifest, templates for a NAS,
    alert rules, and the guide to them."""
    words, ships = _project(root), yaml.safe_load(app.config)
    guide = "docs/deploy/index.md"
    words |= {
        "app": app.name, "key": app.key, "tenant": app.tenant, "on_shell": app.on_shell,
        "siblings": app.siblings, "series": app.series, "refusal": app.refusal,
        "config": app.config.strip(), "app_name": ships["app_name"],
        "database": ships["database"]["path"], "file": Path(ships["database"]["path"]).name,
        # Every setting is in the config that ships, commented out or not.
        "cookie_secure": "cookie_secure:" in app.config,
        "guide": f"{app.docs_url}/deploy/" if app.docs_url else
                 f"{words['repo']}/blob/main/{guide}",
    }
    # Two files hold the same rules, because each Prometheus takes its own.
    words["groups"] = _env.get_template("deploy/monitoring/groups.part").render(words).rstrip()
    return {_where(one, app.key): _env.get_template(one).render(words)
            for one in _templates() if one.startswith(DEPLOYMENT)}


def deployed(shell) -> Deployed:
    """An app built on the shell, to deploy."""
    return Deployed(
        key=shell.key, name=shell.name, tenant=shell.words.tenant, config=_config(shell),
        series=tuple(shell.published()), siblings=tuple(shell.siblings.values()),
        docs_url=shell.docs_url)


def _words(shell) -> dict:
    return {
        "app": shell.name, "key": shell.key, "words": shell.words,
        "steps": shell.wizard.steps, "features": list(shell.features.all),
        "siblings": list(shell.siblings.values()), "own": _own_settings(shell),
    }


def _config(shell) -> str:
    return _env.get_template("config.yaml").render(_words(shell))


def files(shell, root: Path) -> dict[str, str]:
    """What each shared file should hold, by its path in the repository."""
    # The page about settings shows all of the config that ships.
    words = _project(root) | _words(shell) | {"config": _config(shell).strip()}
    found = {"app/static/icon.svg": shell.brand.icon_svg()}
    for template in _templates():
        if template.startswith(DEPLOYMENT) or (
                template.endswith("linked-apps.md") and not shell.siblings):
            continue
        found[_where(template, shell.key)] = _env.get_template(template).render(words)
    return found | deployment(deployed(shell), root)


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
