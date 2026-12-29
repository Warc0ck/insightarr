"""Optional *arr command spans. An import event alone is a point in time."""
import asyncio

import httpx

from . import journey
from .sources import Invalid, epoch, IMPORT_EVENTS as EVENTS

TASKS = ("DownloadedMoviesScan", "DownloadedEpisodesScan", "ManualImport")
SEARCH = ("MoviesSearch", "MovieSearch", "EpisodeSearch", "EpisodesSearch")


def command_link(item, stamp):
    """Keep only typed identifiers and timings, never a command body or its path."""
    if not isinstance(item, dict):
        return
    name = item.get("name")
    if name not in TASKS + SEARCH:
        return
    status = item.get("status")
    if status not in ("started", "running", "completed", "failed"):
        return
    try:
        a = epoch(item.get("started"))
        b = epoch(item.get("ended")) if status in ("completed", "failed") else None
    except (TypeError, ValueError, AttributeError, OverflowError):
        return
    if not a or not stamp-90*86400 <= a <= stamp+1:
        return
    if status in ("completed", "failed") and not (b and a <= b <= stamp+1):
        return
    body = item.get("body")
    if not isinstance(body, dict):
        return
    ref = journey.download_key(body.get("downloadId"))
    kind = "Search" if name in SEARCH else "Import"
    if ref:
        yield (kind, ref, a, b, status)
    elif kind == "Search":
        field = "movieId" if name.startswith("Movie") else "episodeId"
        ids = body.get(field + "s", [body.get(field)])
        if isinstance(ids, list):
            for value in ids[:100]:
                key = journey.media_key(field, value)
                if key:
                    yield (kind, key, a, b, status)


async def collect(read, data, prev, stamp, *, confirm=False):
    # Command history is short-lived. Probe on an import or after a minute,
    # independent of RSS confirmation. Never retain command bodies or messages.
    last = prev.get("importCheck", 0)
    head = next((e["id"] for e in data.get("events", [])
                 if e["action"].casefold() in EVENTS), None)
    data["importHead"] = head
    if not confirm and head == prev.get("importHead") and last and 0 <= stamp - last < 60:
        data["importCheck"] = last
        return []
    data["importCheck"] = stamp
    spans = []
    try:
        commands = await asyncio.wait_for(read("command"), timeout=2)
        if not isinstance(commands, list):
            return []
        data["_journeyCommands"] = [link for row in commands[:1000]
                                    for link in command_link(row, stamp)]
        for item in commands[:1000]:
            if (not isinstance(item, dict) or item.get("name") not in TASKS
                    or item.get("status") != "completed"):
                continue
            try:
                a, b = epoch(item.get("started")), epoch(item.get("ended"))
            except (TypeError, ValueError, AttributeError, OverflowError):
                continue
            if a and b and stamp-90*86400 <= a <= b <= stamp+1:
                spans.append((item["name"], a, b))
    except (Invalid, TimeoutError, ValueError, httpx.HTTPError):
        return []
    data["_importRuns"] = spans
    return commands


def save(c, service, data, stamp):
    c.executemany("INSERT OR IGNORE INTO import_runs VALUES (?,?,?,?)",
                  ((service, *span) for span in data.pop("_importRuns", [])
                   if span[2] >= stamp-90*86400))
