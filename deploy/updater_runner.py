"""Root-owned, narrowly scoped installer for signed code-only PiFrame updates."""
import argparse
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

# Installed alongside a root-owned fixed copy of the signature verifier.
library=Path(__file__).with_name("update_verify.py")
if not library.exists():library=Path(__file__).resolve().parents[1]/"piframe"/"update.py"
spec=importlib.util.spec_from_file_location("update_verify",library)
verifier=importlib.util.module_from_spec(spec);spec.loader.exec_module(verifier)

def sync_dir(path):
    fd=os.open(path,os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)

def write_json(path,obj):
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix=".status-")
    try:
        with os.fdopen(fd,"w") as f:json.dump(obj,f);f.flush();os.fsync(f.fileno())
        os.chmod(tmp,0o644);os.replace(tmp,path);sync_dir(path.parent)
    finally:Path(tmp).unlink(missing_ok=True)

class Services:
    def __init__(self,root):self.root=root
    def systemctl(self,*args,check=True):
        return subprocess.run(["/usr/bin/systemctl",*args],check=check,timeout=50,
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def kiosk(self):
        return self.systemctl("is-active","--quiet","piframe-kiosk.service",check=False).returncode==0
    def stop(self,kiosk):
        if kiosk:self.systemctl("stop","piframe-kiosk.service")
        self.systemctl("stop","piframe.service")
    def start(self,kiosk):
        self.systemctl("start","piframe.service")
        if kiosk:self.systemctl("start","piframe-kiosk.service")
    def state(self,action,token):
        subprocess.run(["/usr/sbin/runuser","-u","piframe","--",str(self.root/"venv/bin/python"),
            "-I",str(self.root/"updater/state_backup.py"),action,token],check=True,timeout=60,cwd="/",
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def health(self,version,kiosk):
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline=time.monotonic()+45
        while time.monotonic()<deadline:
            try:
                with opener.open("http://127.0.0.1:8080/healthz",timeout=3) as r:
                    status=json.loads(r.read(4096))
                if status.get("version")==version and status.get("ok") is True and (not kiosk or self.kiosk()):
                    return True
            except Exception:pass
            time.sleep(2)
        return False

class Installer:
    def __init__(self,root,status_root,services):
        self.root=Path(root);self.releases=self.root/"releases"
        self.status_root=Path(status_root);self.services=services
        self.journal=self.status_root/"transaction.json"
    def status(self,stage,message,**extra):
        write_json(self.status_root/"status.json",{"stage":stage,"message":message,**extra})
    def current(self):
        path=(self.root/"current").resolve(strict=True)
        if path.parent!=self.releases.resolve():raise ValueError("Invalid current release")
        verifier.version_key(path.name)
        return path.name
    def switch(self,version):
        verifier.version_key(version)
        path=self.releases/version
        if not path.is_dir() or path.is_symlink():raise ValueError("Missing release")
        link=self.root/(".current-"+secrets.token_hex(8))
        try:
            link.symlink_to(Path("releases")/version,target_is_directory=True)
            os.replace(link,self.root/"current");sync_dir(self.root)
        finally:link.unlink(missing_ok=True)
    def clear_journal(self):
        self.journal.unlink(missing_ok=True);sync_dir(self.status_root)
    def recover(self):
        if not self.journal.exists():
            if verifier.job_status(self.status_root).get("stage") in ("verifying","backup","installing","health_check","recovery_required"):
                self.status("rejected","Vorheriges Update wurde unterbrochen; bitte erneut prüfen.",version=self.current())
            return False
        txn=json.loads(self.journal.read_text())
        previous=txn["previous"];verifier.version_key(previous)
        if not isinstance(txn.get("backup_ready"),bool):raise ValueError("Invalid update journal")
        self.switch(previous)
        if txn["backup_ready"]:self.services.state("restore",txn["token"])
        target=txn.get("target")
        if target and target!=previous:
            verifier.version_key(target)
            failed=self.releases/target
            if failed.is_dir() and not failed.is_symlink():shutil.rmtree(failed)
            sync_dir(self.releases)
        self.clear_journal()
        self.status("rolled_back","Unterbrochenes Update wurde zurückgenommen.",version=previous)
        return True
    def apply(self,bundle,key):
        if self.journal.exists():raise RuntimeError("Pending recovery")
        previous=self.current()
        self.status("verifying","Signatur und Paket werden geprüft.")
        staged=None;new=None;txn=None;new_created=False
        try:
            with Path(bundle).open("rb") as stream:
                info=verifier.verify_bundle(stream,key,previous)
                version=info["version"]
                new=self.releases/version
                if new.exists():raise ValueError("Release directory already exists")
                stream.seek(0)
                with zipfile.ZipFile(stream) as archive:
                    if archive.read("requirements.txt")!=(self.root/"requirements.txt").read_bytes():
                        raise ValueError("Dependencies changed; manual installation required")
                    staged=Path(tempfile.mkdtemp(prefix=".stage-",dir=self.releases))
                    for file in archive.infolist():
                        if file.filename in ("manifest.json","manifest.sig"):continue
                        if not verifier.allowed_payload(file.filename):raise ValueError("Unexpected payload")
                        target=staged.joinpath(*file.filename.split("/"))
                        target.parent.mkdir(parents=True,exist_ok=True)
                        with archive.open(file) as src,target.open("xb") as dst:
                            shutil.copyfileobj(src,dst,64*1024);dst.flush();os.fsync(dst.fileno())
                        os.chmod(target,0o644)
                    os.chmod(staged,0o755)
                    for directory,_,_ in os.walk(staged,topdown=False):
                        os.chmod(directory,0o755)
                        sync_dir(directory)
                    os.rename(staged,new);staged=None;new_created=True;sync_dir(self.releases)
            txn={"previous":previous,"target":version,"token":secrets.token_hex(12),
                 "backup_ready":False,"kiosk":self.services.kiosk()}
            write_json(self.journal,txn)
            self.status("backup","Dienste werden gestoppt; Konfiguration und Datenbank werden gesichert.",version=version)
            self.services.stop(txn["kiosk"])
            self.services.state("snapshot",txn["token"])
            txn["backup_ready"]=True;write_json(self.journal,txn)
            self.status("installing","Neue Version wird aktiviert.",version=version)
            self.switch(version)
            self.services.start(txn["kiosk"])
            self.status("health_check","Neue Version wird geprüft.",version=version)
            if not self.services.health(version,txn["kiosk"]):raise RuntimeError("Health check failed")
            self.clear_journal()
            self.status("complete","Update erfolgreich installiert.",version=version,previous=previous)
            return True
        except Exception as error:
            if txn is not None:
                try:
                    self.services.stop(txn["kiosk"])
                    self.switch(previous)
                    if txn["backup_ready"]:self.services.state("restore",txn["token"])
                    self.services.start(txn["kiosk"])
                    if not self.services.health(previous,txn["kiosk"]):raise RuntimeError("Rollback health failed")
                    self.clear_journal()
                    self.status("rolled_back","Update fehlgeschlagen; vorherige Version und Daten wiederhergestellt.",version=previous)
                except Exception:
                    self.status("recovery_required","Automatische Wiederherstellung nicht bestätigt. Neustart oder Administratorprüfung erforderlich.",version=previous)
                    return False
            else:
                message="Paket abgelehnt. Signatur, Version oder Anforderungen prüfen."
                if str(error).startswith("Dependencies changed"):message="Abhängigkeiten haben sich geändert. Dieses Update benötigt eine manuelle Installation."
                self.status("rejected",message,version=previous)
            if new_created and new is not None and new.exists() and new.name!=self.current():shutil.rmtree(new)
            return False
        finally:
            if staged is not None:shutil.rmtree(staged,ignore_errors=True)

def take_request(inbox,destination):
    """Treat the web-writable request as hostile; copy once into a root-owned file."""
    dirfd=os.open(inbox,os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fd=os.open("request.zip",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=dirfd)
        try:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size>verifier.MAX_ARCHIVE:raise ValueError("Invalid request")
            total=0
            with os.fdopen(fd,"rb",closefd=False) as src,destination.open("xb") as dst:
                while data:=src.read(128*1024):
                    total+=len(data)
                    if total>verifier.MAX_ARCHIVE:raise ValueError("Request too large")
                    dst.write(data)
                dst.flush();os.fsync(dst.fileno())
        finally:os.close(fd)
    finally:
        try:os.unlink("request.zip",dir_fd=dirfd)
        finally:os.close(dirfd)

def main():
    p=argparse.ArgumentParser();p.add_argument("--recover",action="store_true");args=p.parse_args()
    root=Path("/opt/piframe");status=Path("/var/lib/piframe-update-status")
    installer=Installer(root,status,Services(root))
    with open(status/"lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if args.recover:
            installer.recover();return
        with tempfile.TemporaryDirectory(dir=root,prefix=".update-") as work:
            package=Path(work)/"package.zip"
            try:
                take_request("/var/lib/piframe-update-inbox",package)
                keypath=Path("/etc/piframe/update-public-key.pem")
                info=keypath.stat()
                if info.st_uid!=0 or info.st_mode&0o022 or not stat.S_ISREG(info.st_mode) or info.st_size>65536:
                    raise ValueError("Invalid trust key permissions")
                key=keypath.read_bytes()
                if not installer.apply(package,key):sys.exit(1)
            except Exception:
                installer.status("rejected","Update-Anfrage konnte nicht verarbeitet werden.")
                sys.exit(1)
if __name__=="__main__":main()
