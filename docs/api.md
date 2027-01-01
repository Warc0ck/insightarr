# Read-only API v1

Use **Settings → API Access** on a normal installation. The external API reads stored measurements. Requests cannot change schedules, acknowledge alerts, refresh services or deliver reports. Insightarr records approximate key use separately, at most once a minute when the database is available.

API credentials have no personal dismissals. A user's **Dismiss** leaves the API count unchanged. A grant missing a media manager also hides mixed library, download client, Prowlarr and Byparr activity. Connectivity can remain visible while history or counters are unavailable.

## Connect a client

1. Choose **Add API Key**, name the client and choose a profile. Use **Homepage** for the [summary widget](homepage.md), **Health Check** for uptime monitoring, **Home Assistant** for status, service and alert reads, **Home Assistant Extended** to add live measurements, worker health and scheduling, **Statistics** for aggregates or **Prometheus** for [metrics](prometheus.md). **Full Read Access** grants every external read permission. Adjust individual permissions with **Custom**.
2. Select all current and future services or specific instances. A fixed selection does not expand when services are added or replaced. Review the effective permissions before saving. One year (365 days) is the default. Choose 30 or 90 days, midnight UTC at the start of a custom date, or **Never expires** if appropriate.
3. Choose **Save**, copy the key once into the client’s protected credential store and close the result. Insightarr stores a digest. Send exactly one HTTP header, `Authorization: Bearer <key>`, over HTTPS. Keep keys out of URLs, logs, screenshots and browser scripts. Browser sessions and external keys are independent.
4. To rotate a key, create its replacement, switch the client, verify access, then choose **Revoke → Confirm revoke** on the old key. New requests using it fail immediately. After restoring a backup, check for credentials that were valid at snapshot time and revoke obsolete keys before reconnecting clients.

If the form reports a concurrent change, choose **Review changes**. Check service IDs and names, especially removed services and the scope of all-services access. **Continue editing** preserves your choices without issuing a key. Correct the draft and select **Save** separately. A failed refresh leaves the draft in place.

## GET endpoints

