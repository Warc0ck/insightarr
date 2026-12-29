# Connect Sonarr

1. In Sonarr, find **API Key** under [Settings → General → Security](https://wiki.servarr.com/sonarr/settings#security). Protect the application key even if you only plan to monitor.
2. In Insightarr, select **Settings → Services → Add Service → Sonarr**. Enter a unique **Name** such as `Series North` and the trusted base **URL** reachable from the container, for example `https://services.example/sonarr`. Include any port and path prefix. Insightarr adds `/api/v3/`.
3. Paste the key in **API Key**. Select **Test** and review **Test capabilities**. Check the detected version, timer and required data. Keep **Enable collection** selected and choose **Save**. **Test** alone leaves the draft unsaved.

Use **Monitoring → Series North → History** to investigate an episode. With multiple Sonarr instances, select the exact instance in **Activity → Queue** before opening **View Journey**. An identical local queue ID in another instance can describe a different download. See [comparing instances](../service-monitoring.md#compare-two-sonarr-instances).

## Access and collection

Allow GET access to `system/status`, `system/task`, `queue`, `history`, `command`, `wanted/missing`, `wanted/cutoff` and `health`. Insightarr sends the key in a header. Monitoring normally checks every 15 seconds or longer. Counts and health can be reused for five minutes. Each poll reads up to 100 queue rows and 100 history rows. A reported total can exceed the visible items.

**Monitoring only** prevents writes. In **Monitoring and scheduling**, **Off** and **Dry Run** leave the native timer unchanged. After the required rehearsal and explicit activation, **Managed** can read `config/indexer`, update its RSS interval through PUT and submit `RssSync` through POST to `command`. Insightarr stores the original interval and verifies the backup. It does not edit indexers, download clients or library items. See [RSS controls](../rss-scheduling.md).

## Storage and outages

Insightarr keeps the base URL, name, encrypted credential, latest readings, task and queue metadata, download references and event times. Titles requested for the current tab stay out of history. Minute coverage and individual performance readings last 31 days. Runs, events, closed incidents, gaps and hourly performance summaries last 90 days. Daily summaries last 365 days. [Retention and recovery](../history-analytics.md#retention-and-recovery) also covers backups.

Failed polls retry after at least 30 seconds. Check **Capabilities**, the URL and credential if data is unavailable. At 90 seconds current readings become stale. A partial response may leave only some readings usable. During an outage the native backup timer may run. Check execution evidence before drawing conclusions. Never repeat an unconfirmed command.

## Pause or remove

1. If this instance is under **Managed** control, use **Settings → Scheduling → Schedule → Pause Scheduling**. Resolve **Recovery** and verify all original intervals in their source applications before editing or removing the connection. For a rejected key, follow [credential recovery](../rss-scheduling.md#replacing-a-rejected-api-key-in-recovery).
2. Open the instance in **Settings → Services**. Clear **Enable collection** and **Save** to keep its history. Choose **Remove** and confirm only to delete the connection and associated history. Earlier backups can still contain it. Recheck the selected services before a new RSS rehearsal.
