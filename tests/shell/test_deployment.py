"""What an app is deployed with: that what the scaffold writes would work, and
that each check refuses the thing it is there for.

The chart is rendered by the real Helm wherever there is one, which is every
runner CI has.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
import yaml
from an_app import PYPROJECT

from appcore.shell import scaffold
from appcore.shell.metrics import Series
from appcore.shell.testing.deployment import (
    DATABASES,
    alert_problems,
    chart_lets_through,
    chart_problems,
    helm,
    manifest_problems,
    nas_problems,
    needs_helm,
    test_the_alert_rules_watch_what_the_app_publishes,
    test_the_chart_refuses_what_would_go_wrong_quietly,
    test_the_chart_runs_the_app,
    test_the_kubernetes_manifest_runs_the_app,
    test_the_nas_templates_run_the_app,
)
from appcore.shell.testing.guards import Guarded, identifying
from appcore.shell.testing.repository import dead_links

IMAGE = "ghcr.io/jarrodruggiero/demo"
for held in (test_the_alert_rules_watch_what_the_app_publishes,
             test_the_chart_refuses_what_would_go_wrong_quietly, test_the_chart_runs_the_app,
             test_the_kubernetes_manifest_runs_the_app, test_the_nas_templates_run_the_app):
    held.__test__ = False


@pytest.fixture
def settings(app_shell):
    return type(app_shell.settings)


@pytest.fixture
def published(app_shell):
    return {f"demo_{one.name}" for one in app_shell.published()}


# --------------------------------------------------------------------------- #
# What the scaffold writes
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("siblings", [True, False])
def test_what_the_scaffold_writes_would_work(tmp_path_factory, app_shell, monkeypatch, siblings):
    import an_app  # noqa: PLC0415 - beside this file

    if not siblings:
        monkeypatch.setattr(app_shell, "siblings", {})
    root = an_app.build(tmp_path_factory.mktemp("app"), app_shell)
    guarded = Guarded(app_shell, root=root)
    test_the_alert_rules_watch_what_the_app_publishes(guarded)
    test_the_kubernetes_manifest_runs_the_app(guarded)
    test_the_nas_templates_run_the_app(guarded)
    rules = (root / "deploy/monitoring/prometheus-rules.yaml").read_text(encoding="utf-8")
    assert ("DemoLinkedAppsFailing" in rules) is siblings
    assert list(root.rglob("*.part")) == [], "a piece of the others is no file of its own"


@needs_helm
@pytest.mark.parametrize("database", sorted(DATABASES))
def test_the_chart_it_writes_installs(root, app_shell, database):
    guarded = Guarded(app_shell, root=root)
    test_the_chart_runs_the_app(guarded, database)
    test_the_chart_refuses_what_would_go_wrong_quietly(guarded)


@needs_helm
def test_an_install_is_named_for_the_app_once(root):
    """`helm install demo` is demo. Under another name it says both."""
    def named(release: str) -> str:
        made = helm("template", release, root / "deploy/helm/demo", "--set", "image.tag=1.2.3")
        return yaml.safe_load(made.stdout.partition("\n---\n")[0])["metadata"]["name"]

    assert (named("demo"), named("mine")) == ("demo", "mine-demo")


@needs_helm
def test_a_setting_the_chart_has_never_heard_of_reaches_the_app(root, tmp_path):
    """Merged into its section, not over it."""
    more = tmp_path / "values.yaml"
    more.write_text("extraConfig: {metrics: {enabled: true}, auth: {cookie_secure: true}}\n",
                    encoding="utf-8")
    made = helm("template", "demo", root / "deploy/helm/demo", "--set", "image.tag=1.2.3",
                "--set", "auth.trustedProxies={10.42.0.0/16}", "--values", more)
    config = next(yaml.safe_load(one["data"]["config.yaml"])
                  for one in yaml.safe_load_all(made.stdout) if one["kind"] == "ConfigMap")
    assert config["metrics"] == {"enabled": True}
    assert config["auth"] == {"cookie_secure": True, "trusted_proxies": ["10.42.0.0/16"]}


def test_the_stores_say_what_the_readme_and_the_project_do(root):
    unraid = (root / "deploy/nas/unraid/demo.xml").read_text(encoding="utf-8")
    casaos = yaml.safe_load((root / "deploy/nas/casaos/docker-compose.yml").read_text())
    said = ("A garden planner, for gardens & allotments. "
            "It answers one question: what grows where.")
    assert casaos["x-casaos"]["description"]["en_US"] == said
    assert " ".join(said.split()[:9]).replace("&", "&amp;") in " ".join(unraid.split())
    assert casaos["x-casaos"]["tagline"]["en_US"] == "What grows where, and when to pick it"
    chart = yaml.safe_load((root / "deploy/helm/demo/Chart.yaml").read_text(encoding="utf-8"))
    assert chart["description"] == "What grows where, and when to pick it"
    # The release says which it is, so nothing here can be a release behind.
    assert "appVersion" not in chart


def test_the_introduction_is_what_comes_before_anything_else():
    assert scaffold._introduction("# Demo\n\nA garden\nplanner.\n\n- a list\n\nMore.\n") == (
        "A garden planner.")


@pytest.fixture
def elsewhere(tmp_path):
    """An app that isn't built on the shell, and what it is deployed with."""
    from an_app import COMPOSE, README  # noqa: PLC0415 - beside this file

    for name, text in {"pyproject.toml": PYPROJECT, "README.md": README, "LICENSE": "",
                       "deploy/compose/docker-compose.yml": COMPOSE}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    app = scaffold.Deployed(
        key="demo", name="Demo", tenant="plot", refusal=303, on_shell=False,
        config="app_name: Demo\ntimezone: Australia/Melbourne\n"
               "database:\n  type: sqlite\n  path: /data/Demo.db\n",
        series=(Series("database_ready", "Whether it answers.", "gauge", 1),
                Series("link_sync_failures_total", "Failures.", "counter", 0)),
        siblings=(SimpleNamespace(key="nursery", name="Nursery"),))
    for name, text in scaffold.deployment(app, tmp_path).items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


