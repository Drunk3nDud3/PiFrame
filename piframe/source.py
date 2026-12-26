"""Read-only sources. Only filenames and stat data are fetched during indexing."""
from contextlib import contextmanager
import hashlib
import ntpath
import os
from pathlib import Path, PurePosixPath
import re
import smbclient

EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".tif", ".tiff", ".bmp"}
MAX_FILES = 100_000

def safe_parts(value):
    value = value.replace("\\", "/").strip("/")
    if not value:
        return []
    parts = value.split("/")
    if any(p in {"", ".", ".."} or ":" in p or "\x00" in p for p in parts):
        raise ValueError("Invalid folder path")
    return parts

def validate_source(source):
    if source["kind"] not in {"local", "smb"}:
        raise ValueError("Invalid source type")
    if source["kind"] == "smb":
        if not re.fullmatch(r"[a-zA-Z0-9._-]{1,253}", source["host"]):
            raise ValueError("Enter a NAS hostname or IPv4 address, not a URL")
        if not source["share"] or len(safe_parts(source["share"])) != 1 or any(c in source["share"] for c in "/\\"):
            raise ValueError("Enter one SMB share name")
        safe_parts(source["folder"])
        if not source["username"]:
            raise ValueError("Enter the NAS username")
    return source

def identity(cfg):
    value = "|".join(str(cfg[k]) for k in ("kind", "host", "share", "folder", "username"))
    return hashlib.sha256(value.encode()).hexdigest()

def ident(source_key, relative):
    return hashlib.sha256((source_key + "\x00" + relative).encode()).hexdigest()

class Source:
    def __init__(self, local, cfg):
        self.local = Path(local).resolve()
        self.config = validate_source(cfg)
        self.key = identity(cfg)

    @contextmanager
    def session(self):
        if self.config["kind"] == "local":
            yield {}
            return
        c = self.config
        connections = {}
        try:
            smbclient.register_session(c["host"], username=c["username"], password=c["password"],
                                       encrypt=True if c["encrypt"] else None,
                                       connection_timeout=10, connection_cache=connections,
                                       require_signing=True)
            yield {"connection_cache": connections}
        finally:
            smbclient.reset_connection_cache(fail_on_error=False, connection_cache=connections)

    def root(self):
        c = self.config
        return "\\\\" + c["host"] + "\\" + "\\".join([c["share"], *safe_parts(c["folder"])])

    def test(self):
        with self.session() as args:
            if self.config["kind"] == "smb":
                with smbclient.scandir(self.root(), **args) as iterator:
                    next(iterator, None)
            else:
                next(self.local.iterdir(), None)

    def entries(self):
        with self.session() as args:
            if self.config["kind"] == "local":
                def fail(e):
                    raise e
                for directory, dirs, files in os.walk(self.local, followlinks=False, onerror=fail):
                    dirs[:] = sorted(d for d in dirs if not Path(directory, d).is_symlink())
                    for filename in sorted(files):
                        path = Path(directory, filename)
                        if path.is_symlink() or path.suffix.lower() not in EXTENSIONS:
                            continue
                        stat = path.stat()
                        if not path.is_file():
                            continue
                        rel = path.relative_to(self.local).as_posix()
                        yield ident(self.key, rel), rel, f"{stat.st_size}:{stat.st_mtime_ns}"
            else:
                root = self.root()
                def fail(e):
                    raise e
                for directory, dirs, files in smbclient.walk(root, follow_symlinks=False, onerror=fail, **args):
                    dirs.sort()
                    for filename in sorted(files):
                        if PurePosixPath(filename).suffix.lower() not in EXTENSIONS:
                            continue
                        path = ntpath.join(directory, filename)
                        info = smbclient.stat(path, follow_symlinks=False, **args)
                        if not __import__("stat").S_ISREG(info.st_mode):
                            continue
                        rel = ntpath.relpath(path, root).replace("\\", "/")
                        safe_parts(rel)
                        yield ident(self.key, rel), rel, f"{info.st_size}:{info.st_mtime_ns}"

    @contextmanager
    def open(self, relative):
        parts = safe_parts(relative)
        if not parts:
            raise ValueError("Missing filename")
        with self.session() as args:
            if self.config["kind"] == "smb":
                with smbclient.open_file(ntpath.join(self.root(), *parts), mode="rb", **args) as f:
                    yield f
            else:
                path = self.local.joinpath(*parts)
                if path.resolve() != path or not path.is_relative_to(self.local):
                    raise ValueError("Unsafe path")
                with path.open("rb") as f:
                    yield f
