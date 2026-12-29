# Home Assistant

Insightarr exposes stored readings to Home Assistant. Choose one method per installation. The REST package is a working starting point for YAML users. The [custom integration](https://github.com/Warc0ck/insightarr-home-assistant) discovers devices automatically. The integration requires Home Assistant 2026.12.3 or later and was tested with 2026.12.3. [Install the integration](#install-the-integration) for discovery and searchable dashboard cards.

## Before installing or switching methods

- **New installation** · Choose the integration for discovery and searchable cards or the REST package for YAML. Continue to the key instructions below.
- **Moving from REST to the integration** · Back up your configuration, record entity references, remove the REST package and restart. Before the **first** integration setup, open **Settings → Devices & services → Entities**. Filter to **Not provided**, the REST integration and the exact IDs of the retired Insightarr sensors. Check each selection against your list and delete only those retired registry entries. These entries can persist even if the state list is empty. Keep unrelated REST entities. After this cleanup, follow the key and installation instructions below and verify IDs. If you already set up the integration and got suffixes such as `_2`, remove the retired YAML registrations and rename the new entity IDs individually or update dashboard and automation references. Reinstalling alone can retain the suffixes. Do not run both methods for the same installation.
- **Returning to REST** · Back up the current configuration. Remove the integration entry before restoring the previous YAML package. Verify entity references before enabling automations.

The checked-in REST package and the generator's default output require **Home Assistant Extended**. With **Home Assistant**, generate both files with `--basic`. Live and scheduling readings are absent from this smaller package.

## Create a dedicated key

1. Serve Insightarr at a trusted HTTPS address reachable from the Home Assistant server. Include any base path. Use the final URL without a redirect, browser login page or query string. Keep certificate verification enabled.
2. In **Settings → API Access → Add API Key**, name the client and choose **Home Assistant** for status, services and alerts. Choose **Home Assistant Extended** to also read worker health, RSS details and live transfer and playback counts. Neither grants names. Check **Configured service names** only if safe to show in Home Assistant. This switches the profile to **Custom**.
3. Choose specific instances or all current and future instances. A fixed grant never includes replacements automatically. Review the effective permissions and expiry, save and copy the key once. Do not copy upstream keys or browser cookies.
4. Choose the most restrictive grant appropriate for everyone who can view Home Assistant. Insightarr account permissions do not follow a shared key. Restrict access to Home Assistant, its history, logs and backups. To exclude readings from [Recorder](https://www.home-assistant.io/integrations/recorder/), merge `sensor.insightarr_*` into `recorder.exclude.entity_globs` before connecting. History charts then have no new data. Revocation cannot erase previously recorded history, traces or backups.

## Install the REST package

1. Start with the [complete package](home-assistant/insightarr.yaml) for two Sonarr instances (IDs 1 and 2), qBittorrent (3) and Jellyfin (4). Substitute your numeric IDs. Look up IDs in the [services API](api.md) with a protected client. Match by ID, never by list position. To generate matching files for another selection, copy [generate.py](home-assistant/generate.py) into a new empty directory on your workstation and run it there with Python 3. It needs no credentials or dependencies.

   ```sh
   python3 generate.py \
     1:Sonarr 2:Sonarr \
     3:qBittorrent 4:Jellyfin
   ```

   Add `--basic` for the basic profile. Supported types are Sonarr, Radarr, Whisparr, qBittorrent, Jellyfin, Prowlarr and Byparr. The script creates `insightarr.yaml` and `dashboard.yaml` without overwriting existing files.
2. Replace every example origin in `insightarr.yaml` with the HTTPS base URL. Copy the file to the Home Assistant configuration directory. Add the entire authorization value to the protected `secrets.yaml` there. Replace the placeholder privately. This file is plain text.

   ```yaml
   insightarr_authorization: >-
     Bearer REPLACE_WITH_KEY
   ```

3. Copy the optional [notification package](home-assistant/notifications.yaml) and change its example service ID and message. Merge [configuration.yaml](home-assistant/configuration.yaml) into the existing configuration. Keep a single `homeassistant` section. Omit the notifications include if unused. Check the configuration, restart Home Assistant and inspect the sensors under **Developer tools → States**. Each REST resource refreshes every 30 seconds. Add new devices explicitly with YAML.
4. In a separate empty dashboard, open the raw configuration editor and paste [dashboard.yaml](home-assistant/dashboard.yaml) or the generated version. JSON syntax is valid YAML. Save and review entity IDs. Do not overwrite an existing dashboard. Remove unused RSS sections and adjust for renamed entities. The built-in Sections layout and history graph need no custom cards.
5. The automation checks every 30 seconds. It posts a persistent notification for five minutes of failed API reads, stale measurements or a specific offline service, then replaces it after one minute of confirmed recovery. Separate restored toggles suppress duplicates. After restart the time threshold starts again. No external delivery is configured. To add a service, duplicate its repeat item and give it its own toggle and message.

## Install the integration

To install manually, copy only `custom_components/insightarr` into the Home Assistant configuration directory’s `custom_components` folder, then restart. To use the public integration repository instead, go to **Settings → Marketplace → Add from link**, connect GitHub if prompted and enter `Warc0ck/insightarr-home-assistant`. Install the integration and follow any restart prompt. Choose one installation method. Adding a repository by link works without a catalog listing.

1. Choose **Settings → Devices & services → Add integration → Insightarr**. Enter the HTTPS URL and key without the `Bearer` prefix. Each Insightarr installation has its own persistent ID. Changing its URL or key keeps devices and sensors when the installation matches.
2. Check the discovered devices. The integration polls Insightarr, never scans your network and never calls the underlying applications. More services appear when authorized. Unavailable entities can remain in the registry to retain automations.
3. Use the same dashboard and optional notification package without the REST include.
4. Rotate credentials by creating a replacement, updating the YAML secret and restarting or using **Reconfigure** on the integration. Verify the readings before revoking the old key in Insightarr. An expired or revoked key requires reauthentication. To remove the integration, delete its entry, remove its package or uninstall it in Marketplace, remove unused cards and automations, and revoke its key. Before updating, back up the client configuration and record the installed version. To revert, restore the matching package and configuration backup. A backup can refer to a revoked key. Create a replacement with the same scope and complete reauthentication for the restored entry, or update the YAML secret and restart. Verify fresh readings and entity IDs before resuming automations.

## Update the integration

The server and Home Assistant client have independent versions. Server **0.9.3** adds [current scheduler and rolling 24-hour readings](api.md#alert-and-scheduler-readings-in-093) for extended clients. The existing **RSS health** sensor still includes historical exceptions. A successful last run and a Degraded day can coexist. The shared open count still includes alerts after a personal dismissal. **Unacknowledged** counts those awaiting a shared acknowledgement. Updating the server alone does not install new cards.

Client **0.9.2** adds ten optional sensors. **Alerts** highlights items awaiting shared acknowledgement. **System** can show current RSS scheduling separately from the last 24 hours. Keep the existing combined sensor for automations that depend on it. If a reading is missing, check the server version, grants and available history before treating it as zero.

Client **0.8.3** added sensor icons. Client **0.9.0** added eight searchable cards and works with server **0.8.2**. Client **0.9.1** adds device and permission guidance and distinguishes missing history from zero. Check the device before saving even if Home Assistant enables **Save**. An observed time can refer to the oldest contributing check. The optional notification example times an existing entity in a bad state. It cannot time a sensor that was never created or was removed. Verify entity IDs and grants after a change.

A Marketplace installation from the main branch can show a short commit ID. Check the installed integration information for the manifest version.

1. Back up the configuration and record the installed version and entity IDs. Open **Settings → Marketplace → Installed → Insightarr**. Check **Update available**, choose **Update**, restart Home Assistant and reload the dashboard. Keep the existing entry and key.
2. Check the discovered devices, entity IDs and latest reading times. Seeing an update in Marketplace confirms discovery. Check the installed version separately to confirm the upgrade.

### The Marketplace icon is missing

The logo can appear later in **Installed** and on the Marketplace details page. Both views eventually showed it in a verified installation without a separate fix. The cause is unknown. Recheck those views later. The installed integration provides a local image independently. Each sensor also has its own icon that can change with its state. Clear a manual entity icon override to use the sensor default. Check state text and freshness to assess connectivity.

## Add a dashboard card

1. Open an editable dashboard and select **Edit dashboard → Add card → By card**. Type `Insightarr` in **Search cards**.
2. Choose **Insightarr Overview**, **Alerts**, **System**, **Service**, **RSS schedule**, **Transfers**, **Transfer history** or **Playback**. The last four need extended readings. Transfer history also needs Recorder history.
3. Check **Insightarr device**, select the server or the exact service instance, review the preview and choose **Save**, then **Done**. The integration loads the cards locally. It leaves existing dashboards unchanged until you save. See the [client card guide](https://github.com/Warc0ck/insightarr-home-assistant#dashboard-cards) for the individual readings.

### Safari shows only Manual

On an iPad in landscape, card search initially returned only **Manual** after the update. Closing that Safari tab, opening a new tab and repeating the search restored the results and previews. Save other edits before closing the tab. If cards are still missing, verify client version 0.9.0 or later, the configured entry and the Home Assistant restart. This observation does not establish a cause or a connection to the Marketplace icon delay.

## Interpret the readings

- **Online, Enabled, Queue, Incomplete queue, Active alerts, Open incidents, Data, Last observation, RSS**

  Permission · status

  Meaning · Online includes partially reachable services. The queue is the known total. A true incomplete flag means some counts are missing. Observation time is the oldest available check.

- **Connection, Health, Queue per manager**

  Permission · services

  Meaning · Connection uses a 90-second freshness window. Manager health uses the source check with a five-minute cache plus a 90-second grace period.

- **Unacknowledged, latest open type and acknowledgement**

  Permission · alerts

  Meaning · Acknowledgement is shared. Personal dismissals never change the external count. An empty alert list has no latest type.

- **Workers healthy**

  Permission · health

  Meaning · Collector and scheduler heartbeat, independent of upstream service health.

- **Download, Upload, Playing**

  Permission · live + services

  Meaning · Bytes per second and active unpaused playback sessions. Shared totals are withheld when a media manager is outside the grant.

- **Mode, Timer, Next start, Simulation, Last result, Duration, Fallback due**

  Permission · scheduling

  Meaning · Per scheduled instance. Timestamps use local display time. Duration is in seconds. A simulation, native deadline or accepted command does not prove completion.

- **Configured name**

  Permission · service_names + services

  Meaning · Optional in the custom integration. Keep neutral labels in shared spaces.

**Troubleshooting.** A measured zero is valid. An unavailable endpoint, expired key or inaccessible instance must never read as zero. A missing field value is unknown. A stale connection signals old observations. A failed check can still be recent. Compare the same service selection, check timestamps and review [HTTP status codes](api.md). For certificate failures, correct the trust chain and hostname. Recheck access after restoring any backup. See the [REST](https://www.home-assistant.io/integrations/rest/) and [Marketplace](https://www.home-assistant.io/integrations/marketplace/) guides.
