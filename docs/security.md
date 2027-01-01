# Security and privacy

Keep the installation on a trusted network. Use HTTPS for remote access, protect the connection from the proxy to the container and enable secure cookies at the HTTPS address. Retain a working local administrator when setting up [single sign-on](authentik.md). Use a separate [account](users.md) for each person and a separate [read key](api.md) per client. Test permissions with a limited account.

## Account and security

Open **My Account → Change Password**. Local users can change their password by entering the current password and the new password twice. The strength estimate is a local length and repetition heuristic. Other sessions are signed out by default. Clearing the checkbox retains them. The current cookie is replaced after a successful change. Open **Active Sessions** to review sign-in, activity and expiry times and revoke one or all other sessions. Polling counts as activity. Sessions expire after 12 hours or a restart.

Administrative actions can take time while Insightarr waits for a service or database lock. If a session ends or permissions change during a check, sign in again and review the current settings before retrying. Check delivery or task history first whenever the outcome is uncertain.

## Navigation and privacy

Use [Saved Views](dashboard-navigation.md#save-a-view-and-pin-a-favorite) to store supported filters, a fixed interval or a moving period. Choose **Pin to Favorites** for sidebar access. Use neutral names. Your encrypted list and its order are included in backups. Links and shortcuts omit title choices and text searches. A time lock stays in the current tab on reload. **Return to Live**, sign-out and closing the tab release the lock.

Expand **Monitoring**, **Activity**, **Settings** or **System** to choose a page. Reloading the browser returns to that page and its selected view. Monitoring also keeps the instance and period. Timeline keeps the selected services. A new tab at the root opens Overview. A link ending in `#alerts` opens Alerts. Save any edits before reloading. The browser does not restore unsaved forms or table searches.

1. Open **My Account → Preferences** with media title access. Select **Show media titles by default** and choose **Save** to show names across browsers, including after signing in again. Clear it and save to start with names hidden. New accounts start with the option off. The original administrator keeps the previous setting.
2. Use **Show titles** or **Hide titles** in the toolbar to change only the open page in this tab. The choice follows that page across navigation and reloads. Monitoring keeps separate choices for each instance and view. Switch back to your account default to clear an exception. Closing the tab or signing out clears its choices.
3. For example, with the default off, choose **Show titles** on **Monitoring → Sonarr → Queue**. Its expanded **Download Journey** also shows the name. **Activity → Queue**, the instance's **History** and other Sonarr instances still start hidden.

- **Activity → Queue** and **History**, or the same views in Radarr, Sonarr and Whisparr

  Each service's latest 100 queue items or history records, matched by instance and record ID

- **Review Activity**

  The corresponding *arr history event, matched by instance and record ID

- **Activity → Timeline**, including **View on Timeline**

  *arr file imports within the selected services

- **Monitoring → Jellyfin → Trickplay → Import evidence** and import matches in run details

  The *arr import event. A matching path or time does not identify a Jellyfin video.

- **Monitoring → Jellyfin → Trickplay** history, coverage lists, details and journeys

  Verified Jellyfin items in the selected instance. The alert history remains anonymous. See [Control titles](download-journey.md#control-titles).

- **Activity → Now Playing** and **Monitoring → Jellyfin → Playback**

  Active, unpaused Jellyfin sessions. Live names can briefly differ from collected counts.

- **Monitoring → qBittorrent → Observed Torrents**

  The selected client's active and recently completed torrents. Matches use a temporary reference for that instance. Row order is irrelevant.

Only a visible page with names enabled requests them. For all history and import views, each *arr service can supply names for its latest 100 events. Older events may still be visible without names. A reload fetches fresh names. A dash means a name was missing, unsafe to display or could not be matched reliably. The browser refreshes names every 30 seconds. Responses use `Cache-Control: no-store`. The account preference and tab choices contain no media names. Names stay out of URLs, history, SQLite, backups and notifications.

Select an alert's service name to open its configured web address in a new tab. Your browser must be able to reach it. **Dismiss** hides an open occurrence from your personal attention list and badge, retaining it in **Alerts** across restarts. Overview still shows a separate notice for missing shared acknowledgements. **Restore** brings it back. Recovery ends the occurrence and a new occurrence appears again. Dismissal leaves the service status and notification rules unchanged.

## Sources and limits

- Sonarr, Radarr and Whisparr use API v3. Supply the API key from the service. Jellyfin uses a dedicated API key with access to server information, sessions and scheduled tasks. qBittorrent needs [API key authentication](https://github.com/qbittorrent/qBittorrent/wiki/API-Key-Authentication-%28%E2%89%A5v5.2.0%29) from version 5.2.0. Prefer HTTPS. A key may have broader permissions than the collector uses.
- Typical minimum polling intervals are 5 seconds for qBittorrent, 15 seconds for the other services, 5 minutes for *arr counts and health and 30 seconds after failure. Slow services can lengthen the cycle. Use a single application process per volume.
- Each Sonarr, Radarr or Whisparr poll reads at most 100 queue records and 100 history records. Each qBittorrent poll looks at up to 250 downloading and 100 recently completed entries. Exact, unambiguous matching uses download identifiers. Short runs between polls or activity outside these windows can be missed. Unavailable data should be treated as unknown. A dash in the heatmap means no recorded pair.
- Prowlarr uses API v1 and reads up to five recent history pages of 100 records per poll. A compatible Byparr instance exposes `/metrics` directly. Query metadata and measured timeout intervals have 90-day retention. See [Search Monitoring](search-monitoring.md) for missing data, instance identification and counter resets.
- The collector retains events, completed task runs, closed incidents and gaps for 90 days, transfer samples, minute coverage and performance detail for 31 days and delivery records for 30 days. A held delivery can remain pending beyond that period. The Overview graph covers 8 hours. Overlaps uses up to 20,000 runs in the selected period. The other Statistics views use the stored rows within the selected period. The history table shows the latest 150 events. A gap is recorded on recovery after an error, a partially failed required collection or more than 90 seconds between successful polls. An index of retained observation keys orders new arrivals for review, starting at upgrade. It follows the underlying retention and service deletions.
- Service names, URLs, download identifiers, derived state and event metadata are sensitive. Video titles, viewer names, paths and raw responses are excluded from normal collection. Service keys, destination credentials, endpoints and private note text use Fernet encryption. Routing rules, queued message text and other database records can be read from a snapshot. Anyone with the entire volume can recover the keys. Protect it and all copies. Use neutral service names because notifications include them. Keep credentials, paths and media titles out of notes.

## Before sharing evidence

Review [diagnostics](diagnostics.md) and remove private information. Report a suspected security issue privately to the repository owner with a minimal synthetic example. Never post credentials, raw logs, exported settings or screenshots of private services.
