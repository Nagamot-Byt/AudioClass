"""test_theme_export_utils.py — Tests pytest de theme.py y export_utils.py.

A diferencia de test_refactored_modules.py (un script con check()), aquí cada
comprobación es un assert que pytest recoge y ejecuta como test propio: es la
cobertura que faltaba para poder devolver el umbral de CI por encima del 70%.

Ningún test necesita GUI, red ni audio: las familias de fuentes, darkdetect,
subprocess, threading y winreg se simulan con monkeypatch.
"""

import platform
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import export_utils
import theme

# ── export_utils: timestamps ──────────────────────────────────────────────


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [(0, "00:00"), (65, "01:05"), (125, "02:05"), (3661, "61:01"), (None, "00:00"), (59.9, "00:59")],
)
def test_fmt_timestamp(entrada, esperado):
    assert export_utils.fmt_timestamp(entrada) == esperado


# ── export_utils: validación de paths ─────────────────────────────────────


def test_validate_path_dentro_de_tmp(tmp_path):
    destino = tmp_path / "notas.pdf"
    assert export_utils.validate_export_path(str(destino)) == str(destino.resolve())


@pytest.mark.parametrize("invalido", ["", "   "])
def test_validate_path_vacio(invalido):
    with pytest.raises(ValueError, match="no puede estar vacio"):
        export_utils.validate_export_path(invalido)


def test_validate_path_fuera_de_raices():
    with pytest.raises(ValueError, match="fuera de los directorios permitidos"):
        export_utils.validate_export_path("/etc/passwd")


def test_validate_path_con_componente_tilde(tmp_path):
    with pytest.raises(ValueError, match="componentes no permitidos"):
        export_utils.validate_export_path(str(tmp_path / "~" / "x.pdf"))


def test_validate_path_con_allowed_dir(tmp_path):
    permitido = tmp_path / "salidas"
    permitido.mkdir()
    destino = permitido / "clase.md"
    assert export_utils.validate_export_path(str(destino), allowed_dir=str(permitido)) == str(destino.resolve())


def test_safe_export_path_anade_extension(tmp_path):
    sin_extension = export_utils.safe_export_path(str(tmp_path / "apuntes"))
    assert sin_extension.endswith(".pdf")
    con_extension = export_utils.safe_export_path(str(tmp_path / "apuntes.md"), suffix=".pdf")
    assert con_extension.endswith(".md")


# ── export_utils: líneas de transcripción ─────────────────────────────────


def test_export_lines_con_segmentos_descarta_vacios():
    segmentos = [
        {"start": 0, "end": 3, "text": "Hola"},
        {"start": 3, "end": 6, "text": "   "},
        {"start": 6, "end": 9, "text": "Mundo"},
    ]
    has_ts, lineas = export_utils.export_lines("texto de respaldo", segmentos)
    assert has_ts is True
    assert [ln[2] for ln in lineas] == ["Hola", "Mundo"]
    assert lineas[0][:2] == (0, 3)


def test_export_lines_segmentos_vacios_caen_al_texto():
    has_ts, lineas = export_utils.export_lines("Una linea\nOtra linea", [{"start": 0, "end": 1, "text": ""}])
    assert has_ts is False
    assert [ln[2] for ln in lineas] == ["Una linea", "Otra linea"]


def test_export_lines_parte_lineas_largas():
    larga = "x" * 200  # sin espacios: corte duro en max_len
    has_ts, lineas = export_utils.export_lines(larga, max_len=90)
    assert has_ts is False
    assert all(len(ln[2]) <= 90 for ln in lineas)
    assert "".join(ln[2] for ln in lineas) == larga


def test_export_lines_corta_por_espacio():
    texto = " ".join(["palabra"] * 40)
    _, lineas = export_utils.export_lines(texto, max_len=40)
    assert len(lineas) > 1
    assert lineas[0][2].endswith("palabra")


def test_export_lines_texto_vacio():
    has_ts, lineas = export_utils.export_lines("   ")
    assert has_ts is False
    assert lineas == [(None, None, "")]


# ── export_utils: DOCX ────────────────────────────────────────────────────


def test_docx_paragraph_basico():
    xml = export_utils.docx_paragraph("Hola")
    assert xml.startswith("<w:p><w:pPr>")
    assert '<w:sz w:val="22"/>' in xml
    assert "Hola" in xml and 'xml:space="preserve"' in xml


