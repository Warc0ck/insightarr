# Homepage summary widget

Use the [Custom API service widget](https://gethomepage.dev/widgets/services/customapi/). The server reads one small response. No native widget or access to upstream services is required.

1. In **Settings → API Access**, create a **Homepage** key for the desired services. Keep only the status summary permission.
2. On the Homepage server, supply the key in a private file and set `HOMEPAGE_FILE_INSIGHTARR` to its path inside the Homepage container. See [Homepage environment substitutions](https://gethomepage.dev/installation/docker/). Restrict access to configuration and the widget proxy.
3. Add one example below to the Homepage service list. Replace the illustrative HTTPS host with a trusted endpoint reachable from Homepage. Choose the same service selection when comparing dashboards. Use an isolated installation for testing.

## Compact

Show services, open alerts, queue size and shared attention in four blocks. To change only the RSS block in an existing widget on Insightarr 1.0.1 or later, replace the `rss` mapping with this row under `mappings`:

```yaml
- {field: needsAttention, label: Needs Attention}
```

The existing Homepage key works. On older servers, keep `rss` instead. A missing field is not a zero.

[Open the example file `homepage-compact.yaml`](examples/homepage-compact.yaml)

## Detailed

Keep both RSS and Needs Attention in a list alongside queue and freshness readings. Both examples include commented alternatives. Uncomment only the rows you want and avoid duplicate labels.

[Open the example file `homepage-detailed.yaml`](examples/homepage-detailed.yaml)

## Status fields

Each mapping reads one field from `GET /api/v1/status` with **Status summary** permission. The examples below use synthetic data. A null value means no measurement is available.

| Field | Type | Example | Meaning |
| --- | --- | --- | --- |
| `serviceDisplay` | string | `7 / 7` | Online / enabled, with a suffix if data is not fresh. |
| `services` | string | `7 / 7` | Online / enabled without the freshness suffix. |
| `online` | integer | `7` | Online services, including fresh partial connections. |
| `enabled` | integer | `7` | Enabled services in the key’s selection. |
| `alerts` | integer | `3` | All open incidents, including those already acknowledged. |
| `openIncidents` | integer | `3` | Same count as `alerts` for an API key. |
| `needsAttention` | integer | `1` | Open incidents without a shared acknowledgement. Requires Insightarr 1.0.1 or later. |
| `queueDisplay` | string | `3` | Queue total, a subtotal with a plus sign, or Unknown. |
| `queue` | integer or null | `3` | Sum of reported totals from online media managers with measurements. |
| `visibleQueue` | integer or null | `3` | Number of collected rows from those managers. |
| `queuePartial` | boolean | `false` | True if some managers have no usable total. |
| `rss` | string | `Degraded` | Current mode or combined scheduler and 24-hour execution status. |
| `freshness` | string | `Fresh` | Fresh, Partial, Stale or Missing. Checks expire after 90 seconds. |
| `updated` | string | `12s ago` | Age of the oldest known check, or Unknown. |
| `updatedAt` | integer or null | `1800000000` | Oldest known check in Unix seconds. |
| `generatedAt` | integer | `1800000012` | Response time in Unix seconds. |

## Compare the counts

With three open incidents and two shared acknowledgements, **Alerts** shows 3 and **Needs Attention** shows 1. If you dismiss the remaining alert, Overview moves it to a separate notice. The widget keeps showing 1. A shared acknowledgement reduces the count to 0 while all three incidents can remain open. **Snooze** only pauses delivery. A grouped download incident counts once until every active item is acknowledged.

## Read the RSS block

`rss` can be Off, Dry Run, Recovery, Healthy, Degraded or Unknown. A single skipped, failed or unconfirmed Managed start can keep it Degraded for 24 hours after normal operation resumes. Blackouts are excluded. Acknowledging an alert does not change this history. For separate live and historical readings, see [scheduler readings](api.md#alert-and-scheduler-readings-in-093). Those require a different endpoint and permission.

On 401 or 403, check expiration, revocation and permissions on the Homepage server. Never include the request header in a support report. See [API errors](api.md#error-handling).
