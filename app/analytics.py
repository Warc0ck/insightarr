"""Half-open historical windows. Queries read one SQLite snapshot and never contact services."""
from collections import Counter
from datetime import datetime, timedelta
from statistics import median
import json

from fastapi import HTTPException

from . import notification_rules as clocks, rss, statistics

DAY = 86400
ROLLING = {"15m":900, "1h":3600, "6h":21600, "12h":43200,
           "24h":DAY, "7d":7*DAY, "14d":14*DAY, "30d":30*DAY}
MANAGERS = {"Sonarr","Radarr","Whisparr"}


def validate(start, end, now, *, future=False):
    if (start is None or end is None or not 0 < end-start <= 31*DAY
            or start < now-366*DAY or end > now + (DAY if future else 0)):
        raise HTTPException(400, "Choose an increasing period of up to 31 days within retained history.")
    return (end-start)/3600


def span(a,b,zone):
    x,y = (datetime.fromtimestamp(t,zone) for t in (a,b))
    return dict(start=a,end=b,startLocal=x.strftime("%Y-%m-%dT%H:%M"),
                endLocal=y.strftime("%Y-%m-%dT%H:%M"),seconds=b-a,dst=x.utcoffset()!=y.utcoffset())


def ranges(c, now, period, revision=None, start=None, end=None, beforeStart=None, beforeEnd=None):
    zone = clocks.timezone()
    local = datetime.fromtimestamp(now,zone)
    revisions = {}
    for at, current in c.execute("""SELECT at,current FROM config_changes WHERE area='Scheduling'
                                    AND at>=? ORDER BY at DESC,id DESC""", (now-365*DAY,)):
        revisions.setdefault(at, json.loads(current)["mode"])
    for item in rss.history(c):
        if item["at"] >= now - 365*DAY and item["mode"] in ("Managed","Recovery","Dry Run","Off"):
            revisions.setdefault(item["at"], item["mode"])
    revisions = dict(sorted(revisions.items(), reverse=True))

    def day(delta,clock="00:00"):
        return clocks.boundary(local.date()+timedelta(days=delta),clock,zone)
    baseline = None
    if period in ROLLING:
        current = (now-ROLLING[period],now)
    elif period == "today":
        current = (day(0),now)
        # Match the wall clock in the configured zone. For a repeated
        # baseline time use its first occurrence.
        baseline = (day(-1),day(-1,local.strftime("%H:%M:%S")))
    elif period == "yesterday":
        current = (day(-1),day(0))
    elif period == "week":
        current,baseline = (day(-7),day(0)),(day(-14),day(-7))
    elif period == "night":
        last = 0 if now >= day(0,"08:00") else -1
        current = (day(last),day(last,"08:00"))
        baseline = (day(last-1),day(last-1,"08:00"))
    elif period == "revision":
        at = revision if revision is not None else next(iter(revisions),None)
        if at not in revisions:
            raise HTTPException(400, "Select a retained schedule revision.")
        current,baseline = (at,at+DAY),(at-DAY,at)
    elif period == "fixed":
        # Preserve UTC seconds across repeated local hours. The manual
        # datetime picker still rejects ambiguous and nonexistent wall times.
        def epoch(value):
            number = str(value)
            if not (number.isascii() and number.isdecimal() and len(number) <= 12):
                raise HTTPException(400, "Choose exact start and end times.")
            return int(number)
        current = (epoch(start), epoch(end))
        if beforeStart is not None or beforeEnd is not None:
            baseline = (epoch(beforeStart), epoch(beforeEnd))
        else:
            prior = current[0] - (current[1] - current[0])
            if prior >= now - 366*DAY:
                baseline = (prior, current[0])
    elif period == "custom":
        current = (clocks.local_stamp(start or ""),clocks.local_stamp(end or ""))
        if beforeStart or beforeEnd:
            baseline = (clocks.local_stamp(beforeStart or ""),clocks.local_stamp(beforeEnd or ""))
    else:
        raise HTTPException(400, "Choose a history preset or a custom range.")
    for pair in (current,baseline):
        if pair and (pair[0] != pair[1] or period in ("custom", "fixed")):
            validate(*pair,now,future=period=="revision")
    return dict(zone=zone.key,now=now,current=span(*current,zone),
                baseline=span(*baseline,zone) if baseline else None,
                revisions=[dict(at=k,mode=v) for k,v in revisions.items()])


