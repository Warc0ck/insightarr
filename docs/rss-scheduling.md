# Fixed RSS scheduling

**Monitoring and scheduling** is required to save or activate a plan. **Monitoring only** retains the advisor, replay and history. See [operating modes](operating-modes.md).

1. Open **Settings → Scheduling → Schedule**. Select each enabled Radarr, Sonarr or Whisparr instance to include. Enter comma-separated start minutes within each hour. Allow at least 5 minutes between services and 10 minutes for the same service, including across the hour.
2. Under **Daily blackouts**, choose **Add blackout**. Pick a **Start time** and **Duration**. For a precise length, choose **Custom…** and select hours and minutes. Check **Resumes at** before saving. For example, 01:55 plus 20 minutes skips 01:55 and permits 02:15. A period past midnight is marked **next day**. Add more rows as needed or remove them with ×. No catch-up is attempted. Blackouts only suppress new Insightarr starts. They do not cancel active work, native timers or manual requests.
3. Select **Enable Dry Run**. Check **Unsaved schedule** before choosing **Save Schedule**. Rehearsal starts with the next matching minute. Saving a revised rehearsal restarts its 12-hour review. **Cancel** discards unsaved changes without interrupting the current plan. To stop the rehearsal, clear **Enable Dry Run** and save.
4. Check **Upcoming slots · Saved schedule** for the saved plan. This panel stays on the saved times during editing. Then open **History → Decision history**. On a narrow screen, use **Show details** for the decision delay. SQLite retains up to 90 days, with the most recent 200 decisions shown. Times use the configured time zone. Missing local hours are skipped and repeated hours use separate UTC timestamps. A missed slot is recorded after 15 seconds. The scheduler never replays old slots.
5. After at least 12 hours, review decisions and select **Activate Managed**. Check each timer and confirm. The server verifies the complete rehearsal, service revisions, idle state, observed intervals and slot boundary before changing native timers.
6. While Managed, select **Edit Schedule** and remove minutes from an existing rule. **Test Schedule** checks spacing, daily counts, current services and live timer settings without saving. **Apply Changes** checks again, including idle status and proximity to a slot. If a slot is near, let it finish and wait at least a minute. Changes require a gap with no slot in the last 60 or next 90 seconds.
7. **Restore Previous Schedule** previews the last approved set of minutes and its backup intervals. Confirm to swap it with the current set. The **History** tab includes **Schedule History**, the 100 most recent saved changes. The previous plan remains available across restarts.
8. **Pause Scheduling** restores all original intervals and begins a fresh Dry Run. Use it before adding minutes, editing blackouts, changing service membership or removing the application. Saving a revised rehearsal restarts its 12-hour clock. If a write and its rollback both fail, scheduling stops in Recovery. Check the services and choose **Restore Native Timers**.
9. An uncertain command response is never retried. For five minutes the collector can match a single completed manual API command and run by service and timestamps. **Completion observed** preserves the original Unconfirmed decision. A coincident manual run can look identical, so the label does not establish who submitted it.

Dry Run and Managed now require fresh, error-free observations and a matching revision for **every** selected service. Any unavailable member prevents a start. Managed also checks live intervals and active commands. A normal audit still refuses gaps.

## Preview an edit

After a short pause, **Unsaved schedule** shows up to eight proposed slots in the configured time zone with the UTC offset. Check **Allowed** and **Blackout**. Each instance shows its next allowed start, the longest gap in its daily pattern and a proposed backup interval 15 minutes longer. Expand **Skipped in the next 24 hours** to see every excluded time, including those beyond the first eight slots. The 24-hour window follows elapsed time across clock changes.

For example, set minutes to `10,40` and add a blackout from 01:10 to 01:40. The start at 01:10 is skipped. The next allowed start after 00:40 is 01:40, a gap of 60 minutes. The proposed backup is 75 minutes.

**Off** shows hypothetical times only. Correct incomplete or invalid entries before relying on the preview. The server calculates the preview without contacting services, sending commands or changing timers. **Upcoming slots · Saved schedule** continues to describe the saved plan. A Managed edit still requires **Test Schedule** and explicit confirmation.

## Native timers and readiness

A native timer is the RSS scheduler built into Radarr, Sonarr or Whisparr. Keep RSS Sync enabled. **Leave the original intervals in place when setting up Insightarr.**

- **Off**

  Who starts RSS searches · The applications run their own timers.

  What to check · Select the services and minutes above to start a rehearsal.

- **Dry Run**

  Who starts RSS searches · The applications continue normally. Insightarr records simulated decisions without sending commands or changing intervals.

  What to check · Backup values are proposals. Review the elapsed time, decisions and reasons for any hold.

- **Managed**

  Who starts RSS searches · Insightarr starts eligible searches. The applications retain independent backup timers.

  What to check · Insightarr saves originals, sets and verifies backups automatically and checks the live values before dispatch. Manual changes may block dispatch.

