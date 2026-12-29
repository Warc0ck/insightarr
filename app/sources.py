"""Read-only clients. Never retain titles, file paths, peer addresses or API responses."""

import asyncio
import datetime as dt
import ipaddress
import re
import socket
from time import perf_counter_ns
from urllib.parse import urlsplit
import httpx
from . import VERSION, capabilities as caps, jellyfin
from .store import now
from .diagnostics import checks

SEARCH = ("Prowlarr", "Byparr")
MANAGERS = ("Sonarr", "Radarr", "Whisparr")
KINDS = (*MANAGERS, "qBittorrent", "Jellyfin", *SEARCH)
TITLE_KINDS = {"queue": MANAGERS, "history": MANAGERS, "playing": ("Jellyfin",), "torrents": ("qBittorrent",),
               "videos": ("Jellyfin",)}


class Invalid(Exception):
    pass


class IdentityChanged(Invalid):
    def __init__(self):
        super().__init__("Service identity changed")


def jellyfin_rows(items, host):
    """Do not combine a session or task from another server with this sample."""
    from . import videos
    secret = jellyfin.join_key()
    for row in records(items):
        for source in (row, row.get("NowPlayingItem") or {}):
            if source.get("ServerId") is not None and videos.server({"Id": source["ServerId"]}, secret) != host:
                raise IdentityChanged()
    return items


def validate_url_format(url):
    """Validate a stored base URL without requiring network access."""
    try:
        p = urlsplit(url)
        if (
            p.scheme not in ("http", "https")
            or not p.hostname
            or p.username is not None
            or p.query
            or p.fragment
            or "\\" in url
            or ".." in p.path
            or p.port == 0
            or not re.fullmatch(r"[a-zA-Z0-9._:/\[\]~-]+", url)
        ):
            raise Invalid(
                "Enter an HTTP(S) base URL without credentials or query parameters"
            )
        return p
    except (ValueError, TypeError):
        raise Invalid("Invalid address") from None


def validate_url(url):
    p = validate_url_format(url)
    try:
        for entry in socket.getaddrinfo(p.hostname, p.port or 443):
            ip = ipaddress.ip_address(entry[4][0])
            ip = getattr(ip, "ipv4_mapped", None) or ip
            if (
                ip.is_loopback
                or ip.is_link_local
                or ip.is_unspecified
                or ip.is_multicast
            ):
                raise Invalid(
                    "Use the service address, not a local or link-local address"
                )
    except (ValueError, OSError):
        raise Invalid("Invalid address or DNS failure") from None


def epoch(s):
    if not s:
        return None
    d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if d.year < 2000:
        return None
    return d.replace(tzinfo=d.tzinfo or dt.timezone.utc).timestamp()


def ref(v):
    v = str(v or "").lower()
    return v if re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", v) else ""


def safe_task(key, credential=""):
    return bool(isinstance(key, str) and key.strip() and re.fullmatch(r"[\w .()+-]{1,160}", key)
                and not re.search(r"api.?key|password|token|secret|[0-9a-f]{32}", key, re.I)
                and not (credential and credential.casefold() in key.casefold()))


def tasks(data, jelly=False, credential=""):
    items = []
    for t in data:
        if jelly:
            last = t.get("LastExecutionResult") or {}
            key = t.get("Key")
            # A localized or plugin-provided display name can contain a title.
            if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9._-]{0,159}", key):
                continue
            start, end = epoch(last.get("StartTimeUtc")), epoch(last.get("EndTimeUtc"))
            state, status = t.get("State"), last.get("Status", "Unknown")
            interval = next(
                (
                    v.get("IntervalTicks", 0) / 600000000
                    for v in t.get("Triggers", [])
                    if v.get("Type") == "IntervalTrigger"
                ),
                None,
            )
            nxt = None
        else:
            key = t["taskName"]
            start, end = epoch(t.get("lastStartTime")), epoch(t.get("lastExecution"))
            status, state, interval = "Observed", None, t.get("interval")
            nxt = epoch(t.get("nextExecution"))
        progress = t.get("CurrentProgressPercentage")
        if not isinstance(key, str) or not key or len(key) > 160:
            raise ValueError
        # Skip unsafe plugin labels without discarding the other tasks or RSS
        # timer. Store no URL, query string or echoed service credential.
        if not safe_task(key, credential):
            continue
        if interval is not None and (type(interval) not in (int, float) or not 0 <= interval < 2**63):
            raise ValueError
        if progress is not None and (type(progress) not in (int, float) or not 0 <= progress <= 100):
            raise ValueError
        items.append(
            dict(
                key=key,
                start=start,
                end=end,
                result=code(status),
                interval=interval,
                next=nxt,
                state=code(state) if state else None,
                progress=progress,
            )
        )
    return items


