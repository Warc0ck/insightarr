# Configure services

Start with [one working connection](getting-started.md#connect-one-service). Use separate entries for separate instances, even when they share an application type. Assign neutral names that are safe to show in notifications. Review [compatibility and service guides](compatibility.md) for permissions.

## Change a connection

1. In **Settings → Services**, open the exact instance. Check its address and last collection. A change of type or URL requires a new entry. Keep the old history by disabling collection on the old connection. To delete its associated history, choose **Remove** and confirm.
2. Change the name or credential and select **Test**. Review the result, then **Save**. **Cancel** discards the draft. If another administrator saved first, [review the changes](#review-a-concurrent-edit).
3. Verify current readings under **Monitoring**. Check any user grants, notification rules and [API keys](api.md) scoped to the old instance. A replacement has a different identity.

## Review a concurrent edit

1. Leave the editor open. A rejected save keeps the draft in this form and fetches the latest connection. If that request fails, select **Refresh saved values**. Reloading the browser loses the draft.
2. Compare **Saved** with **Your draft**. The saved version wins by default. Choose **Keep mine** for each change you want to carry over. A new API key appears as **New key (hidden)**. Neither key appears in the comparison.
3. Choose **Continue editing**. If prompted, confirm only if you want to discard the unselected edits. This updates the form only. For example, to accept another administrator’s rename and use your new key, select **Keep mine** for **API Key** alone.
4. Check the resulting connection. Choose **Test** and then **Save** to submit your changes. Another concurrent edit starts a new review. **Cancel** discards your draft. **Close** exits an unchanged form.
5. If the connection was removed, cancel and check the remaining instances. If RSS control now locks it, review **Settings → Scheduling** before continuing. Never transfer a credential to a different instance.

## Check saved connections

Open [**Settings → Services → Capabilities**](service-monitoring.md#diagnose-a-missing-reading) to check versions, availability and missing readings per instance. A partial response preserves valid readings and the time of the last complete check. Byparr can stay connected with individual metrics unavailable. Managed dispatch checks the selected RSS services independently of both search integrations.

Open **Settings → Services → Test All** to check every enabled instance with its stored credentials. Up to three tests run at once. Results appear as each test finishes. The timestamp and counts describe this check only. The cards below show the background collector's latest observations.

Use **Test** followed by **Close** for a saved service. Use **Cancel** to discard edits. Tests leave collection state and scheduling untouched. **Save** is disabled on an unchanged form. Repeating an identical save preserves the service revision. Renaming a service during Dry Run also preserves the rehearsal. Changing the key or collection state of a selected RSS service invalidates its scheduling identity. Start a new rehearsal after such a change. Managed and Recovery protect selected services from edits and removal.

The sidebar counts fully connected services out of enabled services. **Dashboard offline** means the browser could not refresh its data. **Collector delayed** means Insightarr has no recent collection heartbeat. A card in **Settings → Services** shows its latest connection check and its last successful collection separately. Test results are temporary. The page timestamp remains visible during action feedback.

## Configure the installation

- Use [Operating modes](operating-modes.md) for collection and scheduling. Before changing a protected service, pause Managed and verify the restored timers. Use [Recovery](rss-scheduling.md#replacing-a-rejected-api-key-in-recovery) for a rejected key.
- Use [Users](users.md) for access and personal settings, [Notification routing](notification-routing.md) for destinations and [Scheduled Reports](scheduled-reports.md) for delivery times.
- On the Docker host, the root Compose file reads `TZ`, `INSIGHTARR_PORT`, `INSIGHTARR_SECURE_COOKIE` and `INSIGHTARR_DEMO`. See [installation](installation.md) before recreating a container. Back up the database, matching key and deployment settings together.
