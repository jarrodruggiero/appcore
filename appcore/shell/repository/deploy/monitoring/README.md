# Alert rules

[[ app ]] never alerts you about anything: it sends no mail and talks to no push
service, and the Helm chart installs no monitoring. These are rules for a Prometheus
you already run.

| File | For |
| --- | --- |
| `prometheus-rules.yaml` | Plain Prometheus: name it under `rule_files:` |
| `prometheusrule.yaml` | The Prometheus Operator: `kubectl apply -f` |

They hold the same rules.

## What they need

### The metrics endpoint

Off by default:

```yaml
metrics:
  enabled: true
```

With the Helm chart that goes under `extraConfig`. Restart, and
`curl http://[[ key ]].example.com/metrics` answers.

Nobody has to sign in to read it, because a scraper has nothing to sign in with. That
is why turning it on is up to you, and why **it says how the app is and nothing of
what is in it**:

| Metric | Type | What it says |
| --- | --- | --- |
[% for one in series %]
| `[[ key ]]_[[ one.name ]]` | [[ one.kind ]] | [[ one.help ]] |
[% endfor %]

A time that hasn't come yet is left out rather than given as zero.

```yaml
- job_name: [[ key ]]
  static_configs:
    - targets: ["[[ key ]].example.com:[[ port ]]"]
```

On Kubernetes, scraping by annotation, put these on the Service (`service.annotations`
in the chart):

```yaml
prometheus.io/scrape: "true"
prometheus.io/port: "8000"      # the container's, not the Service's
prometheus.io/path: "/metrics"
```

### A blackbox exporter, for the availability rules

**A request with no session has to be refused**, so the healthy answer is a
`[[ refusal ]]`, and a `200` is the alarm. An ordinary "expect 2xx" check fires while
everything is fine and stays quiet when it isn't.

```yaml
# blackbox.yml
modules:
  http_[[ refusal ]]:
    prober: http
    http:
      valid_status_codes: [[ "[" ]][[ refusal ]][[ "]" ]]
[% if refusal != 401 %]
      follow_redirects: false     # a [[ refusal ]] to the sign-in page is the refusal
[% endif %]
```

```yaml
# prometheus.yml
- job_name: [[ key ]]-auth
  metrics_path: /probe
  params:
    module: [http_[[ refusal ]]]
  static_configs:
    - targets: ["http://[[ key ]].example.com"]
  relabel_configs:
    - source_labels: [__address__]
      target_label: __param_target
    - source_labels: [__param_target]
      target_label: instance
    - target_label: __address__
      replacement: blackbox-exporter:9115
```

Probe `/`, not `/healthz`. That one is open to everybody by design, so it says nothing
about whether the rest is shut.

### kube-state-metrics, for the Kubernetes rules

If your cluster already alerts on pods that keep restarting and volumes that fill up,
delete that group rather than hear about each twice.

## The alerts

Delete the ones that can't be true for you. The rules find the app by
`job="[[ key ]]"` and `namespace="[[ key ]]"`; change those to match yours.

| Alert | Fires when | Severity |
| --- | --- | --- |
[% if siblings %]
| `[[ app ]]LinkedAppsFailing` | Another app couldn't be read, three times in a day | warning |
[% endif %]
| `[[ app ]]DatabaseUnreachable` | The database hasn't answered for 10 minutes | critical |
| `[[ app ]]LoginGateOpen` | A request from nobody was answered | critical |
| `[[ app ]]Unreachable` | The app hasn't answered for 5 minutes | critical |
| `[[ app ]]MetricsTargetDown` | `/metrics` can't be read for 10 minutes | warning |
| `[[ app ]]CrashLooping` | Three restarts in 15 minutes | critical |
| `[[ app ]]VolumeAlmostFull` | The data volume is over 85% full | critical |

If you keep only one, keep `[[ app ]]LoginGateOpen`. The others say the app isn't
working. That one says it is working for people who shouldn't have it.

There is no rule about the figures in the app, because that would mean publishing them
to an address anybody can read, and none about backups, because how you make them is
yours: whatever does it, alert on that.
