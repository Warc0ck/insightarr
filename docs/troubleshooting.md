# Troubleshooting

- **Setup is unavailable**

  Check that the volume belongs to this project, the container is healthy and the administrator does not already exist. Use [local recovery](maintenance.md#recovery-and-maintenance) if necessary.

- **Demo is unavailable**

  Use a separate blank volume. An old key or log folder can indicate a prior installation. Keep it intact.

- **Authentication failed**

  Check the instance, base URL, proxy permissions and API key against the [service guide](getting-started.md#connect-one-service). Choose **Test** again before saving. For a connection or TLS failure, check reachability and certificate trust from the container first.

- **Service status is stale**

  Check the last observation, service URL prefix, key, time zone, connection and **Capabilities**. A missing measurement is different from a measured zero.

- **Scheduler is suspended**

  Review **System → Status → View events** and [restore native timers](operating-modes.md#switch-to-monitoring). Do not issue another command to resolve an unclear acknowledgement.

- **A form is out of date**

  In **Settings → Services**, leave the draft open. If the latest values are unavailable, choose **Refresh saved values**. [Compare the two versions](configuration.md#review-a-concurrent-edit), choose **Keep mine** for the fields to retain, then **Continue editing**. Review, test and save separately. **Cancel** discards edits. A removed instance cannot be updated. Never copy a key into notes or an incident report.

  On 0.8.2, review your edits before choosing **Cancel → Refresh**. Wait for the refresh, reopen the same connection and check the winning values before editing again.

- **Logs are missing**

  Check disk space, filter period, retention and event reference. Follow the [log guide](log-files.md).

- **External reads fail**

  Check the HTTP status, current key, requested permission and selected instances. For metrics verify the separate enable switch.

- **A backup failed**

  Keep the last working pair, check storage space and verify a clean copy before changing versions.

For a support request use [Download diagnostics](diagnostics.md). Inspect both previews and share only the relevant sanitized fields. Exclude real logs, secrets, names, private addresses and notification data.
