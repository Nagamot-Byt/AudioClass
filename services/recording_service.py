"""recording_engine.py — Mixin de grabacion de audio para AudioClass.

Modulo extraido de audioclass_v91.py. Contiene la logica de grabacion
(buffer circular, streaming a disco, flusher, loop de captura) como
clase mixin que App hereda.

El mixin asume que la clase que lo hereda tiene estos atributos:
    - self.config: dict de configuracion
    - self.recording: bool de estado
    - self.stop_ev: threading.Event
    - self.buffer: list de arrays numpy
    - self.q: queue.Queue para mensajes UI
    - self._msg(tipo, titulo, texto): metodo de mensajes
    - self._set_step(n): metodo de progreso

El mixin NO depende de customtkinter ni de la GUI.

Uso:
    class App(RecordingMixin, ...):
        pass
"""

import os
import tempfile
import threading
import time

import numpy as np

try:
    import sounddevice as sd
except Exception:
    sd = None


# ── Constantes de audio ───────────────────────────────────────────────────
SAMPLE_RATE = 16000
CHANNELS = 1
DTYPE = "float32"
CHUNK_SIZE = 4096
VISUAL_SAMPLES = 8000  # ~0.5s a 16kHz
MAX_BUFFER_CHUNKS = 1500  # Limite acotado en RAM (~6 min a 16kHz) contra buffer overflow


def mic_device_id_for(config):
    """Resuelve el ID del dispositivo de microfono desde la config.

    Acepta tanto IDs numericos como nombres de dispositivo (en Linux,
    PulseAudio/PipeWire usan nombres como 'pulse', 'pipewire', etc.).

    Args:
        config: Dict de configuracion (puede tener 'mic_device').

    Returns:
        int o None: ID del dispositivo para sounddevice.
    """
    dev = config.get("mic_device") if config else None
    if not dev:
        return None
    # Intentar como entero primero
    if isinstance(dev, (int,)):
        return int(dev)
    if isinstance(dev, str):
        try:
            return int(dev)
        except (ValueError, TypeError):
            pass
        # Manejo de 'default' o 'predeterminado'
        if dev.lower() in ("default", "predeterminado", "predeterminado del sistema"):
            if sd is not None:
                try:
                    d = sd.default.device[0]
                    if d is not None and d >= 0:
                        return int(d)
                except Exception:
                    pass
            return None
        # Buscar por nombre en los dispositivos disponibles
        if sd is not None:
            try:
                devs = sd.query_devices()
                for i, d in enumerate(devs):
                    if d["max_input_channels"] >= 1 and str(d["name"]) == dev:
                        return i
                # Busqueda parcial (case-insensitive)
                for i, d in enumerate(devs):
                    if d["max_input_channels"] >= 1 and dev.lower() in str(d["name"]).lower():
                        return i
            except Exception:
                pass
    return None


class RecordingMixin:
    """Mixin legado de grabacion.

    La ruta activa de la app es la implementacion en audioclass_v91.py
    (_begin_recording/_stoprec/_recloop/_rec_flusher). Este mixin delega a
    esos metodos cuando existen para evitar divergencia de logica.
    """

    def begin_recording(self):
        impl = getattr(self, "_begin_recording", None)
        if callable(impl):
            return impl()

    def stoprec(self):
        impl = getattr(self, "_stoprec", None)
        if callable(impl):
            return impl()

    def recloop(self):
        impl = getattr(self, "_recloop", None)
        if callable(impl):
            return impl()

    def rec_flusher(self):
        impl = getattr(self, "_rec_flusher", None)
        if callable(impl):
            return impl()


# ── Clase de Servicio desacoplada (ADR-001) ──────────────────────────────────
class RecordingService:
    """Servicio de grabación y captura de audio."""

    def __init__(self, host=None):
        self._host = host

    def __getattr__(self, name):
        if self._host is not None:
            return getattr(self._host, name)
        raise AttributeError(f"'RecordingService' object has no attribute '{name}'")

    def begin_recording(self):
        return RecordingMixin.begin_recording(self._host if self._host is not None else self)

    def stoprec(self):
        return RecordingMixin.stoprec(self._host if self._host is not None else self)

    def recloop(self):
        return RecordingMixin.recloop(self._host if self._host is not None else self)

    def rec_flusher(self):
        return RecordingMixin.rec_flusher(self._host if self._host is not None else self)
