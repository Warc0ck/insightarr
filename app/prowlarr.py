"""Read-only API v1 search observations. Discard queries, URLs, credentials and raw errors."""
import asyncio
import json
import re

from . import journey
from .sources import Invalid, epoch, integer, records, validate_url_format
from .store import db, now

PAGE_LIMIT = 5
HISTORY = "history?page={}&pageSize=100&sortKey=date&sortDirection=descending"
ORIGINS = ("Radarr", "Sonarr", "Whisparr")
MAX_BYTES = 4 * 1024 * 1024


async def read(client, endpoint):
    async with client.stream("GET", endpoint, headers={"Accept-Encoding": "identity"}) as response:
        if response.status_code in (401, 403):
            raise Invalid("Authentication failed")
        if response.status_code != 200:
            raise Invalid(f"HTTP {response.status_code} from service")
        body = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=16384):
            if len(body) + len(chunk) > MAX_BYTES:
                raise Invalid("Prowlarr response too large")
            body.extend(chunk)
    return json.loads(body)


def timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", value):
        raise ValueError
    result = epoch(value)
    if result is None:
        raise ValueError
    return result


def indexers(rows, key):
    names = {}
    for row in records(rows):
        index = integer(row["id"], 1)
        if index in names:
            raise ValueError
        name = row.get("name")
        # Never retain indexer fields, URL strings, credentials or long opaque identifiers.
        if (not isinstance(name, str) or not re.fullmatch(r"[\w .()+-]{1,64}", name)
                or not name.strip() or (key and key.casefold() in name.casefold())
                or re.search(r"[a-z0-9]{24}|api.?key|password|token|secret", name, re.I)):
            name = f"Indexer #{index}"
        enabled = row.get("enable")
        names[index] = (name.strip(), enabled if isinstance(enabled, bool) else None)
    return names


def blocks(rows):
    # /indexerstatus lists blocked providers. A failed response is distinct
    # from a valid, empty list. Do not infer access from the enable flag.
    result = {}
    for row in records(rows):
        index = integer(row["indexerId"], 1)
        until = row.get("disabledTill")
        if index in result:
            raise ValueError
        # Null is allowed in the resource schema but cannot confirm a block
        # deadline. Leave only this indexer's status unknown.
        result[index] = timestamp(until) if until is not None else None
    return result


def availability(names, blocked, stamp):
    for index, (name, enabled) in names.items():
        until = (blocked or {}).get(index)
        state = "Unknown"
        if enabled is False:
            state = "Disabled"
        elif until and until > stamp:
            state = "Blocked"
        elif enabled and blocked is not None and (index not in blocked or until is not None):
            state = "Available"
        yield dict(id=index, name=name, state=state, blockedUntil=until if state == "Blocked" else None)


def origin(fields, instances):
    # Source usually identifies a client family, not a particular installation.
    # Host is untrusted. Only keep a unique matching local service ID.
    source = str(fields.get("source") or "").strip().casefold()
    if source == "prowlarr":
        return "Prowlarr", None
    kind = next((k for k in ORIGINS if re.match(k.lower() + r"(?:$|[ ._(/-])", source)), None)
    if not kind:
        return "Unknown", None
    host = str(fields.get("host") or "").strip().casefold()
    name = str(fields.get("instancename") or source).strip().casefold()
    candidates = [(sid, label, address) for sid, k, label, address in instances if k == kind]
    labels = {sid for sid, label, _ in candidates if name != kind.lower() and label == name}
    hosts = {sid for sid, _, address in candidates if host and address == host}
    matches = labels & hosts if labels and hosts else labels or hosts
    return kind, next(iter(matches)) if len(matches) == 1 else None


def category(success, fields):
    if success is True:
        return "None"
    if success is None:
        return "Unknown"
    status = str(fields.get("statuscode") or fields.get("httpstatuscode") or "")
    if status in ("408", "504"):
        return "Timeout"
    if status in ("401", "403"):
        return "Authentication"
    if status == "429":
        return "Rate limit"
    if re.fullmatch("[45][0-9]{2}", status):
        return "HTTP " + status[0] + "xx"
    # Stock API v1 often omits the reason entirely. Never store free text.
    reason = str(fields.get("errorcategory") or fields.get("errortype") or "").casefold()
    return {"timeout": "Timeout", "authentication": "Authentication", "network": "Network",
            "ratelimit": "Rate limit", "dns": "DNS", "tls": "TLS"}.get(reason, "Unknown")


def query(row, instances):
    event = row["eventType"]
    if event not in ("indexerQuery", "indexerRss"):
        return None  # Grabs, auth and info requests are not queries.
    fields = row.get("data")
    if fields is not None and not isinstance(fields, dict):
        raise ValueError
    fields = {k.casefold(): v for k, v in (fields or {}).items()}
    family, sid = origin(fields, instances)
    search = "RSS" if event == "indexerRss" else "Unknown"
    # A query type such as tvsearch or movie cannot establish manual intent.
    if event == "indexerQuery" and (
            any(str(fields.get(k)).casefold() in ("manual", "interactive")
                for k in ("searchtype", "querytype"))
            or str(fields.get("interactive")).casefold() in ("true", "1")):
        search = "Manual"
    ok = row.get("successful")
    if type(ok) is not bool:
        ok = None
    elapsed = str(fields.get("elapsedtime"))
    ms = None
    if (re.fullmatch("[0-9]{1,9}", elapsed)
            and str(fields.get("cached", "0")).casefold() in ("0", "false")):
        ms = int(elapsed)
    return (integer(row["indexerId"], 1), family, sid, search, ok, ms, category(ok, fields),
            journey.download_key(fields.get("downloadid")) if sid else None)


