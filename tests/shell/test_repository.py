"""The shared files, and what every app's repository is held to.

A small repository is built the way an app's is, and passes everything. Then each
rule is shown the thing it refuses.
"""

from __future__ import annotations

import datetime as dt
import re
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from demo.main import shell as demo

from appcore.shell import configfile, scaffold
from appcore.shell.configfile import KEY_LINE
from appcore.shell.testing.guards import (
    Guarded,
    test_every_default_the_shipped_config_writes_down_is_the_default,
    test_every_setting_is_in_the_shipped_config_or_says_why_not,
    written_settings,
)
from appcore.shell.testing.repository import (
    accidental_headings,
    build_problems,
    dead_links,
    has_carriage_returns,
    headings,
    image_problems,
    left_out_of_the_test_image,
    links_from_the_app,
    missing_pages,
    test_every_link_from_the_app_reaches_the_docs,
    test_every_page_of_the_docs_is_in_the_navigation,
    test_every_workflow_is_pinned_and_holds_no_more_than_it_needs,
    test_no_file_has_windows_line_endings,
    test_no_line_of_the_docs_is_a_heading_by_accident,
    test_no_link_between_the_docs_is_dead,
    test_the_image_is_built_the_way_the_suite_builds_one,
    test_the_project_is_built_from_its_tag_and_pinned_tools,
    test_the_shared_files_are_current,
    test_the_test_image_has_what_the_suite_reads,
    tracked,
    workflow_problems,
)

# They are about an application's repository, which this one is not: the tests
# below run them on one.
for held in (test_every_default_the_shipped_config_writes_down_is_the_default,
             test_every_link_from_the_app_reaches_the_docs,
             test_every_setting_is_in_the_shipped_config_or_says_why_not,
             test_every_page_of_the_docs_is_in_the_navigation,
             test_every_workflow_is_pinned_and_holds_no_more_than_it_needs,
             test_no_file_has_windows_line_endings,
             test_no_line_of_the_docs_is_a_heading_by_accident,
             test_no_link_between_the_docs_is_dead,
             test_the_image_is_built_the_way_the_suite_builds_one,
             test_the_project_is_built_from_its_tag_and_pinned_tools,
             test_the_shared_files_are_current,
             test_the_test_image_has_what_the_suite_reads):
    held.__test__ = False
RULES = [name for name, one in list(globals().items())
         if name.startswith("test_") and getattr(one, "__test__", True) is False]

SHA = "0123456789abcdef0123456789abcdef01234567"
DIGEST = "sha256:" + "0" * 64

PYPROJECT = f'''[project]
name = "demo"
dynamic = ["version"]
[project.urls]
Source = "https://github.com/jarrodruggiero/demo"
[tool.uv]
build-constraint-dependencies = ["hatchling==1.32.4", "hatch-vcs==0.5.0"]
[tool.uv.sources]
appcore = {{ git = "https://github.com/jarrodruggiero/appcore", rev = "{SHA}" }}
[build-system]
requires = ["hatchling", "hatch-vcs"]
[tool.coverage.report]
fail_under = 100
'''

DOCKERFILE = f'''# mirror.gcr.io and chown -R are only talked about in this comment.
FROM ghcr.io/astral-sh/uv:0.13.10@{DIGEST} AS uv
FROM docker.io/library/python:3.15-slim@{DIGEST} AS build
RUN apt-get update && apt-get install -y git
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml ./
RUN uv sync --frozen
FROM build AS build-test
FROM docker.io/library/python:3.15-slim@{DIGEST} AS base
COPY --from=build /srv/demo/.venv ./.venv
COPY pyproject.toml alembic.ini ./
COPY config.yaml ./config.default.yaml
COPY app ./app
FROM base AS test
COPY --chown=1000:1000 tests ./tests
COPY config.yaml ./config.yaml
COPY deploy ./deploy
COPY docs ./docs
COPY README.md SECURITY.md LICENSE mkdocs.yml ./
COPY Dockerfile .dockerignore .gitattributes ./
COPY .github ./.github
FROM base AS runtime
USER 1000:1000
HEALTHCHECK --interval=30s \\
    CMD ["python", "-c", "open('http://127.0.0.1:8000/healthz')"]
'''