- **Recovery**

  Who starts RSS searches · Insightarr suspends dispatch after an interrupted switch or incomplete restoration. Native timers may still run.

  What to check · Use **Settings → Services → Test All** and inspect the affected timers. Choose **Restore Native Timers**. Verify that every original interval is restored and a fresh Dry Run begins.

Insightarr adds 15 minutes to the longest gap between allowed starts for each instance on a normal local day. For example, with a 01:55–02:15 blackout, Radarr at :15 and :45 still runs at 02:15. Its longest gap is 30 minutes and its backup is 45 minutes. Sonarr at :05 and :35 skips 02:05. The gap from 01:35 to 02:35 is 60 minutes and the backup becomes 75 minutes. A native timer counts from completion. It can fire during a blackout if Insightarr stops. Manual searches remain possible.

A clock change can lengthen the elapsed wait between two valid starts. In Helsinki, starts at 00 and 30 minutes past the hour with a 03:00–04:00 blackout can be 150 minutes apart when clocks go back. The normal 105-minute backup stays in effect. The service may run its own task before Insightarr starts the next one, even during a blackout. Review the warning and task history. Changing the container time zone is a separate issue. Restore the saved zone before resuming the plan.

**A full progress bar means 12 hours have elapsed.** Review the counts separately. A planned Blackout is allowed. Unavailable, Missed, late or absent decisions, a collection gap or a changed service can prevent normal activation. The original interval must be at least 10 minutes and shorter than the calculated backup. Backups must be at most 120 minutes. Check the readings, wait for an idle period and review any reported causes. The server repeats live checks on confirmation. Waiting alone cannot erase a failed decision.

**Native timer checks** compares task observations to the expected intervals. Stale means the last successful sample is at least 90 seconds old or its timestamp is inconsistent. Unavailable indicates missing data or a failed check. Mismatch indicates a different interval. After an edit, wait for a fresh collection. **Last confirmed success** requires a completed RSS command matching the observed end time. The collector checks command history when the end time changes. Missing evidence can leave this field empty or showing an older success. This evidence does not establish who triggered the run.

## Interruption and safe removal

Managed control requires a unique endpoint and a verified application and instance identity for every selected service. Review any missing identity on the original instance. Check its address, URL base and name before correcting access. Do not assign a replacement server to an existing schedule. If control is blocked, check the actual native intervals on each original service. In Recovery, choose **Restore Native Timers** after resolving identity or connectivity problems. Other verified services can be restored while an unresolved entry keeps Recovery active. If a locked plan never recorded an identity, fresh polling cannot establish which instance originally owned its timer. Keep dispatch suspended. Recover a verified backup and its key if available. Otherwise identify the original services independently, verify their native intervals and plan a separate recovery before resuming control. Never bypass these checks by editing the database.

If Insightarr is interrupted, keep its database and matching encryption key together. Restart one instance only, check the active mode and compare the latest service readings with the recorded originals and backups. If restoration fails, keep the installation and its configuration intact until the services are reachable and every original value has been checked. For a planned removal, pause Managed control, complete any recovery, verify the original intervals, then disable Dry Run and save. Back up the configuration before stopping the container or deleting service entries. Removing a service also deletes its history.

See [safe removal](uninstallation.md) and [backup and restore](backup-restore.md).

## Replacing a rejected API key in Recovery

1. If a scheduled service rejects its API key, choose **Settings → Scheduling → Schedule → Pause Scheduling** and confirm. Insightarr suspends new dispatch and attempts to restore each original interval. An incomplete restore leaves **Recovery** active, including across a restart. Independent native timers can still run.
2. In **Recover service connections**, find the affected instance. Compare its original interval with the last restore result. Choose **Replace API Key** and enter the new key for the existing address. Never paste an Insightarr database encryption key here.
3. Choose **Test**. The old key must be rejected by the service. Insightarr checks the replacement against the stored endpoint, application, instance name, URL base, RSS task and known timer values. A timeout does not qualify as a rejected key. The draft stays open. **Cancel** clears it.
4. Choose **Save**. The same checks run again. Saving replaces only this credential and its revision. Dispatch remains suspended. Reopen the form if another administrator has changed the service.
5. Choose **Restore Native Timers** and **Confirm Pause**. Inspect the readings for every service. A new **Dry Run** starts only after all original intervals have been read back. Resolve any remaining mismatch and repeat the restore. A new activation still requires a successful rehearsal lasting at least 12 hours.

An instance must have been observed successfully before rotation. After an upgrade, wait for a fresh observation before rotating any key. If the identity is missing or has changed, restore access to the original instance and check its configuration. These services expose no immutable installation identifier. An identical replacement at the same endpoint with the same application, instance name and URL base cannot be distinguished. Give instances distinct names.

## Verify the result

Check [System status and execution evidence](reliability.md) for each instance. Compare the accepted command, observed completion and next native run in the source application. A backup deadline is an estimate. A simulated start never proves execution. Keep one scheduler connected and never submit a second command to resolve an unclear acknowledgement.
