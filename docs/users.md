# Users, permissions and privacy

Version 0.8.1 supports named accounts in the existing Insightarr container. The local sign-in page works without an identity provider. See [Sign in with Authentik](authentik.md) for the optional four-step setup, generic OpenID Connect, group rules, testing and recovery.

## Start with a local administrator

1. On a new installation, use the [first administrator](installation.md#first-administrator) setup. Choose a username and a unique password. After upgrading from 0.8.0, use `admin` and your existing password. The original account keeps its layout, title preference, saved views, dismissals and account checkpoint.
2. Keep the local administrator signed in while testing other accounts in a separate private browser window. Use HTTPS before sharing the installation. Keep local recovery available even if external sign-in is the primary choice.
3. Open **Settings → Users → Add User**. Enter a unique username of 1–48 letters A–Z, digits, dots, underscores or hyphens. Case does not distinguish usernames. **Display Name** is optional.
4. Choose the role and instances. New users start as **Viewer** with **Selected services** empty. For two Sonarr instances, select just the one this person should see. **All current and future services** also grants access to later additions. The same permissions apply to every selected instance.
5. Choose only the subscription destinations intended for this person. Check the access summary, then select **Save**. Share the temporary password privately. It appears once, expires after 24 hours and must be changed before viewing data. Use **Reset Password** if it is lost.
6. Verify the new account in the private window. Check Overview, Monitoring, Statistics and Service Map, including a direct link to an unassigned instance. A restricted account must never see that instance's data. Reopen an outdated edit form before saving again.

## Choose a role

| Role | Access |
| --- | --- |
| Administrator | All instances, account management, identity provider, shared settings, API keys, diagnostics, logs, backups, notes, maintenance, recovery and Service Map editing. |
| Operator | Viewer access plus shared acknowledgement and report generation. Explicit options for media titles and schedule management. |
| Viewer | Activity, statistics, alerts, report summaries and personal dismissal. Media titles require an explicit grant. |
| Custom | Select Overview, Monitoring, Activity, Service Map and other permissions individually. An account without Overview opens My Account. Titles require activity, acknowledgement requires alerts and report generation requires reports. |

Schedule changes affect all users. They require scheduling mode and access to every affected instance. The existing Dry Run, timer checks and recovery safeguards apply. An incomplete scope cannot take control of an existing plan. **Recovery** is for administrators.

A shared download client, library or search service can contain data for several managers. Insightarr withholds mixed inventory, history and totals when a manager is outside the account's scope. A limited card can still report connectivity. A visible queue row can show a uniquely matched transfer from an allowed client. Ambiguous transfers and source-wide title requests stay hidden. A limited result cannot establish an empty queue.

## Personal settings

1. Use **Overview → Customize** to arrange your own panels. **Saved Views → My saved views** stores your shortcuts and favorites. Choose neutral labels. Supported filter choices are personal. Free-text searches are excluded.
2. In **Since Last Visit**, choose **My account** to share a checkpoint across your own devices or **This browser** to keep it locally. Clearing browser storage removes local checkpoints.
3. With the title grant, open **My Account → Preferences** and set your default. **Show titles** and **Hide titles** apply to the current page in this tab. The default starts off for new users. Fetched media names remain outside saved settings, URLs, history, notifications and database backups.
4. **Acknowledge** tells other users that someone is handling an alert and clears the shared attention indicator. **Dismiss** hides it for you. Neither closes the underlying incident. A new occurrence after recovery appears again.
5. Open **My Account → Subscriptions**. Select **Alerts** or **Daily report** per assigned destination and choose **Save**. The personal report covers the previous 24 hours, with counts of services, events, grabs and tasks. Delivery starts at 08:00 in the installation time zone, subject to quiet hours. Destination limits and account grants are checked again before delivery.

When an administrator changes a recipient, sign-in identity, endpoint or Gotify application token, Insightarr cancels pending personal messages for that destination and clears the selections. Confirm who receives messages before subscribing again. If a form is out of date, reload the current selection and review it. A disabled destination holds existing personal messages for a fresh access check on resume. A personal report displays **Restricted** for events and grabs without Activity or Monitoring access.

A destination can have multiple recipients. Everyone receiving messages there can read them. Use a separate private destination per user and check existing installation-wide routes before granting access. Personal choices do not narrow those existing routes. External-only users need a live verified session for personal deliveries. An interrupted send has an unknown outcome and is not automatically repeated.

## Sessions, withdrawal and audit

1. Open **My Account → Active Sessions** to review and revoke sessions. Sessions expire after 12 hours or a restart. Changing a local password replaces the current session and signs out other sessions by default.
2. In **Settings → Users**, select the username to edit, disable, reset a local password, revoke sessions or remove the account. Disable first if you may need to restore access. Reset an external-only password at the provider. Keep at least one enabled local administrator with a permanent password.
3. **Delete User** removes the account, personal data and subscriptions from the active database. Service history and pseudonymous audit entries remain. An older backup still contains the original data. Check account states and credentials before reconnecting a restored database.
4. Open **System → Audit Log** as an administrator. The latest 1,000 entries within 90 days use account or API key IDs, fixed actions and outcomes. API use is sampled at most once per minute per key. A key has its own grants and does not inherit anyone's dismissals. Protect database snapshots as personal data.

## Recover a local administrator

On the Docker host in the Compose project directory, use a private interactive terminal. Replace `admin` with the selected active local administrator's username. Confirm the warning and enter the new password twice at the hidden prompts.

```sh
docker compose exec \
  insightarr python \
  -m app.setup reset-password \
  --username admin
```

This ends that account's sessions. Without `--username`, the first enabled local administrator is selected. For an identity provider outage see [local sign-in and recovery](authentik.md#sessions-privacy-and-recovery). For a lost volume follow [Back up and restore](backup-restore.md).
