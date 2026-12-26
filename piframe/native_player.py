"""Optional SDL player for small Raspberry Pis; no Chromium required."""
import argparse
import http.cookiejar
import io
import json
import queue
import re
import threading
import time
import urllib.error
import urllib.request
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path

class CSRFParser(HTMLParser):
    token=""
    def handle_starttag(self,tag,attrs):
        values=dict(attrs)
        if tag=="meta" and values.get("name")=="csrf":self.token=values.get("content","")

class LocalFrame:
    def __init__(self,key):
        self.key=key
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),
                    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.base="http://127.0.0.1:8080"

    def get(self,path):
        with self.opener.open(self.base+path,timeout=15) as result:
            return result.read(8*1024*1024+1)

    def enroll(self):
        parser=CSRFParser()
        parser.feed(self.get("/kiosk").decode("utf-8"))
        req=urllib.request.Request(self.base+"/kiosk",method="POST",
            headers={"Content-Type":"application/json","X-CSRF-Token":parser.token},
            data=json.dumps({"key":self.key}).encode())
        with self.opener.open(req,timeout=15) as response:
            if response.status!=200:raise RuntimeError("Kiosk authentication failed")

    def snapshot(self):
        try:return json.loads(self.get("/api/frame"))
        except urllib.error.HTTPError as error:
            if error.code!=401:raise
            self.enroll()
            return json.loads(self.get("/api/frame"))

def read_frames(client,out,finished):
    current=None;payload=None;retry_after=0
    while not finished.is_set():
        delay=2
        try:
            state=client.snapshot()
            wanted=(state["current"],state["settings"]["quality"])
            if not wanted[0]:
                # No selected photo: release the image and wait more quietly
                # until the user adds a source or changes the selection.
                current=None;payload=None;retry_after=0;delay=5
            elif state["display"] and current!=wanted:
                if time.monotonic()>=retry_after:
                    try:
                        candidate=client.get("/media/"+wanted[0])
                        if len(candidate)>8*1024*1024:raise ValueError("Preview too large")
                        current=wanted;payload=candidate;retry_after=0
                    except (OSError,ValueError,RuntimeError):
                        retry_after=time.monotonic()+15
                if current!=wanted:
                    state["overlay"]=[]
                    state["frame_status"]="unavailable"
                    state["frame_message"]="Bild momentan nicht verfügbar – PiFrame wartet auf die Quelle."
            item=(state,current,payload)
            try:out.get_nowait()
            except queue.Empty:pass
            out.put_nowait(item)
        except (OSError,ValueError,RuntimeError,KeyError):
            delay=5
        finished.wait(delay)

@lru_cache(maxsize=32)
def flag_pixels(flag,size):
    from PIL import Image,ImageDraw,ImageFont
    font_path="/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"
    try:
        font=ImageFont.truetype(font_path,109)
        img=Image.new("RGBA",(180,140))
        ImageDraw.Draw(img).text((0,0),flag,font=font,embedded_color=True)
        bbox=img.getbbox()
        if bbox:
            img=img.crop(bbox);img.thumbnail((size*2,size))
            return img.tobytes(),img.size
    except (OSError,ValueError):
        pass
    return None

