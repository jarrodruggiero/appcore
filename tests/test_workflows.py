"""The workflows: this repository's own, and the ones every application calls.

A release runs only on a tag, and the shared workflows only in another
repository, so the first to notice a mistake in either would be somebody cutting
a version. These read the YAML, hold the callers and the called to each other,
and run the steps that decide something.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from appcore.shell.testing.repository import workflow_problems

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github/workflows"
CALLERS = ROOT / "appcore/shell/repository/dot-github/workflows"
SHA = "0123456789abcdef0123456789abcdef01234567"


def document(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def triggers(path: Path) -> dict:
    # YAML 1.1 reads a bare `on` as true.
    return document(path)[True]


def step(workflow: str, name: str) -> dict:
    """A step of a shared workflow, by its id."""
    return next(one for job in document(WORKFLOWS / workflow)["jobs"].values()
                for one in job["steps"] if one.get("id") == name)


def run(script: str, folder: Path, stand_ins: dict[str, str] | None = None,
        **env) -> tuple[int, dict]:
    """A step's script as Actions runs it, and what it wrote to its outputs.

    `stand_ins` are the commands it must not really run. As functions rather than
    files on the PATH: where /tmp may not hold a program, a file is passed over
    and the real command answers instead."""
    output = folder / "output"
    output.write_text("", encoding="utf-8")
    functions = "".join(f"{name}() {{\n{body}\n}}\n" for name, body in (stand_ins or {}).items())
    done = subprocess.run(
        ["bash", "-e", "-c", functions + script], cwd=folder, capture_output=True, text=True,
        stdin=subprocess.DEVNULL, check=False,
        env={"PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}",
             "GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(folder / "summary"),
             "GITHUB_REPOSITORY": "o/r", "GITHUB_SERVER_URL": "https://github.com", **env})
    return done.returncode, dict(line.split("=", 1) for line in
                                 output.read_text(encoding="utf-8").splitlines())


@pytest.mark.parametrize("name", sorted(path.name for path in WORKFLOWS.glob("*.yml")))
def test_every_workflow_is_pinned_and_holds_no_more_than_it_needs(name):
    assert workflow_problems((WORKFLOWS / name).read_text(encoding="utf-8")) == []


# --------------------------------------------------------------------------- #
# What an application calls
# --------------------------------------------------------------------------- #

LEVELS = {None: 0, "none": 0, "read": 1, "write": 2}


def calls(caller: Path) -> list[tuple[dict, Path]]:
    """Each job of a caller, and the workflow here that it runs."""
    return [(job, WORKFLOWS / re.search(r"/([\w-]+\.yml)@", job["uses"])[1])
            for job in document(caller)["jobs"].values()]


@pytest.mark.parametrize("caller", sorted(CALLERS.glob("*.yml")), ids=lambda one: one.name)
def test_an_application_calls_a_workflow_as_it_asks_to_be_called(caller):
    """A workflow that asks for more than its caller grants, or for an input it is
    not given, does not start at all: no job runs, and nothing says why but the
    Actions page."""
    for job, called in calls(caller):
        asked = triggers(called)["workflow_call"] or {}
        inputs = asked.get("inputs", {})
        given = set(job.get("with") or {})
        assert given <= set(inputs), f"{called.name} takes no {given - set(inputs)}"
        assert {name for name, one in inputs.items() if one.get("required")} <= given

        top = document(called)["permissions"]
        for name, inner in document(called)["jobs"].items():
            for scope, level in inner.get("permissions", top).items():
                assert LEVELS[level] <= LEVELS[job["permissions"].get(scope)], (
                    f"{called.name}'s {name} asks for {scope}: {level}")


def test_every_shared_workflow_is_called():
    called = {workflow.name for caller in CALLERS.glob("*.yml") for _job, workflow in calls(caller)}
    assert called == {path.name for path in WORKFLOWS.glob("app-*.yml")}


def test_only_the_jobs_that_publish_may_write():
    found = {(path.name, name): sorted(scope for scope, level in job["permissions"].items()
                                       if level == "write")
             for path in WORKFLOWS.glob("app-*.yml")
             for name, job in document(path)["jobs"].items() if "permissions" in job}
    assert {job: scopes for job, scopes in found.items() if scopes} == {
        ("app-ci.yml", "dev"): ["packages"],
        ("app-codeql.yml", "analyze"): ["security-events"],
        ("app-docs.yml", "deploy"): ["id-token", "pages"],
        ("app-release.yml", "publish"): ["contents", "packages"],
    }


def test_a_pull_request_never_starts_a_job_that_publishes():
    """Its code is anybody's. A release and the docs are never called for one, and
    `dev` is in the workflow that is."""
    assert document(WORKFLOWS / "app-ci.yml")["jobs"]["dev"]["if"].startswith(
        "github.event_name == 'push' && github.ref == 'refs/heads/main' && ")
    assert sorted(path.name for path in CALLERS.glob("*.yml")
                  if "pull_request" in triggers(path)) == ["ci.yml", "codeql.yml"]


def test_a_new_commit_cancels_the_run_before_it_and_not_itself():
    """The same `concurrency` in the caller and the called would have each cancel
    the other, so only the caller has one."""
    assert [path.name for path in WORKFLOWS.glob("app-*.yml") if "concurrency" in document(path)] == []
    assert [path.name for path in CALLERS.glob("*.yml") if "concurrency" not in document(path)] == [
        "release.yml"]


# --------------------------------------------------------------------------- #
# What CI tests on
# --------------------------------------------------------------------------- #

def test_every_job_that_tests_waits_to_hear_whether_it_needs_to():
    jobs = document(WORKFLOWS / "app-ci.yml")["jobs"]
    tests = ["lint", "appcore", "test", "image", "visual", "hostile"]
    for name in tests:
        assert jobs[name]["needs"] == "tree"
        assert jobs[name]["if"] == "needs.tree.outputs.passed != 'true'"
    # Neither the note that it all passed nor `dev` may come before any of them.
    assert jobs["record"]["needs"] == jobs["dev"]["needs"] == ["tree", *tests]


@pytest.mark.parametrize("workflow", ["app-ci.yml", "app-release.yml"])
def test_the_application_says_which_appcore(workflow, tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        f'[tool.uv.sources]\nappcore = {{ git = "x", rev = "{SHA}" }}\n', encoding="utf-8")
    assert run(step(workflow, "pin")["run"], tmp_path) == (0, {"rev": SHA})


def versions(folder: Path, dockerfile: str, claim: str) -> subprocess.CompletedProcess:
    (folder / "Dockerfile").write_text(dockerfile, encoding="utf-8")
    (folder / "pyproject.toml").write_text(f'[project]\nrequires-python = "{claim}"\n',
                                           encoding="utf-8")
    return subprocess.run([sys.executable, str(ROOT / "tools/python_versions.py"), str(folder)],
                          capture_output=True, text=True, check=False)


def test_the_pythons_come_from_the_dockerfile_and_requires_python(tmp_path):
    """A comment quoting an old base is not a base."""
    done = versions(tmp_path, "# Moved from docker.io/library/python:3.14-slim@sha256:old.\n"
                    "FROM docker.io/library/python:3.15-slim@sha256:a AS build\n", ">=3.13")
    said = dict(line.split("=", 1) for line in done.stdout.splitlines())
    assert (said["shipped"], said["oldest"]) == ("3.15", "3.13"), done.stderr
    assert json.loads(said["supported"]) == ["3.13", "3.14", "3.15"]


@pytest.mark.parametrize("dockerfile, claim, named", [
    ("FROM docker.io/library/python:3.15-slim@sha256:a AS build\n"
     "FROM docker.io/library/python:3.14-slim@sha256:b AS base\n", ">=3.12", "3.14"),
    ("FROM debian:13-slim@sha256:a\n", ">=3.12", "python:3.X-slim"),
    ("FROM docker.io/library/python:3.15-slim@sha256:a\n", "~=3.12", "requires-python"),
    ("FROM docker.io/library/python:3.11-slim@sha256:a\n", ">=3.12", "3.11"),
], ids=["bases-disagree", "no-python-base", "unreadable-claim", "ships-below-the-claim"])
def test_the_pythons_are_refused_rather_than_guessed(tmp_path, dockerfile, claim, named):
    """A half-read answer would test the wrong interpreter and pass."""
    done = versions(tmp_path, dockerfile, claim)
    assert (done.returncode, done.stdout) == (1, "") and named in done.stderr


@pytest.mark.parametrize("found, passed", [("4711", "true"), ("", "false")])
def test_a_tree_that_passed_is_not_tested_again(found, passed, tmp_path):
    gh = f'printf "%s\\n" "$*" > {tmp_path}/asked\nprintf "%s" "{found}"'
    code, said = run(step("app-ci.yml", "passed")["run"], tmp_path, {"gh": gh}, TREE="abc123")
    assert (code, said) == (0, {"passed": passed})
    assert "repos/o/r/actions/artifacts?name=passed-abc123" in (tmp_path / "asked").read_text()


HERE = {"head_repository_id": 1, "repository_id": 1}


@pytest.mark.parametrize("artifacts, passed", [
    ([{"expired": False, "workflow_run": {"id": 4711, **HERE}}], "true"),
    # A fork's pull request runs the workflow as the fork wrote it, and could
    # name an artifact anything.
    ([{"expired": False, "workflow_run": {"id": 4711, **HERE, "head_repository_id": 2}}], "false"),
    ([{"expired": True, "workflow_run": {"id": 4711, **HERE}}], "false"),
    ([], "false"),
])
def test_only_this_repositorys_own_runs_count(artifacts, passed, tmp_path):
    """The step's own filter, on what GitHub would answer."""
    (tmp_path / "answer").write_text(json.dumps({"artifacts": artifacts}), encoding="utf-8")
    assert run(step("app-ci.yml", "passed")["run"], tmp_path,
               {"gh": f'jq -r "$4" {tmp_path}/answer'}, TREE="abc123") == (0, {"passed": passed})


