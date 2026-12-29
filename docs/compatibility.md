# Compatibility and permissions

The application image builds the dashboard with Node 26 and runs Python 3.15 with SQLite. Use Docker Compose with support for health checks and named volumes. The 0.8.0 lab target is Linux amd64, one CPU and 512 MiB of container memory. Size storage for the database, working space, seven local snapshots and the log budget. Measure actual growth before setting a quota.

- [Sonarr](integrations/sonarr.md) · API v3

  Empty 4.0.20.3014 lab instance

- [Radarr](integrations/radarr.md) · API v3

  Empty 7.0.3.10918 lab instance

- [Whisparr](integrations/whisparr.md) · API v3

  Empty 3.6.5.1886 lab instance

- [qBittorrent](integrations/qbittorrent.md) · Web API

  API key support, 5.2.0 or later

- [Jellyfin](integrations/jellyfin.md) · Server API

  Dedicated key, sessions and scheduled tasks. Optional evidence is read-only.

- [Prowlarr](integrations/prowlarr.md) · API v1

  Indexer, status and history reads

- [Byparr](integrations/byparr.md) · Prometheus text

  Direct metrics endpoint, no browser automation

- [Home Assistant](home-assistant.md) · API v1

  Server API v1 since 0.8.2. Client 0.9.2 requires Home Assistant 2026.12.3 or later. Its additional alert and scheduler readings require server 0.9.3 or later and the corresponding permissions. See [installation and update guidance](home-assistant.md).

- [Homepage](homepage.md) · Custom API

  Tested with v2.11.0 in isolation

- [Prometheus](prometheus.md) · Text format

  Tested with 3.17.0 in isolation

A version listed as a lab example is not a guaranteed minimum. Check **Capabilities** for each instance and **System → Diagnostics** for an anonymized report. Older or incomplete sources can leave a measurement unknown. Use separate credentials per instance. Managed control requires permission to read and update RSS intervals and submit RSS Sync to the selected media managers.

Browser checks use Chromium and WebKit. A simulated device cannot establish physical Safari behavior. See [Home Assistant](home-assistant.md) for the independent client requirements.
