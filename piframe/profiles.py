"""Display profiles snapshot only playback-related settings, never credentials."""
import copy
import re
import secrets
from .store import DEFAULT

KEYS=("interval","shuffle","fit","album","overlay","fields","flag","folder_mode","position",
      "opacity","font_size","duration","quality","prefetch","source_ids","favorites_only","geolocate")

def clean_settings(data,base=None,profile=False):
    if not isinstance(data,dict):raise ValueError("Invalid settings")
    defaults=DEFAULT["settings"]
    keys=KEYS if profile else tuple(defaults)
    result={k:copy.deepcopy((base or defaults).get(k,defaults[k])) for k in keys}
    for key in keys:
        if key not in data:continue
        value=data[key]
        opts={"fit":{"contain","cover"},"folder_mode":{"direct","parent","path","none"},
              "position":{"top-left","top-right","bottom-left","bottom-right"},"quality":{"economy","balanced","full"}}
        ranges={"interval":(5,600),"opacity":(0,100),"font_size":(12,64),"duration":(0,600),
                "cache_mb":(0,512),"scan_minutes":(5,1440)}
        if key in opts:
            if not isinstance(value,str) or value not in opts[key]:raise ValueError("Invalid selection")
        elif key in ranges:
            lo,hi=ranges[key]
            if type(value) is not int or not lo<=value<=hi:raise ValueError("Invalid number")
        elif key=="source_ids":
            if value is not None and (not isinstance(value,list) or len(value)>32 or
                any(not isinstance(x,str) or not re.fullmatch("[a-zA-Z0-9_-]{1,64}",x) for x in value)):
                raise ValueError("Invalid source selection")
        elif key=="fields":
            allowed={"source","title","folder","country","place","date","creator","description","camera","filename","resolution"}
            if not isinstance(value,list) or len(value)>len(allowed) or any(not isinstance(x,str) or x not in allowed for x in value):
                raise ValueError("Invalid metadata fields")
        elif key=="album":
            if not isinstance(value,str) or len(value)>1024:raise ValueError("Invalid album")
        elif isinstance(defaults[key],bool):
            if type(value) is not bool:raise ValueError("Invalid boolean")
        else:raise ValueError("Unexpected setting")
        result[key]=copy.deepcopy(value)
    return result

def validate_list(value):
    if not isinstance(value,list) or len(value)>24:raise ValueError("Invalid profiles")
    out=[];ids=set();names=set()
    for profile in value:
        if not isinstance(profile,dict):raise ValueError("Invalid profile")
        ident=profile.get("id","");name=profile.get("name","")
        if not isinstance(ident,str) or not re.fullmatch("[0-9a-f]{16}",ident) or ident in ids:raise ValueError("Invalid profile ID")
        if not isinstance(name,str) or not 1<=len(name)<=80 or name.casefold() in names:raise ValueError("Invalid profile name")
        ids.add(ident);names.add(name.casefold())
        out.append({"id":ident,"name":name,"settings":clean_settings(profile.get("settings"),profile=True)})
    return out

def snapshot(name,settings):
    if not name or len(name)>80:raise ValueError("Invalid profile name")
    return {"id":secrets.token_hex(8),"name":name,"settings":clean_settings(settings,profile=True)}

def apply(profile,current,sources):
    settings={**current,**profile["settings"]}
    if settings["source_ids"] is not None:
        ids={s["id"] for s in sources}
        settings["source_ids"]=[i for i in settings["source_ids"] if i in ids]
    return settings
