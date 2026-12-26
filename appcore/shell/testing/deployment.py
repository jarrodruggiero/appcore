"""What an app is deployed with, held to working: its chart, its Kubernetes
manifest, its templates for a NAS and its alert rules.

Read from the files the scaffold wrote, and taken the way `guards.py` is, by the
same test file:

    from appcore.shell.testing.deployment import *  # noqa: F403

An app that isn't built on the shell gives them a `guarded` of its own, whose shell is
anything with a `key`, a `name`, its `settings` and `published()`.

None of these files is run by a test suite, so what is wrong with one is found by
whoever installs it. Alert rules are the worst: one that can never fire looks
exactly like a system that is healthy.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

HELM = shutil.which("helm")
needs_helm = pytest.mark.skipif(
    HELM is None, reason="helm is not installed here; CI's runners have it")

# What a chart from a clone is told to run: any release will do.
RELEASE = "image.tag=1.2.3"
DATABASES = {
    "sqlite": (),
    "postgres": ("database.postgres.host=db", "database.postgres.existingSecret=db"),
}


# --------------------------------------------------------------------------- #
# Kubernetes
# --------------------------------------------------------------------------- #

def _refused(settings, config: dict) -> list[str]:
    """What the app would say to this config.yaml before it stopped."""
    try:
        settings(**config)
    except ValidationError as error:
        return [f"the app refuses {'.'.join(map(str, one['loc']))}: {one['msg']}"
                for one in error.errors()]
    return []


def workload_problems(manifests: str, settings) -> list[str]:
    """What is wrong with a Deployment and the pieces around it, whichever way they
    were made. `settings` is the app's own, which stops at one it doesn't know."""
    of = {one["kind"]: one for one in yaml.safe_load_all(manifests) if one}
    spec = of["Deployment"]["spec"]
    pod = spec["template"]["spec"]
    [container] = pod["containers"]
    volumes = {one["name"]: one for one in pod["volumes"]}
    mounted = {one["mountPath"]: volumes[one["name"]] for one in container["volumeMounts"]}
    config = yaml.safe_load(of["ConfigMap"]["data"]["config.yaml"])
    problems = _refused(settings, config)

    # One writer on SQLite, one process that remembers which forms it has answered,
    # and a volume a second pod can't have.
    if spec["replicas"] != 1 or spec["strategy"] != {"type": "Recreate"}:
        problems.append("two pods could run at once")
    if pod.get("securityContext", {}).get("fsGroup") != 1000:
        problems.append("the volume would be root's, and the app runs as uid 1000")
    probes = [container[one]["httpGet"]["path"] for one in ("livenessProbe", "readinessProbe")]
    if probes != ["/healthz", "/readyz"]:
        problems.append(f"the probes ask {probes}")

    # What is named in one place and has to be there in another.
    folder = {"ConfigMap": "/config", "PersistentVolumeClaim": "/data"}
    for kind, path in folder.items():
        named = mounted.get(path, {})
        claim = named.get("configMap", {}).get("name") \
            or named.get("persistentVolumeClaim", {}).get("claimName")
        if claim != of[kind]["metadata"]["name"]:
            problems.append(f"{path} is not the {kind} that is made here")
    env = {one["name"]: one.get("value") for one in container["env"]}
    if env.get("APP_CONFIG_FILE") != "/config/config.yaml":
        problems.append("the app isn't told where its configuration is")
    if env.get("TZ") != config["timezone"]:
        problems.append("the container's clock and the app's are in different zones")
    if not config["database"].get("path", "/data/").startswith("/data/"):
        problems.append("the database is not on the volume")
    labels = spec["template"]["metadata"]["labels"]
    for one, selector in (("Deployment", spec["selector"]["matchLabels"]),
                          ("Service", of["Service"]["spec"]["selector"])):
        if not selector.items() <= labels.items():
            problems.append(f"the {one} doesn't find the pod")
    if "Ingress" in of:
        [rule] = of["Ingress"]["spec"]["rules"]
        backend = rule["http"]["paths"][0]["backend"]["service"]
        if (backend["name"], backend["port"]["number"]) != (
                of["Service"]["metadata"]["name"], of["Service"]["spec"]["ports"][0]["port"]):
            problems.append("the Ingress doesn't lead to the Service")
    return problems


def manifest_problems(text: str, settings) -> list[str]:
    """The same of the plain manifest, which also has to say what to change."""
    problems = workload_problems(text, settings)
    lines = text.splitlines()
    images = [at for at, line in enumerate(lines) if line.strip().startswith("image:")]
    # `latest` is pulled on every start, so a restart would upgrade the app, and
    # migrate its database, with no backup taken first.
    if not all(lines[at].endswith(":CHANGE-ME")
               and any("CHANGE ME" in line for line in lines[at - 6:at]) for at in images):
        problems.append("it runs a release nobody chose")
    return problems


def helm(*args) -> subprocess.CompletedProcess:
    return subprocess.run([HELM, *map(str, args)], capture_output=True, text=True, check=False)


def _set(*values: str) -> list[str]:
    return [part for one in values for part in ("--set", one)]


def chart_problems(chart: Path, settings, database: str) -> list[str]:
    """What is wrong with an install of it on one database, behind an ingress."""
    # Under every name it could have: an app takes only the one it knows.
    secure = ("auth.trustedProxies={10.42.0.0/16}", "auth.cookieSecure=true")
    values = _set(RELEASE, f"database.type={database}", *DATABASES[database],
                  "ingress.enabled=true", *secure)
    linted = helm("lint", "--strict", chart, *values)
    if linted.returncode:
        return [linted.stdout + linted.stderr]
    made = helm("template", chart.name, chart, *values)
    return [made.stderr] if made.returncode else workload_problems(made.stdout, settings)


def chart_lets_through(chart: Path) -> list[str]:
    """What it should refuse and doesn't. Installed from a clone it has no release to
    run. And whoever turns an ingress on believes TLS is looking after the session."""
    return [what for what, values in (
        ("an install that names no release", []),
        ("an ingress with nothing said about TLS", _set(RELEASE, "ingress.enabled=true")),
    ) if helm("template", chart.name, chart, *values).returncode == 0]


# --------------------------------------------------------------------------- #
# A NAS
# --------------------------------------------------------------------------- #

def nas_problems(folder: Path, image: str, port: str) -> list[str]:
    """What is wrong with the Unraid and CasaOS templates: neither says so itself."""
    problems = []
    [template] = (folder / "unraid").glob("*.xml")
    unraid = ET.parse(template).getroot()  # noqa: S314 - the repository's own file
    asked = {one.get("Target"): one for one in unraid.findall("Config")}
    if unraid.findtext("Repository") != image:
        problems.append("Unraid pulls another image")
    if asked["8000"].text != port or asked["8000"].get("Default") != port:
        problems.append("Unraid offers another port than Compose does")
    if not {"/data", "TZ", "APP_CONFIG_FILE"} <= set(asked):
        problems.append("Unraid doesn't ask where to keep the data, or for the timezone")
    # Its appdata belongs to 99:100, and nothing there starts a container again.
    if unraid.findtext("ExtraParams") != "--user 99:100 --restart=unless-stopped":
        problems.append("Unraid runs it as somebody who can't write, or only once")
    problems += [f"Unraid's {one.get('Name')} starts as something other than its default"
                 for one in asked.values() if one.text != one.get("Default")]

    casaos = yaml.safe_load((folder / "casaos/docker-compose.yml").read_text(encoding="utf-8"))
    [(name, service)] = casaos["services"].items()
    shown = casaos["x-casaos"]
    if service["image"] != f"{image}:latest":
        problems.append("CasaOS pulls another image")
    if service["ports"][0]["published"] != port or shown["port_map"] != port:
        problems.append("CasaOS offers another port than Compose does")
    if shown["main"] != name or "/data" not in {one["target"] for one in service["volumes"]}:
        problems.append("CasaOS doesn't know which service it is, or keeps no data")
    return problems


# --------------------------------------------------------------------------- #
# Alert rules
# --------------------------------------------------------------------------- #

def alert_problems(folder: Path, name: str, key: str, published: set[str]) -> list[str]:
    """What is wrong with the rules for an app. `published` is every metric it has,
    by its whole name."""
    plain, operator = (yaml.safe_load((folder / one).read_text(encoding="utf-8"))
                       for one in ("prometheus-rules.yaml", "prometheusrule.yaml"))
    readme = (folder / "README.md").read_text(encoding="utf-8")
    rules = [rule for group in plain["groups"] for rule in group["rules"]]
    problems = [] if rules else ["there are no rules"]
    if operator["spec"]["groups"] != plain["groups"]:
        problems.append("the two files hold different rules")
    # Applied without a word and never evaluated, if the operator's selector misses it.
    if not operator["metadata"]["labels"].get("release"):
        problems.append("nothing for the operator to pick the rules up by")
    called = [rule["alert"] for rule in rules]
    problems += [f"{one} is there twice" for one in sorted(set(called)) if called.count(one) > 1]
    for rule in rules:
        alert = rule["alert"]
        # Valid PromQL over a metric that isn't there is empty, and silent for ever.
        problems += [f"{alert} watches {metric}, which is never published" for metric in
                     sorted(set(re.findall(rf"\b{key}_\w+", rule["expr"])) - published)]
        if not alert.startswith(name):
            problems.append(f"{alert} could be anybody's: names are shared")
        if "for" not in rule:
            problems.append(f"{alert} fires on one missed scrape")
        if rule["labels"].get("severity") not in ("critical", "warning", "info"):
            problems.append(f"{alert} doesn't say how bad it is")
        if not rule["annotations"].get("summary", "").strip():
            problems.append(f"{alert} doesn't say what is wrong")
        if f"`{alert}`" not in readme:
            problems.append(f"{alert} is not in the README")
    return problems


# --------------------------------------------------------------------------- #
# The checks
# --------------------------------------------------------------------------- #

def test_the_kubernetes_manifest_runs_the_app(guarded):
    text = (guarded.root / f"deploy/kubernetes/{guarded.shell.key}.yaml").read_text(encoding="utf-8")
    assert manifest_problems(text, type(guarded.shell.settings)) == []


@needs_helm
@pytest.mark.parametrize("database", sorted(DATABASES))
def test_the_chart_runs_the_app(guarded, database):
    chart = guarded.root / "deploy/helm" / guarded.shell.key
    assert chart_problems(chart, type(guarded.shell.settings), database) == []


@needs_helm
def test_the_chart_refuses_what_would_go_wrong_quietly(guarded):
    assert chart_lets_through(guarded.root / "deploy/helm" / guarded.shell.key) == []


def test_the_nas_templates_run_the_app(guarded):
    compose = yaml.safe_load((guarded.root / "deploy/compose/docker-compose.yml").read_text(
        encoding="utf-8"))["services"]["app"]
    assert nas_problems(guarded.root / "deploy/nas", compose["image"].partition(":")[0],
                        str(compose["ports"][0]).split(":")[0]) == []


def test_the_alert_rules_watch_what_the_app_publishes(guarded):
    shell = guarded.shell
    published = {f"{shell.key}_{one.name}" for one in shell.published()}
    assert alert_problems(guarded.root / "deploy/monitoring", shell.name, shell.key,
                          published) == []