def test_docx_paragraph_completo_respeta_orden_ooxml():
    xml = export_utils.docx_paragraph(
        "Titulo", bold=True, size=30, color="0A1F44", shading="EEEEEE", center=True, mono=True
    )
    assert "<w:b/>" in xml
    assert '<w:color w:val="0A1F44"/>' in xml
    assert "Consolas" in xml
    assert xml.index("<w:shd") < xml.index("<w:spacing")
    assert '<w:jc w:val="center"/>' in xml


def test_docx_paragraph_escapa_xml():
    assert "&lt;&amp;&gt;" in export_utils.docx_paragraph("<&>")


def test_docx_heading():
    xml = export_utils.docx_heading("Resumen Ejecutivo", size=30)
    assert "<w:b/>" in xml
    assert '<w:color w:val="0A1F44"/>' in xml
    assert '<w:sz w:val="30"/>' in xml


# ── export_utils: PDF ─────────────────────────────────────────────────────


def test_pdf_safe_latin1_traduce_simbolos():
    assert export_utils.pdf_safe_latin1("a\u2013b\u2014c\u2026d\u2022") == "a-b--c...d*"
    assert export_utils.pdf_safe_latin1("\u00e9\u00e1\u00ed\u00f3\u00fa\u00f1\u00fc") == "eaiounu"
    assert export_utils.pdf_safe_latin1("\u4e2d") == "?"


class _FakePdf:
    """FPDF mínimo: registra llamadas y puede fallar donde interese."""

    def __init__(self, rect_con_esquinas=True, fallar=False):
        self.llamadas = []
        self._rect_con_esquinas = rect_con_esquinas
        self._fallar = fallar

    def set_font(self, *args):
        if self._fallar:
            raise RuntimeError("fuente no disponible")
        self.llamadas.append(("set_font", args))

    def get_string_width(self, texto):
        return 40.0

    def get_y(self):
        return 20

    def set_fill_color(self, *args):
        self.llamadas.append(("set_fill_color", args))

    def rect(self, *args, **kwargs):
        if not self._rect_con_esquinas and "round_corners" in kwargs:
            raise TypeError("rect() no acepta esquinas redondeadas")
        self.llamadas.append(("rect", args, kwargs))

    def set_xy(self, *args):
        self.llamadas.append(("set_xy", args))

    def set_text_color(self, *args):
        self.llamadas.append(("set_text_color", args))

    def cell(self, *args, **kwargs):
        self.llamadas.append(("cell", args, kwargs))


def test_pdf_badge_dibuja_insignia():
    pdf = _FakePdf()
    export_utils.pdf_badge(pdf, "Helvetica", "B", True)
    nombres = [llamada[0] for llamada in pdf.llamadas]
    assert nombres[0] == "set_font"
    assert "rect" in nombres and "cell" in nombres
    rect = next(llamada for llamada in pdf.llamadas if llamada[0] == "rect")
    assert rect[2].get("round_corners") is True


def test_pdf_badge_sin_esquinas_redondeadas():
    pdf = _FakePdf(rect_con_esquinas=False)
    export_utils.pdf_badge(pdf, "Helvetica", "", False)
    rects = [llamada for llamada in pdf.llamadas if llamada[0] == "rect"]
    assert rects and "round_corners" not in rects[-1][2]


def test_pdf_badge_no_propaga_errores():
    pdf = _FakePdf(fallar=True)
    export_utils.pdf_badge(pdf, "Helvetica", "B", True)  # no debe lanzar
    assert pdf.llamadas == []


# ── export_utils: secciones académicas ────────────────────────────────────


def test_parse_adapt_secciones_inline_y_multilinea():
    texto = (
        "1. Resumen Ejecutivo: la clase trata de termodinámica.\n"
        "2. Tesis Central\n"
        "El autor sostiene que la entropía crece.\n"
        "3. Pilares Argumentales\n"
        "* Primero: energía.\n"
    )
    secciones = export_utils.parse_adapt_sections(texto)
    assert [nombre for nombre, _ in secciones] == ["Resumen Ejecutivo", "Tesis Central", "Pilares Argumentales"]
    assert "termodinámica" in secciones[0][1]
    assert "entropía crece" in secciones[1][1]
    assert "Primero: energía" in secciones[2][1]


