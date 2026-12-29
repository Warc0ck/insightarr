# Demo Mode

Explore seven simulated services and 30 days of history without connecting an external service. **Demo Mode** stays visible above the dashboard. Everyone signed into this installation shares the same simulation. Changes to a scenario are visible across sessions.

## Start a demo

1. Use a new Compose project and a fresh data volume. Keep the demo separate from any normal Insightarr installation. Never mount a live database, key, service configuration or evidence directory.
2. Follow [first administrator setup](installation.md#first-administrator) and choose **Demo Mode** under **Operating mode**. Use a unique administrator password.
3. On **Overview**, select **Demo controls**. The report at the top uses the previous 24 hours of example data. For other periods, comparisons and coverage, go to **Statistics → Reports**.

To reserve a fresh installation for the demo, use the following command on the Docker host from the repository root. Choose an unused Compose project name and loopback port. The repository Compose file creates a separate project volume.

```sh
INSIGHTARR_DEMO=true \
INSIGHTARR_PORT=18375 \
docker compose \
  -p insightarr-demo up \
  -d --build --wait
```

Open [the local demo](http://127.0.0.1:18375). Complete administrator setup. With this startup option only **Demo Mode** is available. The mode stays with its volume after a restart. Starting a normal installation's database with this option is refused.

## Try a scenario

Open **Demo controls**, choose a scenario and close the dialog to inspect the result. Live data updates about every ten seconds. **Refresh** a historical view to rerun its query. Leave any locked time range to see new activity.

- **Service offline**

  Whisparr goes offline for two minutes. Open **Alerts** or **System → Events**.

- **Download stalled**

  A Sonarr download stops progressing for two minutes. Compare the warning in **Activity → Queue** with the client speed.

- **Byparr timeout**

  Three simulated HTTP 408 responses appear on **Monitoring → Byparr**. Earlier timeouts stay in their 15-minute window.

- **RSS scheduling conflict**

  Two simulated RSS runs overlap. Check **Statistics → Overlaps** and compare the next estimated starts.

- **Jellyfin scan**

  Inspect the live library scan under **Activity → Tasks**. It finishes in about 30 seconds.

- **Trickplay generation**

  Watch the running task, then check **Monitoring → Jellyfin → Trickplay** for completed work after about 80 seconds.

- **Service recovered**

  Restore the connection, resume the download and end the timing conflict. The incident history remains available. Repeated outages can keep an instability warning open until the connection stabilizes.

Downloads advance, new tasks finish and Whisparr periodically disconnects and reconnects. **System → Events** includes hypothetical RSS decisions. RSS control stays **Off**. The demo runs a local simulator instead of live service polling, RSS commands, notification delivery and external report schedules. Service credentials, external API access, real titles and notification destinations are unavailable.

![Demo controls with a Service recovered scenario and a separate Reset demo data button](screenshots/demo091.png)

[Open full-size image](screenshots/demo091.png)

## Reset or leave the demo

1. Choose **Demo controls → Reset demo data → Confirm reset** to replace the simulated services, observations and related incident notes with a new sample. The administrator account stays in place. Local preferences and the system journal can persist. If another session changed the scenario, reopen the dialog before confirming.
2. To stop the example project, run the command below on the Docker host from the same repository root. It preserves the demo volume.

   ```sh
   docker compose \
     -p insightarr-demo down
   ```

3. For real monitoring, install with a separate fresh volume and leave `INSIGHTARR_DEMO` unset. A demo cannot switch to a live mode or import live credentials. Keep this authenticated instance private even when its observations are simulated.
