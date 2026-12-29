"""Read a bounded Byparr scrape. Store only known measurements and counter differences."""
import math
import re

import httpx

FEATURES = {
    "browsers": "Active browsers", "capacity": "Browser capacity",
    "depth": "Queue depth", "queueLimit": "Queue limit", "wait": "Queue wait", "duration": "Request duration",
    "requests": "Requests by status", "rate": "Success rate", "timeouts": "HTTP 408 counter",
    "memory": "Memory usage", "limit": "Memory limit", "stops": "Memory protection stops",
}
GAUGES = {
    "browsers_active": "active", "browsers_limit": "capacity", "queue_length": "queue",
    "queue_limit": "queueLimit", "memory_current_bytes": "memoryBytes",
    "memory_limit_bytes": "memoryLimit", "memory_stops_total": "stops",
}
MEANS = {"queue_wait_seconds": "waitSeconds", "request_duration_seconds": "durationSeconds"}
STATUS = re.compile(r'byparr_requests_(total|created)\{code="([1-5][0-9]{2}|disconnect|other)"\}')
BUILD = re.compile(r'byparr_build_info\{version="(v?[0-9]+(?:\.[0-9]+){1,3}[-.+a-zA-Z0-9_]{0,32})"\}')
WINDOW = 15 * 60
MAX_INTERVAL = 90
WARNING = "Byparr timeouts"


def measurements(body):
    """Match exact label sets. Ambiguous, non-finite and malformed values are missing."""
    keys = set(GAUGES) | {k + suffix for k in MEANS for suffix in ("_count", "_sum")}
    values = {}
    version = None
    for line in body.splitlines():
        if not line.startswith("byparr_") or len(line) > 512:
            continue
        name, *fields = line.split()
        status = STATUS.fullmatch(name)
        build = BUILD.fullmatch(name)
        key = name.removeprefix("byparr_")
        if status:
            key = status.groups()
        elif build:
            version, key = build[1], "version"
        elif key not in keys:
            continue
        number = None
        if key not in values and len(fields) == 1 and re.fullmatch(
                r"[+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", fields[0]):
            value = float(fields[0])
            if math.isfinite(value) and 0 <= value < 2**53:
                if (isinstance(key, tuple) and key[0] == "created") or name.endswith("_sum"):
                    number = value
                elif value.is_integer():
                    number = int(value)
        values[key] = number
    raw = {k: v for k, v in values.items() if v is not None}
    metrics = {field: raw[k] for k, field in GAUGES.items() if k in raw}
    for base, field in MEANS.items():
        count = raw.get(base + "_count")
        total = raw.get(base + "_sum")
        if count and total is not None:
            metrics[field] = total / count
    requests = {k[1]: v for k, v in raw.items() if isinstance(k, tuple) and k[0] == "total"}
    if requests:
        metrics["requests"] = requests
        reported = sum(requests.values())
        # The compatible exporter also observes each completed request in
        # this histogram. A mismatch can indicate a missing status series.
        consistent = values.get("request_duration_seconds_count", reported) == reported
        malformed = any(isinstance(k, tuple) and k[0] == "total" and v is None
                        for k, v in values.items())
        if reported and consistent and not malformed and "200" in requests and "408" in requests:
            metrics["successRate"] = 100 * requests["200"] / reported
    return metrics, version if raw.get("version") == 1 else None, raw.get(("created", "408"))


def parse(body):
    from . import capabilities as caps
    from .sources import Invalid
    metrics, version, created = measurements(body)
    if not metrics:
        raise Invalid("No supported Byparr metrics")
    report = caps.Report("Byparr", version)
    if not version:
        report.record("status", caps.UNAVAILABLE, "The exporter did not report a build version.")
    seen = dict(browsers="active", capacity="capacity", depth="queue", queueLimit="queueLimit", wait="waitSeconds",
                duration="durationSeconds", requests="requests", rate="successRate",
                memory="memoryBytes", limit="memoryLimit", stops="stops")
    for key in FEATURES:
        if key == "timeouts":
            available = "408" in metrics.get("requests", {})
        else:
            available = seen[key] in metrics
        if available:
            report.record(key)
        else:
            report.record(key, caps.UNAVAILABLE,
                          "No usable sample. Check the exported series and request counts.")
    data = report.finish(dict(byparr=metrics, _created408=created))
    # No individual series is required for another one to be usable.
    data["partial"] = False
    return data


async def fetch(url, key):
    from .sources import Invalid
    async with httpx.AsyncClient(timeout=7, follow_redirects=False, trust_env=False,
                                 headers={"Accept-Encoding": "identity"}) as client:
        async with client.stream("GET", url.rstrip("/") + "/metrics") as response:
            if response.status_code in (401, 403):
                raise Invalid("Authentication failed")
            if response.status_code != 200:
                raise Invalid(f"HTTP {response.status_code} from service")
            body = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=16384):
                if len(body) + len(chunk) > 512 * 1024:
                    raise Invalid("Byparr metrics response too large")
                body.extend(chunk)
    return parse(body.decode("utf-8"))


