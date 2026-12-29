"""Safe, channel-independent notification copy. Never format raw source responses."""
import datetime as dt
import html
import os
import re
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
from .diagnostics import PREFIX, REASONS
from . import byparr

Format = Literal["Compact", "Standard", "Detailed"]
LEVELS = {"notice": "🔵", "warning": "🟠", "error": "🔴"}
INDEXER = ("RSS sync and search results may be incomplete.",
           "Check indexer connectivity in the service and in Prowlarr if connected.")
DOWNLOAD = ("New downloads or imports may be delayed.",
            "Check the download client, its connection and the queue.")
STORAGE = ("Imports and library updates may be delayed.",
           "Check free space, mount availability and permissions.")
HEALTH = ("Some service features may be affected.", "Review the service health page.")
CHECKS = {
    "IndexerLongTermStatusCheck": ("Indexer unavailable", *INDEXER),
    "IndexerStatusCheck": ("Indexer temporarily unavailable", *INDEXER),
    "IndexerRssCheck": ("RSS indexer issue", "Automatic discovery may miss releases.",
                        "Check which indexers have RSS enabled."),
    "IndexerSearchCheck": ("Search indexer issue", "Searches may miss releases.",
                           "Review indexers enabled for search."),
    "AllowedHostsCheck": ("Host restrictions missing", "Unexpected host names may be accepted.",
                          "Review Allowed Hosts and your reverse proxy configuration."),
    "DownloadClientCheck": ("Download client issue", *DOWNLOAD),
    "DownloadClientStatusCheck": ("Download client unavailable", *DOWNLOAD),
    "DownloadClientImportCheck": ("Download import issue", *DOWNLOAD),
    "DownloadClientRootFolderCheck": ("Download folder issue", *STORAGE),
    "RootFolderCheck": ("Library folder issue", *STORAGE),
    "DiskSpaceCheck": ("Disk space issue", *STORAGE),
    "RemotePathMappingCheck": ("Remote path mapping issue", *STORAGE),
    "UpdateCheck": ("Update issue", "Updates may be delayed.", "Check the update status and logs."),
    "ReleaseBranchCheck": ("Release branch issue", *HEALTH),
    "MonoVersionCheck": ("Runtime version issue", *HEALTH),
    "DatabaseCheck": ("Database issue", "Changes may not be saved.",
                      "Review the service logs and verify backups."),
    "ImportListStatusCheck": ("Import list unavailable", "New list entries may be missed.",
                              "Check the import list connection."),
}
EVENTS = {
    "Stalled download": ("Download Journey", "A matched transfer stopped making progress.",
        "The download may be delayed.", "Open View Journey and check progress in the download client.",
        "The stalled transfer warning has cleared."),
    "Unmatched client": ("Download Journey", "A queued download has no matching client observation.",
        "Transfer progress cannot be confirmed.", "Open View Journey and check the client and queue.",
        "The unmatched client warning has cleared."),
    "Repeated failures": ("Download Journey", "The source reported repeated failures.",
        "An item may need attention.", "Open View Journey and inspect the source history.",
        "The repeated failure warning has cleared."),
    "Growing queue": ("Download Journey", "The queue grew on consecutive observations.",
        "More items are waiting.", "Open View Journey and check download and import capacity.",
        "The queue growth warning has cleared."),
    "Delayed import": ("Download Journey", "A completed download is still waiting for import.",
        "Library availability may be delayed.", "Open View Journey and check the import queue and storage.",
        "The import delay warning has cleared."),
    "Late library update": ("Download Journey", "An import has not appeared in the observed library in time.",
        "An imported item may be unavailable.", "Open View Journey and check library scans and path matching.",
        "The library update warning has cleared."),
    byparr.WARNING: ("Search", "At least three HTTP 408 responses were observed in 15 minutes.",
        "Search requests may time out.", "Check Byparr capacity, queue wait and memory usage.",
        "Fewer than three HTTP 408 responses occurred in the last 15 minutes."),
    "Unstable connection": ("Connectivity", "Collection has been interrupted repeatedly.",
        "Observations may be incomplete while the connection stabilizes.",
        "Check the service, network and credentials. Review the individual interruptions in Alerts.",
        "The connection has stayed stable for ten minutes."),
    "Service unavailable": ("Connectivity", "Insightarr could not collect fresh data.",
        "The dashboard may show stale data.", "Check service status, network access and credentials.",
        "Insightarr can collect data from this service again."),
    "Queue warning": ("Download queue", "A queue item needs attention.",
        "A download or import may be delayed.", "Open the queue and review item warnings.",
        "The queue no longer reports a warning."),
    "Task failed": ("Scheduled tasks", "A scheduled task reported a failure.",
        "Scheduled work may be incomplete.", "Review failed tasks and the service logs.",
        "The service no longer reports a failed task."),
    "RSS sync overdue": ("RSS sync", "No recent RSS completion was observed.",
        "New releases may be missed.", "Check the last RSS run, indexers and timers.",
        "RSS sync is no longer overdue."),
}


