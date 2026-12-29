# Incident Analysis · Insightarr 0.3.1

Use **Investigate** to trace an alert or a recorded task. Use **Service Map** to see which instances depend on one another today. A dependency can suggest where to look. It cannot establish why a request failed.

[Read the evidence](#read-the-evidence) · [Service Map](#read-the-service-map) · [Edit dependencies](#add-correct-or-remove-a-dependency) · [Notifications and recovery](#notifications-recovery-and-privacy)

The examples and screenshots use synthetic data from isolated release checks.

## Start with an alert or task

1. In **Alerts**, filter by **Service** and choose **Investigate** on the occurrence you want to examine. For a task, open **Activity → Timeline**, select a history window and the relevant services, then choose **Investigate** in **Recent runs**. To inspect one instance, open its **Tasks** tab under **Monitoring** and choose the **Period** first.
2. Check the instance, incident number or task start time, duration and time zone. **Impact** describes what could be affected. **What to check** suggests the next checks. Select a service name to open its [Monitoring page](service-monitoring.md) or **Open Service** to visit the application itself.
3. Read **Source and verified** first. Then select **Coincidences** to compare nearby events or **All events** to see them in order. **Refresh** rereads the investigation. **Back** returns to the preceding view with the selected service and period.
4. On a phone, use **Menu** to reach **Alerts** or **Activity**. Tap **Investigate** on the relevant row and scroll past the summary to the timeline. The same filters are available by touch. With a keyboard, use **Tab** to move between controls and **Enter** to activate a focused button.

Opening an investigation leaves alerts, task history and RSS timers unchanged. **No completed run** means the task lacks usable start and end times. **Task identifier unavailable** means a saved task label cannot safely identify a run.

[Phone layout](screenshots/incident031-phone.png) · [Investigation of a specific Radarr task](screenshots/incident031-task.png)

## Read the evidence

| Timeline label | What the row establishes |
| --- | --- |
| **Source** | The exact occurrence or recorded run you selected. Two instances can run the same task at the same time. |
| **Verified** | The row explains the direct evidence, such as a measured counter increase on the selected Byparr instance or a recorded recovery. A counter interval can contain several requests. |
| **Coincidence** | The event falls in the investigation window. Its own source may be known even when its connection to the selected incident is uncertain. |

### Example · Three timeouts and three failed queries

In the example, **Browser East** recorded three HTTP 408 increases. The highest sampled queue depth was eight. Radarr ran RSS Sync for 49 seconds and Whisparr for 55 seconds. Their runs overlapped for 40 seconds. Prowlarr identified Radarr as the source of three failed RSS queries against indexer **#2**. A Radarr indexer warning appeared later.

The query history identifies the client and indexer. The Byparr counter provides no request IDs to match against those queries. Equal counts and overlapping times leave that link unverified. Check **Browser East → Capacity**, then **Index East → Queries** and **Indexers**. Review the Radarr warning under its own incident number. A concurrent outage on **Sonarr Archive** has its own investigation.

![Byparr incident with measured increments, peak queue, overlapping RSS runs, failed queries and a separate indexer warning](screenshots/incident031-investigate.png)

[Open full-size image](screenshots/incident031-investigate.png)

### Check the window and scheduling context

- **Selected range** carries over from the source view. **Evidence window** starts 15 minutes before the event. It normally ends at the current time, alert closure or 15 minutes after the task finishes, whichever applies. The selected range caps the window. Following a confirmed timeout recovery, a delayed indexer warning can appear for up to 15 more minutes, stopping before the next occurrence.
- **RSS overlap** gives the longest overlap with an individual RSS run on another service. **RSS mode at start** and **Blackout at start** describe the plan at the selected event. Each RSS row uses its own start time. Older runs can show **Unknown** if schedule history is missing. **Dry Run** sends no RSS commands. For a Managed run, check the command evidence in [Scheduler Health](reliability.md) before attributing the start to Insightarr.
- **Peak Byparr queue** uses sampled depths. A brief peak can fall between collections. A timeout investigation uses the selected Byparr instance. For RSS and indexer investigations, check the service named on each peak row. **Unknown** means no usable reading. Queue history begins with 0.3.1.
- **Limited history** flags a shortened window or a display limit. Each investigation can include up to 200 RSS runs, 200 failed queries, 200 timeout intervals and 200 related health warnings. Check the underlying **Alerts**, **Activity → Timeline** and individual **Monitoring** pages for more context. Collection gaps and missing source records can still leave events unobserved.

## Read the Service Map

Open **Service Map** in the sidebar. Each card represents one configured instance. Select a card to open **Monitoring**. Under **Dependencies**, read each arrow from left to right. For example, **Radarr → qBittorrent** means Radarr uses that download client. **Show paths for** filters both incoming and outgoing links. **Reset** clears the filter.

| State | What to check |
| --- | --- |
| **Healthy** | Insightarr has a current collection and no detected problem on the card. Individual requests can still fail. |
| **Degraded** | Look for a partial collection, open alert, blocked indexer or missing HTTP 408 counter. |
| **Failed** | The latest collection failed. Check connectivity and access to that instance. |
| **Unknown** | The instance is disabled, has never been checked or lacks a reading less than 90 seconds old. |

Path status summarizes the two endpoints. It does not test traffic between them. **Observed** shows the evidence and its time. A unique query origin can connect a client to Prowlarr. A queue ID matching a transfer on one qBittorrent instance can connect several clients to that same instance. An unsaved discovery can disappear when the item leaves the collected lists. Saved automatic pairs stay visible.

When a stalled download is the only issue, **Acknowledge** clears the yellow warning on the service and its dependencies. The card shows a neutral **Acknowledged** label. **Dismiss** hides the label for your account. Other faults remain visible. Acknowledgement preserves history and delivery rules. Recovery closes the incident and a later occurrence starts afresh.

**Suggested dependencies** use configured instances. Review **Required** links from each Radarr, Sonarr and Whisparr to Prowlarr and qBittorrent, and **Optional** links from Prowlarr to Byparr. Jellyfin and qBittorrent need no outgoing suggestions. Select **Review** and confirm the exact pair before saving. Existing assignments and exclusions take precedence.

For example, save three automatic pairs from Radarr, Sonarr and Whisparr to the same client. With only a Radarr transfer, that pair shows **Observed**. The other two stay **Automatic · Not observed** until their own evidence arrives. The pair alone establishes neither activity nor a fault.

**Stale evidence** appears when an observation reaches 24 hours or an endpoint fails or lacks current data. **Configured** shows the administrator's mapping and edit time separately. An explicit mapping persists even when its supporting observation ages out.

![Two Sonarr instances, a shared download client, an optional dependency and an ambiguous query origin](screenshots/incident031-service-map.png)

[Open full-size image](screenshots/incident031-service-map.png)

When you open **Service Map** from **Investigate**, **Affected** marks the selected service. **Time coincidence** marks nearby activity. **Possible path · unverified** highlights a current dependency touching the affected service. Today's map may differ from the configuration at the time of the incident.

[View the map with incident highlights](screenshots/incident031-affected.png)

## Add, correct or remove a dependency

1. Confirm the relationship in the applications first. A shared host can leave two Sonarr instances under **Uncertain matches**. A transfer found on two clients can also be ambiguous. Leave an uncertain match unresolved until you can identify the correct pair.
2. Choose **Add Dependency**, then select **Service** and **Depends on**. Alternatively, use **Map** beside a candidate or **Edit** beside a path to open that pair.
3. Choose **Mapping** and review the effect before saving.

   | Mapping | Effect |
   | --- | --- |
   | **Required** | Record a dependency needed for normal operation. |
   | **Optional** | Record a dependency used for some functions. |
   | **Excluded** | Move an incorrect pair to **Excluded paths** and retain its observations for review. |
   | **Automatic** | Save the pair and use observations for evidence. Keep it across empty queues, refreshes and restarts. |

4. Choose **Save** for a change, **Cancel** to discard a draft or **Close** for an unchanged form. If another session changes the map or service settings, close the editor, refresh and review the current values before trying again.

![Adding a required dependency from Sonarr Archive to qBittorrent](screenshots/incident031-dependency.png)

[Open full-size image](screenshots/incident031-dependency.png)

To correct a wrong endpoint, exclude the incorrect pair, then add the correct pair. Manager links to Jellyfin affect [journey matching and future library warnings](download-journey.md). Map edits leave source settings and timers unchanged. They do not rewrite historical query origins or prove that a request followed a particular route.

## Notifications, recovery and privacy

In **Settings → Notifications**, select **Alerts**, **Recoveries** and a message format for each destination. Insightarr queues one opening alert per occurrence for each enabled destination subscribed to alerts. Further observations update the investigation without queuing that opening alert again. An independent health warning can generate its own alert. **Detailed** includes the incident number.

If a destination accepts a message but its acknowledgement is lost, a delivery retry can produce another copy. Check [notification routing and retries](notification-routing.md) before treating a repeated message as a new incident.

The [Byparr timeout rule](search-monitoring.md#when-a-timeout-warning-opens-and-recovers) works without Prowlarr or any later health warning. Recovery requires enough continuous measurements to confirm fewer than three timeouts in 15 minutes. Its recovery message counts open indexer health warnings across services separately. Those warnings clear through their own health checks. **Dismiss** hides an occurrence while preserving history. A recurrence after recovery opens a new incident.

Keep credentials and sensitive text out of service names. Investigation history uses identifiers, timestamps, categories and measurements. Search terms, media titles, API keys, raw request URLs and response bodies stay out of incident evidence and messages. Enabling **Include service links** separately shares configured addresses with that destination.

Task runs, query records, timeout intervals, queue samples and closed incidents have 90-day retention. Disabling collection preserves history and closes alerts administratively. **Closed** without recovery evidence does not establish that the issue cleared. Removing a service also deletes its mappings and associated history. Earlier [backups](backup-restore.md) may still contain these records. To remove only a dependency, edit the map.
