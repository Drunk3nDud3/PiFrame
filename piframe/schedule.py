"""Weekly local-time display rules; overnight intervals and DST-aware timezone."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import re

DEFAULT_SCHEDULE={"enabled":False,"timezone":"Europe/Berlin",
                  "days":{str(i):{"enabled":True,"start":"08:00","end":"23:00"} for i in range(7)}}
DAY_NAMES=("Montag","Dienstag","Mittwoch","Donnerstag","Freitag","Samstag","Sonntag")

def minutes(value):
    if not isinstance(value,str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",value):
        raise ValueError("Invalid local time")
    a,b=map(int,value.split(":"))
    return a*60+b

def validate(data):
    if not isinstance(data,dict) or type(data.get("enabled")) is not bool:raise ValueError("Invalid schedule")
    zone=data.get("timezone")
    if not isinstance(zone,str) or len(zone)>100:raise ValueError("Invalid timezone")
    try:ZoneInfo(zone)
    except (ValueError,ZoneInfoNotFoundError):raise ValueError("Unknown timezone") from None
    days=data.get("days")
    if not isinstance(days,dict) or set(days)!={str(i) for i in range(7)}:raise ValueError("Invalid weekdays")
    result={}
    for day,row in days.items():
        if not isinstance(row,dict) or type(row.get("enabled")) is not bool:raise ValueError("Invalid schedule row")
        minutes(row.get("start"));minutes(row.get("end"))
        result[day]={"enabled":row["enabled"],"start":row["start"],"end":row["end"]}
    return {"enabled":data["enabled"],"timezone":zone,"days":result}

def allowed(schedule,now=None):
    if not schedule["enabled"]:return True
    local=(now or datetime.now(timezone.utc)).astimezone(ZoneInfo(schedule["timezone"]))
    minute=local.hour*60+local.minute
    current=schedule["days"][str(local.weekday())]
    previous=schedule["days"][str((local.weekday()-1)%7)]
    a,b=minutes(current["start"]),minutes(current["end"])
    # Equal start/end means a full weekly day; start inclusive, end exclusive.
    if current["enabled"] and (a==b or (a<b and a<=minute<b) or (a>b and minute>=a)):
        return True
    a,b=minutes(previous["start"]),minutes(previous["end"])
    return previous["enabled"] and a>b and minute<b
