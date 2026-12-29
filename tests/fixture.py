"""Offline test doubles. Endpoints share a process and have distinct URL bases."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import datetime as dt
import json
import os
import time
from urllib.parse import parse_qs, urlsplit

base = int(os.environ.get("INSIGHTARR_FIXTURE_EPOCH", int(time.time()) - 240))
video = "/synthetic/PRIVATE_VIDEO_032.mkv"
journeys = os.environ.get("INSIGHTARR_FIXTURE_033") == "1"
search_cases = {
    "Prowlarr": ("normal", "offline", "denied"),
    "ProwlarrWest": ("normal",),
    "Byparr": ("normal", "one", "two", "three", "six", "missing", "offline", "reset"),
    "ByparrWest": ("normal", "two", "three"),
}


def iso(s):
    return dt.datetime.fromtimestamp(base + s, dt.timezone.utc).isoformat()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write((data if type(data) == str else json.dumps(data)).encode())

    def do_GET(self):
        bits = urlsplit(self.path).path.strip("/").split("/")
        name = bits.pop(0)
        route = "/".join(bits)
        if journeys and name == "observed":
            return self.reply(dict(base=base,lookups=self.server.lookups))
        if name == "monitoring" and route == "writes":
            return self.reply(self.server.upstream_writes)
        if name == "incident-inbox" and route in self.server.incident_inbox:
            return self.reply(self.server.incident_inbox[route])
        if name in search_cases:
            case = self.server.search[name]
            if name.startswith("Byparr"):
                if route != "metrics" or self.headers.get("X-Api-Key") or self.headers.get("Authorization"):
                    return self.unexpected_write()
                return self.byparr(case, name.endswith("West"))
            if self.headers.get("X-Api-Key") != "fixture-only-" + name:
                return self.reply({}, 401)
            return self.prowlarr(route, case, name.endswith("West"))
        if name == "inbox":
            return self.reply(self.server.received)
        if name in ("Jellyfin", "JellyfinWest"):
            auth = self.headers.get("Authorization", "")
            if not (auth.startswith("MediaBrowser ") and 'Token="fixture-only"' in auth):
                return self.reply({}, 401)
            if route == "System/Info":
                return self.reply({"Version": "12.4.0", "Id": ("f" if name == "Jellyfin" else "e")*32})
            if journeys and route in ("Library/MediaFolders", "Items"):
                return self.inventory(route, name == "JellyfinWest")
            if journeys and route == "ScheduledTasks":
                return self.reply([dict(Key="RefreshLibrary", State="Idle", LastExecutionResult=dict(
                    StartTimeUtc=iso(35), EndTimeUtc=iso(95), Status="Completed")),
                    dict(Key="RefreshTrickplayImages", State="Running", CurrentProgressPercentage=87)])
            if journeys and route == "Sessions":
                return self.reply([])
            if self.server.playback and route in ("ScheduledTasks", "Sessions"):
                return self.jellyfin(route, name != "Jellyfin")
            if route == "Sessions":
                return self.reply(
                    [
                        {
                            "NowPlayingItem": {"Name": "PRIVATE_TITLE"},
                            "TranscodingInfo": {"IsVideoDirect": False},
                        },
                        {
                            "NowPlayingItem": {"Name": "PRIVATE_TITLE"},
                            "PlayState": {"IsPaused": True},
                        },
                    ]
                )
            if route == "ScheduledTasks":
                return self.reply(
                    [
                        dict(
                            Key="RefreshLibrary",
                            State="Idle",
                            LastExecutionResult=dict(
                                StartTimeUtc=iso(5),
                                EndTimeUtc=iso(64),
                                Status="Completed",
                            ),
                        )
                    ]
                )
        if name == "qBittorrent":
            if self.headers.get("Authorization") != "Bearer fixture-only":
                return self.reply({}, 403)
            if route == "api/v2/app/version":
                return self.reply("v5.3.0")
            if route == "api/v2/transfer/info":
                return self.reply(
                    dict(
                        dl_info_speed=19000333,
                        up_info_speed=2100200,
                        dl_info_data=73000000000 + (int(time.time()) - base) * 19000333,
                        up_info_data=31000000000 + (int(time.time()) - base) * 2100200,
                        connection_status="connected",
                    )
                )
            if route == "api/v2/torrents/info":
                if journeys:
                    if "completed" not in self.path:
                        return self.reply([])
                    return self.reply([dict(hash=h*40, progress=1, state="uploading", added_on=base+6+i,
                                            completion_on=base+31+i, completed=90000, dlspeed=0, eta=0,
                                            name="PRIVATE_TITLE") for i,h in enumerate("ba")])
                if "completed" in self.path:
                    return self.reply([])
                if self.server.map_mode:
                    mode = self.server.map_mode
                    letters = {"empty": "", "all": "abc", "radarr": "b", "stalled": "b", "pair": "bd"}[mode]
                    return self.reply([
                        dict(hash=letter*40, progress=0.68, state="downloading",
                             dlspeed=0 if mode in ("stalled", "pair") else 12505000, eta=250,
                             name="PRIVATE_TITLE") for letter in letters
                    ])
                # The incident replay uses two independent queue references on a shared client.
                return self.reply([
                    dict(hash=letter * 40, progress=0.68, state="downloading",
                         dlspeed=12505000, eta=250, name="PRIVATE_TITLE")
                    for letter in ("ab" if self.server.incident else "a")
                ])
        if self.headers.get("X-Api-Key") != "fixture-only":
            return self.reply({}, 401)
        if name == "SonarrArchive":
            return self.archive(route)
        if name not in ("Radarr", "Sonarr", "Whisparr"):
            return self.reply({}, 404)

        def arr(r):
            return route == "api/v3/" + r

        if arr("system/status"):
            return self.reply(
                dict(
                    appName=name,
                    version="4.0.20"
                    if name == "Sonarr"
                    else "7.0.3"
                    if name == "Radarr"
                    else "3.6.5",
                )
            )
        replay = name == "Radarr" and self.server.playback not in (None, "upgrade")
        if journeys and any(arr(r) for r in ("command", "queue", "history")):
            return self.downloads(route.split("/")[-1], name)
        if replay and arr("command"):
            return self.reply([dict(name="DownloadedMoviesScan", status="completed",
                                    started=iso(35), ended=iso(50), message="PRIVATE_MESSAGE",
                                    body={"path": video})])
        if arr("system/task"):
            a, b = {"Radarr": (12, 61), "Whisparr": (21, 76), "Sonarr": (110, 126)}[
                name
            ]
            extra = []
            if replay:
                extra = [dict(taskName="Backup", lastStartTime=iso(130), lastExecution=iso(166))]
            return self.reply(
                [
                    dict(
                        taskName="RssSync",
                        lastStartTime=iso(a),
                        lastExecution=iso(b),
                        interval=15 if name == "Sonarr" else 30,
                        nextExecution=iso(b + (900 if name == "Sonarr" else 1800)),
                    )
                ] + extra
            )
        if arr("health"):
            if self.server.map_mode == "pair" and name == "Sonarr":
                return self.reply([dict(source="IndexerLongTermStatusCheck", type="warning",
                                        message="PRIVATE_HEALTH")])
            if name == "Radarr" and self.server.incident == "late":
                return self.reply([dict(source="IndexerLongTermStatusCheck", type="warning",
                                        message="PRIVATE_HEALTH", wikiUrl="https://invalid/PRIVATE_URL")])
            if name != "Sonarr" or self.server.scenario == "clear":
                return self.reply([])
            rows = [dict(source="AllowedHostsCheck", type="warning",
                         message="PRIVATE_HEALTH", wikiUrl="https://invalid/PRIVATE_HEALTH")]
            if self.server.scenario == "both":
                rows.append(dict(source="IndexerLongTermStatusCheck", type="error",
                                 message="PRIVATE_HEALTH"))
            return self.reply(rows)
        if arr("wanted/missing") or arr("wanted/cutoff"):
            return self.reply({"totalRecords": 12 if arr("wanted/missing") else 3})
        if arr("queue"):
            if self.server.map_mode == "pair":
                items = [dict(id=11+i, title="PRIVATE_TITLE", size=5000, sizeleft=1600,
                              downloadId=letter*40, trackedDownloadState="downloading",
                              trackedDownloadStatus="ok") for i,letter in enumerate("bd")] if name=="Radarr" else []
                return self.reply(dict(records=items,totalRecords=len(items)))
            if self.server.map_mode:
                letter = {"Sonarr": "a", "Radarr": "b", "Whisparr": "c"}[name]
                return self.reply(dict(records=[dict(
                    id=11, title="PRIVATE_TITLE", size=5000, sizeleft=1700,
                    downloadId=letter*40, trackedDownloadState="downloading",
                    trackedDownloadStatus="ok")], totalRecords=1))
            rows = (
                [
                    dict(
                        id=11,
                        title="PRIVATE_TITLE",
                        size=5000,
                        sizeleft=1700,
                        downloadId="A" * 40,
                        trackedDownloadState="downloading",
                    )
                ]
                if name == "Sonarr"
                else []
            )
            if name == "Radarr":
                rows = [
                    dict(
                        id=22,
                        downloadId="b" * 40,
                        trackedDownloadStatus="warning",
                        trackedDownloadState="importPending",
                    )
                ]
                if self.server.incident:
                    rows[0].update(trackedDownloadStatus="ok", trackedDownloadState="downloading")
            if name == "Sonarr":
                rows.extend(dict(id=idx, size=1000, sizeleft=idx*3,
                                 trackedDownloadState="downloading") for idx in range(101,131))
            return self.reply(dict(records=rows, totalRecords=len(rows)))
        if arr("history"):
            if replay:
                points = [(9, 46, "/synthetic/PRIVATE_OTHER.mkv"), (8, 44, video)]
                if self.server.live_import:
                    points.insert(0, (10, self.server.live_import - base, video))
                rows = [dict(id=i, date=iso(t), eventType="downloadFolderImported",
                             sourceTitle="PRIVATE_TITLE", data={"importedPath": path})
                        for i, t, path in points]
                return self.reply(dict(records=rows, totalRecords=len(rows)))
            return self.reply(
                {
                    "records": [
                        dict(
                            id=7,
                            date=iso(-10),
                            eventType="grabbed",
                            sourceTitle="PRIVATE_TITLE",
                            downloadId=({"Radarr": "b", "Whisparr": "c"}.get(name, "a")
                                        if self.server.incident else "a") * 40,
                        )
                    ]
                }
            )
        return self.reply({}, 404)

    def inventory(self, route, west):
        server = ("e" if west else "f")*32
        if route == "Library/MediaFolders":
            return self.reply(dict(TotalRecordCount=3, Items=[
                dict(Id=key*32, ServerId=server, Name="PRIVATE_LIBRARY", CollectionType=kind)
                for key,kind in (("a","movies"),("b","tvshows"),("c","movies"))]))
        params = parse_qs(urlsplit(self.path).query)
        if params.get("CollapseBoxSetItems") != ["false"]:
            return self.reply(dict(Items=[dict(Id="9"*32, Type="BoxSet", IsFolder=True)],
                                   TotalRecordCount=1, StartIndex=0))
        ids = params.get("Ids", [""])[0].split(",")
        if "Ids" in params:
            self.server.lookups += 1
        elif "Trickplay" not in params.get("Fields",[""])[0]:
            return self.reply({}, 400)
        group = params.get("ParentId", [""])[0][:1]
        rows = []
        for n in range(1,7):
            folder = "a" if n <= 4 else "b"
            token = str(n)*32
            if (token not in ids if "Ids" in params else group != folder):
                continue
            path = f"/synthetic/{'other/' if west else ''}PRIVATE_VIDEO_{n}.mkv"
            stream = dict(Type="Video",Width=3840,Height=2160,VideoRange="HDR" if n==1 else "SDR")
            data = dict(Id=token, ServerId=server, Type="Movie" if n<=4 else "Episode",
                        Name="PRIVATE_DUPLICATE" if n in (1,2) else f"PRIVATE_VIDEO_{n}",
                        Path=path, DateCreated=iso(-100), ProductionYear=2025,
                        MediaSources=[dict(Size=1_234_567_890,Path=path,MediaStreams=[stream])])
            if n>4:
                data.update(SeriesName="PRIVATE_SERIES", ParentIndexNumber=2, IndexNumber=n)
            if n!=6:
                data["Trickplay"] = {} if n==4 else {token:{"320":{"Width":320},"640":{"Width":640}}}
            rows.append(data)
        if group == "b" and "Ids" not in params:
            rows.extend(dict(Id=f"{i:032x}", ServerId=server, Type="Episode",
                             Name="PRIVATE_VIRTUAL", LocationType="Virtual", Trickplay={})
                        for i in range(10, 13))
        return self.reply(dict(Items=rows, TotalRecordCount=len(rows), StartIndex=0))

    def downloads(self, route, name):
        if name == "Whisparr":
            return self.reply([] if route=="command" else dict(records=[], totalRecords=0))
        i = int(name=="Sonarr")
        target = "episodeId" if i else "movieId"
        ref = ("a" if i else "b") * 40
        if route == "command":
            return self.reply([
                dict(name="EpisodeSearch" if i else "MoviesSearch", status="completed",
                     started=iso(i), ended=iso(4+i), body={target+"s":[123]}),
                dict(name="DownloadedEpisodesScan" if i else "DownloadedMoviesScan",status="completed",
                     started=iso(33+i), ended=iso(45+i), body=dict(downloadId=ref, path="PRIVATE_PATH"))])
        if route == "queue":
            count = self.server.growth if not i else 0
            rows = [dict(id=11 if i else 22, title="PRIVATE_TITLE", downloadId=ref,
                         size=90000, sizeleft=0, trackedDownloadState="imported",status="completed")]
            rows.extend(dict(id=200+j, title="PRIVATE_TITLE", downloadId=f"{j+10:040x}",
                             size=5000, sizeleft=1800, trackedDownloadState="downloading") for j in range(count))
        else:
            rows = [dict(id=8, date=iso(44+i),eventType="downloadFolderImported",sourceTitle="PRIVATE_TITLE",
                         downloadId=ref,data={"importedPath":f"/synthetic/PRIVATE_VIDEO_{5 if i else 1}.mkv"},
                         **{target:123}),
                    dict(id=7,date=iso(4+i),eventType="grabbed",sourceTitle="PRIVATE_TITLE",
                         downloadId=ref,**{target:123})]
        return self.reply(dict(records=rows,totalRecords=len(rows)))

    def jellyfin(self, route, idle):
        state = self.server.playback
        if route == "ScheduledTasks":
            return self.reply([
                dict(Key=task, State="Idle", LastExecutionResult=dict(
                    StartTimeUtc=iso(start), EndTimeUtc=iso(end), Status="Completed"))
                for task, start, end in (("RefreshLibrary", 5, 64), ("RefreshTrickplayImages", 180, 210))
            ])
        if idle or state == "idle":
            return self.reply([])
        if state == "gap":
            return self.reply({"error": "PRIVATE_UNAVAILABLE"}, 503)
        item = dict(Id="PRIVATE_SESSION", UserName="PRIVATE_USER",
                    NowPlayingItem=dict(Id="9" * 32, Path=video, Name="PRIVATE_TITLE"),
                    PlayState=dict(IsPaused=state == "paused"))
        if state in ("transcode", "paused"):
            item["TranscodingInfo"] = dict(IsVideoDirect=False)
        return self.reply([item])

    def archive(self, route):
        # A second instance deliberately reuses local IDs from Sonarr.
        if self.server.archive == "offline":
            return self.reply({}, 503)
        upgraded = self.server.archive == "upgrade"
        if route == "api/v3/system/status":
            return self.reply(dict(appName="Sonarr", instanceName="Archive",
                                   version="4.0.22" if upgraded else "4.0.21"))
        if route == "api/v3/system/task":
            return self.reply([dict(taskName="RssSync", interval=30,
                                    lastStartTime=iso(114), lastExecution=iso(134),
                                    nextExecution=iso(1934))])
        if route == "api/v3/command":
            return self.reply([dict(name="RssSync", status="completed", ended=iso(134))])
        if route == "api/v3/queue":
            return self.reply(dict(totalRecords=1, records=[
                dict(id=11, title="PRIVATE_TITLE", size=1000, sizeleft=580,
                     trackedDownloadState="importPending",
                     trackedDownloadStatus="ok" if self.server.incident else "warning")
            ]))
        if route == "api/v3/history":
            return self.reply(dict(totalRecords=2, records=[
                dict(id=7, date=iso(115), eventType="downloadFolderImported", sourceTitle="PRIVATE_TITLE"),
                dict(id=6, date=iso(-2 * 86400), eventType="downloadFailed", sourceTitle="PRIVATE_TITLE")
            ]))
        if route == "api/v3/wanted/missing":
            return self.reply({}, 404) if upgraded else self.reply(dict(totalRecords=87))
        if route == "api/v3/wanted/cutoff":
            return self.reply({}, 403) if upgraded else self.reply(dict(totalRecords=19))
        if route == "api/v3/health":
            return self.reply({}, 503) if upgraded else self.reply([])
        return self.reply({}, 404)

    def prowlarr(self, route, case, west):
        if case == "offline":
            return self.reply({"error": "PRIVATE_UNAVAILABLE"}, 503)
        if route == "api/v1/system/status":
            return self.reply(dict(appName="Prowlarr", version="2.3.0", instanceName="West" if west else "East"))
        if route == "api/v1/indexer":
            return self.reply([
                dict(id=1, name="West Atlas" if west else "East Atlas", enable=True,
                     fields=[dict(name="apikey", value="PRIVATE_INDEXER")]),
                dict(id=2, name="Galileo", enable=True),
                dict(id=3, name="Copernicus", enable=False),
            ])
        if route == "api/v1/indexerstatus":
            return self.reply([dict(indexerId=2, disabledTill=iso(7200))])
        if route != "api/v1/history":
            return self.unexpected_write()
        if case == "denied":
            return self.reply({"message": "PRIVATE_DENIAL"}, 403)
        if journeys:
            rows = [dict(id=710+i,indexerId=1,date=iso(2+i),eventType="indexerQuery",successful=True,
                         data=dict(source=kind,host="fixtures",downloadId=letter*40,
                                   elapsedTime="700",query="PRIVATE_QUERY"))
                    for i,kind,letter in [(1,"Sonarr","a"),(0,"Radarr","b")]]
            return self.reply(dict(page=1,pageSize=100,totalRecords=2,records=rows))
        if self.server.incident:
            # All three failed RSS queries occur inside both RSS runs. The source
            # host identifies Radarr but cannot distinguish two Sonarr instances.
            rows = []
            if self.server.incident != "ready":
                for second in (54, 43, 26, 10):
                    success = second == 10
                    fields = dict(source="Sonarr" if success else "Radarr", host="fixtures",
                                  elapsedTime="530", query="PRIVATE_QUERY", message="PRIVATE_BODY",
                                  url="https://invalid/PRIVATE_URL", apiKey="PRIVATE_CREDENTIAL")
                    if not success:
                        fields["statusCode"] = "408"
                    rows.append(dict(id=200+second, indexerId=1 if success else 2, date=iso(second),
                                     eventType="indexerRss", successful=success, data=fields))
            return self.reply(dict(page=1, pageSize=100, totalRecords=len(rows), records=rows))
        # Two pages overlap at record 6. Replays and equal IDs at another
        # instance must not inflate or suppress either instance's totals.
        params = parse_qs(urlsplit(self.path).query)
        page = int(params.get("page", ["1"])[0])
        rows = []
        for i in range(105, 0, -1):
            event = "releaseGrabbed" if 7 <= i <= 101 else "indexerRss"
            source = {105: "Sonarr North", 104: "Radarr", 103: "Whisparr",
                      102: "PRIVATE_ORIGIN", 6: "Prowlarr"}.get(i, "Sonarr")
            data = dict(source=source, elapsedTime="127" if west else "321",
                        query="PRIVATE_QUERY", url="https://invalid/PRIVATE_QUERY",
                        message="PRIVATE_MESSAGE")
            if i in (6, 102, 103):
                event = "indexerQuery"
            if i == 103:
                data["searchType"] = "manual"
            if i in (104, 6):
                data["statusCode"] = "408"
            rows.append(dict(id=i, indexerId=2 if i in (6, 104) else 1,
                             date=iso(i if i > 1 else -172800), eventType=event,
                             successful=i not in (6, 104), data=data))
        return self.reply(dict(page=page, pageSize=100, totalRecords=len(rows),
                               records=rows[:100] if page == 1 else rows[99:] if page == 2 else []))

    def byparr(self, case, west):
        if case == "offline":
            return self.reply({"error": "PRIVATE_UNAVAILABLE"}, 404)
        # A nonzero initial counter is not evidence of recent timeouts.
        baseline = 37 if west else 8
        created = base + (30 if case == "reset" else 0)
        timeouts = 0 if case == "reset" else baseline + {"one": 1, "two": 2, "three": 3, "six": 6}.get(case, 0)
        depth = 0 if west else 8 if self.server.incident and case == "two" else 2
        successes = 0 if case == "reset" else 100 - baseline
        total = timeouts + successes
        series = [
            '# TYPE byparr_requests_total counter',
            'byparr_build_info{version="3.1.1-test.2"} 1.0',
            f'byparr_browsers_active {1 if west else 3}.0',
            'byparr_browsers_limit 4.0',
            f'byparr_queue_length {depth}.0',
            'byparr_queue_limit 12.0',
            f'byparr_queue_wait_seconds_count {total}.0',
            f'byparr_queue_wait_seconds_sum {total / 4}',
            f'byparr_request_duration_seconds_count {total}.0',
            f'byparr_request_duration_seconds_sum {total * 1.5}',
            'byparr_memory_limit_bytes 2.147483648e+09',
            'byparr_memory_stops_total 2.0',
            'byparr_ignored{path="PRIVATE_PATH"} 23',
        ]
        if case != "missing":
            series.append('byparr_memory_current_bytes 5.36870912e+08')
        for code in ("200", "408", "413", "422", "502", "503", "disconnect", "other"):
            if case == "missing" and code == "408":
                continue
            value = {"408": timeouts, "200": successes}.get(code, 0)
            series += [f'byparr_requests_total{{code="{code}"}} {value}.0',
                       f'byparr_requests_created{{code="{code}"}} {created}.25']
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.end_headers()
        self.wfile.write(("\n".join(series) + "\n").encode())

    def unexpected_write(self):
        self.server.upstream_writes += 1
        return self.reply({}, 405)

    do_PUT = do_DELETE = do_PATCH = unexpected_write

    def do_POST(self):
        if self.path in ("/map/empty", "/map/radarr", "/map/all", "/map/stalled", "/map/pair"):
            self.server.map_mode = self.path.rsplit("/", 1)[1]
            return self.reply({})
        if journeys and self.path in ("/growth/add","/growth/reset"):
            self.server.growth = self.server.growth+1 if self.path.endswith("add") else 0
            return self.reply(dict(count=self.server.growth))
        if self.path.startswith("/trickplay/"):
            stage = self.path.rsplit("/", 1)[1]
            if stage == "import":
                self.server.live_import = int(time.time())
            elif stage in ("upgrade", "transcode", "paused", "direct", "gap", "idle"):
                self.server.playback = stage
            else:
                return self.reply({}, 400)
            return self.reply(dict(base=base, imported=self.server.live_import))
        if self.path in ("/incident/ready", "/incident/queries", "/incident/late", "/incident/clear", "/incident/end"):
            stage = self.path.rsplit("/", 1)[1]
            self.server.incident = None if stage == "end" else stage
            return self.reply(dict(base=base))
        if self.path.startswith("/incident-inbox/"):
            route = self.path.rsplit("/", 1)[1]
            if route not in self.server.incident_inbox:
                return self.reply({}, 404)
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.incident_inbox[route].append(data["message"])
            return self.reply({"ok": True})
        if self.path.startswith("/search/"):
            _, _, name, case = self.path.split("/")
            if case in search_cases.get(name, ()):
                self.server.search[name] = case
                return self.reply({})
            return self.reply({}, 400)
        if self.path in ("/monitoring/normal", "/monitoring/offline", "/monitoring/upgrade"):
            self.server.archive = self.path.rsplit("/", 1)[1]
            return self.reply({})
        if self.path in ("/scenario/clear", "/scenario/both", "/scenario/hosts"):
            self.server.scenario = self.path.rsplit("/", 1)[1]
            return self.reply({})
        if self.path != "/inbox":
            return self.unexpected_write()
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.received.append(data["message"])
        self.reply({"ok": True})


server = ThreadingHTTPServer(("0.0.0.0", 8000), Handler)
server.received = []
server.growth = server.lookups = 0
server.playback = None
server.live_import = None
server.incident = None
server.incident_inbox = {name: [] for name in ("Compact", "Standard", "Detailed", "Recovery")}
server.scenario = "clear"
server.archive = "normal"
server.search = dict.fromkeys(search_cases, "normal")
server.upstream_writes = 0
server.map_mode = None
server.serve_forever()
