"""test_refactored_modules.py — Tests para los modulos extraidos del monolito.

Valida export_utils, recording_engine y transcription_engines sin
dependencias de GUI.

Patron de exito: REFACTORED_OK
"""

import os
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

passed = 0
failed = 0


def check(name, cond, msg=""):
    global passed, failed
    if cond:
        print(f"  OK   {name}")
        passed += 1
    else:
        print(f"  FAIL {name}: {msg}")
        failed += 1


def test_export_utils():
    print("\n=== export_utils ===")
    from export_utils import docx_heading, docx_paragraph, export_lines, fmt_timestamp, parse_adapt_sections

    # fmt_timestamp
    check("fmt_ts 0", fmt_timestamp(0) == "00:00")
    check("fmt_ts 65", fmt_timestamp(65) == "01:05")
    check("fmt_ts None", fmt_timestamp(None) == "00:00")
    check("fmt_ts 3661", fmt_timestamp(3661) == "61:01")

    # export_lines sin segmentos
    has_ts, lines = export_lines("Hola mundo\nLinea dos")
    check("export_lines no ts", not has_ts)
    check("export_lines 2 lineas", len(lines) == 2)

    # export_lines con segmentos
    segs = [{"start": 0, "end": 5, "text": "Hola"}, {"start": 5, "end": 10, "text": "Mundo"}]
    has_ts, lines = export_lines("Hola Mundo", last_segments=segs)
    check("export_lines con ts", has_ts)
    check("export_lines 2 segs", len(lines) == 2)
    check("export_lines ts val", lines[0][2] == "Hola")

    # export_lines texto vacio
    has_ts, lines = export_lines("")
    check("export_lines vacio", len(lines) >= 1)

    # docx_paragraph
    p = docx_paragraph("Test")
    check("docx_p tiene w:p", "<w:p>" in p)
    check("docx_p tiene texto", "Test" in p)
    h = docx_heading("Titulo")
    check("docx_heading negrita", "<w:b/>" in h)
    check("docx_heading color", "0A1F44" in h)

    # parse_adapt_sections
    txt = "**Resumen Ejecutivo:** La clase explica X\n**Tesis Central:** Y es importante"
    sections = parse_adapt_sections(txt)
    check("parse_adapt 2 secciones", len(sections) == 2)
    check("parse_adapt labels", sections[0][0] == "Resumen Ejecutivo")

    # parse_adapt sin encabezados
    txt2 = "Texto sin encabezados conocidos."
    sections2 = parse_adapt_sections(txt2)
    check("parse_adapt fallback", len(sections2) == 1)


def test_transcription_engines():
    print("\n=== transcription_engines ===")
    from transcription_engines import TRANSCRIPTION_ENGINES, get_available_engines, select_engine

    # Registro: solo local/parakeet/cloud son motores de voz reales.
    check("engines >= 4", len(TRANSCRIPTION_ENGINES) >= 4)
    check("engines tiene local", "local" in TRANSCRIPTION_ENGINES)
    check("engines tiene parakeet", "parakeet" in TRANSCRIPTION_ENGINES)
    check("engines tiene colab", "colab" in TRANSCRIPTION_ENGINES)
    check(
        "gemini es solo adaptacion",
        TRANSCRIPTION_ENGINES["gemini"].kind == "adaptation",
    )
    check(
        "openai es solo adaptacion",
        TRANSCRIPTION_ENGINES["openai"].kind == "adaptation",
    )

    # select_engine local
    cfg = {"mode": "local"}
    key, eng = select_engine(cfg)
    check("select local", key == "local")
    cfg = {"transcription_mode": "local"}
    check("select local (clave actual)", select_engine(cfg)[0] == "local")

    # select_engine NUNCA devuelve proveedores de analisis como motor de voz
    cfg = {"mode": "gemini", "gemini_api_key": "test123"}
    key, eng = select_engine(cfg)
    check("select gemini rechazado", key is None and eng is None)
    cfg = {"mode": "openai", "openai_api_key": "sk-test"}
    key, eng = select_engine(cfg)
    check("select openai rechazado", key is None and eng is None)

    # cloud sin URL no esta disponible; con URL selecciona el motor colab
    check("cloud sin URL", select_engine({"mode": "cloud"})[0] is None)
    check(
        "cloud con URL",
        select_engine({"mode": "cloud", "colab_url": "http://x"})[0] == "colab",
    )

    # get_available_engines excluye adaptacion por defecto
    cfg = {"mode": "local", "gemini_api_key": "key"}
    engines = get_available_engines(cfg)
    check("available >= 4 motores de voz", len(engines) >= 4)
    check("sin proveedores de analisis", all(e[0] not in ("gemini", "openai") for e in engines))
    local_avail = [e for e in engines if e[0] == "local"][0]
    check("local available", local_avail[2] is True)
    all_engines = get_available_engines(cfg, include_adaptation=True)
    gemini_avail = [e for e in all_engines if e[0] == "gemini"][0]
    check("gemini available (adaptacion)", gemini_avail[2] is True)


def test_recording_engine():
    print("\n=== recording_engine ===")
    from recording_engine import CHANNELS, SAMPLE_RATE, RecordingMixin, mic_device_id_for

    # mic_device_id_for
    check("mic_device int", mic_device_id_for({"mic_device": 3}) == 3)
    check("mic_device str name resolves", mic_device_id_for({"mic_device": "default"}) is not None)
    check("mic_device None", mic_device_for_none())
    check("mic_device empty", mic_device_id_for({}) is None)

    # Constants
    check("sample_rate 16k", SAMPLE_RATE == 16000)
    check("channels 1", CHANNELS == 1)

    # Mixin exists
    check("RecordingMixin existe", hasattr(RecordingMixin, "begin_recording"))
    check("RecordingMixin stoprec", hasattr(RecordingMixin, "stoprec"))
    check("RecordingMixin recloop", hasattr(RecordingMixin, "recloop"))


def mic_device_for_none():
    from recording_engine import mic_device_id_for

    return mic_device_id_for(None) is None


def main():
    test_export_utils()
    test_transcription_engines()
    test_recording_engine()

    global passed, failed
    total = passed + failed
    if failed == 0:
        print(f"\nREFACTORED_OK ({passed}/{total})")
    else:
        print(f"\nREFACTORED_FAIL ({passed}/{total}, {failed} fallos)")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
