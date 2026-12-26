"""What every app's repository is held to: its image, its workflows, its docs.

Read from the files, and taken the way `guards.py` is, by the same test file:

    from appcore.shell.testing.guards import *  # noqa: F403
    from appcore.shell.testing.repository import *  # noqa: F403

Each rule here is something that went wrong once in the suite's first app, and
none of them shows until a release, or until somebody follows a link.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
import unicodedata
from pathlib import Path

import yaml

from .. import scaffold

SHELL_TEMPLATES = Path(__file__).parent.parent / "templates"


# --------------------------------------------------------------------------- #
# The image
# --------------------------------------------------------------------------- #

def _instructions(dockerfile: str) -> str:
    """A Dockerfile without its comments, which may quote what it doesn't do."""
    return "\n".join(line for line in dockerfile.splitlines()
                     if not line.lstrip().startswith("#"))


def _stages(dockerfile: str) -> dict[str, str]:
    """Each stage's instructions, its FROM line included, by name."""
    parts = re.split(r"(?m)^(?=FROM )", _instructions(dockerfile))
    return {found[1]: part for part in parts
            if (found := re.match(r"FROM\s+\S+\s+AS\s+(\S+)", part))}


def image_problems(dockerfile: str) -> list[str]:
    """What is wrong with how the image is built, beyond a missing digest."""
    stages = _stages(dockerfile)
    if not {"build", "base", "test", "runtime"} <= set(stages):
        return [f"expected the stages build, base, test and runtime, found {sorted(stages)}"]
    pulled = re.findall(r"(?m)^FROM\s+(\S+)", _instructions(dockerfile))
    images = [one for one in pulled if one not in stages]
    copied = re.findall(r"(?m)^COPY\s+--from=(\S+)", _instructions(dockerfile))
    problems = []
    # With a digest alone Dependabot follows `latest`, the full image: ten times
    # the size, and with compilers, so what starts building from source passes.
    problems += [f"{one} is not a slim Python with its tag beside its digest" for one in images
                 if "/python" in one and not re.search(r"/python:3\.\d+-slim@sha256:", one)]
    problems += [f"{one} names no tag for Dependabot to follow" for one in images
                 if not re.search(r":[\w.-]+@sha256:", one)]
    # Dependabot reads tags from the registry on the FROM line, and a mirror
    # lists only the ones somebody has pulled through it.
    problems += [f"{one} is named as a mirror's" for one in images if "mirror." in one]
    # …and it reads FROM lines and nothing else.
    problems += [f"{one} is copied from without a FROM line of its own" for one in copied
                 if one not in stages]
    ships = stages["base"] + stages["runtime"]
    if re.search(r"/uv\b|uv sync|apt-get install[^\n]*\bgit\b", ships):
        problems.append("git or uv ships in the image: they belong in the build stage")
    if re.search(r"--chown|chown -R", ships):
        problems.append("the code is given to the user it runs as, who could then rewrite it")
    if not re.search(r"(?m)^USER 1000:1000$", stages["runtime"]):
        problems.append("the runtime stage does not run as uid 1000")
    if not re.search(r"(?m)^HEALTHCHECK [^\n]*\n\s+CMD [^\n]*/healthz", stages["runtime"]):
        problems.append("the runtime stage does not say how to tell it is healthy")
    if not re.search(r"(?m)^COPY [^\n]*\balembic\.ini\b", stages["base"]):
        problems.append("alembic.ini is not shipped, and the docs run alembic in the container")
    return problems


def tracked(root: Path) -> list[str]:
    """Every file git tracks or would, or every one there is in the test image,
    which has the files and neither their history nor git."""
    try:
        said = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=root, capture_output=True, check=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        caches = {".venv", ".pytest_cache", ".ruff_cache", ".hypothesis", "__pycache__"}
        return [path.relative_to(root).as_posix() for path in root.rglob("*")
                if path.is_file() and not caches & set(path.relative_to(root).parts)]
    return [one for one in said.stdout.decode().split("\0") if one and (root / one).is_file()]


# What the suite never reads, so the image that runs it does without.
UNREAD = frozenset({".gitignore"})


def left_out_of_the_test_image(dockerfile: str, files: list[str]) -> list[str]:
    """Top-level files and folders the `test` stage does not have. The suite reads
    the repository, so one it is missing makes that run a different run, and it
    has reported success over nothing."""
    stages = _stages(dockerfile)
    copied = set()
    for line in re.findall(r"(?m)^COPY\s+(?!--from)(.+)$", stages["base"] + stages["test"]):
        # What each is called there as well: config.yaml ships under two names,
        # and in the image itself the second is one more file.
        named = [part for part in line.split() if not part.startswith("--")]
        copied |= {one.strip("./").split("/")[0] if one != "." else "." for one in named}
    return sorted({one.split("/")[0] for one in files} - {
        name for name in {one.split("/")[0] for one in files}
        if name.strip("./") in copied} - UNREAD)


