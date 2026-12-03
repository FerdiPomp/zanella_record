"""Interfaccia locale senza endpoint di download dei video."""
from __future__ import annotations

import json
import logging
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .catalog import Catalog
from .config import load, save

HTML = r"""<!doctype html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Zanella Record</title><style>body{font:16px system-ui;margin:2rem auto;max-width:1050px;padding:0 1rem;color:#18222b;background:#f4f6f8}h1{margin-bottom:.25rem}.card{background:white;border-radius:12px;padding:1.2rem;margin:1rem 0;box-shadow:0 2px 10px #0001}button,input{font:inherit;padding:.5rem}button{cursor:pointer}table{width:100%;border-collapse:collapse}td,th{text-align:left;border-bottom:1px solid #ddd;padding:.5rem}img{max-width:100%;cursor:crosshair;border:2px solid #444}.muted{color:#58636f}#error{color:#a21b1b}.roi{display:flex;gap:1rem;align-items:center;flex-wrap:wrap}</style></head><body>
<h1>Zanella Record</h1><p class="muted">Raccolta video SVO2 della postazione</p><section class="card"><h2>Stato</h2><div id="state">Caricamento…</div><p id="error"></p></section>
<section class="card"><h2>Zona osservata</h2><p>Fai clic sull'immagine per creare un poligono attorno a forno, pressa e area operatore. Usa almeno tre punti. Fino al salvataggio della zona viene conservato tutto il video della fascia oraria.</p><div style="position:relative;display:inline-block;max-width:100%"><img id="snapshot" alt="Ultimo frame camera" style="display:block"><canvas id="overlay" style="position:absolute;inset:0;width:100%;height:100%;pointer-events:none"></canvas></div><div class="roi"><button id="clear">Azzera punti</button><button id="save">Salva zona</button><span id="points"></span></div></section>
<section class="card"><h2>Fascia di acquisizione</h2><label>Da <input type="time" id="start"></label> <label>a <input type="time" id="end"></label> <button id="save-hours">Salva orari</button></section>
<section class="card"><h2>Clip conservate</h2><p>I file si copiano dalla Box tramite SSH o accesso ai file. Qui è disponibile solo l'eliminazione manuale.</p><table><thead><tr><th>Inizio</th><th>Durata</th><th>Dimensione</th><th>File</th><th></th></tr></thead><tbody id="clips"></tbody></table></section>
<section class="card"><h2>Segmenti da controllare</h2><p>File interrotti o con errore restano sul disco. Verificali manualmente prima di rimuoverli.</p><ul id="issues"></ul></section>
<section class="card"><h2>Log recenti</h2><pre id="logs" style="overflow:auto;max-height:20rem"></pre></section>
<script>
let config={},points=[];const $=id=>document.getElementById(id);
async function api(url,opts){const r=await fetch(url,opts);const data=await r.json();if(!r.ok)throw Error(data.error||r.status);return data}
function draw(){const img=$('snapshot'),canvas=$('overlay');canvas.width=img.clientWidth;canvas.height=img.clientHeight;const c=canvas.getContext('2d');c.clearRect(0,0,canvas.width,canvas.height);if(points.length){c.beginPath();points.forEach(([x,y],i)=>i?c.lineTo(x*canvas.width,y*canvas.height):c.moveTo(x*canvas.width,y*canvas.height));if(points.length>2)c.closePath();c.fillStyle='#00b7ff44';c.fill();c.strokeStyle='#00b7ff';c.lineWidth=3;c.stroke();for(const [x,y] of points){c.beginPath();c.arc(x*canvas.width,y*canvas.height,5,0,2*Math.PI);c.fillStyle='#f22';c.fill()}}$('points').textContent=points.length+' punti'}
async function refresh(){try{const s=await api('/api/status');$('state').textContent=`${s.state||'—'} · camera: ${s.camera||'—'} · disco libero: ${(s.free_bytes/1073741824||0).toFixed(1)} GB · file corrente: ${s.recording||'—'} · YOLO: ${s.pose||'—'}`;$('error').textContent=s.error||s.frame_gap||'';const clips=await api('/api/clips');$('clips').replaceChildren(...clips.map(c=>{const tr=document.createElement('tr');const vals=[new Date(c.start*1000).toLocaleString(),((c.end-c.start)/60).toFixed(1)+' min',(c.size/1048576).toFixed(1)+' MB',c.path.split('/').pop()];for(const v of vals){const td=document.createElement('td');td.textContent=v;tr.append(td)}const td=document.createElement('td'),b=document.createElement('button');b.textContent='Elimina';b.onclick=async()=>{if(confirm('Eliminare definitivamente questa clip dalla Box?')){await api('/api/clips/'+c.id,{method:'DELETE'});refresh()}};td.append(b);tr.append(td);return tr}));$('issues').replaceChildren(...(await api('/api/issues')).map(i=>{const li=document.createElement('li');li.textContent=`${i.state}: ${i.path.split('/').pop()} · ${i.reason}`;return li}));$('logs').textContent=(await api('/api/logs')).join('\n');$('snapshot').onload=draw;$('snapshot').src='/api/snapshot?t='+Date.now()}catch(e){$('error').textContent=e.message}}
async function init(){config=await api('/api/config');points=config.roi||[];$('start').value=config.schedule_start;$('end').value=config.schedule_end;draw();refresh();setInterval(refresh,5000)}
$('snapshot').onclick=e=>{const b=e.target.getBoundingClientRect();points.push([Math.max(0,Math.min(1,(e.clientX-b.left)/b.width)),Math.max(0,Math.min(1,(e.clientY-b.top)/b.height))]);draw()};
$('clear').onclick=()=>{points=[];draw()};
$('save').onclick=async()=>{if(points.length<3){alert('Servono almeno tre punti');return}config=await api('/api/config',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({...config,roi:points})});alert('Zona salvata')};
$('save-hours').onclick=async()=>{config=await api('/api/config',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({...config,schedule_start:$('start').value,schedule_end:$('end').value})});alert('Orari salvati')};init();
</script></body></html>"""


