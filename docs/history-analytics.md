# History & Analytics

**0.7.1** · [Dashboard & Navigation](dashboard-navigation.md) · [Statistics](statistics.md) · [Anomaly Detection](anomaly-detection.md) · [Notifications](notifications.md) · [Scheduling](rss-scheduling.md) · [Backup and restore](backup-restore.md)

Open **Help** on the current page. The offline guide is part of the installed client and opens at the corresponding topic. It requires no external documentation server. Keep the application reachable to load data and save changes.

## Reports

In **0.7.0**, choose **Statistics → Reports** to inspect multiple selected instances together. See [Scheduled Reports](scheduled-reports.md) for the read-only API, period definitions and the relationship between a locked investigation and a recurring draft. Match the service set, anomaly preference, boundaries and maintenance filter when checking a result against **Compare**. Coverage includes observed fractions of boundary minutes.

## Choose a period

1. Open **Activity → History**, **Activity → Timeline** or **Statistics → Task Runs**. Choose a rolling period from **Last 15 minutes** to **Last 30 days**, a calendar preset or **Custom**. Each selection can span up to 31 elapsed days.
2. Check the displayed time zone, boundaries and elapsed time. The start belongs to the interval. The end belongs to the next interval. On a clock change, a midnight-to-08:00 night can last seven or nine hours. Repeated hours share a heatmap cell. Manual times in skipped or repeated minutes require an unambiguous alternative.
3. Choose **Edit boundaries** to adjust the values, then **Apply range**. **Refresh** updates the historical snapshot and recalculates a rolling preset. An applied custom range keeps its boundaries. A live status update leaves the historical snapshot in place. Live service state and the current queue can differ from conditions at the time of a recorded task.
4. Check **Collection coverage**. It counts full minutes with a successful sample. A gap may hide a short task. An empty result cannot establish an outage. Upstream history limits and late observations can change historical totals.
5. Select **Lock time range** to carry the displayed boundaries across pages. Use **Previous window** or **Next window** to move by the same elapsed duration. The [time lock](dashboard-navigation.md#follow-one-incident-across-pages) persists on reload in this tab. Choose **Return to Live** before opening a favorite with a different period.

## Filter by hour

1. Open **Statistics** and choose **Overlaps**, **Task Runs**, **Transfers**, **Events** or **Alerts**. Choose the period, service and any alert type first.
2. Select a cell to update the results, annotations and collection coverage immediately. The selected cell has a double border. The full heatmap stays visible with its original color scale. The displayed boundaries below it include only time inside the original period. For example, a 13:00 cell in a snapshot ending at 13:28:32 includes observations from 13:00:00 up to, but excluding, 13:28:32.
3. Check the summary and breakdown. A dash means no recorded observation. Selecting it can help check coverage. A skipped clock hour is unavailable. Two occurrences of a repeated local hour share a cell. Phones show the hour inside each cell and stack results as sortable cards.
4. Choose a different cell to switch hours. Select the same cell again, press **Escape** in the grid or choose **Clear selection** to restore the full period. Selecting an hour leaves the time lock, service, alert type and table filters intact. Changing the source period, service or alert type starts a new selection.

| View | What belongs to the hour |
| --- | --- |
| Overlaps | RSS pairs and Jellyfin task overlaps that start during the hour, after clipping to the original period. Durations cover the overlap inside that period. A pair still active in the next hour counts once. Collection gaps intersecting the hour keep their original timestamps. Counts precede the display limit of 100 recent rows per list. |
| Task Runs | Runs completed during the hour, with their full duration. |
| Transfers | Average and peak rates from samples in the hour. Volumes require two comparable readings inside the interval. Switching **Download** and **Upload** keeps the selection. |
| Events | Events with a source timestamp in the hour. |
| Alerts | Incidents opened during the hour, including dismissed ones. **Still open** shows current status. |

The same interaction applies to the hourly charts and their breakdowns under **Monitoring**. Separate live panels keep their own scope.

## Compare

1. Open **Statistics → Compare** and choose a service or keep **All services**. Compare today to yesterday up to the same local time, the last two completed nights from 00:00 to 08:00, two consecutive full seven-day periods ending at midnight, the 24 hours before and after a schedule revision, or two custom periods. For a recent revision, the future part has no observations.
2. Check samples, elapsed time and coverage on both sides. Compare counts one successful service-minute once, including observed fractions of boundary minutes in coverage. The denominator is elapsed time times the number of selected instances. A newly added service has missing evidence before its first collection. Removed services no longer contribute observations.
3. Leave maintenance included to see the full period. Select **Exclude maintenance windows** for a second reading. An applicable one-time or recurring window removes that span from the whole selection and the corresponding local offset from the other period. A removed window stops affecting comparisons at removal. Overlapping exclusions count once. Inspect excluded time and sample counts together with the original coverage. The database keeps all observations.
4. Read **Measured changes** as current minus baseline. A zero baseline yields only an absolute change. A dash indicates missing or insufficient evidence. Use hourly rates when duration differs and check workload before drawing conclusions.

RSS counts use starts in the selected time. Median duration uses those runs. Overlap measures elapsed time with at least two different RSS instances active, including the portion of a run that crosses into the window. Overlap involving three instances still counts each second once. Scheduled Trickplay runs and measured jobs on the same Jellyfin instance are merged for elapsed time. A successful connection alone cannot establish that a specific task was available.

Byparr counts observed HTTP 408 increments with both readings inside one included span. Prowlarr lists all queries and unknown outcomes separately. Its failure percentage uses known outcomes. Transfer volume uses cumulative byte pairs within each included span. A counter decrease starts a fresh baseline. Gaps, counter resets and unequal coverage limit the comparison. A timing difference alone cannot explain a timeout.

## Service Performance

Select an instance under **Statistics → Service Performance**. Choose the trend and inspect the exact measurements below the chart. The median is the middle measurement. The 95th percentile uses the nearest rank, so occasional slow requests are visible without being the typical value.

On a phone, the service summary, trend measurements and **Anomaly detection** each have their own cards and controls. Choose a column under **Sort by**, then tap **↑ ASC** or **↓ DESC** to reverse the order. The arrow shows the current order. **Default order** clears only the sort. To search one field, choose a column instead of **All columns** and enter text in **Filter rows**. **Reset** clears the filter and sort for that list.

On iPad and desktop, select a column heading to sort, then select it again to reverse the order. Scroll inside a table to reach the remaining columns. Rotate the device without reloading the page to keep the current filters, sort order and open details.

- API latency times the existing status request, or the metrics read on Byparr. It excludes later requests in the same polling cycle. Latency has no historical backfill.
- Availability is successful checks divided by successful plus failed checks. Partial checks and missing checks are separate. A disconnect requires an observed failure after a recent successful check. A missing interval alone does not count as a disconnect.
- Task duration uses completed spans. Reported failures count explicit failure results. An observed task with an unknown outcome supplies duration only. The table shows a dash when all outcomes are unknown.
- Download progress records at most one observation per active transfer per minute, with a derived identifier. The detector uses five-minute intervals to measure progress.

Below the trend, **Anomaly detection** compares the latest readings for each enabled instance and metric with comparable observations from the previous seven or 30 days. The period picker affects only the historical trend. Choose **Refresh** to update both sections. Select a metric for the [comparison rule, sample requirements and affected observations](anomaly-detection.md#measurements-and-thresholds). For the evidence behind a particular warning, use **Alerts → Compare performance**.

## Configuration History

Open **Statistics → Configuration History**. Expand a subject to inspect previous and current settings. Select **Compare 24 hours before and after** on an RSS change to inspect the surrounding activity. Compare a quiet period with a busy one cautiously.

Select a period that includes the installation of 0.5.1. Under **Anomaly detection**, expand **Comparison rules** to inspect the sample requirements and thresholds recorded once at installation. Under **Notifications**, expand a destination number to review changes to **Anomaly alerts**. The option starts off on upgrade. A task’s comparison can restart after an effective schedule change even though its past runs remain in the history table.

The journal records effective changes to RSS mode, minutes and blackouts, service creation, rename count, enablement and removal, warning thresholds, subscriptions, notification rules and quiet hours, maintenance windows, title privacy and Overview layout. It uses instance or destination numbers. Private names, addresses, tokens, credentials, notes and arbitrary text stay out of the journal. An existing installation starts with a baseline and the available dated schedule revisions. It cannot reconstruct other older edits.

## Schedule Replay

1. Open **Settings → Scheduling → Advisor → Schedule Replay**. Choose the historical period. Review the saved hourly minutes and edit the proposal. Leave at least ten minutes between starts for one service and five between services.
2. Enter daily RSS blackouts as needed. For example, `01:55-02:15` excludes 01:55 and permits 02:15. Add daily backup windows separately. They describe planned conflicts and provide no evidence that a backup actually ran.
3. Choose **Typical** for median durations or **Conservative** for the 95th percentile. Select **Run replay**. **Measured · Actual** uses observed runs. **Simulated · Recorded plan** uses the retained schedule revisions. **Simulated · Proposal** applies the edited plan to the same window. Both simulations use the same completed positive durations per service and task.
4. Inspect the sample counts, covered minutes, **Uncertain intervals** and assumptions. The scheduler retains up to 100 recorded revisions plus the current plan. Missing revisions, recovery periods, unobserved durations and collection gaps limit the result. Select a shorter period if more than 20,000 RSS and Trickplay records match.

Replay counts starts within the period and clips overlap at its end. It counts continuous conflict intervals and their minutes. Recorded Trickplay activity stays fixed for both proposals. Replay cannot predict network behavior or timeouts. It runs with read-only database access, sends no commands, changes no timers and adds no Dry Run evidence.

## Annotations

1. Under **Statistics → Annotations**, choose **Add annotation**. Enter a title and start time. An optional end makes an interval. Choose affected services or leave the selection empty for a system-wide entry. Keep credentials and media titles out of the text.
2. To mark maintenance, use **Alerts → Manage → Create maintenance window → Add annotation**. A weekly window links its first occurrence. Expand **Linked annotations** in **Settings → Notifications**. Editing or deleting the marker leaves the window unchanged.
3. Expand markers in charts, timelines, incident details, comparisons and reports. Choose **All dates** in Annotations to include future and older entries. Select a title to edit or delete it on all devices. A stale revision must be reopened before saving.
4. Titles and notes are encrypted using the application key. The signed-in administrator can read them. Daily reports include only a count and up to five times within the reporting interval. A restricted destination counts entries that intersect its service selection. Only unrestricted destinations count system-wide entries. Compact reports include the count alone.

## Retention and recovery

- **Transfer samples and byte counters, minute coverage, individual performance checks, download progress and five-minute anomaly samples**

  31 days

- **Task runs, events, closed incidents and their anomaly evidence, gaps, hourly performance summaries**

  90 days

- **Daily performance summaries and redacted configuration changes**

  365 days

- **Annotations**

  Until deleted by the administrator

Hourly maintenance builds completed UTC hours and merges them into UTC days. Late task evidence updates its buckets. Histograms preserve the weighting of the original samples. Empty periods remain empty. Older selections use complete retained buckets. Boundary fragments without detail or a complete bucket can be unavailable. Cleanup follows the regular maintenance cycle. Deleting a service removes its measurements. Protected snapshots may still contain older entries.

Keep the database and matching key together for recovery. Use **System → Backup** and the [restore procedure](backup-restore.md). Check credentials, summaries, annotations and service identities with outbound networking disabled. Before a downgrade protect a fresh copy. For a return to 0.5.0, [review pending messages and anomaly subscriptions](notifications.md#from-050-to-051). The 0.4.0 cleanup cycle retains only seven days of transfers and eight days of coverage. It cannot display annotations or continue the new measurements. See the [0.5.0 rollback instructions](maintenance.md#upgrade-and-roll-back).
