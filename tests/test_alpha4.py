import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from piframe import geo, update
from deploy import state_backup
from deploy.updater_runner import Installer, take_request, write_json

OLD="0.1.0-alpha.4"
NEW="0.1.0-alpha.5"

def package(key, requirements=b"flask", version=NEW):
    payload={"piframe/__init__.py":f'__version__ = "{version}"'.encode(),
             "piframe/__main__.py":b"pass", "piframe/templates/frame.html":b"hello",
             "requirements.txt":requirements}
    manifest=json.dumps({"project":"PiFrame","schema":1,"version":version,
                         "files":{n:hashlib.sha256(v).hexdigest() for n,v in payload.items()}}).encode()
    file=io.BytesIO()
    with zipfile.ZipFile(file,"w") as archive:
        archive.writestr("manifest.json",manifest)
        archive.writestr("manifest.sig",key.sign(manifest))
        for name,val in payload.items():archive.writestr(name,val)
    file.seek(0)
    return file

class FakeServices:
    def __init__(self,base,healthy=True):
        self.base=base;self.healthy=healthy;self.events=[]
    def kiosk(self):return True
    def stop(self,kiosk):self.events.append(("stop",kiosk))
    def start(self,kiosk):self.events.append(("start",kiosk))
    def state(self,action,token):
        self.events.append((action,token))
        getattr(state_backup,action)(self.base,token)
    def health(self,version,kiosk):
        self.events.append(("health",version))
        if version==NEW and not self.healthy:
            (self.base/"config.json").write_text("bad migration")
            with sqlite3.connect(self.base/"index.sqlite3") as c:c.execute("DELETE FROM photos")
            return False
        return True

class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name);self.root=self.base/"app";self.status=self.base/"status";self.data=self.base/"data"
        (self.root/"releases"/OLD).mkdir(parents=True)
        (self.root/"current").symlink_to(Path("releases")/OLD,target_is_directory=True)
        self.status.mkdir();self.data.mkdir()
        (self.root/"requirements.txt").write_bytes(b"flask")
        (self.data/"config.json").write_text("original")
        with sqlite3.connect(self.data/"index.sqlite3") as c:
            c.execute("CREATE TABLE photos(id INTEGER)")
            c.execute("INSERT INTO photos VALUES (1)")
        self.key=Ed25519PrivateKey.generate()
        self.public=self.key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo)
        self.file=self.base/"bundle.zip";self.file.write_bytes(package(self.key).read())
        self.services=FakeServices(self.data);self.installer=Installer(self.root,self.status,self.services)
    def result(self):return update.job_status(self.status)["stage"]
    def test_signed_update_success_with_restrictive_umask(self):
        old=os.umask(0o077)
        try:self.assertTrue(self.installer.apply(self.file,self.public))
        finally:os.umask(old)
        self.assertEqual(self.installer.current(),NEW)
        self.assertEqual(self.result(),"complete")
        self.assertTrue((self.root/"releases"/OLD).is_dir())
        self.assertFalse(self.installer.journal.exists())
        self.assertEqual((self.root/"current/piframe/templates").stat().st_mode&0o777,0o755)
        self.assertEqual((self.root/"current/piframe/templates/frame.html").stat().st_mode&0o777,0o644)
    def test_failed_health_restores_config_and_database(self):
        self.services.healthy=False
        self.assertFalse(self.installer.apply(self.file,self.public))
        self.assertEqual(self.installer.current(),OLD)
        self.assertEqual(self.result(),"rolled_back")
        self.assertEqual((self.data/"config.json").read_text(),"original")
        with sqlite3.connect(self.data/"index.sqlite3") as c:self.assertEqual(c.execute("SELECT id FROM photos").fetchall(),[(1,)])
        self.assertTrue((self.root/"releases"/OLD).is_dir())
        self.assertFalse((self.root/"releases"/NEW).exists())
    def test_incompatible_or_already_staged_release_never_stops_service(self):
        self.file.write_bytes(package(self.key,b"other").read())
        self.assertFalse(self.installer.apply(self.file,self.public))
        self.assertEqual(self.result(),"rejected")
        self.assertEqual(self.services.events,[])
        (self.root/"releases"/NEW).mkdir()
        self.file.write_bytes(package(self.key).read())
        self.assertFalse(self.installer.apply(self.file,self.public))
        self.assertTrue((self.root/"releases"/NEW).exists())
    def test_interrupted_transaction_recovery(self):
        token="a"*24
        state_backup.snapshot(self.data,token)
        (self.root/"releases"/NEW).mkdir()
        self.installer.switch(NEW)
        (self.data/"config.json").write_text("changed")
        write_json(self.installer.journal,{"previous":OLD,"target":NEW,"token":token,"backup_ready":True,"kiosk":True})
        self.assertTrue(self.installer.recover())
        self.assertEqual(self.installer.current(),OLD)
        self.assertEqual((self.data/"config.json").read_text(),"original")
        self.assertEqual(self.result(),"rolled_back")
        self.assertFalse((self.root/"releases"/NEW).exists())
    def test_queue_and_root_reverification(self):
        inbox=self.base/"inbox";inbox.mkdir()
        self.assertEqual(update.enqueue(package(self.key),self.public,OLD,inbox)["version"],NEW)
        with self.assertRaises(FileExistsError):update.enqueue(package(self.key),self.public,OLD,inbox)
        copy=self.base/"private.zip"
        take_request(inbox,copy)
        self.assertFalse((inbox/"request.zip").exists())
        self.assertTrue(self.installer.apply(copy,self.public))
    def test_symlink_and_untrusted_url_rejected(self):
        inbox=self.base/"inbox";inbox.mkdir()
        (inbox/"request.zip").symlink_to(self.file)
        with self.assertRaises(OSError):take_request(inbox,self.base/"private.zip")
        self.assertTrue(self.file.exists())
        self.assertFalse(update.valid_asset("https://evil.example/PiFrame-update.zip","v1.0.0"))
        with self.assertRaises(ValueError):update.download_asset("https://evil.example/PiFrame-update.zip","v1.0.0")
        self.assertTrue(update.valid_asset("https://github.com/Drunk3nDud3/PiFrame/releases/download/v1.0.0/PiFrame-update.zip","v1.0.0"))

class GeoTests(unittest.TestCase):
    def test_offline_nearest_and_uncertain_border(self):
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/"geo.sqlite3"
            geo.create_index(target,[{"name":"Celle","countrycode":"DE","latitude":52.62,"longitude":10.08},
                {"name":"Border A","countrycode":"DE","latitude":48,"longitude":7},
                {"name":"Border B","countrycode":"FR","latitude":48,"longitude":7.01}])
            result=geo.nearest(target,52.62,10.08)
            self.assertEqual(result["geo_place"],"Celle")
            self.assertEqual(result["geo_country"],"DE")
            border=geo.nearest(target,48,7.004)
            self.assertEqual(border["geo_country"],"")
            self.assertNotIn("geo_place",geo.nearest(target,0,0))
            self.assertEqual(geo.nearest(target,100,0),{})
            self.assertEqual(geo.Geocoder(d).resolve({"geo_checked":1,"latitude":52.62,"longitude":10.08}),{})
