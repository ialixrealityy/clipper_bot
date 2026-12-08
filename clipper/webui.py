"""Interfaz web local (solo librería estándar): pega una URL, mira el avance y revisa los clips."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import yaml

from . import __version__
from .config import load_config
from .manual import parse_clips
from .refine import effective_windows, load_transcripts
from .transcribe import window_key
from .util import hms, read_json, write_json

ROOT = Path.cwd()
STAGES = {
    "download": "Descarga", "signals": "Señales", "candidates": "Candidatos",
    "transcribe": "Transcripción", "refine": "Ajuste a frases", "cut": "Corte",
    "vertical": "Vertical + subtítulos", "report": "Informe", "fulltext": "Transcripción completa",
}
ORDER = [k for k in STAGES if k != "fulltext"]
SENSITIVITY = {"normal": 1.5, "high": 1.0, "max": 0.7}
WEIGHT_KEYS = ["audio_energy", "audio_burst", "chat_rate", "heatmap"]
MAX_WEIGHT = 5.0


def clean_weights(raw, base: dict) -> dict:
    """Pesos válidos (0..MAX_WEIGHT) para las señales conocidas; lo que falte o no valga, de base."""
    out = {k: float(base.get(k, 0.0)) for k in WEIGHT_KEYS}
    if isinstance(raw, dict):
        for k in WEIGHT_KEYS:
            try:
                out[k] = round(min(MAX_WEIGHT, max(0.0, float(raw[k]))), 2)
            except (KeyError, TypeError, ValueError):
                pass
    return out


def default_weights() -> dict:
    return clean_weights(None, load_config(None)["candidates"]["weights"])


def load_settings(workdir: Path) -> dict:
    p = workdir / "_ui_settings.json"
    saved = {}
    if p.exists():
        try:
            saved = read_json(p)
        except Exception:
            saved = {}
    defaults = default_weights()
    return {"weights": clean_weights(saved.get("weights"), defaults), "defaults": defaults}


def save_settings(workdir: Path, weights: dict) -> dict:
    w = clean_weights(weights, default_weights())
    workdir.mkdir(parents=True, exist_ok=True)
    write_json(workdir / "_ui_settings.json", {"weights": w})
    return w


class Job:
    """Un único trabajo a la vez; el proceso hijo es la CLI normal."""

    def __init__(self, workdir: Path):
        self.workdir = workdir
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.reset()

    def reset(self):
        self.state = "idle"  # idle | running | done | error | cancelled
        self.url = ""
        self.stages: list[str] = []
        self.stage: str | None = None
        self.done: list[str] = []
        self.sub = 0.0
        self.message = ""
        self.vid: str | None = None
        self.title = ""
        self.log: deque[str] = deque(maxlen=300)
        self.t0 = 0.0
        self.t1 = 0.0

    def start(self, opts: dict) -> str | None:
        with self.lock:
            if self.state == "running":
                return "Ya hay un trabajo en marcha."
            mode = opts.get("mode") if opts.get("mode") in ("clips", "transcript", "manual") else "clips"
            manual_text = None
            if mode == "manual":
                src = video_source(self.workdir, str(opts.get("vid") or ""))
                if not src:
                    return "No encuentro ese vídeo en el histórico."
                manual_text = str(opts.get("clips") or "")
                try:
                    n_manual = len(parse_clips(manual_text))
                except ValueError as e:
                    return str(e)
                opts["url"] = src
            url = (opts.get("url") or "").strip().strip('"')
            if not url:
                return "Pega una URL o la ruta de un vídeo."
            self.reset()
            self.url = url
            skip = []
            if not opts.get("transcribe"):
                skip += ["transcribe", "refine"]
            if not opts.get("vertical"):
                skip.append("vertical")
            if mode == "transcript":
                self.stages = ["download", "fulltext"]
            else:
                self.stages = [s for s in ORDER if s not in skip]

            cfg = load_config(None)
            cfg["candidates"]["min_score"] = SENSITIVITY.get(opts.get("sensitivity"), 1.5)
            if "weights" in opts:
                w = clean_weights(opts["weights"], default_weights())
            else:
                w = load_settings(self.workdir)["weights"]
            if not any(v > 0 for v in w.values()):
                return "Pon al menos un peso por encima de 0."
            save_settings(self.workdir, w)
            cfg["candidates"]["weights"] = w
            cfg["vertical"]["layout"] = opts.get("layout") if opts.get("layout") in ("blur", "crop") else "blur"
            cfg["vertical"]["subtitles"]["enabled"] = bool(opts.get("subtitles", True))
            if opts.get("lang"):
                cfg["transcribe"]["language"] = opts["lang"]
            self.workdir.mkdir(parents=True, exist_ok=True)
            top_k = max(1, min(30, int(opts.get("top_k") or 5)))
            if manual_text is not None:
                mpath = self.workdir / str(opts["vid"]) / "manual_input.txt"
                mpath.write_text(manual_text, encoding="utf-8")
                cfg["candidates"]["manual_file"] = str(mpath)
                top_k = min(50, n_manual)
            cfg["cut"]["top_k"] = top_k
            cpath = self.workdir / "_ui_config.yaml"
            cpath.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")

            cmd = [sys.executable, "-u", "-m", "clipper", "process", url, "--workdir", str(self.workdir),
                   "--config", str(cpath), "--top-k", str(top_k)]
            if mode == "transcript":
                cmd += ["--stages", "download,fulltext"]
            else:
                cmd += ["--force", "candidates"]
                if skip:
                    cmd += ["--skip", ",".join(skip)]
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
            self.proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT)
            self.state, self.t0 = "running", time.time()
            threading.Thread(target=self._pump, args=(self.proc,), daemon=True).start()
        return None

    def _pump(self, proc):
        buf = b""
        while True:
            chunk = proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(1)
            if not chunk:
                break
            buf += chunk
            parts = re.split(rb"[\r\n]+", buf)
            buf = parts.pop()
            for p in parts:
                self._line(p.decode("utf-8", "replace").strip())
        if buf.strip():
            self._line(buf.decode("utf-8", "replace").strip())
        rc = proc.wait()
        with self.lock:
            if self.state == "cancelled":
                pass
            elif rc == 0:
                self.state = "done"
                self.done = list(self.stages)
                self.stage, self.sub = None, 0.0
            else:
                self.state = "error"
            self.t1 = time.time()

    def _line(self, s: str):
        if not s:
            return
        with self.lock:
            m = re.match(r"\[clipper\] == (\w+) ==", s)
            if m:
                if self.stage and self.stage not in self.done:
                    self.done.append(self.stage)
                self.stage, self.sub = m.group(1), 0.0
                self.message = STAGES.get(self.stage, self.stage) + "…"
            elif s.startswith("[clipper]"):
                txt = s[len("[clipper]"):].strip()
                m = re.match(r"vídeo: (.*) \((.*)\) -> (.*)$", txt)
                if m:
                    self.title = m.group(1)
                    self.vid = Path(m.group(3)).name
                m = re.match(r"(\w+): (\d+)/(\d+)\b", txt)
                if m and int(m.group(3)):
                    self.sub = min(1.0, int(m.group(2)) / int(m.group(3)))
                self.message = txt
            else:
                m = re.search(r"\[download\]\s+(\d{1,3}(?:\.\d+)?)%", s)
                if m and self.stage == "download":
                    self.sub = float(m.group(1)) / 100
                    self.message = "Descargando… " + m.group(1) + "%"
            self.log.append(s[:300])

    def cancel(self):
        with self.lock:
            p = self.proc
            if self.state != "running" or not p:
                return
            self.state = "cancelled"
            self.t1 = time.time()
        if os.name == "nt":  # mata también a ffmpeg/yt-dlp
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
        else:
            p.terminate()

    def snapshot(self) -> dict:
        with self.lock:
            n = max(1, len(self.stages))
            frac = (len([s for s in self.done if s in self.stages]) + self.sub) / n
            if self.state == "done":
                frac = 1.0
            end = self.t1 if self.state != "running" else time.time()
            return {
                "state": self.state, "url": self.url, "title": self.title, "vid": self.vid,
                "stages": [{"id": s, "label": STAGES[s]} for s in self.stages],
                "stage": self.stage, "done": self.done, "frac": round(frac, 3),
                "message": self.message, "elapsed": int(end - self.t0) if self.t0 else 0,
                "log": list(self.log)[-60:],
            }


class _Ctx:
    def __init__(self, d: Path):
        self.dir = d


def video_source(workdir: Path, vid: str) -> str | None:
    """URL o ruta original de un vídeo del histórico."""
    d = (workdir / vid).resolve()
    if not vid or workdir.resolve() not in d.parents or not (d / "meta.json").exists():
        return None
    meta = read_json(d / "meta.json")
    return meta.get("url") or meta.get("path")


def list_videos(workdir: Path) -> list[dict]:
    out = []
    for m in workdir.glob("*/meta.json"):
        try:
            meta = read_json(m)
        except Exception:
            continue
        d = m.parent
        n = len(list((d / "vertical").glob("*_v.mp4"))) if (d / "vertical").exists() else 0
        c = len(list((d / "clips").glob("*.mp4"))) if (d / "clips").exists() else 0
        out.append({"id": d.name, "title": meta.get("title", d.name), "platform": meta.get("platform", ""),
                    "clips": c, "vertical": n, "mtime": m.stat().st_mtime})
    return sorted(out, key=lambda x: -x["mtime"])


def results(workdir: Path, vid: str) -> dict | None:
    d = (workdir / vid).resolve()
    if workdir.resolve() not in d.parents or not (d / "meta.json").exists():
        return None
    meta = read_json(d / "meta.json")
    res = {"id": vid, "title": meta.get("title", vid), "platform": meta.get("platform", ""),
           "src": meta.get("url") or meta.get("path"),
           "clips": [], "candidates": 0, "report": (d / "report.html").exists(), "heatmap": None,
           "searched": (d / "candidates.json").exists(), "manual": False,
           "transcript": None, "transcript_llm": None, "transcript_partial": None, "manual_text": ""}
    base = f"/files/{quote(vid)}/"
    if (d / "transcript.txt").exists():
        res["transcript"] = base + "transcript.txt"
        res["transcript_llm"] = base + "transcript_llm.txt"
    elif (d / "transcript_full.json").exists():  # a medias (se canceló): se puede continuar
        tf = read_json(d / "transcript_full.json")
        res["transcript_partial"] = f"{hms(tf.get('done_until', 0))} de {hms(tf.get('duration', 0))}"
    if (d / "manual_input.txt").exists():
        res["manual_text"] = (d / "manual_input.txt").read_text(encoding="utf-8")
    if not res["searched"]:
        return res
    cj = read_json(d / "candidates.json")
    res["heatmap"] = cj.get("heatmap")
    res["manual"] = bool(cj.get("manual"))
    files = read_json(d / "clips.json")["files"] if (d / "clips.json").exists() else {}
    tx = load_transcripts(_Ctx(d))
    wins = effective_windows(_Ctx(d))
    res["candidates"] = len(wins)
    for w in wins:
        name = files.get(str(w["id"]))
        if not name:
            continue
        src = Path(name)
        v = d / "vertical" / f"{src.stem}_v.mp4"
        item = tx.get(window_key({"start": w["orig_start"], "end": w["orig_end"]}))
        base = f"/files/{quote(vid)}/"
        res["clips"].append({
            "id": w["id"], "start": hms(w["start"]), "end": hms(w["end"]),
            "dur": round(w["end"] - w["start"], 1), "score": w.get("score"), "reason": w.get("reason", ""),
            "title": w.get("title", ""),
            "text": (item or {}).get("text", ""), "refined": w.get("refined", False),
            "vertical": base + quote(f"vertical/{v.name}") if v.exists() else None,
            "clip": base + quote(f"clips/{name}") if (d / "clips" / name).exists() else None,
        })
    return res


PAGE = (Path(__file__).parent / "webui.html")


class Handler(BaseHTTPRequestHandler):
    server_version = "ClipperUI"
    job: Job
    workdir: Path

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            b = PAGE.read_bytes().replace(b"__VERSION__", __version__.encode())
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif u.path == "/api/job":
            self._json(self.job.snapshot())
        elif u.path == "/api/settings":
            self._json(load_settings(self.workdir))
        elif u.path == "/api/videos":
            self._json(list_videos(self.workdir))
        elif u.path == "/api/results":
            r = results(self.workdir, parse_qs(u.query).get("id", [""])[0])
            self._json(r or {"error": "no encontrado"}, 200 if r else 404)
        elif u.path.startswith("/files/"):
            self._file(unquote(u.path[len("/files/"):]))
        else:
            self.send_error(404)

    def do_POST(self):
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            body = {}
        if u.path == "/api/start":
            err = self.job.start(body)
            self._json({"error": err} if err else {"ok": True}, 409 if err else 200)
        elif u.path == "/api/settings":
            self._json({"weights": save_settings(self.workdir, body.get("weights"))})
        elif u.path == "/api/cancel":
            self.job.cancel()
            self._json({"ok": True})
        else:
            self.send_error(404)

    def _file(self, rel: str):
        p = (self.workdir / rel).resolve()
        if self.workdir.resolve() not in p.parents or not p.is_file():
            return self.send_error(404)
        size = p.stat().st_size
        start, end, code = 0, size - 1, 200
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
            end = min(end, size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            code = 206
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if ctype.startswith("text/"):
            ctype += "; charset=utf-8"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if self.path.endswith("?dl=1") or "dl=1" in self.path:
            self.send_header("Content-Disposition", f'attachment; filename="{p.name}"')
        self.end_headers()
        try:
            with open(p, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    b = f.read(min(1 << 20, left))
                    if not b:
                        break
                    self.wfile.write(b)
                    left -= len(b)
        except (BrokenPipeError, ConnectionResetError):
            pass


def serve(port: int = 8765, workdir: str = "workdir", open_browser: bool = True) -> None:
    wd = Path(workdir).resolve()
    wd.mkdir(parents=True, exist_ok=True)
    Handler.job, Handler.workdir = Job(wd), wd
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"[clipper] Interfaz en {url}  (Ctrl+C para cerrar)", flush=True)
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        Handler.job.cancel()
        srv.server_close()