def test_parse_adapt_sin_encabezados_devuelve_una_seccion():
    secciones = export_utils.parse_adapt_sections("Texto libre\r\nsin encabezados")
    assert secciones == [("Analisis Academico", "Texto libre\nsin encabezados")]


# ── export_utils: Markdown ────────────────────────────────────────────────


def test_export_markdown_completo():
    md = export_utils.export_markdown(
        "Hola\n[00:05] mundo",
        segments=[{"start": 65, "end": 70, "text": "Hola"}, {"start": 70, "end": 75, "text": "mundo"}],
        adapt_text="1. Resumen Ejecutivo: clave de la clase.",
        metadata={
            "title": "Física I",
            "date": "2026-12-06 10:00:00",
            "model": "base",
            "app_ver": "9.2.1",
            "subject": "Física I",
        },
    )
    assert md.startswith("---\n")
    assert 'title: "Física I"' in md
    assert 'generator: "AudioClass v9.2.1"' in md
    assert 'subject: "Física I"' in md
    assert "\n  - física_i" in md
    assert "- **`[01:05]`** Hola" in md
    assert "### 📌 Resumen Ejecutivo" in md


def test_export_markdown_sin_metadatos_ni_segmentos():
    md = export_utils.export_markdown("linea uno\nlinea dos")
    assert "## 🎙️ Transcripción Completa" in md
    assert "linea uno" in md and "linea dos" in md
    assert "subject:" not in md
    assert "Análisis Académico" not in md


def test_export_markdown_conserva_timestamps_del_texto():
    md = export_utils.export_markdown("[00:05] primera idea")
    assert "- [00:05] primera idea" in md


# ── export_utils: Anki ────────────────────────────────────────────────────


def test_export_anki_flashcards_desde_adaptacion():
    adapt = (
        "1. Resumen Ejecutivo\n"
        "El tema central es la entropía.\n"
        "Concepto: entropía\n"
        "¿Qué es la entropía?\n"
        "Una medida del desorden.\n"
        "2. Tesis Central\n"
        "La energía se conserva.\n"
    )
    tsv = export_utils.export_anki_flashcards(adapt, deck_tag="AudioClass::Fisica")
    lineas = [ln for ln in tsv.splitlines() if ln and not ln.startswith("#")]
    assert "#separator:tab" in tsv
    assert all(ln.endswith("\tAudioClass::Fisica") for ln in lineas)
    assert any(ln.startswith("Concepto\tentropía") for ln in lineas)
    assert any(ln.startswith("¿Qué es la entropía?\tUna medida del desorden.") for ln in lineas)


def test_export_anki_seccion_de_un_solo_parrafo():
    tsv = export_utils.export_anki_flashcards("1. Tesis Central\nLa entropía siempre crece.")
    assert "¿Qué aborda la sección 'Tesis Central'?" in tsv
    assert "La entropía siempre crece." in tsv


def test_export_anki_cae_a_la_transcripcion():
    tsv = export_utils.export_anki_flashcards("", transcription_text="corta\n" + "idea larga " * 5 + "\n")
    assert "Idea Principal de la Clase #1" in tsv
    assert "corta" not in tsv


def test_export_anki_sin_contenido_solo_cabecera():
    assert export_utils.export_anki_flashcards("", transcription_text="").splitlines() == [
        "#separator:tab",
        "#html:false",
        "#tags column:3",
    ]


# ── export_utils: pdf_safe_text / secciones inline ────────────────────────


def test_pdf_safe_text_conserva_acentos_y_traduce_simbolos():
    resultado = export_utils.pdf_safe_text("Física — → ├ └ “hola” …", full_unicode=False)
    assert resultado == 'Física - -> | ` "hola" ...'
    assert export_utils.pdf_safe_text("Física —", full_unicode=True) == "Física —"


def test_parse_adapt_sections_inline_con_espacio_antes_de_dos_puntos():
    assert export_utils.parse_adapt_sections("Tesis Central : texto") == [("Tesis Central", "texto")]


# ── export_utils: study data ──────────────────────────────────────────────


