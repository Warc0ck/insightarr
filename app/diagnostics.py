"""Convert upstream health records to safe, stable check identities."""

import hashlib

# Only curated labels and explanations may reach storage, the UI and notifications.
# Upstream messages and wiki URLs can contain names, addresses, paths or credentials.
REASONS = {
    "AllowedHostsCheck": "The service accepts requests for any host name. Review Allowed Hosts.",
    "IndexerLongTermStatusCheck": "One or more indexers have been unavailable for an extended period after repeated failures.",
    "IndexerStatusCheck": "One or more indexers are temporarily unavailable after recent failures.",
    "IndexerRssCheck": "Review indexers enabled for RSS sync.",
    "IndexerSearchCheck": "Review indexers enabled for search.",
    "DownloadClientCheck": "Review the configured download clients and their connectivity.",
    "DownloadClientStatusCheck": "A download client has reported connection failures.",
    "DownloadClientRootFolderCheck": "Review the download directory and library root folders.",
    "DownloadClientImportCheck": "The service reported an import problem with a download client.",
    "RootFolderCheck": "A configured library root folder needs attention.",
    "DiskSpaceCheck": "The service reported a disk space problem.",
    "UpdateCheck": "Review the service update status.",
    "ReleaseBranchCheck": "Review the configured release branch.",
    "MonoVersionCheck": "Review the installed Mono version.",
    "DatabaseCheck": "The service reported a database problem.",
    "RemotePathMappingCheck": "Review remote path mappings for the download client.",
    "ImportListStatusCheck": "An import list has reported failures.",
}
LEVELS = {"notice": 1, "warning": 2, "error": 3}
GROUP = "Service health warning"
PREFIX = "Health · "


def checks(records):
    if not isinstance(records, list):
        raise ValueError("Invalid health response")
    found = {}
    for row in records:
        source = row.get("source")
        if not isinstance(source, str) or not source.strip():
            raise ValueError("Missing check identity")
        severity = str(row.get("type")).lower()
        if severity not in LEVELS:
            severity = "warning"
        if source in REASONS:
            label, reason = source, REASONS[source]
        else:
            label = "Check " + hashlib.sha256(source.encode()).hexdigest()[:12]
            reason = "Open the service health page for details about this check."
        code = PREFIX + label
        if code not in found or LEVELS[severity] > LEVELS[found[code]["severity"]]:
            found[code] = {"severity": severity, "reason": reason}
    return found
