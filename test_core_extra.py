#!/usr/bin/env python3
"""
test_core_extra.py — Cobertura de las ramas "duras" de audioclass_core.py
===============================================================================
Complementa test_core_units.py: cubre lo que aquel no toca (detección de RAM,
recomendación de motor, logging, DSP auxiliar, adaptación multi-proveedor y
exportación a Google Docs) sin red, sin claves de API y sin hardware de audio.

Ejecutar:
    python -m pytest test_core_extra.py -q
    python test_core_extra.py            # misma corrida vía pytest, con marca CORE_EXTRA_OK
"""

import os
import subprocess
import sys
import threading
import time
import types

import numpy as np
import pytest

import audioclass_core as ac

SR = ac.SAMPLE_RATE


# ── Helpers ────────────────────────────────────────────────────────────────


def _fake_requests(status=200, json_data=None, text="", raise_exc=None):
    """Módulo `requests` falso: ni red ni dependencias."""
    mod = types.SimpleNamespace()

    class _Resp:
        def __init__(self):
            self.status_code = status
            self.text = text

        def json(self):
            return json_data if json_data is not None else {}

    class _Timeout(Exception):
        pass

    class _ConnError(Exception):
        pass

    class _Exceptions:
        Timeout = _Timeout
        ConnectionError = _ConnError

    mod.exceptions = _Exceptions

    def _post(*a, **kw):
        if raise_exc:
            raise raise_exc
        return _Resp()

    def _get(*a, **kw):
        if raise_exc:
            raise raise_exc
        return _Resp()

    mod.post = _post
    mod.get = _get
    return mod


def _block_import(monkeypatch, prefix):
    """Hace que cualquier `import prefix...` lance ImportError."""
    real_import = __builtins__["__import__"] if isinstance(__builtins__, dict) else __builtins__.__import__

    def fake_import(name, *a, **kw):
        if name == prefix or name.startswith(prefix + "."):
            raise ImportError(f"bloqueado en test: {name}")
        return real_import(name, *a, **kw)

    monkeypatch.setattr("builtins.__import__", fake_import)


def _speech(seconds=1.0, freq=220.0, amp=0.3):
    t = np.linspace(0, seconds, int(SR * seconds), endpoint=False)
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float64)


# ── RAM: _free_ram_mb / _total_ram_mb ──────────────────────────────────────


def test_ram_linux_proc_meminfo():
    """En Linux ambas funciones leen /proc/meminfo y dan MB > 0."""
    free_ram = ac._free_ram_mb()
    total_ram = ac._total_ram_mb()
    if sys.platform.startswith("linux"):
        assert isinstance(total_ram, (int, float)) and total_ram > 0
        assert isinstance(free_ram, (int, float)) and free_ram > 0
        assert free_ram <= total_ram


