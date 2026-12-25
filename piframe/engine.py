"""Shared playback, indexing and a bounded on-demand preview cache."""
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import PurePosixPath
import hashlib
import logging
import random
import threading
import time

from .metadata import render, overlay
from .source import Source, MAX_FILES, identity

log = logging.getLogger(__name__)

class Engine:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.media_lock = threading.Lock()
        self.scanning = False
        self.scan_status = {"state":"idle", "count":len(store.all()), "message":""}
        self.playing = True
        self.display = True
        self.playlist = []
        self.index = 0
        self.playlist_key = None
        self.changed = time.monotonic()
        self.closed = threading.Event()
        self.wake = threading.Event()

    def source(self, config=None):
        return Source(self.store.base/"local", config or self.store.config()["source"])

    def scan(self):
        with self.lock:
            if self.scanning:
                return False
            cfg = self.store.config()["source"]
            self.scanning = True
            self.scan_status = {"state":"running", "count":0, "message":""}
        thread = threading.Thread(target=self._scan, args=(cfg,), daemon=True)
        thread.start()
        return True

    def _scan(self, cfg):
        stale=False
        try:
            src = self.source(cfg)
            entries = []
            for entry in src.entries():
                if len(entries) >= MAX_FILES:
                    raise ValueError("Too many photos")
                entries.append(entry)
                if len(entries)%100==0:
                    with self.lock:
                        self.scan_status["count"] = len(entries)
            # Do not publish a stale scan if the web admin changed the source meanwhile.
            with self.lock:
                if self.store.config()["source"] != cfg:
                    stale=True
                    self.scan_status = {"state":"idle","count":len(self.store.all()),"message":"Source changed; rescan"}
                    return
                self.store.inventory(src.key,entries)
                self.scan_status = {"state":"ready","count":len(entries),"message":"",
                                    "last_scan":datetime.now(timezone.utc).isoformat()}
        except Exception as exc:
            # Do not expose server credentials or private filenames in status/logs.
            log.warning("Source scan failed (%s)", type(exc).__name__)
            with self.lock:
                self.scan_status = {"state":"error","count":len(self.store.all()),
                                    "message":"Connection or scan failed; previous index preserved."}
        finally:
            with self.lock:
                self.scanning = False
            if stale and not self.closed.is_set(): self.scan()

    def start_background(self):
        def loop():
            while not self.closed.is_set():
                self.scan()
                self.wake.wait(self.store.config()["settings"]["scan_minutes"]*60)
                self.wake.clear()
        threading.Thread(target=loop,daemon=True,name="index-scheduler").start()

    def _refresh(self):
        settings = self.store.config()["settings"]
        sources = self.store.config()["source"]
        key = (self.store.revision,settings["album"],settings["shuffle"],identity(sources))
        if self.playlist_key != key:
            current_id = self.playlist[self.index]["id"] if self.playlist else None
            rows = [r for r in self.store.all() if r["source"]==key[-1]]
            if settings["album"]:
                prefix = settings["album"].rstrip("/") + "/"
                rows = [r for r in rows if r["relative"].startswith(prefix)]
            if settings["shuffle"]:
                random.shuffle(rows)
            self.playlist = rows
            self.index = next((i for i,r in enumerate(rows) if r["id"]==current_id),0)
            self.playlist_key = key
            self.changed = time.monotonic()
        return settings

    def albums(self):
        folders = set()
        source_key = identity(self.store.config()["source"])
        for row in self.store.all():
            if row["source"] != source_key:
                continue
            parts = PurePosixPath(row["relative"]).parts[:-1]
            for i in range(1,len(parts)+1):
                folders.add("/".join(parts[:i]))
        return sorted(folders, key=str.casefold)

    def state(self):
        with self.lock:
            settings = self._refresh()
            if self.display and self.playing and self.playlist and time.monotonic()-self.changed>=settings["interval"]:
                self.index = (self.index+1)%len(self.playlist)
                self.changed = time.monotonic()
            current = self.playlist[self.index] if self.playlist else None
            photo = self.store.photo(current["id"]) if current else None
            next_id = self.playlist[(self.index+1)%len(self.playlist)]["id"] if self.playlist else None
            return {"display":self.display, "playing":self.playing,"count":len(self.playlist),
                    "current":photo["id"] if photo else None, "next":next_id,
                    "overlay":overlay(photo,settings), "settings":settings,
                    "elapsed":max(0,time.monotonic()-self.changed), "scan":dict(self.scan_status)}

    def control(self, action, value=None):
        with self.lock:
            self._refresh()
            if action in ("next","previous"):
                if self.playlist:
                    self.index = (self.index+(1 if action=="next" else -1))%len(self.playlist)
                    self.changed = time.monotonic()
            elif action=="display" and isinstance(value,bool):
                self.display = value
                self.changed = time.monotonic()
            elif action=="play" and isinstance(value,bool):
                self.playing = value
                self.changed = time.monotonic()
            elif action=="scan":
                self.scan()
            elif action=="overlay" and isinstance(value,bool):
                settings=self.store.config()["settings"]; settings["overlay"]=value
                self.store.change("settings",settings)
            elif action=="interval" and isinstance(value,int) and 5<=value<=600:
                settings=self.store.config()["settings"]; settings["interval"]=value
                self.store.change("settings",settings)
            elif action=="album" and isinstance(value,str) and (not value or value in self.albums()):
                settings=self.store.config()["settings"]; settings["album"]=value
                self.store.change("settings",settings)
            else:
                raise ValueError("Invalid command")
            return self.state()

    def _prune(self, limit, preserve=None):
        files=sorted(self.store.base.joinpath("cache").glob("*.jpg"),key=lambda p:p.stat().st_mtime)
        total=sum(p.stat().st_size for p in files)
        for file in files:
            if total<=limit:
                break
            if file==preserve:
                continue
            total-=file.stat().st_size
            file.unlink(missing_ok=True)

    def media(self, photo_id):
        row = self.store.photo(photo_id)
        if not row:
            raise FileNotFoundError
        cfg = self.store.config()
        if row["source"]!=identity(cfg["source"]):
            raise FileNotFoundError
        limit = cfg["settings"]["cache_mb"]*1024*1024
        key = hashlib.sha256((photo_id+"|"+row["signature"]).encode()).hexdigest()
        path = self.store.base/"cache"/(key+".jpg")
        with self.media_lock:
            if limit and path.exists():
                result=path.read_bytes()
                path.touch()
                self._prune(limit,preserve=path)
                return result
            if not limit:
                self._prune(0)
            with self.source(cfg["source"]).open(row["relative"]) as stream:
                data,meta=render(stream)
            self.store.metadata(photo_id,row["signature"],meta)
            if limit and len(data)<=limit:
                tmp=path.with_suffix(".tmp")
                tmp.write_bytes(data)
                tmp.replace(path)
                self._prune(limit,preserve=path)
            return data
