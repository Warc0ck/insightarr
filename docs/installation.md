# Install Insightarr

Use one Docker host with Compose, a private management network and a dedicated persistent volume. Use one Insightarr process per volume. Build from a clean source checkout. The root Compose file binds only to loopback by default. Keep the port private and use HTTPS for remote access.

1. On the Docker host in the repository root, review the [compatibility matrix](compatibility.md). Set the desired IANA time zone with `TZ` before creating schedules. Use a new Compose project for each separate installation. The following example uses the default project and port. Use the same time zone and project name for subsequent Compose commands.
2. Build the image and start the single service.

   ```sh
   docker compose up -d \
     --build --wait
   docker compose ps
   ```

3. Open [Insightarr](http://127.0.0.1:18374) on that host or use a secure tunnel. On the Docker host in the project root, use `docker compose exec insightarr cat /config/setup-code` only in a private terminal without session recording. Keep the one-time code out of logs and screenshots. Enter the code, choose a unique password of at least 12 characters and [select an operating mode](operating-modes.md). An interactive alternative on the same host and in the repository root is `docker compose exec insightarr python -m app.setup`.
4. Under **Settings → Services**, add each instance separately. Select **Test**, check capabilities, then **Save**. Confirm that **Overview** and **System → Status** show fresh observations. Configure destinations only after reviewing their scope. Treat test notifications as real sends.
5. Check [backups](backup-restore.md) before relying on history. Keep a separate protected copy of the matching key. See [troubleshooting](troubleshooting.md) for missing data.

The application uses SQLite inside the data volume. No Docker socket, media directory, external database, Prometheus or Grafana is required. Leave optional file evidence disabled unless explicitly needed. For a trusted HTTPS proxy at the site root set `INSIGHTARR_SECURE_COOKIE=true` before starting the service.

See [Demo Mode](demo-mode.md), [read-only API](api.md), [Homepage](homepage.md), [Prometheus](prometheus.md) and [safe removal](uninstallation.md).

## Accounts and access

After setup, [create users and grant instance access](users.md). For optional single sign-on, follow [Sign in with Authentik](authentik.md) at the final HTTPS address. Retain a working local administrator.

## First administrator

On the browser setup page, enter the one-time setup code and choose a username. Use a unique password of 12 to 256 characters. Confirm the password and choose **Monitoring only** for a first live connection. Select **Create account**. Use **Demo Mode** only with a separate, empty volume.

For interactive setup instead of the browser, on the Docker host run `docker compose exec insightarr python -m app.setup` in the repository root. Type the new password twice at the hidden prompts. Choose monitoring, scheduling or demo when asked. Enter 12 to 256 characters. After command-line setup, refresh the browser and sign in as `admin`. The command refuses to reset an existing account. It accepts no password arguments or piped input.

The browser form shows a 32-character counter, independent reveal buttons and a confirmation field. Spaces and line breaks are removed from the setup code only. Check the code if a password manager replaces it. Use a private HTTPS connection when available. Diagnostic messages contain fixed categories such as `code_format`, `code_mismatch` and `password_short`. Client-side failures stay in the form. Never share setup codes, passwords or screenshots of revealed values.

Next, [connect your first service](getting-started.md#connect-one-service). To change a forgotten password, use [local recovery](maintenance.md#recovery-and-maintenance).
