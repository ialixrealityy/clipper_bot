"""Etapa 7: clips verticales 9:16 con subtítulos animados."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

from .refine import effective_windows, load_transcripts
from .subs import build_ass
from .transcribe import window_key
from .util import log, read_json, write_json


def vertical_name(src: Path) -> str:
    return f"{src.stem}_v.mp4"


def _even(n: float) -> int:
    n = int(round(n))
    return n if n % 2 == 0 else n + 1


def build_graph(vcfg: dict, has_subs: bool, ass_name: str) -> tuple[str, int]:
    """Devuelve (filter_complex terminado en la etiqueta [v], margen vertical de subtítulos)."""
    vw, vh = int(vcfg["width"]), int(vcfg["height"])
    layout = vcfg["layout"]
    cx = min(1.0, max(0.0, float(vcfg["crop_x"])))
    margin_v = int(vcfg["subtitles"]["margin_v"])

    fc = vcfg.get("facecam")
    if layout == "stack" and not fc:
        log("vertical: layout 'stack' sin 'facecam' en la config; se usa 'blur'")
        layout = "blur"

    if layout == "crop":
        g = (f"[0:v]crop=w='min(iw,ih*{vw}/{vh})':h=ih:x='(iw-min(iw,ih*{vw}/{vh}))*{cx}':y=0,"
             f"scale={vw}:{vh}:flags=lanczos,setsar=1[v0]")
    elif layout == "stack":
        th = _even(vh * float(vcfg["stack_top_ratio"]))
        bh = vh - th
        fx, fy, fw, fh = (float(fc[k]) for k in ("x", "y", "w", "h"))
        g = (f"[0:v]split=2[g0][f0];"
             f"[g0]crop=w='min(iw,ih*{vw}/{th})':h=ih:x='(iw-min(iw,ih*{vw}/{th}))*{cx}':y=0,"
             f"scale={vw}:{th}[top];"
             f"[f0]crop=w=iw*{fw}:h=ih*{fh}:x=iw*{fx}:y=ih*{fy},"
             f"scale={vw}:{bh}:force_original_aspect_ratio=increase,crop={vw}:{bh}[bot];"
             f"[top][bot]vstack=inputs=2,setsar=1[v0]")
        margin_v = bh + 40  # los subtítulos quedan justo encima de la facecam
    else:  # blur
        # El fondo se desenfoca a 1/4 de resolución y se reescala: mucho más rápido y se ve igual.
        qw, qh = _even(vw / 4), _even(vh / 4)
        g = (f"[0:v]split=2[bg0][fg0];"
             f"[bg0]scale={qw}:{qh}:force_original_aspect_ratio=increase,crop={qw}:{qh},"
             f"boxblur={max(1, int(vcfg['blur']) // 4)}:2,scale={vw}:{vh}:flags=bicubic,"
             f"eq=brightness=-0.08[bg];"
             f"[fg0]scale={vw}:{vh}:force_original_aspect_ratio=decrease:force_divisible_by=2[fg];"
             f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v0]")

    if has_subs:
        opt = f"ass=filename={ass_name}"
        fdir = vcfg["subtitles"].get("fontsdir")
        if fdir:
            opt += ":fontsdir=" + str(fdir).replace("\\", "/").replace(":", "\\:")
        g += f";[v0]{opt}[v]"
    else:
        g += ";[v0]null[v]"
    return g, margin_v


def render_clip(src: Path, dst: Path, vcfg: dict, words: list[dict] | None, duration: float) -> None:
    """Renderiza dst a partir de src. words: [{'w','start','end'}] relativos al clip."""
    vw, vh = int(vcfg["width"]), int(vcfg["height"])
    scfg = vcfg["subtitles"]
    use_subs = bool(scfg["enabled"] and words)
    ass_name = dst.stem + ".ass"
    graph, margin_v = build_graph(vcfg, use_subs, ass_name)
    if use_subs:
        (dst.parent / ass_name).write_text(
            build_ass(words, scfg, vw, vh, duration, margin_v), encoding="utf-8")

    tmp = dst.with_name(dst.stem + ".part.mp4")
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(src.resolve()),
           "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
           "-c:v", "libx264", "-preset", vcfg["preset"], "-crf", str(vcfg["crf"]),
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(tmp.name)]
    # cwd = carpeta de salida: así el filtro 'ass' usa un nombre de archivo simple (sin rutas de Windows)
    r = subprocess.run(cmd, cwd=dst.parent, capture_output=True, text=True)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise SystemExit(f"vertical: ffmpeg falló para {src.name}:\n{r.stderr[-1200:]}")
    tmp.replace(dst)


def clip_words(w: dict, item: dict | None) -> list[dict]:
    """Palabras del clip con tiempos relativos a su inicio."""
    if not item:
        return []
    out = []
    for seg in item.get("segments", []):
        for x in seg.get("words") or []:
            mid = (x["start"] + x["end"]) / 2
            if w["start"] <= mid <= w["end"]:
                out.append({"w": x["w"], "start": x["start"] - w["start"], "end": x["end"] - w["start"]})
    return out


def outputs(ctx):
    d = ctx.dir / "vertical"
    return [ctx.dir / "vertical.json", *(list(d.glob("*")) if d.exists() else [])]


def run(ctx) -> None:
    vcfg = ctx.cfg["vertical"]
    if not vcfg["enabled"]:
        log("vertical: desactivado")
        return
    cj = ctx.dir / "clips.json"
    if not cj.exists():
        raise SystemExit("vertical: falta clips.json (¿se ejecutó la etapa cut?)")
    files = read_json(cj)["files"]
    if not files:
        log("vertical: no hay clips")
        return

    out_dir = ctx.dir / "vertical"
    out_dir.mkdir(exist_ok=True)
    sp = ctx.dir / "vertical.json"
    state = read_json(sp) if sp.exists() else {"items": {}}
    tx = load_transcripts(ctx)

    keep, n_new = set(), 0
    wins = [w for w in effective_windows(ctx) if str(w["id"]) in files]
    for n, w in enumerate(wins, 1):
        src = ctx.dir / "clips" / files[str(w["id"])]
        dst = out_dir / vertical_name(src)
        keep.update({dst.name, dst.stem + ".ass"})
        words = clip_words(w, tx.get(window_key({"start": w["orig_start"], "end": w["orig_end"]})))
        if vcfg["subtitles"]["enabled"] and not words:
            log(f"vertical: #{w['id']} sin transcripción; se renderiza sin subtítulos")
        sig = hashlib.sha1(json.dumps([w["start"], w["end"], words, vcfg, src.stat().st_size],
                                      sort_keys=True).encode()).hexdigest()
        if dst.exists() and state["items"].get(str(w["id"])) == sig:
            log(f"vertical: {n}/{len(wins)} #{w['id']} ya hecho, se salta")
            continue
        render_clip(src, dst, vcfg, words, w["end"] - w["start"])
        state["items"][str(w["id"])] = sig
        write_json(sp, state)
        n_new += 1
        log(f"vertical: {n}/{len(wins)} -> {dst.name}")

    for p in out_dir.glob("*"):  # limpia salidas de ventanas anteriores
        if p.name not in keep and not p.name.endswith(".part.mp4"):
            p.unlink(missing_ok=True)
    write_json(sp, state)