@pytest.fixture
def root(tmp_path, app_shell) -> Path:
    """A repository like an app's, with nothing wrong in it."""
    for name, text in {
        "pyproject.toml": PYPROJECT, "Dockerfile": DOCKERFILE, "alembic.ini": "[alembic]\n",
        "README.md": "# Demo\n\nAGPL-3.0. See [LICENSE](LICENSE).\n",
        "deploy/compose/docker-compose.yml": "services: {app: {ports: ['8009:8000']}}\n",
        "docs/index.md": "![Demo](assets/mark.png#only-light)\n\n"
                         "[Set it up](getting-started/setup.md#afterwards).\n",
        "tests/test_it.py": "", "app/static/.keep": "", "LICENSE": "", ".gitignore": "",
    }.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    (tmp_path / "docs/assets").mkdir()
    (tmp_path / "docs/assets/mark.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
    scaffold.write(app_shell, tmp_path)
    pages = sorted(page.relative_to(tmp_path / "docs").as_posix()
                   for page in (tmp_path / "docs").rglob("*.md"))
    (tmp_path / "mkdocs.yml").write_text(
        yaml.safe_dump({"nav": [{"Home": "index.md"}, {"More": pages[1:]}, pages[0]]}),
        encoding="utf-8")
    return tmp_path


@pytest.fixture
def image(root, tmp_path_factory, monkeypatch) -> Path:
    """The same repository as its `test` stage has it: what the Dockerfile copies,
    by the names it gives them, beside a virtualenv and with no git to ask."""
    there = tmp_path_factory.mktemp("image")
    for line in re.findall(r"(?m)^COPY (?!--from)(?:--chown=\S+ )?(.+)$", DOCKERFILE):
        *sources, to = line.split()
        for source in sources:
            copy = shutil.copytree if (root / source).is_dir() else shutil.copy
            copy(root / source, there / to / source if to.endswith("/") else there / to)
    (there / ".venv/lib").mkdir(parents=True)
    (there / ".venv/lib/theirs.py").write_bytes(b"x = 1\r\n")
    monkeypatch.setenv("PATH", str(there / "bin"))
    return there


@pytest.mark.parametrize("where", ["root", "image"])
@pytest.mark.parametrize("rule", RULES)
def test_a_repository_built_by_the_scaffold_passes_every_rule(rule, where, request, app_shell):
    """On a laptop, and in its own image, where CI runs them a second time."""
    globals()[rule](Guarded(app_shell, root=request.getfixturevalue(where)))


def test_all_the_rules_are_tried():
    assert len(RULES) == 12


# --------------------------------------------------------------------------- #
# What the scaffold writes
# --------------------------------------------------------------------------- #

def test_the_guides_are_about_this_app(root):
    setup = (root / "docs/getting-started/setup.md").read_text(encoding="utf-8")
    deploy = (root / "docs/deploy/index.md").read_text(encoding="utf-8")
    invitations = (root / "docs/guides/invitations.md").read_text(encoding="utf-8")

    # The wizard's own steps, in its order, however many there are.
    assert "6. **First garden** — its name" in setup and "7. **Optional features**" in setup
    assert "the parts you can leave out: Compost" in setup and "where Nursery is." in setup
    assert "localhost:8009" in deploy and "ghcr.io/jarrodruggiero/demo:latest" in deploy
    assert "| **Garden admin** | manages the settings and people |" in invitations


def test_the_guide_to_linked_apps_sends_people_to_each_ones_keys(root, app_shell, monkeypatch):
    nursery = app_shell.siblings["nursery"]
    orchard = replace(nursery, key="orchard", name="Orchard", noun="row",
                      keys="Admin → This orchard")
    monkeypatch.setattr(app_shell, "siblings", {"nursery": nursery, "orchard": orchard})
    guide = scaffold.files(app_shell, root)["docs/guides/linked-apps.md"]
    steps = guide[guide.index("## Connecting one"):guide.index("## What it does then")]
    assert steps.endswith("""
2. **Make a key in the other app,** read only:

    - in Nursery: **the menu under your name → Settings → API keys → Create key**
    - in Orchard: **Admin → This orchard → Create key**

3. **Paste it** in Demo, under **Admin → Linked apps**. If the key reaches more
   than one shop or row, you are asked which to read.

""")


def test_a_page_says_nothing_it_was_not_told(root):
    """`{{ … }}` is GitHub's and stays; the scaffold's own marks do not."""
    left = [path.name for path in root.rglob("*")
            if path.is_file() and path.suffix in (".md", ".yml") and "[[" in path.read_text()]
    assert left == []
    ci = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "group: ci-${{ github.ref }}" in ci and f"app-ci.yml@{SHA}" in ci


def test_the_configuration_page_is_the_file_that_ships(root):
    page = (root / "docs/reference/configuration.md").read_text(encoding="utf-8")
    shipped = (root / "config.yaml").read_text(encoding="utf-8").strip()
    assert f"```yaml\n{shipped}\n```" in page


def test_the_shipped_config_has_what_this_app_adds(root):
    """In the words its admin page uses, so a setting is described once."""
    shipped = (root / "config.yaml").read_text(encoding="utf-8")
    written = written_settings(shipped)
    assert written["watering.hour"] == (True, 18) and "# When the taps open." in shipped
    assert written["features.compost"] == (True, True)
    assert written["links.nursery"] == (True, "http://192.0.2.10:8000")
    # What a fresh install starts from: a name, a zone and somewhere to put it.
    assert yaml.safe_load(shipped) == {
        "app_name": "demo", "timezone": "Australia/Melbourne", "auth": None,
        "database": {"type": "sqlite", "path": "/data/demo.db"}}


def _another(option):
    """A value of its kind that the file isn't already showing."""
    return {"text": "Another", "url": "https://nursery.example.test", "int": 3,
            "date": dt.date(2020, 1, 5), "bool": option.name != "auth.cookie_secure",
            "choice": option.choices and option.choices[0],
            "list": ["10.20.0.0/16", "fd00::/8"]}[option.kind]


def _explanations(config: str) -> list[str]:
    return [line for line in config.splitlines()
            if line.lstrip().startswith("#") and not KEY_LINE.match(line)]


@pytest.mark.parametrize("option", demo.config.options, ids=lambda one: one.name)
def test_a_setting_is_written_where_the_shipped_config_explains_it(root, monkeypatch, option):
    """Uncommented in its place. Added after its section it is under the next one's
    heading, and a new section took the last one's commented settings for its own."""
    config = root / "config.yaml"
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(config))
    shipped, value = config.read_text(encoding="utf-8"), _another(option)

    demo.config.save({option.name: value})

    after = config.read_text(encoding="utf-8")
    read = yaml.safe_load(after)
    for key in option.path:
        read = read[key]
    assert read == (str(value) if option.kind == "date" else value)
    before, now = written_settings(shipped), written_settings(after)
    assert list(now) == list(before)
    own = {".".join(option.path[:deep + 1]) for deep in range(len(option.path))}
    assert {name for name in now if now[name] != before[name]} <= own
    assert _explanations(after) == _explanations(shipped)


