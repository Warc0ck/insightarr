# Connect Byparr

1. Confirm that the Insightarr container can read compatible Prometheus text measurements directly from the instance's `/metrics` endpoint. Keep this endpoint on a trusted network. No API key, Prometheus server or Grafana installation is required.
2. In **Settings → Services → Add Service → Byparr**, enter a unique **Name** and the base **URL**, for example `https://services.example/byparr`. Omit the final `/metrics`. Insightarr appends it. This connection has no **API Key** field.
3. Choose **Test** and inspect **Test capabilities**. Check browser capacity, queue and request counters. Keep **Enable collection** selected, choose **Save** and open **Monitoring → your instance → Timeouts**.

## Access and collection

The collector only needs GET access to that metrics endpoint. It does not launch browsers or change Byparr options. This upstream measurement source is independent of [Insightarr's optional metrics endpoint](../prometheus.md). Polls normally start at least 15 seconds apart.

Insightarr stores connection details, the latest selected gauges and counters, timeout baselines, measured increments and queue depth. It discards the raw metrics response. Timeout intervals and queue depth samples last 90 days, as do closed incidents, gaps and hourly performance summaries. Minute coverage and individual checks last 31 days. Daily summaries last 365 days.

## Outages and removal

- Failed checks retry after at least 30 seconds. Readings become stale at 90 seconds. Check the endpoint, data format and [supported measurements](../search-monitoring.md#read-the-metrics) if a metric is missing. A login page cannot provide these samples.
- Three measured HTTP 408 responses in a rolling 15-minute window on one instance open a warning. A missing sample or reset can make the count incomplete. Review [the recovery rules](../search-monitoring.md#when-a-timeout-warning-opens-and-recovers) before interpreting a quiet period.
- Open the connection in **Settings → Services**. Clear **Enable collection** and **Save** to preserve history. Re-enabling starts a new baseline. **Remove** deletes associated history after confirmation. Previous backups may retain it. Prowlarr and RSS schedules are unaffected.
