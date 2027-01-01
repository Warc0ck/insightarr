# Dashboard & Navigation

[Service Monitoring](service-monitoring.md) · [History & Analytics](history-analytics.md) · [Incident Analysis](incident-analysis.md) · [Title privacy](security.md#navigation-and-privacy)

Use **Help** on the current page for the built-in guide. Once the client loads, Help works without internet access. Reading fresh data or saving a change still requires a connection to Insightarr.

[Phone portrait](screenshots/phone.png) · [Tablet landscape](screenshots/tablet.png) · [Desktop](screenshots/overview083.png)

These examples use seven simulated services. On a phone, open **Menu** to reach the sidebar. Your saved panel selection follows your account across devices.

## Find a Statistics page

Choose **Statistics** to expand the sidebar and open the list of pages. Select an underlined heading in the list or choose the same page in the sidebar. Each heading has a short description. Use the arrow beside **Statistics** to expand or collapse the links while keeping your current page open.

On **Statistics → Reports**, choose **Create schedule** to use your current selection. After **Save**, the saved row opens under **Scheduled Reports**. Choose **Edit** to change it here or use the same list in **Settings → Notifications**.

## Inspect a report

In **0.7.0**, **Statistics → Reports** follows **Lock time range**. **Return to Live** restores the recurring period choices. **Overview** measures coverage for enabled services. A report with all services also counts retained connections that are currently disabled. Use [the same scope and time boundaries](scheduled-reports.md#read-the-evidence) to compare observations.

## Arrange Overview

1. Open **Overview → Customize**. Enabled service cards always come first. Upgrading keeps the existing selection, including a cards-only layout. New installations start with **Transfer Speeds**, **Needs Attention** and **Upcoming Activity**.
2. Select panels and use the up and down arrows beside each selected panel to change the order. The choices reflect configured services. For example, **Library Work** uses Jellyfin.
3. Choose **Preview** to check the layout. **Cards only** removes all optional panels from the draft. **Restore defaults** selects the three starting panels.
4. Choose **Save** to apply the layout across devices. **Cancel** discards the draft. If another device saved changes first, reopen **Customize** and review the current order before editing.

- **System Health**

  Connected and partially reporting services, plus any collector delay. Open system status for details.

- **Needs Attention** and **Recent Incidents**

  **Needs Attention** lists issues that need your attention. A separate notice counts alerts you dismissed that still need a shared acknowledgement. Choose **View alert** to open that occurrence in **Alerts**. For several, expand **View alerts** and choose the service and issue. The link leaves your saved filters intact. If an alert opened after the locked period, **Return to Live and view alert** releases the time lock and opens the alert. A group can appear here when you dismissed some download warnings and the others were acknowledged.

  **Recent Incidents** counts incidents opened and closed during the last 24 hours.

- **Upcoming Activity** and **RSS Sync**

  The next five reported starts and a compact RSS table. A Managed start and a native backup deadline describe different timers. See [RSS scheduling](rss-scheduling.md).

- **Download Queue**, **Transfer Speeds** and **Transfer Volume**

  The current queue, rates and measured 24-hour totals. A reset or gap can leave partial totals.

- **Search** and **Library Work**

  Recorded queries, failures and timeouts, or Jellyfin scans and scheduled Trickplay runs over 24 hours.

- **Task Runs**, **Recent Events** and **Since Last Visit**

  Completed tasks, recorded events or changes since the selected [review checkpoint](service-monitoring.md#review-changes-since-your-last-visit).

- **Collection Coverage**

  Successful service-minutes as a share of expected minutes for enabled services. A missing minute can hide an event.

- **Daily Comparison**

  Completed tasks today and yesterday up to the same local time. Check partial coverage before interpreting the difference.

### Phone example

1. Tap **3 queued** on one Sonarr card. **Activity → Queue** opens for that instance, even if a second Sonarr has an item with the same number. Tap **Filters** to inspect the service and status. Tap **View Journey** beside the item to see **Download Journey** below it.
2. Use browser **Back** to return to Overview. **Open Sonarr ↗** opens the connected application in a separate tab. Its label follows the configured instance name.
3. With **Needs Attention** enabled and an active alert, **View alerts** appears immediately below the cards. The full panel stays in its saved position. Acknowledged, personally dismissed and closed occurrences do not contribute to this shortcut. **Cards only** hides it.

## Save a view and pin a favorite

1. Open **Activity → Timeline** and select the instances to compare. Choose **RSS** to limit the rows to RSS activity.
2. Open **Saved Views**, enter a short, unique **View name** such as `Overnight RSS`, then choose **Last night · 00:00–08:00** under **Time range**. Select **Pin to Favorites** and **Save**.
3. If this tab has a locked range, choose **Return to Live** first. An active lock takes precedence over a favorite's dates. Open **Favorites** in the sidebar and choose the shortcut. Each opening resolves the most recent completed night in the application time zone. Before 08:00 this means the previous day's window. A clock change can shorten or lengthen the night.
4. For a specific incident, return to its period, wait for the data to load and choose **Fixed window** in **Saved Views**. Verify the dates, give the view a different name and save. This keeps the boundaries even as the underlying observations age out of [retention](history-analytics.md#retention-and-recovery).

Use **Saved Views → My saved views** to **Open**, **Pin** or **Unpin** a shortcut. The arrows change the order under **Favorites**. Select **Rename** and **Save name** to change the label. Pin and order changes take effect immediately. **Unpin** keeps the saved view. **Remove → Confirm removal** deletes your shortcut and leaves monitoring history intact.

The list, pins and order belong to your account in SQLite and are included in [backups](backup-restore.md). Keep the database and application key together. If another session changes the list, reopen the editor to see its latest version. A renamed instance keeps its identity. **Removed service** means the original instance is gone. Go back and choose a current instance to save a replacement. An unavailable alert can no longer be opened.

Save only neutral labels. Never enter media titles, search terms or credentials in a name. The view stores supported page, instance, tab, metric, filter and period selections. Text searches, client names, title sorting and live title choices stay out of the shortcut. Use [Show titles and Hide titles](security.md#navigation-and-privacy) separately in the active tab.

## Follow one incident across pages

1. In **Activity → Timeline** or **Statistics**, choose a period. Use **Edit boundaries** and **Apply range** for exact dates. Check the time zone, start and end. The start is included and the end is excluded.
2. Choose **Lock time range**. The banner shows the fixed boundaries. Open **Monitoring**, **Activity**, **Timeline**, **Alerts** or **Statistics** in the same tab. Check the banner on each page. Live counts, current queues, schedules and playback still describe current conditions. Missing history cannot be reconstructed.
3. Use **Previous window** or **Next window** to shift by the same elapsed duration. The lock persists across successful reloads of the same session when browser storage is available. If the account cannot be loaded and sign-in appears, the tab clears the lock. Another tab can inspect a different interval.
4. Choose **Return to Live** to release the lock. Signing out or closing the tab also releases it. Collection and alert processing continue throughout. Viewing an incident does not acknowledge, dismiss or resolve it.

From **Overview → Needs Attention** or **Alerts**, select **Monitor** to see a source check under **Health**, affected downloads in **Queue** or a scheduling warning under **RSS Sync** when allowed. Open **History** for related events. In **Alerts**, choose **Investigate** on an occurrence to inspect its evidence. In **Statistics → Compare**, select Radarr and choose **View events** to inspect the current period. Use **Back** to return to the comparison. **View events** is available for **All services** and individual Sonarr, Radarr and Whisparr instances. Browser **Back** and **Forward** retrace navigation. Save drafts before leaving a form.

Copy the browser address after opening a supported metric, filtered statistics view, alert or **Open run** detail. A direct link identifies the destination through safe selectors. The recipient still needs access to the same Insightarr installation. A copied link cannot carry local scroll position, unsaved edits, live media titles or arbitrary searches.

## Inspect Task Timeline

1. Open **Activity → Timeline** and choose a history window. Leave all service boxes clear for every instance. Select **All Tasks** to clear service and task filters.
2. Tap a row near the desired time. Choose **Previous run**, **Next run** or **Run in row** to distinguish closely spaced marks. Read the times, full duration, outcome, source and **Trigger**. **Unknown** means the trigger could not be established. A point marks an event with no measured duration.
3. Use **Zoom in** to center on the selected run or the middle of the visible period. **Zoom out** widens the view. **Reset zoom** returns to the loaded period. Expand **Select time** and adjust **Start** and **End** to narrow the chart. The arrow keys adjust each slider by one second. Choose **Lock selection** to carry those boundaries to other pages.
4. Review concurrent observations under **Related activity**. Choose **Investigate** when available for supporting evidence. **Open run** gives supported runs a direct link. **Close details** restores focus to the row.

- **Now**

  Server time at the snapshot. Choose **Refresh** for a new snapshot. A historical selection may exclude the current time.

- **Planned windows**

  Daily backup windows entered in [Schedule Advisor](activity.md#task-timeline-and-schedule-advisor) or Trickplay in this tab. The windows are simulated.

- **Observed overlaps**

  Recorded task intervals on at least two services overlap within the visible selection. Coincidence alone cannot establish cause.

- **Collection gaps**

  The collector lacks observations for part of the window. Tap the band to inspect the service and times.

- **Forecasts**

  A separate 24-hour scale shows eligible future starts from fresh observations. Duration uses the median positive run time over the previous seven days. A forecast cannot confirm a start or completion.

### iPad and keyboard example

1. In portrait, open **Menu** if the sidebar is hidden. Choose **Favorites → Overnight RSS** and check the dates. For a wider sample, choose **Last 7 days**. In the example with **Sonarr North** and **Radarr**, select those two services and tap the **Sonarr North · RssSync** row. Use **Run in row** to switch between nearby starts. Rotate to landscape to read the details. Tap **Observed overlaps** to inspect an interval.
2. Open **Statistics → Overlaps**, **Task Runs**, **Transfers**, **Events** or **Alerts**. Tap an hour to [filter the results](history-analytics.md#filter-by-hour). Tap the cell again or choose **Clear selection** to restore the original period. Tablets can scroll inside the heatmap. Phones wrap the hours below each date. A dash means no recorded overlap or observation. Blank cells fall outside the selected period. Repeated local hours share one cell.
3. With a keyboard, use **Tab** to reach a timeline row, **←** and **→** to browse bars, and **Enter** to open details. Press **Escape** to close details. On a heatmap, focus alone shows the value. **←** and **→** move by hour, **↑** and **↓** by day. **Home** and **End** jump to the first and last hour. **Enter** or **Space** selects the focused hour. **Escape** clears the hour filter.

## Reading the dashboard

- **Overview**

  Service status, missing and cutoff counts, queue warnings, transfer rate averages and RSS observations

- **Service Map**

  Review observed and configured dependencies, evidence age and unresolved matches. Open any instance in Monitoring.

- **Investigate**

  Follow an alert or recorded task to its evidence, impact, checks and current paths. Return with Back.

- **Monitoring**

  One page per instance, including disabled connections. Review current readings, historical charts, unavailable features and scheduling evidence.

- **Activity**

  Connected schedules, multi-service timeline, queue entries with exact unique torrent matches, recent events and active Jellyfin sessions excluding paused sessions

- **Statistics**

  RSS and Jellyfin overlaps, collection gaps, task durations, transfer speeds and volumes, events and alerts with hourly heatmaps

- **System → Status**

  Check Insightarr, delivery queues, scheduler evidence and collection coverage. Open a warning with **View events**.

- **System → Events**

  Inspect operational events and their references. Expand a row to see a decision or open the associated incident.

- **Settings → API Access**

  Create, limit and revoke read keys. Enable Prometheus metrics separately.

- **System → Log Files**

  Inspect retained application logs and event references

- **System → Diagnostics**

  Select and preview the contents of a local support archive

- **System → Tasks**

  Insightarr collection, scheduler, retention cleanup, backup and delivery status

- **Settings → Scheduling**

  Schedule for fixed RSS minutes and backup timers, Advisor for simulations, History for decisions, outcomes and changes

- **Alerts**

  Service outages, unstable connections, health or queue warnings, Byparr timeouts, task failures, overdue RSS runs and recoveries. [Manage an occurrence](notifications.md#manage-an-occurrence)

- **Settings → Notifications**

  Destinations, subscriptions, routing previews, maintenance windows and delivery status

- **System → Backup**

  Manual SQLite snapshot and latest automatic snapshot time

The overlap duration is the intersection of two recorded time intervals. Parallel tasks can involve different disks or files. Insightarr cannot infer bytes written, contention or file identity from timing. An observed *arr interval does not establish a successful run. Jellyfin transcode counts use the session's TranscodingInfo field. CrowdSec is outside this build.