def test_what_the_wizard_was_told_is_written_where_the_shipped_config_explains_it(
        root, monkeypatch):
    config = root / "config.yaml"
    monkeypatch.setattr(configfile, "CONFIG_FILE", str(config))
    shipped = config.read_text(encoding="utf-8")
    told = {"database": {"type": "postgres", "host": "postgres", "name": "demo", "user": "demo"},
            "timezone": "Europe/Dublin", "features": {"compost": False},
            "auth": {"trusted_proxies": ["10.20.0.0/16"], "cookie_secure": True},
            "links": {"nursery": "http://nursery:8000"}}

    demo.config.write_tree(told)

    after = config.read_text(encoding="utf-8")
    assert list(written_settings(after)) == list(written_settings(shipped))
    assert _explanations(after) == _explanations(shipped)
    read = yaml.safe_load(after)
    assert {key: read[key] for key in told} == {
        **told, "database": told["database"] | {"path": "/data/demo.db"}}


def test_an_edit_or_a_moved_pin_makes_the_shared_files_stale(root, app_shell):
    assert scaffold.stale(app_shell, root) == []
    (root / "SECURITY.md").write_text("mine now\n", encoding="utf-8")
    (root / "docs/guides/invitations.md").unlink()
    assert scaffold.stale(app_shell, root) == ["SECURITY.md", "docs/guides/invitations.md"]
    scaffold.write(app_shell, root)
    pyproject = root / "pyproject.toml"
    pyproject.write_text(PYPROJECT.replace(SHA, "f" * 40), encoding="utf-8")
    # The library and the CI are one revision.
    assert scaffold.stale(app_shell, root) == [
        f".github/workflows/{name}.yml" for name in ("ci", "codeql", "docs", "release")]


