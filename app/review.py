"""Review retained observations in *arrival* order, including late upstream events.

The index contains only source keys. Repeated polls of the same completed task
keep its original sequence. It is maintained in the writer's transaction, even
on rollback to an older application. No polling, snapshots or titles on read.
"""
import json
import re
import uuid

from . import store
from .sources import MANAGERS

SKIPPED = "('Blackout','Missed','Blocked','Unavailable','Paused')"
SOURCES = {
    # table, numeric key, text key, eligibility, event time, safe description
    "timeouts": ("byparr_intervals", "id", "''", "amount > 0", "r.at", "r.amount||' HTTP 408'"),
    "trickplay": ("jelly_jobs", "id", "''", "1", "r.end", "'Trickplay · '||r.result||' · '||r.source"),
    "runs": ("runs", "start", "task", "1", "r.end", "r.task||' · '||r.result"),
    "events": ("events", "0", "remote", "1", "r.at", "r.action"),
    "skipped": ("rss_slots", "due", "''", f"outcome IN {SKIPPED}", "r.due", "r.outcome"),
    "gaps": ("gaps", "rowid", "CAST(until AS TEXT)", "1", "r.at", "'Collection resumed'"),
    "opened": ("incidents", "id", "''", "1", "r.opened", "r.code"),
    "recovered": ("incidents", "id", "''", "closed IS NOT NULL", "r.closed", "r.code"),
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS review_index(
 seq INTEGER PRIMARY KEY AUTOINCREMENT, service INTEGER REFERENCES services ON DELETE CASCADE,
 kind TEXT NOT NULL, num REAL NOT NULL, label TEXT NOT NULL,
 UNIQUE(service,kind,num,label));
CREATE INDEX IF NOT EXISTS review_range ON review_index(kind,seq);
"""


def expression(expr, prefix):
    if expr in ("0", "''", "1"):
        return expr
    if expr.startswith("CAST"):
        return f"CAST({prefix}.until AS TEXT)"
    return prefix + "." + expr


def install(c):
    # Start recording on first upgrade. An old upstream timestamp cannot tell us
    # when the collector first learned about it.
    if not store.get(c, "review_started"):
        store.put(c, "review_started", str(store.now()))
    if not store.get(c, "review_namespace"):
        store.put(c, "review_namespace", uuid.uuid4().hex)
    for kind, (table, num, label, test, _, _) in SOURCES.items():
        def key(prefix):
            return (f"service={prefix}.service AND kind='{kind}' AND "
                    f"num={expression(num, prefix)} AND label={expression(label, prefix)}")
        changes = ["INSERT"]
        if kind == "skipped":
            changes.append("UPDATE OF outcome")
        if kind == "recovered":
            changes.append("UPDATE OF closed")
        enabled = ("AND EXISTS(SELECT 1 FROM services WHERE id=NEW.service AND enabled=1)"
                   if kind == "recovered" else "")
        for action in changes:
            c.execute(f"""CREATE TRIGGER IF NOT EXISTS track_{kind}_{action.split()[0]}
                AFTER {action} ON {table} WHEN {expression(test, 'NEW')} {enabled}
                AND NOT EXISTS(SELECT 1 FROM review_index WHERE {key('NEW')})
                BEGIN
                  INSERT INTO review_index(service,kind,num,label)
                  VALUES(NEW.service,'{kind}',{expression(num, 'NEW')},{expression(label, 'NEW')});
                END""")
        c.execute(f"""CREATE TRIGGER IF NOT EXISTS forget_{kind} AFTER DELETE ON {table}
            BEGIN DELETE FROM review_index WHERE {key('OLD')}; END""")
    c.execute("""CREATE TRIGGER IF NOT EXISTS review_expired AFTER DELETE ON review_index
        BEGIN INSERT INTO settings(k,v) VALUES('review_expired',CAST(OLD.seq AS TEXT))
        ON CONFLICT(k) DO UPDATE SET v=excluded.v WHERE CAST(v AS INTEGER)<OLD.seq; END""")


def latest(c, stamp):
    from . import access
    if access.restricted():
        # Allocate positions only for visible rows. Global sequence gaps would
        # otherwise reveal the number of events on inaccessible instances.
        from . import users
        uid=int(users.current()["id"])
        c.execute("""INSERT INTO review_positions(owner,source,position)
            SELECT :owner,seq,row_number() OVER (ORDER BY seq) + max(
                coalesce((SELECT max(position) FROM review_positions WHERE owner=:owner),0),
                coalesce((SELECT expired FROM review_retention WHERE owner=:owner),0))
            FROM review_index i WHERE NOT EXISTS(
                SELECT 1 FROM review_positions WHERE owner=:owner AND source=i.seq)""",{"owner":uid})
        c.execute(f"""CREATE TEMP VIEW scoped_review AS SELECT p.position AS seq,i.service,i.kind,i.num,i.label
                    FROM review_index i JOIN review_positions p ON p.source=i.seq WHERE p.owner={uid}""")
        last=c.execute("""SELECT max(coalesce((SELECT max(position) FROM review_positions WHERE owner=?),0),
                         coalesce((SELECT expired FROM review_retention WHERE owner=?),0))""",(uid,uid)).fetchone()[0]
        return dict(seq=last,at=stamp)
    row = c.execute("SELECT seq FROM sqlite_sequence WHERE name='review_index'").fetchone()
    return dict(seq=row[0] if row else 0, at=stamp)


def shared(c):
    return json.loads(store.get(c, "review_shared", "null"))


def mark(c, through, stamp):
    current = shared(c)
    if through["seq"] > latest(c, stamp)["seq"] or through["at"] > stamp:
        raise ValueError("Invalid review period")
    if current and (current["seq"] > through["seq"] or current["at"] > through["at"]):
        raise ValueError("A newer period was reviewed on another device. Refresh the summary.")
    store.put(c, "review_shared", json.dumps(through))
    return through


def event_reference(kind, remote):
    # Match History's canonical event ID without exposing arbitrary legacy labels.
    # Keep it as text so the browser never rounds a 64-bit identifier.
    if (kind in MANAGERS and isinstance(remote, str)
            and re.fullmatch(r"0|[1-9][0-9]{0,18}", remote) and int(remote) < 2**63):
        return {"remote": remote}
    return {}


def report(c, start, through, offset=0):
    first = start["seq"] if start else 0
    end = through["seq"]
    if first > end:
        raise ValueError("Checkpoint is ahead of available history")
    # Retain exact endpoints when another browser reviews, or new events arrive.
    from . import access, users
    index = "scoped_review" if access.restricted() else "review_index"
    selects = []
    for kind, (table, num, label, _, at, detail) in SOURCES.items():
        if table == "incidents":
            table = "monitored_incidents"
        when = ""
        if kind == "recovered":
            when = """AND NOT EXISTS(SELECT 1 FROM incident_details d
                      WHERE d.incident=r.id AND d.split=1)"""
        category = "i.kind"
        if kind == "skipped":
            # Only Managed decisions have an execution record. Dry Run and
            # Recovery cannot establish that an actual start was skipped.
            category = """CASE WHEN EXISTS(SELECT 1 FROM rss_execution e
                WHERE e.service=r.service AND e.due=r.due) THEN i.kind ELSE 'otherRss' END"""
        remote = "r.remote" if kind == "events" else "NULL"
        selects.append(f"""SELECT i.seq,{category} AS kind,i.service,{at} AS at,{detail} AS detail,{remote} AS remote
                FROM {index} i JOIN {table} r ON r.service=i.service
                AND {expression(num, 'r')}=i.num AND {expression(label, 'r')}=i.label
                WHERE i.kind='{kind}' AND i.seq>:first AND i.seq<=:end {when}""")
    source = "WITH changes AS (" + " UNION ALL ".join(selects) + ") "
    params = dict(first=first, end=end, offset=offset)
    counts = dict.fromkeys(SOURCES, 0)
    counts["otherRss"] = 0
    counts.update(c.execute(source+"SELECT kind,count(*) FROM changes GROUP BY kind", params))
    # One row may describe several observed timeouts. Pagination counts rows.
    total = sum(counts.values())
    if counts["timeouts"]:
        counts["timeouts"] = c.execute(f"""SELECT sum(r.amount) FROM {index} i
            JOIN byparr_intervals r ON r.id=i.num AND r.service=i.service
            WHERE i.kind='timeouts' AND i.seq>? AND i.seq<=?""", (first, end)).fetchone()[0]
    rows = []
    for row in c.execute(source+"""SELECT x.*,s.name,s.kind AS service_kind
                                  FROM changes x JOIN services s ON s.id=x.service
                                  ORDER BY seq DESC LIMIT 100 OFFSET :offset""", params):
        item = dict(row)
        item.update(event_reference(item.pop("service_kind"), item.pop("remote")))
        rows.append(item)
    started = int(store.get(c, "review_started", "0"))
    unresolved = c.execute("SELECT count(*) FROM monitored_incidents WHERE closed IS NULL").fetchone()[0]
    if access.restricted():
        expired=c.execute("SELECT coalesce(max(expired),0) FROM review_retention WHERE owner=?",
                          (users.current()["id"],)).fetchone()[0]
    else:
        expired=int(store.get(c,"review_expired","0"))
    return {"from":start, "through":through, "started":started, "counts":counts,
            "unresolved":unresolved, "rows":rows, "total":total,
            "truncated":expired > first or bool(start and start["at"] < started)}