def test_extract_study_data_cards_quiz_y_glosario():
    texto = "Concepto: una definición clara y larga\n¿Qué es la entropía?\nUna medida del desorden."
    datos = export_utils.extract_study_data(texto)
    assert ("Concepto", "una definición clara y larga") in datos["glossary"]
    assert ("¿Qué es la entropía?", "Una medida del desorden.") in datos["quiz"]
    assert len(datos["cards"]) >= 2


def test_extract_study_data_sin_marcas_usa_conceptos():
    datos = export_utils.extract_study_data("Una línea suficientemente larga para ser un concepto")
    assert len(datos["cards"]) == 1
    assert datos["quiz"] == []
    assert datos["glossary"] == []


@pytest.mark.parametrize(
    ("titulo", "pestana"),
    [
        ("Tarjetas de Repaso", "Tarjetas"),
        ("Preguntas de Examen", "Quiz"),
        ("Glosario", "Glosario"),
        ("Resumen", "Apuntes"),
    ],
)
def test_select_study_tab(titulo, pestana):
    assert export_utils.select_study_tab(titulo) == pestana


# ── export_utils: ExportManager ───────────────────────────────────────────


def _mgr(tmp_path, **kw):
    return export_utils.ExportManager(
        last_text="Hola, esta es una prueba de transcripción.",
        last_segments=[{"start": 0.0, "end": 5.0, "text": "Hola mundo."}],
        adapt_text="**Resumen Ejecutivo:** La clase trata de física.",
        subject="Física I",
        model="base",
        **kw,
    )


def test_export_manager_versionea_por_defecto_con_la_fuente_unica(tmp_path):
    from audioclass_version import VERSION

    assert _mgr(tmp_path).app_ver == VERSION


def test_export_manager_export_markdown_escribe_archivo(tmp_path):
    destino = tmp_path / "clase.md"
    contenido = _mgr(tmp_path).export_markdown(str(destino))
    assert destino.is_file()
    assert contenido == destino.read_text(encoding="utf-8")
    assert "Resumen Ejecutivo" in contenido


def test_export_manager_export_anki_escribe_archivo(tmp_path):
    destino = tmp_path / "anki.txt"
    contenido = _mgr(tmp_path).export_anki(str(destino))
    assert destino.is_file()
    assert contenido == destino.read_text(encoding="utf-8")
    assert "#separator:tab" in contenido


def test_export_manager_export_docx_escribe_zip_valido(tmp_path):
    import zipfile

    destino = tmp_path / "clase.docx"
    _mgr(tmp_path).export_docx(str(destino), include_report=True)
    with zipfile.ZipFile(destino) as z:
        assert set(z.namelist()) == {"[Content_Types].xml", "_rels/.rels", "word/document.xml"}
        doc = z.read("word/document.xml").decode("utf-8")
    assert "Resumen Ejecutivo" in doc
    assert "Hola mundo." in doc


def test_export_manager_export_pdf_escribe_archivo(tmp_path):
    pytest.importorskip("fpdf")
    destino = tmp_path / "clase.pdf"
    _mgr(tmp_path).export_pdf(str(destino))
    assert destino.is_file()
    assert destino.read_bytes().startswith(b"%PDF")


def test_export_manager_export_google_docs_sin_credenciales_devuelve_error(tmp_path):
    res = _mgr(tmp_path).export_google_docs("")
    assert "error" in res


# ── theme: paletas y contraste ────────────────────────────────────────────


def test_paletas_dark_y_light_con_las_mismas_claves():
    assert set(theme.PALETTES) == {"dark", "light"}
    assert set(theme.PALETTES["dark"]) == set(theme.PALETTES["light"])
    assert all(valor.startswith("#") for valor in theme.PALETTES["dark"].values())


@pytest.mark.parametrize(("color", "luminancia"), [("#FFFFFF", 1.0), ("ffffff", 1.0), ("#000000", 0.0)])
def test_relative_luminance_extremos(color, luminancia):
    assert theme.relative_luminance(color) == pytest.approx(luminancia, abs=1e-6)


def test_relative_luminance_orden_esperado():
    assert theme.relative_luminance("#808080") < theme.relative_luminance("#C0C0C0")


@pytest.mark.parametrize(
    ("fondo", "esperado"),
    [("#FFFFFF", "#000000"), ("#F1F5F9", "#000000"), ("#000000", "#FFFFFF"), ("#0F172A", "#FFFFFF")],
)
def test_btn_text_color_elige_el_contraste_mayor(fondo, esperado):
    assert theme.btn_text_color(fondo) == esperado


