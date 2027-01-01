# Download Journey

Use **View Journey** to answer two questions. When did the video appear in Jellyfin? When did preview generation finish? In the [movie example](#compare-a-movie-and-an-episode), the video was available after **55 seconds**. Its previews took another **100 seconds** to finish.

[Follow a download](#follow-a-download) · [Investigate a warning](#investigate-a-warning) · [Check coverage](#check-trickplay-coverage) · [Read video jobs](#read-trickplay-history) · [Control titles](#control-titles) · [Supply measurements](#supply-video-measurements)

All examples and screenshots use synthetic data with titles hidden.

## Follow a download

1. Open **Activity → Queue** and filter by **Service**, or open **Monitoring → your Radarr, Sonarr or Whisparr instance → Queue**. Item numbers belong to one instance.
2. Read **Status** for the current stage, elapsed time and supporting observation. Choose **View Journey** to expand the row and **Hide Journey** to close it. With a keyboard, focus the button with **Tab** and press **Enter**.
3. Check **Last progress**, then read **Journey stages**. An earlier grab or failed attempt can explain a retry. A **Collection gap** marks a period without continuous observations.
4. Once the queue row disappears, look under **Monitoring → your Jellyfin instance → Trickplay**. Open a video from **Trickplay Coverage** or a recorded job from **Trickplay History**.

![Expanded queue item with stage evidence, timestamps and elapsed times](screenshots/journey091.png)

[Open full-size image](screenshots/journey091.png)

- **Search**, **Indexer query**, **Grabbed**

  A manager can report a search and the release it accepted. A confirmed Prowlarr query requires a matching origin and download ID. Several nearby queries without a unique link give **Uncertain**.

- **Download**

  qBittorrent reports when the torrent was added or Insightarr observes transfer activity. The first byte may arrive later. Conflicting timestamps or multiple matches prevent a reliable interval.

- **Waiting for import**, **Import**

  The wait runs from client completion to a linked import command. A file import event alone gives a timestamp. The copy duration remains **Unknown**.

- **Library available**, **Library scan**

  Insightarr records the first confirmed sighting in Jellyfin. Periodic checks can see a video later than it appeared. A concurrent scan gives context. Timing alone cannot link a scan to one file.

- **Trickplay**

  A verified video job can begin or finish while other work continues. An existing preview tells you only that a preview is available.

An import link needs a unique match between the reported import path and a Jellyfin video. Different mount paths, a reused path or multiple versions can leave a gap. Insightarr compares private fingerprints and keeps raw paths out of history. An exact path alone cannot identify the video behind a generation job.

## Investigate a warning

For a stalled download, check progress, speed and the observed idle period. Compare the client's peers, seeders and limits. Expand missing stages and collection gaps only when needed. A gap means observation was interrupted. Insightarr cannot infer a failure or a cause from that gap.

Use **Acknowledge** or **Dismiss** beside one warning. Acknowledgement clears attention for everyone and dismissal applies to your account. The download stays in the queue. Open **View Journey** on its row to undo or restore. Other transfers remain independent even if **Alerts** groups them together. A group action applies to its current items. A new attempt or a stall after recovery requires attention again. None of these actions changes the client or pauses notifications.


1. Open **Journey warnings** above the queue. Select **View Journey** to inspect the affected work. **Open Service** opens the original application. **Retained journey** can refer to an import that has left the queue.
2. In **Alerts**, select the service name to open the source, or choose **View Journey**. **Evidence at alert** shows when Insightarr captured the anonymous journey. The queue shows current observations. If several items share a warning, use **Journey item** to switch between them. **Dismiss** removes the occurrence from your personal attention list and badge while preserving history. Overview still flags a group awaiting shared acknowledgement. A recurrence after recovery opens a new occurrence.
3. To change one instance's limits, open **Monitoring → that instance → Queue → Journey thresholds**. Enter whole numbers from 1 to 1440 and choose **Save**. **Cancel** discards your edits. If another session saved first, choose **Use current settings** and review the new values before editing again.

![Growing queue warning with View Journey and Open Service](screenshots/journey033-warning.png)

[Open full-size image](screenshots/journey033-warning.png)

- **Stalled download**

  Default · 60 minutes

  What to check · A uniquely matched active download shows zero speed and unchanged progress. Check the client for peers and transfer activity. A pause suspends stall checks. Seeding can continue after completion.

- **Unmatched client**

  Default · 30 minutes

  What to check · A usable download ID stays absent from complete client lists. Check which clients are connected. Missing samples, truncated lists or ambiguous IDs cannot establish absence.

- **Repeated failures**

  Default · 5 failures

  What to check · Review distinct download or import failures since the last successful import. Seeing the same event on several polls counts once. Initial historical records do not trigger this warning.

- **Growing queue**

  Default · 5 consecutive increases

  What to check · Compare incoming work with download and import capacity. Before the warning opens, a flat count breaks the sequence. After it opens, look for a decrease.

- **Delayed import**

  Default · 60 minutes

  What to check · The manager still reports a pending import. Check the queue, storage and permissions. An active large copy can take longer without triggering a waiting warning.

- **Late library update**

  Default · 60 minutes

  What to check · Check the target server, path mapping and library scan. Insightarr needs a known destination and a fresh, complete inventory after the limit. A denied or partial check cannot establish absence.

For example, if the client finishes at **10:00** and the manager first reports a pending import at **10:03**, check for a delay from **11:03** onward. If the manager starts importing at **10:40**, even an hour of active copying falls outside that waiting period. A separate library timer starts from the recorded import.

For library checks, review [Service Map](incident-analysis.md#add-correct-or-remove-a-dependency). Read the manager as **Service** and Jellyfin as **Depends on**. A single **Required** Jellyfin destination can establish the intended target. With automatic matching, Insightarr needs one eligible destination and a previously verified arrival. **Excluded** removes a pair from consideration. A complete preview inventory can still lack usable paths for some videos. In that case Insightarr withholds the late-library warning.

Thresholds change warnings for the selected manager only. Downloads, imports and RSS schedules continue unchanged. Each warning type opens one incident per affected instance. Enabled destinations follow their existing **Alerts**, **Recoveries**, message format and link choices under [Settings → Notifications](notification-routing.md). Media titles stay out of messages.

## Check Trickplay Coverage

1. Open **Monitoring → your Jellyfin instance → Trickplay** and check **Inventory** and **Last check**. API-only monitoring reads server information, media folders and items. Allow read access to `System/Info`, `Library/MediaFolders` and `Items`. No media folder or log mount is needed.
2. Under **Trickplay Coverage**, find the numbered library and video type. **All libraries**, when shown, counts a video once across libraries. Multiple preview widths also count once.
3. Select **Missing** to open the confirmed missing items or **Total** to open all items. Use **Next** and **Previous** for lists longer than 100 videos. Choose **View Journey** below a video to investigate its arrival.

![Coverage of three out of four movies and the one movie with missing previews](screenshots/journey033-coverage.png)

[Open full-size image](screenshots/journey033-coverage.png)

**Virtual items skipped** below each total counts Jellyfin placeholders without a video file. These do not enter the total, the missing list or the percentage, and they cannot block an otherwise conclusive library check. **All libraries** counts each placeholder once per instance. A video with an omitted path alone remains in the inventory and cannot establish a missing import.

Three movies with previews out of four give **75%**. One of those three can also be **Processing** during regeneration. **Missing** requires an explicit empty preview result. An omitted or unreadable field gives **Unknown**. Empty groups, incomplete inventories and groups with unknown results have no definitive percentage.

Insightarr asks Jellyfin to list each movie in a collection separately. If a folder still appears in place of its movies, the check stays **Partial**. This request leaves the way Jellyfin displays your collections unchanged.

The background inventory runs about every ten minutes. Failed reads retry after about two minutes. Treat retained counts as historical when the inventory is stale or access is denied. A pass requests up to 1,000 items per page and follows smaller server pages. It reads at most 200 folders, 300 pages and 60,000 source records per instance. The overall time limit is four minutes. Check **Partial** before using any counts as totals.

## Read Trickplay History

**Generation and task runs** shows [task and generation summaries](jellyfin-trickplay.md#read-a-run). **Trickplay History** lists individual observations from a [supported log or measurement file](#supply-video-measurements). With only the API connected, coverage can be 100% while this history is empty.

![Video history with completed, skipped, failed and active jobs, including progress with and without a percentage](screenshots/journey033-history.png)

[Open full-size image](screenshots/journey033-history.png)

1. Choose **Last 24 hours** or **Last 7 days** under **Period**. Review up to 100 recent jobs. **Processing**, **Completed**, **Skipped** and **Failed** describe individual jobs. **Unknown** means the source left the result unresolved.
2. Check **Trickplay progress** for a measured percentage, elapsed time and **Last observed**. A task-wide percentage never fills in a missing video measurement. A gap or more than 45 seconds without an update can mark an observation stale. Elapsed time then stops at the last observation.
3. Select **Movie details** for the year or **Episode details** for season and episode numbers. Check resolution, HDR and source size in the row. Read **Video decoding** and **MJPEG encoding** separately. Hardware decoding can run alongside software encoding.
4. Open **View Journey** and compare **Concurrent work**. **Recorded** uses interval endpoints. **Sampled** uses observations such as playback or an unfinished job. Overlap measures shared time and cannot establish a cause of delay.

### Compare a movie and an episode

- **Time to availability**

  Movie · 55 s

  Episode · 55 s

- **Generation duration**

  Movie · 85 s

  Episode · 94 s

- **Generation during the scan**

  Movie · 25 s

  Episode · 24 s

- **Total elapsed**

  Movie · 155 s

  Episode · 164 s

The movie appeared 55 seconds after search began. Generation started at 70 seconds, the scan ended at 95 seconds and generation finished at 155 seconds. Adding the scan and generation durations would count 25 seconds twice.

![Movie details and journey with recording times and concurrent work](screenshots/journey033-movie.png)

[Open full-size image](screenshots/journey033-movie.png)

**Total elapsed** starts at the first linked stage and ends at the later of library availability and a recorded generation finish. Without a linked job it can end at availability. An unfinished job or a missing starting point can leave the total unknown.

![Episode details with season, episode number and an independent 164-second journey](screenshots/journey033-episode.png)

[Open full-size image](screenshots/journey033-episode.png)

## Control titles

Use **Show titles** in the **Trickplay** toolbar to see verified movie, episode and series names. The same choice applies to history, open library lists, details and journeys in this view. A job needs a verified Jellyfin item ID on the correct server. Identical titles, similar times or a completed task cannot supply that link. Unverified jobs stay anonymous. **Import evidence** uses names from the original manager.

**Hide titles** clears names and discards late responses. A reload clears the names and fetches them again only if the page still requests them. The tab remembers the choice across reloads until it closes or you sign out. The [shared privacy default](security.md#navigation-and-privacy) starts hidden. A page override leaves other tabs and instances unchanged.

## Supply video measurements

Follow [Optional read-only input](jellyfin-trickplay.md#optional-read-only-input) to attach one trusted file per Jellyfin connection. Recognized native log messages can record individual jobs. For custom instrumentation, write one JSON object per line to a read-only `.jsonl` input. Version 1 supplies summaries. Version 2 supplies individual video observations. Insightarr reads this file and does not install a producer.

These two synthetic lines describe one movie job. Use actual measured times in Unix seconds and an opaque job identifier unique to the attempt.

[Open the example file `trickplay-v2.jsonl`](examples/trickplay-v2.jsonl)

- Keep `jobId` stable across updates. Use a new value for a retry. Set `status` to `Processing`, `Completed`, `Skipped`, `Failed` or `Unknown`. An active job needs `observed` and no `end`. For a finished job, `observed` defaults to `end`. Future observations and those older than 90 days are ignored.
- Supply `itemId` from the associated Jellyfin server as 32 hexadecimal digits or a hyphenated UUID. Use `Movie` or `Episode` for `kind`. Missing or conflicting identity leaves the job anonymous.
- Omit unmeasured fields. Use `available` only for confirmed library visibility, `progress` for a video-specific percentage from 0 to 100, and `Hardware` or `Software` for each observed processing mode. No title or path is needed in the feed.
