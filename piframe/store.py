import json
import os
import secrets
import sqlite3
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

DEFAULT = {
    "source": {"kind": "local", "host": "", "share": "", "folder": "",
               "username": "", "password": "", "encrypt": True},
    "settings": {"interval": 30, "shuffle": True, "fit": "contain", "album": "",
                 "overlay": True, "fields": ["title", "country", "place", "date", "folder"],
                 "flag": True, "folder_mode": "path", "position": "bottom-left",
                 "opacity": 65, "font_size": 24, "duration": 0, "cache_mb": 64,
                 "scan_minutes": 30},
    "mqtt": {"enabled": False, "host": "", "port": 1883, "username": "",
             "password": "", "tls": False, "name": "PiFrame"},
    "password_hash": "",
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
        if not self.config_path.exists():
            atomic_json(self.config_path, {**DEFAULT, "secret": secrets.token_hex(32),
                                          "setup_token": secrets.token_urlsafe(24),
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
            cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
            for key in ("source", "settings", "mqtt"):
                cfg[key] = {**DEFAULT[key], **cfg.get(key, {})}
            return cfg

    def change(self, key, value):
        with self.lock:
            cfg = self.config()
            cfg[key] = value
            atomic_json(self.config_path, cfg)

    def enroll(self, token, password_hash):
        with self.lock:
            cfg = self.config()
            if cfg["password_hash"] or not secrets.compare_digest(cfg["setup_token"], token):
                return False
            cfg["password_hash"] = password_hash
            cfg["setup_token"] = ""
            atomic_json(self.config_path, cfg)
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
            conn.execute("DELETE FROM photos WHERE id NOT IN (SELECT id FROM seen)")
        self.revision += 1

    def all(self):
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT id,relative,source,signature FROM photos ORDER BY relative COLLATE NOCASE")]

    def photo(self, ident):
        with self.connect() as conn:
            row = conn.execute("""SELECT p.*, o.data AS manual FROM photos p
                 LEFT JOIN overrides o ON o.id=p.id WHERE p.id=?""", (ident,)).fetchone()
        if row is None:
            return None
        row = dict(row)
        row["meta"] = {**json.loads(row["meta"]), **json.loads(row.pop("manual") or "{}")}
        return row

    def metadata(self, ident, signature, meta):
        with self.connect() as conn:
            conn.execute("UPDATE photos SET meta=? WHERE id=? AND signature=?",
                         (json.dumps(meta, ensure_ascii=False), ident, signature))

    def override(self, ident, values):
        with self.connect() as conn:
            conn.execute("INSERT INTO overrides VALUES (?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                         (ident, json.dumps(values, ensure_ascii=False)))
