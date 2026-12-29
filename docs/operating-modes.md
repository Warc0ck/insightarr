# Operating modes

Choose a mode during [initial setup](installation.md). Setup creates the first local administrator. You can then [add accounts](users.md). External clients have independent read permissions. A mode limits the entire installation, including the web interface, direct API requests, the scheduler and the local RSS control command.

- **Monitoring only** (recommended)

  Observations, history, alerts, authentication, report schedules and notifications. Use **Settings → Scheduling → Advisor** and **Schedule Replay** for simulations. No RSS dispatch or upstream configuration writes.

- **Monitoring and scheduling**

  Includes monitoring. Fixed RSS starts off on a new installation. Saving an enabled plan starts a rehearsal. Activation is a separate action.

- [Demo Mode](demo-mode.md)

  Synthetic history on a dedicated new volume. Use a different installation to monitor real services.

Upgrading a configured 0.7.1 installation preserves scheduling capability and the saved Off, Dry Run, Managed or Recovery state. Review the current state before changing it.

## Switch to monitoring

1. Open **Settings → General → Operating Mode → Change mode**. Check the original intervals for every selected instance and compare against your records. Wait for in-flight work to finish.
2. Choose **Restore timers and save** if original timers are listed. Dispatch is suspended before contacting the first service. Recovery checks the identities and reads each original interval back. If no timers need restoring, choose **Save**.
3. Check that the mode is **Monitoring only** and RSS is **Off**. Verify the intervals and next native runs in each upstream application. Saved minutes and the history remain available.
4. If a timeout or mismatch prevents verification, keep the installation and its data intact. Open **Settings → Scheduling** and inspect **Recovery**. Insightarr can restore reachable instances while an unreachable instance remains in Recovery. Correct connectivity or [replace a rejected service key](rss-scheduling.md#replacing-a-rejected-api-key-in-recovery). Check identities and intervals before retrying. Do not retry an uncertain RSS command. If you finished restoration through Scheduling, return to **General** to finish the mode change.

## Resume scheduling

1. Choose **Change mode** in **General** and confirm **Save**. RSS remains **Off**.
2. Review service selection, minutes, time zone and blackouts. Enable **Dry Run** and save.
3. Review at least 12 hours of verified rehearsal and the current service, timing and connection checks before [activation](rss-scheduling.md). A previous approval never authorizes a new plan.