def page_data(page, number, instances):
    items = records(page["records"])
    total = integer(page["totalRecords"], len(items))
    if (page.get("page", number) != number or len(items) > 100 or
            (not items and total and number == 1)):
        raise ValueError
    page_rows = []
    for row in items:
        at = timestamp(row["date"])
        if at > now() + 90:
            raise ValueError
        page_rows.append((integer(row["id"], 1), int(at), query(row, instances)))
    if any(a[1] < b[1] for a, b in zip(page_rows, page_rows[1:])):
        raise ValueError
    return total, page_rows


async def history(check, previous):
    instances = []
    with db() as c:
        for r in c.execute("SELECT id,kind,name,url FROM services"):
            if r["kind"] not in ORIGINS:
                continue
            try:
                host = validate_url_format(r["url"]).hostname
            except Invalid:
                continue  # Older versions could save an invalid disabled connection.
            instances.append((r["id"], r["kind"], r["name"].casefold(), host))
    seen = {}
    head = previous.get("_historyHead")
    boundary = None
    for number in range(1, PAGE_LIMIT + 1):
        page = await check("history", HISTORY.format(number),
                           lambda value: page_data(value, number, instances))
        if page is None:
            # Preserve the last successful cursor for a retry of the missing page.
            boundary = None
            break
        total, items = page
        if not items and total:
            boundary = None
            break
        for remote, at, result in items:
            seen.setdefault(remote, (at, result))
        if len(seen) >= total or (head and head[0] in seen and seen[head[0]][0] == head[1]
                                  and items[-1][1] < head[1]):
            boundary = 0
            break
        boundary = items[-1][1]
    result = {"_queries": [(remote, at, *values[:-1]) for remote, (at, values) in seen.items() if values],
              "_queryLinks": [(remote, at, values[-1]) for remote, (at, values) in seen.items()
                              if values and values[-1]],
              "_historyBoundary": boundary}
    if seen and boundary is not None:
        first = next(iter(seen))
        head = [first, seen[first][0]]
    if head:
        result["_historyHead"] = head
    return result


async def fetch(check, previous, key):
    names, blocked, data = await asyncio.gather(
        check("indexers", "indexer", lambda rows: indexers(rows, key)),
        check("blocks", "indexerstatus", blocks),
        history(check, previous),
    )
    panel = data["prowlarr"] = {}
    if names is not None:
        panel["indexers"] = list(availability(names, blocked, now()))
    return data


def observe(c, sid, data, stamp):
    c.executemany("""INSERT INTO prowlarr_queries
                  (service,remote,at,indexer,source,origin,kind,success,elapsed,category)
                  VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(service,remote) DO NOTHING""",
                  ((sid, *row) for row in data.pop("_queries", [])
                   if stamp - 90 * 86400 <= row[1] <= stamp + 90))
    for remote, at, key in data.pop("_queryLinks", []):
        c.execute("""INSERT OR IGNORE INTO journey_queries
                     SELECT service,remote,? FROM prowlarr_queries
                     WHERE service=? AND remote=? AND at=? AND origin IS NOT NULL""",
                  (key, sid, remote, at))


def summary(c, sid, start, stamp, saved):
    panel = saved.get("prowlarr", {})
    names = {r["id"]: r["name"] for r in panel.get("indexers", [])}
    panel["historyLimited"] = bool(c.execute(
        """SELECT 1 FROM coverage_minutes WHERE service=?1 AND minute BETWEEN ?2 AND ?4
           AND (history_boundary BETWEEN ?3 AND ?4 OR unknown_page BETWEEN ?3 AND ?4
                OR failed BETWEEN ?3 AND ?4) LIMIT 1""", (sid, start//60*60, start, stamp)).fetchone())
    rows = c.execute(
        """SELECT q.indexer AS indexerId, q.kind AS type, q.category,
                  CASE WHEN s.id IS NOT NULL THEN s.name
                       WHEN q.origin IS NOT NULL THEN q.source||' · Removed #'||q.origin
                       WHEN q.source IN ('Prowlarr','Unknown') THEN q.source
                       ELSE q.source||' · Unknown instance' END AS source,
                  count(*) FILTER(WHERE q.success=1) AS success,
                  count(*) FILTER(WHERE q.success=0) AS failed,
                  count(*) FILTER(WHERE q.success IS NULL) AS unknown,
                  round(avg(q.elapsed),1) AS averageMs
            FROM prowlarr_queries q LEFT JOIN services s ON q.origin=s.id
            WHERE q.service=? AND q.at BETWEEN ? AND ?
            GROUP BY q.indexer,q.source,q.origin,q.kind,q.category
            ORDER BY q.indexer,source,q.kind,q.category""", (sid, start, stamp))
    return dict(queries=[dict(row, indexer=names.get(row["indexerId"], f'Indexer #{row["indexerId"]}'))
                         for row in rows])
