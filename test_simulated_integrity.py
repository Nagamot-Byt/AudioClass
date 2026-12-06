#!/usr/bin/env python3
"""test_simulated_integrity.py — Integridad de transcripción con prueba simulada
================================================================================
Valida, sin micrófono real y sin modelos pesados, que la CADENA COMPLETA
(diagnóstico de micrófono -> reparación -> transcripción) no pierde ni inventa
información:

  1. TROUBLESHOOTING (mic_troubleshooter.measure_signal con un stream simulado):
     detecta zumbido de red (50 Hz), saturación (clipping), silencio digital y
     nivel muy bajo; emite recomendaciones y niveles de VU en vivo.
  2. REPARACIÓN (AudioPipeline.process): el filtro del perfil elimina el
     zumbido y el audio sale finito, sin recortes y con la misma duración.
  3. INTEGRIDAD DE TRANSCRIPCIÓN (LocalWhisperEngine + modelo whisper falso):
     - el silencio digital NO llega al modelo (no se inventa texto),
     - cada chunk aporta exactamente un segmento y una porción de texto
       (sin duplicados ni pérdidas al ensamblar),
     - los timestamps son monótonos y caen dentro de la duración del audio,
     - el progreso reportado es monótono,
     - una alucinación conocida de whisper se marca (y el texto real no).

Patrón: test standalone con check(), como el resto de tests del repo.
Sin hardware, sin red, sin descargas: determinista y apto para CI.
"""

import copy
import os
import sys
import tempfile
import types

import numpy as np
from scipy.io import wavfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SR = 16000
passed = 0
failed = 0


def check(name, condition, detail=""):
    global passed, failed
    if condition:
        passed += 1
        print(f"  OK   {name}")
    else:
        failed += 1
        print(f"  FAIL {name} -- {detail}")


# ── Stubs de torch/whisper (el motor no debe tocar el modelo real) ──────────
class _FakeTorch:
    class Tensor:
        pass

    @staticmethod
    def get_num_threads():
        return 1

    @staticmethod
    def set_num_threads(n):
        return None


class _FakeWhisper:
    @staticmethod
    def load_model(*a, **k):
        # Se resuelve en tiempo de llamada: _FakeModel se define mas abajo.
        return _FakeModel()

    @staticmethod
    def log_mel_spectrogram(audio):
        return audio


sys.modules.setdefault("torch", _FakeTorch())
sys.modules.setdefault("whisper", _FakeWhisper())

import mic_troubleshooter as mt
from audioclass_core import (
    AudioPipeline,
    LocalWhisperEngine,
    detect_hallucination,
)


# ═══════════════════════════════════════════════════════════════════════════════
# AUDIO SIMULADO
# ═══════════════════════════════════════════════════════════════════════════════
def voice_like(dur=6.0, amp=0.25):
    """Señal tipo voz: armónicos con envolvente silábica (habla y pausas)."""
    t = np.arange(int(SR * dur)) / SR
    env = np.clip(0.5 * (1 + np.sin(2 * np.pi * 2.5 * t - np.pi / 2)), 0.0, 1.0) ** 1.5
    sig = (
        amp
        * env
        * (np.sin(2 * np.pi * 140 * t) + 0.5 * np.sin(2 * np.pi * 280 * t) + 0.2 * np.sin(2 * np.pi * 700 * t))
    )
    return sig.astype(np.float32)


def with_hum(audio, hum_amp=0.06):
    t = np.arange(len(audio)) / SR
    return (audio + hum_amp * np.sin(2 * np.pi * 50 * t)).astype(np.float32)


def _write_wav(path, audio):
    wavfile.write(path, SR, np.int16(np.clip(audio, -1.0, 1.0) * 32767))


# ═══════════════════════════════════════════════════════════════════════════════
# 1. TROUBLESHOOTING con stream de audio simulado
# ═══════════════════════════════════════════════════════════════════════════════
class _FakeInputStream:
    """Sustituto de sounddevice.InputStream: entrega el audio sintético."""

    def __init__(self, device=None, samplerate=None, channels=None, dtype=None, blocksize=None, callback=None):
        self.data = _FakeSD.AUDIO
        self.blocksize = int(blocksize or 800)
        self.callback = callback

    def __enter__(self):
        step = self.blocksize
        for i in range(0, max(0, len(self.data) - step + 1), step):
            block = self.data[i : i + step].reshape(-1, 1)
            self.callback(block, step, None, None)
        return self

    def __exit__(self, *exc):
        return False


class _FakeSD:
    AUDIO = np.zeros(SR, dtype=np.float32)

    @staticmethod
    def InputStream(**kw):
        return _FakeInputStream(**kw)

    @staticmethod
    def sleep(ms):
        return None