def test_the_image_is_built_the_way_the_suite_builds_one(guarded):
    assert image_problems((guarded.root / "Dockerfile").read_text(encoding="utf-8")) == []


def test_the_test_image_has_what_the_suite_reads(guarded):
    dockerfile = (guarded.root / "Dockerfile").read_text(encoding="utf-8")
    assert left_out_of_the_test_image(dockerfile, tracked(guarded.root)) == []


# --------------------------------------------------------------------------- #
# The workflows
# --------------------------------------------------------------------------- #

# `owner/repo@<commit>  # vX.Y.Z`, as Dependabot writes and updates them.
PINNED = re.compile(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}")
# A machine GitHub lends for one job and then throws away.
LENT = re.compile(r"ubuntu-(latest|\d\d\.04(-arm)?)")
# The suite's own, which are pinned by the revision pyproject.toml names.
OURS = "jarrodruggiero/appcore/.github/workflows/"


def _writes(permissions) -> list[str]:
    if isinstance(permissions, str):
        return ["everything"] if permissions == "write-all" else []
    return sorted(scope for scope, level in (permissions or {}).items() if level == "write")


def workflow_problems(text: str) -> list[str]:
    """What is wrong with a workflow, read from its YAML."""
    document = yaml.safe_load(text)
    problems = []
    if "permissions" not in document:
        problems.append("says nothing about permissions, so gets the repository's default")
    elif _writes(document["permissions"]):
        problems.append(f"every job may write {', '.join(_writes(document['permissions']))}")
    for name, job in (document.get("jobs") or {}).items():
        # Anybody's pull request runs its own code in these, once this is public.
        runner = job.get("runs-on")
        if "uses" not in job and not (isinstance(runner, str) and LENT.fullmatch(runner)):
            problems.append(f"{name} runs on {runner}, not on a machine GitHub throws away")
        steps = job.get("steps") or []
        uses = [one["uses"] for one in (job, *steps) if "uses" in one]
        for action in uses:
            if action.startswith("./"):
                continue
            named = re.search(rf"uses:\s+{re.escape(action)}\s+#\s+v\d+\.\d+\.\d+\s*$", text, re.M)
            # A tag can be moved to other code by whoever controls it, and the
            # next run would run that with this repository's token.
            if not PINNED.fullmatch(action) or not (named or action.startswith(OURS)):
                problems.append(f"{name} uses {action}, which is not a commit and its version")
        for step in steps:
            given = step.get("with") or {}
            if str(step.get("uses", "")).startswith("actions/checkout@") \
                    and given.get("persist-credentials") is not False:
                problems.append(f"{name} leaves its token in .git/config for every later step")
            for line in str(step.get("run") or "").splitlines():
                if re.search(r"\bpip install\b", line) or (
                        "uv sync" in line and not re.search(r"--(locked|frozen)\b", line)):
                    problems.append(f"{name} installs what no lock names: {line.strip()}")
    return problems


def test_every_workflow_is_pinned_and_holds_no_more_than_it_needs(guarded):
    found = {path.name: workflow_problems(path.read_text(encoding="utf-8"))
             for path in sorted((guarded.root / ".github/workflows").glob("*.yml"))}
    assert found, "no workflow was found to check"
    assert {name: problems for name, problems in found.items() if problems} == {}


# --------------------------------------------------------------------------- #
# What builds the project
# --------------------------------------------------------------------------- #

def build_problems(pyproject: str) -> list[str]:
    """The version comes from the tag, and what builds the project is pinned."""
    project = tomllib.loads(pyproject)
    problems = []
    if "version" in project["project"] or "version" not in project["project"].get("dynamic", []):
        problems.append("the version is written here, where a release forgets it; the tag is it")
    # uv.lock holds what the project installs, not what builds it.
    pins = {pin.split("==")[0] for pin in
            project["tool"]["uv"].get("build-constraint-dependencies", []) if "==" in pin}
    problems += [f"{name} builds the project at whatever version is newest" for name in
                 sorted({re.match(r"[\w.-]+", one)[0] for one in
                         project["build-system"]["requires"]} - pins)]
    if project["tool"]["coverage"]["report"].get("fail_under") != 100:
        problems.append("coverage may fall below 100")
    return problems


def test_the_project_is_built_from_its_tag_and_pinned_tools(guarded):
    assert build_problems((guarded.root / "pyproject.toml").read_text(encoding="utf-8")) == []


# --------------------------------------------------------------------------- #
# The docs
# --------------------------------------------------------------------------- #

def _prose(page: str) -> str:
    """A page without its code, where `#` starts a comment rather than a heading."""
    return re.sub(r"(?ms)^( *)```.*?^\1```$", "", page)


def _slug(heading: str) -> str:
    """The id a heading is given, by MkDocs and by GitHub, for these docs."""
    value = unicodedata.normalize("NFKD", heading).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[-\s]+", "-", re.sub(r"[^\w\s-]", "", value).strip().lower())


