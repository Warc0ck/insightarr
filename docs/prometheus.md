# Optional Prometheus metrics

1. In **Settings → API Access**, create a dedicated **Prometheus** key for the desired instances and save it in a protected file on the Prometheus server.
2. Select **Enable Prometheus metrics** and choose **Save metrics**. This endpoint is off by default. Keys need the metrics permission even when it is on.
3. Adapt this [scrape configuration](https://prometheus.io/docs/prometheus/latest/configuration/configuration/) on a private HTTPS network. Use a valid peer certificate.

[Open the example file `prometheus.yaml`](examples/prometheus.yaml)

All names start with `insightarr_`. Per-instance series have only a numeric `service_id` label. The scope follows the key. Disabled instances are excluded. There are no media, task, address or error labels.

- `services_enabled`

  Number of enabled services in scope

- `service_up`

  Recent online or partial connection (1), recent failure (0)

- `collection_partial`

  Latest fresh check was incomplete (1) or otherwise (0)

- `collector_duration_seconds`

  Elapsed time for a fresh service probe including optional log evidence, excluding the database commit and RSS reconciliation. This differs from the status-request latency.

- `active_incidents`

  Open incidents in scope, independent of personal dismissals in 0.8.1

- `queue_size`

  Reported manager queue size

- `rss_runs_24h`

  Confirmed Managed completions in the last day

- `rss_misses_24h`

  Missed Managed starts including failed commands in the last day

- `byparr_timeouts_total`

  Raw HTTP 408 counter from the latest Byparr check

The Byparr per-instance metric is a counter. It can reset on upstream restart. Use `sum(rate(insightarr_byparr_timeouts_total[15m]))` to calculate a rate across independent instances. All remaining series are gauges. Missing or stale live samples are omitted, including unavailable counters. Zero is a measured value. The RSS series require a Managed period.

Aggregate gauges use the prefix `insightarr_sum_` for observed samples, with `insightarr_sum_byparr_timeouts` for the sum of current counters. A changing population can lower this gauge. Collection time uses `insightarr_max_collector_duration_seconds`. Check availability and sample counts before comparing totals. Turn metrics off and revoke the key when removing the integration. No Prometheus or Grafana installation is required to run Insightarr.
