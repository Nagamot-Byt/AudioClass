"""protocolo_anti_fallos.py — Protocolo anti fallos para el proceso actual.

Uso:
    venv/bin/python -u protocolo_anti_fallos.py prueba_voz_es.wav
    venv/bin/python -u protocolo_anti_fallos.py clase.wav --model base --backend auto
    venv/bin/python -u protocolo_anti_fallos.py clase.wav --allow-download --report informe.json
    venv/bin/python -u protocolo_anti_fallos.py clase.wav --allow-fallback --model tiny

Aplica en este orden:
    1. entorno (intérprete venv y dependencias reales);
    2. configuración canónica (colab_model, idioma, backend, VAD);
    3. artefactos del modelo elegido, sin sustitución silenciosa;
    4. carga con timeout y progreso;
    5. transcripción con progress_callback de 3 argumentos y
       partial_callback de 1 argumento;
    6. validación del resultado y liberación de modelos.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from collections.abc import Callable
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import audioclass_core as core
from config_manager import DEFAULT_CONFIG, get_colab_model, load_config
from services import model_manager as mm

TIMEOUT_LOAD_S = 180.0
STEPS: list[dict[str, str]] = []
FAILURES: list[str] = []


def record(step: str, ok: bool, detail: str = "") -> bool:
    state = "OK" if ok else "FAIL"
    print(f"[{state}] {step}" + (f": {detail}" if detail else ""))
    STEPS.append({"step": step, "status": state, "detail": detail})
    if not ok:
        FAILURES.append(f"{step}: {detail}")
    return ok


def ensure_venv() -> bool:
    in_venv = sys.prefix != sys.base_prefix
    allowed_ci = os.environ.get("AUDIOCLASS_ALLOW_SYSTEM_PYTHON") == "1"
    if in_venv or allowed_ci:
        detail = sys.executable if in_venv else "python del sistema permitido por AUDIOCLASS_ALLOW_SYSTEM_PYTHON=1"
        return record("entorno/venv", True, detail)
    return record(
        "entorno/venv",
        False,
        "usa venv/bin/python (el python del sistema no tiene las dependencias)",
    )


def check_dependencies(backend: str) -> bool:
    needed = ["numpy", "scipy", "soundfile", "sounddevice"]
    if backend in ("auto", "faster"):
        needed.append("faster_whisper")
    if backend == "openai":
        needed.append("whisper")
    missing = [name for name in needed if importlib.util.find_spec(name) is None]
    return record("dependencias", not missing, ", ".join(needed) if not missing else f"faltan {missing}")


def normalize_config(overrides: dict[str, str | None]) -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(load_config() or {})
    for key, value in overrides.items():
        if value is not None:
            cfg[key] = value
    cfg["whisper_language"] = cfg.get("whisper_language") or "es"
    cfg["whisper_backend"] = cfg.get("whisper_backend") or "auto"
    cfg["vad_filter"] = bool(cfg.get("vad_filter", True))
    cfg["local_model"] = cfg.get("local_model") or "base"
    cfg["colab_model"] = get_colab_model(cfg, "large-v3")
    cfg.pop("cloud_model", None)
    ok = record(
        "configuracion canonica",
        cfg["whisper_language"] == "es" and "cloud_model" not in cfg,
        f"idioma={cfg['whisper_language']} backend={cfg['whisper_backend']} modelo={cfg['local_model']}",
    )
    if not ok:
        cfg["whisper_language"] = "es"
    return cfg


def candidates(cfg: dict[str, Any], allow_fallback: bool = True) -> list[tuple[str, str | None]]:
    backend = cfg["whisper_backend"]
    model = cfg["local_model"]
    if cfg.get("transcription_mode") == "parakeet":
        primary: list[tuple[str, str | None]] = [("parakeet", None)]
    elif backend == "faster":
        primary = [("faster", model)]
    elif backend == "openai":
        primary = [("openai", "tiny")]
    elif backend == "auto":
        primary = [("faster", model), ("faster", "tiny"), ("openai", "tiny"), ("parakeet", None)]
    else:
        primary = [(backend, model)]

    if not allow_fallback:
        return primary[:1]

    result = list(primary)
    if backend == "auto" and cfg.get("transcription_mode") != "parakeet":
        result.append(("parakeet", None))
    seen: set[tuple[str, str | None]] = set()
    unique: list[tuple[str, str | None]] = []
    for item in result:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def ensure_artifact(
    kind: str, model: str | None, allow_download: bool, progress: Callable, allow_fallback: bool = False
) -> str | None:
    mgr = mm.get_default_model_manager()
    engine_type = "parakeet" if kind == "parakeet" else ("ct2" if kind == "faster" else "whisper")
    name = model or "parakeet-tdt-0.6b-v3"
    path = mgr.resolve_model_path(engine_type, name, allow_fallback=False)
    if not path and allow_download:
        try:
            if engine_type == "parakeet":
                path = mgr.ensure_parakeet(progress_callback=progress)
            else:
                path = mgr.ensure_whisper_model(name, kind, progress_callback=progress)
        except Exception as exc:
            record(f"descarga/{kind}:{name}", False, str(exc)[:200])
            return None
    if not path:
        record(f"modelo/{kind}:{name}", False, "no encontrado (usa --allow-download para descargarlo)")
        return None
    real_name = os.path.basename(os.path.normpath(path)).removesuffix(".pt")
    if real_name != name and not allow_fallback:
        record(f"modelo/{kind}:{name}", False, f"sustitucion silenciosa -> {real_name}")
        return None
    return path if record(f"modelo/{kind}:{name}", True, f"resuelto={real_name}") else None


def wait_loaded(engine: Any) -> bool:
    deadline = time.monotonic() + TIMEOUT_LOAD_S
    while time.monotonic() < deadline:
        if getattr(engine, "ready", False):
            return True
        if getattr(engine, "error", None):
            return False
        time.sleep(0.1)
    return False


def load_engine(
    kind: str, model: str | None, language: str, cfg: dict[str, Any], progress: Callable, allow_fallback: bool = False
) -> Any | None:
    def download_callback(phase: str, message: str) -> None:
        progress(0, 1, f"{phase}: {message}")

    if not ensure_artifact(kind, model, bool(cfg.get("_allow_download")), download_callback, allow_fallback):
        return None
    try:
        if kind == "parakeet":
            engine: Any = core.SherpaParakeetEngine(language=language)
        else:
            engine = core.LocalWhisperEngine(
                model or "tiny",
                language=language,
                backend=kind,
                vad_filter=bool(cfg["vad_filter"]),
                download_callback=download_callback,
            )
        engine.load(callback=download_callback)
    except Exception as exc:
        record(f"carga/{kind}", False, str(exc)[:200])
        return None
    loaded = wait_loaded(engine)
    fallback = getattr(engine, "model_fallback", None)
    if fallback:
        detail_fb = str(fallback)
        print(f"[WARN] modelo: {detail_fb}")
        if not allow_fallback:
            record(f"carga/{kind}", False, f"modelo sustituido: {detail_fb}")
            return None
    detail = getattr(engine, "error", None) or f"modelo={getattr(engine, 'model_name', '?')}"
    record(f"carga/{kind}", loaded, str(detail)[:200])
    return engine if loaded else None


def transcribe(engine: Any, wav: str, progress: Callable) -> dict[str, Any]:
    partials: list[str] = []

    def partial_callback(text: str) -> None:
        partials.append(str(text))

    started = time.monotonic()
    result = engine.transcribe(
        wav,
        timestamps=False,
        cancel_event=None,
        progress_callback=progress,
        check_silence=True,
        partial_callback=partial_callback,
    )
    result["_partials"] = len(partials)
    result["_seconds"] = round(time.monotonic() - started, 2)
    return result


def validate_result(result: dict[str, Any], language: str, allow_fallback: bool = False) -> bool:
    for key in ("error", "silence", "hallucination", "cancelled"):
        if result.get(key):
            return record("resultado", False, f"{key}={result[key]}")
    text = str(result.get("text", "")).strip()
    if not text:
        return record("resultado", False, "texto vacío")
    lang = result.get("language")
    if language != "auto" and lang not in (None, language):
        return record("resultado", False, f"idioma={lang} esperado={language}")
    omitted = int(result.get("chunks_omitidos", 0) or 0)
    if omitted and not allow_fallback:
        return record("resultado", False, f"chunks_omitidos={omitted} (usa --allow-fallback para aceptarlo)")
    return record(
        "resultado",
        True,
        f"chars={len(text)} idioma={lang} chunks_omitidos={omitted} "
        f"partiales={result['_partials']} tiempo={result['_seconds']}s",
    )


def run_protocol(
    audio: str,
    overrides: dict[str, str | None],
    allow_download: bool,
    report: str | None,
    allow_fallback: bool = False,
) -> int:
    STEPS.clear()
    FAILURES.clear()
    print("== Protocolo anti fallos ==")
    if not os.path.isfile(audio):
        record("audio", False, audio)
        return finish(report, None, None)
    record("audio", True, f"{audio} ({os.path.getsize(audio)} bytes)")

    if not ensure_venv():
        return finish(report, None, None)
    overrides = dict(overrides)
    overrides["_allow_download"] = "1" if allow_download else None
    overrides["_allow_fallback"] = "1" if allow_fallback else None
    cfg = normalize_config(overrides)
    if not check_dependencies(str(cfg["whisper_backend"])):
        return finish(report, None, None)

    last_pct = [-1]

    def progress(current: float, total: float, msg: str) -> None:
        pct = int(100 * current / total) if total else 0
        if pct == last_pct[0] and "listo" not in msg.lower():
            return
        last_pct[0] = pct
        print(f"  progreso {pct:3d}% | {msg}")

    language = str(cfg["whisper_language"])
    engine = None
    used: tuple[str, str | None] | None = None
    for kind, model in candidates(cfg, allow_fallback):
        engine = load_engine(kind, model, language, cfg, progress, allow_fallback)
        if engine is not None:
            used = (kind, model)
            break
    if engine is None:
        record("motor", False, "ningún candidato pudo cargar")
        return finish(report, used, None)

    try:
        result = transcribe(engine, audio, progress)
        valid = validate_result(result, language, allow_fallback)
    except Exception as exc:
        valid = record("transcripcion", False, f"{type(exc).__name__}: {exc}")
        result = None
    finally:
        engine.unload()
        record("limpieza", True, "modelo liberado")
    return finish(report, used, result, valid)


def finish(
    report: str | None, used: tuple[str, str | None] | None, result: dict[str, Any] | None, valid: bool = False
) -> int:
    ok = not FAILURES and valid
    payload = {
        "status": "ANTI_FALLOS_OK" if ok else "ANTI_FALLOS_FAIL",
        "motor": used,
        "fallos": FAILURES,
        "pasos": STEPS,
        "texto": str(result.get("text", "")) if result else "",
    }
    if report:
        with open(report, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
    print(payload["status"])
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", nargs="?", default="prueba_voz_es.wav")
    parser.add_argument("--model")
    parser.add_argument("--backend", choices=("auto", "faster", "openai", "parakeet"))
    parser.add_argument("--language")
    parser.add_argument("--allow-download", action="store_true")
    parser.add_argument("--allow-fallback", action="store_true")
    parser.add_argument("--report")
    args = parser.parse_args()
    overrides = {
        "local_model": args.model,
        "whisper_backend": args.backend,
        "whisper_language": args.language,
        "transcription_mode": "parakeet" if args.backend == "parakeet" else None,
    }
    return run_protocol(args.audio, overrides, args.allow_download, args.report, args.allow_fallback)


if __name__ == "__main__":
    sys.exit(main())
