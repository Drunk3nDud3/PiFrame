from io import BytesIO
from functools import lru_cache
from pathlib import PurePosixPath
import gettext
import tempfile
import pycountry
from PIL import Image, ImageOps, IptcImagePlugin, ExifTags

MAX_BYTES = 100 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 65_000_000

def clean(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace").strip("\x00 ")[:1000]
    if isinstance(value, (list, tuple)):
        return ", ".join(clean(x) for x in value)[:1000]
    if isinstance(value, dict):
        return ", ".join(clean(v) for k, v in value.items() if not k.startswith("@"))[:1000]
    return str(value or "").strip("\x00 ")[:1000]

def coords(gps):
    def degrees(values, ref):
        d, m, s = [float(v) for v in values]
        return (d + m/60 + s/3600) * (-1 if ref in ("S", "W", b"S", b"W") else 1)
    try:
        if gps[1] not in ("N", "S", b"N", b"S") or gps[3] not in ("E", "W", b"E", b"W"):
            return {}
        lat, lon = degrees(gps[2], gps[1]), degrees(gps[4], gps[3])
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return {"latitude": lat, "longitude": lon}
    except (KeyError, ValueError, TypeError, ZeroDivisionError, OverflowError):
        pass
    return {}

def extract(image):
    result = {"width": image.width, "height": image.height}
    exif = image.getexif()
    try:
        tags = {**dict(exif), **dict(exif.get_ifd(ExifTags.IFD.Exif))}
    except (KeyError, ValueError, TypeError, OSError):
        tags = dict(exif)
    fields = {"date": tags.get(36867) or tags.get(306), "camera": tags.get(272),
              "creator": tags.get(315), "description": tags.get(270)}
    for key, value in fields.items():
        if value:
            result[key] = clean(value)
    try:
        result.update(coords(exif.get_ifd(ExifTags.IFD.GPSInfo)))
    except (KeyError, ValueError, TypeError, OSError):
        pass
    try:
        iptc = IptcImagePlugin.getiptcinfo(image) or {}
        for tag, key in {(2,5):"title",(2,120):"description",(2,80):"creator",
                         (2,90):"place",(2,101):"country_name",(2,100):"country"}.items():
            if iptc.get(tag):
                result[key] = clean(iptc[tag])
    except (ValueError, TypeError, OSError):
        pass
    try:
        def visit(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    key = k.split(":")[-1].lower()
                    mapped = {"title":"title", "description":"description", "creator":"creator",
                              "city":"place","country":"country_name","countrycode":"country",
                              "datetimeoriginal":"date"}.get(key)
                    if mapped and clean(v):
                        result[mapped] = clean(v)
                    elif isinstance(v, (dict,list)):
                        visit(v)
            elif isinstance(node, list):
                for child in node:
                    visit(child)
        visit(image.getxmp())
    except Exception:
        # Invalid embedded XMP must not make an otherwise valid photo unusable.
        pass
    code = result.get("country","").upper()
    country = pycountry.countries.get(alpha_2=code) if len(code)==2 else (
        pycountry.countries.get(alpha_3=code) if len(code)==3 else None)
    if country:
        result["country"] = country.alpha_2
    else:
        result.pop("country", None)
    return result

PROFILES = {"economy": ((1280,720), 80, 16_000_000),
            "balanced": ((1920,1080), 85, 32_000_000),
            "full": ((2560,1440), 90, 65_000_000)}

def render(stream, quality="economy"):
    bounds, jpeg_quality, nonjpeg_limit = PROFILES[quality]
    # Limit decompression and input size; spill large source files to a temporary file.
    with tempfile.SpooledTemporaryFile(max_size=512*1024) as tmp:
        total = 0
        while chunk := stream.read(1024*1024):
            total += len(chunk)
            if total > MAX_BYTES:
                raise ValueError("Image exceeds 100 MB")
            tmp.write(chunk)
        tmp.seek(0)
        with Image.open(tmp) as img:
            if img.width * img.height > Image.MAX_IMAGE_PIXELS:
                raise ValueError("Image exceeds pixel limit")
            meta = extract(img)
            target = bounds if img.width >= img.height else bounds[::-1]
            # JPEG supports reduced-size decoding, avoiding full-size sensor buffers.
            if img.format == "JPEG":
                img.draft("RGB",target)
            elif img.width*img.height > nonjpeg_limit:
                raise ValueError("Non-JPEG image exceeds selected profile's decode limit")
            # Resize before rotating or converting, so copies are display-sized.
            img.thumbnail(target, Image.Resampling.LANCZOS)
            ImageOps.exif_transpose(img,in_place=True)
            if "A" in img.getbands() or "transparency" in img.info:
                rgb=Image.new("RGB",img.size,(16,16,16))
                rgba=img.convert("RGBA")
                rgb.paste(rgba,mask=rgba.getchannel("A"))
            elif img.mode!="RGB": rgb=img.convert("RGB")
            else: rgb=img
            out=BytesIO()
            rgb.save(out,"JPEG",quality=jpeg_quality,optimize=False)
            return out.getvalue(), meta

@lru_cache(maxsize=256)
def country_label(code, fallback="", lang="de"):
    country = pycountry.countries.get(alpha_2=code.upper()) if len(code)==2 else None
    if not country:
        return fallback, ""
    name = gettext.translation("iso3166-1", pycountry.LOCALES_DIR, languages=[lang], fallback=True).gettext(country.name)
    flag = "".join(chr(0x1F1E6+ord(c)-65) for c in country.alpha_2)
    return name, flag

def overlay(photo, settings):
    if not photo or not settings["overlay"]:
        return []
    meta = photo["meta"]
    code=meta.get("country","")
    country_fallback=meta.get("country_name","")
    geo_allowed=settings.get("geolocate",False)
    inferred_country=geo_allowed and not (code or country_fallback) and bool(meta.get("geo_country"))
    name,flag=country_label(code or (meta.get("geo_country","") if inferred_country else ""),country_fallback)
    if inferred_country and name:name+=" (geschätzt)"
    place=meta.get("place","")
    if geo_allowed and not place and meta.get("geo_place") and (not code or code==meta.get("geo_nearest_country")):
        place="Nähe "+meta["geo_place"]+" (geschätzt)"
    parts = PurePosixPath(photo["relative"]).parts[:-1]
    mode = settings["folder_mode"]
    folder = (parts[-1] if parts else "") if mode=="direct" else (
        parts[-2] if len(parts)>1 else "") if mode=="parent" else (
        " / ".join(parts) if mode=="path" else "")
    items = {
        "source": photo.get("source_name",""), "title": meta.get("title",""), "date": meta.get("date","").replace(":", "-",2)
                    if meta.get("date","")[:4].isdigit() and meta.get("date","")[4:5]==":" else meta.get("date",""),
        "country": " ".join(x for x in [flag if settings["flag"] else "",name] if x),
        "place": place, "folder": folder, "creator": meta.get("creator",""),
        "description": meta.get("description",""), "camera": meta.get("camera",""),
        "filename": PurePosixPath(photo["relative"]).name,
        "resolution": f'{meta["width"]} × {meta["height"]}' if meta.get("width") else "",
    }
    return [{"kind": key, "text": items[key]} for key in settings["fields"] if items.get(key)]
