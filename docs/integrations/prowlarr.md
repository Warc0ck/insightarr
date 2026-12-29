# Connect Prowlarr

1. In Prowlarr, copy the application **API Key** from [Settings → General → Security](https://wiki.servarr.com/prowlarr/settings#security). Keep it private. Individual indexer credentials are unnecessary.
2. In Insightarr, choose **Settings → Services → Add Service → Prowlarr**. Enter a unique **Name**, a base **URL** reachable from the container such as `https://services.example/prowlarr` and the application key. Insightarr supplies the `/api/v1/` prefix and authentication header.
3. Select **Test**. Review **Test capabilities** for server status, configured indexers, temporary blocks and history. Keep **Enable collection** selected, choose **Save** and inspect **Monitoring → your instance → Queries**.

## Access and observations

Allow GET requests to `system/status`, `indexer`, `indexerstatus` and `history`. Insightarr changes no settings, contacts no individual indexers through this integration and issues no searches. Each instance normally polls at intervals of at least 15 seconds. The collector reads up to five recent history pages of 100 records per poll. A large backlog may leave gaps.

The database stores the connection and encrypted key, selected indexer names and IDs, block state and query metadata such as category, time, source, outcome and response duration. A matching application type by itself may leave the exact source unknown. Search terms, credentials for indexers, raw requests, private query URLs and response bodies stay out of history. Query records, gaps, closed incidents and hourly performance summaries last 90 days. Minute coverage and individual checks last 31 days. Daily performance summaries last 365 days.

## Outages and removal

Failed checks retry after at least 30 seconds. Current readings become stale at 90 seconds. Check **Capabilities** and [history limits](../search-monitoring.md#read-indexer-status-and-queries). A failed Prowlarr query alone cannot establish a Byparr timeout. Compare the correct Byparr instance separately.

Open **Settings → Services** and choose the connection. Clear **Enable collection** and **Save** to pause while keeping history. Choose **Remove** and confirm to delete this connection and its associated history. Existing backups may retain older data. Removing the connection leaves RSS schedules and Byparr settings unchanged.
