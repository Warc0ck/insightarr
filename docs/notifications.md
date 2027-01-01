# Notifications

**0.7.0** · [Destination setup and message formats](notification-routing.md) · [Anomaly alerts](#anomaly-alerts) · [Manage an occurrence](#manage-an-occurrence) · [Upgrade and rollback](#upgrade-and-rollback)

In **0.7.0**, follow [Scheduled Reports](scheduled-reports.md) for per-destination schedules, historical previews, reporting reads and upgrade behavior. The **Scheduled Reports** section is also available on **Statistics → Reports**. Editing from either location updates the same schedule. The **Daily report** references below describe the 08:00 shortcut. A report-only destination may leave all three shortcut subscriptions clear. **Anomaly alerts** also governs scheduled report counts. Turning it off withdraws pending reports queued while it was enabled. Report delivery waits for quiet hours. **Send test report** uses the actual previewed summary, while **Send Test** on a destination uses sample data.

Starting in 0.5.0, use **Help** for offline instructions. **Add annotation** can mark the first occurrence of a maintenance window. Daily reports may include [scoped annotation counts and times](history-analytics.md#annotations). The title and note remain private. Existing subscriptions are preserved.

Use **Settings → Notifications** to decide who receives alerts, recoveries and daily reports. A destination is one configured recipient or endpoint. Multiple destinations can use the same provider. Each has its own subscriptions, message format, optional links and delivery queue.

Use **Alerts** to follow a problem from the first observation until it clears. That period is one *occurrence*. A return of the same problem after recovery starts a new occurrence.

## Try a rule without contacting anyone

1. Open **Add Destination** or **Edit**. Leave the address and credential fields untouched to explore routing. Keep **Enabled** selected.
2. Select **Alerts** and **Recoveries**. Set **Service scope** to **Selected services** and choose one instance. For example, choose the first of two Sonarr connections.
3. Set **Minimum severity** to **Error**. Open **Preview rules**, select **Alert** and try the chosen service at **Warning**, then **Error**. The second sample meets the threshold. Switch to the other instance and check why the service falls outside the rule.
4. Select **Quiet hours** and try **22:00** to **07:00**. Change **Preview time** from 21:59 to 22:00 and then to 07:00 the following day. The start belongs to the quiet period. The end is the first allowed minute. Check the displayed time zone. Leave the preview time blank to use the current clock.
5. Compare the **Draft** result with the saved destinations. **Matches** means the sample meets the subscription and filters. **Deferred until** shows an applicable pause. **Does not match** explains which condition failed. Check the reasons for any five-minute recovery group. The preview evaluates the rules for the chosen time. It cannot predict provider delivery or whether a problem will still be open.
6. Closing the preview leaves the form intact. **Save** applies a changed form. **Cancel** discards the draft and **Close** exits an unchanged form. If another session changes the destination, reopen it to review the latest saved settings.

The **Preview** sample shows the wording for each message format. **Preview rules** also works on the destination list and under **Alerts → Manage** for an actual incident. Both previews leave settings and queues untouched.

**Send Test contacts the specified recipient.** It sends the selected sample after confirmation, bypassing routing rules even when the destination is disabled. It can disclose the optional Insightarr link. Use a separate test receiver for experiments. A successful test leaves the draft open and unsaved.

## Choose events and services

A service selection follows the saved instance through a rename. A replacement with the same name is a different connection. Clear removed instances and select their replacements explicitly. **Selected services** needs at least one current instance. **All services** includes future connections.

| Subscription | What qualifies |
| --- | --- |
| **Alerts** | **Notice** includes all levels. **Warning** includes Warning and Error. **Error** includes errors only. A warning that escalates can reach a newly eligible destination. A destination already alerted for that occurrence receives no duplicate on escalation. |
| **Recoveries** | The highest severity observed during the occurrence determines eligibility, even if the current level fell before the issue cleared. A recovery-only subscription works independently. A Byparr recovery for selected services omits the system-wide indexer count. |
| **Daily report** | The last 24 hours for the chosen services at every severity. The application queues one report during the 08:00 hour in its configured time zone. If the application misses that entire hour, it skips the report. Quiet hours delay delivery of the original report. |

A queued message normally keeps its subscription and format. [Turning off anomaly delivery](#anomaly-alerts) cancels affected pending messages. The worker checks current pauses again before sending. Wait for pending messages to clear before changing recipients, Gotify application keys or service scope. A deferred alert displays the latest observed level on its first attempt, even if a higher level originally qualified it.

**Group recovery messages** is off by default. The first eligible recovery starts a five-minute wait when grouping is enabled. For example, two selected instances recovering at 14:01 and 14:04 can share one summary from 14:06. Other destinations can receive the recoveries separately.

The summary keeps the destination's chosen format. Across multiple services, it omits individual service links and can include the optional Insightarr link. A long summary gives a count for the remaining items. Open **Alerts** for individual incidents. **Recent deliveries** keeps an entry for each recovery in the group.

## Anomaly alerts

**Anomaly alerts** starts off on each new destination and on upgrade from 0.5.0. With it off, this destination excludes performance anomalies from individual alerts, grouped and individual recoveries, and daily report counts. Fixed warnings and local incident history remain available.

1. In **Settings → Notifications**, choose **Edit** on the intended destination. Select **Anomaly alerts** under **Routing rules**. Keep the desired event subscriptions selected. **Alerts**, **Recoveries** and **Daily report at 08:00** work independently.
2. Check **Service scope** and **Minimum severity**. Anomalies have severity **Warning**. A threshold of **Notice** or **Warning** allows individual messages. **Error** blocks both anomaly alerts and recoveries. A subscribed daily report includes anomalies at any severity when the option is on.
3. Open **Preview rules**, choose **Alert** or **Recovery**, select a service and check **Preview anomaly**. Compare the draft with the saved destinations. Choose **Daily** to check whether the report includes anomalies. Previews send nothing.
4. Choose **Save** and verify **Anomaly alerts · On** on the destination. Repeat only for other recipients who should receive these events. Use **Statistics → Configuration History** to review previous and current settings by destination number.

**Turning off Anomaly alerts and saving cancels pending anomaly alerts and recoveries plus every pending daily report queued while the option was on.** This includes a report delayed by quiet hours, even if no anomaly was counted. A delivery already in progress may still arrive. **Cancel** discards the draft without changing the queue.

In **Alerts**, choose **Compare performance** for the [last measured deviation and related activity](anomaly-detection.md#investigate-a-warning). Anomaly warnings and fixed thresholds can coexist. When a Byparr success drop and a fixed timeout warning share a measured HTTP 408 increase, [delivery avoids counting the same problem twice](anomaly-detection.md#delivery-history-and-privacy).

## Manage an occurrence

Open **Alerts** and find the service and check. **Investigate** opens the [evidence](incident-analysis.md) without changing the alert. **Dismiss** hides this occurrence from your personal attention list, badge and matching queue warnings. Overview still flags dismissed alerts awaiting shared acknowledgement. The row stays in **Alerts**. **Restore** removes your dismissal. Shared acknowledgement can still keep the row out of **Needs Attention**. Both leave delivery unchanged.

Choose **Manage** to open the controls below the row.

- **Acknowledge**

  Mark an open occurrence as work in progress. This clears attention for everyone with access to the occurrence. Source health readings, history and notifications continue. **Undo acknowledgement** removes the mark.

- **Add note**

  Enter up to 1,000 characters and choose **Save**. You can also add notes to a closed occurrence. Signed-in administrators can read them under **Private notes**.

- **Snooze**

  Pause this open occurrence across all destinations. Choose **15 minutes**, **1 hour**, **4 hours**, **Until the next 08:00** or **Custom end time**, then **Save**. The duration starts on save. Check **Snoozed until** for the exact local expiry. **Resume notifications** ends this snooze early.

- **Create maintenance window**

  Pause alerts and recoveries for every issue on one or more services. The window can outlast the occurrence that led you to create it.

Notes stay with the occurrence, encrypted using the application key, including in protected database backups. They never appear in notifications. Keep credentials, paths and media titles out of the text. Removing an incident through retention or service removal also removes its notes from the live database. Older snapshots can still contain them.

If the incident changes while you edit, review its current state and reopen the form. A later occurrence starts with its own status, notes and notification rules evaluated afresh. An active maintenance window can still cover it.

## Schedule maintenance

1. From **Alerts → Manage → Create maintenance window**, review **Selected services**. The incident's own instance starts selected. Check each additional instance that will be affected.
2. Choose **Once** and enter a local start and end date and time, or choose **Weekly** and select **Start days** and two different times. A weekly window starting Thursday at 23:45 and ending at 00:15 continues into Friday. Friday need not be selected.
3. Choose **Save**. Review the current end or next interval in **Maintenance windows** under **Settings → Notifications**. The incident panel lists windows affecting that service. **Remove window** ends the window for every service listed and cancels future repetitions. Delivery can resume immediately.

Times use the application time zone shown on the form. The start is included and the end is excluded. For one-time windows, custom snoozes and preview times, choose an unambiguous local minute. A clock change can skip or repeat a time. Recurring periods cover both copies of a repeated hour and move a skipped boundary to the next valid minute.

**Maintenance affects notifications only.** Collection, incident history, gaps, RSS plans, native timers and Dry Run decisions continue. A failed rehearsal check during maintenance still counts. Use [RSS scheduling](rss-scheduling.md) to manage scheduled starts separately.

### When a pause ends

Quiet hours cover one destination, snooze covers one occurrence and maintenance covers selected services. The daily report waits only for quiet hours. With overlapping pauses, delivery waits until every applicable pause has ended. A pause cannot recall a message already in flight.

- If an alert was held and the problem remains open, the destination can receive one current alert. Snoozing an already announced occurrence can produce one reminder if the issue persists.
- If an announced issue clears during the pause, a subscribed destination can receive its recovery when delivery resumes.
- An issue that starts and ends entirely during a pause stays in history. There is no burst of obsolete alerts and recoveries.

## Read an unstable connection

The first interruption opens **Service unavailable** immediately and clears on a successful check. If a second interruption starts less than 15 minutes after the first began on the same instance, Insightarr opens **Unstable connection**. The original closed incident stays visible. Further interruptions update the group until a full ten minutes of successful observations confirm recovery. A new interruption restarts that clock. Other instances have independent clocks.

Open **Manage** to compare **Interruptions**, **Total downtime**, **Current state** and **Observation window**. The group includes the first interruption. **Connection history** shows individual disconnections and reconnections, up to the latest 100 retained interruptions. The group duration includes time spent stabilizing. Total downtime counts observed interruptions only. A gap of 90 seconds or more between checks breaks the stability period and is excluded from measured downtime. Polls can miss short interruptions.

The group can persist across a restart. **Stale** means there is no fresh check. **Stabilizing** shows the earliest possible recovery if successful checks continue. **Disconnected** records an observed collection failure, which can include a failed required endpoint. It does not by itself establish the cause.

## Check delivery and recovery

Open **Settings → Notifications → Recent deliveries** for the latest 30 entries. **Held until**, **Grouping until** and **Retry due** give the local time to check again. **Paused** indicates a disabled destination. A pending failed alert retry becomes **Superseded** when its incident closes. Five failed attempts mark a delivery **Failed**. Each destination retries independently. A pause affecting one service leaves other services eligible on that destination.

**Accepted** means the endpoint accepted the request. The provider controls final delivery. A lost acknowledgement can still cause a duplicate. If a recipient needs changing, let queued deliveries finish first or create a separate destination. **Remove** also deletes unsent messages for that destination.

If a destination displays **Blocked**, its stored rules could not be read. Delivery for that destination stops. Other destinations and collection continue. Check the database and matching key using the [administration guide](maintenance.md#recovery-and-maintenance). Verify a protected backup before any restoration.

## Upgrade and rollback

### From 0.5.0 to 0.5.1

Check each destination’s existing settings and pending messages before the change. After upgrade, verify **Anomaly alerts · Off** and use **Preview rules** to check alerts, recoveries and reports before opting in. Preserve a new protected database snapshot, key, Compose and environment before any rollback.

Before reverting the application image, clear pending deliveries through normal delivery or review the effect of turning off **Anomaly alerts** above. The older worker can still deliver previously queued messages. Version 0.5.0 cannot display or manage anomaly subscriptions and excludes anomalies from newly generated daily reports. Avoid editing destinations during a downgrade. A destination saved by the older application loses its anomaly subscription. Recheck all destinations on return to 0.5.1.

### Earlier upgrade from 0.3.3-r2 to 0.4.0

1. Before leaving **0.3.3-r2**, record its platform image digest, subscription settings, delivery counts and scheduler state. Choose an idle interval between RSS starts. Resolve pending deliveries, including disabled destinations. Preserve a consistent SQLite snapshot, its matching encryption key, Compose and the environment in protected storage. Check integrity, foreign keys and decryption on isolated copies with outbound access blocked.
2. Replace only Insightarr, keeping one active scheduler and the existing volume and key. Sign in again. Check health, browser resources, fresh collections, history, RSS plans and actual source timers. Compare each destination's subscriptions, format, links and last report state. Existing routes start with **All services**, **Notice**, no quiet hours and separate recoveries. Use **Preview rules** to check the result without sending.
3. If rollback is necessary, keep the current volume and matching key intact and preserve a fresh snapshot first. Stop the new instance in an idle interval. **0.3.3-r2 cannot enforce the new pauses, routing rules or groups.** Keep notification delivery isolated. A guard on a migrated database can block new restricted messages from an older writer, but queued messages and other channels still need review.
4. For a full return to the previous state, use the protected **0.3.3-r2** image digest, Compose and environment with the [pre-upgrade snapshot and its matching key](backup-restore.md) on a separate volume. Verify the pair offline before starting with service access. Never attach both schedulers to the same services. Restoring a snapshot rewinds passwords, observations, delivery state and configuration. Preserve newer history and encrypted notes separately.
5. Compare actual source timers, the last accepted commands, reports and deliveries with the restored state before reconnecting. Avoid replaying an uncertain command or resending an accepted message. Keep affected destinations disabled until the older subscriptions are safe for their recipients. Recheck health, access, history, collections, timers and the next natural scheduled runs.