def _measure(audio, duration=3.0, on_level=None):
    """Ejecuta measure_signal contra el stream simulado dado."""
    _FakeSD.AUDIO = audio
    original_sd, original_compat = mt.sd, mt.check_device_compatibility
    mt.sd = _FakeSD
    mt.check_device_compatibility = lambda *a, **k: {
        "native_sr": SR,
        "device_id": None,
        "needs_resampling": False,
        "device_name": "simulado",
        "error": None,
    }
    try:
        return mt.measure_signal(duration=duration, device=None, on_level=on_level)
    finally:
        mt.sd, mt.check_device_compatibility = original_sd, original_compat


print("=" * 60)
print("TEST: integridad de transcripcion con audio simulado")
print("=" * 60)

print("\n--- 1. Troubleshooting: zumbido electrico de 50 Hz ---")
levels = []
hum_audio = with_hum(voice_like())
m_hum = _measure(hum_audio, on_level=levels.append)
check("hum detectado en la senal", m_hum["hum_detected"], f"hum={m_hum['hum_detected']}")
check("no se confunde con silencio", m_hum["verdict"] != "SILENCIO", f"verdict={m_hum['verdict']}")
check(
    "recomendacion menciona zumbido",
    any("zumbido" in r.lower() for r in m_hum["recommendations"]),
    f"recs={m_hum['recommendations']}",
)
check("VU en vivo emitio niveles", len(levels) >= 5, f"lecturas={len(levels)}")
check("VU en vivo con senal", bool(levels) and max(levels) > 0.01, f"max={max(levels) if levels else 0.0:.4f}")

print("\n--- 2. Troubleshooting: clipping / nivel critico / silencio ---")
m_clip = _measure(np.clip(voice_like(amp=3.0), -1.0, 1.0).astype(np.float32))
check("clipping detectado", m_clip["verdict"] == "CLIPPING", f"verdict={m_clip['verdict']}")
check("porcentaje de clipping reportado", m_clip["clipping_pct"] > 0.5, f"pct={m_clip['clipping_pct']:.2f}")

m_weak = _measure(voice_like(amp=0.008))
check(
    "nivel bajo clasificado como WEAK/VERY_LOW",
    m_weak["verdict"] in ("WEAK", "VERY_LOW"),
    f"verdict={m_weak['verdict']}",
)
check("nivel bajo trae recomendaciones", len(m_weak["recommendations"]) >= 2, f"n={len(m_weak['recommendations'])}")

m_sil = _measure(np.zeros(SR * 3, dtype=np.float32))
check("silencio digital detectado", m_sil["verdict"] == "SILENCIO", f"verdict={m_sil['verdict']}")
check("flag is_digital_silence", bool(m_sil.get("is_digital_silence")), f"m={m_sil.get('is_digital_silence')}")

print("\n--- 3. Reparacion: el pipeline elimina el zumbido sin romper el audio ---")
clean_voice = voice_like(6.0)
hummed = with_hum(clean_voice)
pipe = AudioPipeline("Clase Universitaria", fast_mode=True, use_vad=False)
steps = []
fixed = pipe.process(hummed, progress_callback=lambda s, t, n: steps.append((s, t, n)), vad=False)
check("pipeline reporta 9 etapas", len(steps) == 9, f"pasos={len(steps)}")
check("misma duracion tras procesar", len(fixed) == len(hummed), f"{len(fixed)} vs {len(hummed)}")
check("salida finita (sin NaN/inf)", bool(np.all(np.isfinite(fixed))), "hay valores no finitos")
check("sin recortes (pico <= 1.0)", float(np.max(np.abs(fixed))) <= 1.0, f"pico={np.max(np.abs(fixed)):.3f}")
check("zumbido eliminado por el filtro", not mt.detect_mains_hum(fixed, sr=SR), "sigue habiendo hum")
check(
    "voz conservada (RMS razonable)",
    0.05 <= float(np.sqrt(np.mean(fixed**2))) <= 0.5,
    f"rms={np.sqrt(np.mean(fixed**2)):.3f}",
)

print("\n--- 4. Integridad del ensamblado de transcripcion ---")


class _FakeSegment:
    def __init__(self, start, end, text):
        self.start, self.end, self.text = start, end, text


class _FakeModel:
    """Modelo whisper falso: un unico segmento por chunk, texto configurable."""

    TEXT = "la fotosintesis ocurre en los cloroplastos"
    CALLS = []

    def transcribe(self, audio, **kw):
        type(self).CALLS.append(len(audio))
        if kw.get("without_timestamps"):
            return iter([_FakeSegment(0.0, 2.0, self.TEXT)]), types.SimpleNamespace(language="es")
        return {"text": self.TEXT, "segments": [{"start": 0.0, "end": 2.0, "text": self.TEXT}]}

    def detect_language(self, mel):
        return {"es": 0.99}


