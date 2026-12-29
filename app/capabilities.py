"""Per-instance evidence from the existing GET requests. Never retain response bodies."""
from .store import now
from . import byparr

SUPPORTED = "Supported"
UNSUPPORTED = "Unsupported"
DENIED = "Permission denied"
UNAVAILABLE = "Temporarily unavailable"
UNCONFIGURED = "Not configured"
PARTIAL = "Partial collection"

LABELS = {
    "status": "Server version",
    "tasks": "Scheduled tasks",
    "rss": "RSS timer",
    "queue": "Queue",
    "history": "History",
    "missing": "Missing count",
    "cutoff": "Cutoff unmet count",
    "health": "Health checks",
    "speeds": "Transfer speeds",
    "counters": "Transfer volume",
    "downloads": "Active downloads",
    "completed": "Recent completions",
    "playback": "Playback and transcodes",
    "scans": "Library scans",
    "trickplay": "Scheduled Trickplay",
    "trickplayLog": "Optional Trickplay log",
    "client": "Queue transfer matching",
    "indexers": "Configured indexers",
    "blocks": "Temporary indexer blocks",
    **byparr.FEATURES,
}

FAMILIES = {
    "qBittorrent": ("speeds", "counters", "downloads", "completed"),
    "Jellyfin": ("playback", "tasks", "scans", "trickplay", "trickplayLog"),
    "Prowlarr": ("indexers", "blocks", "history"),
    "Byparr": tuple(byparr.FEATURES),
}
ARR = ("tasks", "rss", "queue", "history", "missing", "cutoff", "health")

DETAILS = {
    SUPPORTED: "The last check returned usable data.",
    UNSUPPORTED: "This endpoint is unavailable in the detected API. Check the service version.",
    DENIED: "Check read permissions for this endpoint and test the connection again.",
    UNAVAILABLE: "The request failed or returned incomplete data. Check the service and retry.",
    UNCONFIGURED: "Enable collection to check this connection.",
}


def feature(key, status, checked, detail=None):
    return dict(id=key, label=LABELS[key], status=status, checked=checked,
                detail=detail or DETAILS[status])


def failure(message):
    if message == "Authentication failed":
        return DENIED
    if message in ("HTTP 404 from service", "HTTP 405 from service", "HTTP 501 from service"):
        return UNSUPPORTED
    return UNAVAILABLE


class Report:
    """A single poll, including the actual timestamps of any reused slow checks."""

    def __init__(self, kind, version):
        self.version = version
        self.keys = ("status", *FAMILIES.get(kind, ARR))
        self.rows = {}
        self.record("status")

    def record(self, key, status=SUPPORTED, detail=None):
        self.rows[key] = feature(key, status, now(), detail)

    def dependent(self, key, source, available, missing):
        row = self.rows[source]
        if row["status"] != SUPPORTED:
            self.record(key, row["status"], f'Check {row["label"]} first.')
        elif not available:
            self.record(key, UNSUPPORTED, missing)
        else:
            self.record(key)

    def finish(self, data):
        data["version"] = self.version
        data["capabilities"] = dict(version=self.version, checked=now(),
                                    features=[self.rows[k] for k in self.keys])
        # Only endpoints required by the existing collector affect completeness.
        # Derived signals such as a scan task or optional byte counters do not.
        data["partial"] = any(row["status"] != SUPPORTED for key, row in self.rows.items()
                              if key not in ("scans", "rss", "counters", "trickplay", "trickplayLog"))
        return data


def present(service, snapshot):
    """Project stored evidence even on failure. Never refresh the last successful values."""
    saved = snapshot.get("capabilities")
    if service["enabled"] and service["error"] in (None, PARTIAL) and saved:
        return saved
    checked = service["checked"] if service["error"] else None
    status = failure(service["error"]) if service["enabled"] else UNCONFIGURED
    detail = ("Check the server connection before reviewing this feature." if checked
              else "Waiting for a capability check." if service["enabled"] else None)
    # A failed server check cannot diagnose individual feature permissions.
    features = [feature("status", status, checked, None if checked else detail)]
    for key in FAMILIES.get(service["kind"], ARR):
        features.append(feature(key, UNAVAILABLE if service["enabled"] else status, None, detail))
    return dict(version=snapshot.get("version"), checked=checked, features=features)