def test_btn_text_color_con_color_invalido_cae_a_blanco():
    assert theme.btn_text_color("no-es-un-color") == "#FFFFFF"


# ── theme: fuentes ────────────────────────────────────────────────────────


def test_resolve_fonts_usa_las_familias_disponibles(monkeypatch):
    tkfont = pytest.importorskip("tkinter.font")
    monkeypatch.setattr(tkfont, "families", lambda: ("Segoe UI", "Consolas", "Inter"))
    assert theme.resolve_fonts() == ("Inter", "Inter", "Consolas")


def test_resolve_fonts_sin_familias_usa_defaults(monkeypatch):
    tkfont = pytest.importorskip("tkinter.font")
    monkeypatch.setattr(tkfont, "families", lambda: ())
    assert theme.resolve_fonts() == ("Segoe UI", "Segoe UI", "Consolas")


def test_resolve_fonts_con_error_de_tk_usa_defaults(monkeypatch):
    tkfont = pytest.importorskip("tkinter.font")

    def _sin_display():
        raise RuntimeError("no hay display")

    monkeypatch.setattr(tkfont, "families", _sin_display)
    assert theme.resolve_fonts() == ("Segoe UI", "Segoe UI", "Consolas")


def test_load_bundled_fonts_registra_los_ttf(monkeypatch, tmp_path):
    tkfont = pytest.importorskip("tkinter.font")
    assets = tmp_path / "assets"
    assets.mkdir()
    ttf = assets / "DejaVuSans.ttf"
    ttf.write_bytes(b"\x00\x01")
    (assets / "LEEME.txt").write_text("no es fuente")
    monkeypatch.setattr(theme, "__file__", str(tmp_path / "theme.py"))
    registradas = []
    monkeypatch.setattr(tkfont, "Font", lambda **kwargs: registradas.append(kwargs["file"]))
    theme.load_bundled_fonts()
    assert registradas == [str(ttf)]


def test_load_bundled_fonts_ignora_ttf_invalidas(monkeypatch, tmp_path):
    tkfont = pytest.importorskip("tkinter.font")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "rota.ttf").write_bytes(b"no es una fuente")
    monkeypatch.setattr(theme, "__file__", str(tmp_path / "theme.py"))

    def _font_invalida(**kwargs):
        raise RuntimeError("TTF corrupto")

    monkeypatch.setattr(tkfont, "Font", _font_invalida)
    theme.load_bundled_fonts()  # no debe lanzar


def test_load_bundled_fonts_sin_carpeta_assets(monkeypatch, tmp_path):
    pytest.importorskip("tkinter.font")
    monkeypatch.setattr(theme, "__file__", str(tmp_path / "theme.py"))
    theme.load_bundled_fonts()  # sin assets/: no hace nada


# ── theme: detección de tema ──────────────────────────────────────────────


def _instalar_darkdetect(monkeypatch, resultado=None, error=None, listener=None):
    modulo = types.ModuleType("darkdetect")

    def _theme():
        if error is not None:
            raise error
        return resultado

    modulo.theme = _theme
    if listener is not None:
        modulo.Listener = listener
    monkeypatch.setitem(sys.modules, "darkdetect", modulo)
    return modulo


@pytest.mark.parametrize(("reportado", "esperado"), [("Dark", "dark"), ("Light", "light")])
def test_detect_system_theme_usa_darkdetect(monkeypatch, reportado, esperado):
    _instalar_darkdetect(monkeypatch, resultado=reportado)
    assert theme.detect_system_theme() == esperado


def test_detect_system_theme_darkdetect_sin_respuesta_cae_al_fallback(monkeypatch):
    _instalar_darkdetect(monkeypatch, resultado=None)
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.delenv("GTK_THEME", raising=False)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="default"))
    assert theme.detect_system_theme() == "dark"


def test_detect_system_theme_darkdetect_con_error_cae_al_fallback(monkeypatch):
    _instalar_darkdetect(monkeypatch, error=RuntimeError("portal caido"))
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="Dark\n"))
    assert theme.detect_system_theme() == "dark"


