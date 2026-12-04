"""transcription_engines.py — Registro y seleccion de motores de transcripcion.

Modulo extraido de audioclass_v91.py. Contiene el diccionario de
motores de transcripcion disponibles y la logica de seleccion
basada en configuracion del usuario.

Uso:
    from transcription_engines import TRANSCRIPTION_ENGINES, select_engine
    engine = select_engine(config)
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass


class TranscriptionBackend(ABC):
    """Interfaz comun de los motores de transcripcion de voz (speech-to-text).

    Centraliza el contrato que debe cumplir cualquier implementacion local
    (whisper openai, faster-whisper, etc.) para que la UI/servicios puedan
    usarlas de forma intercambiable sin acoplarse a la implementacion.

    Contrato de callbacks: ``progress_callback(current, total, msg)`` y
    ``partial_callback(texto_acumulado)`` (un solo argumento) para TODOS los
    motores, incluido el cloud (que acepta el parametro y lo ignora).
    """

    @abstractmethod
    def transcribe(
        self,
        audio_path: str,
        timestamps: bool = False,
        cancel_event=None,
        progress_callback=None,
        check_silence: bool = True,
        partial_callback=None,
    ) -> dict: ...


@dataclass
class TranscriptionEngine:
    """Define un motor de transcripcion disponible.

    Attributes:
        name: Nombre legible del motor (ej: 'Local (faster-whisper)').
        key: Clave interna para la config (ej: 'local', 'gemini').
        requires_key: True si necesita API key para funcionar.
        requires_url: True si necesita URL de servidor (ej: Colab).
        description: Descripcion corta para el usuario.
    """

    name: str
    key: str
    requires_key: bool = False
    requires_url: bool = False
    description: str = ""
    # "stt" = motor de voz real; "adaptation" = proveedor de analisis de texto
    # (Gemini/OpenAI). Estos ultimos NO pueden usarse para transcribir audio.
    kind: str = "stt"


# ── Registro de motores ───────────────────────────────────────────────────
# Cada entrada es un TranscriptionEngine que la UI puede presentar
# en un selector/dropdown. La clave del dict es el identificador interno.

TRANSCRIPTION_ENGINES = {
    "local": TranscriptionEngine(
        name="Local (faster-whisper)",
        key="local",
        requires_key=False,
        description="Transcripcion offline con modelos Tiny/Base/Small. Sin internet.",
    ),
    "parakeet": TranscriptionEngine(
        name="Parakeet TDT (sherpa-onnx)",
        key="parakeet",
        requires_key=False,
        description="NVIDIA Parakeet TDT 0.6B INT8. Transducer ultrarrapido en CPU.",
    ),
    "local_whisper": TranscriptionEngine(
        name="Local (openai-whisper)",
        key="local_whisper",
        requires_key=False,
        description="Transcripcion offline con openai-whisper. Mas lento que faster-whisper.",
    ),
    "gemini": TranscriptionEngine(
        name="Gemini (Google AI)",
        key="gemini",
        requires_key=True,
        description="Analisis academico de texto con Gemini (NO transcribe audio).",
        kind="adaptation",
    ),
    "openai": TranscriptionEngine(
        name="OpenAI (GPT)",
        key="openai",
        requires_key=True,
        description="Analisis academico de texto con GPT (NO transcribe audio).",
        kind="adaptation",
    ),
    "colab": TranscriptionEngine(
        name="Colab (GPU remota)",
        key="colab",
        requires_key=False,
        requires_url=True,
        description="Transcripcion via Google Colab con GPU. Requiere URL del servidor.",
    ),
}


def local_engine_kwargs(config):
    """Parametros del motor local derivados de una configuracion."""
    cfg = config or {}
    backend_cfg = str(cfg.get("whisper_backend", "auto") or "auto").strip().lower()
    backend = backend_cfg if backend_cfg in ("faster", "openai") else None
    return {
        "model_name": cfg.get("local_model", "base"),
        "language": cfg.get("whisper_language", "es") or "es",
        "backend": backend,
        "vad_filter": bool(cfg.get("vad_filter", True)),
    }


def build_local_engine(config, model_name=None, language=None):
    """Construye el motor local activo desde una unica factoria."""
    cfg = config or {}
    kwargs = local_engine_kwargs(cfg)
    if model_name:
        kwargs["model_name"] = model_name
    if language:
        kwargs["language"] = language
    mode = cfg.get("transcription_mode") or cfg.get("mode", "local")
    if mode == "parakeet":
        from audioclass_core import SherpaParakeetEngine

        return SherpaParakeetEngine(language=kwargs["language"])
    from audioclass_core import LocalWhisperEngine

    return LocalWhisperEngine(**kwargs)


def select_engine(config):
    """Selecciona el motor de transcripcion basado en la configuracion.

    Args:
        config: Dict de configuracion con 'mode', 'gemini_api_key',
                'openai_api_key', 'colab_url', etc.

    Returns:
        Tupla (engine_key, engine_info) o (None, None) si no hay motor.
    """
    mode = config.get("transcription_mode") or config.get("mode", "local")

    # Gemini/OpenAI son proveedores de ANALISIS, no motores de voz: nunca se
    # deben seleccionar aqui aunque tengan API key configurada.
    if mode in ("gemini", "openai"):
        return None, None

    if mode == "parakeet":
        return "parakeet", TRANSCRIPTION_ENGINES["parakeet"]
    if mode == "local":
        return "local", TRANSCRIPTION_ENGINES["local"]
    if mode == "local_whisper":
        return "local_whisper", TRANSCRIPTION_ENGINES["local_whisper"]
    if mode in ("cloud", "colab"):
        if config.get("colab_url"):
            return "colab", TRANSCRIPTION_ENGINES["colab"]
        return None, None

    # Fallback: intentar local
    return "local", TRANSCRIPTION_ENGINES["local"]


def get_available_engines(config, include_adaptation=False):
    """Devuelve la lista de motores de voz disponibles segun la config.

    Args:
        config: Dict de configuracion.
        include_adaptation: incluye tambien los proveedores de analisis de
            texto (Gemini/OpenAI), que NO son motores de transcripcion.

    Returns:
        Lista de tuplas (key, engine, available) donde available indica
        si el motor puede usarse (tiene API key si la necesita).
    """
    result = []
    for key, engine in TRANSCRIPTION_ENGINES.items():
        if engine.kind != "stt" and not include_adaptation:
            continue
        available = True
        if engine.requires_key:
            if key == "gemini":
                available = bool(config.get("gemini_api_key"))
            elif key == "openai":
                available = bool(config.get("openai_api_key"))
        if engine.requires_url:
            available = bool(config.get("colab_url"))
        result.append((key, engine, available))
    return result


def engine_status_text(config):
    """Devuelve un texto descriptivo del motor actual y su estado.

    Args:
        config: Dict de configuracion.

    Returns:
        str con el nombre del motor y si esta listo.
    """
    key, engine = select_engine(config)
    if engine is None:
        return "Sin motor configurado"
    status = "listo" if key else "falta configuracion"
    return f"{engine.name} ({status})"
