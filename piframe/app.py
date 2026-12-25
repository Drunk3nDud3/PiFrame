import hmac
import logging
import os
import secrets
import time
from datetime import timedelta
from functools import wraps
from pathlib import Path
from threading import Lock

from flask import (Flask, abort, flash, jsonify, redirect, render_template, request,
                   session, url_for, Response)
from werkzeug.security import generate_password_hash, check_password_hash
import pycountry
import re

from . import __version__
from .engine import Engine
from .source import validate_source
from .store import Store

log = logging.getLogger(__name__)
FIELDS = {"title":"Bildtitel", "folder":"Ordnername", "country":"Land", "place":"Aufnahmeort",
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

    def authenticated():
        return bool(session.get("authenticated") and store.config()["password_hash"])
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
        return {"version":__version__,"csrf":csrf, "authenticated":authenticated()}
    @app.before_request
    def protect():
        if request.method=="POST":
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
        if store.config()["password_hash"]:
            return redirect(url_for("login"))
        if request.method=="POST":
            rate_limit()
            pwd=request.form.get("password","")
            token=request.form.get("token","")
            if not (12<=len(pwd)<=128) or pwd!=request.form.get("confirmation"):
                flash("Passwort: mindestens 12 Zeichen, Bestätigung muss übereinstimmen.","error")
            elif store.enroll(token,generate_password_hash(pwd)):
                session.clear();session["authenticated"]=True;session.permanent=True
                return redirect(url_for("source_settings"))
            else:
                flash("Einrichtungscode ist ungültig.","error")
        return render_template("auth.html",setup=True)

    @app.route("/login",methods=["GET","POST"])
    def login():
        cfg=store.config()
        if not cfg["password_hash"]:
            return redirect(url_for("setup"))
        if authenticated(): return redirect(url_for("dashboard"))
        if request.method=="POST":
            rate_limit()
            pwd=request.form.get("password","")
            if len(pwd)<=128 and check_password_hash(cfg["password_hash"],pwd):
                session.clear(); session["authenticated"]=True; session.permanent=True
                return redirect(url_for("dashboard"))
            flash("Anmeldung fehlgeschlagen.","error")
        return render_template("auth.html",setup=False)
    @app.post("/logout")
    @admin_required
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    @admin_required
    def dashboard():
        config=store.config()
        return render_template("dashboard.html",state=engine.state(), albums=engine.albums(),
                               source_kind=config["source"]["kind"], settings=config["settings"])

    def read_source(form):
        old=store.config()["source"]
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
        old=store.config()["source"]
        cfg={k:v for k,v in old.items() if k!="password"}
        if request.method=="POST":
            try:
                new=read_source(request.form)
                cfg={k:v for k,v in new.items() if k!="password"}
                engine.source(new).test()
                if request.form.get("action")=="test":
                    flash("Verbindung erfolgreich. Änderungen sind noch nicht gespeichert.","success")
                else:
                    with engine.lock:
                        store.change("source",new)
                        settings=store.config()["settings"];settings["album"]=""
                        store.change("settings",settings)
                    engine.scan()
                    engine.wake.set()
                    flash("Quelle gespeichert. Ordner werden im Hintergrund eingelesen.","success")
                    return redirect(url_for("dashboard"))
            except Exception as e:
                log.warning("Source validation failed (%s)",type(e).__name__)
                flash("Verbindung fehlgeschlagen. Prüfe Adresse, Freigabe, Anmeldung, SMB3 und Leserechte.","error")
        return render_template("source.html",source=cfg,local_folder=str(store.base/"local"),
                               saved_password=bool(old["password"]))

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
                   "fields":[k for k in FIELDS if k in form.getlist("fields")]}
                with engine.lock:
                    store.change("settings",s)
                engine.wake.set()
                if s["cache_mb"]==0:
                    with engine.media_lock: engine._prune(0)
                flash("Einstellungen gespeichert.","success")
                return redirect(url_for("settings"))
            except ValueError:
                flash("Bitte eingegebene Werte prüfen.","error")
        return render_template("settings.html",s=s,fields=FIELDS)

    @app.get("/photos")
    @admin_required
    def photos():
        from .source import identity
        rows=[r for r in store.all() if r["source"]==identity(store.config()["source"])]
        q=request.args.get("q","")[:250].casefold()
        if q: rows=[r for r in rows if q in r["relative"].casefold()]
        page=max(1,request.args.get("page",1,type=int))
        return render_template("photos.html",photos=rows[(page-1)*100:page*100],count=len(rows),page=page,q=q)

    @app.route("/photos/<ident>",methods=["GET","POST"])
    @admin_required
    def photo(ident):
        p=store.photo(ident)
        if p is None: abort(404)
        if request.method=="POST":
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
        return jsonify(engine.state())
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
