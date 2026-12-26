import io
import json
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from PIL import Image, ExifTags
from piframe.app import create_app
from piframe.source import Source, identity, safe_parts
from piframe.metadata import country_label, overlay, render
from piframe.mqtt import Bridge

class PiFrameTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        from piframe.store import Store
        Store(self.temp.name).change("setup_token","legacy-test-setup-token")
        self.app=create_app(self.temp.name)
        self.app.testing=True
        self.client=self.app.test_client()
        self.store=self.app.extensions["piframe_store"]
        self.engine=self.app.extensions["piframe_engine"]
        self.root=Path(self.temp.name)
        self.client.get("/setup")
        self.csrf=self.get_csrf()

    def tearDown(self):
        self.engine.closed.set()
        while self.engine.scanning:
            time.sleep(.01)
        self.temp.cleanup()

    def get_csrf(self,client=None):
        with (client or self.client).session_transaction() as s:
            return s.get("csrf")

    def enroll(self):
        response=self.client.post("/setup",data={"csrf":self.csrf,
            "token":self.store.config()["setup_token"],"password":"sample-strong-password",
            "confirmation":"sample-strong-password"})
        self.assertEqual(response.status_code,302)
        self.client.get("/")
        self.csrf=self.get_csrf()

    def image(self,name="Sweden/2026/test.jpg"):
        p=self.root/"local"/name;p.parent.mkdir(parents=True,exist_ok=True)
        im=Image.new("RGB",(120,80),(80,140,200))
        exif=im.getexif()
        exif[272]="Sample Camera"
        exif[306]="2026:08:19 18:42:00"
        exif[274]=6
        im.save(p,exif=exif)
        return p

    def scan(self):
        self.engine.scan()
        deadline=time.monotonic()+5
        while self.engine.scanning and time.monotonic()<deadline: time.sleep(.01)
        self.assertFalse(self.engine.scanning)

    def test_setup_auth_csrf(self):
        self.assertEqual(self.client.get("/api/frame").status_code,401)
        self.assertEqual(self.client.post("/setup",data={}).status_code,403)
        self.enroll()
        self.assertEqual(self.store.config()["setup_token"],"")
        self.assertNotEqual(self.store.config()["password_hash"],"sample-strong-password")
        self.assertEqual(self.client.post("/api/control",json={"action":"next"}).status_code,403)
        other=self.app.test_client()
        self.assertEqual(other.get("/media/"+"a"*64).status_code,401)
        self.assertEqual(other.get("/source").status_code,302)
        for url in ("/","/source","/settings","/photos","/integration","/frame"):
            self.assertEqual(self.client.get(url).status_code,200,url)

    def test_kiosk_token_not_loopback_bypass(self):
        other=self.app.test_client()
        self.assertEqual(other.get("/frame").status_code,401)
        self.assertEqual(other.get("/kiosk").status_code,200)
        response=other.post("/kiosk",json={"key":self.store.config()["kiosk_token"]},
                            headers={"X-CSRF-Token":self.get_csrf(other)})
        self.assertEqual(response.status_code,200)
        self.assertEqual(other.get("/frame").status_code,200)
        self.assertEqual(other.get("/source").status_code,302)
        self.assertEqual(other.get("/frame",environ_base={"REMOTE_ADDR":"192.168.10.8"}).status_code,401)

    def test_lazy_photo_read_and_orientation(self):
        self.enroll()
        p=self.image(); before=p.read_bytes()
        self.scan()
        self.assertEqual(len(self.store.all()),1)
        self.assertEqual(list((self.root/"cache").glob("*")),[])
        ident=self.store.all()[0]["id"]
        self.assertEqual(self.store.photo(ident)["meta"],{})
        response=self.client.get("/media/"+ident)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.mimetype,"image/jpeg")
        self.assertEqual(Image.open(io.BytesIO(response.data)).size,(80,120))
        self.assertEqual(p.read_bytes(),before)
        photo=self.store.photo(ident)
        self.assertEqual(photo["meta"]["camera"],"Sample Camera")
        self.assertEqual(photo["meta"]["date"],"2026:08:19 18:42:00")
        self.assertEqual(self.engine.albums(),["Sweden","Sweden/2026"])
        self.assertEqual(len(list((self.root/"cache").glob("*.jpg"))),1)

    def test_manual_location_and_folder_overlay(self):
        self.enroll();self.image();self.scan()
        ident=self.store.all()[0]["id"]
        r=self.client.post("/photos/"+ident,data={"csrf":self.csrf,"country":"SE","place":"Malmö","title":"Ferien"})
        self.assertEqual(r.status_code,302)
        s=self.engine.state(); values={x["kind"]:x["text"] for x in s["overlay"]}
        self.assertIn("🇸🇪",values["country"])
        self.assertIn("Schweden",values["country"])
        self.assertEqual(values["folder"],"Sweden / 2026")
        self.assertEqual(values["place"],"Malmö")
        cfg=self.store.config()["settings"];cfg["flag"]=False;cfg["folder_mode"]="direct"
        self.store.change("settings",cfg)
        values={x["kind"]:x["text"] for x in self.engine.state()["overlay"]}
        self.assertEqual(values["folder"],"2026")
        self.assertEqual(values["country"],"Schweden")

    def test_cache_disabled(self):
        self.enroll();self.image();self.scan()
        settings=self.store.config()["settings"];settings["cache_mb"]=0;self.store.change("settings",settings)
        r=self.client.get("/media/"+self.store.all()[0]["id"])
        self.assertEqual(r.status_code,200)
        self.assertFalse(list((self.root/"cache").glob("*.jpg")))

    def test_scan_failure_preserves_previous_index_and_cached_photo(self):
        self.enroll();self.image();self.scan()
        ident=self.store.all()[0]["id"];self.client.get("/media/"+ident)
        with patch.object(Source,"entries",side_effect=OSError("test")):
            self.scan()
        self.assertEqual(self.engine.scan_status["state"],"error")
        self.assertEqual(len(self.store.all()),1)
        with patch.object(Source,"open",side_effect=OSError("test")):
            self.assertEqual(self.client.get("/media/"+ident).status_code,200)

    def test_smb_auth_and_read_only(self):
        self.enroll()
        data={"csrf":self.csrf,"kind":"smb","host":"nas.local","share":"Photos","folder":"Travel",
              "username":"photo-reader","password":"test-only-secret","encrypt":"on","action":"test"}
        with patch.object(Source,"test") as test_connection:
            r=self.client.post("/source",data=data)
            self.assertEqual(r.status_code,200)
            test_connection.assert_called_once()
            self.assertNotIn(b"test-only-secret",r.data)
            self.assertEqual(self.store.config()["source"]["kind"],"local")
        cfg={"kind":"smb","host":"nas.local","share":"Photos","folder":"Travel","username":"photo-reader",
             "password":"test-only-secret","encrypt":True}
        source=Source(self.root/"local",cfg)
        self.assertEqual(source.root(),r"\\nas.local\Photos\Travel")
        with patch("piframe.source.smbclient.register_session") as reg, \
             patch("piframe.source.smbclient.reset_connection_cache"), \
             patch("piframe.source.smbclient.open_file") as open_file:
            open_file.return_value.__enter__.return_value=io.BytesIO(b"image")
            with source.open("Sweden/x.jpg") as f: self.assertEqual(f.read(),b"image")
            self.assertEqual(reg.call_args.kwargs["username"],"photo-reader")
            self.assertEqual(reg.call_args.kwargs["password"],"test-only-secret")
            self.assertTrue(reg.call_args.kwargs["encrypt"])
            self.assertEqual(open_file.call_args.kwargs["mode"],"rb")
        self.store.change("source",cfg)
        response=self.client.get("/source")
        self.assertNotIn(b"test-only-secret",response.data)
        changed={**data,"host":"another.local","password":""}
        with patch.object(Source,"test") as test_connection:
            self.client.post("/source",data=changed)
            test_connection.assert_not_called()

    def test_playback_and_control(self):
        self.enroll();self.image("one.jpg");self.image("two.jpg");self.scan()
        first=self.engine.state()["current"]
        headers={"X-CSRF-Token":self.csrf}
        r=self.client.post("/api/control",json={"action":"next"},headers=headers)
        self.assertNotEqual(r.json["current"],first)
        r=self.client.post("/api/control",json={"action":"display","value":False},headers=headers)
        self.assertFalse(r.json["display"])
        r=self.client.post("/api/control",json={"action":"interval","value":1},headers=headers)
        self.assertEqual(r.status_code,400)
        self.assertNotIn("password",json.dumps(self.engine.state()))

    def test_multiple_sources_and_independent_failure(self):
        self.enroll()
        local=self.store.config()["sources"][0]
        nas={**local,"id":"nas2","name":"NAS 2","kind":"smb","host":"second.local",
             "share":"Photos","folder":"Travel","username":"reader","password":"demo","encrypt":True}
        self.store.change("sources",[local,nas])
        self.image("local.jpg")
        from piframe.source import ident
        key=identity(nas)
        remote=(ident(key,"Summer/img.jpg"),"Summer/img.jpg","1:2")
        original=Source.entries
        def entries(src):
            if src.config["kind"]=="smb":return iter([remote])
            return original(src)
        with patch.object(Source,"entries",entries):self.scan()
        self.assertEqual(self.engine.state()["count"],2)
        self.assertEqual(len(self.store.all([identity(local)])),1)
        self.assertEqual(len(self.store.all([key])),1)
        def unavailable(src):
            if src.config["kind"]=="smb":raise OSError("test")
            return original(src)
        self.image("second.jpg")
        with patch.object(Source,"entries",unavailable):self.scan()
        self.assertEqual(self.engine.state()["count"],3)
        self.assertEqual(self.engine.source_status["nas2"]["state"],"error")
        self.engine.control("sources",["nas2"])
        self.assertEqual(self.engine.state()["count"],1)
        self.assertEqual(self.engine.state()["current"],remote[0])
        self.engine.control("sources",None)
        self.assertEqual(self.engine.state()["count"],3)
        response=self.client.get("/source")
        self.assertIn(b"NAS 2",response.data)
        self.assertNotIn(b"demo",response.data)
        self.assertEqual(self.client.get("/source/new").status_code,200)

    def test_favorites_filter(self):
        self.enroll();self.image("one.jpg");self.image("two.jpg");self.scan()
        first=self.engine.state()["current"]
        self.engine.control("favorite",True)
        self.assertTrue(self.store.photo(first)["favorite"])
        self.engine.control("favorites_only",True)
        self.assertEqual(self.engine.state()["count"],1)
        self.assertEqual(self.engine.state()["current"],first)
        self.client.post("/photos/"+first,data={"csrf":self.csrf,"action":"favorite"})
        self.assertEqual(self.engine.state()["count"],0)
        self.engine.control("favorites_only",False)
        self.assertEqual(self.engine.state()["count"],2)

    def test_low_resource_profile_and_original_metadata(self):
        im=Image.new("RGB",(4000,3000),"green")
        buffer=io.BytesIO();im.save(buffer,"JPEG");buffer.seek(0)
        data,meta=render(buffer,"economy")
        preview=Image.open(io.BytesIO(data))
        self.assertLessEqual(preview.width,1280);self.assertLessEqual(preview.height,720)
        self.assertEqual((meta["width"],meta["height"]),(4000,3000))
        default=self.store.config()["settings"]
        self.assertEqual(default["quality"],"economy")
        self.assertFalse(default["prefetch"])

    def test_source_manager_add_second_nas_and_remove(self):
        self.enroll()
        for host,folder in (("nas-one.local","A"),("nas-two.local","B")):
            form={"csrf":self.csrf,"kind":"smb","name":host,"host":host,"share":"Photos",
                  "folder":folder,"username":"photo-reader","password":"private-test-pass",
                  "encrypt":"on","enabled":"on","action":"save"}
            with patch.object(Source,"test"),patch.object(Source,"entries",return_value=iter([])):
                response=self.client.post("/source/new",data=form)
                self.assertEqual(response.status_code,302)
                while self.engine.scanning:time.sleep(.01)
        sources=self.store.config()["sources"]
        self.assertEqual(len(sources),3)
        html=self.client.get("/source").data
        self.assertIn(b"nas-one.local",html);self.assertIn(b"nas-two.local",html)
        self.assertNotIn(b"private-test-pass",html)
        response=self.client.post("/source/"+sources[1]["id"]+"/remove",data={"csrf":self.csrf})
        self.assertEqual(response.status_code,302)
        self.assertEqual(len(self.store.config()["sources"]),2)

    def test_native_player_draw(self):
        try:import pygame
        except ImportError:self.skipTest("Optional native player dependency not installed")
        import os
        from piframe.native_player import draw
        os.environ["SDL_VIDEODRIVER"]="dummy"
        pygame.display.init();pygame.font.init()
        try:
            screen=pygame.display.set_mode((320,240))
            image=pygame.Surface((160,90));image.fill("blue")
            draw(pygame,screen,{"settings":{"font_size":18,"fit":"contain","overlay":True,
                 "duration":0,"opacity":65,"position":"bottom-left"},"display":True,"elapsed":1,
                 "overlay":[{"kind":"country","text":"🇸🇪 Schweden"}]},image)
            self.assertGreater(screen.get_at((160,120)).b,100)
        finally:pygame.quit()

    def test_safe_paths(self):
        for path in ("../secrets","x/../../secrets","C:/etc"):
            with self.assertRaises(ValueError): safe_parts(path)

    def test_mqtt_discovery_and_command(self):
        config=self.store.config()["mqtt"]
        b=Bridge(self.store,self.engine,config)
        b.client=MagicMock()
        b.connected=True
        b.publish()
        topics=[x.args[0] for x in b.client.publish.call_args_list]
        self.assertTrue(any(x.startswith("homeassistant/switch/") for x in topics))
        b.on_message(None,None,MagicMock(topic=b.root+"/command/display",payload=b"OFF",retain=False))
        self.assertFalse(self.engine.display)
        b.on_message(None,None,MagicMock(topic=b.root+"/command/display",payload=b"ON",retain=True))
        self.assertFalse(self.engine.display)

if __name__=="__main__":
    unittest.main()
