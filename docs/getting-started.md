# Get your first reading

Want to explore without connecting anything? Start a separate [demo](demo-mode.md). For real readings, keep the demo volume separate and follow these steps.

## Start the server

1. Check [compatibility](compatibility.md), then [install with Docker Compose](installation.md). Set the time zone before making schedules. Sign in with the first administrator account.
2. Choose **Monitoring only** during setup. It supports collection, alerts and history. You can [change modes](operating-modes.md) later. Leave existing RSS settings alone.
3. Identify one service the container can reach. Use its internal DNS name or a trusted HTTPS address, including any path prefix. Loopback inside the container points back to Insightarr.

## Connect one service

1. Open **Settings → Services → Add Service**. On a phone, open **Menu** first. Select the service type and a unique name. For example, name two Sonarr connections **Series North** and **Series Archive**.
2. Follow the service guide for the address, key and permissions. Choose [Sonarr](integrations/sonarr.md), [Radarr](integrations/radarr.md), [Whisparr](integrations/whisparr.md), [qBittorrent](integrations/qbittorrent.md), [Jellyfin](integrations/jellyfin.md), [Prowlarr](integrations/prowlarr.md) or [Byparr](integrations/byparr.md). Byparr uses its metrics endpoint without a key.
3. Choose **Test** and inspect the capabilities. If a check fails, keep the draft open, correct the URL or credential and test again. Leave **Enable collection** selected. Choose **Save**.
4. Open **Overview** and select the new service. Wait for **Last successful collection** to advance. Confirm a reading against the source application. An empty queue can be correct. A dash indicates missing evidence. If the timestamp stays old, see [connection checks](configuration.md#check-saved-connections).

The address and masked key below belong to a synthetic example. Use the address and credentials for your own service.

![A successful Sonarr test with Test capabilities, Cancel and Save in the open form](screenshots/connection091.png)

[Open full-size image](screenshots/connection091.png)

After saving, check the collection timestamp on the same instance.

![Series North with Last successful collection and a link to the connected instance](screenshots/collection091.png)

[Open full-size image](screenshots/collection091.png)

## Decide what to monitor

- [Arrange Overview](dashboard-navigation.md#arrange-overview) and follow a [queue item](activity.md). **Help** opens the installed guide on the current topic.
- [Create a limited account](users.md) before sharing access. [Review privacy](security.md) before enabling titles or external clients.
- [Verify a backup](backup-restore.md) before relying on history. Keep its matching key.
- [Preview notification rules](notifications.md#try-a-rule-without-contacting-anyone) before sending. If you need fixed RSS timing, [review the rehearsal and recovery steps](rss-scheduling.md) first.
