# Scheduled Reports

**0.7.0** · [Notification destinations](notifications.md) · [Measurements and retention](history-analytics.md) · [Dashboard](dashboard-navigation.md) · [Upgrade and rollback](maintenance.md#upgrade-and-roll-back)

## Inspect a period first

1. Open **Statistics → Reports**. Choose **Overnight**, select the services and choose **Generate report**. This uses stored observations. You can explore a report without a destination.
2. Check the two local date ranges, elapsed hours, exclusions and collection coverage. Expand **View measured values** and **View coverage by service**. A dash means an unavailable measurement. A measured zero appears as zero.
3. Choose **View in Compare** to inspect the two periods for all services or a single instance. For a selection of several individual services, use the report table. A [locked range](dashboard-navigation.md#follow-one-incident-across-pages) keeps a fixed window in this tab. Choose **Return to Live** before scheduling a recurring report.
4. Choose **Create schedule** to carry the selections into a new draft. Choose a destination and check the preview again. Its routing rules may narrow the available data. **Save** opens the saved row in **Scheduled Reports** below the report builder. Choose **Edit** there to adjust the schedule.

**Restricted** means your permissions or the service selection prevent a reliable count. A shared client or library may include activity from services outside the grant. A zero is a measured count. Check collection status for partial or missing observations before interpreting a trend.

## Schedule one or more reports

1. Open **Settings → Notifications**. Save the [destination](notification-routing.md) first. Leave **Alerts**, **Recoveries** and the 08:00 shortcut clear for a recipient that should receive only custom reports. For immediate warnings on another channel, enable **Alerts** on that destination.
2. Find **Scheduled Reports** on either **Statistics → Reports** or **Settings → Notifications**. Both pages show the same schedules and delivery history. Choose **Add Report**. Enter a neutral name and select the recipient. The name is for administration. Keep private details out of it. The message uses the template title.
3. Start with **Overview**, **Overnight**, **Performance**, **Incidents**, **Downloads & Library** or **Daily summary**. Changing the template resets the sections. **Overnight** also selects the most recent completed night and a comparison with the previous night.
4. Select the destination's full scope or a subset of its allowed services. An unrestricted destination includes future connections. A selected instance follows a rename. If a service has been removed or its scope changed, review the selection before the next delivery. A replacement with the same name has a different identity.
5. Choose the reporting period, comparison and message format. **Default** follows the destination. **Compact** gives one headline per applicable section. **Standard** lists measurements and changes. **Detailed** adds baseline values and service evidence. A shortened message indicates the channel limit. Open Insightarr for the full values.
6. Choose **Daily**, **Selected days** or **Weekly**, then set the local delivery time. Use **Preview schedule** to check upcoming periods and any quiet hours. A projection for a disabled route describes what would happen if enabled.
7. Choose **Preview report**. This reads the latest applicable window now. The scheduled job will use its own cutoff. Neither preview saves the draft, queues a delivery or contacts a recipient.
8. **Send test report** contacts the enabled recipient immediately after confirmation, including during quiet hours. It sends the previewed summary with a test marker and may include the configured Insightarr link. The preview expires after ten minutes. Preview again after a change. A test leaves the draft and regular delivery history intact.
9. Choose **Save**, **Cancel** to discard changes, or **Close** on an unchanged report. If another session saved the destination or report first, reopen it to review the current settings.

Expand a row to preview, edit, duplicate, disable or remove a schedule. A duplicate starts disabled. To change the destination, duplicate the report and review the new recipient's scope. Disabling or removing a report cancels unsent deliveries. Changing sections, selected services or recipients can also cancel pending reports. A request already in flight may arrive. Disabling a destination pauses delivery and prevents new reports while disabled.

### Example

For a weekday morning summary, choose **Overnight**, select two manager instances and **RSS Activity**, **RSS Scheduling** and **Incidents**. Choose **Same period last week**, **Selected days**, Monday through Friday, and 08:15. If quiet hours end at 09:00 the report still covers 00:00–08:00. An interruption arriving later may change a new historical query. A queued summary retains its original readings.

## Periods and comparisons

- **Last hour, 6, 12, 24 hours or 30 days**

  The scheduled instant, measured in elapsed seconds

- **Yesterday**

  The most recent completed local calendar day

- **Last night**

  The latest completed local 00:00–08:00 interval

- **Last 7 full days**

  Seven local days ending at midnight

- **Previous week**

  Monday 00:00 through the following Monday 00:00

- **Custom**

  The last completed pair of local times. An earlier end continues into the next day

The start belongs to the window and the end belongs to the next window. **Previous period** compares adjacent elapsed windows or the previous matching calendar window. **Same period last week** shifts the local cutoff seven days back. Long rolling windows may overlap. **No comparison** returns one window. The same schedule only reports a given period once, even if it checks a completed calendar week daily.

Times follow the application's `TZ`. A skipped delivery time advances to the first valid minute. A repeated delivery time runs once at its first occurrence. A custom window includes both occurrences of a repeated hour. An entirely missing interval is skipped. A comparison with such a baseline is unavailable. A local night can be seven or nine hours. Compare hourly rates as well as counts.

## Read the evidence

- **Service Health**

  Check outcomes and collection gaps. Online, enabled and stale counts refer to generation time

- **Incidents**

  New occurrences, confirmed recoveries and the open count at generation time

- **RSS Activity**

  Starts, runs ending inside the period, known failures, rates, median duration and elapsed overlap

- **RSS Scheduling**

  Managed slots, confirmed completions, missed or failed commands, uncertain executions and timing deviations. A planned start alone does not establish completion

- **Search Activity**

  Prowlarr requests, failures among known outcomes, unknown outcomes and observed Byparr timeout increases

- **Transfers**

  Measured counter changes in decimal GB and GB per hour. Counter resets and missing samples can leave partial totals

- **Downloads & Imports**

  Recorded grabs, import and failure events, and observed import command durations. An event count is not a count of unique videos

- **Library Activity**

  Scans, scheduled Trickplay runs and measured processing time

- **Performance**

  API latency, task duration percentiles and reported failures

- **Anomalies**

  Observed anomaly cases and recoveries, subject to the destination's **Anomaly alerts** preference

- **Annotations**

  Counts and up to five clipped times. Restricted destinations exclude system-wide entries

- **Collection Coverage**

  Always included. Check expected and observed service time and excluded samples on both sides

**All services** in a historical report includes retained observations from disabled connections. Overview coverage is for enabled services. Select the same instances and cutoff before comparing results. **Exclude maintenance windows** removes applicable spans from the entire selection and corresponding local offsets on the other side. Overlaps count once. Collection and RSS continue. Snoozing an incident only affects its event notifications. Minimum severity controls immediate events. It does not filter report counts.

**Partial** indicates incomplete observations or another limitation such as a counter reset. **No data** indicates missing evidence. **Not applicable** identifies a metric outside the selected service types. **Insufficient history** flags a period beyond detailed retention. A successful connection alone cannot prove a particular task was available. Detailed coverage and counters last 31 days. Two 30-day periods can have different evidence. Check [retention](history-analytics.md#retention-and-recovery) before drawing conclusions.

Reports omit media titles, searches, private notes, annotation text, upstream addresses and credentials. Detailed rows identify service types and instance numbers. The optional administrator-configured dashboard link still requires sign-in.

## Delivery and recovery

Open **Report deliveries** for recent schedule outcomes and **Recent deliveries** for the destination queue.

- **Queued**, **Held until**, **Sending** and **Retry due** distinguish waiting for a worker, quiet hours, a request in flight and a confirmed unsuccessful attempt. Each destination is independent.
- **Accepted** means the receiver accepted the request. Final arrival depends on that provider. A known rejection can be retried up to five total attempts. **Failed** indicates exhausted attempts.
- **Delivery unknown** means a response was lost, an intermediary could not confirm acceptance, or the worker restarted during a send. No automatic replay follows. Check the recipient before deliberately sending a test. Webhook requests include a stable `Idempotency-Key` for retries of one scheduled delivery.
- **Skipped** includes expired work. A restart considers only the most recent eligible slot. The grace period is six hours, or 24 hours for weekly reports, from the scheduled time or the end of applicable quiet hours. **Cancelled** marks a withdrawn pending delivery. Removing the schedule also removes its associated report history.
- **Blocked** requires checking the destination rules or the database and matching encryption key. Other valid routes can continue.

The existing **Daily report at 08:00** shortcut appears as **Daily report** after upgrade. It retains the original recipient, subscriptions, format, last recorded day and pending queue. It covers the 24 hours preceding generation during the 08:00 hour. A missed hour is skipped. Editing more than its name or enabled state converts it to a custom schedule and clears the shortcut. Use the [rollback instructions](maintenance.md#upgrade-and-roll-back) before reverting the image.

## Reporting API

Use an authenticated administrator session on the same Insightarr installation. These aggregate GET routes use a read-only database snapshot. They cannot change a schedule, mark an incident reviewed, contact an upstream service or send a report. External scoped credentials and versioned endpoints belong to the 0.8.0 roadmap.

- `GET /api/reports/summary`

  Read one window

- `GET /api/reports/compare`

  Read a window and its baseline

Supply `start` and `end` as UTC Unix seconds. A comparison also requires `beforeStart` and `beforeEnd`. Each interval must increase, span at most 31 elapsed days, start within 366 days and end no later than the current time. Repeat `service` for individual positive instance IDs and `section` for sections. Omit these parameters for all instances and available sections. The section keys are `health`, `incidents`, `rss`, `scheduling`, `search`, `transfers`, `downloads`, `library`, `performance`, `anomalies`, `annotations` and `coverage`. Set `excludeMaintenance` and `includeAnomalies` explicitly to match the desired view. Both default to false.

For example, from a signed-in browser, use the same origin and a retained period. This example compares two consecutive UTC days. Replace the timestamps and instance IDs with values available on your installation.

[Open the example file `compare.http`](examples/compare.http)

The response includes `schemaVersion`, `generatedAt`, `timeZone`, `serviceCount`, `sections`, `current`, `baseline` and `metrics`. Each side includes Unix boundaries, local labels, elapsed seconds, sample counts, coverage percentages, excluded time and service evidence. Each metric has a stable ID, label, unit, current and baseline values, status and changes. Missing numeric values are JSON `null`. The absolute change is current minus baseline. A zero baseline yields no relative percentage. The absolute difference between percentages is in percentage points. Live-only values have no historical delta.

Use identical boundaries, scopes, filters and stored observations when comparing results. Later observations can revise historical readings. A missing session returns 401. Invalid windows or sections return 400, an unavailable service returns 404 and malformed typed inputs return 422. Writes are rejected. The administration screen reads its schedule list separately from `GET /api/reports/schedules`. Keep access to administrative data private.
