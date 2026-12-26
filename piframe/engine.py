"""Shared playback, per-source indexing and bounded on-demand previews."""
from datetime import datetime, timezone
from pathlib import PurePosixPath
import hashlib
import json
import logging
import random
import tempfile
import threading
import time

from .metadata import render, overlay
from .schedule import allowed
from .geo import Geocoder
from .profiles import apply as apply_profile
from .source import Source, MAX_FILES, identity

log=logging.getLogger(__name__)

class Engine:
    def __init__(self,store):
        self.store=store
        self.geocoder=Geocoder(store.base)
        self.lock=threading.RLock()
        self.media_lock=threading.Lock()
        self.scanning=False
        self.scan_status={"state":"idle","count":store.count(),"message":""}
        self.source_status={}
        self.playing=True;self.display=True
        self.manual_display=True;self.schedule_override=None
        self.schedule_key=None;self.schedule_allowed=None
        self.playlist=[];self.index=0;self.playlist_key=None
        self.changed=time.monotonic()
        self.closed=threading.Event();self.wake=threading.Event()
        self.rescan=False

    def sources(self,config=None,selected=False):
        cfg=config or self.store.config()
        sources=[s for s in cfg["sources"] if s.get("enabled",True)]
        ids=cfg["settings"]["source_ids"]
        return [s for s in sources if not selected or ids is None or s["id"] in ids]

    def source(self,config=None):
        return Source(self.store.base/"local",config or self.store.config()["source"])

    def scan(self,failed_only=False):
        with self.lock:
            if self.scanning: return False
            configs=self.sources()
            if failed_only:
                configs=[cfg for cfg in configs if self.source_status.get(cfg["id"],{}).get("state")=="error"]
                if not configs:return False
            if not configs:
                self.scan_status={"state":"idle","count":0,"message":"Keine aktiven Bildquellen."}
                return False
            self.scanning=True
            self.scan_status={"state":"running","count":0,"message":""}
        threading.Thread(target=self._scan,args=(configs,),daemon=True).start()
        return True

    def _scan(self,configs):
        errors=0
        try:
            for cfg in configs:
                source_id=cfg["id"]; count=0
                try:
                    src=self.source(cfg)
                    with self.lock:self.source_status[source_id]={"state":"running","count":0}
                    # Stage path records on disk instead of accumulating a large RAM list.
                    with tempfile.TemporaryFile(mode="w+t",encoding="utf-8") as staged:
                        for entry in src.entries():
                            if count>=MAX_FILES: raise ValueError("Too many photos")
                            staged.write(json.dumps(entry,ensure_ascii=False)+"\n")
                            count+=1
                            if count%100==0:
                                with self.lock: self.source_status[source_id]["count"]=count
                        staged.seek(0)
                        with self.lock:
                            if cfg not in self.sources():
                                self.rescan=True
                                continue
                            self.store.inventory(src.key,(json.loads(line) for line in staged))
                            self.source_status[source_id]={"state":"ready","count":count,
                                "last_scan":datetime.now(timezone.utc).isoformat()}
                except Exception as exc:
                    errors+=1
                    log.warning("Source scan failed (%s)",type(exc).__name__)
                    with self.lock:self.source_status[source_id]={"state":"error","count":self.store.count([identity(cfg)])}
        finally:
            with self.lock:
                active=self.sources()
                errors=sum(self.source_status.get(s["id"],{}).get("state")=="error" for s in active)
                self.scan_status={"state":"error" if errors else "ready",
                    "count":self.store.count([identity(s) for s in active]),
                    "message":"Mindestens eine Quelle nicht erreichbar; vorhandene Fotos bleiben im Index." if errors else "",
                    "last_scan":datetime.now(timezone.utc).isoformat()}
                self.scanning=False
                again=self.rescan
                self.rescan=False
            if again and not self.closed.is_set():self.scan()

    def request_rescan(self):
        with self.lock:
            if self.scanning:self.rescan=True
            else:self.scan()

    def start_background(self,retry_seconds=60):
        # Boot immediately even when Wi-Fi / SMB is still coming online. Retry
        # only failed sources between the normal full re-index cycles.
        def loop():
            next_full=0
            while not self.closed.is_set():
                now=time.monotonic()
                interval=self.store.config()["settings"]["scan_minutes"]*60
                if now>=next_full:
                    if self.scan():next_full=now+interval
                else:self.scan(failed_only=True)
                delay=min(retry_seconds,max(1,next_full-now)) if next_full>now else retry_seconds
                if self.wake.wait(delay):
                    self.wake.clear()
                    next_full=0
        threading.Thread(target=loop,daemon=True,name="index-scheduler").start()

    def _refresh(self):
        cfg=self.store.config(); settings=cfg["settings"]
        sources=self.sources(cfg,selected=True)
        keys=tuple(identity(s) for s in sources)
        key=(self.store.revision,settings["album"],settings["shuffle"],settings["favorites_only"],keys)
        if self.playlist_key!=key:
            current_id=self.playlist[self.index] if self.playlist else None
            self.playlist=self.store.playlist_ids(keys,settings["album"],settings["favorites_only"])
            if settings["shuffle"]:random.shuffle(self.playlist)
            self.index=next((i for i,r in enumerate(self.playlist) if r==current_id),0)
            self.playlist_key=key;self.changed=time.monotonic()
        return settings

    def albums(self):
        folders=set()
        for row in self.store.all([identity(s) for s in self.sources(selected=True)]):
            parts=PurePosixPath(row["relative"]).parts[:-1]
            for i in range(1,len(parts)+1):folders.add("/".join(parts[:i]))
        return sorted(folders,key=str.casefold)

    def summaries(self):
        cfg=self.store.config()
        return [{"id":s["id"],"name":s["name"],"kind":s["kind"],"enabled":s.get("enabled",True),
                 "selected":cfg["settings"]["source_ids"] is None or s["id"] in cfg["settings"]["source_ids"],
                 "status":self.source_status.get(s["id"],{"state":"idle","count":self.store.count([identity(s)])})}
                for s in cfg["sources"]]

    def update_display(self,now=None):
        rule=self.store.config()["schedule"]
        target=allowed(rule,now)
        key=json.dumps(rule,sort_keys=True)
        if key!=self.schedule_key or target!=self.schedule_allowed:
            self.schedule_override=None
            self.schedule_key=key;self.schedule_allowed=target
        previous=self.display
        self.display=(target if self.schedule_override is None else self.schedule_override) if rule["enabled"] else self.manual_display
        if previous!=self.display:self.changed=time.monotonic()
        return rule["enabled"]

    def state(self):
        with self.lock:
            settings=self._refresh()
            schedule_enabled=self.update_display()
            if self.display and self.playing and self.playlist and time.monotonic()-self.changed>=settings["interval"]:
                self.index=(self.index+1)%len(self.playlist);self.changed=time.monotonic()
            current=self.playlist[self.index] if self.playlist else None
            photo=self.store.photo(current) if current else None
            if photo:
                if settings["geolocate"]:
                    if not (photo["meta"].get("place") and photo["meta"].get("country")):
                        extra=self.geocoder.resolve(photo["automatic"])
                        if extra:
                            # Only update the automatically extracted data, never manual overrides.
                            automatic={**photo["automatic"],**extra}
                            self.store.metadata(photo["id"],photo["signature"],automatic)
                            photo["meta"]={**automatic,**photo["manual"]}
                photo["source_name"]=next((s["name"] for s in self.sources() if identity(s)==photo["source"]),"")
            next_id=self.playlist[(self.index+1)%len(self.playlist)] if self.playlist else None
            frame_status="ready";frame_message=""
            if not current:
                selected=self.sources(selected=True)
                states={self.source_status.get(s["id"],{}).get("state","idle") for s in selected}
                if not selected:
                    frame_status="no_sources";frame_message="Keine Bildquellen verbunden."
                elif "running" in states or self.scanning and "idle" in states:
                    frame_status="scanning";frame_message="Bilder werden eingelesen …"
                elif "error" in states:
                    frame_status="unavailable";frame_message="Bildquelle nicht erreichbar – PiFrame versucht es erneut."
                elif settings["favorites_only"] or settings["album"]:
                    frame_status="empty_selection";frame_message="Keine Bilder in der aktuellen Auswahl."
                else:
                    frame_status="no_photos";frame_message="Keine Bildquelle mit Fotos verbunden."
            return {"display":self.display,"playing":self.playing,"count":len(self.playlist),
                    "frame_status":frame_status,"frame_message":frame_message,
                    "schedule_enabled":schedule_enabled,"schedule_override":self.schedule_override is not None,
                    "current":photo["id"] if photo else None,"next":next_id,
                    "favorite":bool(photo and photo["favorite"]),
                    "overlay":overlay(photo,settings),"settings":settings,
                    "elapsed":max(0,time.monotonic()-self.changed),"scan":dict(self.scan_status)}

    def control(self,action,value=None):
        with self.lock:
            settings=self._refresh()
            if action in ("next","previous"):
                if self.playlist:
                    self.index=(self.index+(1 if action=="next" else -1))%len(self.playlist)
                    self.changed=time.monotonic()
            elif action=="display" and isinstance(value,bool):
                if self.update_display():self.schedule_override=value
                else:self.manual_display=value
                self.display=value;self.changed=time.monotonic()
            elif action=="play" and isinstance(value,bool):
                self.playing=value;self.changed=time.monotonic()
            elif action=="schedule_resume":self.schedule_override=None
            elif action=="profile" and isinstance(value,str):
                cfg=self.store.config()
                profile=next((p for p in cfg["profiles"] if p["id"]==value),None)
                if profile is None:raise ValueError("Invalid profile")
                self.store.change("settings",apply_profile(profile,settings,cfg["sources"]))
            elif action=="scan":self.request_rescan()
            elif action in ("overlay","favorites_only") and isinstance(value,bool):
                settings[action]=value;self.store.change("settings",settings)
            elif action=="favorite" and isinstance(value,bool) and self.playlist:
                self.store.favorite(self.playlist[self.index],value)
            elif action=="interval" and type(value)==int and 5<=value<=600:
                settings["interval"]=value;self.store.change("settings",settings)
            elif action=="album" and isinstance(value,str) and (not value or value in self.albums()):
                settings["album"]=value;self.store.change("settings",settings)
            elif action=="sources" and (value is None or (isinstance(value,list) and all(isinstance(v,str) and v in {s["id"] for s in self.sources()} for v in value))):
                settings["source_ids"]=value;settings["album"]="";self.store.change("settings",settings)
            else:raise ValueError("Invalid command")
            return self.state()

    def _prune(self,limit,preserve=None):
        files=sorted(self.store.base.joinpath("cache").glob("*.jpg"),key=lambda p:p.stat().st_mtime)
        total=sum(p.stat().st_size for p in files)
        for file in files:
            if total<=limit:break
            if file==preserve:continue
            total-=file.stat().st_size;file.unlink(missing_ok=True)

    def media(self,photo_id):
        row=self.store.photo(photo_id)
        if not row:raise FileNotFoundError
        cfg=self.store.config()
        source=next((s for s in self.sources(cfg) if identity(s)==row["source"]),None)
        if not source:raise FileNotFoundError
        settings=cfg["settings"]
        limit=settings["cache_mb"]*1024*1024
        key=hashlib.sha256((photo_id+"|"+row["signature"]+"|"+settings["quality"]).encode()).hexdigest()
        path=self.store.base/"cache"/(key+".jpg")
        with self.media_lock:
            if limit and path.exists():
                result=path.read_bytes();path.touch()
                return result
            if not limit:self._prune(0)
            with self.source(source).open(row["relative"]) as stream:
                data,meta=render(stream,settings["quality"])
            self.store.metadata(photo_id,row["signature"],meta)
            if limit and len(data)<=limit:
                tmp=path.with_suffix(".tmp");tmp.write_bytes(data);tmp.replace(path)
                self._prune(limit,preserve=path)
            return data
