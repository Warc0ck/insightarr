# Download diagnostics

**System → Diagnostics** prepares a local snapshot for troubleshooting. Only a signed-in administrator can request the preview. It uses stored observations without contacting connected applications.

1. Select the groups needed to investigate the problem. All seven groups start selected.
2. Review **summary.txt** and **diagnostics.json**. Both files describe the same snapshot. Choose **Refresh** for new observations.
3. Choose **Download diagnostics** to save those exact files in a ZIP archive. Nothing is sent to a support service. Share the archive yourself only after checking both previews.

- **Application and database**

  Insightarr version, SQLite schema revision and database size in bytes

- **Service types and versions**

  Application type and numeric version when safe to display

- **Collection status**

  Heartbeat age in seconds, per-instance collection state and age of the last successful observation

- **24-hour coverage**

  Observed and failed minutes over the last 1,440 complete minutes

- **RSS scheduler**

  Current RSS mode and heartbeat age in seconds

- **Error codes**

  Current errors grouped into partial, denied, unsupported and unavailable categories

- **Compatibility checks**

  Recognized feature identifiers and their latest availability or permission status

Times use UTC. Each service receives a numbered label for comparison across sections. The labels can change after services are removed. A missing version can mean that the service was not checked or the stored value contained a build suffix or resembled an address. An unknown value is distinct from a measured zero. A minute can include both a success and a failure. Coverage can include minutes before a newly added service existed in the 24-hour window.

The archive excludes credentials, service names, addresses, URLs, paths, request bodies, titles, private notes, notifications and raw logs. Review the remaining service types, versions and timing information before sharing. For a specific operational event, use [Log Files](log-files.md) separately. For recovery, keep a protected database snapshot and its matching key. A diagnostic archive cannot restore an installation.