def test_an_app_that_reads_from_no_other_has_no_page_about_it(root, app_shell, monkeypatch):
    monkeypatch.setattr(app_shell, "siblings", {})
    found = scaffold.files(app_shell, root)
    assert "docs/guides/linked-apps.md" not in found
    pages = {name: text for name, text in found.items() if name.endswith(".md")}
    assert [name for name, text in pages.items() if "linked-apps" in text] == []


@pytest.mark.slow
def test_the_command_writes_them(root):
    (root / "SECURITY.md").unlink()
    run = [sys.executable, "-m", "appcore.shell.scaffold"]
    here = Path(__file__).parent
    env = {"PYTHONPATH": str(here), "APP_CONFIG_FILE": str(here / "config.test.yaml"),
           "APP_DATABASE__PATH": str(root / "x.db"), "PATH": "/usr/bin:/bin"}
    done = subprocess.run([*run, "demo.main:shell"], cwd=root, env=env, capture_output=True,
                          text=True, check=False)
    assert (done.returncode, done.stdout) == (0, "SECURITY.md\n"), done.stderr
    lost = subprocess.run([*run, "demo.main"], cwd=root, env=env, capture_output=True, text=True,
                          check=False)
    assert lost.returncode == 2 and "app.main:shell" in lost.stderr


# --------------------------------------------------------------------------- #
# The image
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("old, new, says", [
    ("python:3.15-slim@", "python:3.15@", "not a slim Python"),
    ("docker.io/library/python:3.15-slim@", "mirror.gcr.io/library/python:3.15-slim@", "a mirror"),
    ("uv:0.13.10@", "uv@", "names no tag"),
    ("--from=uv /uv", "--from=ghcr.io/astral-sh/uv:0.13.10 /uv", "without a FROM line"),
    ("COPY app ./app", "COPY app ./app\nRUN apt-get install -y git", "git or uv ships"),
    ("COPY app ./app", "COPY app ./app\nRUN uv sync", "git or uv ships"),
    ("COPY app ./app", "COPY --chown=1000:1000 app ./app", "could then rewrite it"),
    ("COPY app ./app", "COPY app ./app\nRUN chown -R 1000 /srv", "could then rewrite it"),
    ("USER 1000:1000", "USER root", "does not run as uid 1000"),
    ("/healthz", "/", "does not say how to tell"),
    (" alembic.ini", "", "alembic.ini is not shipped"),
    ("AS runtime", "AS ships", "expected the stages"),
])
def test_an_image_built_another_way_is_refused(old, new, says):
    assert old in DOCKERFILE
    problems = image_problems(DOCKERFILE.replace(old, new))
    assert problems and says in problems[0], problems


def test_a_folder_the_test_image_does_not_have_is_named(root):
    (root / "tools").mkdir()
    (root / "tools/x.py").write_text("", encoding="utf-8")
    assert left_out_of_the_test_image(DOCKERFILE, tracked(root)) == ["tools"]
    assert left_out_of_the_test_image(
        DOCKERFILE.replace("COPY .github ./.github\n", ""), tracked(root)) == [".github", "tools"]
    # The README links to it, and the links are checked there too.
    assert left_out_of_the_test_image(
        DOCKERFILE.replace(" LICENSE", ""), tracked(root)) == ["LICENSE", "tools"]


def test_what_git_ignores_is_not_the_repositorys(root):
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / ".gitignore").write_text("PLAN.md\n", encoding="utf-8")
    (root / "PLAN.md").write_text("\r\n", encoding="utf-8")
    assert "PLAN.md" not in tracked(root) and "README.md" in tracked(root)


# --------------------------------------------------------------------------- #
# The workflows
# --------------------------------------------------------------------------- #

WORKFLOW = f'''
permissions: {{contents: read}}
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@{SHA} # v7.0.1
        with:
          persist-credentials: false
      - run: uv sync --dev --locked
  ours:
    uses: jarrodruggiero/appcore/.github/workflows/app-ci.yml@{SHA}
    permissions: {{packages: write}}
'''


def test_a_careful_workflow_is_left_alone():
    assert workflow_problems(WORKFLOW) == []


