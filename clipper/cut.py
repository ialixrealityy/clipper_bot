"""Etapa 5: corta los K mejores candidatos (horizontal, sin reformatear aún)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from .download import ytdlp
from .refine import effective_windows
from .util import hms, log, read_json, run_cmd, write_json


def _clip_stem(c: dict) -> str:
    # El sufijo depende de la ventana exacta: si cambia, el clip se vuelve a cortar
    # (antes dos ventanas distintas con el mismo segundo de inicio compartían nombre).
    tag = hashlib.sha1(f"{c['start']:.2f}-{c['end']:.2f}".encode()).hexdigest()[:4]
    return f"clip_{c['id']:02d}_{hms(c['start']).replace(':', '-')}_{tag}"


def _cut_local(src: str, c: dict, out: Path, ccfg: dict) -> None:
    run_cmd(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
             "-ss", f"{c['start']:.3f}", "-i", src, "-t", f"{c['end'] - c['start']:.3f}",
             "-c:v", "libx264", "-preset", ccfg["preset"], "-crf", str(ccfg["crf"]),
             "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out])


def _cut_url(ctx, c: dict, stem: str, clips_dir: Path) -> Path:
    h = int(ctx.cfg["cut"]["height"])
    fmt = (f"bv*[height<={h}][vcodec^=avc1]+ba[ext=m4a]"
           f"/bv*[height<={h}]+ba/b[height<={h}]/b")
    section = f"*{hms(c['start'], ms=True)}-{hms(c['end'], ms=True)}"
    # Solo se descarga ese fragmento del VOD, no el vídeo entero.
    ytdlp(ctx.cfg, ["-f", fmt, "--download-sections", section, "--force-keyframes-at-cuts",
                    "--merge-output-format", "mp4",
                    "-o", str(clips_dir / f"{stem}.%(ext)s"), ctx.meta["url"]])
    found = [p for p in clips_dir.glob(f"{stem}.*") if p.suffix not in (".part", ".ytdl")]
    if not found:
        raise SystemExit(f"cut: yt-dlp no generó el clip {stem}")
    return found[0]


def _ensure_source(ctx) -> Path:
    """Descarga el vídeo completo (una sola vez) para cortar en local si la descarga por fragmentos falla."""
    for p in ctx.dir.glob("source.*"):
        if p.suffix not in (".part", ".ytdl") and p.stat().st_size > 0:
            return p
    h = int(ctx.cfg["cut"]["height"])
    log("cut: la descarga por fragmentos falló (YouTube a veces responde 403). "
        "Se baja el vídeo completo una sola vez; en VODs largos ocupa bastante espacio.")
    ytdlp(ctx.cfg, ["-f", f"bv*[height<={h}][vcodec^=avc1]+ba[ext=m4a]/bv*[height<={h}]+ba/b[height<={h}]/b",
                    "--merge-output-format", "mp4", "-o", str(ctx.dir / "source.%(ext)s"), ctx.meta["url"]])
    found = [p for p in ctx.dir.glob("source.*") if p.suffix not in (".part", ".ytdl")]
    if not found:
        raise SystemExit("cut: no se pudo descargar el vídeo completo.")
    return found[0]


def outputs(ctx):
    clips = ctx.dir / "clips"
    files = list(clips.glob("*")) if clips.exists() else []
    return [ctx.dir / "clips.json", *files]


def run(ctx) -> None:
    cpath = ctx.dir / "candidates.json"
    if not cpath.exists():
        raise SystemExit("cut: falta candidates.json")
    ccfg = ctx.cfg["cut"]
    sel = effective_windows(ctx)[: ccfg["top_k"]]  # ventanas refinadas si existen
    if not sel:
        log("cut: no hay candidatos que cortar")
        write_json(ctx.dir / "clips.json", {"key": [], "files": {}})
        return

    key = [[c["id"], c["start"], c["end"]] for c in sel]
    out_json = ctx.dir / "clips.json"
    clips_dir = ctx.dir / "clips"
    clips_dir.mkdir(exist_ok=True)

    if out_json.exists():
        prev = read_json(out_json)
        if prev.get("key") == key and all((clips_dir / f).exists() for f in prev["files"].values()):
            log("cut: ya hecho, se salta")
            return

    files: dict[str, str] = {}
    use_source = False  # pasa a True si la descarga por fragmentos falla: el resto se corta en local
    for n, c in enumerate(sel, 1):
        stem = _clip_stem(c)
        existing = [p for p in clips_dir.glob(f"{stem}.*")
                    if p.suffix not in (".part", ".ytdl") and p.stat().st_size > 0]
        if existing:
            path = existing[0]
        elif ctx.meta["kind"] == "file":
            path = clips_dir / f"{stem}.mp4"
            _cut_local(ctx.meta["path"], c, path, ccfg)
        else:
            path = None
            if not use_source:
                try:
                    path = _cut_url(ctx, c, stem, clips_dir)
                except SystemExit:
                    use_source = True
            if path is None:
                path = clips_dir / f"{stem}.mp4"
                _cut_local(str(_ensure_source(ctx)), c, path, ccfg)
        files[str(c["id"])] = path.name
        log(f"cut: {n}/{len(sel)} -> {path.name}")
    write_json(out_json, {"key": key, "files": files})

    keep = set(files.values())  # borra clips de ventanas anteriores que ya no se usan
    for p in clips_dir.glob("clip_*"):
        if p.name not in keep:
            p.unlink(missing_ok=True)