def make_handler(root: Path):
    root = Path(root)

    class Handler(BaseHTTPRequestHandler):
        def _json(self, code, value):
            body = json.dumps(value).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _catalog(self, function):
            catalog = Catalog(root)
            try:
                return function(catalog)
            finally:
                catalog.close()

        def _write_allowed(self):
            origin = self.headers.get("Origin")
            host = self.headers.get("Host", "")
            if origin and urlparse(origin).netloc != host:
                self._json(403, {"error": "Origin non consentita"})
                return False
            return True

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                body = HTML.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path == "/api/status":
                result = self._catalog(lambda c: c.statuses())
                result["free_bytes"] = shutil.disk_usage(root).free
                self._json(200, result)
            elif path == "/api/clips":
                self._json(200, self._catalog(lambda c: c.clips()))
            elif path == "/api/issues":
                self._json(200, self._catalog(lambda c: c.issues()))
            elif path == "/api/config":
                self._json(200, load(root / "config.json"))
            elif path == "/api/logs":
                logfile = root / "record.log"
                lines = logfile.read_text(errors="replace").splitlines()[-80:] if logfile.exists() else []
                self._json(200, lines)
            elif path == "/api/snapshot":
                snapshot = root / "snapshot.jpg"
                if not snapshot.exists():
                    self._json(404, {"error": "Nessuna immagine disponibile"})
                    return
                body = snapshot.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self._json(404, {"error": "Endpoint inesistente"})

        def do_PUT(self):
            if self.path != "/api/config" or not self._write_allowed():
                if self.path != "/api/config": self._json(404, {"error": "Endpoint inesistente"})
                return
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                self._json(415, {"error": "Serve application/json"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 65536:
                    raise ValueError("Dimensione configurazione non valida")
                data = json.loads(self.rfile.read(length))
                self._json(200, save(root / "config.json", data))
            except (ValueError, TypeError, KeyError) as exc:
                self._json(400, {"error": str(exc)})

        def do_DELETE(self):
            if not self._write_allowed():
                return
            path = urlparse(self.path).path
            if not path.startswith("/api/clips/"):
                self._json(404, {"error": "Endpoint inesistente"})
                return
            ident = path.removeprefix("/api/clips/")
            if len(ident) != 32 or any(ch not in "0123456789abcdef" for ch in ident):
                self._json(400, {"error": "ID clip non valido"})
                return
            try:
                deleted = self._catalog(lambda c: c.delete_clip(ident))
                self._json(200 if deleted else 404, {"deleted": deleted})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})

        def log_message(self, fmt, *args):
            logging.getLogger(__name__).info("web %s", fmt % args)

    return Handler


def serve(root: Path, host: str, port: int):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with ThreadingHTTPServer((host, port), make_handler(root)) as server:
        logging.getLogger(__name__).info("Interfaccia su http://%s:%s", host, port)
        server.serve_forever()
