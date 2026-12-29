# Search Monitoring · Insightarr 0.3.0

Use [Prowlarr](#connect-prowlarr) to check which indexers answered queries. Use [Byparr](#connect-byparr) to check browser capacity and investigate HTTP 408 timeouts. You can connect either service alone, both, or several instances of each. Each connection has its own history and alerts. Both integrations use read-only requests and leave RSS schedules and upstream settings unchanged.

The screenshots use synthetic data from isolated release checks.

## Connect Prowlarr

1. In Prowlarr, find **API Key** under [**Settings → General → Security**](https://wiki.servarr.com/prowlarr/settings#security). Protect this key. It may grant more access than Insightarr uses.
2. In Insightarr, open **Settings → Services**. Under **Search Monitoring**, choose **Add Service** and select **Prowlarr**.
3. Give this instance a unique **Name** such as `Search North`. Enter its base **URL**, including any port and path prefix, for example `https://services.example/prowlarr`. Paste the key in **API Key**. Insightarr adds `/api/v1/` and sends the key in a request header.
4. Choose **Test**, then expand **Test capabilities**. Check access to the server version, configured indexers, temporary blocks and history. These checks use `system/status`, `indexer`, `indexerstatus` and `history`. Allow GET access to these routes from the Insightarr container.
5. Leave **Enable collection** selected and choose **Save**. Open **Monitoring → Search North** or select the name on its Overview card.

### Read indexer status and queries

**Indexers** shows the last observed state of each indexer. **Available** means enabled with no reported block. A query can still fail. **Blocked** includes the reported **Blocked until** time. Check the next collection after that deadline. **Disabled** reflects Prowlarr's setting. **Unknown** means Insightarr could not determine the state, for example because the block list was unavailable.

**Queries** groups history by indexer, source, search type and error category. Use **Period** to compare **Last 24 hours** with **Last 7 days**. The latest indexer state stays the same when you change the period.

- **Source**

  A unique name or host match can identify a configured Radarr, Sonarr or Whisparr instance. A client family alone can appear as **Sonarr · Unknown instance**. Shared hosts, proxies and missing data can prevent a match.

- **Search type**

  **RSS** comes from an RSS history event. **Manual** requires explicit manual or interactive evidence. A general query such as `tvsearch` can have several causes and stays **Unknown**.

- **Successful, Failed, Unknown**

  Each observed query counts once, even when two pages overlap. Identical record IDs from different Prowlarr instances count separately. Downloads and authentication events are excluded.

- **Avg. response**

  Mean reported response time in milliseconds for the row. Cached responses and missing timings are excluded.

- **Error category**

  Recognized status codes or categories can identify a timeout, authentication failure or rate limit. A failed query with no usable reason stays **Unknown**.

[Prowlarr's history collector](https://github.com/Prowlarr/Prowlarr/blob/develop/src/NzbDrone.Core/History/HistoryService.cs) can report the outcome without identifying an interactive search or a specific reason for failure. A Prowlarr error alone cannot establish that Byparr timed out.

Insightarr reads up to five pages of 100 recent records per poll. A large backlog, a failed page or upstream history cleanup can leave gaps. **Limited history** flags possible omissions. Check **Settings → Services → Capabilities** for access errors. A partial response can show available data alongside an older **Last successful collection**.

![Prowlarr query groups and unknown sources](screenshots/search030-prowlarr.png)

[Open full-size image](screenshots/search030-prowlarr.png)

## Connect Byparr

1. Check that the Byparr instance exposes compatible Prometheus text metrics on `/metrics` and that the Insightarr container can read them directly. Keep that endpoint on a trusted network. Insightarr needs no Prometheus or Grafana server.
2. In **Settings → Services → Search Monitoring**, choose **Add Service** and select **Byparr**. Enter a unique **Name** such as `Browsers East` and a base **URL** such as `https://services.example/byparr`. Insightarr appends `/metrics` automatically. This connection sends no API key.
3. Use **Test → Test capabilities** to check each reading. **Some metrics unavailable** means the collector can use other readings. If the entire check fails, verify the path, network access and exported metric names. A sign-in page cannot supply metrics.
4. Leave **Enable collection** selected and choose **Save**. Open **Monitoring → Browsers East**. Check **Capacity**, **Requests** and **Timeouts**.

### Read the metrics

| View | Readings and scope |
| --- | --- |
| Capacity | Active browsers, browser limit, current queue depth and queue limit. Average queue wait and request duration use each histogram's sum divided by its count since reset. A zero count leaves the average unavailable. |
| Memory protection | Current usage and limit in MiB. **Protection stops** counts stops since the counter reset. |
| Requests | Cumulative totals by reported status, including disconnects when exported. **Success rate** is the HTTP 200 share of reported requests. It requires usable 200 and 408 counters and a positive total. If the request duration count is present, it must agree with the status total. |
| Timeouts | **HTTP 408 · 15 min** always uses a rolling 15 minutes. **Period** changes the historical **Observed timeouts** and **Valid intervals** below it. An interval is the time between two comparable readings. |

For compatibility, check for `byparr_browsers_active`, `byparr_browsers_limit`, `byparr_queue_length`, `byparr_queue_limit`, `byparr_memory_current_bytes`, `byparr_memory_limit_bytes` and `byparr_memory_stops_total`. Timings come from the `_sum` and `_count` series of `byparr_queue_wait_seconds` and `byparr_request_duration_seconds`. Request counters use `byparr_requests_total` with a single `code` label. A missing version can coexist with usable measurements.

![Byparr capacity, queue and memory protection](screenshots/search030-byparr.png)

[Open full-size image](screenshots/search030-byparr.png)

### When a timeout warning opens and recovers

Insightarr checks the increase in `byparr_requests_total{code="408"}` separately for each instance. For example, three successive readings of **40 → 42 → 43** over two minutes establish three timeouts. The first reading sets the baseline. The second adds two. The third opens one **Byparr timeouts** warning. Two timeouts on each of two instances leave both below the threshold.

- **At least** gives the count supported by measurements. Only increases measured entirely within the last 15 minutes can open the warning. An increase spanning the start of that window has uncertain timing.
- A failed poll, missing 408 series, counter decrease, changed counter creation time or gap longer than 90 seconds breaks continuity. The next usable reading sets a new baseline. Verified increases within the window still count. A missing value appears as a dash or **Unavailable**. A measured zero appears as zero.
- Restarting Insightarr with the same database preserves the counter baseline and warning. If Byparr omits `byparr_requests_created{code="408"}`, a reset followed by a rise past the previous value between polls can go undetected.
- Recovery requires 15 minutes of continuous evidence and fewer than three timeouts even if every increase crossing the window boundary occurred inside it. An outage alone cannot clear the warning. After recovery, three new timeouts can open another warning.
- **Active alerts** opens this instance's alerts. **Dismiss** hides an occurrence while keeping its history. **Restore** shows it again. The optional **Overview → Since Last Visit** panel counts individual observed timeouts across instances. One row in **Review Activity** can represent several responses.

![Three observed timeouts during an incomplete window](screenshots/search030-timeouts.png)

[Open full-size image](screenshots/search030-timeouts.png)

[View the phone layout](screenshots/search030-mobile.png)

## Collection, privacy and removal

Insightarr normally checks each search service after 15 seconds and retries failed collections after 30 seconds. Actual intervals can be longer. The instance page hides stale current readings at 90 seconds. **Refresh** there rereads stored observations. **Test** preserves the draft and **Test All** checks saved, enabled connections. Neither test advances the timeout counter history or changes the RSS rehearsal.

Use a trusted base URL reachable from the container. Prefer HTTPS and keep credentials out of names and URLs. Insightarr encrypts the Prowlarr key. It stores connection details, selected indexer names and IDs, query metadata, the latest metrics and the timeout baseline. Query records and measured timeout intervals have 90-day retention. Search terms, media titles, raw error messages, upstream query URLs and full metrics responses stay out of storage. Protect [the database, backups and matching key](backup-restore.md).

1. To pause a connection, open its **Monitoring** page, choose **Settings**, clear **Enable collection** and **Save**. History remains available. Disabling closes active alerts administratively. Re-enabling Byparr starts a new baseline and keeps earlier timeouts in history.
2. To change the service type or URL, create a separate entry with **Add Service**. To replace a Prowlarr key at the same address, enter the new key, **Test** and **Save**.
3. To delete a connection and its associated history, choose **Remove** and confirm. Existing backups can still contain the old records. Removing either search integration leaves the other connections and RSS timers in place.