def local(stamp):
    return dt.datetime.fromtimestamp(stamp, ZoneInfo(os.getenv("TZ","Europe/Helsinki")))


def timestamp(stamp):
    return local(stamp).strftime("%d %b %Y, %H:%M %Z")


def elapsed(seconds):
    minutes, s = divmod(max(0,int(seconds)),60)
    hours, m = divmod(minutes,60)
    days, h = divmod(hours,24)
    return " ".join(f"{n} {unit}" for n,unit in [(days,"d"),(h,"h"),(m,"min"),(s,"s")] if n) or "0 s"


def label(value):
    if re.search(r"://|[?=]|api.?key|password|[a-z0-9]{28}", value, re.I):
        return "Service"
    return " ".join(value.split())[:64]


def description(code, name):
    """Share the same curated explanations with the investigation report."""
    category = "Service health"
    check = code.removeprefix(PREFIX)
    if code.startswith("Anomaly: "):
        return (label(code), "Service performance",
                "Three consecutive observations deviated from comparable history.",
                "Performance has deteriorated. The cause is unconfirmed.",
                "Open Alerts and choose Compare performance to review the measurements.",
                "Three consecutive normal observations confirmed recovery.", "Anomaly detection")
    if code in EVENTS:
        category, explanation, impact, action, recovery = EVENTS[code]
        title = code
    else:
        title, impact, action = CHECKS.get(check,("Health check issue",*HEALTH))
        explanation = REASONS.get(check,"The service reported a health issue.")
        recovery = f"{name} no longer reports this health issue."
        if check in ("IndexerLongTermStatusCheck","IndexerStatusCheck"):
            recovery = f"{name} no longer reports the indexer availability issue."
        if check not in CHECKS and not re.fullmatch("Check [0-9a-f]{12}",check):
            check = "Health check"
    return title, category, explanation, impact, action, recovery, check


