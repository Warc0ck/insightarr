"""One shared acknowledgement and one personal dismissal per observed warning.

An evidence ID identifies a particular attempt, even if a queue number is reused.
Group actions retain their original meaning for reports and older readers.
"""
from typing import Literal

from fastapi import HTTPException
from pydantic import Field

from . import alert_actions, notification_rules as rules


# Owner 0 is shared acknowledgement. Positive owners are browser accounts.
SCHEMA = """
CREATE TABLE IF NOT EXISTS journey_marks(
 evidence INTEGER NOT NULL REFERENCES incident_journeys ON DELETE CASCADE,
 owner INTEGER NOT NULL CHECK(owner>=0), marked INTEGER NOT NULL,
 PRIMARY KEY(evidence,owner)) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS clear_journey_marks AFTER DELETE ON accounts
 BEGIN DELETE FROM journey_marks WHERE owner=OLD.id; END;
-- Only a derived aggregate write suppresses these triggers. A write made by
-- an older application during rollback remains a real whole-group action.
CREATE TABLE IF NOT EXISTS journey_sync(incident INTEGER PRIMARY KEY);
"""
for table, uid, field in (("alert_actions", "0", "acknowledged"),
                          ("incident_dismissals", "1", "dismissed"),
                          ("dismissals", "NEW.owner", "dismissed")):
    for event in ("INSERT", "UPDATE", "DELETE"):
        row = "OLD" if event == "DELETE" else "NEW"
        owner_id = uid.replace("NEW", row)
        changed = f"AND NEW.{field} IS NOT OLD.{field}" if event == "UPDATE" else ""
        ids = f"SELECT id FROM incident_journeys WHERE incident={row}.incident AND active=1"
        apply = "" if event == "DELETE" else f"""
            INSERT INTO journey_marks SELECT id,{owner_id},NEW.{field}
                FROM incident_journeys WHERE incident=NEW.incident AND active=1 AND NEW.{field} IS NOT NULL;"""
        SCHEMA += f"""
        CREATE TRIGGER IF NOT EXISTS journey_{table}_{event} AFTER {event} ON {table}
        WHEN NOT EXISTS(SELECT 1 FROM journey_sync WHERE incident={row}.incident) {changed}
        BEGIN
            DELETE FROM journey_marks WHERE owner={owner_id} AND evidence IN ({ids});
            {apply}
        END;
        """


def install(c, first):
    # On first migration seed only attempts already known at action time.
    if first:
        c.execute("""INSERT OR IGNORE INTO journey_marks
            SELECT j.id,m.owner,m.marked FROM incident_journeys j
            JOIN incidents i ON i.id=j.incident JOIN (
                SELECT incident,0 owner,acknowledged marked FROM alert_actions WHERE acknowledged IS NOT NULL
                UNION ALL SELECT incident,1,dismissed FROM incident_dismissals
                UNION ALL SELECT incident,owner,dismissed FROM dismissals
            ) m ON m.incident=i.id WHERE j.active AND i.closed IS NULL AND j.captured<=m.marked""")
    # The old image can add or retire attempts without recomputing aggregates.
    for iid, in c.execute("""SELECT DISTINCT i.id FROM incidents i JOIN incident_journeys j
                             ON j.incident=i.id WHERE i.closed IS NULL AND j.active=1""").fetchall():
        sync(c, iid, startup=True)


def owner():
    from . import users
    return (users.current() or {"id": 1})["id"]


class Change(rules.Input):
    evidence: rules.ServiceId
    revision: str = Field(max_length=128)
    action: Literal["acknowledge", "unacknowledge", "dismiss", "restore"]


