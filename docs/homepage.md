# Homepage summary widget

Use the [Custom API service widget](https://gethomepage.dev/widgets/services/customapi/). The server reads one small response. No native widget or access to upstream services is required.

1. In **Settings → API Access**, create a **Homepage** key for the desired services. Keep only the status summary permission.
2. On the Homepage server, supply the key in a private file and set `HOMEPAGE_FILE_INSIGHTARR` to its path inside the Homepage container. See [Homepage environment substitutions](https://gethomepage.dev/installation/docker/). Restrict access to configuration and the widget proxy.
3. Add one example below to the Homepage service list. Replace the illustrative HTTPS host with a trusted endpoint reachable from Homepage. Compare the result against Overview with the same service selection. Use an isolated installation for testing.

## Compact

[Open the example file `homepage-compact.yaml`](examples/homepage-compact.yaml)

## Detailed

[Open the example file `homepage-detailed.yaml`](examples/homepage-detailed.yaml)

## Interpret the fields

- `services` shows `online` / `enabled`. The compact `serviceDisplay` adds any non-fresh state. Partial connections count as online. `freshness` is Fresh, Partial (including recent errors), Stale (a check is 90 seconds old or outside the clock range), or Missing (no checks). `updatedAt` is the oldest known check in Unix seconds, `updated` is its age at response time. A missing time is unknown.
- `alerts` counts active alerts. In 0.8.1 personal dismissals do not change the credential’s count. `openIncidents` includes all open incidents within scope.
- `queue` sums reported totals from online media managers with measurements. `visibleQueue` sums collected rows. `queuePartial` indicates incomplete source coverage. The display adds a plus sign for a known subtotal, or shows Unknown when no total is available.
- `rss` is Off, Dry Run, Recovery, Healthy, Degraded or Unknown. Managed health checks scoped connections, scheduler heartbeat, missed and unconfirmed work over 24 hours. No applicable schedule in scope reads Off.
- On 401 or 403, check expiration, revocation and permissions on the Homepage server. Do not copy the header into a support report. See [API errors](api.md#error-handling).

A native widget would allow custom navigation and formatting. The two configurations above need no upstream release or separate frontend maintenance. Evaluate native support separately if those features become necessary.
