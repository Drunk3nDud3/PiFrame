const images=[document.getElementById("photo-a"),document.getElementById("photo-b")];
const overlay=document.getElementById("overlay"),empty=document.getElementById("empty");
let active=0, shown=null, pending=null, retry=0, prefetched=null, fetching=false, last=null;
function hide(){images.forEach(i=>i.classList.remove("visible"));overlay.hidden=true;empty.hidden=true;shown=null;}
function show(s){
 last=s;
 if(!s.display){hide();return;}
 if(!s.current){hide();empty.hidden=false;empty.textContent=(s.frame_message||"Keine Bildquelle mit Fotos verbunden.")+(s.frame_status==="no_sources"||s.frame_status==="no_photos"?" Bitte Bildquelle im Webmenü einrichten.":"")+(s.setup_url?" "+s.setup_url:"");return;}
 images.forEach(i=>i.style.objectFit=s.settings.fit);
 if(shown!==s.current && pending!==s.current && Date.now()>retry){
   const id=s.current,target=images[1-active];pending=id;
   target.onload=()=>{if(pending!==id)return;pending=null;if(!last?.display||last.current!==id)return;images[active].classList.remove("visible");target.classList.add("visible");active=1-active;shown=id;empty.hidden=true;};
   target.onerror=()=>{if(pending===id){pending=null;retry=Date.now()+15000;if(!shown){empty.hidden=false;empty.textContent="Bild momentan nicht verfügbar – PiFrame wartet auf die Quelle.";}}};
   target.src="/media/"+id;
 }
 const visible=shown===s.current && s.settings.overlay && s.overlay.length && (!s.settings.duration||s.elapsed<=s.settings.duration);
 overlay.hidden=!visible;
 if(visible){overlay.className=s.settings.position;overlay.style.fontSize=s.settings.font_size+"px";overlay.style.backgroundColor="rgba(0,0,0,"+(s.settings.opacity/100)+")";overlay.replaceChildren(...s.overlay.map(item=>{const p=document.createElement("p");p.dataset.kind=item.kind;p.textContent=item.text;return p;}));}
 // Prefetch only when the optional bounded cache is enabled.
 if(shown===s.current&&s.next!==s.current&&s.settings.prefetch&&s.settings.cache_mb>0&&prefetched!==s.next){
   prefetched=s.next;fetch("/media/"+s.next,{cache:"no-store"}).then(r=>{if(!r.ok)prefetched=null;else return r.arrayBuffer();}).catch(()=>{prefetched=null;});
 }
}
async function poll(){if(fetching)return;fetching=true;try{const r=await fetch("/api/frame",{cache:"no-store"});if(r.ok)show(await r.json());else throw Error();}catch(e){if(!shown){empty.hidden=false;empty.textContent="Warte auf Verbindung zu PiFrame …";}}finally{fetching=false;}}
async function tick(){await poll();setTimeout(tick,last&&!last.current?5000:2000);}
tick();
