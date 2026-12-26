"""Fresh unprotected setup, optional login and delayed-NAS boot recovery."""
import configparser
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from piframe import __version__
from piframe.app import create_app
from piframe.source import Source, identity, ident
from piframe.store import Store

ROOT=Path(__file__).resolve().parents[1]
PASSWORD="first-test-password-2026"
NEW_PASSWORD="second-test-password-2026"

class FirstInstallTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.app=create_app(self.temp.name)
        self.app.testing=True
        self.store=self.app.extensions["piframe_store"]
        self.engine=self.app.extensions["piframe_engine"]
        self.client=self.app.test_client()
    def tearDown(self):
        self.engine.closed.set();self.engine.wake.set()
        deadline=time.monotonic()+3
        while self.engine.scanning and time.monotonic()<deadline:time.sleep(.01)
        self.temp.cleanup()
    def csrf(self,client=None,path="/"):
        client=client or self.client
        response=client.get(path)
        self.assertEqual(response.status_code,200)
        with client.session_transaction() as session:return session["csrf"]
    def enable(self):
        csrf=self.csrf(path="/security")
        return self.client.post("/security",data={"csrf":csrf,"action":"set_password","password":PASSWORD,"confirmation":PASSWORD})
    def login(self,client,password=PASSWORD):
        csrf=self.csrf(client,"/login")
        return client.post("/login",data={"csrf":csrf,"password":password})
    def test_fresh_no_password_or_enrollment_code(self):
        self.assertEqual(self.store.config()["setup_token"],"")
        self.assertEqual(self.store.config()["password_hash"],"")
        self.assertIn(b"Passwortschutz einrichten",self.client.get("/").data)
        self.assertEqual(self.client.get("/source").status_code,200)
        self.assertEqual(self.client.get("/system").status_code,200)
        self.assertEqual(self.client.get("/setup").status_code,302)
        self.assertEqual(self.client.get("/api/frame").status_code,200)
        self.assertIn("setup_url",self.client.get("/api/frame").json)
        self.assertEqual(self.client.post("/api/control",json={"action":"next"}).status_code,403)
        self.assertEqual(self.client.get("/",environ_base={"REMOTE_ADDR":"192.168.10.8"},headers={"Host":"192.168.10.4:8080"}).status_code,200)
        # Rebinding / Internet access must not make an open installation public.
        self.assertEqual(self.client.get("/",headers={"Host":"unrelated.example"}).status_code,403)
        self.assertEqual(self.client.get("/",environ_base={"REMOTE_ADDR":"8.8.8.8"}).status_code,403)
    def test_optional_protection_persists_and_kiosk_stays_available(self):
        kiosk=self.app.test_client()
        self.assertEqual(kiosk.post("/kiosk",json={"key":self.store.config()["kiosk_token"]},
                                    headers={"X-CSRF-Token":self.csrf(kiosk,"/kiosk")}).status_code,200)
        self.assertEqual(self.enable().status_code,302)
        self.assertNotEqual(self.store.config()["password_hash"],PASSWORD)
        self.assertEqual(self.client.get("/").status_code,200)
        self.assertEqual(kiosk.get("/api/frame").status_code,200)
        self.assertEqual(kiosk.get("/system").status_code,302)
        # A new app (as on reboot) reads the security setting from disk.
        restarted=create_app(self.temp.name).test_client()
        self.assertEqual(restarted.get("/").status_code,302)
        self.assertEqual(restarted.get("/api/frame").status_code,401)
        self.assertEqual(self.login(restarted).status_code,302)
        self.assertEqual(restarted.get("/").status_code,200)
    def test_change_invalidate_and_disable_requires_password(self):
        self.enable()
        second=self.app.test_client();self.login(second)
        csrf=self.csrf(path="/security")
        self.assertEqual(self.client.post("/security",data={"csrf":csrf,"action":"disable",
                         "current_password":"wrong","confirm":"on"}).status_code,200)
        self.assertTrue(self.store.config()["password_hash"])
        self.assertEqual(self.client.post("/security",data={"csrf":csrf,"action":"set_password",
                         "current_password":PASSWORD,"password":NEW_PASSWORD,"confirmation":NEW_PASSWORD}).status_code,302)
        self.assertEqual(second.get("/api/frame").status_code,401)
        csrf=self.csrf(path="/security")
        self.assertEqual(self.client.post("/security",data={"csrf":csrf,"action":"disable",
                         "current_password":NEW_PASSWORD,"confirm":"on"}).status_code,302)
        self.assertEqual(self.store.config()["password_hash"],"")
        self.assertEqual(self.app.test_client().get("/").status_code,200)
    def test_delayed_nas_retry_only_failed_sources(self):
        local=self.store.config()["sources"][0]
        nas={**local,"id":"nas","name":"NAS","kind":"smb","host":"nas.local","share":"Photos",
             "username":"reader","password":"test-only"}
        self.store.change("sources",[local,nas])
        calls={"default":0,"nas":0}
        def entries(src):
            key=src.config["id"];calls[key]+=1
            if key=="nas" and calls[key]==1:raise OSError("network not ready")
            relative="photo.jpg"
            yield ident(identity(src.config),relative),relative,"1:1"
        with patch.object(Source,"entries",entries):
            self.engine.start_background(retry_seconds=.05)
            deadline=time.monotonic()+3
            while self.engine.source_status.get("nas",{}).get("state")!="ready" and time.monotonic()<deadline:
                time.sleep(.01)
            self.engine.closed.set();self.engine.wake.set()
            self.assertEqual(self.engine.source_status["nas"]["state"],"ready")
            self.assertGreaterEqual(calls["nas"],2)
            self.assertEqual(calls["default"],1)
            self.assertEqual(self.store.count(),2)
    def test_empty_frame_waits_and_no_source_does_not_scan(self):
        state=self.client.get("/api/frame").json
        self.assertEqual(state["frame_status"],"no_photos")
        self.assertIsNone(state["current"])
        self.assertIn("Keine Bildquelle",state["frame_message"])
        self.store.change("sources",[])
        self.assertFalse(self.engine.scan())
        self.assertFalse(self.engine.scanning)
        state=self.client.get("/api/frame").json
        self.assertEqual(state["frame_status"],"no_sources")
        self.assertEqual(state["frame_message"],"Keine Bildquellen verbunden.")
        self.assertIsNone(state["current"])
        self.assertIn("setup_url",state)

    def test_native_idle_avoids_media_requests_and_backoffs(self):
        from queue import Queue
        from piframe.native_player import read_frames
        from unittest.mock import MagicMock
        class Finish:
            def __init__(self):self.delays=[]
            def is_set(self):return len(self.delays)>=3
            def wait(self,delay):self.delays.append(delay)
        client=MagicMock()
        empty=self.client.get("/api/frame").json
        client.snapshot.side_effect=lambda:dict(empty)
        out=Queue(maxsize=1);finish=Finish()
        read_frames(client,out,finish)
        client.get.assert_not_called()
        self.assertEqual(finish.delays,[5,5,5])
        self.assertEqual(out.get_nowait()[0]["frame_status"],"no_photos")
        client.snapshot.side_effect=lambda:{**empty,"current":"a"*64,"display":True}
        client.get.side_effect=OSError("NAS unavailable")
        out=Queue(maxsize=1);finish=Finish()
        read_frames(client,out,finish)
        self.assertEqual(client.get.call_count,1)
        self.assertEqual(out.get_nowait()[0]["frame_status"],"unavailable")

    def test_installer_default_and_startup_unit_contract(self):
        help_text=subprocess.run(["bash",str(ROOT/"install.sh"),"--help"],capture_output=True,check=True,text=True).stdout
        self.assertIn("HDMI frame + web administration",help_text)
        self.assertIn("--headless",help_text)
        for unit in ("piframe.service","piframe-kiosk.service"):
            cfg=configparser.ConfigParser();cfg.read(ROOT/"deploy"/unit)
            self.assertEqual(cfg["Service"]["Restart"],"always")
            self.assertEqual(cfg["Unit"]["StartLimitIntervalSec"],"0")
            self.assertEqual(cfg["Install"]["WantedBy"],"multi-user.target")
        self.assertIn("piframe.service", (ROOT/"deploy/piframe-kiosk.service").read_text())
