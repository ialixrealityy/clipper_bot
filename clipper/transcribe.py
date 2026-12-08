"""Etapa 4: transcribe SOLO las ventanas candidatas con faster-whisper (CPU)."""

from __future__ import annotations

import time

from .audio import read_wav_segment
from .util import hms, log, read_json, write_json


# Con un texto puntuado de contexto, Whisper puntúa mucho más; la etapa refine usa esa puntuación
# para acabar los clips en fin de frase. Con initial_prompt: auto se elige según el idioma.
DEFAULT_PROMPTS = {
    "es": "Hola, ¿qué tal? Vamos a ver qué pasa. ¡Qué locura! Bueno, venga, vamos allá.",
    "en": "Hello, how's it going? Let's see what happens. That's insane! Okay, come on, let's go.",
    "pt": "Olá, tudo bem? Vamos ver o que acontece. Que loucura! Bom, vamos lá.",
    "fr": "Salut, ça va ? Voyons ce qui se passe. Quelle folie ! Bon, allez, c'est parti.",
    "de": "Hallo, wie geht's? Mal sehen, was passiert. Das ist verrückt! Okay, los geht's.",
    "it": "Ciao, come va? Vediamo cosa succede. Che follia! Dai, andiamo.",
}


def window_key(c: dict) -> str:
    return f"{c['start']:.1f}-{c['end']:.1f}"


def outputs(ctx):
    return [ctx.dir / "transcripts.json"]


def run(ctx) -> None:
    cpath = ctx.dir / "candidates.json"
    if not cpath.exists():
        raise SystemExit("transcribe: falta candidates.json")
    tcfg = ctx.cfg["transcribe"]
    cands = read_json(cpath)["candidates"]
    targets = cands[: tcfg["top_n"]] if tcfg["top_n"] else cands

    path = ctx.dir / "transcripts.json"
    data = read_json(path) if path.exists() else {"items": {}}
    items = data["items"]

    margin = float(tcfg.get("margin_seconds") or 0)
    cfg_prompt = tcfg.get("initial_prompt", "auto") or None  # "auto" | texto | None

    def done(c) -> bool:
        it = items.get(window_key(c))
        return (bool(it) and it.get("model") == tcfg["model"]
                and float(it.get("margin", 0)) == margin
                and float(it.get("lead", 0)) == float(c.get("lead", 0))
                and it.get("prompt_cfg", it.get("prompt")) == cfg_prompt)

    todo = [c for c in targets if not done(c)]
    if not todo:
        log("transcribe: ya hecho, se salta")
        return

    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise SystemExit("transcribe: falta faster-whisper. Instala con: pip install faster-whisper")

    log(f"transcribe: cargando modelo '{tcfg['model']}' ({tcfg['compute_type']}, CPU). "
        "La primera vez descarga el modelo.")
    model = WhisperModel(
        tcfg["model"],
        device="cpu",
        compute_type=tcfg["compute_type"],
        cpu_threads=tcfg["cpu_threads"],
    )

    audio_path = ctx.dir / "audio.wav"
    for i, c in enumerate(todo, 1):
        t0 = time.time()
        lead = float(c.get("lead", 0))  # clips importados: un poco de audio antes para encajar el inicio
        t_off = c["start"] - lead
        audio = read_wav_segment(audio_path, t_off, c["end"] + margin)
        audio_end = t_off + len(audio) / 16000  # el WAV siempre es de 16 kHz
        lang = tcfg["language"]
        if lang is None and cfg_prompt == "auto":
            try:
                lang = model.detect_language(audio)[0]
            except Exception as e:  # sin idioma no hay prompt automático, pero se transcribe igual
                log(f"transcribe: no se pudo detectar el idioma ({type(e).__name__}); sin prompt automático")
        prompt = DEFAULT_PROMPTS.get(lang) if cfg_prompt == "auto" else cfg_prompt
        segments, info = model.transcribe(
            audio,
            language=lang,
            initial_prompt=prompt,
            beam_size=tcfg["beam_size"],
            vad_filter=tcfg["vad_filter"],
            word_timestamps=True,
        )
        segs = []
        for s in segments:
            segs.append(
                {
                    "start": round(t_off + s.start, 2),
                    "end": round(t_off + s.end, 2),
                    "text": s.text.strip(),
                    "words": [
                        {
                            "w": w.word,
                            "start": round(t_off + w.start, 2),
                            "end": round(t_off + w.end, 2),
                            "p": round(float(w.probability), 2),
                        }
                        for w in (s.words or [])
                    ],
                }
            )
        items[window_key(c)] = {
            "id": c["id"],
            "model": tcfg["model"],
            "margin": margin,
            "lead": lead,
            "prompt": prompt,
            "prompt_cfg": cfg_prompt,
            "audio_end": round(audio_end, 2),
            "language": info.language,
            "text": " ".join(s["text"] for s in segs).strip(),
            "segments": segs,
        }
        write_json(path, data)  # guarda tras cada candidato: se puede reanudar
        log(f"transcribe: {i}/{len(todo)} (#{c['id']} @ {hms(c['start'])}) en {time.time() - t0:.1f}s")
