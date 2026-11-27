"""test_transcription_integration.py — Contratos de motores, modelos y UI.

Verifica que la integracion entre TranscriptionService, ModelManager, los
motores locales/cloud y la UI sea coherente (sin descargas reales ni GUI).
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np
from scipy.io import wavfile

import audioclass_core as core
import audioclass_v91 as ac
from config_manager import DEFAULT_CONFIG, get_colab_model, set_colab_model
from services import model_manager as mm
from services.transcription_service import TranscriptionService
from transcription_engines import TranscriptionBackend, get_available_engines, select_engine

SR = 16000
FAILED: list[str] = []


def check(label: str, condition: bool) -> None:
    if condition:
        print(f"  OK  {label}")
    else:
        FAILED.append(label)
        print(f"  FAIL {label}")


def _wav(path: str, seconds: float) -> str:
    wavfile.write(path, SR, (np.ones(int(SR * seconds)) * 1000).astype(np.int16))
    return path


def test_config_contract() -> None:
    print("\n=== configuracion ===\n")
    check("idioma por defecto es es", DEFAULT_CONFIG.get("whisper_language") == "es")
    check(
        "colab_model canonico",
        "colab_model" in DEFAULT_CONFIG and "cloud_model" not in DEFAULT_CONFIG,
    )
    check(
        "backend/VAD en defaults",
        DEFAULT_CONFIG.get("whisper_backend") == "auto" and DEFAULT_CONFIG.get("vad_filter") is True,
    )
    cfg = {"cloud_model": "medium"}
    check("alias historico de lectura", get_colab_model(cfg) == "medium")
    set_colab_model(cfg, "large-v2")
    check(
        "escritura canonica borra alias",
        cfg.get("colab_model") == "large-v2" and "cloud_model" not in cfg,
    )


def test_ct2_resolution() -> None:
    print("\n=== resolucion CT2 ===\n")
    with tempfile.TemporaryDirectory() as tmp:
        ct2 = os.path.join(tmp, "models_ct2")
        for name in ("tiny", "small"):
            d = os.path.join(ct2, name)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "model.bin"), "wb") as fh:
                fh.write(b"fake")
        mgr = mm.ModelManager(base_dir=tmp)
        mgr.user_cache_dir = os.path.join(tmp, "cache")
        with patch.object(mm, "get_default_model_manager", return_value=mgr):
            exact = mgr.resolve_model_path("ct2", "small", allow_fallback=False)
            check("nombre exacto prevalece", bool(exact) and os.path.basename(exact) == "small")
            eng = core.LocalWhisperEngine("small", language="es", backend="faster")
            resolved = eng._resolve_model()
            check(
                "motor usa small real",
                os.path.basename(resolved) == "small" and eng.model_name == "small",
            )
            fallback = core.LocalWhisperEngine("base", language="es", backend="faster")
            alt = fallback._resolve_model()
            check(
                "motor sin fallback silencioso",
                alt == "base" and fallback.model_name == "base",
            )
            check(
                "manager fallback opt-in",
                os.path.basename(mgr.resolve_model_path("ct2", "base", allow_fallback=True)) == "tiny",
            )
        check(
            "parakeet lleva SHA-256",
            len(mm.MODEL_REGISTRY["parakeet-tdt-0.6b-v3"].sha256 or "") == 64,
        )
        os.makedirs(os.path.join(tmp, "models"), exist_ok=True)
        with open(os.path.join(tmp, "models", "tiny.pt"), "wb") as fh:
            fh.write(b"x" * (1024 * 1024 + 1))
        summary = mm.ModelManager(base_dir=tmp).get_storage_summary()
        check(
            "alias total_size_mb",
            summary["total_size_mb"] == summary["total_mb"] and summary["total_mb"] > 0,
        )


def test_download_integration() -> None:
    print("\n=== descarga gestionada ===\n")
    events: list[tuple] = []

    class FakeManager:
        def resolve_model_path(self, engine_type, model_name, allow_fallback=True):
            events.append(("resolve", engine_type, model_name, allow_fallback))
            return None

        def ensure_whisper_model(self, model_name, backend, progress_callback=None):
            events.append(("ensure", model_name, backend))
            progress_callback("downloading", "10%")
            return "/tmp/models_ct2/small"

    with patch.object(mm, "get_default_model_manager", return_value=FakeManager()):
        eng = core.LocalWhisperEngine(
            "small",
            language="es",
            backend="faster",
            download_callback=lambda kind, msg: events.append((kind, msg)),
        )
        resolved = eng._resolve_model()
    check("sin fallback silencioso", any(e[0] == "resolve" and e[3] is False for e in events))
    check("ensure_whisper_model invocado", any(e[0] == "ensure" and e[1] == "small" for e in events))
    check("progreso propagado a la UI", ("downloading", "10%") in events)
    check("nombre tras descarga real", eng.model_name == "small" and resolved.endswith("small"))

    eng2 = core.LocalWhisperEngine("tiny", language="es", backend="faster")
    seen = []
    with (
        patch.object(eng2, "_resolve_model", return_value="tiny"),
        patch.object(eng2, "_load_model_obj", return_value=object()),
    ):
        eng2.load(callback=lambda kind, msg: seen.append((kind, msg)))
        for _ in range(100):
            if eng2.ready or eng2.error:
                break
            time.sleep(0.02)
    check("load conecta el callback de descarga", eng2.download_callback is not None and eng2.ready)


def test_parakeet_contract() -> None:
    print("\n=== parakeet ===\n")
    check('idioma "auto" normalizado a es', core.SherpaParakeetEngine(language="auto").language == "es")

    class Result:
        text = "hola clase"

    class Stream:
        def __init__(self):
            self.result = Result()

        def accept_waveform(self, sr, data):
            pass

        def decode_stream(self):
            pass

    class Recognizer:
        def create_stream(self):
            return Stream()

        def decode_stream(self, stream):
            pass

    with tempfile.TemporaryDirectory() as tmp:
        path = _wav(os.path.join(tmp, "clase.wav"), 60)
        eng = core.SherpaParakeetEngine(language="en")
        eng.recognizer = Recognizer()
        eng.ready = True
        partials: list[str] = []
        result = eng.transcribe(path, check_silence=False, partial_callback=partials.append)
    check("idioma configurado en resultado", result.get("language") == "en")
    check("partial de un solo argumento", len(partials) >= 2 and all(isinstance(p, str) for p in partials))
    check("texto parcial acumulado", partials[-1].startswith("hola clase"))

    events: list[tuple[str, str]] = []

    class FakeParakeetManager:
        def resolve_model_path(self, engine_type, model_name):
            return None

        def ensure_parakeet(self, progress_callback=None):
            progress_callback("downloading", "50% (1/2 MB - 1.0 MB/s)")
            progress_callback("extracting", "Descomprimiendo modelo Parakeet...")
            return "/tmp/models_parakeet"

    with patch.object(mm, "get_default_model_manager", return_value=FakeParakeetManager()):
        eng_p = core.SherpaParakeetEngine(language="es")
        eng_p.ensure_model(progress_callback=lambda kind, msg: events.append((kind, msg)))
    check("callback de descarga Parakeet", ("downloading", "50% (1/2 MB - 1.0 MB/s)") in events)
    check("callback de extraccion Parakeet", ("extracting", "Descomprimiendo modelo Parakeet...") in events)


def test_cloud_contract() -> None:
    print("\n=== cloud ===\n")
    eng = core.CloudColabEngine("", "", "es")
    check("cloud cumple TranscriptionBackend", isinstance(eng, TranscriptionBackend))
    with tempfile.TemporaryDirectory() as tmp:
        path = _wav(os.path.join(tmp, "cloud.wav"), 1)
        with patch("requests.post") as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {"text": "hola"}
            result = eng.transcribe(path, check_silence=False, partial_callback=lambda text: None)
    check("cloud acepta contrato comun", result.get("text") == "hola")
    eng.unload()


def test_service_wiring() -> None:
    print("\n=== TranscriptionService ===\n")
    cfg = {
        "local_model": "tiny",
        "whisper_language": "es",
        "transcription_mode": "local",
        "whisper_backend": "openai",
        "vad_filter": False,
        "deepseek_api_key": "ds-key",
        "deepseek_model": "reasoner",
        "groq_api_key": "gsk-key",
        "groq_model": "llama-3.3",
    }
    with patch("services.transcription_service.build_adaptation_engine") as factory:
        factory.return_value = object()
        service = TranscriptionService(cfg).build()
    kwargs = factory.call_args.kwargs
    check("DeepSeek llega a la fabrica", kwargs.get("deepseek_api_key") == "ds-key")
    check("Groq llega a la fabrica", kwargs.get("groq_model") == "llama-3.3")
    check("backend configurado", service.local_engine.backend == "openai")
    check("VAD configurado", service.local_engine.vad_filter is False)
    service.set_language("en")
    check(
        "set_language actualiza motor y config",
        service.local_engine.language == "en" and cfg["whisper_language"] == "en",
    )

    parakeet_cfg = dict(cfg, transcription_mode="parakeet", whisper_language="fr")
    parakeet_service = TranscriptionService(parakeet_cfg).build()
    check(
        "parakeet recibe idioma de config",
        isinstance(parakeet_service.local_engine, core.SherpaParakeetEngine)
        and parakeet_service.local_engine.language == "fr",
    )


def test_registry_and_ui() -> None:
    print("\n=== registro y UI ===\n")
    check(
        "gemini no es motor de voz",
        select_engine({"transcription_mode": "gemini", "gemini_api_key": "x"}) == (None, None),
    )
    check(
        "solo motores de voz en available",
        all(e[0] not in ("gemini", "openai") for e in get_available_engines({})),
    )

    app = MagicMock(spec=ac.App)
    app.config = {"whisper_language": "es"}
    app.transcription_service = MagicMock()
    app.cloud_engine = MagicMock()
    with patch.object(ac, "save_config"):
        ac.App._chlang(app, "en")
    app.transcription_service.set_language.assert_called_once_with("en")
    check("_chlang aplica al motor local", app.transcription_service.set_language.called)
    check("_chlang aplica al cloud", app.cloud_engine.language == "en")

    app2 = MagicMock(spec=ac.App)
    app2.transcription_service = MagicMock()
    ac.App._close(app2)
    app2.transcription_service.unload_engines.assert_called_once_with(force=True)
    check("_close libera modelos", app2.transcription_service.unload_engines.called)


def main() -> int:
    print("== Integracion de transcripcion ==")
    test_config_contract()
    test_ct2_resolution()
    test_download_integration()
    test_parakeet_contract()
    test_cloud_contract()
    test_service_wiring()
    test_registry_and_ui()
    if FAILED:
        print(f"\nFALLOS: {len(FAILED)} -> {FAILED}")
        return 1
    print("\nTRANSCRIPTION_INTEGRATION_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