QUEUE = "queue?page=1&pageSize=100"
HISTORY = "history?page=1&pageSize=100&sortKey=date&sortDirection=descending"
DOWNLOADING = "torrents/info?filter=downloading&limit=250"
COMPLETED = "torrents/info?filter=completed&sort=completion_on&reverse=true&limit=100"


def history_boundary(page, events):
    """Return a possible hole's newest timestamp, zero for a full page, or None if unknown."""
    total = page.get("totalRecords")
    size = len(page["records"])
    if size != len(events) or any(not item["at"] for item in events):
        return None
    if type(total) is not int or total < size or page.get("page", 1) != 1:
        return None
    if any(a["at"] < b["at"] for a, b in zip(events, events[1:])):
        return None
    if size == total:
        return 0
    if size < 100:
        return None  # Short response despite more records being available.
    return int(min(item["at"] for item in events))


def command_matches(item, end):
    return (item.get("name") == "RssSync" and item.get("status") == "completed"
            and abs((epoch(item.get("ended")) or 0) - end) < 1)


def playing(sessions):
    return [
        s for s in sessions
        if s.get("NowPlayingItem") and not (s.get("PlayState") or {}).get("IsPaused")
    ]


def live_title(value, credential):
    # Untrusted name fields may contain a path, an echoed credential, or a
    # magnet's hash while metadata is pending. Never stringify nested payloads.
    if not isinstance(value, str) or not value.strip():
        return None
    if credential and credential.casefold() in value.casefold():
        return None
    if re.search(r"[/\\\x00-\x1f\x7f\ud800-\udfff]|[0-9a-f]{32}|magnet:\?|urn:btih:"
                 r"|\b(?:api[_. -]?key|password|token|secret|authorization)\s*[:=]|\bbearer\s+\S+",
                 value, re.I):
        return None
    return value[:512]


