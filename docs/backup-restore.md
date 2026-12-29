# Back up and restore

SQLite snapshots contain readable history, account and service metadata. Only selected fields such as stored credentials are encrypted. Protect the whole copy and its matching key with restricted access and encrypted storage. Keep an independent protected copy of the key. A database alone cannot restore access to encrypted settings.

## Protect a completed pair

1. Under **System → Backup** choose **Back Up Now**. Wait for success. For an explicit filename, run `docker compose exec insightarr python -m app.setup backup` from the original Compose directory on the Docker host. Use the exact `snapshot-<number>.db` returned by that successful command. Do not select a file by modification time. Only seven completed local snapshots are retained. Concurrent requests are serialized and use distinct numeric names. Ignore hidden working directories left by an interrupted copy.
2. Record the original Compose project, image ID and digest, time zone and volume privately. On the Docker host in that directory, check `docker compose ls` and `docker compose ps` against your records. Verify the running container's mount at `/config`. Stop if the project, container or volume differs. Protect the Compose and environment files separately.
3. Copy the completed file from `/config/backups` and the matching `/config/secret.key` into a new private directory. Keep an independent protected copy off the application volume. Example for a Linux Docker host from the checked Compose directory, in a private shell with a fresh destination and the actual filename substituted.

   ```sh
   (
     set -eu
     umask 077
     pair=$(mktemp -d)
     file=snapshot-1234567890.db
     docker compose cp \
       "insightarr:/config/backups/$file" \
       "$pair/$file"
     docker compose cp \
       insightarr:/config/secret.key \
       "$pair/secret.key"
     chmod 600 "$pair"/*
     printf '%s\n' "$pair"
   )
   ```

## Rehearse without network access

Use a trusted Docker host with a local daemon, Python 3 and the verified matching image already available. Download and review the [rehearsal script](examples/restore.py) from this revision. Use a protected staging copy containing just the two files. Make the directory traversable and files readable only by the application user inside Docker (UID and GID 10001, directory mode 0700, files 0600). On Linux with standard UID mapping, set `pair` to the checked directory and `file` to the completed snapshot filename. Set ownership on just those paths with `sudo chown 10001:10001 "$pair/secret.key" "$pair/$file" "$pair"`. Keep the original storage unchanged.

On the Docker host in the directory containing the script, set `IMAGE_ID` to the verified matching local image ID and `pair` to the staging directory. Substitute the original project, time zone and exact filename below.

```sh
python3 restore.py \
  myproject "$IMAGE_ID" \
  Etc/UTC "$pair" \
  snapshot-1234567890.db
```

The example requires a configured local administrator and at least one saved service to verify decryption. It mounts the pair read-only, chooses a new labelled local volume, refuses existing data and copies the files as `/config/insightarr.db` and `/config/secret.key`. It checks SQLite integrity, foreign keys, accounts and encrypted settings before starting the matching image. No old WAL, SHM, setup code or logs are used. Both containers run with networking disabled. Unexpected setup, a missing key or failed verification stops the rehearsal. Never initialize a new account to bypass a restore failure.

The script checks setup and runs `python -m app.setup verify`, then stops and removes the rehearsal server. Treat the printed volume as sensitive even on failure. Inspect that exact volume with `docker volume inspect "$trial"` on the Docker host after setting `trial` to the printed name. Check its rehearsal label, absence of attached containers and separation from the original project. Remove only that disposable volume with `docker volume rm "$trial"` when finished. Do not reuse the rehearsal volume for live work. Workers may have recorded failures during isolation.

## Restore or roll back

1. Preserve the current volume, image, configuration and a fresh protected pair. Stop the affected instance. Use a separate blank volume for each recovery attempt and the matching pre-upgrade image for rollback. Repeat the verified copy and checks with outbound access blocked. Use the [upgrade and rollback checklist](maintenance.md#upgrade-and-roll-back).
2. In the isolated recovery project on the Docker host run `docker compose exec insightarr python -m app.setup verify`. Check administrator login, history, services, provider links, subscriptions and operating mode. Restoring a snapshot rewinds passwords, grants, pending deliveries and history. Revoke superseded keys before reconnecting.
3. Compare the RSS plan, receipts and pending commands with independent upstream evidence. Resolve differences before reconnecting a single scheduler. Verify fresh collection, health, RSS completion and the next native deadline. Review **System → Events** and **Log Files**.
