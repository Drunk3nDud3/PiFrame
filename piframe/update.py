"""Release discovery, signed archive verification and unprivileged update queue."""
from datetime import datetime, timezone
import hashlib
import json
import re
import stat
import urllib.error
import urllib.request
from urllib.parse import urlsplit,quote
import os
import tempfile
from pathlib import Path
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
        for asset in release.get("assets",[]):
            if isinstance(asset,dict) and asset.get("name")=="PiFrame-update.zip":
                url=asset.get("browser_download_url","")
                if valid_asset(url,tag) and isinstance(asset.get("size"),int) and asset["size"]<=MAX_ARCHIVE:
                    result["asset"]=url
                    break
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


def valid_asset(url,tag):
    try:
        version_key(tag)
        u=urlsplit(url)
        return u.scheme=="https" and u.netloc=="github.com" and not u.query and not u.fragment and u.path=="/Drunk3nDud3/PiFrame/releases/download/"+quote(tag,safe="")+"/PiFrame-update.zip"
    except (ValueError,TypeError,AttributeError):return False

class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        u=urlsplit(newurl)
        if u.scheme!="https" or u.hostname not in {"github.com","release-assets.githubusercontent.com","objects.githubusercontent.com"} or u.username or u.password or u.port not in (443,None):
            raise ValueError("Unexpected update redirect")
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def download_asset(url,tag,opener=None):
    if not valid_asset(url,tag):raise ValueError("Invalid release asset")
    opener=opener or urllib.request.build_opener(SafeRedirect())
    req=urllib.request.Request(url,headers={"User-Agent":"PiFrame-update","Accept":"application/octet-stream"})
    temp=tempfile.SpooledTemporaryFile(max_size=512*1024)
    try:
        with opener.open(req,timeout=20) as response:
            total=0
            while chunk:=response.read(128*1024):
                total+=len(chunk)
                if total>MAX_ARCHIVE:raise ValueError("Update too large")
                temp.write(chunk)
        temp.seek(0)
        return temp
    except Exception:temp.close();raise

def enqueue(stream,public_key,installed,inbox,expected=None):
    """Precheck exact uploaded bytes, then atomically queue; root re-verifies independently."""
    inbox=Path(inbox)
    if not inbox.is_dir():raise ValueError("Updater not installed")
    fd,temp=tempfile.mkstemp(dir=inbox,prefix=".incoming-")
    try:
        with os.fdopen(fd,"w+b") as output:
            total=0
            while chunk:=stream.read(128*1024):
                total+=len(chunk)
                if total>MAX_ARCHIVE:raise ValueError("Package exceeds limit")
                output.write(chunk)
            output.flush();os.fsync(output.fileno());output.seek(0)
            info=verify_bundle(output,public_key,installed)
            if expected and version_key(info["version"])!=version_key(expected):raise ValueError("Release tag mismatch")
        os.link(temp,inbox/"request.zip") # fails without overwriting an existing queued job
        return info
    finally:Path(temp).unlink(missing_ok=True)

def job_status(status_dir):
    try:
        path=Path(status_dir)/"status.json"
        if path.stat().st_size>64*1024:return {}
        data=json.loads(path.read_text())
        if isinstance(data,dict):return data
    except (OSError,ValueError):pass
    return {}
