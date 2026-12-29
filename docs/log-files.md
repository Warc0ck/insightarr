# Log Files

Sign in as the administrator and open **System → Log Files**. Insightarr records its own operational events and RSS decisions. It does not read other applications' log files or the Docker socket. External API keys cannot read these files.

## Investigate a warning

1. Under **System → Status**, select **View events** beside the warning.
2. In **System → Events**, expand an event and select **View logs**. The event reference selects matching entries across retained files. Each RSS decision keeps its reference as execution evidence changes.
3. Check the event summary, time, level, component and message. A submitted RSS command can have a later completion or failure entry. Use **Scheduler Health** to check the latest evidence. An absent log line alone cannot confirm a missed run.
4. Choose **Show all events** to clear the reference. Filter by **Period**, **Level** or **Component**. Use **Time** to reverse the order or **Reset** to clear all filters. Results appear in pages of 100.
5. Under **Log files**, choose **View** for one file or **Download** for the complete sanitized file. Download includes all its valid entries, even if a filter is active. The interface uses the configured time zone. Downloads use UTC.

The background check normally runs every five seconds. Choose **Refresh** to check for new entries. Logged times identify when the check recorded the message. **Events** retains the original event time. The background check samples recent RSS decisions over two hours and may miss intermediate states. After an interrupted write a reference can appear again. Logs are diagnostic evidence, not a command queue.

## Change storage and detail

Open **Settings** on the Log Files page. Files rotate at 1 MiB or on the next UTC day. The defaults are 14 days and 100 MiB. Choose 7, 14 or 30 days and a maximum between 25 and 250 MiB. **Save** immediately removes the oldest whole files when either limit is reached. A smaller limit can remove files sooner. **Cancel** discards your draft. If another administrator session saved first, cancel and reopen the form.

Normal logging includes **Info**, **Warning** and **Error**. Enable **Debug** for 15 minutes, one hour or four hours to record collector and scheduler heartbeat checks. The deadline survives a restart. Choose **Stop debug logging** to end it early. The same privacy restrictions apply throughout.

## Missing entries

- Events can remain available for up to 90 days after a related file expires. An event from before logging started may have no corresponding file.
- The application stores files under the existing private data volume. Logging pauses when a write would leave less than 16 MiB free. Check volume space and permissions, then refresh after the next background check. An interrupted or damaged file can have missing entries.
- Log downloads contain only recognized application messages and references. Review them before sharing. Log files are separate from SQLite snapshots and from [diagnostic downloads](diagnostics.md).
