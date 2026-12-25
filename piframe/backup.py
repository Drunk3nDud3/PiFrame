"""Portable, secret-free backup of settings and user annotations."""
import json
import re
import pycountry
from datetime import datetime,timezone
from . import __version__
from .profiles import clean_settings,validate_list
from .schedule import validate as validate_schedule
from .source import validate_source,identity
from .store import DEFAULT

MAX_BACKUP=16*1024*1024
HEX=re.compile(r"[a-f0-9]{64}")

def portable(store):
    cfg=store.config()
    with store.connect() as conn:
        favorites=[row[0] for row in conn.execute("SELECT id FROM favorites")]
        overrides={row[0]:json.loads(row[1]) for row in conn.execute("SELECT id,data FROM overrides")}
    return {"format":"piframe-backup","schema":1,"version":__version__,
            "created":datetime.now(timezone.utc).isoformat(),
            "settings":cfg["settings"],"profiles":cfg["profiles"],"schedule":cfg["schedule"],
            "sources":[{k:s[k] for k in ("id","name","kind","host","share","folder","username","encrypt","enabled")} for s in cfg["sources"]],
            "favorites":favorites,"overrides":overrides}

def encode(store):
    return json.dumps(portable(store),ensure_ascii=False,indent=2).encode("utf-8")

def load(data):
    if len(data)>MAX_BACKUP:raise ValueError("Backup too large")
    obj=json.loads(data)
    if not isinstance(obj,dict) or obj.get("format")!="piframe-backup" or obj.get("schema")!=1:
        raise ValueError("Unsupported backup")
    settings=clean_settings(obj.get("settings"))
    schedule=validate_schedule(obj.get("schedule"))
    profiles=validate_list(obj.get("profiles"))
    raw_sources=obj.get("sources")
    if not isinstance(raw_sources,list) or len(raw_sources)>32:raise ValueError("Invalid sources")
    ids=set();keys=set();sources=[]
    for raw in raw_sources:
        if not isinstance(raw,dict):raise ValueError("Invalid source")
        if not isinstance(raw.get("id"),str) or not re.fullmatch("[a-zA-Z0-9_-]{1,64}",raw["id"]) or raw["id"] in ids:
            raise ValueError("Invalid source ID")
        ids.add(raw["id"])
        for key in ("name","kind","host","share","folder","username"):
            if not isinstance(raw.get(key),str) or len(raw[key])>(80 if key=="name" else 1024):
                raise ValueError("Invalid source field")
        if not raw["name"] or any(type(raw.get(k)) is not bool for k in ("encrypt","enabled")):
            raise ValueError("Invalid source attributes")
        source={k:raw[k] for k in ("id","name","kind","host","share","folder","username","encrypt","enabled")}
        source["password"]=""
        validate_source(source)
        key=identity(source)
        if key in keys:raise ValueError("Duplicate source")
        keys.add(key);sources.append(source)
    if settings["source_ids"] is not None:
        settings["source_ids"]=[i for i in settings["source_ids"] if i in ids]
    favorites=obj.get("favorites");overrides=obj.get("overrides")
    if not isinstance(favorites,list) or len(favorites)>200000 or any(not isinstance(i,str) or not HEX.fullmatch(i) for i in favorites):
        raise ValueError("Invalid favorites")
    if not isinstance(overrides,dict) or len(overrides)>200000:raise ValueError("Invalid overrides")
    cleaned={}
    for ident,row in overrides.items():
        if not HEX.fullmatch(ident) or not isinstance(row,dict):raise ValueError("Invalid override")
        vals={}
        for k,v in row.items():
            if k not in ("title","place","country") or not isinstance(v,str) or len(v)>1000:raise ValueError("Invalid override value")
            if k=="country" and v and (len(v)!=2 or not pycountry.countries.get(alpha_2=v)):raise ValueError("Invalid country")
            vals[k]=v
        cleaned[ident]=vals
    return {"settings":settings,"schedule":schedule,"profiles":profiles,"sources":sources,
            "favorites":list(set(favorites)),"overrides":cleaned}

def restore(store, backup):
    """Preserve existing account and secrets; never redirect saved NAS passwords."""
    cfg=store.config()
    prior={s["id"]:s for s in cfg["sources"]}
    missing=0
    sources=[]
    for raw in backup["sources"]:
        src=dict(raw);old=prior.get(src["id"])
        if src["kind"]=="smb":
            if old and all(src[k]==old.get(k) for k in ("host","username","kind","encrypt")):
                src["password"]=old["password"]
            if not src["password"]:
                src["enabled"]=False;missing+=1
        sources.append(src)
    # File is usable for recovery but contains no credentials.
    from .store import atomic_json
    recovery=store.base/"backup-before-restore.json"
    atomic_json(recovery,portable(store))
    old_values={key:cfg[key] for key in ("settings","schedule","profiles","sources")}
    new_values={**{key:backup[key] for key in ("settings","schedule","profiles")},"sources":sources}
    with store.lock:
        changed=False
        try:
            with store.connect() as conn:
                conn.execute("DELETE FROM favorites")
                conn.execute("DELETE FROM overrides")
                conn.executemany("INSERT INTO favorites(id) VALUES (?)",[(i,) for i in backup["favorites"]])
                conn.executemany("INSERT INTO overrides(id,data) VALUES (?,?)",
                                 [(i,json.dumps(v,ensure_ascii=False)) for i,v in backup["overrides"].items()])
                store.change_many(new_values);changed=True
        except Exception:
            if changed:store.change_many(old_values)
            raise
        store.revision+=1
    return missing
