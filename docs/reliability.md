# Investigating reliability

A fresh **Partial collection** warning means only part of a source responded successfully. Check the affected capability before interpreting counts. If the running time zone differs from the saved plan, the scheduler is blocked. Calculated starts can be absent while the last observed native deadline is still available.

1. Open **System → Status**. Check heartbeat ages, mode, database and disk space, maintenance, backups and delivery counts. **Never checked** means no integrity check has been recorded. The local administrator **verify** command checks the database, references and saved credentials. A backup performs its own snapshot checks. The container health endpoint remains a lightweight heartbeat check.
2. Choose **View events** on a warning. In **System → Events**, expand the row for its stable reference, due time, decision, blocking instance or related incident when available. Choose **Show related events** to broaden a specific reference. Filter by period, severity, component and instance, or reverse the sort. Events are retained for up to 90 days. Service media history remains in **Activity → History**.
3. Under **Scheduler Health**, select an hour, day or week. Each row represents one instance and one schedule revision. Adherence divides confirmed Managed completions by due starts outside blackouts. A dash means no starts were due. Skipped and failed starts count as missed. An independent native success cannot cancel a missed start. Treat incomplete periods cautiously.
4. Expand **Execution evidence**. **Submitted** is the original decision. **Accepted**, **Running**, **Completed** and **Failed** describe the command identified by the acknowledgement. **Unconfirmed** includes a lost acknowledgement or evidence that has gone stale for over five minutes. A nearby run alone cannot confirm attribution. Insightarr never resends a command to resolve uncertainty. **Skipped** and **Blackout** remain separate. Dispatch delay is measured from the due time, start delay from dispatch, and duration from start to finish.
5. Inspect **Scheduler signals**. An observed scheduled trigger, a matching task and a verified backup interval support **Native fallback detected**. Other observations may be manual, possible fallback or unknown. A start over 15 seconds late or more than one second early indicates drift. The two detail lists each display up to 200 recent entries.
6. Expand **Collection coverage** here or in **Statistics**. One successful poll covers a full minute in the selected window. The report excludes partial boundary minutes. A zero is meaningful only for a supported metric with sufficient evidence. Check missing samples, stale inputs, active and recovered gaps, incomplete API pages and display limits. Minute records last 31 days. Polls can miss brief activity.

**After upgrading from 0.2.5**, older **Submitted** decisions lack command IDs. They appear as **Unconfirmed** and can lower adherence until they leave the selected window. This alone does not establish a failed run. Check the due time against the upgrade time and inspect the new commands individually. Do not replay old commands. Coverage also starts at upgrade, so longer periods initially show missing minutes.

## Health diagnostics

Open **Alerts** for severity, reason, first and last observation, elapsed time and dismissal or closure times. New health incidents are tracked by service and check source. Multiple reports from the same check share an occurrence and display the highest current severity. A severity change or a new message alone does not reset a dismissal. A successful health response without the check ends its occurrence. A failed request leaves the previous observation intact. On **Overview**, **Refresh** requests fresh data including health, normally checked every five minutes. **Refresh** on an instance page rereads stored observations only.

Insightarr uses curated explanations for known checks. Unrecognized checks display a stable abbreviated identifier and a link to the service. Raw health messages and wiki URLs are excluded from storage and notifications. When an older active group splits, the original record stays in history as **Split**. Existing group dismissals carry over to the checks in that first response. Their individual first observation starts at the split, so an inherited dismissal can predate it. A dash indicates missing historical detail.

![System status, health checks and scheduling evidence for simulated services](screenshots/status.png)

[Open full-size image](screenshots/status.png)

For more detail, open [Log Files](log-files.md) or [preview a diagnostic export](diagnostics.md). See [troubleshooting](troubleshooting.md) for failed checks.
