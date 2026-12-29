# Connect Jellyfin

1. In the Jellyfin administration dashboard, create a dedicated key for Insightarr under [Advanced → API Keys](https://github.com/gethomepage/homepage/blob/dev/docs/widgets/services/jellyfin.md). Protect the credential and record which installation uses it.
2. In Insightarr, choose **Settings → Services → Add Service → Jellyfin**. Enter a unique **Name**, the base **URL** the container can reach (for example `https://services.example/jellyfin`) and the key. Include any configured base path. Insightarr adds the API routes and authentication header.
3. Select **Test**. Check server information, sessions and scheduled tasks under **Test capabilities**. Keep **Enable collection** selected and choose **Save**. Check **Monitoring → your instance → Playback** first. Allow time for the separate inventory pass.

**Service identity changed** means the server no longer matches the recorded library. Check the original server ID and routing before retrying. Collection, inventory and live title lookups require consistent identity. If you deliberately replaced the server, keep the old history separate and use a distinct connection and address for the new installation.

## Access and collection

The collector needs GET access to `System/Info`, `Sessions`, `ScheduledTasks`, `Library/MediaFolders` and `Items`. It reads playback and task information about every 15 seconds or longer. Inventory passes normally start ten minutes apart. A complete or partial inventory has its own freshness indicator. Insightarr never changes Jellyfin settings, starts tasks, controls playback or updates the library.

To inspect [Trickplay coverage](../download-journey.md#check-trickplay-coverage), compare available previews with the last inventory. A task completion alone cannot prove a particular video's previews finished. The [optional evidence file](../jellyfin-trickplay.md#optional-read-only-input) can supply job-level information. API monitoring requires no media directories.

## Storage and outages

Insightarr retains connection settings, an encrypted credential, counts, task timing, private fingerprints, current inventory and derived video details. Viewer names, media titles, raw log lines and paths stay out of stored history. Requested titles are for the current tab. Video jobs and records of absent items expire after 90 days, as do derived playback intervals, completed tasks, closed incidents and gaps. Individual performance checks and minute coverage last 31 days. Hourly and daily performance summaries last 90 and 365 days respectively.

A failed regular poll retries after at least 30 seconds. Current readings become stale at 90 seconds. A failed inventory normally retries after two minutes. Check the instance identity and library permissions, then compare inventory status and collection coverage. Playback between polls can go unobserved.

## Pause or remove

Open the instance in **Settings → Services**. Clear **Enable collection** and **Save** to keep the history, or choose **Remove** and confirm to delete the connection and associated history. Previous backups can still hold it. Remove any optional evidence mapping during a maintenance window and retire the dedicated key when no longer used.