def test_only_a_pull_requests_run_is_noted():
    """Its tree is what a merge lands. A push's has landed already, and one noted
    by it would stand in for tests that a `workflow_dispatch` never ran."""
    jobs = document(WORKFLOWS / "app-ci.yml")["jobs"]
    assert jobs["record"]["if"] == "github.event_name == 'pull_request'"


def test_not_being_able_to_ask_tests_everything(tmp_path):
    assert run(step("app-ci.yml", "passed")["run"], tmp_path, {"gh": "return 1"},
               TREE="abc123") == (0, {"passed": "false"})


@pytest.mark.parametrize("workflow, job", [
    ("app-ci.yml", "test"), ("app-ci.yml", "hostile"), ("app-release.yml", "verify")])
def test_the_database_is_chosen_by_the_applications_own_variable(workflow, job, tmp_path):
    """`innings` reads INNINGS_TEST_DB. A variable nobody reads runs SQLite, and
    says it was Postgres."""
    script = next(one["run"] for one in document(WORKFLOWS / workflow)["jobs"][job]["steps"]
                  if "pytest" in str(one.get("run")))
    uv = f'echo "$INNINGS_TEST_DB $*" >> {tmp_path}/ran'
    code, _ = run(script, tmp_path, {"uv": uv}, APP="innings", BACKEND="postgres",
                  LEG="3.15-postgres", MEASURED="3.12-sqlite")
    assert code == 0
    assert (tmp_path / "ran").read_text().startswith("postgres run pytest tests")