def maintenance(c, a, b, selected, zone):
    """Expand historical one-time and overnight weekly rules only while they existed."""
    intervals = []
    for row in c.execute("""SELECT * FROM notification_windows WHERE created<? AND
                            (removed IS NULL OR removed>?) AND (once_end IS NULL OR once_end>?)""", (b,a,a)):
        if not selected.intersection(json.loads(row["services"])):
            continue
        lo,hi = max(a,row["created"]),min(b,row["removed"] or b)
        days = json.loads(row["days"])
        if not days:
            intervals.append((max(lo,row["once_start"]),min(hi,row["once_end"])))
            continue
        date = datetime.fromtimestamp(lo,zone).date()-timedelta(days=1)
        while date <= datetime.fromtimestamp(hi,zone).date():
            if date.weekday() in days:
                left = clocks.boundary(date,row["starts"],zone)
                right = clocks.boundary(date+timedelta(days=int(row["ends"]<row["starts"])),
                                        row["ends"],zone,end=True)
                intervals.append((max(left,lo),min(right,hi)))
            date += timedelta(days=1)
    return [(x,y) for x,y in intervals if y>x]


def mirrored(intervals, origin, target, zone):
    """Match local offsets from the period start, preserving both folds of a repeated hour."""
    def wall(t):
        return datetime.fromtimestamp(t,zone).replace(tzinfo=None)
    shift = wall(target)-wall(origin)
    def mapped(t, end):
        point = wall(t)+shift
        return clocks.boundary(point.date(), point.time().isoformat(), zone, end=end)
    return [(mapped(x,False),mapped(y,True)) for x,y in intervals]


def remaining(a,b,removed):
    cursor = a
    for x,y in sorted(removed):
        if x>=b or y<=cursor or y<=x:
            continue
        if x>cursor:
            yield cursor,x
        cursor = min(b,y)
    if cursor<b:
        yield cursor,b


def overlap(edges):
    active = Counter()
    seconds = 0
    last = None
    for stamp,sid,delta in sorted(edges):
        if len(active)>1:
            seconds += stamp-last
        active[sid] += delta
        if not active[sid]:
            del active[sid]
        last = stamp
    return seconds


