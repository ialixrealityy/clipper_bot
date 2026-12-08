from __future__ import annotations

import argparse

from . import __version__
from .config import load_config
from .pipeline import EXTRA, ORDER, run_pipeline
from .util import log


def _stage_list(value: str | None, allow_empty: bool = True) -> list[str]:
    if not value:
        return []
    names = [s.strip() for s in value.split(",") if s.strip()]
    bad = [n for n in names if n not in ORDER + EXTRA]
    if bad:
        raise SystemExit(f"Etapas desconocidas: {bad}. Válidas: {', '.join(ORDER + EXTRA)}")
    return names


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="clipper", description="Busca clips virales en VODs largos.")
    p.add_argument("--version", action="version", version=f"clipper {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    pp = sub.add_parser("process", help="Procesa una URL (YouTube/Twitch/Kick) o un archivo local")
    pp.add_argument("input", help="URL del VOD o ruta a un vídeo local")
    pp.add_argument("--config", help="ruta a config.yaml (por defecto ./config.yaml si existe)")
    pp.add_argument("--workdir", default="workdir", help="carpeta de trabajo (por defecto ./workdir)")
    pp.add_argument("--stages", help=f"etapas a ejecutar, separadas por comas. Por defecto todas: {','.join(ORDER)}")
    pp.add_argument("--skip", help="etapas a saltar, p. ej. --skip transcribe,cut")
    pp.add_argument("--force", help="rehace estas etapas (y las que dependen de ellas)")
    pp.add_argument("--top-k", type=int, help="cuántos clips cortar (sobrescribe cut.top_k)")
    pp.add_argument("--open", action="store_true", help="abrir report.html en el navegador al terminar")
    pp.add_argument("--clips", help="archivo con los clips a cortar (p. ej. la respuesta de un LLM: "
                                    "'00:12:31 - 00:13:05 | título' por línea). Sustituye a la detección")

    pt = sub.add_parser("transcript", help="Transcribe el vídeo completo (transcript.txt y transcript_llm.txt)")
    pt.add_argument("input", help="URL del VOD o ruta a un vídeo local")
    pt.add_argument("--config")
    pt.add_argument("--workdir", default="workdir")
    pt.add_argument("--force", action="store_true", help="rehacer la transcripción aunque exista")

    pu = sub.add_parser("ui", help="Abre la interfaz web local")
    pu.add_argument("--port", type=int, default=8765)
    pu.add_argument("--workdir", default="workdir")
    pu.add_argument("--no-open", action="store_true", help="no abrir el navegador")

    sub.add_parser("selftest", help="Prueba con datos sintéticos (sin red ni VODs)")

    args = p.parse_args(argv)

    if args.cmd == "ui":
        from .webui import serve
        serve(args.port, args.workdir, not args.no_open)
        return

    if args.cmd == "selftest":
        from .selftest import selftest
        selftest()
        return

    cfg = load_config(args.config)
    if args.cmd == "transcript":
        ctx = run_pipeline(args.input, cfg, args.workdir, ["download", "fulltext"],
                           ["fulltext"] if args.force else [])
        log(f"Listo: {ctx.dir / 'transcript.txt'}")
        log(f"Para un LLM (instrucciones + texto): {ctx.dir / 'transcript_llm.txt'}")
        return
    force = _stage_list(args.force)
    if args.clips:
        from pathlib import Path
        from .manual import parse_clips
        try:
            n = len(parse_clips(Path(args.clips).read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            raise SystemExit(f"--clips: {e}")
        cfg["candidates"]["manual_file"] = str(Path(args.clips).resolve())
        cfg["cut"]["top_k"] = args.top_k or n
        if "candidates" not in force:
            force.append("candidates")
    if args.top_k:
        cfg["cut"]["top_k"] = args.top_k
    stages = _stage_list(args.stages) or list(ORDER)
    stages = [s for s in stages if s not in _stage_list(args.skip)]
    ctx = run_pipeline(args.input, cfg, args.workdir, stages, force)
    report = ctx.dir / "report.html"
    if report.exists():
        log(f"Listo. Abre el informe: {report}")
        if args.open:
            import webbrowser
            webbrowser.open(report.resolve().as_uri())
