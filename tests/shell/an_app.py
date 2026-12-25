"""A repository like an app's, with nothing wrong in it."""

from __future__ import annotations

from pathlib import Path

import yaml

from appcore.shell import scaffold

SHA = "0123456789abcdef0123456789abcdef01234567"
DIGEST = "sha256:" + "0" * 64

PYPROJECT = f'''[project]
name = "demo"
description = "What grows where, and when to pick it"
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
COPY README.md SECURITY.md LICENSE mkdocs.yml ca_profile.xml ./
COPY Dockerfile .dockerignore .gitattributes ./
COPY .github ./.github
FROM base AS runtime
USER 1000:1000
HEALTHCHECK --interval=30s \\
    CMD ["python", "-c", "open('http://127.0.0.1:8000/healthz')"]
'''

README = """<picture>
  <img src="docs/assets/mark.png" alt="Demo" width="600">
</picture>

A garden planner, for gardens & allotments.

It answers one question: **what grows [where](docs/index.md)**.

> **Not gardening advice.**

## Licence

AGPL-3.0. See [LICENSE](LICENSE).
"""

COMPOSE = """services:
  app:
    image: ghcr.io/jarrodruggiero/demo:latest
    ports: ["8009:8000"]
"""


def build(root: Path, shell) -> Path:
    """What an app keeps itself, and what the scaffold writes for it."""
    for name, text in {
        "pyproject.toml": PYPROJECT, "Dockerfile": DOCKERFILE, "alembic.ini": "[alembic]\n",
        "README.md": README, "deploy/compose/docker-compose.yml": COMPOSE,
        "docs/index.md": "![Demo](assets/mark.png#only-light)\n\n"
                         "[Set it up](getting-started/setup.md#afterwards).\n",
        "tests/test_it.py": "", "app/static/.keep": "", "LICENSE": "", ".gitignore": "",
    }.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    (root / "docs/assets").mkdir()
    (root / "docs/assets/mark.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
    scaffold.write(shell, root)
    pages = sorted(page.relative_to(root / "docs").as_posix()
                   for page in (root / "docs").rglob("*.md"))
    (root / "mkdocs.yml").write_text(
        yaml.safe_dump({"nav": [{"Home": "index.md"}, {"More": pages[1:]}, pages[0]]}),
        encoding="utf-8")
    return root
