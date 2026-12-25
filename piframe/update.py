"""Release discovery and signed archive verification (no installation/execution)."""
from datetime import datetime, timezone
import hashlib
import json
import re
import stat
import urllib.error
import urllib.request
import zipfile
from pathlib import PurePosixPath
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

RELEASE_API="https://api.github.com/repos/Drunk3nDud3/PiFrame/releases/latest"
RELEASE_PAGE="https://github.com/Drunk3nDud3/PiFrame/releases"
MAX_ARCHIVE=32*1024*1024
VERSION=re.compile(r"v?(\d{1,5})\.(\d{1,5})\.(\d{1,5})(?:-([a-zA-Z]+)\.(\d{1,5}))?")

def version_key(value):
    m=VERSION.fullmatch(value) if isinstance(value,str) else None
    if not m:raise ValueError("Invalid version")
    a,b,c,label,n=m.groups()
    rank={None:3,"alpha":0,"beta":1,"rc":2}.get(label)
    if rank is None:raise ValueError("Invalid release channel")
    return (int(a),int(b),int(c),rank,int(n or 0))

def check_release(installed,opener=urllib.request.urlopen):
    now=datetime.now(timezone.utc).isoformat()
    result={"checked":now,"state":"error","available":None,"version":""}
    try:
        req=urllib.request.Request(RELEASE_API,headers={"Accept":"application/vnd.github+json","User-Agent":"PiFrame-update-check"})
        with opener(req,timeout=8) as response:
            raw=response.read(256*1024+1)
        if len(raw)>256*1024:raise ValueError("Response too large")
        release=json.loads(raw)
        if release.get("draft") or release.get("prerelease"):raise ValueError("Not a stable release")
        tag=release["tag_name"]
        latest=version_key(tag)
        if latest[3]!=3:raise ValueError("Not a stable version")
        result.update(state="checked",version=tag,available=latest>version_key(installed))
    except urllib.error.HTTPError as error:
        if error.code==404:result.update(state="no_release")
    except (OSError,ValueError,TypeError,KeyError,AttributeError):pass
    return result

def safe_name(name):
    if not isinstance(name,str) or "\\" in name or name.startswith("/") or ":" in name or len(name)>240:
        return False
    parts=name.split("/")
    return len(parts)>0 and all(p not in ("",".","..") and not p.startswith(".") and "\x00" not in p for p in parts)

def allowed_payload(name):
    return safe_name(name) and (name in {"requirements.txt","README.md","CHANGELOG.md"} or
        (name.startswith("piframe/") and PurePosixPath(name).suffix in {".py",".html",".css",".js"} and "__pycache__" not in name.split("/")))

def verify_bundle(stream,public_key,installed):
    """Verify key, signed manifest, paths and every byte. Never extract or execute."""
    key=serialization.load_pem_public_key(public_key)
    if not isinstance(key,Ed25519PublicKey):raise ValueError("Expected Ed25519 public key")
    with zipfile.ZipFile(stream) as archive:
        infos=archive.infolist()
        if len(infos)>256 or sum(i.file_size for i in infos)>64*1024*1024:
            raise ValueError("Archive exceeds limits")
        names=[i.filename for i in infos]
        if len(set(names))!=len(names) or any(not safe_name(n) for n in names):raise ValueError("Unsafe archive paths")
        for info in infos:
            mode=info.external_attr>>16
            if info.is_dir() or stat.S_ISLNK(mode) or info.flag_bits&1:raise ValueError("Unsupported archive entry")
            if info.file_size>16*1024*1024:raise ValueError("Entry too large")
        if not {"manifest.json","manifest.sig"}.issubset(names):raise ValueError("Missing manifest")
        if archive.getinfo("manifest.json").file_size>64*1024 or archive.getinfo("manifest.sig").file_size!=64:
            raise ValueError("Invalid manifest size")
        manifest_bytes=archive.read("manifest.json")
        key.verify(archive.read("manifest.sig"),manifest_bytes)
        manifest=json.loads(manifest_bytes)
        if not isinstance(manifest,dict) or manifest.get("schema")!=1 or manifest.get("project")!="PiFrame":raise ValueError("Invalid manifest")
        version=manifest.get("version")
        if version_key(version)<=version_key(installed):raise ValueError("Not a newer version")
        files=manifest.get("files")
        if not isinstance(files,dict) or set(files)!=set(names)-{"manifest.json","manifest.sig"}:raise ValueError("Unexpected files")
        if not {"piframe/__init__.py","piframe/__main__.py","requirements.txt"}.issubset(files):raise ValueError("Incomplete package")
        for name,expected in files.items():
            if not allowed_payload(name) or not isinstance(expected,str) or not re.fullmatch("[a-f0-9]{64}",expected):
                raise ValueError("Invalid file manifest")
            digest=hashlib.sha256()
            with archive.open(name) as part:
                while chunk:=part.read(64*1024):digest.update(chunk)
            if digest.hexdigest()!=expected:raise ValueError("File checksum mismatch")
        return {"version":version,"files":len(files)}