async def fetch(kind, url, key, prev=None, *, title_page=None, identity=None, title_refs=None, inventory=None):
    prev = prev or {}
    await asyncio.to_thread(validate_url, url)
    if title_page is not None and kind not in TITLE_KINDS.get(title_page, ()):
        raise Invalid("No titles available for this service")
    if kind == "Byparr":
        from . import byparr
        started = perf_counter_ns()
        data = await byparr.fetch(url, key)
        data["_latencyMs"] = round((perf_counter_ns() - started) / 1_000_000)
        return data
    headers = {"X-Api-Key": key}
    prefix = "/api/v1/" if kind == "Prowlarr" else "/api/v3/"
    if kind == "qBittorrent":
        headers, prefix = {"Authorization": "Bearer " + key}, "/api/v2/"
    elif kind == "Jellyfin":
        if not re.fullmatch(r"[a-zA-Z0-9._~-]+", key):
            raise Invalid("Invalid Jellyfin API key")
        headers = {
            "Authorization": (
                'MediaBrowser Client="Insightarr", Device="Collector", '
                f'DeviceId="insightarr", Version="{VERSION}", Token="{key}"'
            )
        }
        prefix = "/"
    async with httpx.AsyncClient(
        headers=headers,
        timeout=httpx.Timeout(7, read=20) if inventory is not None else 7,
        follow_redirects=False,
        trust_env=False,
        limits=httpx.Limits(max_connections=3),
    ) as client:

        async def read(route, text=False):
            endpoint = url.rstrip("/") + prefix + route
            if kind == "Prowlarr":
                from . import prowlarr
                return await prowlarr.read(client, endpoint)
            r = await client.get(endpoint)
            if r.status_code in (401, 403):
                raise Invalid("Authentication failed")
            if r.status_code != 200:
                raise Invalid(f"HTTP {r.status_code} from service")
            if inventory is not None:
                return await asyncio.to_thread(r.json)
            return r.text.strip() if text else r.json()

        # Return ephemeral labels only to the authenticated title endpoint.
        if title_page == "videos":
            from . import videos
            return await videos.titles(read, *title_refs, key)
        if title_page == "playing":
            from . import videos
            if not identity or videos.server(await read("System/Info")) != identity:
                raise IdentityChanged()
            sessions = jellyfin_rows(await read("Sessions"), identity)
            if videos.server(await read("System/Info")) != identity:
                raise IdentityChanged()
            names = (s["NowPlayingItem"].get("Name") for s in playing(sessions))
            return [title for name in names if (title := live_title(name, key))]
        if title_page == "torrents":
            return await torrent_titles(read, title_refs, key)

        # Time the existing status read alone. A full collector cycle includes
        # several concurrent requests and may skip cached optional checks.
        started = perf_counter_ns()
        if kind == "Jellyfin":
            from . import videos
            info = await read("System/Info")
            host = videos.server(info)
            if not host or identity and host != identity:
                raise IdentityChanged()
            version = info["Version"]
            if inventory is not None:
                batch = await videos.inventory(read, info, inventory)
                if videos.server(await read("System/Info")) != host:
                    raise IdentityChanged()
                return batch
        elif kind == "qBittorrent":
            version = await read("app/version", True)
        else:
            info = await read("system/status")
            if info["appName"].casefold() != kind.casefold():
                raise Invalid("Unexpected application type")
            if title_page is not None:
                from . import recovery
                if identity is not None and recovery.identity(info, url) != identity:
                    raise Invalid("Service identity changed")
                route, field = {"history": (HISTORY, "sourceTitle"), "queue": (QUEUE, "title")}[title_page]
                items = records((await read(route))["records"])
                labels = {}
                for row in items:
                    ref = str(integer(row["id"]))
                    title = live_title(row.get(field), key)
                    # Conflicting records must stay anonymous, even if a later record repeats.
                    labels[ref] = title if labels.get(ref, title) == title else None
                return {ref: title for ref, title in labels.items() if title}
            version = info["version"]
        latency_ms = round((perf_counter_ns() - started) / 1_000_000)
        if not isinstance(version, str) or len(version) > 48 or not re.fullmatch(
                r"v?[0-9]+(?:[.][0-9]+){1,3}[-.+a-zA-Z0-9_]*", version):
            raise Invalid("Invalid service version")
        report = caps.Report(kind, version)

        async def check(feature, route, parse):
            # Reject a malformed panel as a unit. Independent panels still work.
            try:
                result = parse(await read(route))
            except IdentityChanged:
                raise
            except Invalid as exc:
                report.record(feature, caps.failure(str(exc)))
            except (httpx.RequestError, ValueError, TypeError, KeyError, AttributeError,
                    OverflowError, TimeoutError):
                report.record(feature, caps.UNAVAILABLE)
            else:
                report.record(feature)
                return result

        if kind == "Jellyfin":
            scheduled, sessions = await asyncio.gather(
                check("tasks", "ScheduledTasks", lambda rows: tasks(jellyfin_rows(rows, host), True, key)),
                check("playback", "Sessions", lambda rows: jellyfin.playback(jellyfin_rows(rows, host))),
            )
            if videos.server(await read("System/Info")) != host:
                raise IdentityChanged()
            data = sessions or {}
            data["_identity"] = host
            if scheduled is not None:
                data["tasks"] = scheduled
            report.dependent("scans", "tasks",
                             any(t["key"] == "RefreshLibrary" for t in scheduled or []),
                             "No RefreshLibrary task was reported.")
            report.dependent("trickplay", "tasks",
                             any(t["key"] == "RefreshTrickplayImages" for t in scheduled or []),
                             "No RefreshTrickplayImages task was reported.")
            report.record("trickplayLog", caps.UNCONFIGURED,
                          "Optional. Only the background collector checks an instance's read-only log.")
        elif kind == "qBittorrent":
            data = await transfers(check, report)
        elif kind == "Prowlarr":
            from . import prowlarr, recovery
            data = await prowlarr.fetch(check, prev, key)
            data["_identity"] = recovery.identity(info, url)
        else:
            data = await arr(check, report, read, prev, key)
            from . import recovery
            data["_identity"] = recovery.identity(info, url)

        states = {row["status"] for k, row in report.rows.items() if k != "status"}
        if caps.DENIED in states and caps.SUPPORTED not in states:
            # Some deployments expose the version without authenticating.
            raise Invalid("Authentication failed")
        data["_latencyMs"] = latency_ms
        return report.finish(data)


