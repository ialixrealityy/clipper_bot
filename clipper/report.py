"""Etapa 6: report.html con los candidatos, la curva de puntuación y votación bueno/malo."""

from __future__ import annotations

import html
import json
from pathlib import Path

from .refine import effective_windows
from .transcribe import window_key
from .util import hms, log, read_json
from .vertical import vertical_name

CSS = """
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:#0f1115;color:#e6e8ee;font:15px/1.45 system-ui,sans-serif}
header{padding:20px 24px 8px}
h1{margin:0 0 4px;font-size:20px}
.sub{margin:0;color:#8b93a7}
.tools{margin-top:12px;display:flex;gap:12px;align-items:center}
button{background:#2b6cff;color:#fff;border:0;border-radius:6px;padding:8px 14px;font:inherit;cursor:pointer}
#count{color:#8b93a7}
.chart{padding:8px 24px}
svg{width:100%;height:120px;background:#151922;border-radius:8px}
.curve{fill:none;stroke:#6aa9ff;stroke-width:1}
.mark{stroke:#ff6b6b;stroke-width:1;opacity:.8}
.lbl{fill:#ffb3b3;font-size:9px}
main{padding:8px 24px 40px;display:grid;gap:14px;grid-template-columns:repeat(auto-fill,minmax(420px,1fr))}
.card{background:#171b24;border-radius:10px;overflow:hidden;display:flex;flex-direction:column}
video{width:100%;background:#000;display:block;max-height:560px;object-fit:contain}
.alt{margin:6px 14px 0;font-size:12px}
.novid{height:90px;display:flex;align-items:center;justify-content:center;color:#8b93a7;background:#0b0d12}
.info{padding:12px 14px}
h2{margin:0 0 6px;font-size:16px}
.time{color:#8b93a7;font-weight:400;font-size:13px;margin-left:6px}
.reason{margin:4px 0;color:#c9d1e4}
.tx{margin:8px 0;color:#aab2c5;font-size:13px;max-height:90px;overflow:auto}
a{color:#7fb0ff}
.vote{display:flex;gap:14px;margin-top:8px}
.vote label{cursor:pointer}
"""

JS = """
(function(){
  var KEY = 'clipper:' + DATA.video_id;
  var saved = {};
  try { saved = JSON.parse(localStorage.getItem(KEY) || '{}'); } catch (e) {}
  function updateCount(){
    document.getElementById('count').textContent =
      Object.keys(saved).length + ' / ' + DATA.candidates.length + ' valorados';
  }
  function persist(){
    try { localStorage.setItem(KEY, JSON.stringify(saved)); } catch (e) {}
    updateCount();
  }
  document.querySelectorAll('.card').forEach(function(card){
    var id = card.getAttribute('data-id');
    card.querySelectorAll('input[type=radio]').forEach(function(r){
      if (saved[id] === r.value) r.checked = true;
      r.addEventListener('change', function(){ saved[id] = r.value; persist(); });
    });
  });
  document.getElementById('export').addEventListener('click', function(){
    var out = {video_id: DATA.video_id, title: DATA.title, labels: []};
    DATA.candidates.forEach(function(c){
      if (saved[c.id]) out.labels.push({id: c.id, label: saved[c.id], start: c.start,
        end: c.end, score: c.score, signals: c.signals});
    });
    var blob = new Blob([JSON.stringify(out, null, 1)], {type: 'application/json'});
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'feedback.json';
    document.body.appendChild(a); a.click(); a.remove();
  });
  updateCount();
})();
"""


def timestamp_link(meta: dict, t: float):
    url = meta.get("url")
    plat = (meta.get("platform") or "").lower()
    if not url:
        return None
    t = int(t)
    if "youtube" in plat:
        return f"{url}{'&' if '?' in url else '?'}t={t}s"
    if "twitch" in plat:
        return f"{url.split('?')[0]}?t={t // 3600}h{t % 3600 // 60}m{t % 60}s"
    return None


