# The applications' CI

An application built on the shell keeps four short workflow files, and the jobs
behind them are here. One set of jobs, of action pins and of reasons, instead of
one in each repository.

| Here | Called by the application's | Does |
| --- | --- | --- |
| `app-ci.yml` | `ci.yml` | ruff, the Helm chart, appcore's own suite at the pinned revision, the tests on every Python and on Postgres, the image with the suite inside it, every page in a browser, every route sent rubbish. On a push to main, publishes `dev` |
| `app-release.yml` | `release.yml` | on a `v*` tag: test it again, push the image for amd64 and arm64, publish the Helm chart, open a Release |
| `app-docs.yml` | `docs.yml` | build `docs/`, and publish it to GitHub Pages |
| `app-codeql.yml` | `codeql.yml` | code scanning |

Everything runs on GitHub's own runners, with the token GitHub gives the job.
There are no secrets to set up.

## Calling them

The four files are written by the [scaffold](shell.md#the-repository) and never
by hand. Each names the revision of appcore that `pyproject.toml` pins, so the
library and the jobs that test it move together:

1. change `rev` in `pyproject.toml`, and run `uv lock`;
2. run `python -m appcore.shell.scaffold app.main:shell`;
3. commit both.

A forgotten second step fails `test_the_shared_files_are_current`.

**The checks have two parts to their names**: `ci / lint`, `ci / image`,
`ci / visual`. That is what a required status check has to be called.

**A private repository** gets everything but the two jobs that need a public
one: Pages is not deployed (the docs are still built, so a dead link still
fails), and code scanning is skipped.

## Python versions: tested, not assumed

CI tests every version `requires-python` claims, from its floor up to the one the
image ships. If one ever has to be dropped, narrow `requires-python`; do not
quietly stop testing it.

Postgres runs on one interpreter, the one the image ships. The interpreter and
the backend are independent, so every combination would be twice the jobs to
learn what these tell us.

No workflow names a version. `tools/python_versions.py` reads the application's
Dockerfile and `requires-python`, so when Dependabot moves the base image, CI
follows.

A new Python can still fail CI for a real reason: a dependency with no wheel for
it yet. Upgrade it in `uv.lock` first, which a Dependabot Docker pull request
cannot do.

## Docker Hub's images, through Google's mirror

GitHub's runners share addresses, and Docker Hub limits anonymous pulls by
address. When the limit is reached, every job that pulls an image fails before a
test has run. So CI pulls through `mirror.gcr.io`, with the same digests, and two
rules follow:

- **The Dockerfile names Docker Hub, not the mirror.** Dependabot reads an
  image's tags from the registry its `FROM` line names, and the mirror lists only
  tags somebody has pulled through it.
- **Every build goes through a buildx builder set up with the mirror.** Plain
  `docker build` uses the daemon's own builder, which pulls from Docker Hub.

## A merge does not run again what its pull request passed

A pull request's run tests the pull request merged into main. Once every job has
passed, it records the tree it tested, as an artifact named `passed-<tree>`. A
push to main that lands the same tree skips the tests and publishes `dev`; one
that lands anything else runs everything. A fork's runs never count, because its
pull request runs the workflow as the fork wrote it.

## Two channels, one branch

| Tag | From | For |
| --- | --- | --- |
| `dev`, `sha-<commit>` | every push to main | trying a change out |
| `X.Y.Z`, `X.Y`, `latest` | a `vX.Y.Z` tag | everybody else |

A prerelease tag (`v1.0.0-rc1`) publishes its own version and leaves `latest`
alone. So does building an older tag again.

**The tag is the version, and nothing in the tree is.** The project reads its
version from the tag, and the chart is packaged with it, as its own version and as
the image it runs. So a release needs no commit first, and there is no number to
forget.

## Changing them

`tests/test_workflows.py` reads the workflows and runs the scripts inside their
steps, because a mistake in one otherwise shows first in somebody's release. A
change here reaches an application when it moves its pin.

`uses:` lines are Dependabot's to move. The two BuildKit image digests are not:
it doesn't read images given to an action, so those are moved by hand, together.

In an application it moves `uv.lock` each week and the Dockerfile's images each
month. It leaves appcore alone: that revision is in `pyproject.toml` and in every
workflow file, and they move together, by hand.