def _engine(wav_path, text):
    _FakeModel.TEXT = text
    _FakeModel.CALLS.clear()
    eng = LocalWhisperEngine("tiny", backend="openai")
    eng.model = _FakeModel()
    eng.ready = True
    eng.model_name = "tiny"
    eng.language = "es"
    eng._resolve_model = lambda: wav_path
    eng._load_model_obj = staticmethod(lambda *a, **k: _FakeModel())
    return eng


tmp = tempfile.gettempdir()
wav_short = os.path.join(tmp, "ac_integrity_short.wav")
_write_wav(wav_short, voice_like(20.0))

msgs = []
eng = _engine(wav_short, "la fotosintesis ocurre en los cloroplastos")
res = eng.transcribe(wav_short, timestamps=True, progress_callback=lambda f, t, m: msgs.append(f))
segs = res.get("segments") or []
txt = (res.get("text") or "").strip()

check("audio corto: 1 chunk secuencial", res.get("chunks") == 1, f"chunks={res.get('chunks')}")
check("audio corto: texto no vacio", bool(txt), f"text='{txt}'")
check("audio corto: un segmento por chunk", len(segs) == res.get("chunks"), f"segs={len(segs)}")
check("progreso monotono", all(b >= a for a, b in zip(msgs, msgs[1:])), f"msgs={msgs}")
check("progreso llega al 100%", bool(msgs) and msgs[-1] >= res.get("chunks"), f"msgs={msgs}")
check("texto real no se marca como alucinacion", not res.get("hallucination"), f"res={res.get('hallucination_msg')}")

wav_long = os.path.join(tmp, "ac_integrity_long.wav")
_write_wav(wav_long, voice_like(70.0))
msgs = []
eng = _engine(wav_long, "los cloroplastos captan la energia luminosa")
res = eng.transcribe(wav_long, timestamps=True, progress_callback=lambda f, t, m: msgs.append(f))
segs = res.get("segments") or []
chunks = res.get("chunks") or 0
txt = (res.get("text") or "").strip()

check("audio largo: varios chunks", chunks >= 3, f"chunks={chunks}")
check("audio largo: un segmento por chunk (sin duplicar overlap)", len(segs) == chunks, f"segs={len(segs)}")
starts = [s["start"] for s in segs]
ends = [s["end"] for s in segs]
check("timestamps monotonos", all(a <= b for a, b in zip(starts, starts[1:])), f"starts={starts[:5]}")
check("timestamps dentro del audio", starts[0] >= 0.0 and max(ends) <= 70.0 + 1.0, f"max_end={max(ends):.1f}")
check("cada segmento empieza antes de terminar", all(s["start"] < s["end"] for s in segs), "start>=end")
check(
    "texto completo sin perdidas ni duplicados",
    txt.count("los cloroplastos captan la energia luminosa") == chunks,
    f"apariciones={txt.count('los cloroplastos captan la energia luminosa')} chunks={chunks}",
)
check("progreso monotono (paralelo)", all(b >= a for a, b in zip(msgs, msgs[1:])), f"msgs={msgs}")

print("\n--- 5. Silencio digital: no se inventan transcripciones ---")
wav_silence = os.path.join(tmp, "ac_integrity_silence.wav")
wavfile.write(wav_silence, SR, np.zeros(SR * 5, dtype=np.int16))
eng = _engine(wav_silence, "texto que no deberia aparecer")
res = eng.transcribe(wav_silence, timestamps=True)
check("silencio marcado", bool(res.get("silence")), f"res.keys={list(res)[:6]}")
check("texto vacio en silencio", (res.get("text") or "") == "", f"text='{res.get('text')}'")
check("el modelo NO fue invocado", len(_FakeModel.CALLS) == 0, f"llamadas={len(_FakeModel.CALLS)}")
check("aviso de silencio es legible", "SILENCIO DIGITAL" in (res.get("silence_msg") or ""), res.get("silence_msg"))

print("\n--- 6. Alucinacion de whisper detectada, voz real intacta ---")
wav_hall = os.path.join(tmp, "ac_integrity_hall.wav")
_write_wav(wav_hall, voice_like(8.0))
eng = _engine(wav_hall, "Thank you very much for watching this video")
res = eng.transcribe(wav_hall, timestamps=True)
check("frase alucinada marcada", bool(res.get("hallucination")), f"keys={list(res)[:8]}")
check("mensaje de alucinacion presente", bool(res.get("hallucination_msg")), "sin mensaje")
check("texto vacio no se marca", detect_hallucination("") is None)
check("texto real no se marca", detect_hallucination("la fotosintesis ocurre en los cloroplastos") is None)
check(
    "segmento repetido se marca",
    detect_hallucination("hola", [{"text": "hola"}, {"text": "hola"}]) is not None,
)

print("\n" + "=" * 60)
if failed:
    print(f"SIMULATED_INTEGRITY_FAIL ({passed} OK, {failed} fallos)")
    sys.exit(1)
print(f"SIMULATED_INTEGRITY_OK ({passed} checks)")