def test_an_app_not_built_on_the_shell_is_deployed_like_the_others(elsewhere):
    monitoring = elsewhere / "deploy/monitoring"
    assert alert_problems(monitoring, "Demo", "demo",
                          {"demo_database_ready", "demo_link_sync_failures_total"}) == []
    assert nas_problems(elsewhere / "deploy/nas", IMAGE, "8009") == []
    every = {path.relative_to(elsewhere).as_posix(): path.read_text(encoding="utf-8")
             for path in elsewhere.rglob("*") if path.is_file()}
    # Its wizard writes no config.yaml, it has no way back in by hand, no such
    # setting, and no site for its docs.
    absent = re.compile(r"app\.recover|cookie_?secure|demo-config:/config|demo\.db", re.I)
    assert {name: found for name, text in every.items()
            if (found := absent.findall(text.replace("Demo.db", "")))} == {}
    assert "/blob/main/docs/deploy/index.md#backing-up" in every[
        "deploy/helm/demo/templates/NOTES.txt"]
    assert "path: /data/Demo.db" in every["deploy/kubernetes/demo.yaml"]
    assert "http_303" in every["deploy/monitoring/README.md"]
    assert dead_links(elsewhere, sorted(elsewhere.glob("deploy/**/*.md"))
                      + sorted(elsewhere.glob("docs/**/*.md"))) == []


def test_nothing_it_writes_is_anybodys(root):
    assert {path.name: found for path in (root / "deploy").rglob("*")
            if path.is_file() and (found := identifying(path.read_text(encoding="utf-8")))} == {}


# --------------------------------------------------------------------------- #
# What is refused
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("old, new, says", [
    ("replicas: 1", "replicas: 2", "two pods could run"),
    ("type: Recreate", "type: RollingUpdate", "two pods could run"),
    ("fsGroup: 1000", "fsGroup: 0", "the volume would be root's"),
    ("{path: /readyz,", "{path: /healthz,", "the probes ask"),
    ("configMap: {name: demo-config}", "configMap: {name: demo}", "/config is not the ConfigMap"),
    ("claimName: demo-data", "claimName: data", "/data is not the PersistentVolumeClaim"),
    ("value: /config/config.yaml}", "value: /config/x.yaml}", "where its configuration is"),
    ("{name: TZ, value: Australia/Melbourne}", "{name: TZ, value: UTC}", "different zones"),
    ("path: /data/demo.db", "path: /config/demo.db", "not on the volume"),
    ("matchLabels: {app: demo}", "matchLabels: {app: other}", "the Deployment doesn't find"),
    ("selector: {app: demo}", "selector: {app: other}", "the Service doesn't find"),
    ("port: {number: 80}", "port: {number: 8000}", "doesn't lead to the Service"),
    ("trusted_proxies: []", "trusted_proxy: []", "the app refuses auth.trusted_proxy"),
    ('nursery: ""', 'orchard: ""', "the app refuses links.orchard"),
    ("      type: sqlite\n", "      type: sqlite\n      pth: x\n", "the app refuses database.pth"),
    (":CHANGE-ME", ":latest", "a release nobody chose"),
    ("CHANGE ME to the release", "the release", "a release nobody chose"),
])
def test_a_manifest_that_would_not_work_is_refused(root, settings, old, new, says):
    text = (root / "deploy/kubernetes/demo.yaml").read_text(encoding="utf-8")
    assert manifest_problems(text, settings) == []
    assert text.count(old) == 1, old
    problems = manifest_problems(text.replace(old, new), settings)
    assert len(problems) == 1 and says in problems[0], problems


