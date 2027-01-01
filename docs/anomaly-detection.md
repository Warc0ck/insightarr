# Anomaly Detection

**0.7.1** · [Service Performance](history-analytics.md#service-performance) · [Notifications](notifications.md#anomaly-alerts) · [Backup and restore](backup-restore.md)

Insightarr opens a **Warning** when performance deteriorates on three consecutive observations of the same metric on the same instance. Three consecutive normal observations confirm recovery. Detection runs locally and leaves service settings, RSS commands, timers and Dry Run evidence unchanged. External notifications require a separate choice for each destination.

## Investigate a warning

1. In **Alerts**, find the instance and select **Compare performance** on the anomaly. This opens the last recorded deviation for that occurrence. Check its observation time, the incident number and whether the incident is still open. The comparison remains available after recovery while the incident is retained.
2. Compare **Observed** with **Typical range**. Check **Samples** and **Days**. Expand the metric to see the **Comparison rule**, any baseline restart and the groups used to select earlier observations.
3. Check **Affected observations** for up to ten recent deviations. Times identify the start of a run or five-minute interval. **Related activity** can show overlapping work on that instance, workload or request counts. An overlap alone cannot establish cause.
4. Choose **Back to Alerts** to return to the filters. For current evidence, open **Statistics → Service Performance → Anomaly detection** and choose **Refresh**. The latest comparison for each enabled instance is independent of the historical period selected above it. Changing that period does not recalculate a past anomaly. To inspect surrounding activity, [lock the historical period](dashboard-navigation.md#follow-one-incident-across-pages) and open **Activity → Timeline**.

The incident comparison uses the [same controls as Service Performance](history-analytics.md#service-performance). On a phone, expand the metric on its card. On iPad and desktop, select the metric in the table. The comparison for an alert remains tied to that occurrence.

Use **Help** from the incident comparison, or select **Anomaly detection** in the bundled guide. The guide works offline once the client has loaded. Refreshing data and saving changes require a connection to Insightarr.

## Read the status

- **Insufficient history**

  The comparison needs at least 20 earlier observations across at least three distinct local dates. Check the baseline restart time and let measurements accumulate.

- **Missing observation**

  No usable current value. Check collection coverage, task times and request counts. A dash means unavailable. A missing reading cannot establish downtime, a stall or a recovery.

- **Deviation**

  The measurement reached the threshold in the worsening direction. Check the consecutive count before assuming there is an open incident.

- **Normal**

  The measurement did not reach the worsening threshold. An open incident remains open until the third consecutive normal reading.

One slow import, however large, cannot open a warning by itself. A fourth consecutive slow run updates the same incident. If two normal runs follow and then a measurement is missing, recovery needs three fresh normal runs. A new series of three deviations after recovery creates a new occurrence. **Dismiss** removes an occurrence from your personal attention list and badge. Shared counts still include it until acknowledgement or recovery. Its history and delivery settings remain intact.

## How Insightarr selects earlier observations

The **baseline** is the set of earlier readings used for comparison. Each instance has its own baseline for each metric and task. Two Sonarr instances never share an RSS baseline. Import types and Prowlarr search types are separate.

1. Start with the seven days before the observation. For a task, only earlier runs that finished by the current start qualify. If the sample fails either minimum, expand to 30 days. A day in the lookback is 24 elapsed hours. Distinct dates use the application time zone.
2. Within the first sufficient window, try to match size, workload, local hour and weekday in that order. If the exact weekday cannot be used, try weekdays versus weekends. Keep each refinement only if at least 20 observations on three dates remain. A busy hour can therefore have its own range. Check the groups shown on the row to see which refinements actually applied.
3. Size groups are below 1 GiB, 1 to under 10 GiB and 10 GiB or more. An import needs an unambiguous link to a measured transfer for size matching. Workload groups use the available count, such as active transfers or timed queries. Missing size or load can leave a broader comparison.

A change to an instance’s effective **Managed** RSS starts, including a blackout that changes those starts, or to the plan time zone restarts its RSS comparison. Entering or leaving Managed control also changes that baseline. A change to an observed RSS or Jellyfin task interval restarts the affected task. For Jellyfin, only the first reported interval trigger is available. Other trigger edits can go undetected. Older measurements remain in history. A proposal in [Schedule Replay](history-analytics.md#schedule-replay) has no effect.

## Measurements and thresholds

To review the defaults recorded at installation, open **Statistics → Configuration History**. Include the installation date in the selected period, filter by **Anomaly detection** and expand **Comparison rules**.

The median is the middle value. The median absolute deviation (MAD) is the middle distance of readings from the median. It describes the usual spread while limiting the effect of an isolated extreme reading.

Insightarr uses the **largest** of the minimum change below, three times the scaled MAD (3 × 1.4826 × MAD) and, for durations and latency only, 25% of the median. That margin extends above and below the median in the displayed range, with a lower limit of zero and an upper limit of 100% for success rates. Reaching the margin counts as a deviation only in the direction shown. An unusually fast task is healthy under this rule.

- **RSS Sync**

  One observation · Duration of one completed RSS task

  Minimum change · 5 s longer

- **Movie import**, **Episode import**, **Manual import**

  One observation · Duration of a completed import command of that type. An import event timestamp alone provides no duration.

  Minimum change · 15 s longer

- **Library scan**, **Trickplay**

  One observation · One completed Jellyfin scheduled task of that type. Its duration need not equal the work on a particular video.

  Minimum change · 30 s longer for a scan, 60 s longer for Trickplay

- **API latency**

  One observation · Median time of the measured status or metrics requests in the interval. Every check needs a timing.

  Minimum change · 100 ms higher

- **Search latency**

  One observation · Median of at least 10 timed, uncached Prowlarr queries of one type

  Minimum change · 500 ms higher

- **Search success**

  One observation · Successful queries as a share of at least 10 known outcomes of one type

  Minimum change · 10 percentage points lower

- **Byparr success**

  One observation · HTTP 200 responses as a share of at least 10 requests measured by counter increases within the interval

  Minimum change · 10 percentage points lower

- **Download progress**

  One observation · Median rate of progress of qualifying active qBittorrent transfers

  Minimum change · 0.1 percentage points per minute (pp/min) lower

**Example.** If 20 comparable RSS runs on three dates each took 20 seconds, the MAD is zero. Both the minimum change and 25% of the median are five seconds. The displayed range is 15–25 seconds. Runs of 25, 28 and 26 seconds reach the slow threshold three times and open one warning. For a success rate, a fall from 98% to 88% is ten percentage points. It qualifies only if the spread does not require a larger change.

### When readings count

- **Tasks** count distinct executions. Repeated polls of the same run and work still in progress do not add observations. A known missing completion, failed import history read or missed Managed execution can break the sequence. A completion arriving at least 90 seconds late cannot extend the current sequence.
- **Continuous measurements** use separate, completed five-minute UTC intervals. Each minute needs a successful check, with no partial or failed check and no gap of 90 seconds or more between checks. Three qualifying intervals cover 15 minutes. A loss of collection breaks the sequence even if the warning is already open.
- **Prowlarr** groups [RSS, Manual and Unknown queries](search-monitoring.md) separately, with independent counts for timing and outcomes. Nine timed queries cannot establish latency. Ten known outcomes can still establish a success rate. Incomplete history can invalidate an interval.
- **Byparr** counter decreases, inconsistent or missing counts and observed exporter restarts invalidate the rate. Only differences between readings in the same interval count.
- **Downloads** need the same active transfer in all five minutes, with no decrease in progress or gap of 90 seconds or more. Insightarr divides the change between its first and last readings by elapsed minutes. A transfer that disappears is excluded. No qualifying transfers means no reading.

## Delivery, history and privacy

**Anomaly alerts** starts off for new and upgraded destinations. [Preview and enable it separately](notifications.md#anomaly-alerts) for alerts, recoveries and daily report counts. The local **Alerts** page and existing fixed thresholds continue to work with the option off.

When the same measured HTTP 408 increase contributes to both a **Byparr timeouts** warning and an open success-rate anomaly on that instance, Insightarr keeps the evidence for both and avoids a second external alert. The fixed warning supplies the recovery and counts once in the report. An unrelated drop in success cannot suppress a later timeout warning. A long completed import and an item waiting for import can be separate problems, as can slow RSS completion and overdue RSS.

The first comparison can use retained measurements without issuing historical warnings. Earlier periods may have no latency or transfer evidence. Insightarr keeps five-minute samples for 31 days and the incident comparison with its incident, normally for 90 days after closure. Removing the service removes its measurements. Comparison details use times, counts and measurements without media titles, search terms, paths or transfer identifiers. Keep the database and matching application key together in protected [backups](history-analytics.md#retention-and-recovery).
