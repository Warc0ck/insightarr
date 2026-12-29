"""Per-destination ordering, pause boundaries and grouped recovery batches."""
from . import alert_actions, notification_rules, instability, messages

PENDING = "o.sent IS NULL AND o.cancelled IS NULL AND o.attempts<5"


def announced(c, iid, did):
    return c.execute("SELECT 1 FROM announced_alerts WHERE incident=? AND destination=?",
                     (iid, did)).fetchone() is not None


def needs_reminder(c, iid, did):
    return announced(c, iid, did) and not c.execute(f"""
        SELECT 1 FROM outbox o JOIN incident_keys k ON k.occurrence=o.occurrence
        WHERE k.incident=? AND o.destination=? AND o.category='Alert' AND {PENDING}""",
        (iid, did)).fetchone()


def silent_recovery(c, rules, did, sid, iid):
    """Also suppress an entirely quiet incident on recovery-only subscriptions."""
    row = c.execute("SELECT opened,closed FROM incidents WHERE id=?", (iid,)).fetchone()
    if not row or announced(c, iid, did):
        return False
    start, end = row
    # Follow the continuous union of overlapping quiet and maintenance intervals.
    point = start
    while point <= end:
        until = notification_rules.quiet_until(rules, point) or point
        for window in alert_actions.windows(c, point, sid, historical=True):
            if window["active"]:
                until = max(until, window["nextEnd"])
        if until <= point:
            return False
        point = until
    return True


def group_end(c, route, stamp):
    return c.execute(f"""SELECT min(o.group_until) FROM outbox o
        WHERE o.destination=? AND o.message_format=? AND o.include_links=?
          AND o.group_until>? AND o.attempts=0 AND {PENDING}""",
        (route["id"], route["message_format"], route["include_links"], stamp)).fetchone()[0] or stamp + 300


def batches(c, stamp, busy=(), destination=None):
    """Select one batch per channel. A held service must not block other services."""
    pending = c.execute(f"""
        SELECT o.*,d.config,d.rules,d.include_links AS links_enabled,d.revision,
               s.url,s.name,i.closed,i.opened,i.code,h.severity,h.last_seen
        FROM outbox o JOIN destinations d ON o.destination=d.id
        LEFT JOIN services s ON s.id=o.service_id
        LEFT JOIN incident_keys k ON k.incident=o.incident_id AND k.occurrence=o.occurrence
        LEFT JOIN incidents i ON i.id=k.incident
        LEFT JOIN incident_details h ON h.incident=i.id
        WHERE d.enabled=1 AND {PENDING} AND (? IS NULL OR d.id=?)
        ORDER BY o.destination,o.id""", (destination, destination)).fetchall()
    result, rules, blocked = {}, {}, set(busy)
    earlier = set()
    for row in pending:
        did = row["destination"]
        if did in blocked:
            continue
        if did not in rules:
            rules[did] = notification_rules.saved_rules(row["rules"])
        if rules[did] is None:
            continue
        if row["category"]=="Report" and not row["sending"]:
            from . import reports
            if reports.stale(c,row,rules[did],stamp):
                # A concurrent disconnect can free the row number between the
                # candidate scan and this update. Bind the complete attempt.
                changed = c.execute("""UPDATE outbox SET cancelled=?,cancelled_attempts=attempts,attempts=5
                             WHERE id=? AND destination=? AND category='Report' AND occurrence IS ?
                               AND attempts=? AND sending=0 AND sent IS NULL AND cancelled IS NULL""",
                          (stamp,row["id"],did,row["occurrence"],row["attempts"]))
                if changed.rowcount:
                    reports.transition(c,row["id"],"Skipped",stamp)
                continue
        batch = result.get(did)
        # A later occurrence has its own clock. Never let a recovery batch
        # jump over its own alert, including after an offline restart.
        if row["category"] == "Alert" and row["occurrence"]:
            earlier.add((did, row["occurrence"]))
        if row["category"] == "Recovery" and (did, row["occurrence"]) in earlier:
            continue
        if batch and not same_batch(batch[0], row):
            continue
        iid = row["incident_id"] if row["opened"] is not None else None
        held, _ = alert_actions.pause(c, rules[did], row["category"], row["service_id"], iid, stamp)
        if row["sending"]:
            blocked.add(did)
            continue
        if row["category"] == "Recovery" and iid is None and row["held_until"]:
            # The incident may have aged out before a long custom snooze.
            held = max(held or 0, row["held_until"]) if stamp < row["held_until"] else held
        if row["category"] == "Alert" and (held or row["held_until"] or row["reminder"]):
            if row["incident_id"] and (iid is None or row["closed"] is not None):
                c.execute("""UPDATE outbox SET cancelled=?,cancelled_attempts=attempts,attempts=5
                             WHERE id=? AND sent IS NULL AND cancelled IS NULL""", (stamp, row["id"]))
                continue
        if held != row["held_until"]:
            # A long pause may exceed normal queue retention. Start the
            # retention clock again when the message becomes deliverable.
            c.execute("""UPDATE outbox SET held_until=?,due=CASE WHEN ? IS NULL THEN max(due,?) ELSE due END
                         WHERE id=? AND sent IS NULL AND cancelled IS NULL""", (held, held, stamp, row["id"]))
        if held or (row["group_until"] or 0) > stamp:
            continue
        if row["due"] > stamp:
            blocked.add(did)
            continue
        result.setdefault(did, []).append(row)
        if not row["group_until"]:
            blocked.add(did)
    return result


def same_batch(first, row):
    return all(first[key] == row[key] for key in ("group_until", "message_format", "include_links",
                                                   "attempts")) and (
        not first["attempts"] or first["due"] == row["due"])


def body(c, batch, stamp):
    first = batch[0]
    compact = first["message_format"] == "Compact"
    if len(batch) == 1:
        if (first["category"] == "Alert" and first["code"] and first["closed"] is None
                and first["rules_applied"] and first["message_format"] and not first["attempts"]):
            # Refresh summary at dispatch, even if a long pause spanned several interruptions.
            count = c.execute("""SELECT count(*) FROM monitored_incidents WHERE service=? AND code=?
                                 AND opened>? AND opened<=?""",
                              (first["service_id"], first["code"], stamp-86400, stamp)).fetchone()[0]
            text = messages.incident_text(first["message_format"], name=first["name"], code=first["code"],
                        number=first["incident_id"], count=count, opened=first["opened"], closed=None,
                        severity=first["severity"], last_seen=first["last_seen"])
            if first["code"] == instability.WARNING:
                text += (" · " if compact else "\n") + instability.describe(c, first["incident_id"], stamp)
            c.execute("UPDATE outbox SET msg=? WHERE id=?", (text, first["id"]))
            return text
        return first["msg"]
    separator = " · " if compact else "\n\n"
    text = f"🟢 {len(batch)} recoveries"
    for index, row in enumerate(batch):
        expanded = text + separator + row["msg"]
        if len(expanded.encode("utf-16-le")) > 3500 or len(expanded.encode()) > 3500:
            return text + separator + f"{len(batch)-index} more · Review Alerts in Insightarr."
        text = expanded
    return text