@needs_helm
@pytest.mark.parametrize("name, old, new, says", [
    ("values.yaml", "database:\n", "database:\n\tx: 1\n", "converting YAML"),
    ("templates/configmap.yaml", '"trusted_proxies"', '"trusted_proxy"',
     "the app refuses auth.trusted_proxy"),
    ("templates/deployment.yaml", "type: Recreate", "type: RollingUpdate", "two pods could run"),
    ("templates/ingress.yaml", ".Values.service.port", "8000", "doesn't lead to the Service"),
    ("templates/service.yaml", 'selectorLabels" .', 'labels" .', "the Service doesn't find"),
])
def test_a_chart_that_would_not_work_is_refused(root, settings, name, old, new, says):
    chart = root / "deploy/helm/demo"
    text = (chart / name).read_text(encoding="utf-8")
    assert old in text
    (chart / name).write_text(text.replace(old, new), encoding="utf-8")
    problems = chart_problems(chart, settings, "sqlite")
    assert len(problems) == 1 and says in problems[0], problems


@needs_helm
def test_a_chart_that_refuses_nothing_is_noticed(root):
    chart = root / "deploy/helm/demo"
    for template in chart.rglob("*"):
        if template.is_file():
            text = template.read_text(encoding="utf-8")
            template.write_text(re.sub(r"\{\{- fail .*?-?\}\}", "", text), encoding="utf-8")
    assert chart_lets_through(chart) == [
        "an install that names no release", "an ingress with nothing said about TLS"]


@pytest.mark.parametrize("name, old, new, says", [
    ("unraid/demo.xml", f"<Repository>{IMAGE}<", "<Repository>x<", "Unraid pulls another image"),
    ("unraid/demo.xml", 'Default="8009" Mode="tcp"', 'Default="8000" Mode="tcp"',
     "Unraid offers another port"),
    ("unraid/demo.xml", 'Target="TZ"', 'Target="ZONE"', "or for the timezone"),
    ("unraid/demo.xml", "--user 99:100 ", "", "somebody who can't write"),
    ("unraid/demo.xml", ">/data/config.yaml<", ">/config/config.yaml<", "than its default"),
    ("casaos/docker-compose.yml", f"image: {IMAGE}:latest", "image: x", "CasaOS pulls another"),
    ("casaos/docker-compose.yml", 'port_map: "8009"', 'port_map: "8000"', "another port"),
    ("casaos/docker-compose.yml", "target: /data", "target: /var", "keeps no data"),
])
def test_a_nas_template_that_would_not_work_is_refused(root, name, old, new, says):
    folder = root / "deploy/nas"
    text = (folder / name).read_text(encoding="utf-8")
    assert nas_problems(folder, IMAGE, "8009") == [] and text.count(old) == 1, old
    (folder / name).write_text(text.replace(old, new), encoding="utf-8")
    problems = nas_problems(folder, IMAGE, "8009")
    assert problems and says in problems[0], problems


@pytest.mark.parametrize("old, new, says", [
    ("demo_link_sync_failures_total", "demo_link_sync_failure_total", "never published"),
    ("alert: DemoUnreachable", "alert: Unreachable", "could be anybody's"),
    ("alert: DemoUnreachable", "alert: DemoLoginGateOpen", "is there twice"),
    ("alert: DemoUnreachable", "alert: DemoUnheard", "is not in the README"),
    ("        for: 1h\n", "", "fires on one missed scrape"),
    ("for: 1h\n        labels:\n          severity: warning",
     "for: 1h\n        labels:\n          severity: bad", "how bad it is"),
    ('summary: "Demo is not answering"', 'summary: ""', "what is wrong"),
])
def test_a_rule_that_would_never_help_is_refused(root, published, old, new, says):
    folder = root / "deploy/monitoring"
    assert alert_problems(folder, "Demo", "demo", published) == []
    # In both files, which are held to be the same as well.
    for name, deeper in (("prometheus-rules.yaml", ""), ("prometheusrule.yaml", "  ")):
        text = (folder / name).read_text(encoding="utf-8")
        was, now = ("\n".join(deeper + line if line and at else line
                              for at, line in enumerate(one.split("\n"))) for one in (old, new))
        if old.startswith(" "):
            was, now = deeper + was, now
        assert text.count(was) == 1, was
        (folder / name).write_text(text.replace(was, now), encoding="utf-8")
    problems = alert_problems(folder, "Demo", "demo", published)
    assert problems and says in problems[0], problems


def test_the_two_files_of_rules_are_held_to_each_other(root, published):
    folder = root / "deploy/monitoring"
    operator = folder / "prometheusrule.yaml"
    text = operator.read_text(encoding="utf-8")
    operator.write_text(text.replace(">= 3", ">= 4").replace("    release:", "    mine:"),
                        encoding="utf-8")
    assert alert_problems(folder, "Demo", "demo", published) == [
        "the two files hold different rules", "nothing for the operator to pick the rules up by"]
    (folder / "prometheus-rules.yaml").write_text("groups: []\n", encoding="utf-8")
    operator.write_text(re.sub(r"(?s)  groups:.*", "  groups: []\n", text), encoding="utf-8")
    assert alert_problems(folder, "Demo", "demo", published) == ["there are no rules"]