def headings(page: str) -> set[str]:
    return {_slug(found) for found in re.findall(r"(?m)^#{1,6} (.+)$", _prose(page))}


def dead_links(root: Path, pages: list[Path]) -> list[str]:
    """Links between the repository's own pages that go nowhere."""
    problems = []
    for page in pages:
        for link in re.findall(r"\]\(([^)\s]+)\)", _prose(page.read_text(encoding="utf-8"))):
            if re.match(r"[a-z]+:", link):
                continue
            path, _, anchor = link.partition("#")
            target = (page.parent / path).resolve() if path else page
            if not target.exists():
                problems.append(f"{page.relative_to(root)} links to {link}, which isn't there")
            # A picture's `#only-dark` is for the theme, not a place in it.
            elif anchor and target.suffix == ".md" \
                    and anchor not in headings(target.read_text(encoding="utf-8")):
                problems.append(f"{page.relative_to(root)} links to {link}, "
                                "and that page has no such heading")
    return problems


def _nav(root: Path) -> set[str]:
    found = set()

    def walk(node):
        if isinstance(node, str):
            found.add(node)
        for one in node.values() if isinstance(node, dict) else \
                node if isinstance(node, list) else ():
            walk(one)

    walk(yaml.safe_load((root / "mkdocs.yml").read_text(encoding="utf-8"))["nav"])
    return found


def links_from_the_app(shell, *folders: Path) -> list[tuple[str, str]]:
    """(where, docs path) for each link a page or a feature makes to the docs."""
    found = [("a feature", one.doc) for one in shell.features.all if one.doc]
    for folder in folders:
        for template in sorted(folder.rglob("*.html")):
            found += [(template.name, path) for path in re.findall(
                r"\{\{\s*docs_url\s*\}\}/([^\"'{}\s]+)", template.read_text(encoding="utf-8"))]
    return found


def missing_pages(root: Path, links: list[tuple[str, str]]) -> list[str]:
    """Links from the app to a page, or a heading, the docs don't have. A 404 at
    the end of "More information" is worse than the paragraph it replaced."""
    problems = []
    for where, link in links:
        path, _, anchor = link.partition("#")
        page = next((one for one in (root / "docs" / path.strip("/") / "index.md",
                                     root / "docs" / f"{path.strip('/')}.md") if one.is_file()),
                    None)
        if page is None:
            problems.append(f"{where} links to {link}, and the docs have no such page")
        elif anchor and anchor not in headings(page.read_text(encoding="utf-8")):
            problems.append(f"{where} links to {link}, and that page has no such heading")
    return problems


def _pages(root: Path) -> list[Path]:
    return sorted([*root.joinpath("docs").rglob("*.md"), *root.glob("*.md"),
                   *root.joinpath(".github").glob("*.md")])


def test_every_link_from_the_app_reaches_the_docs(guarded):
    links = links_from_the_app(guarded.shell, SHELL_TEMPLATES, guarded.app_dir / "templates")
    assert links, "no link to the docs was found to check"
    assert missing_pages(guarded.root, links) == []


def test_every_page_of_the_docs_is_in_the_navigation(guarded):
    docs = guarded.root / "docs"
    there = {page.relative_to(docs).as_posix() for page in docs.rglob("*.md")}
    assert _nav(guarded.root) == there


def test_no_link_between_the_docs_is_dead(guarded):
    names = set(tracked(guarded.root))
    pages = [page for page in _pages(guarded.root)
             if page.relative_to(guarded.root).as_posix() in names]
    assert dead_links(guarded.root, pages) == []


def accidental_headings(page: str) -> list[int]:
    """Lines that begin `#12 …`, which MkDocs reads as a heading: a paragraph
    that wrapped before a decision's number rendered as one in the middle."""
    return [number for number, line in enumerate(page.splitlines(), 1)
            if re.match(r"#[^#\s]", line)]


def test_no_line_of_the_docs_is_a_heading_by_accident(guarded):
    found = {page.name: accidental_headings(page.read_text(encoding="utf-8"))
             for page in _pages(guarded.root)}
    assert {name: lines for name, lines in found.items() if lines} == {}


# --------------------------------------------------------------------------- #
# The files
# --------------------------------------------------------------------------- #

def has_carriage_returns(content: bytes) -> bool:
    """A text file with a CR in it. A NUL in the first 8 KB is git's own test for
    a binary one, and those may."""
    return b"\0" not in content[:8000] and b"\r" in content


def test_no_file_has_windows_line_endings(guarded):
    """A change once arrived as 325 files, every line of each changed. Python
    reads them happily, so nothing else notices."""
    assert [name for name in tracked(guarded.root)
            if has_carriage_returns((guarded.root / name).read_bytes())] == []


def test_the_shared_files_are_current(guarded):
    """Written by the scaffold, so an edit made here is an edit lost, and one made
    in appcore reaches this repository only when it is run."""
    assert scaffold.stale(guarded.shell, guarded.root) == [], (
        "run: python -m appcore.shell.scaffold app.main:shell")
