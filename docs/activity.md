# Investigate activity

Start with the item you can identify. Use the service name and instance together. Two managers can report the same queue number for unrelated downloads.

1. In **Activity → Queue**, choose the manager and expand the item. Check the client match and the last event. Follow [Download Journey](download-journey.md) to compare the import time with library availability.
2. Open **Activity → History** for the same instance and period. Compare the source time with the latest collection. For a stalled task, use **Activity → Tasks** for the schedule and **Timeline** for observed runs.
3. Choose **Lock time range** on the timeline and inspect [alerts and dependencies](incident-analysis.md). Check [coverage](reliability.md) before treating an empty interval as quiet. Live queue and playback counts still describe the present.
4. Choose **Return to Live** before checking recovery. A newly finished run can appear after the next collection.

![Queue filtered to one simulated download with a matched client and a View Journey button](screenshots/queue091.png)

[Open full-size image](screenshots/queue091.png)

## Download Journey

Under **Activity → Queue**, click any column heading to sort ascending. Click it again to sort descending. The active heading shows the direction. Item numbers, progress, speed and time remaining use the underlying numeric values. Missing values and unmatched clients sort last in either direction. The optional **Title** column is sortable only while titles are visible. Hiding titles clears title sorting.

On phones, tap **Filters** to see the controls. Combine **Service**, **Status** and **Client** to narrow the queue. Choose **Unmatched** to find entries without a unique client match. The counter shows matching items out of the collected queue. **Reset** clears all three filters and restores the original order. These choices survive live updates while the page is open. They do not change download priorities or the separate Download Clients summary.

The item number identifies a download within its service. Choose **View Journey** to see the matching client and observed events below that row. On narrow screens the row also reveals speed, client and any requested title. Choose **Hide Journey** to close the details, or open another row. Missing or ambiguous evidence can leave a download unmatched.

![Expanded phone row with progress, remaining time, speed and matched client](screenshots/queue-mobile091.png)

[Open full-size image](screenshots/queue-mobile091.png)

## Sorting and filtering

Click a heading to sort ascending and click again for descending. Missing values stay last. Times, durations, rates and byte counts use the underlying values. **Reset** clears local filters and sorting. Live updates retain the controls while the table remains mounted.

- **Activity** includes the Queue, Download Journey, Download Clients, History and Now Playing. Hiding titles clears title-dependent controls.
- **Statistics** includes all three Overlaps tables and the four breakdowns. **Alerts** has an additional **Alert type** filter that applies to the cards, heatmap and breakdown together.
- **Activity → Tasks** lists connected applications’ schedules. **Activity → Timeline** includes recent runs. **Settings → Scheduling → Advisor** contains Schedule comparison and Projection details. A table filter leaves the simulation and timeline unchanged.
- **Alerts** supports combined Service, Status, Severity and Check / Incident filters. **Sort by** also offers severity and separate observation timestamps on both desktop and mobile. The list includes ongoing incidents and the latest 100 closures.

Use **All columns** or select a specific column and type a case-insensitive substring in **Filter rows**. This filter applies to the displayed rows, including existing limits on historical results. It does not change the collection scope, chart or panel totals. Queue and Alerts use dedicated selection lists. The optional Overview RSS Sync table has no sorting or filtering controls.

## Task Timeline and Schedule Advisor

Open **Activity → Timeline** and select one or several services. Leave all service boxes unchecked to see every instance. Select **RSS** to narrow the timeline. Each service instance and task has one row. Tap a row or use the arrow keys to select a run. Check the trigger, times and related activity. Use **Run in row** to separate nearby starts. See [zoom, time selection and overlays](dashboard-navigation.md#inspect-task-timeline). The timeline supports rolling windows from 15 minutes to 30 days and custom periods. Very short bars have a minimum width and may overlap at longer ranges. The **Recent runs** table lists up to 25 recent matching runs. On narrow screens, choose **Show details** for the end time, duration and any requested import title. Choose **Hide details** to collapse that row. The timeline includes up to 20,000 runs in the selected window and flags incomplete results.

**Settings → Scheduling → Advisor** models all connected services independently of the timeline filter. Set a step in minutes and optionally enter comma-separated daily backup windows such as `23:45-02:00, 13:00-14:00`. Click **Simulate**. The first RSS service in alphabetical order keeps its schedule, the second is delayed by one step, the third by two steps and so on. The default step is five minutes. The step resets when you leave the page. Applied windows are shared with **Trickplay** and **Timeline** in the current tab until reload.

**Observed** uses recorded runs in the selected historical period. The next 24 hours have three projections.

- **Active** follows saved Managed minutes and excludes fixed blackouts. Other instances keep their native projections. During Recovery the affected start times are uncertain.
- **Native only** simulates the current native intervals without Insightarr dispatch. In Managed mode these are the longer backup intervals.
- **Staggered** applies the selected offsets to the active projection. Shifted Managed starts inside a blackout are skipped. The preview leaves the saved plan unchanged.

Overview, Needs Attention and Activity → Tasks use the same next allowed Managed starts. **Backup due** shows the independent timer observed at the last collection. A later run can move that time. A pair of close backup times alone does not generate an upcoming Managed conflict warning. The warning compares the next starts for different services using a threshold of less than five minutes.

Advisor counts elapsed seconds with two or more services active, or one or more services active during the entered backup windows. Each second counts once. Projected duration uses the median positive duration over up to seven days. Native RSS adds its interval after completion. For Jellyfin interval triggers the last end time plus the interval provides an estimate. See **Projection details** for stale sources and unavailable durations. The daily backup windows in this simulation only measure overlap.

![Runs from several simulated services aligned on the same timeline](screenshots/timeline091.png)

[Open full-size image](screenshots/timeline091.png)

See [RSS scheduling](rss-scheduling.md) before applying a plan. The [task navigation guide](service-monitoring.md#where-did-tasks-move) lists the controls for connected services and Insightarr itself.
