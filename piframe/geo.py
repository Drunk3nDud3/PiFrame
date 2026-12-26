"""Offline nearest-place lookup. GeoNames data is CC BY, see README."""
import argparse
from importlib.resources import files
import logging
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time

log=logging.getLogger(__name__)
MAX_KM=70
VERSION=1

def create_index(target, records=None):
    """Streaming import keeps memory low, even on 512 MB devices."""
    target=Path(target);target.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".geo-",suffix=".sqlite",dir=target.parent)
    os.close(fd)
    conn=None
    try:
        conn=sqlite3.connect(tmp)
        conn.execute("CREATE TABLE places(name TEXT, country TEXT, lat REAL, lon REAL)")
        if records is None:
            import ijson
            with files("geonamescache").joinpath("data","cities5000.json").open("rb") as source:
                _insert(conn,(value for _,value in ijson.kvitems(source,"",use_float=True)))
        else:_insert(conn,records)
        conn.execute("CREATE INDEX coords ON places(lat,lon)")
        conn.execute(f"PRAGMA user_version={VERSION}")
        conn.commit();conn.close();conn=None
        os.replace(tmp,target)
    finally:
        if conn is not None:conn.close()
        Path(tmp).unlink(missing_ok=True)

def _insert(conn,records):
    def row(record):
        return (str(record["name"])[:180],str(record["countrycode"]).upper(),
                float(record["latitude"]),float(record["longitude"]))
    conn.executemany("INSERT INTO places VALUES(?,?,?,?)",(row(r) for r in records))

def distance(lat,lon,other_lat,other_lon):
    lat1,lat2=map(math.radians,(lat,other_lat))
    delta=math.radians(other_lon-lon)
    a=math.sin((lat2-lat1)/2)**2+math.cos(lat1)*math.cos(lat2)*math.sin(delta/2)**2
    return 6371*2*math.asin(math.sqrt(min(1,max(0,a))))

def nearest(target,lat,lon):
    if not isinstance(lat,(int,float)) or not isinstance(lon,(int,float)) or not (-90<=lat<=90 and -180<=lon<=180):
        return {}
    # Longitude wrap is handled in the great-circle distance; SQL filters latitude only.
    delta=MAX_KM/110+0.05
    conn=sqlite3.connect(f"{Path(target).resolve().as_uri()}?mode=ro",uri=True)
    try:
        candidates=[]
        for name,code,plat,plon in conn.execute("SELECT name,country,lat,lon FROM places WHERE lat BETWEEN ? AND ?",(lat-delta,lat+delta)):
            d=distance(lat,lon,plat,plon)
            if d<=MAX_KM:candidates.append((d,name,code))
    finally:conn.close()
    if not candidates:return {"geo_checked":VERSION}
    candidates.sort()
    d,name,code=candidates[0]
    # Near a border, do not claim a country merely from the nearest settlement.
    uncertain=any(c!=code and other-d<15 for other,_,c in candidates[1:])
    result={"geo_checked":VERSION,"geo_place":name,"geo_distance_km":round(d,1),
            "geo_country":"" if uncertain else code,"geo_nearest_country":code,
            "geo_source":"GeoNames (approximate)"}
    return result

class Geocoder:
    def __init__(self,base):
        self.target=Path(base)/"geonames.sqlite3"
        self.lock=threading.Lock()
        self.building=False
        self.retry_after=0

    def _build(self):
        try:create_index(self.target)
        except Exception as exc:
            log.warning("Offline place index unavailable (%s)",type(exc).__name__)
            self.retry_after=time.monotonic()+300
        finally:
            with self.lock:self.building=False

    def resolve(self,meta):
        if meta.get("geo_checked")==VERSION or "latitude" not in meta or "longitude" not in meta:return {}
        if not self.target.exists():
            with self.lock:
                if not self.building and time.monotonic()>self.retry_after:
                    self.building=True
                    threading.Thread(target=self._build,daemon=True,name="offline-geocoder").start()
            return {}
        try:return nearest(self.target,meta["latitude"],meta["longitude"])
        except (OSError,sqlite3.Error,ValueError):return {}

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--data",required=True)
    args=p.parse_args();target=Path(args.data)/"geonames.sqlite3"
    if not target.exists():create_index(target)
