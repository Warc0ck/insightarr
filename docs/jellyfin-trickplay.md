# Jellyfin and Trickplay · Insightarr 0.3.2

Trickplay generates the preview images you see when moving through a video. A library scan can finish while Jellyfin is still creating them. Open **Monitoring → your Jellyfin instance → Trickplay** to check what finished and what else was running.

[Read a run](#read-a-run) · [Compare activity](#compare-activity) · [Optional read-only input](#optional-read-only-input) · [Privacy and limits](#privacy-and-limits)

For 0.3.3, see [Download Journey](download-journey.md). **Trickplay Coverage** uses Jellyfin's API to check the previews available now. **Trickplay History** requires individual job observations. Open **Movie details** or **Episode details**, then **View Journey** to compare availability and generation times.

The screenshots use synthetic data from isolated release checks.

## Read a run

1. Under **Settings → Services**, check the Jellyfin connection. Use a dedicated API key with access to server information, sessions and scheduled tasks. **Test** checks the draft. **Save** commits changes. Existing connections work without a log mount. The collector reads `System/Info`, `ScheduledTasks` and `Sessions`.
2. Open **Capabilities** and check **Scheduled Trickplay** and **Playback and transcodes**. **Optional Trickplay log** starts as **Not configured**. The background collector checks optional inputs. Connection tests only check the API.
3. In **Monitoring**, choose the instance by name. Check **Last successful collection**, choose **Last 24 hours** or **Last 7 days** under **Period**, then open **Trickplay**.
4. Under **Generation and task runs**, select **Details** on a row. Check **Source**, **Trigger** and **Result** before reading the counts.

- **API**

  **Scheduled task** identifies Jellyfin's `RefreshTrickplayImages` task. Jellyfin 12.4.0 returned `StartTimeUtc`, `EndTimeUtc`, `Id`, `Key`, `Name` and `Status` in its last execution result. A manual start can produce the same record. **Trigger** remains **Unknown**. A completed task alone cannot establish that any previews were created.

- **Log**

  A recognized pair of creation messages gives one generation interval. An explicit existing-preview observation gives a skipped item. Multiple preview widths can produce separate observations for one video. The log may omit skips, source sizes, hardware use or the reason work started.

- **Feed**

  An operator-provided record can report **Scheduled** or **Library scan**, a linked scan start, processed and skipped videos, source sizes and measured hardware use. Only supply fields supported by observations.

![API-only Jellyfin task showing unknown video counts, sizes and hardware use](screenshots/trickplay032-api-only.png)

[Open full-size image](screenshots/trickplay032-api-only.png)

In the example below, generation took **129 seconds**. The linked scan ended 34 seconds into the job, leaving **95 seconds** of work. One video was processed and one skipped. The estimate is **1.23 GB** because only the processed video contributes. An empty job with an explicit empty video list gives zero. Missing counts remain **Unknown**.

**Estimated size** adds known source sizes in decimal GB. **Incomplete coverage** means the total may omit some or all processed videos. It cannot measure disk reads, writes or NFS traffic. Read **Video decoding** and **MJPEG encoding** separately. This job used hardware for decoding and software for encoding. Software can be a fallback. Enabled acceleration settings alone cannot show what ran.

![Generation after a library scan with separate video counts and measured processing modes](screenshots/trickplay032-generation.png)

[Open full-size image](screenshots/trickplay032-generation.png)

## Compare activity

1. Enter **Daily backup windows** in the displayed time zone, for example `23:45-02:00, 13:00-14:00`. Select **Apply windows**. Clear the field and apply again to remove them. Valid windows carry over to **Timeline** and **Advisor** in this tab until reload. They leave the actual schedules unchanged.
2. Under **Time in common**, compare each category separately. In the example, RSS syncs overlapped for 62 seconds, import commands for 15, planned backups for 60 and observed backup tasks for 29. Each category counts a second once within the selected period. Categories can overlap each other. A window is a plan. Observed backup time comes from recorded `Backup` or `BackupDatabase` tasks. Zero means no overlap was observed.
3. Select **View on Timeline** to highlight the interval under **Activity → Timeline**. Choose **All Tasks** to clear filters, **Return to live** to resume the moving window, or **Back** to return to the same instance and period. On a phone, use **Menu** and tap **Details**. With a keyboard, use **Tab** and **Enter**.
4. Review **Playback and scans** and **Import evidence**. **Exact path** means both sources reported the same absolute path during the interval. A replacement can reuse a path, and different mounts can hide a match. **Time only** indicates coincidence. Neither proves file identity, a hard link or the cause of a slowdown. **Linked library scan** requires an explicit matching scan start. A simultaneous scan alone is a timing observation.

![Shared timeline with the Trickplay job selected alongside RSS syncs, imports and backup activity](screenshots/trickplay032-timeline.png)

[Open full-size image](screenshots/trickplay032-timeline.png)

An import history event marks a single instant. **File imports** uses recorded command intervals such as `DownloadedMoviesScan`, `DownloadedEpisodesScan` and `ManualImport`. A command can include scanning without a transfer. Missing commands leave the duration unknown.

The collector samples Jellyfin sessions about every 15 seconds. **Active playback** excludes paused sessions. **Transcode** uses `TranscodingInfo` during active playback and can overlap it. **Paused** uses `PlayState.IsPaused`. A failed session read, a connection revision or more than 30 seconds between observations breaks continuity. A single sample has no measured duration. **Playback gap** leaves that interval unclassified. Short activity between polls can be missed.

[Phone example with expanded evidence](screenshots/trickplay032-phone.png)

## Optional read-only input

Only use this option if you control the input and need information missing from the API. Choose one dedicated regular file per connection. Keep media libraries and the Docker socket outside the Insightarr container.

1. With the intended instance's **Trickplay** tab open, find the request to `/api/trickplay` in your browser's Network panel. Read the numeric `service` query parameter. It is the Insightarr connection ID. Recheck it if you remove and recreate the connection. Keep requests, headers and responses private.
2. On the Docker host, prepare a file readable by the container user (UID 10001). Choose a Jellyfin server log ending in `.log` or a custom measurement file ending in `.jsonl`. Merge the following example into the existing Compose service, replacing `5` with that ID. Keep the existing environment and data volume. Set `JELLYFIN_EVIDENCE_FILE` locally to the existing host file. For a native log, change both container filename extensions to `.log`.
3. Back up the current deployment and use a quiet maintenance window to recreate only Insightarr. Keep one scheduler running at a time. After a successful poll, check **Optional log** on the instance page. **Permission denied** warrants checking access and read-only flags. **Supported** confirms readable input. Check the accompanying message for missing observations or limited coverage. Recheck the mount after log rotation because a file bind mount can keep the old file open.
4. To stop collection, remove the extra mount and instance variable and recreate the same service. API monitoring continues. Existing history follows normal retention.

[Open the example file `jellyfin-compose.yaml`](examples/jellyfin-compose.yaml)

### Measurement format

**Feed** accepts one JSON object per line from your own instrumentation. Insightarr does not install a producer. Use Unix seconds for start and finish. The synthetic example below illustrates a completed version 1 summary in **Generation and task runs**. For 0.3.3 **Trickplay History** and **Trickplay progress**, see the [version 2 video measurements](download-journey.md#supply-video-measurements). Both formats can share the same instance file.

[Open the example file `trickplay-v1.jsonl`](examples/trickplay-v1.jsonl)

- Supply the exact recorded scan start only when linked. Omit an uncertain trigger. Give simultaneous jobs a distinct opaque string `id` to avoid merging identical intervals. Times in this example illustrate the format. Only completed jobs ending within the past 90 days are eligible.
- Include up to 1,024 videos per job. Use `processed` or `skipped`. Supply positive source bytes when measured. Each stage reports **Hardware** or **Software** only if every processed video agrees. Mixed or missing evidence gives **Unknown**.
- When there is exactly one processed video, its optional `path` field can support a path comparison. Omit it if you want to keep paths out of the input file.
- A native log needs timestamps with UTC offsets and recognized Jellyfin TrickplayManager messages. Changed formats or missing start or finish messages can prevent pairing. Insightarr reads up to the final 1 MiB, at most 16,000 native lines or 512 JSON lines, and keeps up to 512 run summaries per read. In 0.3.3 it also accepts up to 1,024 individual video observations per read. The collector waits up to two seconds.

## Privacy and limits

In [0.3.2-r1](security.md#navigation-and-privacy), use **Show titles** in the Trickplay toolbar to see names in **Import evidence** and in the import matches under **Details**. Each name belongs to an import from the original *arr service. Even **Exact path** cannot identify the video processed by a Jellyfin task. **View on Timeline** uses the Timeline page's title choice. **Hide titles** clears names from the open view. A dash means the source no longer has the record in its latest 100 events or a reliable name is unavailable.

In 0.3.3, the same [title choice](download-journey.md#control-titles) also covers individual video jobs and inventory lists. Jellyfin supplies these names only for verified item IDs on the selected instance. An unmatched job stays anonymous.

Insightarr retains derived jobs, session intervals and import evidence for 90 days. It compares paths through private keyed fingerprints. History and notifications exclude raw lines, media titles, paths and viewer names. Protect the original file, database, matching key and backups. Removing an input leaves the original file under your control.

**Since Last Visit → Trickplay evidence** counts generation and skip observations. A scheduled task appears under **Completed runs**. Do not add these counts to estimate unique videos. Check **Limited history** and **Collection gaps** before drawing conclusions. The shared timeline shows up to 20,000 rows. Previously stored tasks can remain visible after upgrade even when no individual job was recorded.