def incident_text(fmt, *, name, code, severity, opened, closed, last_seen, count, number,
                  indexer_checks=None):
    name = label(name)
    severity = severity if severity in LEVELS else "warning"
    title, category, explanation, impact, action, recovery, check = description(code, name)
    independent = ""
    if code == byparr.WARNING and indexer_checks is not None:
        independent = f"Separate open indexer warnings across services · {indexer_checks}"
        recovery += " " + independent
    resolved = closed is not None
    if resolved:
        resolution = {
            "IndexerLongTermStatusCheck":"Indexer issue resolved",
            "IndexerStatusCheck":"Indexer issue resolved",
            "Service unavailable":"Service reachable again",
            "Queue warning":"Queue warning cleared",
            "Task failed":"Task failure cleared",
            "RSS sync overdue":"RSS sync back on schedule",
        }.get(check, f"Resolved · {title}")
        heading = f"🟢 {name} · {resolution}"
        duration = elapsed(closed-opened)
    else:
        heading = f"{LEVELS[severity]} {name} · {severity.title()} · {title}"
    if fmt=="Compact":
        if resolved:
            return f"{heading} · {duration}" + (f" · {independent}" if independent else "")
        return f"{heading} · {impact} {action}"
    lines = [heading, "", recovery if resolved else explanation, "",
             f"📋 Category · {category}"]
    if resolved:
        lines.append(f"🚦 Previous severity · {severity.title()}")
    lines.append(f"🕐 Detected · {timestamp(opened)}")
    if resolved:
        lines.extend([f"✅ Resolved · {timestamp(closed)}", f"⏱ Duration · {duration}"])
    else:
        lines.extend(["","Possible impact",impact,"","Recommended action",action])
    if fmt=="Detailed":
        lines.extend(["",f"Check · {check}",f"Incident · #{number}",
                      f"Occurrences in 24 h · {count}"])
        if last_seen is not None:
            lines.append(f"Last observed · {timestamp(last_seen)}")
    return "\n".join(lines)


def daily_text(fmt, *, stamp, up, total, runs, alerts, gaps, recovered, active, annotations=None):
    count = annotations["count"] if annotations else 0
    if fmt=="Compact":
        return f"📊 Last 24 h · {up}/{total} online · {runs} RSS runs · {alerts} new alerts · {gaps} gaps" + (f" · {count} annotations" if count else "")
    lines = ["📊 Daily report · Last 24 hours",timestamp(stamp),"",
             f"Services online · {up}/{total}",f"Observed RSS runs · {runs}",
             f"New incidents · {alerts}",f"Collection gaps · {gaps}"]
    if count:
        lines.append(f"Annotations · {count}")
        for a,b in annotations["times"]:
            lines.append(timestamp(a) + (" – " + timestamp(b) if b else ""))
    if fmt=="Detailed":
        lines.extend([f"Resolved incidents · {recovered}",f"Still open · {active}",
                      f"Period starts · {timestamp(stamp-86400)}"])
    return "\n".join(lines)


def samples(fmt):
    end=int(dt.datetime(2026,12,22,17,8,tzinfo=ZoneInfo(os.getenv("TZ","Europe/Helsinki"))).timestamp())
    issue=dict(name="Radarr",code=PREFIX+"IndexerLongTermStatusCheck",severity="warning",
               opened=end-1560,count=2,number=42)
    return {"Alert":incident_text(fmt,**issue,closed=None,last_seen=issue["opened"]),
            "Recovery":incident_text(fmt,**issue,closed=end,last_seen=end-60),
            "Daily":daily_text(fmt,stamp=end,up=5,total=5,runs=192,alerts=2,gaps=0,recovered=2,active=0)}


def safe_url(value):
    # Display links only. Never fetch them or accept query strings, userinfo or fragments.
    if not value or len(value)>512 or not re.fullmatch(r"https?://[a-zA-Z0-9.\[\]:/_~-]+",value):
        return False
    try:
        p=urlsplit(value)
        return bool(p.hostname and p.port!=0 and ".." not in p.path)
    except ValueError:
        return False


def links(config, service=None):
    if not config.get("include_links"):
        return []
    result=[]
    if service and safe_url(service["url"]):
        result.append(("Open "+label(service["name"])[:48],service["url"]))
    base=config.get("dashboard_url","")
    if safe_url(base):
        result.append(("View in Insightarr",base.rstrip("/")+"/#alerts"))
    return result


def telegram(text,buttons):
    lines=text.splitlines()
    body="\n".join(f"<b>{html.escape(s)}</b>" if i==0 or s in ("Possible impact","Recommended action")
                   else html.escape(s) for i,s in enumerate(lines))
    payload={"text":body,"parse_mode":"HTML","link_preview_options":{"is_disabled":True}}
    if buttons:
        payload["reply_markup"]={"inline_keyboard":[[{"text":t,"url":u} for t,u in buttons]]}
    return payload
