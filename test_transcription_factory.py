#!/usr/bin/env python3
"""Pruebas aisladas de la factoria comun de motores locales."""

import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import audioclass_core
import services.transcription_service as ts_module
import transcription_engines as te
from services.transcription_service import TranscriptionService

FAILED = []


def check(label, condition, detail=""):
    state = "OK" if condition else "FAIL"
    print(f"{state}  {label}" + (f" | {detail}" if detail else ""))
    if not condition:
        FAILED.append(label)


class FakeLocal:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


class FakeParakeet:
    def __init__(self, language):
        self.language = language


def main():
    cfg = {
        "local_model": "base",
        "whisper_language": "es",
        "whisper_backend": "auto",
        "vad_filter": True,
    }
    kwargs = te.local_engine_kwargs(cfg)
    check(
        "kwargs derivados de config",
        kwargs == {"model_name": "base", "language": "es", "backend": None, "vad_filter": True},
        str(kwargs),
    )

    with patch.object(audioclass_core, "LocalWhisperEngine", FakeLocal):
        engine = te.build_local_engine(cfg, model_name="small", language="en")
    check(
        "factoria local respeta overrides",
        engine.kwargs["model_name"] == "small" and engine.kwargs["language"] == "en",
        str(engine.kwargs),
    )

    with patch.object(audioclass_core, "SherpaParakeetEngine", FakeParakeet):
        engine = te.build_local_engine({**cfg, "transcription_mode": "parakeet", "whisper_language": "en"})
    check("factoria parakeet", engine.language == "en", str(engine.language))

    sentinel = object()
    with (
        patch.object(ts_module, "AudioPipeline", lambda **kwargs: object()),
        patch.object(ts_module, "build_local_engine", return_value=sentinel) as factory,
        patch.object(TranscriptionService, "_build_adapt_engine", lambda self: None),
    ):
        service = TranscriptionService(dict(cfg)).build()
    check(
        "servicio usa la factoria",
        factory.call_count == 1 and service.local_engine is sentinel,
        str(factory.call_count),
    )

    replaced = object()
    with patch.object(ts_module, "build_local_engine", return_value=replaced) as factory:
        service = TranscriptionService(dict(cfg))
        service.set_local_model("small")
    check(
        "cambio de modelo usa la factoria",
        factory.call_count == 1 and service.config["local_model"] == "small",
        str(factory.call_count),
    )

    print("TRANSCRIPTION_FACTORY_OK" if not FAILED else f"TRANSCRIPTION_FACTORY_FAIL {FAILED}")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
