let state=null,current=null;
const csrf=document.querySelector('meta[name=csrf]').content;
const preview=document.getElementById("preview-image"),empty=document.getElementById("preview-empty");
const display=document.getElementById("display"),play=document.getElementById("play");
function apply(s){
 state=s;document.getElementById("photo-count").textContent=s.count;
 document.getElementById("scan-state").textContent=({idle:"Bereit",running:"Läuft",ready:"Aktuell",error:"Verbindungsfehler"})[s.scan.state]||s.scan.state;
 document.getElementById("scan-detail").textContent=s.scan.message||"";
 display.textContent=s.display?"Anzeige ausschalten":"Anzeige einschalten";
 play.textContent=s.playing?"Pause":"Fortsetzen";
 document.getElementById("album").value=s.settings.album;
 const id=s.display?s.current:null;
 if(id!==current){current=id;if(id){preview.src="/media/"+id;}else{preview.removeAttribute("src");preview.style.display="none";}}
 empty.hidden=Boolean(id);
 if(!id)empty.textContent=s.display?"Noch kein Bild verfügbar":"Anzeige ausgeschaltet";
 document.getElementById("preview-meta").textContent=id?s.overlay.map(v=>v.text).join(" · "):"";
}
preview.onload=()=>{preview.style.display="block";empty.hidden=true;};
preview.onerror=()=>{preview.style.display="none";empty.hidden=false;empty.textContent="Bild nicht verfügbar";};
async function refresh(){try{const r=await fetch("/api/frame",{cache:"no-store"});if(r.ok)apply(await r.json());else throw Error();}catch(e){document.getElementById("player-message").textContent="Verbindung zum Bilderrahmen unterbrochen.";}}
async function command(action,value){try{const r=await fetch("/api/control",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},body:JSON.stringify({action,value})});if(!r.ok)throw Error();apply(await r.json());document.getElementById("player-message").textContent="";}catch(e){document.getElementById("player-message").textContent="Aktion fehlgeschlagen."}}
document.querySelectorAll("[data-action]").forEach(b=>b.onclick=()=>{if(!state)return;const action=b.dataset.action;command(action,action==="display"?!state.display:action==="play"?!state.playing:undefined);});
document.getElementById("album").onchange=e=>command("album",e.target.value);
refresh();setInterval(refresh,2000);
