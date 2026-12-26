import io
import json
import hashlib
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from piframe import backup, update, profiles, schedule
from piframe.app import create_app
from piframe.store import Store
from piframe.source import identity,ident

class SystemTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        from piframe.store import Store
        Store(self.temp.name).change("setup_token","legacy-test-setup-token")
        self.app=create_app(self.temp.name)
        self.store=self.app.extensions["piframe_store"]
        self.engine=self.app.extensions["piframe_engine"]
        self.client=self.app.test_client();self.client.get("/setup")
        with self.client.session_transaction() as s:csrf=s["csrf"]
        self.client.post("/setup",data={"csrf":csrf,"token":self.store.config()["setup_token"],
                         "password":"test-password-1234","confirmation":"test-password-1234"})
        self.client.get("/")
        with self.client.session_transaction() as s:self.csrf=s["csrf"]
    def tearDown(self):
        import time
        self.engine.closed.set()
        until=time.monotonic()+3
        while self.engine.scanning and time.monotonic()<until:time.sleep(.02)
        self.temp.cleanup()

    def schedule_rule(self):
        from copy import deepcopy
        rule=deepcopy(schedule.DEFAULT_SCHEDULE);rule["enabled"]=True
        for day in rule["days"].values():day["enabled"]=False
        rule["days"]["0"]={"enabled":True,"start":"22:00","end":"06:00"}
        return schedule.validate(rule)

    def test_schedule_overnight_and_timezone(self):
        rule=self.schedule_rule()
        # Monday 21:00 UTC in winter is 22:00 Berlin.
        mon=datetime(2026,1,5,21,tzinfo=timezone.utc)
        self.assertTrue(schedule.allowed(rule,mon))
        self.assertTrue(schedule.allowed(rule,datetime(2026,1,6,4,59,tzinfo=timezone.utc)))
        self.assertFalse(schedule.allowed(rule,datetime(2026,1,6,5,tzinfo=timezone.utc)))
        self.assertFalse(schedule.allowed(rule,datetime(2026,1,5,20,59,tzinfo=timezone.utc)))
        # In summer UTC+2, same local start happens at 20:00 UTC.
        self.assertTrue(schedule.allowed(rule,datetime(2026,7,6,20,tzinfo=timezone.utc)))

    def test_schedule_manual_override_until_transition(self):
        self.store.change("schedule",self.schedule_rule())
        with patch("piframe.engine.allowed",return_value=False):
            self.assertFalse(self.engine.state()["display"])
            self.assertTrue(self.engine.control("display",True)["display"])
            self.assertTrue(self.engine.state()["schedule_override"])
        with patch("piframe.engine.allowed",return_value=True):
            state=self.engine.state();self.assertTrue(state["display"]);self.assertFalse(state["schedule_override"])
            self.assertFalse(self.engine.control("display",False)["display"])
            self.assertTrue(self.engine.control("schedule_resume")["display"])

    def test_profiles_snapshot_apply_and_form(self):
        self.assertEqual(self.client.get("/profiles").status_code,200)
        self.client.post("/profiles",data={"csrf":self.csrf,"action":"save","name":"Urlaub"})
        profile=self.store.config()["profiles"][0]
        self.engine.control("interval",90)
        self.engine.control("favorites_only",True)
        self.client.post("/profiles",data={"csrf":self.csrf,"action":"apply","profile":profile["id"]})
        self.assertEqual(self.store.config()["settings"]["interval"],30)
        self.assertFalse(self.store.config()["settings"]["favorites_only"])
        self.assertNotIn("cache_mb",profile["settings"])
        self.assertEqual(self.client.get("/schedule").status_code,200)
        self.assertEqual(self.client.get("/system").status_code,200)

    def test_secret_free_backup_restore(self):
        local=self.store.config()["sources"][0]
        nas={**local,"id":"nas2","kind":"smb","name":"Test","host":"test.local","share":"Photos","folder":"","username":"reader","password":"EXCLUDED-SECRET"}
        self.store.change("sources",[local,nas])
        key=identity(local);i=ident(key,"demo.jpg")
        self.store.inventory(key,[(i,"demo.jpg","1:2")])
        self.store.favorite(i,True);self.store.override(i,{"title":"Urlaub","country":"SE"})
        hashed=self.store.config()["password_hash"]
        response=self.client.post("/system/backup",data={"csrf":self.csrf})
        self.assertEqual(response.status_code,200);data=response.data
        self.assertNotIn(b"EXCLUDED-SECRET",data);self.assertNotIn(hashed.encode(),data)
        self.assertNotIn(self.store.config()["secret"].encode(),data)
        self.store.favorite(i,False)
        self.store.change("sources",[local])
        with patch.object(self.engine,"request_rescan"):
            r=self.client.post("/system/restore",data={"csrf":self.csrf,"confirm":"on","backup":(io.BytesIO(data),"backup.json")})
        self.assertEqual(r.status_code,302)
        cfg=self.store.config()
        self.assertTrue(self.store.photo(i)["favorite"])
        self.assertFalse(cfg["sources"][1]["enabled"])
        self.assertEqual(cfg["sources"][1]["password"],"")
        self.assertEqual(cfg["password_hash"],hashed)
        self.assertTrue((Path(self.temp.name)/"backup-before-restore.json").exists())

    def test_backup_cannot_redirect_password(self):
        local=self.store.config()["sources"][0]
        nas={**local,"id":"nas2","kind":"smb","name":"NAS","host":"nas.local","share":"Photos","folder":"","username":"reader","password":"SECRET"}
        self.store.change("sources",[nas])
        obj=backup.portable(self.store);obj["sources"][0]["host"]="different.local"
        checked=backup.load(json.dumps(obj).encode())
        self.assertEqual(backup.restore(self.store,checked),1)
        self.assertFalse(self.store.config()["sources"][0]["enabled"])
        self.assertEqual(self.store.config()["sources"][0]["password"],"")

    @staticmethod
    def bundle(key,version="0.1.0-alpha.6",tamper=False,unsafe=False):
        files={"piframe/__init__.py":b"VERSION","piframe/__main__.py":b"CODE","requirements.txt":b"flask"}
        if unsafe:files["../escape.py"]=b"bad"
        manifest=json.dumps({"project":"PiFrame","schema":1,"version":version,
                       "files":{n:hashlib.sha256(v).hexdigest() for n,v in files.items()}}).encode()
        out=io.BytesIO()
        with zipfile.ZipFile(out,"w") as a:
            a.writestr("manifest.json",manifest);a.writestr("manifest.sig",key.sign(manifest))
            for n,v in files.items():a.writestr(n,v+b"modified" if tamper and n=="requirements.txt" else v)
        out.seek(0)
        return out
    def test_signed_bundle_verified_and_rejected(self):
        key=Ed25519PrivateKey.generate()
        public=key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo)
        self.assertEqual(update.verify_bundle(self.bundle(key),public,"0.1.0-alpha.3")["files"],3)
        for invalid in (self.bundle(key,tamper=True),self.bundle(key,unsafe=True),self.bundle(key,version="0.1.0-alpha.1"),self.bundle(Ed25519PrivateKey.generate())):
            with self.assertRaises(Exception):update.verify_bundle(invalid,public,"0.1.0-alpha.3")

    def test_signed_bundle_web_verification(self):
        import os
        key=Ed25519PrivateKey.generate()
        public=key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo)
        keypath=Path(self.temp.name)/"test-verification-key.pem"
        keypath.write_bytes(public)
        with patch.dict(os.environ,{"PIFRAME_UPDATE_KEY":str(keypath)}):
            r=self.client.post("/system/verify-update",data={"csrf":self.csrf,
                "bundle":(self.bundle(key),"signed-test.zip")},follow_redirects=True)
            self.assertIn(b"Paket wurde nicht installiert",r.data)
            r=self.client.post("/system/verify-update",data={"csrf":self.csrf,
                "bundle":(self.bundle(key,tamper=True),"tampered.zip")},follow_redirects=True)
            self.assertIn("Updatepaket abgelehnt".encode(),r.data)
        self.assertEqual(self.store.config()["profiles"],[])

    def test_signed_web_queue_and_health(self):
        import os
        from piframe import __version__
        key=Ed25519PrivateKey.generate()
        public=key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo)
        keypath=Path(self.temp.name)/"test-verification-key.pem"
        inbox=Path(self.temp.name)/"inbox";inbox.mkdir()
        keypath.write_bytes(public)
        with patch.dict(os.environ,{"PIFRAME_UPDATE_KEY":str(keypath),"PIFRAME_UPDATE_INBOX":str(inbox),"PIFRAME_UPDATE_STATUS":str(inbox)}):
            r=self.client.post("/system/install-update",data={"csrf":self.csrf,"confirm":"on","bundle":(self.bundle(key),"signed-test.zip")},follow_redirects=True)
            self.assertIn(b"zur Installation vorgemerkt",r.data)
            self.assertTrue((inbox/"request.zip").exists())
            r=self.client.post("/system/install-update",data={"csrf":self.csrf,"confirm":"on","bundle":(self.bundle(key),"duplicate.zip")},follow_redirects=True)
            self.assertIn(b"Update nicht eingereiht",r.data)
        self.assertEqual(self.client.get("/healthz").json,{"ok":True,"version":__version__})
        self.assertEqual(self.client.get("/healthz",environ_base={"REMOTE_ADDR":"192.168.1.2"}).status_code,403)

    def test_release_check_and_system_auth(self):
        class Fake(io.BytesIO):
            def __enter__(self):return self
            def __exit__(self,*args):self.close()
        result=update.check_release("0.1.0-alpha.3",lambda req,timeout:Fake(b'{"tag_name":"v0.1.0","draft":false,"prerelease":false}'))
        self.assertTrue(result["available"])
        with patch("piframe.update.check_release",return_value=result):
            self.client.post("/system/check-update",data={"csrf":self.csrf})
        self.assertEqual(self.store.config()["update_check"]["version"],"v0.1.0")
        anon=self.app.test_client()
        self.assertEqual(anon.get("/system").status_code,302)
        self.assertEqual(anon.post("/system/backup",data={}).status_code,403)