def test_detect_system_theme_sin_darkdetect(monkeypatch):
    monkeypatch.setitem(sys.modules, "darkdetect", None)  # import -> ImportError
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.delenv("GTK_THEME", raising=False)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="prefer-dark\n"))
    assert theme.detect_system_theme() == "dark"


def test_detect_system_theme_macos_claro(monkeypatch):
    monkeypatch.setitem(sys.modules, "darkdetect", None)
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout=""))
    assert theme.detect_system_theme() == "light"


def test_detect_system_theme_linux_gtk_theme_oscuro(monkeypatch):
    monkeypatch.setitem(sys.modules, "darkdetect", None)
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setenv("GTK_THEME", "Adwaita:dark")
    assert theme.detect_system_theme() == "dark"


def test_detect_system_theme_linux_sin_gsettings(monkeypatch):
    monkeypatch.setitem(sys.modules, "darkdetect", None)
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.delenv("GTK_THEME", raising=False)

    def _sin_gsettings(*args, **kwargs):
        raise FileNotFoundError("gsettings no instalado")

    monkeypatch.setattr(subprocess, "run", _sin_gsettings)
    assert theme.detect_system_theme() == "dark"


def _instalar_winreg(monkeypatch, valor, error=None):
    modulo = types.ModuleType("winreg")
    modulo.HKEY_CURRENT_USER = 1

    def _open_key(*args):
        if error is not None:
            raise error
        return "HKEY"

    modulo.OpenKey = _open_key
    modulo.QueryValueEx = lambda *args: (valor, 1)
    modulo.CloseKey = lambda *args: None
    monkeypatch.setitem(sys.modules, "winreg", modulo)


@pytest.mark.parametrize(("valor", "esperado"), [(1, "light"), (0, "dark")])
def test_detect_system_theme_windows_registro(monkeypatch, valor, esperado):
    monkeypatch.setitem(sys.modules, "darkdetect", None)
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    _instalar_winreg(monkeypatch, valor)
    assert theme.detect_system_theme() == esperado


def test_detect_system_theme_windows_sin_registro(monkeypatch):
    monkeypatch.setitem(sys.modules, "darkdetect", None)
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    _instalar_winreg(monkeypatch, 1, error=OSError("sin clave"))
    assert theme.detect_system_theme() == "dark"


# ── theme: watcher ────────────────────────────────────────────────────────


def test_start_theme_watcher_usa_listener_de_darkdetect(monkeypatch):
    eventos = []
    acciones = []

    class Listener:
        def __init__(self, callback):
            self.callback = callback

        def start(self):
            acciones.append("start")

        def stop(self):
            acciones.append("stop")

    _instalar_darkdetect(monkeypatch, resultado="Dark", listener=Listener)
    theme.start_theme_watcher(eventos.append)
    assert acciones == ["start"]
    theme._system_theme_listener.callback("Light")
    assert eventos == ["light"]
    theme.stop_theme_watcher()
    assert acciones == ["start", "stop"]
    assert theme._system_theme_listener is None


def test_start_theme_watcher_sin_darkdetect_hace_polling(monkeypatch):
    monkeypatch.setitem(sys.modules, "darkdetect", None)  # ImportError
    detecciones = iter(["dark", "light", ValueError("fallo puntual")])

    def _detect():
        valor = next(detecciones)
        if isinstance(valor, Exception):
            raise valor
        return valor

    monkeypatch.setattr(theme, "detect_system_theme", _detect)

    capturado = {}

    class FakeThread:
        def __init__(self, target=None, daemon=None):
            capturado["target"] = target
            capturado["daemon"] = daemon

        def start(self):
            capturado["started"] = True

    monkeypatch.setattr(threading, "Thread", FakeThread)

    def _sleep(_segundos):
        raise StopIteration("fin del bucle")

    monkeypatch.setattr(time, "sleep", _sleep)

    eventos = []
    theme.start_theme_watcher(eventos.append, interval_ms=1)
    assert capturado["started"] is True
    assert capturado["daemon"] is True

    with pytest.raises(StopIteration):
        capturado["target"]()
    assert eventos == ["light"]

    theme.stop_theme_watcher()  # FakeThread no tiene stop(): no debe fallar
    assert theme._system_theme_listener is None


def test_stop_theme_watcher_sin_watcher():
    theme._system_theme_listener = None
    theme.stop_theme_watcher()
    assert theme._system_theme_listener is None