def records(items):
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ValueError
    return items


def integer(value, minimum=0):
    if type(value) is not int or not minimum <= value < 2**63:
        raise ValueError
    return value


def code(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]{0,80}", value):
        raise ValueError
    return value


def torrent_ids(item):
    return {ref(item.get(k)) for k in ("hash", "infohash_v1", "infohash_v2")} - {"", "0"*40, "0"*64}


async def torrent_titles(read, refs, credential):
    if not refs:
        return {}
    # Match the observed aliases, never list positions. A hybrid can appear in both
    # lists while completing. Suppress conflicting or non-unique matches.
    matches = {}
    pages = await asyncio.gather(read(DOWNLOADING), read(COMPLETED), return_exceptions=True)
    for page in pages:
        if isinstance(page, Exception):
            continue
        for item in records(page):
            targets = {refs[h] for h in torrent_ids(item) if h in refs}
            name = live_title(item.get("name"), credential)
            for target in targets:
                matches[target] = name if len(targets) == 1 and target not in matches else None
    return {target: name for target, name in matches.items() if name}


def _counter(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def torrent_rows(items):
    rows = []
    for t in records(items):
        ids = torrent_ids(t)
        progress = t["progress"]
        if not ids or type(progress) not in (int, float) or not 0 <= progress <= 1:
            raise ValueError
        rows.append((ids, dict(progress=progress, status=code(t["state"]),
                               speed=integer(t["dlspeed"]),
                               added=_counter(t.get("added_on")),
                               bytesDone=_counter(t.get("completed")),
                               _size=_counter(t.get("size")),
                               eta=integer(t["eta"], -1) if t.get("eta") is not None else None,
                               finished=integer(t["completion_on"], -1)
                               if t.get("completion_on") is not None else None)))
    return rows


def rates(stats):
    connection = stats.get("connection_status")
    return dict(down=integer(stats["dl_info_speed"]), up=integer(stats["up_info_speed"]),
                connection=code(connection) if connection else None,
                counters=(stats.get("dl_info_data"), stats.get("up_info_data")))


async def transfers(check, report):
    data, downloads, completed = await asyncio.gather(
        check("speeds", "transfer/info", rates),
        check("downloads", DOWNLOADING, torrent_rows),
        check("completed", COMPLETED, torrent_rows),
    )
    data = data or {}
    pair = data.pop("counters", None)
    if pair and all(type(n) is int and 0 <= n < 2**63 for n in pair):
        data["counters"] = pair
        report.record("counters")
    elif pair and pair != (None, None):
        report.record("counters", caps.UNAVAILABLE, "Session byte counters are incomplete or invalid.")
    else:
        report.dependent("counters", "speeds", False, "The service did not report session byte counters.")
    data["_downloadingTruncated"] = downloads is None or len(downloads) >= 250
    if downloads is not None:
        data["active"] = len(downloads)
    # A hybrid torrent can have several matching hashes. Store one ordinal per
    # observation so the dashboard can de-duplicate without disclosing any hash.
    entries = {}
    for source, rows in (("Downloading", downloads), ("Completed", completed)):
        for ids, item in rows or []:
            existing = next((entries[k] for k in ids if k in entries), None)
            if existing is None:
                existing = dict(_item=len(entries))
            existing.update(item, source=source)
            for k in ids:
                entries[k] = existing
    if downloads is not None or completed is not None:
        data.update(torrents=entries, truncated=len(downloads or []) >= 250 or len(completed or []) >= 100)
    return data


def queue_rows(page):
    items = records(page["records"])
    total = integer(page["totalRecords"], len(items))
    if not items and total:
        raise ValueError
    rows = []
    for item in items:
        size = item.get("size") or 0
        left = item.get("sizeleft") or 0
        if not all(type(v) in (int, float) and 0 <= v < 2**63 for v in (size, left)):
            raise ValueError
        rows.append(dict(
            id=integer(item["id"]), ref=ref(item.get("downloadId")), added=epoch(item.get("added")),
            status=code(item.get("trackedDownloadState") or item.get("status") or "Unknown"),
            warning=item.get("trackedDownloadStatus") in ("warning", "error"),
            downloadState=code(item.get("status") or "Unknown"),
            progress=1 - left / size if size and item.get("sizeleft") is not None else None,
        ))
    return dict(queue=rows, total=total, truncated=total > len(rows))


IMPORT_EVENTS = ("downloadfolderimported", "moviefileimported", "episodefileimported")


def history_rows(page):
    from . import journey
    events = [dict(id=integer(e["id"]), at=epoch(e["date"]), action=code(e["eventType"]),
                   ref=ref(e.get("downloadId"))) for e in records(page["records"])]
    for event, raw in zip(events, page["records"]):
        journey.event_fields(event, raw)
        detail = raw.get("data")
        if event["action"].casefold() in IMPORT_EVENTS:
            event["match"] = jellyfin.path_key(detail.get("importedPath")) if isinstance(detail, dict) else None
    return dict(events=events, _historyBoundary=history_boundary(page, events))


async def arr(check, report, read, prev, credential=""):
    scheduled, queue, events = await asyncio.gather(
        check("tasks", "system/task", lambda rows: tasks(records(rows), credential=credential)),
        check("queue", QUEUE, queue_rows),
        check("history", HISTORY, history_rows),
    )
    data = {**(queue or {}), **(events or {"_historyBoundary": None})}
    if scheduled is not None:
        data["tasks"] = scheduled
    timer = next((t for t in scheduled or [] if t["key"] == "RssSync"), {})
    report.dependent("rss", "tasks", timer.get("interval") is not None,
                     "No RSS Sync timer was reported. Check task settings in the service.")
    stamp = now()
    cached = {row["id"]: row for row in prev.get("capabilities", {}).get("features", [])}
    slow = ("missing", "cutoff", "health")
    if (prev.get("version") == report.version and prev.get("checksAt")
            and 0 <= stamp - prev["checksAt"] < 300
            and all(key in prev and key in cached for key in slow)):
        for key in slow:
            data[key] = prev[key]
            report.rows[key] = cached[key]
        data.update(checksAt=prev["checksAt"], countsAt=prev["countsAt"])
    else:
        def count(page):
            return integer(page["totalRecords"])

        missing, cutoff, health = await asyncio.gather(
            check("missing", "wanted/missing?page=1&pageSize=1", count),
            check("cutoff", "wanted/cutoff?page=1&pageSize=1", count),
            check("health", "health", checks),
        )
        if missing is not None:
            data["missing"] = missing
        if cutoff is not None:
            data["cutoff"] = cutoff
        if health is not None:
            data.update(healthChecks=health, health=len(health))
        data.update(countsAt=stamp, checksAt=stamp)

    success = prev.get("rssSuccess")
    end = timer.get("end")
    previous = next((t for t in prev.get("tasks", []) if t["key"] == "RssSync"), {})
    from . import imports
    confirm = bool(end and end != previous.get("end"))
    commands = await imports.collect(read, data, prev, stamp, confirm=confirm)
    if confirm:
        try:
            if any(command_matches(item, end) for item in commands):
                success = end
        except (Invalid, ValueError, TimeoutError, httpx.HTTPError, TypeError, AttributeError):
            pass  # Optional evidence. A task timestamp alone cannot prove success.
    data["rssSuccess"] = success
    return data


async def probe(*args, identity=None):
    try:
        return await asyncio.wait_for(fetch(*args, identity=identity), timeout=24)
    except Invalid:
        raise
    except (httpx.TimeoutException, TimeoutError):
        raise Invalid("Connection timed out") from None
    except httpx.RequestError:
        raise Invalid("Connection or TLS failed") from None
    except Exception:
        raise Invalid("Unexpected API response") from None