def sync(c, iid, uid=None, *, startup=False):
    """Update aggregates on a membership change or a single action. Preserve snoozes."""
    count = c.execute("SELECT count(*) FROM main.incident_journeys WHERE incident=? AND active=1",
                      (iid,)).fetchone()[0]
    if not count:
        return
    complete = dict(c.execute("""SELECT m.owner,max(m.marked) FROM main.incident_journeys j
        JOIN journey_marks m ON m.evidence=j.id WHERE j.incident=? AND j.active=1
        AND (? IS NULL OR m.owner=?) GROUP BY m.owner HAVING count(*)=?""", (iid, uid, uid, count)))
    if startup:
        previous = dict(c.execute("""SELECT 0,acknowledged FROM alert_actions WHERE incident=?1
              AND acknowledged IS NOT NULL UNION ALL SELECT 1,dismissed FROM incident_dismissals
              WHERE incident=?1 UNION ALL SELECT owner,dismissed FROM dismissals WHERE incident=?1""", (iid,)))
        if previous == complete:
            return
    # Called under the same write transaction as the item or membership
    # change. SQLite rolls the guard back with the update on any exception.
    c.execute("INSERT INTO journey_sync VALUES(?)", (iid,))
    if uid is None or uid == 0:
        c.execute("""INSERT INTO alert_actions(incident,acknowledged,version) VALUES(?,?,1)
                     ON CONFLICT(incident) DO UPDATE SET version=version+1,acknowledged=excluded.acknowledged""",
                  (iid, complete.pop(0, None)))
    if uid is None or uid == 1:
        c.execute("DELETE FROM main.incident_dismissals WHERE incident=?", (iid,))
        if 1 in complete:
            c.execute("INSERT INTO main.incident_dismissals VALUES(?,?)", (iid, complete.pop(1)))
    if uid is None or uid > 1:
        c.execute("DELETE FROM dismissals WHERE incident=? AND (? IS NULL OR owner=?)", (iid, uid, uid))
        c.executemany("INSERT INTO dismissals VALUES(?,?,?)",
                      ((account, iid, when) for account, when in complete.items()))
    c.execute("DELETE FROM journey_sync WHERE incident=?", (iid,))


def controls(c, service=None, incident=None):
    """Project only identifiers and marks from open, scoped incidents. Never select stored evidence."""
    for r in c.execute("""SELECT i.service,i.code,i.id AS incident,k.occurrence,a.version,i.closed,
            j.id AS evidence,j.item,m.marked AS acknowledged,d.marked AS dismissed
        FROM monitored_incidents i JOIN incident_keys k ON k.incident=i.id
        JOIN main.incident_journeys j ON j.incident=i.id AND j.active=1
        LEFT JOIN alert_actions a ON a.incident=i.id
        LEFT JOIN journey_marks m ON m.evidence=j.id AND m.owner=0
        LEFT JOIN journey_marks d ON d.evidence=j.id AND d.owner=?
        WHERE i.closed IS NULL AND (? IS NULL OR i.service=?) AND (? IS NULL OR i.id=?)""",
                       (owner(), service, service, incident, incident)):
        version = f"{alert_actions.revision(r)}.{r['evidence']}.{r['dismissed'] or 0}"
        yield r["service"], r["item"], dict(code=r["code"], incident=r["incident"], evidence=r["evidence"],
                                            revision=version, acknowledged=r["acknowledged"], dismissed=r["dismissed"])


def change(c, iid, body, stamp):
    from . import access, users
    shared = body.action in ("acknowledge", "unacknowledge")
    if shared and access.restricted() and "acknowledge" not in users.current()["permissions"]:
        raise HTTPException(403, "Acknowledgement permission required.")
    alert_actions.lookup(c, iid)
    control = next((v for _, _, v in controls(c, incident=iid) if v["evidence"] == body.evidence), None)
    if not control or control["revision"] != body.revision:
        raise HTTPException(409, "This download warning changed. Refresh and try again.")
    uid = 0 if shared else owner()
    if body.action in ("acknowledge", "dismiss"):
        c.execute("INSERT OR REPLACE INTO journey_marks VALUES(?,?,?)", (body.evidence, uid, stamp))
    else:
        c.execute("DELETE FROM journey_marks WHERE evidence=? AND owner=?", (body.evidence, uid))
    sync(c, iid, uid)
    return {"ok": True}


def needs_attention(controls):
    return any(v["acknowledged"] is None and v["dismissed"] is None for v in controls)