def _chart(cands: list, curve: list, curve_hop: float, duration: float) -> str:
    if not curve or duration <= 0:
        return ""
    W, H = 1000, 120
    vmax = max(max(curve), 1e-6)
    step = W / max(1, len(curve) - 1)
    pts = " ".join(f"{i * step:.1f},{H - 12 - (v / vmax) * (H - 30):.1f}" for i, v in enumerate(curve))
    marks = []
    for c in cands:
        x = c["peak"] / duration * W
        marks.append(f'<line class="mark" x1="{x:.1f}" x2="{x:.1f}" y1="14" y2="{H - 12}"/>'
                     f'<text class="lbl" x="{x + 2:.1f}" y="11">#{c["id"]}</text>')
    return (f'<svg viewBox="0 0 {W} {H}" preserveAspectRatio="none">'
            f'<polyline class="curve" points="{pts}"/>{"".join(marks)}</svg>')


def outputs(ctx):
    return [ctx.dir / "report.html"]


def run(ctx) -> None:
    cpath = ctx.dir / "candidates.json"
    if not cpath.exists():
        raise SystemExit("report: falta candidates.json")
    meta = ctx.meta
    cdata = read_json(cpath)
    cands = effective_windows(ctx)  # ventanas ajustadas a frases si existen
    tx = read_json(ctx.dir / "transcripts.json")["items"] if (ctx.dir / "transcripts.json").exists() else {}
    clips = read_json(ctx.dir / "clips.json")["files"] if (ctx.dir / "clips.json").exists() else {}

    cards = []
    for c in cands:
        e = html.escape
        fname = clips.get(str(c["id"]))
        vname = vertical_name(Path(fname)) if fname else None
        if vname and (ctx.dir / "vertical" / vname).exists():
            media = (f'<video controls preload="none" src="vertical/{e(vname)}"></video>'
                     f'<p class="alt"><a href="clips/{e(fname)}" target="_blank">ver original horizontal</a></p>')
        elif fname and (ctx.dir / "clips" / fname).exists():
            media = f'<video controls preload="none" src="clips/{e(fname)}"></video>'
        else:
            media = '<div class="novid">clip sin cortar (etapa cut)</div>'
        link = timestamp_link(meta, c["start"])
        link_html = f'<p><a href="{e(link)}" target="_blank" rel="noopener">Abrir en la plataforma</a></p>' if link else ""
        t = tx.get(window_key({"start": c["orig_start"], "end": c["orig_end"]}))
        tx_html = f'<p class="tx">{e(t["text"])}</p>' if t and t.get("text") else ""
        cid = c["id"]
        cards.append(f"""
<article class="card" data-id="{cid}">
  {media}
  <div class="info">
    <h2>#{cid} · {e(c.get('title') or '') if c.get('manual') else 'puntuación ' + str(c['score'])}
      <span class="time">{hms(c['start'])} – {hms(c['end'])} {'' if c.get('manual') else '(pico ' + hms(c['peak']) + ')'}</span></h2>
    <p class="reason">Por qué: {e(c['reason'])}</p>
    {link_html}{tx_html}
    <div class="vote">
      <label><input type="radio" name="v{cid}" value="good"> 👍 Bueno</label>
      <label><input type="radio" name="v{cid}" value="meh"> 😐 Regular</label>
      <label><input type="radio" name="v{cid}" value="bad"> 👎 Malo</label>
    </div>
  </div>
</article>""")

    data = {
        "video_id": meta["id"],
        "title": meta.get("title"),
        "candidates": [{k: c[k] for k in ("id", "start", "end", "score", "signals")} for c in cands],
    }
    data_js = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    dur = meta.get("duration") or cdata["duration"]
    title = html.escape(str(meta.get("title") or meta["id"]))
    doc = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Clipper · {title}</title><style>{CSS}</style></head>
<body>
<header>
  <h1>{title}</h1>
  <p class="sub">{html.escape(str(meta.get('platform')))} · duración {hms(dur)} · {len(cands)} candidatos</p>
  <div class="tools"><button id="export">Exportar feedback.json</button><span id="count"></span></div>
</header>
<section class="chart">{_chart(cands, cdata['curve'], cdata['curve_hop'], cdata['duration'])}</section>
<main>{''.join(cards)}</main>
<script>var DATA = {data_js};{JS}</script>
</body></html>"""
    (ctx.dir / "report.html").write_text(doc, encoding="utf-8")
    log(f"report: {ctx.dir / 'report.html'}")
