"""Private, per-destination anomaly subscriptions and overlapping fixed warnings."""
import json

from . import byparr
from .anomaly_samples import PERIOD

PREFIX = "Anomaly: "

# Keep 0.5.0's strict rules JSON valid. A destination edit in the older
# application cannot transfer consent to a new endpoint. Current saves renew
# consent in the same transaction. A simple enable/disable preserves it.
SCHEMA = """
CREATE TABLE IF NOT EXISTS anomaly_subscriptions(
 destination INTEGER PRIMARY KEY REFERENCES destinations ON DELETE CASCADE, revision INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS reset_anomaly_route AFTER UPDATE OF config ON destinations
 BEGIN DELETE FROM anomaly_subscriptions WHERE destination=NEW.id AND revision!=NEW.revision; END;
CREATE TABLE IF NOT EXISTS anomaly_duplicates(
 incident INTEGER PRIMARY KEY REFERENCES incidents ON DELETE CASCADE,
 fixed INTEGER REFERENCES incidents ON DELETE SET NULL);
CREATE TABLE IF NOT EXISTS anomaly_forwarded(
 incident INTEGER REFERENCES incidents ON DELETE CASCADE,
 destination INTEGER REFERENCES destinations ON DELETE CASCADE,
 PRIMARY KEY(incident,destination)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS anomaly_outbox(
 delivery INTEGER PRIMARY KEY REFERENCES outbox ON DELETE CASCADE);
CREATE TRIGGER IF NOT EXISTS revoke_anomaly_delivery AFTER DELETE ON anomaly_subscriptions
 BEGIN
   UPDATE outbox SET cancelled=unixepoch(),cancelled_attempts=attempts,attempts=5,sending=0
    WHERE destination=OLD.destination AND id IN (SELECT delivery FROM anomaly_outbox)
      AND sent IS NULL AND cancelled IS NULL AND attempts<5;
 END;
"""


def install(c):
    # Older collectors count everything in visible_incidents in daily reports.
    # Leave that view safe even after rollback. Only the new UI and explicitly
    # opted-in reports use the full view.
    if not c.execute("""SELECT 1 FROM sqlite_master WHERE type='view' AND name='visible_incidents'
                         AND instr(sql,'monitored_incidents')>0""").fetchone():
        c.execute("DROP VIEW visible_incidents")
        c.execute("""CREATE VIEW visible_incidents AS SELECT * FROM monitored_incidents
                     WHERE code NOT GLOB 'Anomaly: *'""")


def subscribed(c, did):
    return bool(c.execute("SELECT 1 FROM anomaly_subscriptions WHERE destination=?", (did,)).fetchone())


def set_subscription(c, did, revision, enabled):
    if enabled:
        c.execute("""INSERT INTO anomaly_subscriptions VALUES(?,?) ON CONFLICT(destination)
                     DO UPDATE SET revision=excluded.revision""", (did, revision))
    else:
        c.execute("DELETE FROM anomaly_subscriptions WHERE destination=?", (did,))


def overlaps(c, sid, code, iid, stamp, affected):
    """Deduplicate only when the same observed 408 increment contributed to both."""
    signal = PREFIX + "Byparr success"
    if code == signal:
        existing = c.execute("SELECT id FROM incidents WHERE service=? AND code=? AND closed IS NULL",
                             (sid, byparr.WARNING)).fetchone()
        if not existing:
            return
        anomaly, fixed = iid, existing[0]
    elif code == byparr.WARNING:
        existing = c.execute("""SELECT i.id,a.data FROM incidents i JOIN anomaly_cases a ON i.id=a.incident
                                WHERE i.service=? AND i.code=? AND i.closed IS NULL""", (sid, signal)).fetchone()
        if not existing:
            return
        anomaly, fixed = existing[0], iid
        affected = json.loads(existing[1])["affected"]
    else:
        return
    # The five-minute success calculation excludes the delta from the
    # preceding bucket. An unrelated drop, even while open, must not swallow a
    # new fixed warning. Use each anomaly for at most one fixed occurrence.
    if not any(c.execute("""SELECT 1 FROM byparr_intervals WHERE service=? AND amount>0
                            AND start>=? AND at<? AND at<=? LIMIT 1""",
                         (sid, max(stamp-byparr.WINDOW, r["at"]), r["at"]+PERIOD, stamp)).fetchone()
               for r in affected if r["at"]+PERIOD > stamp-byparr.WINDOW):
        return
    if not c.execute("INSERT OR IGNORE INTO anomaly_duplicates VALUES(?,?)", (anomaly, fixed)).rowcount:
        return
    c.execute("""INSERT OR IGNORE INTO anomaly_forwarded SELECT ?,destination
                 FROM announced_alerts WHERE incident=?""", (fixed, anomaly))
    # A quiet or retrying anomaly may still be waiting when the fixed
    # threshold fires. Never dispatch that queued copy after the fixed alert.
    c.execute("""UPDATE outbox SET cancelled=unixepoch(),cancelled_attempts=attempts,attempts=5,sending=0
        WHERE occurrence IN (SELECT k.occurrence FROM incident_keys k
            JOIN anomaly_duplicates a ON k.incident=a.incident JOIN incidents i ON i.id=k.incident
            WHERE i.service=? AND i.closed IS NULL)
        AND sent IS NULL AND cancelled IS NULL AND attempts<5""", (sid,))


def accepted(c, item, stamp):
    # The fixed alert can be queued during the anomaly's HTTP request. The
    # per-channel worker serializes deliveries. Supersede only on acceptance.
    if not item["code"] or not item["code"].startswith(PREFIX):
        return
    row = c.execute("""SELECT d.fixed,k.occurrence FROM anomaly_duplicates d
        JOIN incident_keys a ON a.incident=d.incident JOIN incident_keys k ON k.incident=d.fixed
        WHERE a.occurrence=?""", (item["occurrence"],)).fetchone()
    if row:
        c.execute("INSERT OR IGNORE INTO anomaly_forwarded VALUES(?,?)", (row[0],item["destination"]))
        c.execute("""UPDATE outbox SET cancelled=?,cancelled_attempts=attempts,attempts=5
                     WHERE destination=? AND occurrence=? AND category='Alert' AND sending=0
                       AND sent IS NULL AND cancelled IS NULL AND attempts<5""",
                  (stamp, item["destination"], row[1]))


def forwarded(c, iid, did):
    return bool(c.execute("SELECT 1 FROM anomaly_forwarded WHERE incident=? AND destination=?", (iid, did)).fetchone())


def duplicate(c, iid):
    return bool(c.execute("SELECT 1 FROM anomaly_duplicates WHERE incident=?", (iid,)).fetchone())