def test_ram_darwin_estima_70_por_ciento(monkeypatch):
    """En macOS no hay RAM libre: se estima el 70% del total."""
    # En CI Linux, monkeypatch tanto platform como la ruta /proc/meminfo
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: b"17179869184\n")
    monkeypatch.setattr(ac.os.path, "exists", lambda *a, **kw: False)
    assert ac._total_ram_mb() == 17179869184 // (1024 * 1024)
    assert ac._free_ram_mb() == int((17179869184 // (1024 * 1024)) * 0.7)


def test_ram_devuelve_none_si_no_puede_medir(monkeypatch):
    """Sin /proc/meminfo y sin macOS, la medición no inventa números."""
    # En Linux, monkeypatch tanto sys.platform como os.path.exists para /proc/meminfo
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(ac.os.path, "exists", lambda *a, **kw: False)
    # También monkeypatch open para /proc/meminfo por si acaso
    monkeypatch.setattr("builtins.open", lambda *a, **kw: open(os.devnull))
    assert ac._free_ram_mb() is None
    assert ac._total_ram_mb() is None


# ── recommend_transcription_engine ─────────────────────────────────────────


def _fake_model_manager(monkeypatch, available, raise_exc=False):
    mod = types.ModuleType("services.model_manager")

    def _get():
        if raise_exc:
            raise RuntimeError("model manager caído")

        class _Mgr:
            def is_model_available(self, *a):
                return available

        return _Mgr()

    mod.get_default_model_manager = _get
    monkeypatch.setitem(sys.modules, "services.model_manager", mod)


def test_recommend_parakeet_con_hardware_potente(monkeypatch):
    monkeypatch.setattr(ac, "_total_ram_mb", lambda: 16000.0)
    monkeypatch.setattr(ac, "_free_ram_mb", lambda: 8000.0)
    _fake_model_manager(monkeypatch, True)
    rec = ac.recommend_transcription_engine()
    assert rec["engine"] == "parakeet"
    assert rec["model"] == "parakeet-tdt-0.6b-v3"
    assert "15.6 GB RAM" in rec["reason"]


def test_recommend_whisper_tiny_con_poca_ram(monkeypatch):
    monkeypatch.setattr(ac, "_total_ram_mb", lambda: 3500.0)
    monkeypatch.setattr(ac, "_free_ram_mb", lambda: 900.0)
    _fake_model_manager(monkeypatch, False)
    rec = ac.recommend_transcription_engine()
    assert (rec["engine"], rec["model"]) == ("local", "tiny")
    assert "3.4 GB RAM" in rec["reason"]


def test_recommend_whisper_base_equilibrado(monkeypatch):
    monkeypatch.setattr(ac, "_total_ram_mb", lambda: 8000.0)
    monkeypatch.setattr(ac, "_free_ram_mb", lambda: 1000.0)
    _fake_model_manager(monkeypatch, False)
    rec = ac.recommend_transcription_engine()
    assert rec["model"] == "base"
    assert "Parakeet INT8 disponible" not in rec["reason"]
    assert rec["ram_total_mb"] == 8000.0


def test_recommend_sin_medicion_no_revienta(monkeypatch):
    """Si el model manager falla y no hay carpeta local: sigue recomendando."""
    monkeypatch.setattr(ac, "_total_ram_mb", lambda: None)
    monkeypatch.setattr(ac, "_free_ram_mb", lambda: None)
    _fake_model_manager(monkeypatch, False, raise_exc=True)
    rec = ac.recommend_transcription_engine()
    assert rec["engine"] == "local"
    assert rec["model"] == "base"
    assert "RAM estándar" in rec["reason"]


# ── get_output_dir / logging ───────────────────────────────────────────────


def test_output_dir_se_cachea(monkeypatch, tmp_path):
    monkeypatch.setattr(ac, "_RESOLVED_OUTPUT_DIR", None)
    monkeypatch.setattr(ac.os.path, "expanduser", lambda p: str(tmp_path))
    first = ac.get_output_dir()
    assert first == str(tmp_path / "AudioClass_Recordings")
    assert ac.os.path.isdir(first)
    # Segunda llamada: sale de la caché sin tocar el sistema de ficheros.
    monkeypatch.setattr(ac.os, "makedirs", lambda *a, **kw: pytest.fail("no debe re-resolver"))
    assert ac.get_output_dir() == first


def test_logger_es_idempotente():
    primera = ac._setup_logger()
    segunda = ac._setup_logger()
    assert primera is segunda
    assert primera.name == "audioclass"


def test_log_info_y_log_exc_no_lanzan():
    ac.log_info("mensaje de prueba de test_core_extra")
    try:
        raise ValueError("excepcion de prueba")
    except ValueError:
        ac.log_exc("excepcion controlada en test")


# ── DSP auxiliar del pipeline ──────────────────────────────────────────────


def test_noise_gate_atenua_solo_lo_bajo_el_umbral():
    audio = np.array([0.0001, 0.5, -0.0002, -0.4], dtype=np.float64)
    out = ac.AudioPipeline()._noise_gate(audio, 0.001)
    assert out[1] == pytest.approx(0.5)
    assert out[3] == pytest.approx(-0.4)
    assert abs(out[0]) < abs(audio[0])
    assert abs(out[2]) < abs(audio[2])


def test_comp_band_no_toca_lo_que_esta_bajo_el_umbral():
    audio = np.full(100, 0.01, dtype=np.float64)
    out = ac.AudioPipeline()._comp_band(audio, th=0.2, ratio=2.5)
    assert np.array_equal(out, audio)


def test_comp_band_comprime_y_normaliza_sobre_el_umbral():
    audio = np.array([0.0, 0.5, -0.5, 0.9], dtype=np.float64)
    out = ac.AudioPipeline()._comp_band(audio, th=0.2, ratio=2.5)
    assert np.all(np.abs(out) <= 1.0)
    assert abs(out[1]) == pytest.approx(abs(out[2]))
    assert abs(out[0]) == pytest.approx(0.0)


def test_deesser_y_eq_preservan_longitud_y_estabilidad():
    pipe = ac.AudioPipeline()
    audio = _speech(0.3, freq=7000)
    out = pipe._deesser(audio, 7500, -2.0)
    assert out.shape == audio.shape
    assert np.all(np.isfinite(out))
    eq = pipe._eq(audio, 2500, 2.5, Q=2.2)
    assert eq.shape == audio.shape
    assert np.all(np.isfinite(eq))


def test_multiband_comp_devuelve_tres_bandas_sumadas():
    pipe = ac.AudioPipeline()
    audio = _speech(0.5)
    out = pipe._multiband_comp(audio)
    assert out.shape == audio.shape
    assert np.all(np.isfinite(out))


def test_remove_silences_recorta_pausas_largas():
    pipe = ac.AudioPipeline()
    audio = np.concatenate([_speech(0.5), np.zeros(int(SR * 1.0)), _speech(0.5)])
    out = pipe._remove_silences(audio, silence_threshold=0.01)
    assert 0 < len(out) < len(audio)
    assert np.max(np.abs(out)) > 0


def test_agc_vad_limiter_respeta_el_limitador():
    pipe = ac.AudioPipeline(use_vad=False)
    audio = _speech(0.4, amp=0.9)
    out = pipe._agc_vad_limiter(audio)
    assert out.shape == audio.shape
    assert np.max(np.abs(out)) <= pipe.p["limiter"] + 1e-9


def test_process_con_vad_reduce_el_silencio():
    pipe = ac.AudioPipeline(fast_mode=True)
    audio = np.concatenate([np.zeros(int(SR * 0.5)), _speech(0.5, amp=0.5), np.zeros(int(SR * 0.5))])
    out = pipe.process(audio, vad=True)
    assert out.dtype == np.float32
    assert len(out) > 0
    assert np.abs(out).max() > 0


def test_process_audio_vacio_devuelve_vacio():
    out = ac.AudioPipeline(fast_mode=True).process(np.zeros(0, dtype=np.float32))
    assert out.dtype == np.float32
    assert len(out) == 0


def test_remove_silences_sin_segmentos_devuelve_el_audio(monkeypatch):
    pipe = ac.AudioPipeline()
    audio = _speech(0.2)
    # Umbral imposible: ninguna trama se conserva -> no hay segmentos.
    out = pipe._remove_silences(audio, silence_threshold=10.0)
    assert np.array_equal(out, audio)


# ── Motores de transcripción: piezas sin modelo ────────────────────────────


def test_bundle_ct2_root_es_none_sin_frozen():
    assert ac.LocalWhisperEngine._bundle_ct2_root() is None


@pytest.mark.parametrize("forzado", ["openai", "faster"])
def test_pick_backend_respeta_el_forzado(forzado):
    assert ac.LocalWhisperEngine()._pick_backend(forzado) == forzado


def test_cache_de_modelos_roundtrip_y_tope_global():
    eng = ac.LocalWhisperEngine()
    eng._cache_put("tiny", "modelo-tiny")
    assert eng._cache_get("tiny") == "modelo-tiny"
    assert eng._cache_get("tiny") is None
    for i in range(ac._MODEL_CACHE_MAX + 3):
        eng._cache_put(f"ruta{i}", f"m{i}")
    total = sum(len(v) for v in eng._model_cache.values())
    assert total <= ac._MODEL_CACHE_MAX


def test_unload_limpia_modelo_y_cache():
    eng = ac.LocalWhisperEngine()
    eng._cache_put("base", "m")
    eng.model = object()
    eng.ready = True
    eng.unload()
    assert eng.model is None
    assert eng.ready is False
    assert eng.unloaded_idle is True
    assert eng._model_cache == {}


def test_resolve_model_avisa_del_fallback(monkeypatch):
    fake = types.ModuleType("services.model_manager")

    class _Mgr:
        def resolve_model_path(self, *a, **kw):
            return "/tmp/modelos/base.pt"

    fake.get_default_model_manager = lambda: _Mgr()
    monkeypatch.setitem(sys.modules, "services.model_manager", fake)
    eng = ac.LocalWhisperEngine(model_name="small", backend="openai")
    ruta = eng._resolve_model()
    assert ruta == "/tmp/modelos/base.pt"
    assert eng.model_name == "base"
    assert "small" in eng.model_fallback


def test_resolve_model_sin_ruta_devuelve_el_nombre(monkeypatch):
    fake = types.ModuleType("services.model_manager")

    class _Mgr:
        def resolve_model_path(self, *a, **kw):
            return None

    fake.get_default_model_manager = lambda: _Mgr()
    monkeypatch.setitem(sys.modules, "services.model_manager", fake)
    eng = ac.LocalWhisperEngine(model_name="tiny", backend="openai")
    assert eng._resolve_model() == "tiny"
    assert eng.model_fallback is None


def test_cloud_engine_normaliza_url_y_sin_url():
    assert ac.CloudColabEngine("https://colab.example/").url == "https://colab.example"
    ok, msg = ac.CloudColabEngine().test_connection()
    assert ok is False and "Sin URL" in msg


def test_cloud_engine_test_connection_ok_y_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "requests", _fake_requests(200, {"model": "large", "device": "cuda"}))
    ok, msg = ac.CloudColabEngine("https://colab.example", api_key="k").test_connection()
    assert ok is True and "large" in msg and "cuda" in msg

    monkeypatch.setitem(sys.modules, "requests", _fake_requests(503, {}))
    ok, msg = ac.CloudColabEngine("https://colab.example").test_connection()
    assert ok is False and "503" in msg


def test_cloud_engine_unload_no_hace_nada_visible():
    eng = ac.CloudColabEngine("https://colab.example")
    eng.connected = True
    eng.unload()
    assert eng.connected is False


# ── Adaptación: alias, cabeceras y errores de cada proveedor ───────────────


def test_alias_de_modelos_por_proveedor():
    assert ac.GeminiAdaptationEngine(model="flash")._model_name() == "gemini-2.0-flash"
    assert ac.GeminiAdaptationEngine(model="pro")._model_name() == "gemini-2.5-pro"
    assert ac.GeminiAdaptationEngine(model="otro")._model_name() == "gemini-2.0-flash"
    assert ac.OpenAIAdaptationEngine(model="gpt4o")._model_name() == "gpt-4o"
    assert ac.OpenAIAdaptationEngine(model="otro")._model_name() == "gpt-4o-mini"
    assert ac.DeepSeekAdaptationEngine(model="r1")._model_name() == "deepseek-reasoner"
    assert ac.GroqAdaptationEngine(model="llama-8b")._model_name() == "llama-3.1-8b-instant"
    assert ac.OllamaAdaptationEngine(model="qwen3")._model_name() == "qwen3"


def test_ollama_normaliza_host_url():
    assert ac.OllamaAdaptationEngine("http://localhost:11434/").host_url == "http://localhost:11434"
    assert ac.OllamaAdaptationEngine("").host_url == "http://localhost:11434"


def test_build_adaptation_engine_elige_proveedor():
    assert isinstance(ac.build_adaptation_engine("openai"), ac.OpenAIAdaptationEngine)
    assert isinstance(ac.build_adaptation_engine("ollama"), ac.OllamaAdaptationEngine)
    assert isinstance(ac.build_adaptation_engine("deepseek"), ac.DeepSeekAdaptationEngine)
    assert isinstance(ac.build_adaptation_engine("groq"), ac.GroqAdaptationEngine)
    assert isinstance(ac.build_adaptation_engine("desconocido"), ac.GeminiAdaptationEngine)


def test_gemini_call_traduce_la_respuesta(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "requests", _fake_requests(200, {"candidates": [{"content": {"parts": [{"text": " ok "}]}}]})
    )
    assert ac.GeminiAdaptationEngine("k")._call("hola", 10, 0.1) == {"text": " ok "}


def test_gemini_call_reporta_http_y_sin_candidatos(monkeypatch):
    monkeypatch.setitem(sys.modules, "requests", _fake_requests(400, {}, text="bad request"))
    res = ac.GeminiAdaptationEngine("k")._call("hola", 10, 0.1)
    assert "HTTP 400" in res["error"]
    monkeypatch.setitem(sys.modules, "requests", _fake_requests(200, {"candidates": []}))
    res = ac.GeminiAdaptationEngine("k")._call("hola", 10, 0.1)
    assert "no generó respuesta" in res["error"]


def test_gemini_call_ante_excepcion_de_red(monkeypatch):
    monkeypatch.setitem(sys.modules, "requests", _fake_requests(raise_exc=OSError("sin red")))
    res = ac.GeminiAdaptationEngine("k")._call("hola", 10, 0.1)
    assert "sin red" in res["error"]


def test_openai_call_ok_y_error(monkeypatch):
    payload = {"choices": [{"message": {"content": "texto"}}]}
    monkeypatch.setitem(sys.modules, "requests", _fake_requests(200, payload))
    assert ac.OpenAIAdaptationEngine("k")._call("p", 10, 0.2) == {"text": "texto"}

    monkeypatch.setitem(sys.modules, "requests", _fake_requests(401, {"error": {"message": "bad key"}}))
    res = ac.OpenAIAdaptationEngine("k")._call("p", 10, 0.2)
    assert "bad key" in res["error"]

    monkeypatch.setitem(sys.modules, "requests", _fake_requests(200, {"choices": []}))
    res = ac.OpenAIAdaptationEngine("k")._call("p", 10, 0.2)
    assert "no generó respuesta" in res["error"]


def test_ollama_call_formato_nativo_y_compatible_openai(monkeypatch):
    monkeypatch.setitem(sys.modules, "requests", _fake_requests(200, {"response": "local"}))
    assert ac.OllamaAdaptationEngine()._call("p", 10, 0.2) == {"text": "local"}

    payload = {"choices": [{"message": {"content": "v1"}}]}
    monkeypatch.setitem(sys.modules, "requests", _fake_requests(200, payload))
    assert ac.OllamaAdaptationEngine("http://localhost:8000/v1")._call("p", 10, 0.2) == {"text": "v1"}

    monkeypatch.setitem(sys.modules, "requests", _fake_requests(200, {"response": ""}))
    res = ac.OllamaAdaptationEngine()._call("p", 10, 0.2)
    assert "no generó respuesta" in res["error"]


def test_test_key_sin_clave_en_cada_proveedor():
    for engine in (
        ac.GeminiAdaptationEngine(""),
        ac.OpenAIAdaptationEngine(""),
        ac.DeepSeekAdaptationEngine(""),
        ac.GroqAdaptationEngine(""),
    ):
        ok, msg = engine.test_key()
        assert ok is False and "no configurada" in msg.lower()


def test_gemini_test_key_ok(monkeypatch):
    monkeypatch.setitem(sys.modules, "requests", _fake_requests(200, {}))
    ok, msg = ac.GeminiAdaptationEngine("clave-larga-de-prueba").test_key()
    assert ok is True and "válida" in msg


@pytest.mark.parametrize(
    "status,esperado",
    [
        (403, "Permiso denegado"),
        (401, "401"),
        (404, "Modelo no encontrado"),
        (429, "cuota"),
        (500, "servidor"),
    ],
)
def test_gemini_test_key_traduce_errores_http(monkeypatch, status, esperado):
    monkeypatch.setitem(sys.modules, "requests", _fake_requests(status, {"error": {"message": "x", "status": ""}}))
    ok, msg = ac.GeminiAdaptationEngine("clave-larga-de-prueba").test_key()
    assert ok is False and esperado in msg


def test_gemini_test_key_detecta_clave_invalida(monkeypatch):
    body = {"error": {"message": "API key not valid", "status": "INVALID_ARGUMENT"}}
    monkeypatch.setitem(sys.modules, "requests", _fake_requests(400, body))
    ok, msg = ac.GeminiAdaptationEngine("clave-larga-de-prueba").test_key()
    assert ok is False and "API Key inválida" in msg


@pytest.mark.parametrize("exc", ["timeout", "conexion"])
def test_gemini_test_key_errores_de_red(monkeypatch, exc):
    fake = _fake_requests()
    lanzar = fake.exceptions.Timeout() if exc == "timeout" else fake.exceptions.ConnectionError()
    fake.post = lambda *a, **kw: (_ for _ in ()).throw(lanzar)
    monkeypatch.setitem(sys.modules, "requests", fake)
    ok, msg = ac.GeminiAdaptationEngine("clave-larga-de-prueba").test_key()
    assert ok is False
    assert ("Tiempo de espera" in msg) if exc == "timeout" else ("conectar" in msg)


def test_ollama_test_key_servidor_arrancado_y_caido(monkeypatch):
    monkeypatch.setitem(sys.modules, "requests", _fake_requests(200, {}))
    ok, msg = ac.OllamaAdaptationEngine().test_key()
    assert ok is True and "detectado" in msg

    monkeypatch.setitem(sys.modules, "requests", _fake_requests(404, {}))
    ok, msg = ac.OllamaAdaptationEngine().test_key()
    assert ok is False and "404" in msg

    fake = _fake_requests()
    fake.get = lambda *a, **kw: (_ for _ in ()).throw(fake.exceptions.ConnectionError())
    monkeypatch.setitem(sys.modules, "requests", fake)
    ok, msg = ac.OllamaAdaptationEngine().test_key()
    assert ok is False and "Ollama" in msg


def test_openai_test_key_traduce_errores(monkeypatch):
    monkeypatch.setitem(sys.modules, "requests", _fake_requests(200, {}))
    assert ac.OpenAIAdaptationEngine("clave-larga-de-prueba").test_key()[0] is True

    for status, esperado in ((401, "401"), (403, "Permiso denegado"), (429, "cuota"), (502, "servidor")):
        monkeypatch.setitem(sys.modules, "requests", _fake_requests(status, {"error": {"message": "x"}}))
        ok, msg = ac.OpenAIAdaptationEngine("clave-larga-de-prueba").test_key()
        assert ok is False and esperado in msg


# ── adapt(): segmentación map-reduce ───────────────────────────────────────


def test_adapt_texto_corto_llama_una_vez():
    eng = ac.GeminiAdaptationEngine("k")
    llamadas = []
    eng._call = lambda prompt, mt, temp, timeout=120: llamadas.append(prompt) or {"text": "resultado"}
    pasos = []
    res = eng.adapt("transcripcion breve", "Resumen Ejecutivo", lambda a, b, m: pasos.append((a, b, m)))
    assert res["text"] == "resultado"
    assert res["template"] == "Resumen Ejecutivo"
    assert res["provider"] == "Gemini"
    assert len(llamadas) == 1 and "transcripcion breve" in llamadas[0]
    assert pasos[-1] == (3, 3, "¡Listo!")


def test_adapt_texto_largo_segmenta_y_reduce():
    eng = ac.GeminiAdaptationEngine("k")
    prompts = []
    eng._call = lambda prompt, mt, temp, timeout=120: prompts.append(prompt) or {"text": "parcial"}
    res = eng.adapt("x" * 31000, "Resumen Ejecutivo")
    assert res["text"] == "parcial"
    # 3 chunks (15000 x3) + 1 llamada de síntesis final
    assert len(prompts) == 4
    assert "parcial\n\nparcial" in prompts[-1]


def test_adapt_academico_usa_prompt_reducido_por_fragmento():
    eng = ac.GeminiAdaptationEngine("k")
    prompts = []
    eng._call = lambda prompt, mt, temp, timeout=120: prompts.append(prompt) or {"text": "p"}
    eng.adapt("y" * 25000, "Análisis Académico Profundo")
    assert "FRAGMENTO 1/3" in prompts[0]
    assert "EXTRACCIONES PARCIALES" in prompts[-1]


def test_adapt_propaga_el_error_del_chunk():
    eng = ac.GeminiAdaptationEngine("k")
    respuestas = iter([{"text": "ok"}, {"error": "429"}])
    eng._call = lambda prompt, mt, temp, timeout=120: next(respuestas)
    res = eng.adapt("z" * 31000, "Resumen Ejecutivo")
    assert "Error en chunk 2" in res["error"]


# ── GoogleDocsExporter ─────────────────────────────────────────────────────


def test_gdocs_sin_credenciales(tmp_path):
    exp = ac.GoogleDocsExporter(creds_path="", token_path=str(tmp_path / "token.json"))
    assert exp.is_configured() is False
    ok, msg = exp.test_connection()
    assert ok is False and "Sin credenciales" in msg
    assert "No conectado" in exp.export("Titulo", "texto")["error"]
    assert exp.connect() is False
    assert "client_secret" in exp.error


def test_gdocs_configurado_pero_sin_autorizar(tmp_path):
    client = tmp_path / "client_secret.json"
    client.write_text("{}", encoding="utf-8")
    exp = ac.GoogleDocsExporter(creds_path=str(client), token_path=str(tmp_path / "token.json"))
    assert exp.is_configured() is True
    ok, msg = exp.test_connection()
    assert ok is False and "Sin autorizar" in msg
    assert "No conectado" in exp.export("Titulo", "texto")["error"]


def test_gdocs_sin_librerias_de_google(tmp_path, monkeypatch):
    _block_import(monkeypatch, "google")
    client = tmp_path / "c.json"
    client.write_text("{}", encoding="utf-8")
    exp = ac.GoogleDocsExporter(creds_path=str(client), token_path=str(tmp_path / "t.json"))
    assert exp._load_creds() is None
    assert "Faltan librerías" in exp.error
    assert exp.connect() is False
    assert "Faltan librerías" in exp.error


def test_gdocs_save_token_ignora_errores_de_escritura(tmp_path):
    exp = ac.GoogleDocsExporter(token_path=str(tmp_path / "no" / "existe" / "t.json"))
    exp._save_token(types.SimpleNamespace(to_json=lambda: "{}"))  # no debe lanzar
    assert not (tmp_path / "no").exists()


def test_gdocs_save_token_escribe_el_json(tmp_path):
    destino = tmp_path / "token.json"
    exp = ac.GoogleDocsExporter(token_path=str(destino))
    exp._save_token(types.SimpleNamespace(to_json=lambda: '{"ok": true}'))
    assert destino.read_text(encoding="utf-8") == '{"ok": true}'


# ── transcribe(): cancelación, silencio, camino secuencial y backend ────────
# Nada de esto carga un modelo real: el motor se construye con un doble que
# implementa la interfaz de whisper (faster-whisper devuelve (segmentos, info),
# openai-whisper devuelve el dict de siempre).


class _Segmento:
    def __init__(self, text, start=0.0, end=1.0):
        self.text = text
        self.start = start
        self.end = end


class _Info:
    language = "es"


class _ModeloWhisper:
    """Doble de openai-whisper: respuestas encoladas o texto por defecto."""

    def __init__(self, respuestas=None):
        self.calls = []
        self.respuestas = list(respuestas or [])

    def transcribe(self, audio, **kwargs):
        self.calls.append(kwargs)
        if self.respuestas:
            respuesta = self.respuestas.pop(0)
            if isinstance(respuesta, Exception):
                raise respuesta
            return respuesta
        return {"text": "texto de clase", "segments": [{"start": 0.0, "end": 1.0, "text": "texto de clase"}]}

    def detect_language(self, mel):  # usado por el modo auto del backend openai
        return {"es": 0.9, "en": 0.1}


class _ModeloFaster:
    """Doble de faster-whisper: (segmentos, info) en vez de un dict."""

    def __init__(self, falla_con_vad=False):
        self.calls = []
        self.falla_con_vad = falla_con_vad

    def transcribe(self, audio, **kwargs):
        self.calls.append(kwargs)
        if self.falla_con_vad and kwargs.get("vad_filter"):
            raise RuntimeError("onnxruntime no puede con este audio")
        return [_Segmento(" hola clase ", 0.5, 2.5)], _Info()


def _wav(tmp_path, data, sr=SR):
    ruta = tmp_path / "audio.wav"
    ac.wavfile.write(str(ruta), sr, data)
    return str(ruta)


def _motor(backend="openai", modelo=None, language="es"):
    eng = ac.LocalWhisperEngine(model_name="tiny", language=language, backend=backend)
    eng.model = modelo if modelo is not None else _ModeloWhisper()
    return eng


def test_transcribe_cancelado_antes_de_arrancar(tmp_path):
    cancel = threading.Event()
    cancel.set()
    eng = _motor()
    assert eng.transcribe(_wav(tmp_path, _speech(1.0).astype(np.float32)), cancel_event=cancel) == {"cancelled": True}
    assert eng.model.calls == []


def test_transcribe_detecta_silencio_digital(tmp_path):
    eng = _motor()
    res = eng.transcribe(_wav(tmp_path, np.zeros(SR * 2, dtype=np.int16)))
    assert res["silence"] is True
    assert res["text"] == "" and res["segments"] == [] and res["chunks"] == 0
    assert "SILENCIO DIGITAL" in res["silence_msg"]
    assert eng.model.calls == [], "no debe transcribir silencio digital"


def test_transcribe_convierte_int32_y_estereo(tmp_path):
    audio = np.stack([np.zeros(SR, dtype=np.int32), np.zeros(SR, dtype=np.int32)], axis=1)
    eng = _motor()
    # check_silence=False: aquí solo se comprueba el camino de conversión.
    res = eng.transcribe(_wav(tmp_path, audio), check_silence=False)
    assert res["chunks"] == 1
    assert eng.model.calls[0]["language"] == "es"


def test_transcribe_secuencial_openai_usa_prompt_academico(tmp_path):
    modelo = _ModeloWhisper()
    eng = _motor(modelo=modelo)
    res = eng.transcribe(_wav(tmp_path, _speech(2.0).astype(np.float32)))
    assert res["text"] == "texto de clase"
    assert (res["chunks"], res["workers"], res["language"], res["backend"]) == (1, 1, "es", "openai")
    assert res["chunks_omitidos"] == 0
    assert "hallucination" not in res
    assert modelo.calls[0]["initial_prompt"].startswith("Esta es una transcripción de una clase universitaria")
    assert modelo.calls[0]["condition_on_previous_text"] is True


def test_transcribe_multi_chunk_secuencial_ajusta_timestamps(tmp_path, monkeypatch):
    # cores=1 fuerza el camino secuencial aunque haya varios chunks.
    monkeypatch.setattr(ac.os, "cpu_count", lambda: 2)
    psutil = sys.modules.get("psutil")
    if psutil is not None:
        monkeypatch.setattr(psutil, "cpu_count", lambda *a, **kw: 2)
    modelo = _ModeloWhisper(
        [
            {
                "text": "uno",
                "segments": [{"start": 0.0, "end": 5.0, "text": "uno"}, {"start": 29.0, "end": 30.0, "text": "cola"}],
            },
            {"text": "dos", "segments": [{"start": 1.0, "end": 3.0, "text": "dos"}]},
        ]
    )
    eng = _motor(modelo=modelo)
    progreso, parciales = [], []
    res = eng.transcribe(
        _wav(tmp_path, _speech(40.0).astype(np.float32)),
        timestamps=True,
        progress_callback=lambda paso, total, msg: progreso.append(msg),
        partial_callback=parciales.append,
    )
    assert res["chunks"] == 2 and res["workers"] == 1
    assert res["text"] == "uno dos"
    # El segmento de 29s cae en el solape del primer chunk: se descarta y se
    # queda el del chunk 2, ya desplazado 28s.
    assert [(s["text"], round(s["start"], 1)) for s in res["segments"]] == [("uno", 0.0), ("dos", 29.0)]
    assert parciales == ["uno", "uno dos"]
    assert progreso[-1] == "Chunk 2/2 listo"


def test_transcribe_backend_faster_reintenta_sin_vad(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "onnxruntime", types.ModuleType("onnxruntime"))
    modelo = _ModeloFaster(falla_con_vad=True)
    eng = _motor(backend="faster", modelo=modelo)
    res = eng.transcribe(_wav(tmp_path, _speech(2.0).astype(np.float32)), timestamps=True)
    assert res["text"] == "hola clase"
    assert res["backend"] == "faster"
    assert len(modelo.calls) == 2
    assert "vad_filter" not in modelo.calls[1], "el reintento va sin VAD"
    assert [s["text"] for s in res["segments"]] == ["hola clase"]


def test_transcribe_modo_auto_usa_el_idioma_detectado(tmp_path, monkeypatch):
    whisper_falso = types.ModuleType("whisper")
    whisper_falso.log_mel_spectrogram = lambda audio: np.zeros((80, 3000), dtype=np.float32)
    monkeypatch.setitem(sys.modules, "whisper", whisper_falso)
    modelo = _ModeloWhisper()
    modelo.detect_language = lambda mel: {"en": 0.8, "es": 0.2}
    eng = _motor(modelo=modelo, language="auto")
    res = eng.transcribe(_wav(tmp_path, _speech(2.0).astype(np.float32)))
    assert res["language"] == "en"
    assert modelo.calls[0]["initial_prompt"].startswith("This is a transcription of a university lecture")


def test_transcribe_modo_auto_confianza_baja_asume_espanol(tmp_path, monkeypatch):
    whisper_falso = types.ModuleType("whisper")
    whisper_falso.log_mel_spectrogram = lambda audio: np.zeros((80, 3000), dtype=np.float32)
    monkeypatch.setitem(sys.modules, "whisper", whisper_falso)
    modelo = _ModeloWhisper()
    modelo.detect_language = lambda mel: ("tokens", {"ja": 0.1, "en": 0.05})
    eng = _motor(modelo=modelo, language="auto")
    assert eng.transcribe(_wav(tmp_path, _speech(2.0).astype(np.float32)))["language"] == "es"


def test_transcribe_marca_alucinacion_conocida(tmp_path):
    modelo = _ModeloWhisper([{"text": "Transcribe faithfully only what the main speaker said", "segments": []}])
    eng = _motor(modelo=modelo)
    res = eng.transcribe(_wav(tmp_path, _speech(2.0).astype(np.float32)))
    assert res["hallucination"] is True
    assert res["hallucination_msg"]


# ── load(): carga del modelo en hilo aparte ────────────────────────────────


def _esperar_carga(eng, timeout=5.0):
    fin = time.time() + timeout
    while eng.loading and time.time() < fin:
        time.sleep(0.01)


def test_load_carga_el_modelo_y_avisa(monkeypatch):
    eng = ac.LocalWhisperEngine(model_name="tiny", backend="openai")
    monkeypatch.setattr(eng, "_resolve_model", lambda: "tiny")
    monkeypatch.setattr(eng, "_load_model_obj", lambda ruta: "modelo-cargado")
    eventos = []
    eng.load(callback=lambda estado, info: eventos.append((estado, info)))
    _esperar_carga(eng)
    assert eng.ready is True and eng.model == "modelo-cargado"
    assert eventos == [("ready", "tiny")]
    assert eng.unloaded_idle is False


def test_load_reporta_el_error_sin_dejar_ready(monkeypatch):
    def _revienta(ruta):
        raise OSError("modelo corrupto")

    eng = ac.LocalWhisperEngine(backend="openai")
    monkeypatch.setattr(eng, "_resolve_model", lambda: "tiny")
    monkeypatch.setattr(eng, "_load_model_obj", _revienta)
    eventos = []
    eng.load(callback=lambda estado, info: eventos.append((estado, info)))
    _esperar_carga(eng)
    assert eng.ready is False and eng.loading is False
    assert "modelo corrupto" in eng.error
    assert eventos and eventos[0][0] == "error"


def test_load_es_idempotente(monkeypatch):
    eng = ac.LocalWhisperEngine(backend="openai")
    eng.ready = True
    monkeypatch.setattr(eng, "_load_model_obj", lambda ruta: pytest.fail("no debe recargar"))
    eng.load()
    assert eng.loading is False


def main():
    """Modo script: lo consume run_ci_suite.py igual que al resto de la suite.

    Ejecuta con pytest (no hay lista duplicada de tests que se pueda quedar
    desactualizada) e imprime la marca que el driver espera.
    """
    print("test_core_extra.py — cobertura de las ramas duras de audioclass_core.py\n")
    try:
        import pytest as _pytest
    except ImportError:
        print("CORE_EXTRA_FAIL (pytest no instalado)")
        return 1
    rc = int(_pytest.main([os.path.abspath(__file__), "-q"]))
    print("CORE_EXTRA_OK" if rc == 0 else f"CORE_EXTRA_FAIL (rc={rc})")
    return 0 if rc == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
