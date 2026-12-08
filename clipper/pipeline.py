from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import candidates, cut, download, fulltext, refine, report, signals, transcribe, vertical
from .util import log, require_binary

ORDER = ["download", "signals", "candidates", "transcribe", "refine", "cut", "vertical", "report"]
EXTRA = ["fulltext"]  # etapas opcionales: solo se ejecutan si se piden (--stages / comando transcript)
MODULES = {
    "download": download,
    "signals": signals,
    "candidates": candidates,
    "transcribe": transcribe,
    "refine": refine,
    "cut": cut,
    "vertical": vertical,
    "report": report,
    "fulltext": fulltext,
}
# Si se fuerza una etapa, estas dependen de ella y deben recalcularse.
# (transcribe y cut se validan solas comparando las ventanas candidatas.)
INVALIDATES = {"download": ["signals", "candidates"], "signals": ["candidates"]}


@dataclass
class Ctx:
    input: str
    cfg: dict
    dir: Path
    meta: dict


def run_pipeline(inp: str, cfg: dict, workdir, stages: list[str], force: list[str]) -> Ctx:
    require_binary("ffmpeg")
    require_binary("ffprobe")
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    d, meta = download.identify(inp, cfg, workdir)
    ctx = Ctx(inp, cfg, d, meta)
    log(f"vídeo: {meta['title']} ({meta['platform']}) -> {d}")

    for f in force:
        for name in [f, *INVALIDATES.get(f, [])]:
            for p in MODULES[name].outputs(ctx):
                if p.exists():
                    p.unlink()

    for name in ["download", *EXTRA, *ORDER[1:]]:  # fulltext justo tras download
        if name in stages:
            log(f"== {name} ==")
            MODULES[name].run(ctx)
    return ctx
