"""Disposable historical rehearsal fixtures. Synthetic dates, instances and interruptions only."""
import datetime as dt
import json

from app import rss, store


# 16:00 local time. No blackout occurs during the preceding 12 hours.
WINDOW_START = int(dt.datetime(2025, 1, 15, 14, tzinfo=dt.timezone.utc).timestamp())
MISSED = WINDOW_START - 11 * 3600 + 5 * 60
TIMEOUTS = [(2, MISSED-12, MISSED-4, MISSED+8)]
for hour, service in enumerate((1,2,4,1,2,4,1,2,4,1), 1):
    at = WINDOW_START - hour * 3600 + 7 * 60
    TIMEOUTS.append((service, at-12, at-4, at+8))
ORIGINAL = {"1": 30, "2": 15, "4": 30}
FALLBACK = {"1": 45, "2": 45, "4": 75}


def replay(*, outages=False):
    """Only for a new disposable database. Do not copy any production credentials."""
    assert not store.DB.exists()
    store.init()
    with store.db() as c:
        store.put(c, "operating_mode", "scheduling")
    gaps = TIMEOUTS if outages else []
    start = WINDOW_START - 12 * 3600 - 69
    finish = WINDOW_START
    with store.db() as c:
        rules = []
        for sid, kind in zip((1, 2, 4), rss.DEFAULTS):
            snap = json.dumps({"tasks": [{"key":"RssSync","interval":ORIGINAL[str(sid)]}]})
            c.execute("""INSERT INTO services(id,kind,name,revision,enabled,snapshot,success)
                         VALUES(?,?,?,'fixture',1,?,?)""", (sid,kind,kind,snap,start))
            rules.append(rss.Rule(service=sid,minutes=rss.DEFAULTS[kind]))
    with store.db() as c:
        rss.save(c,rss.Settings(enabled=True,windows="01:55-02:15",version="",rules=rules),start)
        plan = rss.read(c)
        for sid, last, opened, closed in gaps:
            c.execute("INSERT INTO gaps VALUES(?,?,?)",(sid,last,closed))
            incident = c.execute("""INSERT INTO incidents(service,code,opened,closed)
                VALUES(?,'Service unavailable',?,?)""", (sid,opened,closed)).lastrowid
            c.execute("""INSERT INTO incident_details(incident,severity,reason,last_seen)
                VALUES(?,'error','Connection timed out',?)""", (incident,opened))
    for _, due, _ in rss.slots(plan,start,finish):
        with store.db() as c:
            c.execute("UPDATE services SET success=?,error=NULL",(due,))
            for sid, last, opened, closed in gaps:
                if opened <= due < closed:
                    c.execute("UPDATE services SET success=?,error='Connection timed out' WHERE id=?",(last,sid))
        rss.tick(due)
    with store.db() as c:
        c.execute("UPDATE services SET success=?",(finish,))
    rss.tick(finish)
    return plan
