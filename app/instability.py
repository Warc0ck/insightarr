"""Group notifications while preserving each collection interruption for RSS and history."""

OUTAGE = "Service unavailable"
WARNING = "Unstable connection"
WINDOW = 15 * 60
STABLE = 10 * 60
STALE = 90
LIMIT = 100

VISIBLE = """NOT EXISTS (SELECT 1 FROM connection_breaks b
                         WHERE b.incident=i.id AND b.hidden=1)"""

# The previous release writes the same service checks and individual incidents.
# Keep tracking those observations if that image temporarily owns this volume.
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS connection_windows(
 incident INTEGER PRIMARY KEY REFERENCES incidents ON DELETE CASCADE,
 checked INTEGER NOT NULL, stable INTEGER, disabled INTEGER NOT NULL DEFAULT 0,
 retired INTEGER NOT NULL DEFAULT 0, prior_down INTEGER NOT NULL DEFAULT 0,
 prior_unknown INTEGER NOT NULL DEFAULT 0, first INTEGER);
CREATE TABLE IF NOT EXISTS connection_breaks(
 incident INTEGER PRIMARY KEY REFERENCES incidents ON DELETE CASCADE,
 episode INTEGER REFERENCES connection_windows ON DELETE CASCADE,
 checked INTEGER NOT NULL, downtime INTEGER NOT NULL DEFAULT 0,
 unknown INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0,
 eligible INTEGER NOT NULL DEFAULT 1, disabled INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS connection_members ON connection_breaks(episode,incident);
CREATE INDEX IF NOT EXISTS connection_starts ON incidents(service,opened)
 WHERE code='{OUTAGE}';
CREATE TABLE IF NOT EXISTS administrative_closures(
 incident INTEGER PRIMARY KEY REFERENCES incidents ON DELETE CASCADE);
CREATE TRIGGER IF NOT EXISTS disabled_incident AFTER UPDATE OF closed ON incidents
 WHEN OLD.closed IS NULL AND NEW.closed IS NOT NULL AND
      EXISTS(SELECT 1 FROM services WHERE id=NEW.service AND enabled=0)
 BEGIN
   INSERT OR IGNORE INTO administrative_closures VALUES(NEW.id);
 END;
CREATE VIEW IF NOT EXISTS monitored_incidents AS
 SELECT i.*, CASE WHEN a.incident IS NULL THEN i.closed END AS resolved_at
 FROM incidents i LEFT JOIN administrative_closures a ON a.incident=i.id WHERE {VISIBLE};
CREATE VIEW IF NOT EXISTS visible_incidents AS
 SELECT * FROM monitored_incidents WHERE code NOT GLOB 'Anomaly: *';

-- An interruption may already be open during the initial upgrade. Earlier
-- checks lack interval evidence. Preserve its identity and original delivery.
INSERT OR IGNORE INTO connection_breaks(incident,checked,unknown)
 SELECT i.id,coalesce(s.checked,i.opened),max(0,coalesce(s.checked,i.opened)-i.opened)
 FROM incidents i JOIN services s ON s.id=i.service
 WHERE i.code='{OUTAGE}' AND i.closed IS NULL;

CREATE TRIGGER IF NOT EXISTS connection_interrupted AFTER INSERT ON incidents
 WHEN NEW.code='{OUTAGE}' AND NEW.closed IS NULL
 BEGIN
   INSERT INTO connection_breaks(incident,episode,checked,hidden)
     SELECT NEW.id,g.id,NEW.opened,g.id IS NOT NULL FROM (SELECT 1)
     LEFT JOIN incidents g ON g.service=NEW.service AND g.code='{WARNING}' AND g.closed IS NULL;
 END;
-- Attach both observations before the first grouped message is rendered.
-- The original, already resolved alert remains visible in its own right.
CREATE TRIGGER IF NOT EXISTS connection_grouped AFTER INSERT ON incidents
 WHEN NEW.code='{WARNING}' AND NEW.closed IS NULL
 BEGIN
   INSERT INTO connection_windows(incident,checked) VALUES(NEW.id,NEW.opened);
   UPDATE connection_breaks SET episode=NEW.id,
     hidden=(SELECT closed IS NULL FROM incidents WHERE id=connection_breaks.incident)
     WHERE episode IS NULL AND eligible=1 AND incident IN
       (SELECT id FROM incidents WHERE service=NEW.service AND code='{OUTAGE}'
        AND opened>NEW.opened-{WINDOW} AND opened<=NEW.opened);
 END;
CREATE TRIGGER IF NOT EXISTS connection_sample AFTER UPDATE OF checked ON services
 WHEN NEW.checked IS NOT NULL AND NEW.enabled=1
 BEGIN
   UPDATE connection_breaks SET
     downtime=downtime+CASE WHEN NEW.checked-checked BETWEEN 0 AND {STALE-1}
                            THEN NEW.checked-checked ELSE 0 END,
     unknown=unknown+CASE WHEN NEW.checked-checked>={STALE} THEN NEW.checked-checked ELSE 0 END,
     checked=NEW.checked
     WHERE incident=(SELECT id FROM incidents WHERE service=NEW.id AND code='{OUTAGE}' AND closed IS NULL);
   UPDATE connection_windows SET
     stable=CASE WHEN NEW.error IS NOT NULL THEN NULL
                 WHEN stable IS NULL OR NEW.checked-checked NOT BETWEEN 0 AND {STALE-1}
                      OR OLD.checked IS NULL THEN NEW.checked ELSE stable END,
     checked=NEW.checked
     WHERE incident=(SELECT id FROM incidents WHERE service=NEW.id AND code='{WARNING}' AND closed IS NULL);
 END;
CREATE TRIGGER IF NOT EXISTS connection_disabled AFTER UPDATE OF enabled ON services
 WHEN NEW.enabled=0
 BEGIN
   UPDATE connection_breaks SET eligible=0,
     disabled=(SELECT closed IS NULL FROM incidents WHERE id=connection_breaks.incident)
     WHERE incident IN (SELECT id FROM incidents WHERE service=NEW.id AND code='{OUTAGE}')
       AND (episode IS NULL OR incident IN (SELECT id FROM incidents WHERE closed IS NULL));
   UPDATE connection_windows SET disabled=1,stable=NULL
     WHERE incident=(SELECT id FROM incidents WHERE service=NEW.id AND code='{WARNING}' AND closed IS NULL);
 END;
-- A long-running episode can outlive individual transitions under retention.
CREATE TRIGGER IF NOT EXISTS connection_retired BEFORE DELETE ON incidents
 WHEN OLD.code='{OUTAGE}'
 BEGIN
   UPDATE connection_windows SET retired=retired+1,first=min(coalesce(first,OLD.opened),OLD.opened),
     prior_down=prior_down+(SELECT downtime FROM connection_breaks WHERE incident=OLD.id),
     prior_unknown=prior_unknown+(SELECT unknown FROM connection_breaks WHERE incident=OLD.id)
     WHERE incident=(SELECT episode FROM connection_breaks WHERE incident=OLD.id);
 END;
"""


def observe(c, service, stamp, error, incident):
    """Run after recording services.checked and before the collector's failure gate."""
    sid = service["id"]
    active = dict(c.execute("""SELECT code,id FROM incidents WHERE service=? AND code IN (?,?)
                               AND closed IS NULL""", (sid, OUTAGE, WARNING)))
    raw, group = active.get(OUTAGE), active.get(WARNING)
    if not (error or raw or group):
        return
    opening = bool(error and not raw and not group and c.execute(
        """SELECT 1 FROM incidents i JOIN connection_breaks b ON b.incident=i.id
           WHERE i.service=? AND i.code=? AND i.opened>? AND i.closed<=?
             AND b.episode IS NULL AND b.eligible=1 LIMIT 1""",
        (sid, OUTAGE, stamp-WINDOW, stamp)).fetchone())
    grouped = opening or bool(group)
    if raw or error:
        iid = incident(c, service, OUTAGE, bool(error), observed=stamp,
                       severity="error", reason=error or "", silent=grouped)
        if grouped and bool(raw) != bool(error):
            # A silent child skips the ordinary event hook, not the measurement.
            from . import operations
            operations.record(c, "offline" if error else "online", sid, iid or raw, stamp=stamp)
    if grouped and error:
        incident(c, service, WARNING, True, observed=stamp, severity="error",
                 reason="Repeated collection interruptions. Recovery requires 10 minutes of successful checks.")
    elif group:
        stable = c.execute("SELECT stable FROM connection_windows WHERE incident=?", (group,)).fetchone()[0]
        if stable is not None and stamp - stable >= STABLE:
            incident(c, service, WARNING, False, observed=stamp)


def summary(c, iid, stamp):
    row = c.execute("""SELECT w.*,i.closed FROM connection_windows w
                       JOIN incidents i ON i.id=w.incident WHERE w.incident=?""", (iid,)).fetchone()
    if not row:
        return None
    if row["disabled"]:
        state = "Disabled"
    elif row["closed"] is not None:
        state = "Recovered"
    elif not 0 <= stamp - row["checked"] < STALE:
        state = "Stale"
    elif row["stable"] is None:
        state = "Disconnected"
    else:
        state = "Stabilizing"
    count, start, down, unknown = c.execute(
        """SELECT count(*),min(i.opened),coalesce(sum(b.downtime),0),coalesce(sum(b.unknown),0)
           FROM connection_breaks b JOIN incidents i ON i.id=b.incident WHERE b.episode=?""",
        (iid,)).fetchone()
    transitions = [dict(r) for r in c.execute(
        """SELECT i.opened,CASE WHEN NOT b.disabled THEN i.closed END AS closed
           FROM connection_breaks b JOIN incidents i ON i.id=b.incident
           WHERE b.episode=? ORDER BY b.incident DESC LIMIT ?""", (iid, LIMIT))]
    count += row["retired"]
    return dict(count=count, downtime=down+row["prior_down"], unknown=unknown+row["prior_unknown"],
                state=state, start=row["first"] if row["first"] is not None else start,
                end=row["checked"], stableSince=None if state == "Stale" else row["stable"],
                transitions=transitions[::-1], truncated=count > len(transitions))


def describe(c, iid, stamp):
    from .messages import elapsed, local
    item = summary(c, iid, stamp)
    if not item or not item["count"]:
        return ""
    dates = [local(item[k]).strftime("%d %b %Y %H:%M:%S %Z") for k in ("start", "end")]
    text = (f"{item['state']} · {item['count']} interruptions · "
            f"{elapsed(item['downtime'])} observed downtime · {dates[0]} – {dates[1]}")
    if item["unknown"]:
        text += f" · {elapsed(item['unknown'])} without observations excluded"
    return text
