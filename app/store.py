"""Single-process SQLite store. Only derived, privacy-filtered events are persisted."""

import fcntl
import os
import tempfile
import hashlib
import secrets
import sqlite3
import time
from contextlib import contextmanager, closing
from pathlib import Path
from cryptography.fernet import Fernet

from . import anomalies, anomaly_routes, coverage, jellyfin, journey, videos, alert_actions, instability, performance, history

ROOT = Path(os.getenv("INSIGHTARR_CONFIG", "/config"))
DB = ROOT / "insightarr.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS services(
 id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, name TEXT UNIQUE COLLATE NOCASE,
 url TEXT, token TEXT, enabled INTEGER, revision TEXT,
 snapshot TEXT DEFAULT '{}', checked INTEGER, success INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS runs(
 service INTEGER REFERENCES services ON DELETE CASCADE,
 task TEXT, start REAL, end REAL, result TEXT, PRIMARY KEY(service,task,start));
CREATE INDEX IF NOT EXISTS runs_end ON runs(end);
CREATE TABLE IF NOT EXISTS rss_slots(
 service INTEGER REFERENCES services ON DELETE CASCADE, due INTEGER NOT NULL,
 seen INTEGER NOT NULL, plan TEXT NOT NULL, outcome TEXT NOT NULL,
 PRIMARY KEY(service,due));
