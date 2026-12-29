# Maintain an installation

## Upgrade and roll back

1. Check the [changelog](../CHANGELOG.md) for the target version. A guide-only update requires no application restart. For a server change, record the current image ID, source revision, Compose project name, time zone and volume. Keep the old image under a separate local tag or retain its verified digest. Protect the original Compose file and environment.
2. Review queued notifications, subscriptions, identity provider access, service scopes and timers. Allow pending work to finish. Choose a quiet interval away from planned RSS starts. [Make and verify a backup](backup-restore.md) before any migration. Rehearse on an isolated copy with outbound access blocked.
3. On the Docker host, use the reviewed target checkout with the **same** Compose project name, environment and persistent volume. From the project root run `docker compose config -q` and then `docker compose up -d --build --wait`. Keep one active instance. A new project name can silently create an empty volume. If setup appears unexpectedly, stop and check the mount.
4. Check `docker compose ps` there. Sign in again, verify the version, history, account grants, external keys, subscriptions, events and fresh samples from each enabled service. Check the saved plan against actual upstream intervals. Watch for completion and the next native deadline per managed service.
5. If checks fail, isolate the new instance, preserve its data and stop it. Restore the original image, Compose and environment with a **separate restored copy** of the matching pre-upgrade snapshot and key. Never open a migrated database with an older program unless compatibility has been verified. Reconcile intervening commands, deliveries, permissions and passwords before reconnecting. Confirm health and timers again. Keep the newer volume for investigation.

## Recovery and maintenance

On the Docker host, use the running project's Compose directory. For recovery, use a trusted interactive terminal over SSH. This action does not ask for the old password. Confirm the warning and enter a new password twice. A successful reset signs out the selected administrator. See [named recovery](users.md#recover-a-local-administrator) for other accounts. Cancelling leaves the current password intact.

```sh
docker compose exec \
  insightarr python \
  -m app.setup reset-password
```

Local maintenance uses a private Unix socket in writable `/tmp` inside the container. Keep it private. Anyone with sufficient container access can reset the administrator account. Do not mount that socket into other services. Append one of the following options to `docker compose exec insightarr python -m app.setup`.

- `--help`

  List actions

- `status`

  Show version, collector health, account state, session and database counts

- `verify`

  Check SQLite integrity, references, account consistency and decryptability of saved credentials and private notes. Remote services are not contacted.

- `backup`

  Create a checked local database snapshot subject to the seven-snapshot retention limit

- `logout-all`

  Immediately invalidate every browser session

- **No option, interactive**

  First administrator setup only

Restoring an older snapshot also restores the password in effect at that time. Keep a protected copy of the corresponding encryption key. See the [recovery procedure](backup-restore.md).