- `/api/v1/status`

  Permission · status

  Response · [Status fields, types and examples](homepage.md#status-fields), scoped to this key

  - Services and freshness: `serviceDisplay`, `services`, `online`, `enabled`, `freshness`, `updated`, `updatedAt`, `generatedAt`.
  - Incidents: `alerts` and `openIncidents` count all open incidents. Since **1.0.1**, `needsAttention` counts those without a shared acknowledgement. Every existing `status` key receives this integer for its selected services. The same selection and snapshot on `/api/v1/alerts` give the same count, regardless of pagination, personal dismissals or notification pauses. Item details still require `alerts` permission. Older servers omit the field.
  - Queue and scheduling: `queueDisplay`, `queue`, `visibleQueue`, `queuePartial` and the combined `rss` indicator.

- `/api/v1/health`

  Permission · health

  Response · Application heartbeat, `healthy` and `generatedAt`. A stalled worker returns 503. The separate container check remains `/healthz`.

- `/api/v1/services`

  Permission · services

  Response · Enabled instances with numeric ID, type, check time, state, online flag, reported and visible queue sizes

- `/api/v1/alerts`

  Permission · alerts

  Response · Open incidents with service ID, severity, opening and dismissal timestamps. The dismissal field is null for API credentials in 0.8.1.

- `/api/v1/activity`

  Permission · activity

  Response · Recent history by service, timestamp and action category (Grabbed, Imported, Failed or Other)

- `/api/v1/statistics`

  Permission · statistics

  Response · Stored report aggregates with optional comparison

- `/api/v1/reports/summary`

  Permission · statistics

  Response · Same contract as statistics

- `/api/v1/reports/compare`

  Permission · statistics

  Response · Requires both comparison boundaries

- `/api/v1/scheduling/status`

  Permission · scheduling

  Response · Mode, affected service IDs and RSS health

- `/metrics`

  Permission · metrics

  Response · Optional Prometheus exposition, initially disabled

Timestamps are Unix seconds in UTC. `generatedAt` timestamps the read. A missing value is `null`. Measured zero remains zero. Fresh checks are less than 90 seconds old. Online includes partial connections. An unavailable service may still have a recent failed check. Service IDs distinguish same-type instances. Unless explicitly requested with a names grant, service names are excluded. Upstream addresses, media titles, raw errors, credentials and note text are excluded.

The service, alert and activity lists return `items` and `offset`. Start at `offset=0`, use `limit=1` through `100` (default 50) and advance by the page length. Services use ascending ID, alerts and activity use newest first. Services and alerts return `total`, activity returns `more`. Each page reads a new snapshot. Recent changes can move entries between pages.

Filter lists, scheduling and reports with a repeated `service` parameter, e.g. `?service=1&service=3`. Omitting the filter uses the granted set. The summary and metrics always use the full grant. Application health is independent of service selection.

### Home Assistant fields in 0.8.2

Existing keys retain their original scopes. See the [setup guide](home-assistant.md). The following additions are read-only.

- Services include an opaque persistent installation ID (`installation`) and the caller's own `scopes` at the page root. Combine the ID with the numeric service ID and field name for stable entities. An independent installation must start with an independent database.
- Manager items include `health` (Healthy, Warning, Error or null) and `healthChecked`. Health describes the source check separately from connectivity. A check must be less than 390 seconds old and the connection current. No raw messages are returned.
- With both `services` and `live`, qBittorrent items include `downloadBps`, `uploadBps` and `rateUnit` (B/s, bytes per second). Jellyfin includes `playing` (active unpaused sessions). When an excluded manager could share a client or library the count and rates are null. A null result never implies zero.
- Only a request for `/api/v1/services?names=true` with both `services` and `service_names` returns the configured `name`. Neither Home Assistant profile includes names. Full Read Access includes names for newly created keys. Never use names as IDs.
- Alert items add a safe `type` (Other for unrecognized categories) and a shared `acknowledged` boolean. The page root includes `unacknowledged` across the full filtered result. Personal dismissals still have no effect.
- Scheduling adds `items` for authorized enabled managers. Each has `service`, `mode`, `timer`, `nextPlanned`, `nextSimulated`, `nativeFallbackDue`, `lastResult` and `lastDurationSeconds`. Unscheduled managers report Off with null details. Only a verified native backup supplies a future deadline. The latest eligible decision in this activation can be Pending, Accepted, Running, Completed, Failed, Skipped or Unconfirmed. Only completed or failed executions with known endpoints have a duration. A rehearsal does not supply a run result.

### Alert and scheduler readings in 0.9.3

**GET /api/v1/alerts** adds counts over all open occurrences allowed by the request, independent of pagination. `needsAttention` equals `unacknowledged`. `acknowledged` counts shared acknowledgements and `snoozed` counts active delivery pauses. Pauses can overlap either group. Personal dismissals stay private. A grouped download incident is acknowledged when every active member is acknowledged.

**GET /api/v1/scheduling/status** adds two fields under the existing scheduling permission.

- `schedulerHealth` reflects current Managed operation, including the worker, connections, identities, plan and native timers. A missing or stale timer reading can give Unknown. Outside Managed mode the value is the current mode.
- `reliability24h` covers scheduled starts during the last 24 hours within the selected scope, excluding blackouts. It is null outside Managed mode or without a measurable plan period. The object counts `due`, `completed`, `skipped`, `failed`, `unconfirmed` and `pending`. Pending includes running and accepted commands. They can still finish. `confirmedPercent` is 100 × completed / due, rounded to two decimals, or null without due starts. A pending start can reduce the percentage and does not count as a failure.

Existing `rss` readings on **status** and **scheduling/status** retain the combined indication. One unconfirmed start can keep that value Degraded for 24 hours even if the latest run completed and the scheduler is healthy. Use **System → Status → Scheduler Health → Execution evidence** for the original decision. Never replay a command to clear an uncertain result.

### Aggregate example

`GET /api/v1/reports/compare?start=1798761600&end=1798848000&beforeStart=1798675200&beforeEnd=1798761600&section=health&service=1`

Replace the example numbers with retained UTC seconds and an authorized service ID. Start is inclusive and end is exclusive. The default period is the last 24 hours. Each window must be increasing, at most 31 days and within the previous 366 days. Repeat `section` to choose health, incidents, rss, scheduling, search, transfers, downloads, library, performance, anomalies, annotations or coverage. Coverage is always included. `includeAnomalies` and `excludeMaintenance` default to false.

Version 1 uses the [reporting model](scheduled-reports.md#reporting-api). Inspect `current`, `baseline`, `unequalCoverage` and each row in `metrics` for the unit, value, delta and coverage status. Units include seconds, milliseconds, percentages and decimal GB. Live values are timestamped separately from historical changes. Only annotations assigned entirely to instances in the selected set contribute counts and clipped times. Unassigned annotations, titles and note text remain private. Sparse coverage or expired detail can make comparison incomplete.

## Error handling

An error response has a `detail` string except for the health response. Check the HTTP status before displaying values. Handle 400 or 422 for invalid parameters, 401 for a missing, invalid, expired or revoked key, 403 for insufficient permission or a service outside the grant, 404 for disabled metrics, empty report scope or an unknown path, and 405 for unsupported methods. A failed read is unavailable data. Never substitute zero or a healthy state.
