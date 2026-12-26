import hmac
import ipaddress
import socket
from urllib.parse import urlsplit
import io
import logging
import os
import secrets
import shutil
import time
from datetime import timedelta
from functools import wraps
from pathlib import Path
from threading import Lock

from flask import (Flask, abort, flash, jsonify, redirect, render_template, request,
                   session, url_for, Response, send_file)
from werkzeug.security import generate_password_hash, check_password_hash
import pycountry
import re

from . import __version__
from .engine import Engine
from .source import validate_source, identity
from .store import Store
from .network import setup_url
from . import schedule, profiles, backup, update

log = logging.getLogger(__name__)
FIELDS = {"source":"Quellenname", "title":"Bildtitel", "folder":"Ordnername", "country":"Land", "place":"Aufnahmeort",
          "date":"Aufnahmedatum", "creator":"Fotograf", "description":"Beschreibung",
          "camera":"Kamera", "filename":"Dateiname", "resolution":"Auflösung"}

def number(value, lower, upper):
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError("Invalid number") from None
    if not lower <= n <= upper:
        raise ValueError("Number out of range")
    return n

def choice(value, options):
    if value not in options:
        raise ValueError("Invalid selection")
    return value

def create_app(base=None, start_worker=False):
    app=Flask(__name__)
    store=Store(base or os.getenv("PIFRAME_DATA", str(Path.cwd()/"data")))
    engine=Engine(store)
    app.secret_key=store.config()["secret"]
    app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE="Strict",
                      SESSION_COOKIE_SECURE=os.getenv("PIFRAME_HTTPS")=="1",
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
                      MAX_CONTENT_LENGTH=64*1024)
    app.extensions["piframe_store"]=store
    app.extensions["piframe_engine"]=engine
    throttle={}
    throttle_lock=Lock()

    def password_protected(cfg=None):
        cfg=cfg or store.config()
        return bool(cfg["password_hash"] or cfg["setup_token"])
    def authenticated():
        cfg=store.config()
        if not password_protected(cfg):return True
        return bool(cfg["password_hash"] and session.get("authenticated") and
                    session.get("auth_epoch")==cfg["auth_epoch"])
    def login_session():
        session.clear()
        session["authenticated"]=True
        session["auth_epoch"]=store.config()["auth_epoch"]
        session.permanent=True
    def open_lan_request():
        # Block public clients and unrelated Host values in password-free mode
        # (including common DNS-rebinding attempts). Not a replacement for a firewall.
        def lan_ip(value):
            try:
                addr=ipaddress.ip_address(value)
                if isinstance(addr,ipaddress.IPv6Address) and addr.ipv4_mapped:
                    addr=addr.ipv4_mapped
                return addr.is_private or addr.is_loopback or addr.is_link_local
            except (ValueError,TypeError):return False
        if not lan_ip(request.remote_addr):return False
        try:host=urlsplit("//"+request.host).hostname or ""
        except ValueError:return False
        name=socket.gethostname().lower().rstrip(".")
        return lan_ip(host) or host.lower().rstrip(".") in {name,name+".local","localhost"}
    def local_player():
        # No proxy/X-Forwarded-For trust. Never expose a loopback proxy to untrusted clients.
        return request.remote_addr in ("127.0.0.1","::1") and not request.headers.get("X-Forwarded-For") and not request.headers.get("Forwarded")
    def admin_required(fn):
        @wraps(fn)
        def wrapper(*args,**kwargs):
            if not authenticated():
                if request.path.startswith("/api/"):
                    abort(401)
                return redirect(url_for("login" if store.config()["password_hash"] else "setup"))
            return fn(*args,**kwargs)
        return wrapper
    def player_required(fn):
        @wraps(fn)
        def wrapper(*args,**kwargs):
            if not (authenticated() or (local_player() and session.get("kiosk"))):
                abort(401)
            return fn(*args,**kwargs)
        return wrapper
    def csrf():
        if "csrf" not in session:
            session["csrf"]=secrets.token_urlsafe(24)
        return session["csrf"]
    @app.context_processor
    def context():
        return {"version":__version__,"csrf":csrf, "authenticated":authenticated(), "password_protected":password_protected()}
    @app.before_request
    def protect():
        if not password_protected() and not open_lan_request():abort(403)
        if request.method=="POST":
            if request.path=="/system/restore":request.max_content_length=backup.MAX_BACKUP+64*1024
            if request.path in ("/system/verify-update","/system/install-update"):request.max_content_length=update.MAX_ARCHIVE+64*1024
            token=request.headers.get("X-CSRF-Token") or request.form.get("csrf","")
            if not hmac.compare_digest(str(session.get("csrf","")),token) or not session.get("csrf"):
                abort(403)
    @app.after_request
    def security(response):
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Content-Security-Policy"]="default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        response.headers["Cache-Control"]="no-store"
        return response

    def rate_limit():
        now=time.monotonic()
        ip=request.remote_addr or "unknown"
        with throttle_lock:
            for k,(_,t) in list(throttle.items()):
                if now-t>300: throttle.pop(k,None)
            count,last=throttle.get(ip,(0,now))
            if count>=8: abort(429)
            if len(throttle)>1000: abort(429)
            throttle[ip]=(count+1,last)

    @app.route("/setup",methods=["GET","POST"])
    def setup():
        cfg=store.config()
        if not password_protected(cfg):return redirect(url_for("dashboard"))
        if cfg["password_hash"]:
            return redirect(url_for("login"))
        if request.method=="POST":
            rate_limit()
            pwd=request.form.get("password","")
            token=request.form.get("token","")
            if not (12<=len(pwd)<=128) or pwd!=request.form.get("confirmation"):
                flash("Passwort: mindestens 12 Zeichen, Bestätigung muss übereinstimmen.","error")
            elif store.enroll(token,generate_password_hash(pwd)):
                login_session()
                return redirect(url_for("source_edit",source_id="new"))
            else:
                flash("Einrichtungscode ist ungültig.","error")
        return render_template("auth.html",setup=True)

    @app.route("/login",methods=["GET","POST"])
    def login():
        cfg=store.config()
        if not password_protected(cfg):return redirect(url_for("dashboard"))
        if not cfg["password_hash"]:
            return redirect(url_for("setup"))
        if authenticated(): return redirect(url_for("dashboard"))
        if request.method=="POST":
            rate_limit()
            pwd=request.form.get("password","")
            if len(pwd)<=128 and check_password_hash(cfg["password_hash"],pwd):
                login_session()
                return redirect(url_for("dashboard"))
            flash("Anmeldung fehlgeschlagen.","error")
        return render_template("auth.html",setup=False)
    @app.post("/logout")
    @admin_required
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/security",methods=["GET","POST"])
    @admin_required
    def security_settings():
        cfg=store.config()
        if request.method=="POST":
            try:
                action=choice(request.form.get("action"),["set_password","disable"])
                old=cfg["password_hash"]
                if old:
                    rate_limit()
                    supplied=request.form.get("current_password","")
                    if len(supplied)>128 or not check_password_hash(old,supplied):
                        raise ValueError("Current password invalid")
                if action=="set_password":
                    pwd=request.form.get("password","")
                    if not (12<=len(pwd)<=128) or pwd!=request.form.get("confirmation"):
                        raise ValueError("New password invalid")
                    hashed=generate_password_hash(pwd)
                else:
                    if not old or request.form.get("confirm")!="on":
                        raise ValueError("Disable not confirmed")
                    hashed=""
                with store.lock:
                    current=store.config()
                    if current["auth_epoch"]!=cfg["auth_epoch"] or current["password_hash"]!=old:
                        raise ValueError("Settings changed concurrently")
                    store.change_many({"password_hash":hashed,"setup_token":"","auth_epoch":secrets.token_hex(16)})
                if hashed:login_session()
                else:session.clear()
                flash("Passwortschutz aktiviert." if hashed else "Passwortschutz deaktiviert. Alle Geräte im Heimnetz können PiFrame verwalten.","success")
                return redirect(url_for("security_settings"))
            except ValueError:
                flash("Änderung nicht gespeichert. Aktuelles Passwort, Bestätigung und Mindestlänge (12 Zeichen) prüfen.","error")
        return render_template("security.html",enabled=bool(cfg["password_hash"]))

    @app.get("/")
    @admin_required
    def dashboard():
        config=store.config()
        return render_template("dashboard.html",state=engine.state(), albums=engine.albums(),
                               sources=engine.summaries(), settings=config["settings"])

    def read_source(form,old):
        kind=choice(form.get("kind"),["local","smb"])
        if kind=="local":
            return {"kind":"local","host":"","share":"","folder":"","username":"","password":"","encrypt":True}
        cfg={"kind":"smb","host":form.get("host","").strip(),"share":form.get("share","").strip(),
             "folder":form.get("folder","").strip().replace("\\","/").strip("/"),
             "username":form.get("username","").strip(),"password":form.get("password",""),
             "encrypt":form.get("encrypt")=="on"}
        if not cfg["password"] and old["kind"]=="smb" and all(old[key]==cfg[key] for key in ["host","username"]):
            cfg["password"]=old["password"]
        if not cfg["password"]:
            raise ValueError("Missing NAS password")
        if any(len(v)>1024 for v in cfg.values() if isinstance(v,str)):
            raise ValueError("Source field too long")
        return validate_source(cfg)

    @app.route("/source",methods=["GET","POST"])
    @admin_required
    def source_settings():
        if request.method=="POST":
            return source_edit(store.config()["sources"][0]["id"] if store.config()["sources"] else "new")
        return render_template("sources.html",sources=engine.summaries())

    @app.route("/source/<source_id>",methods=["GET","POST"])
    @admin_required
    def source_edit(source_id):
        rows=store.config()["sources"]
        old=next((s for s in rows if s["id"]==source_id),None)
        if old is None and source_id!="new":abort(404)
        if old is None:
            old={"id":secrets.token_hex(8),"name":"","enabled":True,"kind":"smb","host":"","share":"","folder":"","username":"","password":"","encrypt":True}
        cfg={k:v for k,v in old.items() if k!="password"}
        if request.method=="POST":
            try:
                new={**read_source(request.form,old),"id":old["id"],
                     "name":request.form.get("name","").strip()[:80] or ("NAS" if request.form.get("kind")=="smb" else "Lokaler Ordner"),
                     "enabled":request.form.get("enabled")=="on" or "name" not in request.form}
                cfg={k:v for k,v in new.items() if k!="password"}
                if new["enabled"] or request.form.get("action")=="test":
                    engine.source(new).test()
                if request.form.get("action")=="test":
                    flash("Verbindung erfolgreich. Änderungen sind noch nicht gespeichert.","success")
                else:
                    with engine.lock:
                        rows=store.config()["sources"]
                        if len(rows)>=32 and source_id=="new":raise ValueError("Too many sources")
                        if any(identity(s)==identity(new) and s["id"]!=new["id"] for s in rows):
                            raise ValueError("Source already configured")
                        existing=next((s for s in rows if s["id"]==new["id"]),None)
                        rows=[new if s["id"]==new["id"] else s for s in rows]
                        if existing is None:rows.append(new)
                        store.change("sources",rows)
                        if existing and identity(existing)!=identity(new):store.remove_source(identity(existing))
                    engine.request_rescan()
                    flash("Quelle gespeichert.","success")
                    return redirect(url_for("source_settings"))
            except Exception as e:
                log.warning("Source validation failed (%s)",type(e).__name__)
                flash("Quelle konnte nicht übernommen werden. Prüfe Verbindung, Anmeldung, Leserechte und doppelte Quellen.","error")
        return render_template("source.html",source=cfg,source_id=source_id,local_folder=str(store.base/"local"),
                               saved_password=bool(old["password"]))

    @app.post("/source/<source_id>/remove")
    @admin_required
    def source_remove(source_id):
        with engine.lock:
            rows=store.config()["sources"]
            old=next((s for s in rows if s["id"]==source_id),None)
            if old is None:abort(404)
            store.change("sources",[s for s in rows if s["id"]!=source_id])
            store.remove_source(identity(old))
            settings=store.config()["settings"]
            if settings["source_ids"] is not None:
                settings["source_ids"]=[i for i in settings["source_ids"] if i!=source_id]
                store.change("settings",settings)
        flash("Quelle entfernt. Originalbilder bleiben unverändert.","success")
        return redirect(url_for("source_settings"))

    @app.route("/settings",methods=["GET","POST"])
    @admin_required
    def settings():
        s=store.config()["settings"]
        if request.method=="POST":
            try:
                form=request.form
                s={**s,"interval":number(form.get("interval"),5,600),
                   "shuffle":form.get("shuffle")=="on","overlay":form.get("overlay")=="on",
                   "flag":form.get("flag")=="on","fit":choice(form.get("fit"),["contain","cover"]),
                   "folder_mode":choice(form.get("folder_mode"),["direct","parent","path","none"]),
                   "position":choice(form.get("position"),["top-left","top-right","bottom-left","bottom-right"]),
                   "opacity":number(form.get("opacity"),0,100),"font_size":number(form.get("font_size"),12,64),
                   "duration":number(form.get("duration"),0,600),
                   "cache_mb":number(form.get("cache_mb"),0,512),
                   "scan_minutes":number(form.get("scan_minutes"),5,1440),
                   "quality":choice(form.get("quality","economy"),["economy","balanced","full"]),
                   "prefetch":form.get("prefetch")=="on",
                   "geolocate":form.get("geolocate")=="on",
                   "fields":[k for k in FIELDS if k in form.getlist("fields")]}
                with engine.lock:
                    store.change("settings",s)
                engine.wake.set()
                with engine.media_lock: engine._prune(s["cache_mb"]*1024*1024)
                flash("Einstellungen gespeichert.","success")
                return redirect(url_for("settings"))
            except ValueError:
                flash("Bitte eingegebene Werte prüfen.","error")
        return render_template("settings.html",s=s,fields=FIELDS)

    @app.get("/photos")
    @admin_required
    def photos():
        favorites=request.args.get("favorites")=="1"
        names={identity(s):s["name"] for s in engine.sources()}
        q=request.args.get("q","")[:250].casefold()
        page=min(10000,max(1,request.args.get("page",1,type=int)))
        count,rows=store.gallery(list(names),favorites,q,page)
        for row in rows:row["source_name"]=names.get(row["source"],"")
        return render_template("photos.html",photos=rows,count=count,page=page,q=q,favorites=favorites)

    @app.route("/photos/<ident>",methods=["GET","POST"])
    @admin_required
    def photo(ident):
        p=store.photo(ident)
        if p is None or p["source"] not in {identity(s) for s in engine.sources()}: abort(404)
        if request.method=="POST":
            if request.form.get("action")=="favorite":
                store.favorite(ident,not bool(p["favorite"]))
                return redirect(url_for("photo",ident=ident))
            values={k:request.form.get(k,"").strip()[:1000] for k in ("title","place","country")}
            code=values["country"].upper()
            if code and not pycountry.countries.get(alpha_2=code):
                flash("Ungültiger Ländercode (z. B. DE, SE, DK).","error")
            else:
                values["country"]=code
                store.override(ident,{k:v for k,v in values.items() if v})
                flash("Bildinformationen gespeichert.","success")
                return redirect(url_for("photo",ident=ident))
        return render_template("photo.html",p=p)

    @app.route("/schedule",methods=["GET","POST"])
    @admin_required
    def schedule_settings():
        value=store.config()["schedule"]
        if request.method=="POST":
            try:
                f=request.form
                value=schedule.validate({"enabled":f.get("enabled")=="on","timezone":f.get("timezone",""),
                    "days":{str(i):{"enabled":f.get(f"day_{i}")=="on","start":f.get(f"start_{i}"),"end":f.get(f"end_{i}")} for i in range(7)}})
                with engine.lock:
                    store.change("schedule",value)
                    engine.schedule_key=None;engine.update_display()
                flash("Zeitsteuerung gespeichert.","success")
                return redirect(url_for("schedule_settings"))
            except ValueError:flash("Bitte Zeitzone und Uhrzeiten prüfen.","error")
        return render_template("schedule.html",value=value,days=enumerate(schedule.DAY_NAMES),state=engine.state())

    @app.post("/schedule/resume")
    @admin_required
    def schedule_resume():
        engine.control("schedule_resume")
        flash("Automatik wieder aktiviert.","success")
        return redirect(url_for("schedule_settings"))

    @app.route("/profiles",methods=["GET","POST"])
    @admin_required
    def profile_settings():
        if request.method=="POST":
            try:
                f=request.form;action=f.get("action")
                with engine.lock:
                    cfg=store.config()
                    if action=="save":
                        name=f.get("name","").strip()
                        new=profiles.snapshot(name,cfg["settings"])
                        # A matching name is deliberately replaced by current settings.
                        rows=[p for p in cfg["profiles"] if p["name"].casefold()!=name.casefold()]
                        store.change("profiles",profiles.validate_list([*rows,new]))
                    elif action=="apply":
                        engine.control("profile",f.get("profile"))
                    elif action=="delete":
                        store.change("profiles",[p for p in cfg["profiles"] if p["id"]!=f.get("profile")])
                    else:raise ValueError("Invalid action")
                flash("Anzeigeprofile aktualisiert.","success")
                return redirect(url_for("profile_settings"))
            except ValueError:flash("Profil konnte nicht gespeichert werden. Maximal 24 Profile.","error")
        return render_template("profiles.html",profiles=store.config()["profiles"])

    @app.get("/system")
    @admin_required
    def system_settings():
        key=Path(os.getenv("PIFRAME_UPDATE_KEY","/etc/piframe/update-public-key.pem"))
        usage=shutil.disk_usage(store.base)
        try:
            temp=round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text().strip())/1000,1)
        except (OSError,ValueError):temp=None
        try:load=round(os.getloadavg()[0],2)
        except OSError:load=None
        stats={"free_gb":round(usage.free/1024**3,1),"used_gb":round(usage.used/1024**3,1),
               "temp":temp,"load":load,"indexed":store.count()}
        return render_template("system.html",status=store.config()["update_check"],stats=stats,
                               key_ready=key.is_file(),release_page=update.RELEASE_PAGE,job=update.job_status(os.getenv("PIFRAME_UPDATE_STATUS","/var/lib/piframe-update-status")),
                               installer_ready=Path(os.getenv("PIFRAME_UPDATE_INBOX","/var/lib/piframe-update-inbox")).is_dir())

    @app.post("/system/backup")
    @admin_required
    def system_backup():
        with engine.lock:data=backup.encode(store)
        if len(data)>backup.MAX_BACKUP:
            flash("Sicherung überschreitet die unterstützte Größe.","error");return redirect(url_for("system_settings"))
        return send_file(io.BytesIO(data),mimetype="application/json",as_attachment=True,download_name="PiFrame-backup.json")

    @app.post("/system/restore")
    @admin_required
    def system_restore():
        try:
            if request.form.get("confirm")!="on":raise ValueError("Restore not confirmed")
            upload=request.files.get("backup")
            if upload is None:raise ValueError("Missing backup")
            parsed=backup.load(upload.read(backup.MAX_BACKUP+1))
            with engine.lock:
                missing=backup.restore(store,parsed)
                engine.schedule_key=None
                engine.request_rescan()
            flash(f"Sicherung eingespielt. {missing} NAS-Quellen benötigen ggf. eine neue Anmeldung. Die Originalfotos wurden nicht verändert.","success")
        except Exception as exc:
            log.warning("Backup restore failed (%s)",type(exc).__name__)
            flash("Sicherung konnte nicht eingespielt werden. Prüfe Datei und Bestätigung.","error")
        return redirect(url_for("system_settings"))

    @app.post("/system/check-update")
    @admin_required
    def system_check_update():
        store.change("update_check",update.check_release(__version__))
        return redirect(url_for("system_settings"))

    @app.post("/system/verify-update")
    @admin_required
    def system_verify_update():
        try:
            key=Path(os.getenv("PIFRAME_UPDATE_KEY","/etc/piframe/update-public-key.pem"))
            # Never accept a key from the uploaded archive or from the web form.
            if not key.is_file() or key.stat().st_size>64*1024:raise ValueError("Missing trusted signing key")
            upload=request.files.get("bundle")
            if upload is None:raise ValueError("Missing update")
            result=update.verify_bundle(upload.stream,key.read_bytes(),__version__)
            flash(f"Signatur und {result['files']} Dateiprüfsummen für {result['version']} gültig. Paket wurde nicht installiert.","success")
        except Exception as exc:
            log.warning("Update verification failed (%s)",type(exc).__name__)
            flash("Updatepaket abgelehnt: fehlender Vertrauensschlüssel, ungültige Signatur, Datei oder Version.","error")
        return redirect(url_for("system_settings"))

    @app.post("/system/install-update")
    @admin_required
    def system_install_update():
        try:
            if request.form.get("confirm")!="on":raise ValueError("Update not confirmed")
            key=Path(os.getenv("PIFRAME_UPDATE_KEY","/etc/piframe/update-public-key.pem"))
            if not key.is_file() or key.stat().st_size>65536:raise ValueError("Missing signing key")
            inbox=Path(os.getenv("PIFRAME_UPDATE_INBOX","/var/lib/piframe-update-inbox"))
            job=update.job_status(os.getenv("PIFRAME_UPDATE_STATUS","/var/lib/piframe-update-status"))
            if job.get("stage") in ("verifying","backup","installing","health_check","recovery_required"):
                raise ValueError("Another update is running or recovery is pending")
            if request.form.get("mode")=="online":
                release=store.config()["update_check"]
                if not release.get("available") or not release.get("asset"):raise ValueError("No signed release asset")
                with update.download_asset(release["asset"],release["version"]) as file:
                    update.enqueue(file,key.read_bytes(),__version__,inbox,expected=release["version"])
            else:
                file=request.files.get("bundle")
                if file is None:raise ValueError("Missing package")
                update.enqueue(file.stream,key.read_bytes(),__version__,inbox)
            flash("Signiertes Paket zur Installation vorgemerkt. PiFrame startet während des Updates neu; bitte die Systemseite danach neu laden.","success")
        except Exception as exc:
            log.warning("Update queue failed (%s)",type(exc).__name__)
            flash("Update nicht eingereiht. Prüfe Schlüssel, Paket, Versionsstand und laufende Updates.","error")
        return redirect(url_for("system_settings"))

    @app.get("/healthz")
    def healthz():
        if not local_player():abort(403)
        with store.connect() as conn:conn.execute("SELECT COUNT(*) FROM photos").fetchone()
        return jsonify({"ok":True,"version":__version__})

    @app.route("/integration",methods=["GET","POST"])
    @admin_required
    def mqtt_settings():
        old=store.config()["mqtt"]
        cfg={k:v for k,v in old.items() if k!="password"}
        if request.method=="POST":
            form=request.form
            try:
                new={"enabled":form.get("enabled")=="on","host":form.get("host","").strip(),
                     "port":number(form.get("port"),1,65535),"username":form.get("username","").strip(),
                     "name":form.get("name","").strip()[:80] or "PiFrame",
                     "password":form.get("password",""),"tls":form.get("tls")=="on"}
                if not new["password"] and all(new[k]==old[k] for k in ("host","port","username","tls")):
                    new["password"]=old["password"]
                if new["enabled"] and not re.fullmatch(r"[a-zA-Z0-9._-]{1,253}",new["host"]):
                    raise ValueError("Invalid host")
                store.change("mqtt",new)
                flash("MQTT-Einstellungen gespeichert. Das Gerät wird nach erfolgreicher Broker-Verbindung erkannt.","success")
                return redirect(url_for("mqtt_settings"))
            except ValueError:
                flash("Bitte MQTT-Adresse und Port prüfen.","error")
        return render_template("mqtt.html",cfg=cfg,saved_password=bool(old["password"]))

    @app.route("/kiosk",methods=["GET","POST"])
    def kiosk():
        if not local_player(): abort(403)
        if request.method=="POST":
            body=request.get_json(silent=True) or {}
            key=body.get("key","") if isinstance(body,dict) else ""
            if not isinstance(key,str) or not secrets.compare_digest(key,store.config()["kiosk_token"]):
                abort(403)
            session.clear()
            session["kiosk"]=True
            # The kiosk's browser uses a dedicated local user/profile.
            return jsonify({"ok":True})
        return render_template("kiosk.html")

    @app.get("/frame")
    @player_required
    def frame():
        return render_template("frame.html")

    @app.get("/api/frame")
    @player_required
    def frame_state():
        state=engine.state()
        if not state["current"]:state["setup_url"]=setup_url()
        return jsonify(state)
    @app.post("/api/control")
    @admin_required
    def control():
        body=request.get_json(silent=True) or {}
        if not isinstance(body,dict): abort(400)
        try:
            return jsonify(engine.control(body.get("action"),body.get("value")))
        except ValueError: abort(400)

    @app.get("/media/<ident>")
    @player_required
    def media(ident):
        if len(ident)!=64 or any(c not in "0123456789abcdef" for c in ident): abort(404)
        try:
            return Response(engine.media(ident),mimetype="image/jpeg")
        except FileNotFoundError: abort(404)
        except Exception as exc:
            log.warning("Preview unavailable (%s)",type(exc).__name__)
            abort(503)

    if start_worker:
        engine.start_background()
        from .mqtt import start_mqtt
        start_mqtt(store,engine)
    return app