def install(c):
    c.execute("""CREATE TABLE IF NOT EXISTS byparr_baseline(
        service INTEGER PRIMARY KEY REFERENCES services ON DELETE CASCADE,
        at INTEGER NOT NULL, since INTEGER NOT NULL, counter INTEGER NOT NULL, created REAL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS byparr_intervals(
        id INTEGER PRIMARY KEY AUTOINCREMENT, service INTEGER NOT NULL REFERENCES services ON DELETE CASCADE,
        start INTEGER NOT NULL, at INTEGER NOT NULL, amount INTEGER NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS byparr_disabled(
        service INTEGER PRIMARY KEY REFERENCES services ON DELETE CASCADE,
        last_interval INTEGER NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS byparr_queue(
        service INTEGER REFERENCES services ON DELETE CASCADE,
        at INTEGER NOT NULL, depth INTEGER NOT NULL, PRIMARY KEY(service,at)) WITHOUT ROWID""")
    c.execute("""CREATE TABLE IF NOT EXISTS byparr_windows(
        incident INTEGER PRIMARY KEY REFERENCES incidents ON DELETE CASCADE,
        after_interval INTEGER NOT NULL, opening_interval INTEGER NOT NULL,
        closing_interval INTEGER)""")
    # Also runs when disabling a connection or temporarily rolling back.
    # Several scrapes can have the same timestamp, so record the actual key.
    c.execute("""CREATE TRIGGER IF NOT EXISTS close_byparr_window
        AFTER UPDATE OF closed ON incidents WHEN NEW.closed IS NOT NULL
        BEGIN UPDATE byparr_windows SET closing_interval=(SELECT max(id) FROM byparr_intervals)
        WHERE incident=NEW.id AND closing_interval IS NULL; END""")
    c.execute("CREATE INDEX IF NOT EXISTS byparr_period ON byparr_intervals(service,at)")
    c.execute("CREATE INDEX IF NOT EXISTS byparr_increases ON byparr_intervals(at,id) WHERE amount>0")


def prune(c, cutoff):
    c.execute("DELETE FROM byparr_intervals WHERE at<?", (cutoff,))
    c.execute("DELETE FROM byparr_queue WHERE at<?", (cutoff,))


def interrupt(c, sid):
    c.execute("DELETE FROM byparr_baseline WHERE service=?", (sid,))


def disable(c, sid):
    # Disabling closes the warning administratively. Keep historical totals
    # but do not open it again with evidence collected before re-enabling.
    interrupt(c, sid)
    c.execute("""INSERT OR REPLACE INTO byparr_disabled
                 SELECT ?, coalesce(max(id),0) FROM byparr_intervals""", (sid,))


def summary(c, sid, start, end):
    total, intervals = c.execute(
        """SELECT coalesce(sum(amount),0),count(*) FROM byparr_intervals
           WHERE service=? AND at>? AND at<=? AND start>=?""", (sid, start, end, start)).fetchone()
    return dict(observedTimeouts=total, intervals=intervals)


def observe(c, service, data, ts, failure, incident):
    """Count only measured increments fully inside (now - 900s, now].

    A gap, restart or decrease cannot establish a delta. Never forget verified
    intervals on either side of a break, but require full coverage for recovery.
    """
    sid = service["id"]
    metrics = data.get("byparr", {})
    current = metrics.get("requests", {}).get("408")
    created = data.pop("_created408", None)
    if not failure and "queue" in metrics:
        # A missing counter does not invalidate a directly observed depth.
        c.execute("""INSERT INTO byparr_queue VALUES(?,?,?) ON CONFLICT(service,at)
                     DO UPDATE SET depth=max(depth,excluded.depth)""", (sid, ts, metrics["queue"]))
    if failure or current is None:
        interrupt(c, sid)
        return
    prev = c.execute("SELECT * FROM byparr_baseline WHERE service=?", (sid,)).fetchone()
    since = ts
    if prev and 0 <= ts - prev["at"] <= MAX_INTERVAL and prev["created"] == created and current >= prev["counter"]:
        since = prev["since"]
        if ts != prev["at"] or current != prev["counter"]:
            c.execute("INSERT INTO byparr_intervals(service,start,at,amount) VALUES(?,?,?,?)",
                      (sid, prev["at"], ts, current - prev["counter"]))
    c.execute("INSERT OR REPLACE INTO byparr_baseline VALUES(?,?,?,?,?)",
              (sid, ts, since, current, created))
    cutoff = ts - WINDOW
    count, boundary = c.execute(
        """SELECT coalesce(sum(amount) FILTER(WHERE start>=?),0),
                  coalesce(sum(amount) FILTER(WHERE start<?),0)
           FROM byparr_intervals WHERE service=? AND at>? AND at<=?
           AND id > coalesce((SELECT last_interval FROM byparr_disabled WHERE service=?),0)""",
        (cutoff, cutoff, sid, cutoff, ts, sid)).fetchone()
    metrics.update(timeouts=count, complete=since <= cutoff and not boundary)
    if count >= 3:
        number = incident(c, service, WARNING, True, observed=ts,
                          reason=f"At least {count} HTTP 408 responses in the last 15 minutes.")
        # Remember the administrative boundary for this occurrence. A later
        # disable/re-enable must not change its historical set of increments.
        c.execute("""INSERT OR IGNORE INTO byparr_windows
                     SELECT ?,coalesce((SELECT last_interval FROM byparr_disabled WHERE service=?),0),
                     max(id),NULL FROM byparr_intervals""",
                  (number, sid))
    elif since <= cutoff and count + boundary < 3:
        incident(c, service, WARNING, False, observed=ts)
