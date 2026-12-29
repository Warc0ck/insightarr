# Statistics

Open **Statistics** to see a list of linked pages with short descriptions. The arrow beside **Statistics** expands or collapses the same list in the sidebar. Choose **Reports** to generate a report and manage deliveries on that page.

**Statistics → Overlaps** shows the seven-day RSS heatmap, Jellyfin task overlaps and collection gaps. Select **Task Runs**, **Transfers**, **Events** or **Alerts** for a separate hourly heatmap and a breakdown by service. Choose a [time range](history-analytics.md#choose-a-period) and optionally limit the results to one service. Choose **Refresh** to update the snapshot. No new polling of upstream services is required.

**Select an hour** on any of the five heatmaps to filter the results immediately. The full grid stays visible. Check the exact start and end below the grid, especially for a partial hour. Select another hour to switch, or select the same cell again or **Clear selection** to restore the period. On phones the hours wrap below each date and the breakdown uses cards. See [hourly results](history-analytics.md#filter-by-hour).

- **Task Runs** uses completion times and includes the full duration of observed runs, including failures.
- **Transfers** shows **Downloaded** and **Uploaded** for the selected period, in decimal GB (1 GB = 1,000,000,000 bytes). See each client in Breakdown. Average rates weight each speed sample equally. Switch the speed heatmap between download and upload.
- **Events** counts recorded *arr history entries at their source timestamps. A download can produce multiple entries.
- **Alerts** counts incidents opened in the selected window, including dismissed ones. Recovery time uses resolved incidents only.

Task Runs, Transfers, Events and Alerts support rolling and custom periods. Both boundary hours can be partial, so seven days can span eight calendar dates. The heatmap uses the configured local time zone. Repeated hours share a cell. A dash means no recorded observation, a blank is outside the window, and a measured zero is displayed as zero. Collection gaps and upstream history limits can affect the counts. No titles are requested.

See [retention, gap handling and recovery](history-analytics.md#retention-and-recovery) for the hourly and daily summaries, encrypted annotations and configuration journal.

### Transfer volume

The existing [qBittorrent transfer request](https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-%28qBittorrent-5.0%29#get-global-transfer-info) also supplies cumulative session bytes (`dl_info_data` and `up_info_data`). Insightarr keeps them for 31 days alongside the matching speed samples. Existing speed-only history remains available and cannot be backfilled into byte counts.

Each client starts from its first valid counter pair in the window. Summed differences use only observations inside that window. If either counter decreases, the pair becomes the new baseline and the crossing interval is excluded. Insightarr restarts preserve the baseline in SQLite. An undetectable qBittorrent restart between polls can undercount traffic. Monotonic changes across polling gaps are retained. **Partial totals** flags resets, gaps over 90 seconds or missing coverage of more than 90 seconds at either end. A dash means no comparable readings yet. Measured zero is shown as 0.00 GB. All-client totals sum available changes before rounding.

## Compare service performance

Open [Service Performance](history-analytics.md#service-performance) to compare response times for the same task and instance. On a phone, use the sort controls above each set of cards. On a tablet select a heading. Investigate a change alongside [anomaly detection](anomaly-detection.md) and coverage before adjusting any service.

![Expanded Series North trend with measured median API latency and striped hours without observations](screenshots/performance091.png)

[Open full-size image](screenshots/performance091.png)
