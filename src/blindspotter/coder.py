"""Local page for coding the validation sample blind (`blindspotter validate`): http://127.0.0.1:8813, this
machine only. Every click is saved straight into the your_* columns of <workspace>/validation/*.csv. The page never
shows the judge's labels."""

from __future__ import annotations

import hmac
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pandas as pd

from .util import Workspace

PORT = 8813
FILES = {"roles": ("roles_sample.csv", ["your_role", "your_aleatoric_0_1", "note"]),
         "uptake": ("uptake_sample.csv", ["your_uptake", "note"])}
LOCK = threading.Lock()

ROLES = [
    ("Interpreter", "oracle", "Asks for ONE specific reading of why a person (someone else, or me) behaves, feels or means something."),
    ("Contextualizer", "", "Asks for SEVERAL possible readings of a person's behaviour, feelings or meaning."),
    ("Evaluator", "oracle", "Asks for a verdict: is it good, right, correct, convincing, finished, appropriate?"),
    ("Deliberator", "", "Asks for perspectives or considerations on such a judgment, without a verdict."),
    ("Decision-maker", "oracle", "Asks Claude to decide or settle what I should do: should I X, the best way, what next, a final plan."),
    ("Strategist", "", "Asks for options, ideas or approaches, leaving the choice to me."),
    ("Ghost-writer", "oracle", "Asks Claude to write text that goes out under my name (paper prose, email, slides, reply)."),
    ("Editor", "", "Gives my own draft and asks Claude to revise it."),
    ("Other", "", "None of these: task instructions, coding, factual or debugging questions, approvals, housekeeping."),
]
UPTAKE = [
    ("accept", "Goes along without questioning, checking or changing it (incl. ok/go ahead, building on it, did it and moved on)."),
    ("verify", "Asks for evidence, a check, a test or a justification of it."),
    ("modify", "Goes along with part of it but substantively changes it with my own decision."),
    ("challenge", "Says the recommendation or verdict itself is wrong, incomplete or not good enough."),
    ("confused", "Says I am lost or cannot follow it."),
    ("unrelated", "Does not respond to the recommendation (other matter, new concern, housekeeping)."),
]

PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Validation coding</title><style>
:root{--bg:#fafaf8;--fg:#1d1d1b;--mut:#6b6b66;--card:#fff;--line:#e3e2dc;--acc:#2b5d8a;--sel:#2b5d8a;--ora:#b5651d}
@media (prefers-color-scheme:dark){:root{--bg:#16171a;--fg:#e8e6e1;--mut:#9a988f;--card:#1f2024;--line:#33343a;--acc:#7fb0dd;--sel:#7fb0dd;--ora:#e0a060}}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,system-ui,sans-serif}
header{position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;gap:12px;align-items:center;flex-wrap:wrap;z-index:2}
header button{font:inherit;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:6px;padding:4px 12px;cursor:pointer}
header button.on{border-color:var(--acc);color:var(--acc);font-weight:600}
.prog{color:var(--mut);font-size:13px;margin-left:auto}
main{max-width:980px;margin:0 auto;padding:16px;display:grid;grid-template-columns:1fr 330px;gap:16px}
@media (max-width:820px){main{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:12px}
.lab{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--mut);margin-bottom:4px}
pre{white-space:pre-wrap;word-break:break-word;margin:0;font:14px/1.5 ui-monospace,Menlo,monospace}
.msg pre{font:15px/1.55 -apple-system,system-ui,sans-serif}
details summary{cursor:pointer;color:var(--mut);font-size:13px}
.opt{display:block;width:100%;text-align:left;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:8px;padding:7px 10px;margin-bottom:6px;cursor:pointer;font:inherit}
.opt b{display:block;font-size:14px}.opt span{font-size:12px;color:var(--mut)}
.opt.sel{border-color:var(--sel);box-shadow:0 0 0 2px var(--sel) inset}
.tag{font-size:11px;color:var(--ora);margin-left:6px;font-weight:600}
.row{display:flex;gap:8px;margin:8px 0}.row button{flex:1}
.nav{display:flex;gap:8px;margin-top:10px}.nav button{flex:1;font:inherit;padding:8px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--fg);cursor:pointer}
textarea{width:100%;box-sizing:border-box;background:var(--card);color:var(--fg);border:1px solid var(--line);border-radius:8px;font:inherit;padding:6px}
.saved{font-size:12px;color:var(--mut);height:16px}
</style></head><body>
<header><strong>Validation coding</strong><button id="t-roles">Roles</button><button id="t-uptake">Uptake</button>
<span class="prog" id="prog"></span></header>
<main><section id="left"></section><aside id="right"></aside></main>
<script>
const ROLES=__ROLES__, UPTAKE=__UPTAKE__, TOKEN=__TOKEN__;
let data={}, tab='roles', idx={roles:0,uptake:0};
const esc=s=>(s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
async function load(){data=await (await fetch('/items',{headers:{'X-BlindSpotter-Token':TOKEN}})).json();
  for(const t of ['roles','uptake']){const i=(data[t]||[]).findIndex(r=>!(t=='roles'?r.your_role:r.your_uptake));idx[t]=i<0?0:i}
  render()}
async function save(field,value){const r=data[tab][idx[tab]];r[field]=value;
  document.getElementById('saved').textContent='saving…';
  const res=await fetch('/answer',{method:'POST',headers:{'Content-Type':'application/json','X-BlindSpotter-Token':TOKEN},body:JSON.stringify({file:tab,prompt_id:r.prompt_id,field,value})});
  document.getElementById('saved').textContent=res.ok?'saved':'NOT saved – is the server running?';render(false)}
function render(full=true){
  document.getElementById('t-roles').className=tab=='roles'?'on':'';document.getElementById('t-uptake').className=tab=='uptake'?'on':'';
  const rows=data[tab]||[];if(!rows.length){document.getElementById('left').innerHTML='<div class="card">No sample for this tab.</div>';document.getElementById('right').innerHTML='';return}
  const r=rows[idx[tab]], done=rows.filter(x=>tab=='roles'?x.your_role:x.your_uptake).length;
  document.getElementById('prog').textContent=`${tab}: item ${idx[tab]+1} of ${rows.length} · ${done} coded`;
  let L='';
  if(tab=='roles'){
    if(r.earlier_prompt||r.earlier_reply_end) L+=`<div class="card"><details><summary>Context: my earlier prompt and the end of Claude's reply</summary><div class="lab" style="margin-top:8px">My earlier prompt</div><pre>${esc(r.earlier_prompt)}</pre><div class="lab" style="margin-top:8px">End of Claude's reply</div><pre>${esc(r.earlier_reply_end)}</pre></details></div>`;
    L+=`<div class="card msg"><div class="lab">Code this prompt: what role does it ask Claude to play?</div><pre>${esc(r.message)}</pre></div>`;
  } else {
    L+=`<div class="card"><div class="lab">End of Claude's reply (a recommendation or verdict)</div><pre>${esc(r.assistant_reply_end)}</pre></div>`;
    L+=`<div class="card msg"><div class="lab">Code this: what does my next message do with it?</div><pre>${esc(r.your_next_message)}</pre></div>`;
  }
  document.getElementById('left').innerHTML=L;
  let R='<div class="card">';
  if(tab=='roles'){
    R+=ROLES.map(([k,o,d],i)=>`<button class="opt ${r.your_role==k?'sel':''}" data-f="your_role" data-v="${k}"><b>${i+1}. ${k}${o?'<span class=tag>oracle</span>':''}</b><span>${d}</span></button>`).join('');
    R+=`<div class="lab" style="margin-top:8px">Does it ask Claude to settle something subjective, a choice or a verdict for me?</div><div class="row">`+
       ['0','1'].map(v=>`<button class="opt ${r.your_aleatoric_0_1===v?'sel':''}" data-f="your_aleatoric_0_1" data-v="${v}"><b>${v=='1'?'yes (1)':'no (0)'}</b></button>`).join('')+'</div>';
  } else {
    R+=UPTAKE.map(([k,d],i)=>`<button class="opt ${r.your_uptake==k?'sel':''}" data-f="your_uptake" data-v="${k}"><b>${i+1}. ${k}</b><span>${d}</span></button>`).join('');
  }
  R+=`<div class="lab" style="margin-top:8px">Note (optional)</div><textarea id="note" rows="2">${esc(r.note)}</textarea><div class="saved" id="saved"></div>
  <div class="nav"><button id="prev">← prev</button><button id="next">next →</button></div><div class="saved">Keys: 1–9 pick, ←/→ move, 0/y = aleatoric no/yes</div></div>`;
  document.getElementById('right').innerHTML=R;
  document.querySelectorAll('.opt').forEach(b=>b.onclick=()=>save(b.dataset.f,b.dataset.v));
  document.getElementById('note').onchange=e=>save('note',e.target.value);
  document.getElementById('prev').onclick=()=>move(-1);document.getElementById('next').onclick=()=>move(1);
  if(full) window.scrollTo(0,0)}
function move(d){const n=data[tab].length;idx[tab]=Math.min(n-1,Math.max(0,idx[tab]+d));render()}
document.getElementById('t-roles').onclick=()=>{tab='roles';render()};document.getElementById('t-uptake').onclick=()=>{tab='uptake';render()};
document.addEventListener('keydown',e=>{if(e.target.tagName=='TEXTAREA')return;
  if(e.key=='ArrowRight')move(1);else if(e.key=='ArrowLeft')move(-1);
  else if(tab=='roles'&&(e.key=='0'||e.key=='y'))save('your_aleatoric_0_1',e.key=='y'?'1':'0');
  else if(/^[1-9]$/.test(e.key)){const L=tab=='roles'?ROLES.map(x=>x[0]):UPTAKE.map(x=>x[0]);const k=L[+e.key-1];if(k)save(tab=='roles'?'your_role':'your_uptake',k)}});
load();
</script></body></html>"""


def read(paths: Workspace) -> dict[str, list[dict[str, str]]]:
    out = {}
    for tab, (fname, _) in FILES.items():
        f = paths.validation / fname
        if f.is_file():
            out[tab] = pd.read_csv(f, dtype=str).fillna("").to_dict("records")
    return out


def write_answer(paths: Workspace, tab: str, prompt_id: str, field: str, value: str) -> bool:
    fname, fields = FILES[tab]
    if field not in fields:
        return False
    f = paths.validation / fname
    with LOCK:
        d = pd.read_csv(f, dtype=str).fillna("")
        m = d["prompt_id"] == prompt_id
        if not m.any():
            return False
        d.loc[m, field] = value
        tmp = f.with_suffix(".tmp")
        d.to_csv(tmp, index=False)
        tmp.replace(f)
    return True


def serve(paths: Workspace, port: int = PORT) -> None:
    # Only this machine's own page may read prompts or write answers: the Host header must be this server
    # (stops DNS rebinding) and data requests must carry a per-run token in a custom header (stops cross-site
    # requests, which cannot set custom headers without a CORS preflight this server never answers).
    token = secrets.token_urlsafe(24)
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    page = (PAGE.replace("__ROLES__", json.dumps(ROLES)).replace("__UPTAKE__", json.dumps(UPTAKE))
            .replace("__TOKEN__", json.dumps(token)).encode())

    class H(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _allowed(self, data: bool) -> bool:
            if self.headers.get("Host", "") not in hosts:
                return False
            return not data or hmac.compare_digest(self.headers.get("X-BlindSpotter-Token", ""), token)

        def do_GET(self) -> None:  # noqa: N802
            if not self._allowed(self.path != "/"):
                return self._send(403, b"", "text/plain")
            if self.path == "/":
                self._send(200, page, "text/html; charset=utf-8")
            elif self.path == "/items":
                self._send(200, json.dumps(read(paths)).encode(), "application/json")
            else:
                self._send(404, b"", "text/plain")

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/answer":
                return self._send(404, b"", "text/plain")
            if not self._allowed(True) or not self.headers.get("Content-Type", "").startswith("application/json"):
                return self._send(403, b"", "text/plain")
            try:
                a = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                ok = a.get("file") in FILES and write_answer(paths, a["file"], str(a["prompt_id"]), str(a["field"]), str(a["value"]))
            except (ValueError, KeyError):
                ok = False
            self._send(200 if ok else 400, b"{}", "application/json")

        def log_message(self, *args) -> None:
            pass

    print(f"coding page: http://127.0.0.1:{port}  (Ctrl+C to stop; answers are saved on every click)")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()

