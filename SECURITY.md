# Security and privacy

Keep Insightarr on a trusted network and use HTTPS for remote access. The administrator can change external timers and configure message destinations. Use a unique password and review active sessions. An administrator session is separate from a [read-only key](docs/api.md). Rotate keys independently and check for restored grants after a recovery.

The data volume contains sensitive information. Protect the database, its snapshots and encryption key, the environment, network configuration and log files. Some operational metadata, delivery records and queued messages are readable in the database. Keep example deployments free of real hostnames and credentials. Avoid mounting the Docker socket or media folders.

## Reporting a concern

Contact the repository owner privately through an established channel. Include the version, affected feature, expected behavior, observed impact and minimal synthetic reproduction. Omit real credentials, session cookies, API headers, private addresses, media titles, raw logs, notification contents and deployment files. Review any [diagnostic export](docs/diagnostics.md) before sharing. Do not post a sensitive report in a public issue.

Insightarr uses the [MIT License](LICENSE). See [account and title privacy](docs/security.md) and [backup handling](docs/backup-restore.md). Review [third-party notices](THIRD_PARTY_NOTICES.md) when redistributing a build.