def coverage(c,sid,windows):
    samples = seconds = failures = 0
    last_counted = None
    for a,b in windows:
        # Count each successful service-minute once by its recorded sample.
        # Coverage uses the fraction of that minute inside the selection.
        r = c.execute("""SELECT count(*) FILTER(WHERE sampled>=? AND sampled<?),
            coalesce(sum(CASE WHEN sampled>=? AND sampled<? THEN min(minute+60,?)-max(minute,?) ELSE 0 END),0),
            count(*) FILTER(WHERE (failed>=? AND failed<?) OR (unknown_page>=? AND unknown_page<?)
                                  OR history_boundary>=?) FROM coverage_minutes
            WHERE service=? AND minute>=? AND minute<?""",(a,b,a,b,b,a,a,b,a,b,a,sid,a//60*60,b)).fetchone()
        samples += r[0]
        seconds += r[1]
        failures += r[2]
        # A maintenance exclusion can split a single minute. Keep coverage
        # on each observed part but count the service-minute only once.
        if last_counted == a//60 and c.execute("""SELECT 1 FROM coverage_minutes
                WHERE service=? AND minute=? AND sampled>=? AND sampled<?""",
                (sid,a//60*60,a,b)).fetchone():
            samples -= 1
        if b % 60:
            lo = max(a,b//60*60)
            inside, failed = c.execute("""SELECT count(*) FILTER(WHERE status>=0),
                count(*) FILTER(WHERE status<=0) FROM performance_checks
                WHERE service=? AND at>=? AND at<?""",(sid,lo,b)).fetchone()
            retained = c.execute("""SELECT 1 FROM coverage_minutes
                    WHERE service=? AND minute=? AND sampled>=? AND sampled<?""",
                    (sid,b//60*60,lo,b)).fetchone()
            if inside and not retained:
                samples += int(last_counted != b//60)
                seconds += b-lo
            if inside or retained:
                last_counted = b//60
            failures += failed
    return samples,seconds,failures


def summarize(c, zone, services, bounds, removed, *, evidence=None):
    from . import access
    a,b = bounds
    windows = list(remaining(a,b,removed))
    duration = sum(y-x for x,y in windows)
    samples = raw = covered = original = resets = 0
    rss,edges = [],[]
    totals,observed = Counter(),set()
    partial = not windows or not services
    mixed = access.mixed_service_ids(c)
    for sid,kind in services.items():
        all_samples,all_seconds,all_failed = coverage(c,sid,[(a,b)])
        count,seconds,failed = coverage(c,sid,windows) if removed else (all_samples,all_seconds,all_failed)
        if evidence is not None:
            evidence[sid] = dict(samples=count, coveredSeconds=seconds, failed=bool(failed))
        samples += count
        raw += all_samples
        covered += seconds
        original += all_seconds
        partial |= seconds < duration or bool(failed)
        if sid in mixed:
            # Coverage is visible for a shared service. It cannot establish
            # that the hidden activity history contains zero queries.
            continue
        initial_runs = len(rss)
        task_visible = False
        for x,y in windows:
            if kind in MANAGERS or kind == "Jellyfin":
                # A successful connection alone says nothing about whether
                # this instance exposes the scheduled task.
                seen = c.execute("""SELECT 1 FROM performance_checks
                    WHERE service=? AND at>=? AND at<? AND task_available=1 LIMIT 1""",(sid,x,y)).fetchone()
                if seen:
                    task_visible = True
                    observed.add("rss" if kind in MANAGERS else "trickplay")
            if kind in MANAGERS:
                for start,end in c.execute("""SELECT start,end FROM runs WHERE service=? AND task='RssSync'
                        AND (end>? OR start>=?) AND start<?""",(sid,x,x,y)):
                    if x<=start<y:
                        rss.append(end-start)
                    if end>start:
                        edges.extend(((max(x,start),sid,1),(min(y,end),sid,-1)))
                    observed.add("rss")
                    task_visible = True
            elif kind == "Jellyfin":
                # A job can also appear inside its parent scheduled run.
                spans = c.execute("""SELECT start,end FROM runs WHERE service=? AND task='RefreshTrickplayImages'
                      AND start<? AND end>? UNION ALL SELECT start,end FROM jelly_jobs
                      WHERE service=? AND start<? AND end>? ORDER BY start""",(sid,y,x,sid,y,x))
                cursor = x
                for start,end in spans:
                    totals["trickplay"] += max(0,min(end,y)-max(start,cursor))
                    cursor = max(cursor,end)
                    observed.add("trickplay")
            elif kind == "Prowlarr":
                known,failures,unknown = c.execute("""SELECT count(success),count(*) FILTER(WHERE success=0),
                    count(*) FILTER(WHERE success IS NULL) FROM prowlarr_queries
                    WHERE service=? AND at>=? AND at<?""",(sid,x,y)).fetchone()
                totals.update(queries=known+unknown,known=known,unknown=unknown,failures=failures)
                partial |= bool(unknown)
                if known or unknown:
                    observed.add("queries")
                if known:
                    observed.add("known")
                # A complete read of an empty page is evidence for a measured zero.
                if count and c.execute("""SELECT 1 FROM coverage_minutes
                    WHERE service=? AND minute>=? AND minute<? AND sampled>=? AND sampled<?
                    AND failed=0 AND unknown_page=0 AND history_boundary=0 LIMIT 1""",
                    (sid, x//60*60, y, x, y)).fetchone():
                    observed.add("queries")
            elif kind == "Byparr":
                reset_count, missing = c.execute("""WITH status AS (
                    SELECT timeouts,created,lag(timeouts) OVER seq AS prev,lag(created) OVER seq AS marker
                    FROM performance_checks WHERE service=? AND at>=? AND at<?
                    WINDOW seq AS (ORDER BY at,rowid))
                    SELECT count(*) FILTER(WHERE prev IS NOT NULL AND timeouts IS NOT NULL
                        AND (timeouts<prev OR created IS NOT marker)),count(*) FILTER(WHERE timeouts IS NULL)
                    FROM status""",(sid,x,y)).fetchone()
                resets += reset_count
                partial |= bool(reset_count or missing)
                n,total = c.execute("""SELECT count(*),sum(amount) FROM byparr_intervals
                    WHERE service=? AND start>=? AND at>=? AND at<?""",(sid,x,x,y)).fetchone()
                if n:
                    totals["timeouts"] += total
                    observed.add("timeouts")
            elif kind == "qBittorrent":
                volume = statistics.transfer_volume(c,sid,x,y-1)
                resets += volume["resets"]
                partial |= volume["partial"]
                if volume["downloaded"] is not None:
                    totals.update(downloaded=volume["downloaded"],uploaded=volume["uploaded"])
                    observed.add("bytes")
        if evidence is not None and kind in MANAGERS:
            evidence[sid]["rssStarts"] = len(rss)-initial_runs if task_visible else None
    def percent(n,d):
        return n*100/d if d else None
    if "queries" in observed and not totals["queries"]:
        observed.add("known")
    concurrent = overlap(edges)
    # A missing second instance is not evidence that no two jobs collided.
    managers = [sid for sid,kind in services.items() if kind in MANAGERS]
    common = False
    if len(managers) > 1 and not concurrent:
        for x,y in windows:
            if c.execute("""SELECT 1 FROM performance_checks WHERE service IN (SELECT value FROM json_each(?))
                         AND at>=? AND at<? AND task_available=1
                         GROUP BY at/60 HAVING count(DISTINCT service)>=2 LIMIT 1""",
                         (json.dumps(managers),x,y)).fetchone():
                common = True
                break
    info = dict(**span(a,b,zone), samples=samples,excludedSamples=raw-samples,
                excludedSeconds=b-a-duration,coverage=percent(covered,duration*len(services)),
                originalCoverage=percent(original,(b-a)*len(services)),resets=resets,partial=partial)
    def rate(value):
        return value*3600/duration if duration else None
    def measured(key,value):
        return value if key in observed else None
    values = [
        ("RSS starts","runs",measured("rss",len(rss))),
        ("RSS rate","runs/h",measured("rss",rate(len(rss)))),
        ("RSS overlap","min",concurrent/60 if concurrent or common else None),
        ("Median RSS duration","s",median(rss) if rss else None),
        ("Byparr timeouts","timeouts",measured("timeouts",totals["timeouts"])),
        ("Byparr timeout rate","timeouts/h",measured("timeouts",rate(totals["timeouts"]))),
        ("Prowlarr queries","requests",measured("queries",totals["queries"])),
        ("Prowlarr unknown outcomes","requests",measured("queries",totals["unknown"])),
        ("Prowlarr failures","failures",measured("known",totals["failures"])),
        ("Prowlarr failure rate (known outcomes)","%",percent(totals["failures"],totals["known"])),
        ("Trickplay time","min",measured("trickplay",totals["trickplay"]/60)),
    ]
    for key in ("downloaded","uploaded"):
        gb = totals[key]/1e9
        values += [(key.title(),"GB",measured("bytes",gb)),(key.title()+" per hour","GB/h",measured("bytes",rate(gb)))]
    return info,values


def exclusions(c, zone, services, bounds, exclude):
    """Apply one exclusion mask to all selected instances and mirror local offsets."""
    masks = [[] for _ in bounds]
    if exclude:
        for i, (start, end) in enumerate(bounds):
            spans = maintenance(c, start, end, set(services), zone)
            masks[i].extend(spans)
            if len(bounds) == 2:
                masks[1-i].extend(mirrored(spans, start, bounds[1-i][0], zone))
    return masks


def changes(value, previous):
    delta = value - previous if value is not None and previous is not None else None
    return dict(current=value, baseline=previous, delta=delta,
                percent=delta*100/previous if previous and delta is not None else None)


def compare(c,start,end,beforeStart,beforeEnd,exclude=False,service=None):
    zone = clocks.timezone()
    services = dict(c.execute("SELECT id,kind FROM services WHERE ? IS NULL OR id=?", (service,service)))
    if service and not services:
        raise HTTPException(404,"Service no longer available.")
    pair = [(start,end),(beforeStart,beforeEnd)]
    removed = exclusions(c, zone, services, pair, exclude)
    (current,now),(baseline,then) = [summarize(c,zone,services,bounds,mask) for bounds,mask in zip(pair,removed)]
    metrics = []
    for (label,unit,v),(_,_,prev) in zip(now,then):
        metrics.append(dict(label=label, unit=unit, **changes(v, prev)))
    return dict(current=current,baseline=baseline,metrics=metrics,
                unequalCoverage=current["coverage"]!=baseline["coverage"])
