# Service Monitoring

Start on **Overview** to spot a problem. Open **Monitoring** to investigate one connection, or use **Activity**, **Statistics** and **Alerts** to compare services. The examples use separate synthetic datasets. The instance comparison uses two independent Sonarr installations called **Series North** and **Series Archive**.

[Find the former Tasks controls](#where-did-tasks-move) · [Compare two instances](#compare-two-sonarr-instances) · [Check capabilities](#diagnose-a-missing-reading) · [Review changes](#review-changes-since-your-last-visit)

## Open an instance

1. Expand **Monitoring** below **Overview** and choose the connection by its display name. The name and logo on its Overview card and its search result open the same page. On a phone, tap **Menu** first. Choose **Tasks** for the [phone example](screenshots/monitoring091-mobile.png).
2. Check the connection state, detected version and **Last successful collection**. A dash means no reading. A measured zero appears as zero. Insightarr hides current readings once they reach 90 seconds old. A stale or disconnected instance still offers retained history.
3. Use **Period** to switch between **Last 24 hours** and **Last 7 days** for charts and history. The top readings and queue describe the latest observations. **Refresh** on this page rereads Insightarr's data. It leaves collection and RSS scheduling alone.
4. Choose **Active alerts** to inspect this instance in **Alerts**, **Settings** to edit the connection, or the **Open** link with the instance name to open the original application in a new tab.

![Overview with six configured connections, including two Sonarr instances](screenshots/monitoring091-overview.png)

[Open full-size image](screenshots/monitoring091-overview.png)

Enabled service cards come first. New installations include **Needs Attention**, **Transfer Speeds** and **Upcoming Activity**. An upgrade keeps the previous layout, including **Cards only**. Use **Overview → Customize** to select, reorder and preview panels. Choose **Save** to apply the layout across devices. The [dashboard guide](dashboard-navigation.md) covers the phone alert summary, Favorites, time lock and chart controls. The optional **RSS Sync** table stays free of sorting and filters.

## Inspect a source health issue

1. Open a Radarr, Sonarr or Whisparr instance. Select **Health issues** or **Health** with Alerts permission. From **Overview → Needs Attention** or **Alerts**, use **Monitor** on a source check to open its details directly, even with an empty queue.
2. Check the latest reading and open **Details** for the source, timestamps and recommended action. For an indexer warning, check the manager's **System → Status → Health** for its original message. Compare Prowlarr if relevant. Similar warnings on two services do not identify a common indexer.
3. **Acknowledge** clears attention for everyone. **Dismiss** hides the warning for you. The source count and the check remain accessible while the source still reports it. An issue can appear in both **Acknowledged** and **Dismissed**. **Undo acknowledgement** and **Restore** reverse these actions independently. To pause delivery use [Snooze](notifications.md).
4. **Active alerts** counts items that still require your attention. A connected instance can have unresolved source checks. A failed poll cannot confirm recovery. A later successful check without the issue closes the occurrence.

## Read the five service pages

Select an application name to see its example page.

- [Radarr](screenshots/monitoring091-radarr.png)

  First readings · Missing, cutoff unmet, queued movies and health issues

  Where to investigate · Open **Queue** for waiting items and **History** for grabs, imports and failures.

- [Sonarr](screenshots/monitoring091-sonarr.png)

  First readings · Missing episodes, cutoff unmet, queue and health issues

  Where to investigate · Open **History** for episode activity or **Tasks** for scheduled tasks and observed runs.

- [Whisparr](screenshots/monitoring091-whisparr.png)

  First readings · Missing, cutoff unmet, queue and health issues

  Where to investigate · Use **Queue**, **Tasks** and **History** to distinguish waiting work from recorded activity.

- [qBittorrent](screenshots/monitoring091-qbittorrent.png)

  First readings · Connection, active downloads and download and upload rates

  Where to investigate · **Transfers** shows measured GB totals and a speed heatmap. **Observed Torrents** shows the latest sample. **History** shows five-minute averages.

- [Jellyfin](screenshots/monitoring091-jellyfin.png)

  First readings · Active playback, transcodes and library scan status

  Where to investigate · **Playback** excludes paused sessions. **Library Scans** shows observed scan runs. **Tasks** and **History** cover scheduled work and recorded intervals. A scan alone cannot confirm that a particular item appeared.

Radarr, Sonarr and Whisparr also have **RSS Sync**. In Managed mode, **Next planned start** is Insightarr's plan. **Backup due** is the service's own deadline at the last observation. In Dry Run the service's native timer controls RSS. **Recovery** suspends dispatch. Check **Execution evidence** before treating a command as completed.

Open **Queue → View Journey** to [follow a download](download-journey.md#follow-a-download) from search to library availability. **Journey thresholds** on that instance's **Queue** page controls its [six warnings](download-journey.md#investigate-a-warning). Check **Alerts → View Journey** for the evidence recorded at the time of a warning.

On a Jellyfin instance, choose **Trickplay** to [check preview coverage](download-journey.md#check-trickplay-coverage) and open a library's missing count. [Trickplay History](download-journey.md#read-trickplay-history) shows individual video jobs when a supported log or measurement file supplies them.

Missing and cutoff readings are counts only. **Cutoff unmet** means an existing item falls short of its quality target. Check the source application for individual items. Each poll reads up to 100 queue entries and 100 history entries per *arr instance. Instance tables show up to 150 recent activity events or 200 task runs in the selected period. Charts can include more observations.

qBittorrent samples cover up to 250 downloading and 100 recently completed torrents. Transfer totals need two comparable byte readings within the selected period. Check [transfer volume](statistics.md#transfer-volume) for resets and partial coverage. With the [0.3.2-r1 privacy update](security.md#navigation-and-privacy), use **Show titles** or **Hide titles** in the service toolbar on **Queue**, *arr **History**, Jellyfin **Playback** and **Trickplay**, and qBittorrent **Observed Torrents**. **Import evidence**, **Timeline** and **Review Activity** can show the corresponding *arr event name if it is still available. A Jellyfin run keeps its task label. Each instance and view has its own override in this tab. Viewer identities and raw torrent hashes stay hidden.

## Compare two Sonarr instances

1. In **Settings → Services**, add each installation with its own name and base URL. Use **Test**, then **Save**. In the example, **Series North** has 31 queued items and **Series Archive** has one. Both use item number `#11` locally.
2. Select **Series Archive** on Overview. Its **Queue** shows `#11` at 42%. Return to Overview and select the **1 queued** link. **Activity → Queue** opens with the same instance selected. **Reset** brings back the combined queue. Select **Series North** under **Service** to inspect its separate `#11`. Choose **View Journey** to expand details below the row.
3. Under **Monitoring → Series Archive → History**, compare **Last 24 hours** with **Last 7 days**. The longer window includes an earlier failure alongside the recent import. In **Statistics → Events**, choose the same service and period to compare the event breakdown and hourly heatmap.
4. Use **Service** in **Activity → History**, **Activity → Tasks** or **Activity → Now Playing** to narrow the combined table. **Now Playing** covers Jellyfin servers. A text filter searches the displayed rows. Sorting and filtering leave collection unchanged.
5. In **Activity → Timeline**, select both Sonarr names. Leave all service boxes unchecked to include every service. Hover, focus or tap a run for its timestamps. In **Statistics → Overlaps**, the example RSS runs overlap for 12 seconds. Timing alone cannot establish contention.
6. Select a card's alert badge to open **Alerts** for that instance. Use **Reset** to clear filters and sorting. Existing `#alerts` links still open the combined list.

![Task timeline comparing the two selected Sonarr installations](screenshots/monitoring091-timeline.png)

[Open full-size image](screenshots/monitoring091-timeline.png)

Renaming **Series Archive** to **Series West** preserves its identity and history. Clearing **Enable collection** keeps the page and history available. **Remove** deletes that instance's associated history. Managed and Recovery protect selected services against edits and removal. Follow the [safe removal procedure](rss-scheduling.md#interruption-and-safe-removal) first.

## Diagnose a missing reading

1. Open **Settings → Services → Capabilities**. Find the instance, detected version and **Last check**. The collector can reuse missing, cutoff and health readings for up to five minutes. Check their individual timestamps. A detected version change prompts a fresh check.
2. Compare the feature rows. In the [simulated upgrade](screenshots/monitoring027-capabilities.png), the second Sonarr still reports its queue, but the missing count is unsupported, the cutoff check is denied and health is temporarily unavailable. **Partial collection** keeps usable readings visible and preserves the previous successful collection time.
3. Choose **Test All** for enabled connections, or open one connection and choose **Test**, then expand **Test capabilities**. Test results are temporary. Tests preserve the draft, saved settings and RSS rehearsal. **Close** exits an unchanged form. **Cancel** discards a draft. Saving a changed key or collection state requires a new rehearsal for a scheduled service.

- **Supported**

  The last check returned usable data. Check the time of that observation.

- **Unsupported**

  Check the detected version and whether the application exposes this feature.

- **Permission denied**

  Check read access for the affected endpoint and test again.

- **Temporarily unavailable**

  Check connectivity or an incomplete response. Retry after the service recovers.

- **Not configured**

  Check whether collection is disabled or an optional source is absent. Queue transfer matching needs an enabled qBittorrent connection.

## Review changes since your last visit

1. In **Overview → Customize**, select **Since Last Visit** and **Save**. On the first visit, tracking starts when Insightarr first set up this feature. Earlier history remains available in the normal activity views.
2. Select a **Checkpoint**, the end of the last period you reviewed. **My account** shares it across your own devices. **This browser** keeps a separate checkpoint in local browser storage. Clearing that storage loses the local checkpoint. After restoring an older database, use **Forget local checkpoint** if this browser is ahead of the restored history.
3. Read the [summary](screenshots/monitoring027-review.png). It counts newly recorded task runs, activity events, skipped RSS starts, gaps and incidents opened or recovered. A completed interval can include a failed task. Skipped Managed starts include planned blackouts. Dry Run or paused skips appear separately. Collection gaps appear on recovery. **Unresolved now** includes dismissed incidents.
4. Choose **Review Activity** to inspect the exact period, newest arrivals first. Source times can precede the period if an event arrived late. Use **Next** and **Previous** for longer lists. An incomplete history warning means some records expired or were removed. **No changes in retained history** applies only to the observations still available.
5. Choose **Mark as Reviewed** when finished. Only this action advances the selected checkpoint. Observations arriving during review remain for the next period. **Refresh summary** updates the period without marking it. If another device reviewed a newer period, reload the summary before continuing.

**Dismiss** removes an incident from your personal alert list and count without advancing either checkpoint. [Overview](dashboard-navigation.md#arrange-overview) still flags dismissed alerts that lack a shared acknowledgement. **Restore** makes an ongoing incident visible again. Marking a period leaves alert visibility unchanged.

## Where did Tasks move?

The toolbar's **Timeline** shortcut opens the combined timeline. Use the sidebar for the other destinations from the former **System → Tasks** page.

- **Recorded task runs across selected instances and the latest 25 matching runs**

  **Activity → Timeline**

- **Schedules reported by connected applications**

  **Activity → Tasks**

- **RSS minutes, daily blackouts, controls and automatic backup timers**

  **Settings → Scheduling → Schedule**

- **Forecasts, spacing simulations and backup windows**

  **Settings → Scheduling → Advisor**

- **Schedule changes, decisions and execution evidence**

  **Settings → Scheduling → History**

- **Observed concurrent tasks, overlap durations and gaps**

  **Statistics → Overlaps**

- **Insightarr's own collection, scheduler, cleanup, backups and delivery status**

  **System → Tasks**

**Advisor** simulates all services independently of the timeline selection. **Submitted** confirms command acceptance only. For an uncertain result, check **Scheduler Health → Execution evidence** and [investigate the original decision](reliability.md). Never repeat a command solely because its acknowledgement is unclear.