@pytest.mark.parametrize("leg, measured", [("3.12-sqlite", True), ("3.13-sqlite", False)])
def test_coverage_is_enforced_on_one_leg(leg, measured, tmp_path):
    script = next(one["run"] for one in document(WORKFLOWS / "app-ci.yml")["jobs"]["test"]["steps"]
                  if "pytest" in str(one.get("run")))
    run(script, tmp_path, {"uv": f'echo "$*" >> {tmp_path}/ran'}, APP="innings",
        BACKEND="sqlite", LEG=leg, MEASURED="3.12-sqlite")
    assert ("--cov" in (tmp_path / "ran").read_text()) is measured


# --------------------------------------------------------------------------- #
# A release
# --------------------------------------------------------------------------- #

def test_a_release_tests_the_commit_it_publishes():
    """A manual run starts from the default branch and names its tag in `inputs`."""
    jobs = document(WORKFLOWS / "app-release.yml")["jobs"]
    for name in ("verify", "image", "publish"):
        first = jobs[name]["steps"][0]
        assert first["uses"].startswith("actions/checkout@")
        assert first["with"]["ref"] == "${{ inputs.tag || github.ref }}", name
    assert jobs["publish"]["needs"] == ["verify", "image"]


TAGS = ["v0.9.0", "v0.66.3", "v0.67.0", "v0.67.9", "v0.67.10", "v0.68.0-rc1"]


