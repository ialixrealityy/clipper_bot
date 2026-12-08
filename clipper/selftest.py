"""Autotest con datos sintéticos: comprueba la instalación sin descargar nada."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

import copy

from .config import load_config
from .pipeline import run_pipeline
from .refine import effective_windows
from .signals import compute
from .candidates import add_heatmap, find_candidates
from .transcribe import window_key
from .util import log, read_json, require_binary, write_json
from .vertical import render_clip

SR = 16000
DUR = 600
AUDIO_BURSTS = [100, 250, 400, 520]   # segundos: audio fuerte
CHAT_ONLY = [330]                     # pico de chat sin audio especial
BOTH = [100, 400]                     # además tienen pico de chat
EXPECTED = sorted(AUDIO_BURSTS + CHAT_ONLY)
HEAT_PEAK = 470                       # zona muy re-vista en el heatmap, sin audio ni chat especial


def _make_audio(path: Path, rng) -> None:
    n = SR * DUR
    t = np.arange(n) / SR
    x = rng.normal(0, 0.02, n) * (1 + 0.5 * np.sin(2 * np.pi * t / 37))
    for b in AUDIO_BURSTS:
        i0, i1 = int(b * SR), int((b + 4) * SR)
        x[i0:i1] += rng.normal(0, 0.25, i1 - i0)
    x = np.clip(x, -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((x * 32767).astype("<i2").tobytes())


def _make_chat(rng, delay: float) -> list[float]:
    base = rng.uniform(0, DUR, int(DUR * 0.4))
    spikes = [rng.uniform(ev + delay, ev + delay + 5, 150) for ev in BOTH + CHAT_ONLY]
    return np.sort(np.concatenate([base, *spikes])).tolist()


def _probe(path: Path, entries: str) -> list[str]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", entries, "-of", "default=nw=1:nk=1", str(path)],
        check=True, capture_output=True, text=True).stdout.split()
    return out


def _fake_transcripts(ctx, margin: float) -> None:
    """Transcripción sintética: frases de 4 s con 0,5 s de pausa, 5 palabras cada una."""
    items = {}
    for c in read_json(ctx.dir / "candidates.json")["candidates"]:
        audio_end = c["end"] + margin
        lead = float(c.get("lead", 0))
        segs, t, k = [], c["start"] - lead + 0.1, 0
        while t < audio_end - 1.0:
            e = min(t + 4.0, audio_end)
            step = (e - t) / 5
            words = [{"w": f" palabra{k}_{i}", "start": round(t + i * step, 2),
                      "end": round(t + (i + 1) * step - 0.05, 2), "p": 0.9} for i in range(5)]
            segs.append({"start": round(t, 2), "end": round(e, 2), "text": f"frase {k}", "words": words})
            t, k = e + 0.5, k + 1
        items[window_key(c)] = {"id": c["id"], "model": "small", "margin": margin, "lead": lead,
                                "audio_end": round(audio_end, 2), "language": "es",
                                "text": " ".join(s["text"] for s in segs), "segments": segs}
    write_json(ctx.dir / "transcripts.json", {"items": items})


def _check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    log(f"  OK  {msg}")


def selftest() -> None:
    require_binary("ffmpeg")
    require_binary("ffprobe")
    tmp = Path(tempfile.mkdtemp(prefix="clipper_selftest_"))
    ok = False
    try:
        rng = np.random.default_rng(7)
        cfg = load_config()
        wav = tmp / "audio.wav"
        log("selftest: generando audio y chat sintéticos")
        _make_audio(wav, rng)
        chat = _make_chat(rng, cfg["signals"]["chat_delay_seconds"])

        log("selftest 1/4: señales + candidatos")
        sig = compute(wav, chat, cfg["signals"])
        res = find_candidates(sig, cfg["candidates"])
        cands = res["candidates"]
        peaks = sorted(c["peak"] for c in cands)
        for ev in EXPECTED:
            hit = any(ev - 3 <= p <= ev + 10 for p in peaks)
            _check(hit, f"detecta el evento sintético de {ev}s")
        top2 = sorted(c["peak"] for c in cands[:2])
        _check(all(any(ev - 3 <= p <= ev + 10 for ev in BOTH) for p in top2),
               "los 2 mejores son los que tienen audio + chat")
        _check(all(a["end"] <= b["start"] or b["end"] <= a["start"]
                   for i, a in enumerate(cands) for b in cands[i + 1:]),
               "las ventanas no se solapan")
        _check(all(0 <= c["start"] < c["end"] <= DUR for c in cands), "ventanas dentro del vídeo")

        log("selftest 1b: heatmap de YouTube")
        step = DUR / 100   # YouTube da ~100 tramos
        heat = {"status": "ok", "points": [
            {"start": i * step, "end": (i + 1) * step,
             "value": 1.0 if i == 0 else (0.95 if abs(i * step - HEAT_PEAK) < 1.5 * step else 0.1)}
            for i in range(100)]}
        sig_h = dict(sig)
        _check(add_heatmap(sig_h, heat, cfg["candidates"]) == "ok" and len(sig_h["heatmap"]) == sig["n"],
               "heatmap convertido a señal por segundo")
        ch = copy.deepcopy(cfg["candidates"])
        ch["weights"] = {"audio_energy": 0, "audio_burst": 0, "chat_rate": 0, "heatmap": 1}
        hc = find_candidates(sig_h, ch)["candidates"]
        _check(bool(hc) and abs(hc[0]["peak"] - HEAT_PEAK) <= 10,
               f"solo con heatmap, el mejor candidato está en {HEAT_PEAK}s")
        _check(all(c["peak"] > 20 for c in hc), "el primer tramo (siempre alto) se ignora")
        ch["weights"] = {"audio_energy": 1, "audio_burst": 1, "chat_rate": 1, "heatmap": 0}
        _check(not any(abs(c["peak"] - HEAT_PEAK) <= 10 for c in find_candidates(sig_h, ch)["candidates"]),
               "con peso 0 el heatmap no influye")
        _check(add_heatmap(dict(sig), {"status": "none", "points": []}, cfg["candidates"]) == "none",
               "vídeo sin heatmap: se sigue sin él")

        log("selftest 2/4: señales -> candidatos -> (transcripción sintética) -> refine -> cut")
        video = tmp / "demo.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", f"testsrc=size=320x180:rate=15:duration={DUR}",
             "-i", str(wav), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "35",
             "-c:a", "aac", "-shortest", str(video)],
            check=True)
        write_json(tmp / "demo.chat.json", {"times": chat}, indent=None)
        cfg["cut"]["top_k"] = 3
        cfg["vertical"]["preset"] = "ultrafast"
        wd = tmp / "workdir"
        ctx = run_pipeline(str(video), cfg, wd, ["download", "signals", "candidates"], [])
        _fake_transcripts(ctx, cfg["transcribe"]["margin_seconds"])
        ctx = run_pipeline(str(video), cfg, wd, ["refine", "cut"], [])
        wins = effective_windows(ctx)[:3]
        _check(all(w["refined"] for w in wins), "refine ajusta los 3 clips")
        _check(all(w["start"] > w["orig_start"] for w in wins), "el inicio salta a la frase siguiente")
        _check(all(w["orig_end"] - 7 <= w["end"] <= w["orig_end"] + 8 for w in wins),
               "el fin cae en un límite de frase (dentro del margen)")
        clips = sorted((ctx.dir / "clips").glob("*.mp4"))
        _check(len(clips) == 3, "genera 3 clips")
        by_id = {int(p.name.split("_")[1]): p for p in clips}
        for w in wins:
            d = float(_probe(by_id[w["id"]], "format=duration")[0])
            _check(abs(d - (w["end"] - w["start"])) < 0.8,
                   f"clip #{w['id']} dura {d:.1f}s (ventana refinada {w['end'] - w['start']:.1f}s)")

        log("selftest 3/4: vertical 9:16 con subtítulos + informe")
        ctx = run_pipeline(str(video), cfg, wd, ["vertical", "report"], [])
        vids = sorted((ctx.dir / "vertical").glob("*_v.mp4"))
        _check(len(vids) == 3, "genera 3 clips verticales")
        for v in vids:
            w_, h_ = _probe(v, "stream=width,height")[:2]
            _check((w_, h_) == ("1080", "1920"), f"{v.name} es 1080x1920")
        ass = sorted((ctx.dir / "vertical").glob("*.ass"))
        _check(len(ass) == 3 and all("Dialogue:" in a.read_text(encoding="utf-8") for a in ass),
               "subtítulos ASS con diálogos palabra a palabra")
        t0 = {p.name: p.stat().st_mtime_ns for p in vids}
        ctx = run_pipeline(str(video), cfg, wd, ["vertical"], [])
        _check(t0 == {p.name: p.stat().st_mtime_ns for p in sorted((ctx.dir / "vertical").glob("*_v.mp4"))},
               "vertical se salta si nada cambió")

        words = [{"w": " hola", "start": 1.0, "end": 1.5}, {"w": " mundo", "start": 1.5, "end": 2.2}]
        for layout in ("crop", "stack"):
            vc = copy.deepcopy(cfg["vertical"])
            vc["layout"] = layout
            vc["facecam"] = {"x": 0.0, "y": 0.0, "w": 0.3, "h": 0.3}
            dst = tmp / f"layout_{layout}.mp4"
            render_clip(clips[0], dst, vc, words, 5.0)
            _check(tuple(_probe(dst, "stream=width,height")[:2]) == ("1080", "1920"),
                   f"layout '{layout}' produce 1080x1920")

        html = (ctx.dir / "report.html").read_text(encoding="utf-8")
        _check("feedback.json" in html and "vertical/" in html, "report.html con vídeos verticales y exportación")


        log("selftest 4/4: transcripción completa (Whisper simulado) + clips importados")
        from types import SimpleNamespace as NS
        from .fulltext import run as fulltext_run

        class FakeModel:
            calls = 0

            def detect_language(self, x):
                return ("es", 0.99)

            def transcribe(self, x, **kw):
                FakeModel.calls += 1
                dur = len(x) / SR
                segs = [NS(start=t, end=t + 4.0, text=f" frase en {t:.0f}.") for t in np.arange(0.5, dur - 4, 30.0)]
                return iter(segs), NS(language="es")

        ctx.cfg = cfg
        (ctx.dir / "transcript_full.json").unlink(missing_ok=True)
        fulltext_run(ctx, model=FakeModel())
        txt = (ctx.dir / "transcript.txt").read_text(encoding="utf-8").splitlines()
        _check(len(txt) >= 15 and txt[0].startswith("[00:00:00]") and txt[1].startswith("[00:00:30]"),
               "transcript.txt con marcas [HH:MM:SS]")
        llm = (ctx.dir / "transcript_llm.txt").read_text(encoding="utf-8")
        _check("HH:MM:SS - HH:MM:SS | " in llm and txt[0] in llm, "transcript_llm.txt con instrucciones + texto")
        _check(FakeModel.calls == 1, "transcribe por tramos de 10 min (vídeo de 10 min = 1 tramo)")
        fulltext_run(ctx, model=FakeModel())
        _check(FakeModel.calls == 1, "si ya está hecha, no se vuelve a transcribir")

        answer = ("¡Claro! Estos son los mejores momentos:\n"
                  "1. 00:05:10 - 00:06:25 | Persecución larga\n"
                  "2. **00:01:40 – 00:02:05 | Explosión**\n"
                  "Espero que te sirvan.")
        (tmp / "llm.txt").write_text(answer, encoding="utf-8")
        mcfg = copy.deepcopy(cfg)
        mcfg["candidates"]["manual_file"] = str(tmp / "llm.txt")
        mcfg["cut"]["top_k"] = 2
        ctx = run_pipeline(str(video), mcfg, wd, ["candidates"], [])
        _fake_transcripts(ctx, cfg["transcribe"]["margin_seconds"])
        ctx = run_pipeline(str(video), mcfg, wd, ["refine", "cut", "vertical", "report"], [])
        wins = effective_windows(ctx)
        _check([w.get("title") for w in wins] == ["Persecución larga", "Explosión"],
               "importa los 2 clips en el orden del LLM, ignorando el texto suelto")
        _check(abs(wins[0]["start"] - 310) <= 2.5 and abs(wins[0]["end"] - 385) <= 6,
               f"clip 1 encajado a frase cerca de 05:10-06:25 ({wins[0]['start']:.1f}-{wins[0]['end']:.1f})")
        _check(wins[0]["end"] - wins[0]["start"] > 60, "un clip importado de >60 s no se recorta a 60 s")
        files = read_json(ctx.dir / "clips.json")["files"]
        _check(len(files) == 2 and len(list((ctx.dir / "vertical").glob("clip_0[12]_*_v.mp4"))) >= 2,
               "corta y pone en vertical los clips importados")
        _check("Persecución larga" in (ctx.dir / "report.html").read_text(encoding="utf-8"),
               "el informe muestra el título del LLM")
        auto = copy.deepcopy(cfg)
        ctx = run_pipeline(str(video), auto, wd, ["candidates"], [])
        _check(not read_json(ctx.dir / "candidates.json").get("manual"),
               "sin archivo de clips vuelve a la detección automática")
        ok = True
        log("selftest: TODO OK")
    finally:
        if ok:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            log(f"selftest: falló; archivos en {tmp}")
