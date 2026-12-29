# Notification routing

Read the [upgrade and rollback precautions](notifications.md#upgrade-and-rollback) before changing versions. Existing destinations keep their subscriptions, message formats, link preferences and credentials. By default, rules include all services and severity levels, with quiet hours and recovery grouping off.

1. Open **Settings → Notifications → Add Destination**. Choose Telegram, SMTP (implicit TLS on port 465), Discord, ntfy, Gotify or Webhook. Assign a unique name. Multiple destinations of the same type can coexist.
2. Choose **Message format** for each destination. Compare **Alert**, **Recovery** and **Daily** in the sample preview without sending anything.
3. Optionally select **Include service links**. This discloses configured service addresses to that recipient and channel provider. Enter the optional **Insightarr URL** to add a link to Alerts. Use a reachable HTTP(S) base URL without credentials, query parameters, tokens or fragments. Telegram uses inline buttons, other transports append text links. If Telegram explicitly rejects a button, delivery falls back to text without buttons. The links do not grant access or bypass sign-in.
4. Choose **Alerts**, **Recoveries** and **Daily report** independently. For example, select the first two for Telegram and only the report for SMTP. **Service scope** applies to all three. **Minimum severity** applies to alerts and recoveries. Shortcut daily reports are queued once per subscribed destination during the 08:00 hour in `TZ`, default `Europe/Helsinki`. A missed hour is skipped.
5. Optionally set **Quiet hours** or turn on **Group recovery messages** for a five-minute summary. [Preview rules](notifications.md#try-a-rule-without-contacting-anyone) compares the draft with saved destinations without contacting recipients. A daily report due during quiet hours waits until they end.
6. **Send Test** requests confirmation and sends the selected sample to the real destination, even if disabled. It bypasses routing rules. A test can include the optional Insightarr link. Testing preserves the form. Click **Save** to commit. Use **Edit** to test a saved destination or update it. Leave a saved credential or hidden endpoint blank to keep it. Changing an SMTP host or login or a token-protected endpoint requires re-entering the credential.
7. **Disable** pauses pending delivery and stops new messages for that destination. **Enable** resumes it. Delivery settings apply to future events. Changing recipients or service scope can cancel pending reports. Changing the recipient, login, endpoint or Gotify token cancels pending personal messages and clears personal subscriptions. Users must [select them again](users.md). Resolve other pending messages first, or create a separate destination. **Remove** deletes that destination and its unsent messages after confirmation. Other destinations are unaffected.

- **Compact**

  Alert and recovery · One line with service, status, issue, potential impact and suggested check. A recovery includes duration.

  Daily report · Online count, observed RSS runs, new alerts and gaps in one line

- **Standard (default)**

  Alert and recovery · Plain-language explanation and local timestamps. Alerts include potential impact and suggested action. Recoveries show previous severity and observed duration.

  Daily report · A timestamp and a line per metric

- **Detailed**

  Alert and recovery · Standard plus check identity, incident ID, last observation and number of occurrences of this check on this service over 24 hours

  Daily report · Adds resolved and still open counts and the period start

Each saved destination has independent formatting and privacy settings, even if two use the same provider. New destinations start with Standard and links off. Changing the format affects future messages. Turning links off suppresses them on pending deliveries as well. Older pending messages without a format appear as Legacy.

Durations use the first observed warning and its observed clearance. A service may have recovered between polls. The 24-hour count measures new occurrences, not repeated samples of one open warning. Explanations use a curated list, so raw provider messages, indexer names and media titles stay out of alerts.

An occurrence becomes eligible once per destination when it meets the threshold. Recovery uses the highest severity seen during the occurrence. A [snooze](notifications.md#manage-an-occurrence) can produce one reminder if the issue persists. Later observations update the [investigation](incident-analysis.md#read-the-evidence). Byparr recoveries include a separate count of open indexer warnings only for destinations covering all services.

Check [Recent deliveries](notifications.md#check-delivery-and-recovery) for holds, grouping, retries and acceptance times. A slow destination can delay its own later messages. Other destinations, collection and RSS checks continue independently. External providers control final arrival order. A lost acknowledgement can cause a duplicate.

Before upgrading from 0.2.5, inspect and drain pending messages, including paused channels. Legacy entries lack incident identifiers. A previously delivered recovery cannot be matched reliably to a legacy retry. Before downgrading, finish Recovery and confirm all native intervals. Superseded retries remain ineligible for delivery in 0.2.5.

Destination names appear in the UI, so keep names free of sensitive information. The original 0.1.4 channel retains its credentials, daily preference, last report date and pending deliveries when upgraded.

## Scheduled reports

1. Open **Statistics → Reports**, choose a template and select **Generate report**. Check both periods, service coverage and excluded time.
2. Use **Create schedule** or **Settings → Notifications → Add Report**. Choose a saved destination, allowed services, sections and delivery time. A destination can receive only scheduled reports.
3. Choose **Preview schedule** and **Preview report** before **Save**. The saved row opens in **Scheduled Reports** on the same page. Choose **Edit** to adjust it. **Send test report** shares real summary data after confirmation. Review **Report deliveries** for delayed or uncertain requests. See [periods, privacy and recovery](scheduled-reports.md).
