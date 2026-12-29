# Remove Insightarr safely

1. Inspect **Settings → Scheduling** for Managed or Recovery. Wait for outstanding commands. Save a protected database and key copy. Leave the installation available until all affected services can be reached.
2. [Switch to Monitoring only](operating-modes.md#switch-to-monitoring). Verify **Off**, original intervals and next native RSS runs directly in every managed application. If a check fails, complete Recovery first. Simply stopping Insightarr leaves the last configured intervals in place.
3. Reconcile unsent reports and uncertain deliveries. Disable external readers and revoke their keys. Remove the corresponding Homepage and Prometheus configuration from those clients. Retain the final backup separately.
4. On the Docker host in the installation's Compose directory, run `docker compose down` with the original project name. This preserves the data volume. Verify that native tasks continue. Remove connection secrets or data only after deciding how much history to keep and testing a restoration.
