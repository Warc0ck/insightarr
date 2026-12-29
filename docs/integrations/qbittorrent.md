# Connect qBittorrent

1. Use qBittorrent 5.2.0 or later with its WebUI enabled. In [Preferences → WebUI → API Key](https://github.com/qbittorrent/qBittorrent/wiki/API-Key-Authentication-%28%E2%89%A5v5.2.0%29), generate a key if needed. Generating a replacement invalidates the previous key. Coordinate changes with any other clients first.
2. In Insightarr, choose **Settings → Services → Add Service → qBittorrent**. Enter a unique **Name**, the base **URL** reachable by the container (for example `https://services.example/downloads`) and the key without a header prefix. Insightarr adds `/api/v2/` and sends a Bearer token.
3. Choose **Test** and check **Test capabilities**. Leave **Enable collection** selected and choose **Save**. Open **Monitoring → your instance → Observed Torrents** and compare the latest sample with the client.

## Access and observations

The collector reads `app/version`, `transfer/info` and `torrents/info`. It changes no settings, adds no torrents and cannot pause transfers through Insightarr. Keep the upstream key private. Monitoring uses read operations even if the supplied credential has broader privileges.

A normal poll starts at least five seconds after the last check. Busy services can take longer. Each poll covers at most 250 downloading and 100 recently completed entries. Connection status, rates, transfer progress, byte counters and private download references support [queue matching](../download-journey.md#follow-a-download). A match requires unambiguous evidence. Titles are fetched only on demand for the current tab.

Insightarr stores the connection settings and encrypted credential plus the latest snapshot. Rate samples, byte counters, progress, individual checks and minute coverage last 31 days. Closed incidents, gaps and hourly performance summaries last 90 days. Daily summaries last 365 days. See [retention](../history-analytics.md#retention-and-recovery).

## Outages and removal

- Failed polls retry after at least 30 seconds. Check access from the container, the WebUI base path and key support. Readings become stale at 90 seconds. Missing measurements can hide short transfers. A counter decrease starts a new baseline. See [transfer totals](../statistics.md#transfer-volume).
- In **Settings → Services**, open the connection, clear **Enable collection** and **Save** to preserve its history. **Remove** deletes associated history after confirmation. Existing backups may retain it. Other services continue collecting, though queue rows may lose their client match.
