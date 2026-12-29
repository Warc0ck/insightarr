# Insightarr

Follow a download from search to playback, check what happened during an outage and see which tasks ran together. Insightarr collects observations in one self-hosted Docker container with SQLite. Collection continues when the browser is closed.

[Get your first reading](docs/getting-started.md) · [Browse the guides](docs/index.md) · [Try a separate demo](docs/demo-mode.md) · [Changelog](CHANGELOG.md)

![Insightarr Overview with seven simulated services, transfer speeds and an RSS overlap warning](docs/screenshots/overview083.png)

Connect [Sonarr](docs/integrations/sonarr.md), [Radarr](docs/integrations/radarr.md), [Whisparr](docs/integrations/whisparr.md), [qBittorrent](docs/integrations/qbittorrent.md), [Jellyfin](docs/integrations/jellyfin.md), [Prowlarr](docs/integrations/prowlarr.md) and [Byparr](docs/integrations/byparr.md) independently. Multiple instances are supported. No media mounts or Docker socket are required.

## Quick start

1. On a Docker host with Compose, use a fresh checkout and a dedicated project volume. From the repository root, set your time zone and start Insightarr. Replace `Etc/UTC` with your IANA time zone.

   ```sh
   export TZ=Etc/UTC
   docker compose up \
     -d --build --wait
   docker compose ps
   ```

2. Open [Insightarr on the host](http://127.0.0.1:18374). The default binding is loopback only. Follow [administrator setup](docs/installation.md) to retrieve the one-time setup code privately or use the interactive terminal. Choose **Monitoring only** to start.
3. Open **Settings → Services → Add Service**. Enter an address the container can reach, choose **Test**, then **Save**. Check **Last successful collection** under **Monitoring**. [Troubleshoot a connection](docs/troubleshooting.md).

## Next steps

Open the [Wiki](https://github.com/Warc0ck/insightarr/wiki) for task guides or use the [same guides in this checkout](docs/index.md).

- [Arrange Overview](docs/dashboard-navigation.md) · [Follow activity](docs/activity.md) · [Compare statistics](docs/statistics.md) · [Investigate alerts](docs/incident-analysis.md)
- [Set up notifications](docs/notifications.md) · [Connect Home Assistant](docs/home-assistant.md) · [Use the API](docs/api.md)
- [Manage access](docs/users.md) · [Protect your data](docs/security.md) · [Back up and restore](docs/backup-restore.md) · [Upgrade or roll back](docs/maintenance.md)
- [RSS scheduling](docs/rss-scheduling.md) is optional. Before [uninstalling](docs/uninstallation.md), restore and verify all managed timers. Stopping the container leaves the last intervals in place.

These guides cover the **1.0.0** server. [Compatibility](docs/compatibility.md) · [Contributing](CONTRIBUTING.md) · [Report a security issue](SECURITY.md) · [MIT License](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
