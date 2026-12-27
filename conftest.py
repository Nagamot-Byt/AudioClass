"""conftest.py — Fixtures compartidas para toda la suite de tests.

Centraliza:
- Directorios temporales con OUTPUT_DIR simulado.
- Configuraciones de ejemplo (mock configs).
- Motores de transcripción falsos (stubs).
- Motores de adaptación falsos.

Uso en tests:
    def test_algo(self, tmp_output_dir, mock_config):
        ...
"""

from __future__ import annotations

import os
import tempfile
from unittest.mock import MagicMock

import pytest

# ── Fixtures de directorio temporal ────────────────────────────────────────


@pytest.fixture
def tmp_output_dir():
    """Directorio temporal simulando OUTPUT_DIR de AudioClass.
    Se limpia automáticamente al final del test."""
    with tempfile.TemporaryDirectory(prefix="audioclass_test_") as d:
        # Crear subdirectorios que la app espera
        os.makedirs(os.path.join(d, "logs"), exist_ok=True)
        yield d


@pytest.fixture
def mock_config(tmp_output_dir):
    """Configuración mínima válida para tests."""
    return {
        "audio_profile": "Clase Universitaria",
        "transcription_mode": "local",
        "local_model": "base",
        "whisper_language": "es",
        "whisper_backend": "auto",
        "vad_filter": True,
        "fast_mode": False,
        "use_vad": True,
        "adapt_provider": "gemini",
        "gemini_api_key": "",
        "gemini_model": "flash",
        "openai_api_key": "",
        "openai_model": "mini",
        "deepseek_api_key": "",
        "deepseek_model": "chat",
        "groq_api_key": "",
        "groq_model": "llama3",
        "ollama_url": "http://localhost:11434",
        "ollama_model": "qwen2.5",
        "app_language": "es",
        "modo_facil": False,
        "modo_guiado": True,
        "auto_adaptar": False,
        "adaptacion_default": "Analisis Academico Profundo",
        "theme": "auto",
        "language": "es",
        "vu_sensitivity": 0.25,
        "mic_device": "",
        "first_run": True,
        "ia_consent": False,
        "rec_consent_ack": True,
        "mic_gain": 1.0,
        "battery_saver": False,
        "last_subject": "General",
        "recent_subjects": ["General", "Cálculo", "Física"],
        "idle_unload_timeout": 300.0,
        "colab_url": "",
        "colab_key": "",
        "colab_model": "large-v3",
        "google_creds_path": "",
    }


# ── Fixtures de motores falsos ─────────────────────────────────────────────


@pytest.fixture
def mock_local_engine():
    """Motor de transcripción local falso (sin modelo real)."""
    engine = MagicMock()
    engine.ready = True
    engine.loading = False
    engine.error = None
    engine.model_name = "base"
    engine.model_fallback = None
    engine.unload = MagicMock(return_value=True)
    engine.language = "es"

    def fake_transcribe(path, timestamps=True, **kwargs):
        return {
            "text": "Transcripción simulada de prueba.",
            "segments": [{"start": 0.0, "end": 3.0, "text": "Transcripción simulada de prueba."}],
            "model": "test-tiny",
            "device": "cpu",
            "backend": "faster-whisper",
            "chunks_omitidos": 0,
        }

    engine.transcribe = MagicMock(side_effect=fake_transcribe)
    engine.load = MagicMock(return_value=None)
    return engine


@pytest.fixture
def mock_adapt_engine():
    """Motor de adaptación falso."""
    engine = MagicMock()
    engine.PROVIDER = "test"
    engine.adapt = MagicMock(
        return_value={"text": "Resumen simulado de la clase.", "provider": "test", "model": "test", "icon": "📝"}
    )
    engine.test_key = MagicMock(return_value=(True, "Conexión OK"))
    return engine


@pytest.fixture
def mock_pipeline():
    """Pipeline de audio falso."""
    pipeline = MagicMock()
    pipeline.profile = "Clase Universitaria"
    pipeline._frame_rms = MagicMock(return_value=[0.0])
    pipeline.process = MagicMock(return_value=[0.0] * 16000)
    return pipeline


@pytest.fixture
def mock_services(mock_local_engine, mock_adapt_engine, mock_pipeline):
    """TranscriptionService con todos los motores falsos."""
    from services.transcription_service import TranscriptionService

    svc = TranscriptionService(config={})
    svc.local_engine = mock_local_engine
    svc.adapt_engine = mock_adapt_engine
    svc.pipeline = mock_pipeline
    return svc


# ── Markers útiles ──────────────────────────────────────────────────────────


def pytest_configure(config):
    """Registra markers personalizados."""
    config.addinivalue_line("markers", "unit: tests unitarios rápidos (sin GUI)")
    config.addinivalue_line("markers", "integration: tests de integración entre módulos")
    config.addinivalue_line("markers", "e2e: tests end-to-end (GUI o modelos reales)")
    config.addinivalue_line("markers", "slow: tests lentos (>5s o requieren modelo)")
    config.addinivalue_line("markers", "gui: tests que requieren tkinter/ctk")
