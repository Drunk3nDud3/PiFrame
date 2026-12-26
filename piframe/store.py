import copy
import json
import os
import secrets
import sqlite3
import tempfile
import threading
from .schedule import DEFAULT_SCHEDULE
from contextlib import contextmanager
from pathlib import Path

DEFAULT = {
    "source": {"kind": "local", "host": "", "share": "", "folder": "",
               "username": "", "password": "", "encrypt": True},
    "settings": {"interval": 30, "shuffle": True, "fit": "contain", "album": "",
                 "overlay": True, "fields": ["title", "country", "place", "date", "folder"],
                 "flag": True, "folder_mode": "path", "position": "bottom-left",
                 "opacity": 65, "font_size": 24, "duration": 0, "cache_mb": 32,
                 "scan_minutes": 60, "quality": "economy", "prefetch": False, "source_ids": None, "favorites_only": False, "geolocate": True},
    "mqtt": {"enabled": False, "host": "", "port": 1883, "username": "",
             "password": "", "tls": False, "name": "PiFrame"},
    "password_hash": "",
    "auth_epoch": "",
    "schedule": DEFAULT_SCHEDULE,
    "profiles": [],
}

def atomic_json(path, value):
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)

class Store:
    def __init__(self, base):
        self.base = Path(base).resolve()
        self.base.mkdir(mode=0o700, parents=True, exist_ok=True)
        for directory in ("local", "cache"):
            (self.base / directory).mkdir(mode=0o700, exist_ok=True)
        self.lock = threading.RLock()
        self.config_path = self.base / "config.json"
        self._config_cache = None
        self._config_mtime = None
        if not self.config_path.exists():
            atomic_json(self.config_path, {**DEFAULT, "secret": secrets.token_hex(32),
                                          "setup_token": "",
                                          "auth_epoch": secrets.token_hex(16),
                                          "kiosk_token": secrets.token_urlsafe(32),
                                          "device_id": secrets.token_hex(8)})
        if not self.config().get("kiosk_token"):
            self.change("kiosk_token",secrets.token_urlsafe(32))
        self.db = self.base / "index.sqlite3"
        self.revision = 0
        with self.connect() as conn:
            conn.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS photos(
              id TEXT PRIMARY KEY, source TEXT NOT NULL, relative TEXT NOT NULL,
              signature TEXT NOT NULL, meta TEXT NOT NULL DEFAULT '{}');
            CREATE INDEX IF NOT EXISTS photos_source_relative ON photos(source,relative);
            CREATE TABLE IF NOT EXISTS favorites(id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS overrides(
              id TEXT PRIMARY KEY, data TEXT NOT NULL);
            """)
        os.chmod(self.db, 0o600)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.db, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def config(self):
        with self.lock:
            mtime = self.config_path.stat().st_mtime_ns
            if self._config_cache is None or self._config_mtime != mtime:
                cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
                cfg.setdefault("schedule",copy.deepcopy(DEFAULT_SCHEDULE))
                cfg.setdefault("profiles",[])
                cfg.setdefault("auth_epoch","")
                cfg.setdefault("setup_token","")
                cfg.setdefault("update_check",{})
                for key in ("settings", "mqtt"):
                    cfg[key] = {**DEFAULT[key], **cfg.get(key, {})}
                if "sources" not in cfg:
                    old = {**DEFAULT["source"], **cfg.get("source", {})}
                    cfg["sources"] = [{**old, "id":"default", "name":"Lokaler Ordner" if old["kind"]=="local" else "NAS", "enabled":True}]
                cfg["source"] = cfg["sources"][0] if cfg["sources"] else copy.deepcopy(DEFAULT["source"])
                self._config_cache = cfg
                self._config_mtime = mtime
            return copy.deepcopy(self._config_cache)

    def change(self, key, value):
        with self.lock:
            cfg = self.config()
            if key == "source":
                old = cfg["sources"][0] if cfg["sources"] else {"id":"default","enabled":True,"name":"NAS"}
                cfg["sources"] = [{**old, **value}, *cfg["sources"][1:]]
            else:
                cfg[key] = value
            cfg.pop("source",None)
            atomic_json(self.config_path, cfg)
            self._config_cache = None

    def change_many(self, values):
        with self.lock:
            cfg=self.config()
            cfg.update(values)
            cfg.pop("source",None)
            atomic_json(self.config_path,cfg)
            self._config_cache=None

    def enroll(self, token, password_hash):
        with self.lock:
            cfg = self.config()
            if cfg["password_hash"] or not cfg["setup_token"] or not secrets.compare_digest(cfg["setup_token"], token):
                return False
            cfg["password_hash"] = password_hash
            cfg["auth_epoch"] = secrets.token_hex(16)
            cfg["setup_token"] = ""
            cfg.pop("source",None)
            atomic_json(self.config_path, cfg)
            self._config_cache = None
            return True

    def inventory(self, source, entries):
        """Replace the inventory only after a complete, successful scan."""
        with self.connect() as conn:
            conn.execute("CREATE TEMP TABLE seen(id TEXT PRIMARY KEY)")
            for ident, path, sig in entries:
                conn.execute("INSERT INTO seen VALUES (?)", (ident,))
                conn.execute("""
                  INSERT INTO photos(id,source,relative,signature) VALUES (?,?,?,?)
                  ON CONFLICT(id) DO UPDATE SET
                    meta=CASE WHEN photos.signature=excluded.signature THEN photos.meta ELSE '{}' END,
                    signature=excluded.signature, relative=excluded.relative, source=excluded.source
                """, (ident, source, path, sig))
            conn.execute("DELETE FROM photos WHERE source=? AND id NOT IN (SELECT id FROM seen)",(source,))
        self.revision += 1

    def all(self, keys=None, favorites=False):
        if keys is not None and not keys: return []
        sql="SELECT id,relative,source,signature FROM photos"
        args=tuple(keys or ())
        where=[]
        if keys is not None: where.append("source IN ("+",".join("?" for _ in args)+")")
        if favorites: where.append("id IN (SELECT id FROM favorites)")
        if where: sql+=" WHERE "+" AND ".join(where)
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql+" ORDER BY relative COLLATE NOCASE",args)]

    def playlist_ids(self,keys,album="",favorites=False):
        if not keys:return []
        args=list(keys)
        where=["source IN ("+",".join("?" for _ in keys)+")"]
        if favorites:where.append("id IN (SELECT id FROM favorites)")
        if album:
            prefix=album.rstrip("/")+"/"
            where.append("substr(relative,1,?)=?");args.extend([len(prefix),prefix])
        with self.connect() as conn:
            return [row[0] for row in conn.execute(
                "SELECT id FROM photos WHERE "+" AND ".join(where)+" ORDER BY relative COLLATE NOCASE",args)]

    def gallery(self,keys,favorites,q,page):
        if not keys:return 0,[]
        args=list(keys)
        where=["source IN ("+",".join("?" for _ in keys)+")"]
        if favorites:where.append("id IN (SELECT id FROM favorites)")
        if q:where.append("instr(lower(relative),lower(?))>0");args.append(q)
        where_sql=" WHERE "+" AND ".join(where)
        with self.connect() as conn:
            count=conn.execute("SELECT COUNT(*) FROM photos"+where_sql,args).fetchone()[0]
            rows=[dict(row) for row in conn.execute("SELECT id,relative,source FROM photos"+where_sql+
                   " ORDER BY relative COLLATE NOCASE LIMIT 100 OFFSET ?",(*args,(page-1)*100))]
        return count,rows

    def count(self, keys=None):
        if keys is not None and not keys: return 0
        args=tuple(keys or ())
        sql="SELECT COUNT(*) FROM photos"
        if keys is not None: sql+=" WHERE source IN ("+",".join("?" for _ in args)+")"
        with self.connect() as conn: return conn.execute(sql,args).fetchone()[0]

    def remove_source(self, key):
        with self.connect() as conn:
            conn.execute("DELETE FROM photos WHERE source=?",(key,))
        self.revision+=1

    def photo(self, ident):
        with self.connect() as conn:
            row = conn.execute("""SELECT p.*, o.data AS manual, EXISTS(SELECT 1 FROM favorites f WHERE f.id=p.id) AS favorite FROM photos p
                 LEFT JOIN overrides o ON o.id=p.id WHERE p.id=?""", (ident,)).fetchone()
        if row is None:
            return None
        row = dict(row)
        row["automatic"] = json.loads(row["meta"])
        row["manual"] = json.loads(row["manual"] or "{}")
        row["meta"] = {**row["automatic"], **row["manual"]}
        return row

    def metadata(self, ident, signature, meta):
        with self.connect() as conn:
            conn.execute("UPDATE photos SET meta=? WHERE id=? AND signature=?",
                         (json.dumps(meta, ensure_ascii=False), ident, signature))

    def override(self, ident, values):
        with self.connect() as conn:
            conn.execute("INSERT INTO overrides VALUES (?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                         (ident, json.dumps(values, ensure_ascii=False)))

    def favorite(self, ident, enabled):
        with self.connect() as conn:
            if enabled:
                conn.execute("INSERT OR IGNORE INTO favorites SELECT id FROM photos WHERE id=?",(ident,))
            else:
                conn.execute("DELETE FROM favorites WHERE id=?",(ident,))
        self.revision+=1
