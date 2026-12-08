"""Etapa 1: identificar el vídeo, sacar el audio (WAV mono 16 kHz), el chat y el heatmap si hay."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from .util import log, read_json, run_cmd, safe_name, write_json


def is_url(s: str) -> bool:
    return s.startswith(("http://", "https://"))


# ---------------------------------------------------------------- yt-dlp ----

def ytdlp_common(cfg: dict) -> list[str]:
    d = cfg["download"]
    args = ["--no-playlist", "-N", str(d["concurrent_fragments"])]
    if d.get("cookies_from_browser"):
        args += ["--cookies-from-browser", str(d["cookies_from_browser"])]
    if d.get("cookies_file"):
        args += ["--cookies", str(d["cookies_file"])]
    args += [str(a) for a in d.get("extra_args") or []]
    return args


def ytdlp(cfg: dict, args: list[str], capture: bool = False) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "yt_dlp", *ytdlp_common(cfg), *args]
    try:
        return subprocess.run(cmd, check=True, text=True, capture_output=capture)
    except subprocess.CalledProcessError as e:
        err = (e.stderr or "") if capture else ""
        if "No module named" in err and "yt_dlp" in err:
            raise SystemExit("Falta yt-dlp. Instala con: pip install -U yt-dlp")
        raise SystemExit(
            f"yt-dlp falló (código {e.returncode}). {err[-800:]}\n"
            "Mira 'Problemas frecuentes' en el README (Kick / YouTube)."
        )


def ffprobe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    return float(out)


# -------------------------------------------------------------- identidad ----

def identify(inp: str, cfg: dict, workdir: Path):
    """Devuelve (carpeta_de_trabajo, meta). Para URLs llama a yt-dlp -J solo la 1ª vez."""
    index_path = workdir / "_index.json"
    index = read_json(index_path) if index_path.exists() else {}
    key = index.get(inp)
    if key and (workdir / key / "meta.json").exists():
        d = workdir / key
        return d, read_json(d / "meta.json")

    if is_url(inp):
        log("download: leyendo metadatos con yt-dlp")
        res = ytdlp(cfg, ["-J", "--no-warnings", inp], capture=True)
        info = json.loads(res.stdout)
        platform = info.get("extractor_key") or "web"
        key = safe_name(f"{platform}_{info.get('id')}").lower()
        meta = {
            "kind": "url",
            "id": key,
            "platform": platform,
            "title": info.get("title") or key,
            "uploader": info.get("uploader"),
            "duration": info.get("duration"),
            "url": info.get("webpage_url") or inp,
        }
    else:
        p = Path(inp).expanduser().resolve()
        if not p.exists():
            raise SystemExit(f"No existe el archivo: {p}")
        key = safe_name("file_" + p.stem)
        meta = {
            "kind": "file",
            "id": key,
            "platform": "local",
            "title": p.stem,
            "uploader": None,
            "duration": ffprobe_duration(p),
            "path": str(p),
            "url": None,
        }

    d = workdir / key
    d.mkdir(parents=True, exist_ok=True)
    write_json(d / "meta.json", meta)
    if meta["kind"] == "url":
        _write_heatmap(d, info.get("heatmap"), platform)
    index[inp] = key
    write_json(index_path, index)
    return d, meta


# ------------------------------------------------------------------ audio ----

def _to_wav(src: Path, dst: Path) -> None:
    tmp = dst.with_name(dst.name + ".part")
    run_cmd(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", src,
             "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav", tmp])
    tmp.replace(dst)


def _fetch_audio(ctx) -> None:
    meta, d = ctx.meta, ctx.dir
    target = d / "audio.wav"
    if meta["kind"] == "file":
        log("download: extrayendo audio del archivo local")
        _to_wav(Path(meta["path"]), target)
        return

    log("download: bajando solo el audio (puede tardar según la duración del VOD)")
    # ba = mejor audio; si la plataforma no ofrece audio suelto (p. ej. Kick), w = el stream más ligero
    ytdlp(ctx.cfg, ["-f", "ba/w", "-o", str(d / "audio_src.%(ext)s"), meta["url"]])
    raws = [p for p in d.glob("audio_src.*") if p.suffix not in (".part", ".ytdl")]
    if not raws:
        raise SystemExit("download: yt-dlp no dejó ningún archivo de audio.")
    log("download: convirtiendo a WAV 16 kHz mono")
    _to_wav(raws[0], target)
    raws[0].unlink()


# ------------------------------------------------------------------- chat ----

def _chat_downloader(url: str):
    try:
        from chat_downloader import ChatDownloader
    except ImportError:
        log("download: chat-downloader no está instalado; sin señal de chat")
        return [], "missing_dependency"
    try:
        log("download: bajando chat (en VODs largos puede tardar varios minutos)")
        times = []
        for m in ChatDownloader().get_chat(url):
            t = m.get("time_in_seconds")
            mt = m.get("message_type")
            if t is None or t < 0 or (mt not in (None, "text_message")):
                continue
            times.append(float(t))
            if len(times) % 5000 == 0:
                log(f"download: {len(times)} mensajes de chat…")
        return times, "ok"
    except Exception as e:  # el chat es opcional: nunca debe tumbar el pipeline
        log(f"download: no se pudo bajar el chat ({type(e).__name__}: {str(e)[:200]})")
        return [], "failed"


def _fetch_chat(ctx) -> None:
    meta, cfg = ctx.meta, ctx.cfg["download"]
    times: list[float] = []
    if meta["kind"] == "file":
        side = Path(meta["path"]).with_suffix(".chat.json")
        if side.exists():
            raw = read_json(side)
            times = raw["times"] if isinstance(raw, dict) else raw
            status = "sidecar"
        else:
            status = "none"
    elif not cfg["download_chat"]:
        status = "disabled"
    elif "kick" in meta["platform"].lower():
        status = "unsupported"
        log("download: Kick no tiene descarga de chat soportada; sin señal de chat")
    else:
        times, status = _chat_downloader(meta["url"])

    write_json(
        ctx.dir / "chat.json",
        {"status": status, "count": len(times), "times": [round(float(t), 2) for t in times]},
        indent=None,
    )
    log(f"download: chat -> {status} ({len(times)} mensajes)")



# ---------------------------------------------------------------- heatmap ----
# "Lo más repetido" de YouTube: ~100 tramos con un valor 0-1 de re-visionado.
# Solo existe en vídeos de YouTube con suficientes vistas (y no en todos).

def _write_heatmap(d: Path, points, platform: str) -> None:
    pts = []
    for p in points or []:
        try:
            pts.append({"start": round(float(p["start_time"]), 2), "end": round(float(p["end_time"]), 2),
                        "value": round(float(p["value"]), 4)})
        except (KeyError, TypeError, ValueError):
            continue
    if pts:
        status = "ok"
    elif "youtube" in (platform or "").lower():
        status = "none"          # YouTube, pero el vídeo no tiene gráfico (pocas vistas)
    else:
        status = "unsupported"   # Twitch, Kick, archivos locales…
    write_json(d / "heatmap.json", {"status": status, "points": pts})
    log(f"download: heatmap -> {status}" + (f" ({len(pts)} tramos)" if pts else ""))


def _fetch_heatmap(ctx) -> None:
    meta = ctx.meta
    if meta["kind"] != "url" or "youtube" not in meta["platform"].lower():
        _write_heatmap(ctx.dir, None, meta["platform"])
        return
    log("download: leyendo heatmap de YouTube")
    try:
        info = json.loads(ytdlp(ctx.cfg, ["-J", "--no-warnings", meta["url"]], capture=True).stdout)
    except (SystemExit, ValueError) as e:  # el heatmap es opcional: nunca tumba el pipeline
        log(f"download: no se pudo leer el heatmap ({str(e)[:200]})")
        write_json(ctx.dir / "heatmap.json", {"status": "failed", "points": []})
        return
    _write_heatmap(ctx.dir, info.get("heatmap"), meta["platform"])

# ------------------------------------------------------------------- etapa ----

def outputs(ctx):
    return [ctx.dir / "audio.wav", ctx.dir / "chat.json", ctx.dir / "heatmap.json"]


def run(ctx) -> None:
    if (ctx.dir / "audio.wav").exists():
        log("download: audio ya presente, se salta")
    else:
        _fetch_audio(ctx)
    if (ctx.dir / "chat.json").exists():
        log("download: chat ya presente, se salta")
    else:
        _fetch_chat(ctx)
    if not (ctx.dir / "heatmap.json").exists():
        _fetch_heatmap(ctx)