CREATE INDEX IF NOT EXISTS rss_due ON rss_slots(due);
CREATE TABLE IF NOT EXISTS rss_confirmations(
 service INTEGER, due INTEGER, observed INTEGER NOT NULL,
 PRIMARY KEY(service,due),
 FOREIGN KEY(service,due) REFERENCES rss_slots(service,due) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS samples(
 service INTEGER REFERENCES services ON DELETE CASCADE,
 at INTEGER, down INTEGER, up INTEGER, active INTEGER, PRIMARY KEY(service,at));
CREATE TABLE IF NOT EXISTS transfer_counters(
 service INTEGER NOT NULL, at INTEGER NOT NULL,
 downloaded INTEGER NOT NULL, uploaded INTEGER NOT NULL,
 PRIMARY KEY(service,at),
 FOREIGN KEY(service,at) REFERENCES samples(service,at) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS events(
 service INTEGER REFERENCES services ON DELETE CASCADE,
 remote TEXT, at INTEGER, action TEXT, ref TEXT, PRIMARY KEY(service,remote));
CREATE INDEX IF NOT EXISTS event_time ON events(at);
CREATE TABLE IF NOT EXISTS prowlarr_queries(
 service INTEGER REFERENCES services ON DELETE CASCADE,
 remote INTEGER NOT NULL, at INTEGER NOT NULL, indexer INTEGER NOT NULL,
 source TEXT NOT NULL, origin INTEGER, kind TEXT NOT NULL,
 success INTEGER, elapsed INTEGER, category TEXT NOT NULL,
 PRIMARY KEY(service,remote)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS prowlarr_period ON prowlarr_queries(service,at);
CREATE INDEX IF NOT EXISTS prowlarr_time ON prowlarr_queries(at);
CREATE TABLE IF NOT EXISTS incidents(
 id INTEGER PRIMARY KEY, service INTEGER REFERENCES services ON DELETE CASCADE,
 code TEXT, opened INTEGER, closed INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS active ON incidents(service,code) WHERE closed IS NULL;
CREATE TABLE IF NOT EXISTS incident_dismissals(
 incident INTEGER PRIMARY KEY REFERENCES incidents(id) ON DELETE CASCADE,
 dismissed INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS incident_journeys(
 id INTEGER PRIMARY KEY AUTOINCREMENT, incident INTEGER NOT NULL REFERENCES incidents ON DELETE CASCADE,
 item INTEGER NOT NULL, token TEXT, evidence TEXT NOT NULL, captured INTEGER NOT NULL, active INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS journey_incident ON incident_journeys(incident,active,item);
CREATE UNIQUE INDEX IF NOT EXISTS journey_active ON incident_journeys(incident,item) WHERE active=1;
CREATE TABLE IF NOT EXISTS incident_details(
 incident INTEGER PRIMARY KEY REFERENCES incidents(id) ON DELETE CASCADE,
 severity TEXT NOT NULL, reason TEXT NOT NULL, last_seen INTEGER,
 split INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS destinations(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE COLLATE NOCASE NOT NULL,
 kind TEXT NOT NULL, config TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
 alerts INTEGER NOT NULL DEFAULT 1, recoveries INTEGER NOT NULL DEFAULT 1,
 daily INTEGER NOT NULL DEFAULT 0, last_day TEXT, revision INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS incident_keys(
 incident INTEGER PRIMARY KEY REFERENCES incidents ON DELETE CASCADE,
 occurrence TEXT NOT NULL DEFAULT (lower(hex(randomblob(16)))) UNIQUE);
CREATE TRIGGER IF NOT EXISTS incident_key AFTER INSERT ON incidents
 BEGIN INSERT INTO incident_keys(incident) VALUES(NEW.id); END;
CREATE TABLE IF NOT EXISTS incident_routing(
 incident INTEGER PRIMARY KEY REFERENCES incidents ON DELETE CASCADE,
 peak TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS routed_alerts(
 incident INTEGER REFERENCES incidents ON DELETE CASCADE,
 destination INTEGER REFERENCES destinations ON DELETE CASCADE,
 PRIMARY KEY(incident,destination)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS announced_alerts(
 incident INTEGER REFERENCES incidents ON DELETE CASCADE,
 destination INTEGER REFERENCES destinations ON DELETE CASCADE,
 PRIMARY KEY(incident,destination)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS outbox(
 id INTEGER PRIMARY KEY, msg TEXT, attempts INTEGER DEFAULT 0, due INTEGER, sent INTEGER);
CREATE TABLE IF NOT EXISTS gaps(
 service INTEGER REFERENCES services ON DELETE CASCADE, at INTEGER, until INTEGER);


CREATE TABLE IF NOT EXISTS operations(
 id INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL, severity TEXT NOT NULL,
 component TEXT NOT NULL, service INTEGER, incident INTEGER, message TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS operations_time ON operations(at);
CREATE TABLE IF NOT EXISTS service_identity(
 service INTEGER PRIMARY KEY REFERENCES services ON DELETE CASCADE, fingerprint TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS service_links(
 source INTEGER REFERENCES services ON DELETE CASCADE,
 target INTEGER REFERENCES services ON DELETE CASCADE,
 mode TEXT NOT NULL, updated INTEGER NOT NULL, revision TEXT NOT NULL,
 PRIMARY KEY(source,target));

CREATE TABLE IF NOT EXISTS import_runs(
 service INTEGER REFERENCES services ON DELETE CASCADE,
 task TEXT, start REAL, end REAL, PRIMARY KEY(service,task,start));
""" + coverage.SCHEMA + jellyfin.SCHEMA + journey.SCHEMA + videos.SCHEMA + alert_actions.SCHEMA + instability.SCHEMA
SCHEMA += performance.SCHEMA + history.SCHEMA + anomalies.SCHEMA + anomaly_routes.SCHEMA


SCHEMA += """
CREATE TABLE IF NOT EXISTS report_schedules(
 id INTEGER PRIMARY KEY AUTOINCREMENT, destination INTEGER NOT NULL REFERENCES destinations ON DELETE CASCADE,
 revision INTEGER NOT NULL DEFAULT 1, title BLOB NOT NULL, options TEXT NOT NULL,
 legacy INTEGER NOT NULL DEFAULT 0, effective INTEGER NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS daily_schedule ON report_schedules(destination) WHERE legacy=1;
CREATE INDEX IF NOT EXISTS scheduled_destination ON report_schedules(destination);
CREATE TABLE IF NOT EXISTS report_occurrences(
 schedule INTEGER NOT NULL REFERENCES report_schedules ON DELETE CASCADE,
 slot INTEGER NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
 status TEXT NOT NULL, at INTEGER NOT NULL, delivery INTEGER UNIQUE REFERENCES outbox ON DELETE SET NULL,
 PRIMARY KEY(schedule,start,end), UNIQUE(schedule,slot));
CREATE INDEX IF NOT EXISTS recent_reports ON report_occurrences(at);
"""
for op in ("INSERT","UPDATE","DELETE"):
    SCHEMA += f"""CREATE TRIGGER IF NOT EXISTS dirty_report_{op} AFTER {op} ON report_schedules
    BEGIN INSERT OR IGNORE INTO config_dirty VALUES(1); END;
    """


@contextmanager
def db():
    with closing(sqlite3.connect(DB, timeout=8)) as c:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        from . import access
        access.scope(c)
        with c:
            yield c
            if c.in_transaction and c.total_changes and not access.restricted():
                history.capture(c)


PERSONAL = {"review_shared","overview_panels","overview_layout","privacy_version",
            "show_titles","saved_views_060","filters","view_selectors_093","filter_selectors_093"}


def get(c, key, fallback=""):
    from . import users
    account = users.current()
    if account and account["id"]!=1 and key in PERSONAL:
        r=c.execute("SELECT v FROM personal WHERE owner=? AND k=?",(account["id"],key)).fetchone()
        return r[0] if r else fallback
    r = c.execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
    return r[0] if r else fallback


def put(c, key, value):
    from . import users
    account = users.current()
    if account and account["id"]!=1 and key in PERSONAL:
        c.execute("INSERT OR REPLACE INTO personal VALUES(?,?,?)",(account["id"],key,value))
        return
    c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, value))


def crypto():
    return Fernet((ROOT / "secret.key").read_bytes())


def now():
    return int(time.time())


def migrate_channels(c):
    # Keep the original encrypted blob and its pending deliveries together.
    if "destination" not in {r[1] for r in c.execute("PRAGMA table_info(outbox)")}:
        c.execute("ALTER TABLE outbox ADD COLUMN destination INTEGER")
        c.execute("ALTER TABLE outbox ADD COLUMN category TEXT DEFAULT 'Legacy'")
    if get(c, "dest"):
        channel = get(c, "channel")
        did = c.execute(
            """INSERT INTO destinations(name,kind,config,daily,last_day)
               VALUES(?,?,?,?,?)""",
            (channel, channel, get(c, "dest"), int(get(c,"daily") == "1"), get(c,"day")),
        ).lastrowid
        c.execute("UPDATE outbox SET destination=? WHERE destination IS NULL", (did,))
        c.execute("DELETE FROM settings WHERE k IN ('dest','channel','daily','day')")
    # Additive columns keep the encrypted configuration and pending 0.2.1 text intact.
    for table, columns in (
        ("destinations", {"rules":"TEXT NOT NULL DEFAULT '{}'",
                          "message_format":"TEXT NOT NULL DEFAULT 'Standard'",
                          "include_links":"INTEGER NOT NULL DEFAULT 0"}),
        ("outbox", {"sending":"INTEGER NOT NULL DEFAULT 0", "held_until":"INTEGER", "group_until":"INTEGER",
                    "reminder":"INTEGER NOT NULL DEFAULT 0", "rules_applied":"INTEGER NOT NULL DEFAULT 0", "occurrence":"TEXT",
                    "incident_id":"INTEGER", "cancelled":"INTEGER", "cancelled_attempts":"INTEGER", "message_format":"TEXT", "service_id":"INTEGER",
                    "include_links":"INTEGER NOT NULL DEFAULT 0"}),
    ):
        existing = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        for name, spec in columns.items():
            if name not in existing:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {spec}")
    from . import reports
    c.execute("""CREATE TRIGGER IF NOT EXISTS cancel_report_status AFTER UPDATE OF cancelled ON outbox
        WHEN NEW.cancelled IS NOT NULL AND NEW.category IN ('Daily','Report')
        BEGIN UPDATE report_occurrences SET status='Cancelled',at=NEW.cancelled WHERE delivery=NEW.id; END""")
    reports.recover(c)
    c.execute("UPDATE outbox SET sending=0 WHERE sending=1")
    c.execute("CREATE INDEX IF NOT EXISTS pending_route ON outbox(destination,id) WHERE sent IS NULL")
    # Earlier releases cannot interpret instance restrictions. A legacy writer
    # must never turn a restricted subscription into a global subscription.
    c.execute("""CREATE TRIGGER IF NOT EXISTS protect_scoped_routes BEFORE INSERT ON outbox
                 WHEN NEW.rules_applied=0 AND (EXISTS(
                     SELECT 1 FROM destinations WHERE id=NEW.destination AND rules!='{}')
                     OR EXISTS(SELECT 1 FROM connection_breaks WHERE incident=NEW.incident_id AND hidden=1)
                     OR EXISTS(SELECT 1 FROM alert_actions WHERE incident=NEW.incident_id AND snoozed_until>NEW.due)
                     OR EXISTS(SELECT 1 FROM notification_windows WHERE removed IS NULL
                               AND (once_end IS NULL OR once_end>NEW.due)
                               AND NEW.service_id IN (SELECT value FROM json_each(services))))
                 BEGIN SELECT RAISE(IGNORE); END""")
    c.execute("INSERT OR IGNORE INTO incident_keys(incident) SELECT id FROM incidents")
    # Link only identifiable pending legacy deliveries. Later deletion can
    # free an incident number but cannot transfer this key to another event.
    c.execute("""UPDATE outbox AS o SET occurrence=(
                     SELECT k.occurrence FROM incident_keys k JOIN incidents i ON i.id=k.incident
                     WHERE k.incident=o.incident_id AND i.service=o.service_id AND o.due>=i.opened)
                 WHERE o.rules_applied=0 AND o.occurrence IS NULL AND o.incident_id IS NOT NULL
                 AND o.sent IS NULL AND o.cancelled IS NULL AND o.attempts<5""")
    # Preserve the one-alert-per-destination rule for open pre-upgrade occurrences.
    c.execute("""INSERT OR IGNORE INTO routed_alerts
                 SELECT i.id,d.id FROM outbox o JOIN destinations d ON d.id=o.destination
                 JOIN incidents i ON i.id=o.incident_id AND i.service=o.service_id
                 JOIN incident_keys k ON k.incident=i.id
                 WHERE i.closed IS NULL AND o.category='Alert' AND o.due>=i.opened
                 AND (o.occurrence=k.occurrence OR (o.occurrence IS NULL AND o.rules_applied=0))""")
    c.execute("""INSERT OR IGNORE INTO announced_alerts
                 SELECT i.id,d.id FROM outbox o JOIN destinations d ON d.id=o.destination
                 JOIN incidents i ON i.id=o.incident_id AND i.service=o.service_id
                 JOIN incident_keys k ON k.incident=i.id
                 WHERE i.closed IS NULL AND o.category='Alert' AND o.sent>=i.opened
                 AND (o.occurrence=k.occurrence OR (o.occurrence IS NULL AND o.rules_applied=0))""")
    c.execute("PRAGMA user_version=5")


def init():
    os.umask(0o077)
    ROOT.mkdir(exist_ok=True, parents=True)
    force_demo = os.getenv("INSIGHTARR_DEMO","false").lower() in ("1","true","yes")
    empty_volume = not any(ROOT.iterdir())
    if force_demo and not DB.exists() and not empty_volume:
        raise RuntimeError("Demo Mode requires a fresh, separate data volume.")
    if force_demo and DB.exists():
        with closing(sqlite3.connect(DB.as_uri()+"?mode=ro", uri=True)) as check:
            if get(check,"operating_mode") not in ("demo","demo_setup"):
                raise RuntimeError("Demo Mode requires a fresh, separate data volume.")
    key = ROOT / "secret.key"
    if not key.exists():
        if DB.exists():
            raise RuntimeError("Restore the original key alongside the database")
        key.write_bytes(Fernet.generate_key())
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        from . import rss_health, review, byparr
        existing = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone()
        from . import users, oidc, journey_actions
        new_marks = not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='journey_marks'").fetchone()
        c.executescript(SCHEMA + rss_health.SCHEMA + review.SCHEMA + users.SCHEMA + "BEGIN IMMEDIATE;\n" + journey_actions.SCHEMA)
        from . import modes, external
        if empty_volume:
            put(c,"fresh_setup","1")
        modes.install(c,existing,force_demo)
        external.install(c)
        migrate_channels(c)
        users.install(c)
        journey_actions.install(c, new_marks)
        oidc.install(c)
        if not get(c, "overview_panels"):
            # Earlier installations implicitly used RSS Sync. Preserve even that unsaved default.
            from .collector import DEFAULT_PANELS, save_panels
            save_panels(c, ["speeds", "attention", "rss"] if existing else DEFAULT_PANELS)
        byparr.install(c)
        review.install(c)
        performance.install(c)
        anomaly_routes.install(c)
        anomalies.install(c)
        history.install(c)
        if not get(c, "password") and not (ROOT / "setup-code").exists():
            (ROOT / "setup-code").write_text(secrets.token_urlsafe(24))


def password_hash(password, salt):
    return hashlib.scrypt(
        password.encode(),
        salt=salt.encode(),
        n=131072,
        r=8,
        p=1,
        maxmem=256 * 1024**2,
        dklen=32,
    ).hex()


def backup():
    from . import operations
    try:
        name = _snapshot()
    except Exception:
        operations.outcome("backup", False)
        raise
    operations.outcome("backup", True)
    return name


def _snapshot():
    target = ROOT / "backups"
    target.mkdir(exist_ok=True)
    # Serialize the CLI and the server. An interrupted copy is never a restore candidate.
    with (target / ".snapshot.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with tempfile.TemporaryDirectory(dir=target, prefix=".copy-") as work:
            pending = Path(work) / "pending.db"
            with db() as src, closing(sqlite3.connect(pending)) as out:
                src.backup(out)
                if out.execute("PRAGMA quick_check").fetchone()[0] != "ok" or out.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Backup integrity check failed")
            pending.chmod(0o600)
            previous = sorted((p for p in target.glob("snapshot-*.db") if p.stem[9:].isdigit()),
                              key=lambda p: int(p.stem[9:]))
            serial = max(time.time_ns(), int(previous[-1].stem[9:])+1 if previous else 0)
            dest = target / f"snapshot-{serial}.db"
            os.link(pending, dest)  # Atomic, same filesystem, never replaces an existing copy.
        for path in previous[:-6]:
            path.unlink()
        return dest.name