@pytest.mark.parametrize("old, new, says", [
    ("permissions: {contents: read}\njobs", "jobs", "says nothing about permissions"),
    ("{contents: read}\njobs", "{contents: write}\njobs", "every job may write contents"),
    ("{contents: read}\njobs", "write-all\njobs", "every job may write everything"),
    (f"checkout@{SHA} # v7.0.1", "checkout@v7", "not a commit and its version"),
    (" # v7.0.1", "", "not a commit and its version"),
    (f"app-ci.yml@{SHA}", "app-ci.yml@main", "not a commit and its version"),
    ("persist-credentials: false", "fetch-depth: 1", "leaves its token"),
    ("uv sync --dev --locked", "uv sync --dev", "installs what no lock names"),
    ("uv sync --dev --locked", "pip install mkdocs", "installs what no lock names"),
])
def test_a_careless_workflow_is_refused(old, new, says):
    assert old in WORKFLOW
    problems = workflow_problems(WORKFLOW.replace(old, new, 1))
    assert len(problems) == 1 and says in problems[0], problems


# --------------------------------------------------------------------------- #
# The project and the docs
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("old, new, says", [
    ('dynamic = ["version"]', 'version = "0.1.0"', "the tag is it"),
    ('"hatch-vcs==0.5.0"', '"hatch-vcs>=0.5"', "hatch-vcs builds the project"),
    ("fail_under = 100", "fail_under = 92", "below 100"),
])
def test_a_project_built_loosely_is_refused(old, new, says):
    assert old in PYPROJECT
    problems = build_problems(PYPROJECT.replace(old, new))
    assert len(problems) == 1 and says in problems[0], problems


def test_a_heading_is_given_the_id_the_site_gives_it():
    page = "# Reports → FY\n\n```sh\n# not a heading\n```\n\n### `python -m app.x` — get in\n"
    assert headings(page) == {"reports-fy", "python-m-appx-get-in"}


def test_a_link_to_nowhere_is_found(root):
    page = root / "docs/index.md"
    page.write_text("[a](gone.md) [b](deploy/index.md#upgrading) [c](deploy/index.md#up)\n"
                    "[d](https://example.com/x) [e](#here)\n\n```sh\n[f](code.md)\n```\n\n"
                    "## Here\n", encoding="utf-8")
    assert [one.split(" links to ")[1] for one in dead_links(root, [page])] == [
        "gone.md, which isn't there", "deploy/index.md#up, and that page has no such heading"]


def test_a_link_from_the_app_to_a_missing_page_is_found(root, app_shell, tmp_path):
    folder = tmp_path / "templates"
    folder.mkdir()
    (folder / "x.html").write_text(
        '<a href="{{ docs_url }}/guides/invitations/#roles">a</a>'
        '<a href="{{ docs_url }}/guides/invitations/#rules">b</a>'
        '<a href="{{ docs_url }}/deploy/">c</a><a href="{{ docs_url }}/guides/gone/">d</a>'
        '<a href="{{ docs_url }}/{{ f.doc }}">e</a>', encoding="utf-8")
    links = links_from_the_app(app_shell, folder)
    assert [path for _where, path in links] == [
        "guides/invitations/#roles", "guides/invitations/#rules", "deploy/", "guides/gone/"]
    assert missing_pages(root, links) == [
        "x.html links to guides/invitations/#rules, and that page has no such heading",
        "x.html links to guides/gone/, and the docs have no such page"]


def test_a_page_nobody_can_navigate_to_is_found(root, app_shell):
    (root / "docs/guides/secret.md").write_text("# Secret\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="secret"):
        test_every_page_of_the_docs_is_in_the_navigation(Guarded(app_shell, root=root))


def test_a_wrapped_number_is_not_a_heading():
    assert accidental_headings("# Fine\n\nas said in\n#12 above\n#f25050 too\n## Fine\n") == [4, 5]


def test_windows_line_endings_are_noticed_and_a_picture_is_not():
    assert has_carriage_returns(b"x = 1\r\n") is True
    assert has_carriage_returns(b"x = 1\n") is False
    assert has_carriage_returns(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR") is False


def test_this_repositorys_own_docs_link_to_pages_that_are_there():
    root = Path(__file__).parents[2]
    pages = [*root.glob("*.md"), *root.joinpath("docs").glob("*.md")]
    assert len(pages) > 5, "found too few pages to be all of them"
    assert dead_links(root, pages) == []