@pytest.mark.parametrize("tag, latest, minor", [
    ("v0.67.10", "true", "true"),       # newer than 0.9.0 and 0.67.9: versions, not text
    ("v0.67.9", "false", "false"),
    ("v0.66.3", "false", "true"),       # the newest 0.66, not the newest
    ("v0.68.0-rc1", "false", "false"),  # a prerelease moves neither
])
def test_latest_follows_the_newest_release_not_the_last_one_built(tmp_path, tag, latest, minor):
    git = "\n".join(f"printf '0000\\trefs/tags/{one}\\n'" for one in TAGS)
    assert run(step("app-release.yml", "newest")["run"], tmp_path, {"git": git}, TAG=tag) == (
        0, {"latest": latest, "minor": minor})


def test_the_notes_name_the_image_as_it_was_pushed(tmp_path):
    """The image's tag has no `v`, so notes that said v1.0.0 would name nothing."""
    assert run(step("app-release.yml", "version")["run"], tmp_path, TAG="v1.0.0") == (
        0, {"number": "1.0.0"})


HELM = shutil.which("helm")


@pytest.mark.skipif(HELM is None, reason="helm is not installed here; CI's runners have it")
def test_the_published_chart_runs_its_own_release(tmp_path):
    """The release's own step, with real Helm packaging what the scaffold writes and
    only the registry stood in for: what it would push deploys the tag's image."""
    chart = tmp_path / "deploy/helm/demo"
    (chart / "templates").mkdir(parents=True)
    (chart / "Chart.yaml").write_text("apiVersion: v2\nname: demo\nversion: 0.0.0\n")
    (chart / "templates/x.yaml").write_text("image: demo:{{ .Chart.AppVersion }}\n")
    helm = (f'case "$1" in push|registry) printf "%s\\n" "$*" >> {tmp_path}/asked; cat > '
            f'{tmp_path}/sent; return 0;; esac\n"{HELM}" "$@"')
    code, _ = run(step("app-release.yml", "chart")["run"], tmp_path, {"helm": helm},
                  APP="demo", VERSION="1.2.3", OWNER="o", ACTOR="a", TOKEN="secret",
                  RUNNER_TEMP=str(tmp_path), HOME=str(tmp_path))
    assert code == 0
    asked = (tmp_path / "asked").read_text(encoding="utf-8")
    assert asked == ("registry login ghcr.io --username a --password-stdin\n"
                     f"push {tmp_path}/demo-1.2.3.tgz oci://ghcr.io/o/charts\n")
    made = subprocess.run([HELM, "template", "demo", str(tmp_path / "demo-1.2.3.tgz")],
                          capture_output=True, text=True, check=True)
    assert "image: demo:1.2.3" in made.stdout


def test_the_chart_is_published_after_the_image_it_names():
    """The other way round, every install fails until the image arrives."""
    steps = document(WORKFLOWS / "app-release.yml")["jobs"]["publish"]["steps"]
    pushed = next(one for one in steps if "build-push-action" in str(one.get("uses")))
    assert steps.index(pushed) < steps.index(step("app-release.yml", "chart"))


@pytest.mark.parametrize("listed, fails, said", [
    ("https://github.com/o/r/releases/tag/v1.0.0", False, (0, {"found": "true"})),
    ("", False, (0, {"found": "false"})),
    # The API failed. "Not found" would go on to write over the notes.
    ("", True, (1, {})),
])
def test_a_release_written_by_hand_keeps_its_notes(tmp_path, listed, fails, said):
    gh = f'printf "%s\\n" "$*" > {tmp_path}/asked\nprintf "%s" "{listed}"\nreturn {int(fails)}'
    assert run(step("app-release.yml", "existing")["run"], tmp_path, {"gh": gh},
               TAG="v1.0.0") == said
    # Every page, drafts included: the lookup by tag skips drafts.
    assert "--paginate repos/o/r/releases" in (tmp_path / "asked").read_text()

    steps = document(WORKFLOWS / "app-release.yml")["jobs"]["publish"]["steps"]
    writer = next(one for one in steps if "action-gh-release" in str(one.get("uses")))
    assert writer["if"] == "steps.existing.outputs.found == 'false'"
    assert steps.index(step("app-release.yml", "existing")) < steps.index(writer)