def overlay_lines(pygame,state,max_width):
    settings=state["settings"]
    size=settings["font_size"]
    font=pygame.font.SysFont("DejaVu Sans",size)
    rows=[]
    for field in state["overlay"]:
        text=field["text"]
        icon=None
        if field["kind"]=="country" and re.match(r"^[\U0001f1e6-\U0001f1ff]{2}",text):
            flag=text[:2];text=text[2:].lstrip()
            pixels=flag_pixels(flag,size)
            if pixels:
                icon=pygame.image.fromstring(pixels[0],pixels[1],"RGBA")
            else:
                code="".join(chr(ord(c)-0x1f1e6+65) for c in flag)
                text=f"[{code}] {text}"
        max_chars=max(8,max_width//max(1,size//2))
        text=text[:max_chars*2]
        words=text.split()
        line=""
        for word in words:
            word=word[:max_chars]
            if line and font.size(line+" "+word)[0]>max_width-40:
                rows.append((icon,font.render(line,True,"white")));icon=None;line=word
            else:line=(line+" "+word).strip()
        if line:rows.append((icon,font.render(line,True,"white")))
    return rows

def draw_waiting(pygame,screen,state):
    width,height=screen.get_size()
    title="PiFrame"
    message=state.get("frame_message") or "Keine Bildquelle mit Fotos verbunden."
    lines=[(title,True),(message,False)]
    if state.get("frame_status") in ("no_sources","no_photos"):
        lines.append(("Bitte Bildquelle im Webmenü einrichten.",False))
    if state.get("setup_url"):lines.append((state["setup_url"],False))
    font_size=max(14,min(26,width//28))
    y=height//2-len(lines)*(font_size+12)//2
    for line,large in lines:
        size=font_size*2 if large else font_size
        font=pygame.font.SysFont("DejaVu Sans",size,bold=large)
        while size>12 and font.size(line)[0]>width-30:
            size-=1;font=pygame.font.SysFont("DejaVu Sans",size,bold=large)
        img=font.render(line,True,"white" if large else (180,180,180))
        screen.blit(img,((width-img.get_width())//2,y))
        y+=img.get_height()+12

def draw(pygame,screen,state,image):
    screen.fill("black")
    if not state["display"]:return
    width,height=screen.get_size()
    if image is None:
        draw_waiting(pygame,screen,state)
        return
    if image is not None:
        w,h=image.get_size()
        factor=(max if state["settings"]["fit"]=="cover" else min)(width/w,height/h)
        size=(max(1,int(w*factor)),max(1,int(h*factor)))
        resized=pygame.transform.smoothscale(image,size)
        screen.blit(resized,((width-size[0])//2,(height-size[1])//2))
    if state["settings"]["overlay"] and (not state["settings"]["duration"] or state["elapsed"]<=state["settings"]["duration"]):
        rows=overlay_lines(pygame,state,int(width*.85))
        if rows:
            pad=12;gap=5
            w=min(int(width*.92),max(t.get_width()+(i.get_width()+8 if i else 0) for i,t in rows)+pad*2)
            heights=[max(t.get_height(),i.get_height() if i else 0) for i,t in rows]
            h=min(int(height*.92),sum(heights)+gap*(len(rows)-1)+pad*2)
            box=pygame.Surface((w,h),pygame.SRCALPHA)
            box.fill((0,0,0,round(state["settings"]["opacity"]*2.55)))
            pos=state["settings"]["position"];y=pad
            for (icon,text),line_height in zip(rows,heights):
                x=pad
                if icon:
                    box.blit(icon,(x,y));x+=icon.get_width()+8
                box.blit(text,(x,y));y+=line_height+gap
            screen.blit(box,(width-w-int(width*.03) if pos.endswith("right") else int(width*.03),
                             height-h-int(height*.03) if pos.startswith("bottom") else int(height*.03)))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--key-file",required=True)
    args=parser.parse_args()
    import pygame
    pygame.display.init();pygame.font.init()
    screen=pygame.display.set_mode((0,0),pygame.FULLSCREEN)
    pygame.mouse.set_visible(False)
    screen.fill("black");pygame.display.flip()
    q=queue.Queue(maxsize=1);finished=threading.Event()
    client=LocalFrame(Path(args.key_file).read_text().strip())
    threading.Thread(target=read_frames,args=(client,q,finished),daemon=True).start()
    clock=pygame.time.Clock();previous_key=None;image_key=None;image=None
    try:
        while not finished.is_set():
            for event in pygame.event.get():
                if event.type==pygame.QUIT or event.type==pygame.KEYDOWN and event.key==pygame.K_ESCAPE:
                    return
            try:state,current,payload=q.get_nowait()
            except queue.Empty:
                clock.tick(8);continue
            if current is None:
                image_key=None;image=None
            elif payload and image_key!=current:
                image=pygame.image.load(io.BytesIO(payload),"photo.jpg").convert()
                image_key=current
            settings=state["settings"]
            visible=not settings["duration"] or state["elapsed"]<=settings["duration"]
            key=(current,state["display"],settings["fit"],settings["position"],settings["opacity"],
                 settings["font_size"],visible,json.dumps(state["overlay"],ensure_ascii=False),
                 state.get("setup_url"),state.get("frame_status"),state.get("frame_message"))
            if key!=previous_key:
                draw(pygame,screen,state,image if state["current"] else None)
                pygame.display.flip();previous_key=key
            clock.tick(8)
    finally:
        finished.set();pygame.quit()

if __name__=="__main__":main()
