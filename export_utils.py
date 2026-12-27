"""export_utils.py — Funciones auxiliares de exportacion PDF y DOCX.

Modulo extraido de audioclass_v91.py para reducir el tamano del monolito.
Contiene las funciones puras de generacion de documentos que no dependen
del estado de la clase App (solo reciben datos como argumentos).

Uso:
    from export_utils import fmt_timestamp, export_lines, docx_paragraph

Estas funciones son deterministas y testables sin instanciar la GUI.
"""

from __future__ import annotations

import os
import re
import tempfile
from typing import Union

# ── Seguridad: Validacion de paths ────────────────────────────────────────


def validate_export_path(filepath: str, allowed_dir: str | None = None) -> str:
    """Valida que un path de exportacion no contenga path traversal.

    Protege contra ataques donde un usuario (o input malicioso) intenta
    escribir fuera de los directorios permitidos usando '..', '~', o paths
    absolutos tramposos.

    Raices permitidas (el destino debe quedar bajo al menos una):
      - ``allowed_dir`` (si se indica; en produccion es OUTPUT_DIR).
      - El home del usuario (~), para permitir exportar a Escritorio/Descargas.
      - El directorio temporal del sistema (donde escriben los tests y la app).

    Esto sigue bloqueando traversal, pero ya no obliga a exportar dentro de
    OUTPUT_DIR exclusivamente.

    Args:
        filepath: Path de destino para la exportacion.
        allowed_dir: Directorio permitido adicional (default: OUTPUT_DIR o temp dir).

    Returns:
        str: Path absoluto validado y seguro.

    Raises:
        ValueError: Si el path contiene path traversal o queda fuera de las
            raices permitidas.
    """
    roots = []
    if allowed_dir:
        roots.append(os.path.realpath(allowed_dir))
    roots.append(os.path.realpath(os.path.expanduser("~")))
    roots.append(os.path.realpath(tempfile.gettempdir()))
    roots = [r for r in roots if r]

    # Rechazar paths vacios
    if not filepath or not str(filepath).strip():
        raise ValueError("El path de exportacion no puede estar vacio")

    # Expandir ~ y resolver al absoluto
    expanded = os.path.expanduser(str(filepath))
    real = os.path.realpath(expanded)

    # Verificar que no escapa de ninguna raiz permitida
    if not any(real == r or real.startswith(r + os.sep) for r in roots):
        raise ValueError(f"Path de exportacion fuera de los directorios permitidos: {real} (permitido: una de {roots})")

    # Rechazar componentes sospechosos
    parts = os.path.normpath(expanded).split(os.sep)
    if ".." in parts or "~" in parts:
        raise ValueError(f"Path contiene componentes no permitidos: {filepath}")

    return real


def safe_export_path(filepath: str, allowed_dir: str | None = None, suffix: str = ".pdf") -> str:
    """Version segura de validate_export_path que auto-genera nombre si hay conflicto.

    Args:
        filepath: Path deseado.
        allowed_dir: Directorio permitido.
        suffix: Extension por defecto si el path no tiene extension.

    Returns:
        str: Path validado y seguro para escritura.
    """
    validated = validate_export_path(filepath, allowed_dir)
    # Asegurar que tiene extension
    if not os.path.splitext(validated)[1]:
        validated += suffix
    return validated


# ── Timestamps ─────────────────────────────────────────────────────────────


def fmt_timestamp(sec: Union[int, float, None]) -> str:
    """Convierte segundos a formato mm:ss para timestamps de exportacion.

    Args:
        sec: Segundos (int o float). None o 0 devuelven '00:00'.

    Returns:
        str en formato 'mm:ss'.

    Examples:
        >>> fmt_timestamp(0)
        '00:00'
        >>> fmt_timestamp(125)
        '02:05'
        >>> fmt_timestamp(None)
        '00:00'
    """
    sec = int(sec or 0)
    m, s = divmod(sec, 60)
    return f"{m:02d}:{s:02d}"


# ── Lineas de exportacion ─────────────────────────────────────────────────


def export_lines(
    last_text: str, last_segments: list[dict] | None = None, max_len: int = 90
) -> tuple[bool, list[tuple]]:
    """Devuelve (has_timestamps, lines) para exportar transcripcion.

    Si hay segmentos (transcripcion 'Con tiempos') cada linea lleva
    [mm:ss - mm:ss]; si no, el texto se parte en lineas numeradas.

    Args:
        last_text: Texto completo de la transcripcion.
        last_segments: Lista de dicts con 'start', 'end', 'text'.
        max_len: Longitud maxima de linea (para wrap sin timestamps).

    Returns:
        Tupla (has_ts, lines) donde:
        - has_ts: bool, True si las lineas tienen timestamps
        - lines: list de tuplas (start, end, text) o (None, None, text)
    """
    segs = last_segments or []
    lines = []
    if segs:
        for s in segs:
            txt = str(s.get("text", "") or "").strip()
            if txt:
                lines.append((s.get("start", 0), s.get("end", 0), txt))
        if lines:
            return True, lines

    # Sin timestamps: partir el texto en lineas numeradas
    t = (last_text or "").replace("\r", "").strip()
    for para in t.split("\n"):
        para = para.strip()
        if not para:
            continue
        while len(para) > max_len:
            cut = para.rfind(" ", 0, max_len)
            if cut < 20:
                cut = max_len
            lines.append((None, None, para[:cut]))
            para = para[cut:].strip()
        if para:
            lines.append((None, None, para))
    if not lines:
        lines = [(None, None, t)]
    return False, lines


# ── DOCX helpers ──────────────────────────────────────────────────────────


def docx_paragraph(
    text: str,
    bold: bool = False,
    size: int = 22,
    color: str | None = None,
    shading: str | None = None,
    center: bool = False,
    mono: bool = False,
) -> str:
    """Genera un parrafo WordprocessingML a partir de texto plano.

    El orden de los hijos de w:pPr debe seguir la secuencia del esquema
    OOXML (CT_PPr): w:shd va ANTES de w:spacing y w:jc; si no, Word puede
    marcar el archivo como corrupto o ignorar el sombreado.

    Args:
        text: Texto del parrafo.
        bold: Negrita.
        size: Tamano de fuente en half-points (22 = 11pt).
        color: Color en hex (ej: '0A1F44').
        shading: Color de fondo en hex.
        center: Centrar el texto.
        mono: Fuente monoespaciada (Consolas).

    Returns:
        str con XML WordprocessingML del parrafo.
    """
    from xml.sax.saxutils import escape

    rpr = ""
    if bold:
        rpr += "<w:b/>"
    if color:
        rpr += f'<w:color w:val="{color}"/>'
    if mono:
        rpr += '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/>'
    rpr += f'<w:sz w:val="{size}"/>'
    ppr = ""
    if shading:
        ppr += f'<w:shd w:val="clear" w:color="auto" w:fill="{shading}"/>'
    ppr += '<w:spacing w:after="60"/>' if not mono else '<w:spacing w:line="240" w:lineRule="auto"/>'
    if center:
        ppr += '<w:jc w:val="center"/>'
    return (
        "<w:p><w:pPr>"
        + ppr
        + "</w:pPr><w:r><w:rPr>"
        + rpr
        + '</w:rPr><w:t xml:space="preserve">'
        + escape(text)
        + "</w:t></w:r></w:p>"
    )


def docx_heading(text: str, size: int = 24) -> str:
    """Encabezado de seccion del informe (negrita, azul marino academico).

    Args:
        text: Texto del encabezado.
        size: Tamano de fuente en half-points.

    Returns:
        str con XML WordprocessingML del encabezado.
    """
    return docx_paragraph(text, bold=True, size=size, color="0A1F44")


# ── PDF helpers ───────────────────────────────────────────────────────────

_PDF_FALLBACK_CHARS = {
    "\u2013": "-",  # en-dash
    "\u2014": "--",  # em-dash
    "\u2018": "'",  # left single quote
    "\u2019": "'",  # right single quote
    "\u201c": '"',  # left double quote
    "\u201d": '"',  # right double quote
    "\u2026": "...",  # ellipsis
    "\u2022": "*",  # bullet
    "\u00e9": "e",  # e-acute
    "\u00e1": "a",  # a-acute
    "\u00ed": "i",  # i-acute
    "\u00f3": "o",  # o-acute
    "\u00fa": "u",  # u-acute
    "\u00f1": "n",  # n-tilde
    "\u00fc": "u",  # u-diaeresis
}


def pdf_safe_latin1(text: str) -> str:
    """Convierte simbolos tipograficos a ASCII para fuentes latin-1.

    Args:
        text: Texto con posibles simbolos Unicode.

    Returns:
        str seguro para fuentes latin-1.
    """
    for k, v in _PDF_FALLBACK_CHARS.items():
        text = text.replace(k, v)
    return text.encode("latin-1", "replace").decode("latin-1")


# Simbolos tipograficos -> ASCII para PDF sin fuente Unicode, CONSERVANDO los
# acentos (latin-1 los soporta). Mapa de audioclass_v91._pdf_fallback_text,
# movido aqui con la funcion.
_PDF_SYMBOL_FALLBACK = {
    "—": "-",
    "–": "-",
    "…": "...",
    "•": "-",
    "\u2192": "->",
    "├": "|",
    "└": "`",
    "“": '"',
    "”": '"',
    "‘": "'",
    "’": "'",
}


def pdf_badge(pdf, fam: str, tit_style: str, full_unicode: bool) -> None:
    """Dibuja insignia verde '[OK] Revisado por IA' en el PDF.

    Args:
        pdf: Instancia FPDF.
        fam: Nombre de familia de fuente.
        tit_style: Estilo de titulo ('B' o '').
        full_unicode: Si la fuente soporta Unicode completo.
    """
    try:
        label = "Revisado por IA" if full_unicode else "Revisado por IA"
        pdf.set_font(fam, tit_style, 10)
        bw = pdf.get_string_width(label) + 12
        bx = (210 - bw) / 2
        by = pdf.get_y()
        pdf.set_fill_color(59, 130, 246)  # azul acento
        try:
            pdf.rect(bx, by, bw, 8, style="F", round_corners=True, corner_radius=4)
        except Exception:
            pdf.rect(bx, by, bw, 8, style="F")
        pdf.set_xy(bx, by + 1)
        pdf.set_text_color(255, 255, 255)
        pdf.cell(bw, 6, label, align="C")
        pdf.set_xy(10, by + 10)
        pdf.set_text_color(30, 30, 30)
    except Exception:
        pass


# ── Adaptacion academica ──────────────────────────────────────────────────


def parse_adapt_sections(text: str) -> list[tuple[str, str]]:
    """Parsea la adaptacion academica de Gemini en secciones.

    Soporta dos formatos: encabezado en su propia linea con el cuerpo
    debajo, o encabezado INLINE ("**Resumen Ejecutivo:** texto").
    Si no encuentra encabezados conocidos, devuelve una sola seccion.

    Args:
        text: Texto de la adaptacion academica.

    Returns:
        Lista de tuplas (nombre_seccion, contenido).
    """
    text = text.replace("\r", "")
    HEADERS = [
        ("Resumen Ejecutivo", r"resumen\s+ejecutivo"),
        ("Tesis Central", r"tesis\s+central"),
        ("Pilares Argumentales", r"pilares\s+argumentales"),
        ("Evidencia y Datos Duros", r"evidencia\s+y\s+datos\s+duros"),
        ("Implicación o Aplicabilidad", r"implicaci[oó]n\s+o\s+aplicabilidad"),
        ("Implicación", r"implicaci[oó]n"),
        ("Registro de Filtrado", r"registro\s+de\s+filtrado"),
    ]
    lines = text.split("\n")
    hits = []
    for i, ln in enumerate(lines):
        norm = re.sub(r"^[\s\d.\-:()*#•]+", "", ln).strip(" *#\t")
        norm = re.sub(r"\s+", " ", norm).lower()
        for label, pat in HEADERS:
            if re.match(pat, norm):
                if not hits or hits[-1][2] != i:
                    hits.append((label, pat, i))
                break
    if not hits:
        return [("Analisis Academico", text.strip())]
    sections = []
    for k, (label, pat, idx) in enumerate(hits):
        end = hits[k + 1][2] if k + 1 < len(hits) else len(lines)
        raw = lines[idx]
        stripped = re.sub(r"^[\s\d.\-:()*#•]+", "", raw).strip()
        m = re.search(pat, stripped, flags=re.IGNORECASE)
        inline = ""
        if m:
            inline = re.sub(r"^[\s:.\-*#•]+", "", stripped[m.end() :]).strip()
        body_lines = [x.strip() for x in lines[idx + 1 : end] if x.strip()]
        body = "\n".join(filter(None, [inline] + body_lines)).strip()
        sections.append((label, body))
    return sections


# ── Exportacion Markdown y Anki ───────────────────────────────────────────


def export_markdown(
    transcription_text: str,
    segments: list[dict] | None = None,
    adapt_text: str | None = None,
    metadata: dict | None = None,
) -> str:
    """Genera apuntes de clase en formato Markdown enriquecido (.md).

    Compatible con Obsidian, Notion, Logseq y editores Markdown estándar.
    Incluye metadatos YAML frontmatter, badges de revisión por IA,
    bloques callout y la transcripción completa (con timestamps si están presentes).

    Args:
        transcription_text: Texto plano de la transcripción.
        segments: Lista opcional de segmentos con 'start', 'end' y 'text'.
        adapt_text: Texto opcional del análisis académico profundo.
        metadata: Diccionario opcional con metadatos ('title', 'date', 'model', etc.).

    Returns:
        Cadena con el contenido completo en Markdown.
    """
    from datetime import datetime

    meta = metadata or {}
    title = meta.get("title", "Apuntes de Clase")
    date_str = meta.get("date", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    model = meta.get("model", "Whisper")
    app_ver = meta.get("app_ver", "9.2")
    subject = str(meta.get("subject") or meta.get("materia") or "").strip()

    tags = ["audioclass", "transcripcion", "clase", "apuntes"]
    if subject:
        clean_subj = re.sub(r"[^\w\-]", "_", subject.lower())
        if clean_subj and clean_subj not in tags:
            tags.append(clean_subj)

    lines = [
        "---",
        f'title: "{title}"',
        f"date: {date_str}",
        f'model: "{model}"',
        f'generator: "AudioClass v{app_ver}"',
    ]
    if subject:
        lines.append(f'subject: "{subject}"')
    lines.append("tags:")
    for tg in tags:
        lines.append(f"  - {tg}")
    lines.extend(
        [
            "---",
            "",
            f"# 🎓 {title}",
            "",
            "> [!NOTE]",
            "> **Transcripción generada automáticamente con AudioClass**",
            f"> - **Fecha**: {date_str}",
            f"> - **Motor de Transcripción**: {model}",
            "> - *Aviso*: Transcripción automática asistida por IA — verificar conceptos clave con apuntes propios.",
            "",
        ]
    )

    # Incluir análisis académico si está disponible
    if adapt_text and adapt_text.strip():
        lines.append("---")
        lines.append("")
        lines.append("## 🧠 Análisis Académico y Estructura Conceptual")
        lines.append("")
        sections = parse_adapt_sections(adapt_text)
        for sec_name, sec_body in sections:
            lines.append(f"### 📌 {sec_name}")
            lines.append("")
            for p in sec_body.split("\n"):
                p_clean = p.strip()
                if p_clean:
                    lines.append(p_clean)
            lines.append("")

    # Incluir transcripción
    lines.append("---")
    lines.append("")
    lines.append("## 🎙️ Transcripción Completa")
    lines.append("")

    if segments:
        for seg in segments:
            st = fmt_timestamp(seg.get("start", 0))
            txt = seg.get("text", "").strip()
            if txt:
                lines.append(f"- **`[{st}]`** {txt}")
    else:
        for ln in transcription_text.split("\n"):
            ln_s = ln.strip()
            if ln_s:
                if ln_s.startswith("[") and "]" in ln_s[:15]:
                    lines.append(f"- {ln_s}")
                else:
                    lines.append(ln_s)
                    lines.append("")

    lines.append("")
    return "\n".join(lines)


def export_anki_flashcards(
    adapt_text: str,
    transcription_text: str | None = None,
    deck_tag: str = "AudioClass::Clase",
) -> str:
    """Genera tarjetas de estudio para Anki en formato TSV (Tab-Separated Values).

    Permite importar directamente en Anki sin librerías externas complejas.
    Estructura columnas: Anverso (Pregunta/Concepto) \\t Reverso (Respuesta/Explicación) \\t Tags.

    Args:
        adapt_text: Texto del análisis académico con secciones de estudio.
        transcription_text: Transcripción de respaldo para extraer conceptos si no hay adapt.
        deck_tag: Etiqueta para organizar el mazo en Anki.

    Returns:
        Cadena con el archivo TSV listo para importar en Anki.
    """
    cards: list[tuple[str, str]] = []

    if adapt_text and adapt_text.strip():
        sections = parse_adapt_sections(adapt_text)
        for sec_name, sec_body in sections:
            paragraphs = [p.strip() for p in sec_body.split("\n") if p.strip()]
            if len(paragraphs) == 1:
                cards.append((f"¿Qué aborda la sección '{sec_name}'?", paragraphs[0]))
            else:
                for idx, p in enumerate(paragraphs, 1):
                    if p.startswith("¿") or p.endswith("?"):
                        if idx < len(paragraphs):
                            cards.append((p, paragraphs[idx]))
                    elif ":" in p and len(p.split(":", 1)[0]) < 60:
                        term, defn = p.split(":", 1)
                        cards.append((term.strip(" *#-•"), defn.strip()))
                    else:
                        cards.append((f"{sec_name} (Concepto {idx})", p.strip(" *#-•")))

    # Si aún no tenemos tarjetas o adapt_text estaba vacío, extraer de transcripción
    if not cards and transcription_text and transcription_text.strip():
        paragraphs = [p.strip() for p in transcription_text.split("\n") if len(p.strip()) > 30]
        for idx, p in enumerate(paragraphs[:10], 1):
            cards.append((f"Idea Principal de la Clase #{idx}", p))

    # Formatear a TSV de Anki con cabecera estándar
    output_lines = [
        "#separator:tab",
        "#html:false",
        "#tags column:3",
    ]
    for front, back in cards:
        f_clean = front.replace("\t", " ").replace("\n", " ").strip()
        b_clean = back.replace("\t", " ").replace("\n", " ").strip()
        if f_clean and b_clean:
            output_lines.append(f"{f_clean}\t{b_clean}\t{deck_tag}")

    return "\n".join(output_lines) + "\n"


# ── PDF: detección de fuente Unicode ────────────────────────────────────────


def pdf_unicode_font(pdf, app_name="AudioClass"):
    """Registra una fuente Unicode para PDFs y devuelve (ttf_ok, full_unicode, has_bold).

    - DejaVu (assets/): cobertura Unicode completa (acentos, ->, ├, └, …)
      -> full_unicode=True
    - Fuente del sistema (Windows): cubre acentos pero NO símbolos como -> o ├ └
      -> full_unicode=False
    - Sin fuente: fuente core "Arial" latin-1 (compatibilidad).

    Args:
        pdf: Instancia FPDF.
        app_name: Nombre de la app para buscar assets/.

    Returns:
        Tupla (ttf_ok: bool, full_unicode: bool, has_bold: bool).
    """
    import os
    import sys

    # Rutas candidatas para assets/: junto al script (desarrollo), dentro
    # del bundle de PyInstaller (sys._MEIPASS) y junto al .exe (onedir).
    here = os.path.dirname(os.path.abspath(__file__))
    bases = [here]
    if getattr(sys, "frozen", False):
        bases.append(getattr(sys, "_MEIPASS", here))
        bases.append(os.path.dirname(os.path.abspath(sys.executable)))
    for rel, bold_rel in (
        ("assets/DejaVuSans.ttf", "assets/DejaVuSans-Bold.ttf"),
        ("assets/fonts/DejaVuSans.ttf", "assets/fonts/DejaVuSans-Bold.ttf"),
    ):
        for base in bases:
            p = os.path.join(base, rel)
            if not os.path.exists(p):
                continue
            try:
                pdf.add_font("Uni", "", p)
                pb = os.path.join(base, bold_rel)
                has_bold = os.path.exists(pb)
                if has_bold:
                    pdf.add_font("Uni", "B", pb)
                return True, True, has_bold
            except Exception:
                continue
    if sys.platform == "win32":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        for n, bn in (
            ("segoeui.ttf", "segoeuib.ttf"),
            ("calibri.ttf", "calibrib.ttf"),
            ("arial.ttf", "arialbd.ttf"),
            ("times.ttf", "timesbd.ttf"),
            ("georgia.ttf", "georgiab.ttf"),
            ("verdana.ttf", "verdanab.ttf"),
        ):
            p = os.path.join(windir, "Fonts", n)
            if not os.path.exists(p):
                continue
            try:
                pdf.add_font("Uni", "", p)
                pb = os.path.join(windir, "Fonts", bn)
                has_bold = os.path.exists(pb)
                if has_bold:
                    pdf.add_font("Uni", "B", pb)
                return True, False, has_bold
            except Exception:
                continue
    return False, False, True


def pdf_safe_text(text, full_unicode: bool) -> str:
    """Prepara texto para PDF según la fuente disponible.

    Si full_unicode=False, sustituye símbolos tipográficos por ASCII y
    conserva los acentos (latin-1 los admite): es el mismo comportamiento
    que tenía audioclass_v91._pdf_fallback_text.

    Args:
        text: Texto a procesar.
        full_unicode: Si la fuente soporta Unicode completo.

    Returns:
        str: Texto seguro para la fuente disponible.
    """
    if full_unicode:
        return text
    for k, v in _PDF_SYMBOL_FALLBACK.items():
        text = text.replace(k, v)
    return text.encode("latin-1", "replace").decode("latin-1")


# ── ExportManager ──────────────────────────────────────────────────────────


class ExportManager:
    """Gestión centralizada de exportaciones (PDF, DOCX, Markdown, Anki, Google Docs).

    Recibe los datos de transcripción y delegue en funciones puras de export_utils.
    No depende de la clase App: recibe filepath y callbacks UI.

    Uso:
        mgr = ExportManager(last_text, last_segments, adapt_text, subject, model)
        mgr.export_pdf(filepath)
        mgr.export_docx(filepath, include_report=True)
        mgr.export_markdown(filepath)
        mgr.export_anki(filepath)
    """

    def __init__(
        self,
        last_text: str,
        last_segments: list[dict] | None = None,
        adapt_text: str = "",
        subject: str = "General",
        model: str = "Whisper",
        app_ver: str | None = None,
    ):
        if app_ver is None:
            from audioclass_version import VERSION

            app_ver = VERSION
        self.last_text = last_text or ""
        self.last_segments = last_segments or []
        self.adapt_text = adapt_text or ""
        self.subject = subject or "General"
        self.model = model
        self.app_ver = app_ver

    # ── Helpers internos ─────────────────────────────────────────────────────

    def _base_name(self) -> str:
        """Nombre base para archivos de exportación."""
        clean = re.sub(r"[^\w\-]", "_", self.subject)
        return f"clase_{clean}" if (clean and clean.lower() != "general") else "clase"

    def _timestamp(self) -> str:
        from datetime import datetime

        return datetime.now().strftime("%Y%m%d_%H%M%S")

    def _display_date(self) -> str:
        """Fecha legible para mostrar dentro del documento exportado."""
        from datetime import datetime

        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # ── PDF ─────────────────────────────────────────────────────────────────

    def export_pdf(self, filepath: str) -> None:
        """Exporta la transcripción a PDF.

        Args:
            filepath: Ruta de destino (.pdf).

        Raises:
            ImportError: Si fpdf2 no está instalado.
            Exception: Errores de escritura.
        """
        try:
            from fpdf import FPDF
        except ImportError:
            raise ImportError("Falta fpdf2: pip install fpdf2")

        fp = validate_export_path(filepath)
        pdf = FPDF()
        # Fuente Unicode (DejaVu de assets/ o fuente del sistema) para que los
        # acentos y simbolos no salgan como '?'. Si falla, se usa la core.
        try:
            ttf_ok, full_unicode, has_bold = pdf_unicode_font(pdf)
        except Exception:
            ttf_ok, full_unicode, has_bold = False, False, True
        fam = "Uni" if ttf_ok else "Arial"
        tit_style = "B" if has_bold else ""
        has_ts, lines = export_lines(self.last_text, self.last_segments)

        pdf.add_page()
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.set_font(fam, tit_style, 16)
        titulo = "Transcripción de Clase" if full_unicode else "Transcripcion de Clase"
        pdf.cell(0, 10, titulo, ln=True, align="C")
        pdf.ln(4)
        pdf.set_font(fam, "", 10)
        pdf.set_text_color(80, 80, 80)
        pdf.cell(0, 6, f"Fecha: {self._display_date()}", ln=True)
        pdf.cell(0, 6, f"Modelo: {self.model}", ln=True)
        pdf.cell(0, 6, "Transcripción automática — puede contener errores. No constituye acta oficial.", ln=True)
        pdf.ln(4)

        pdf_badge(pdf, fam, tit_style, full_unicode)
        pdf.set_draw_color(200, 200, 200)
        pdf.line(10, pdf.get_y(), 200, pdf.get_y())
        pdf.ln(6)

        for i, (st, en, txt) in enumerate(lines, 1):
            if not full_unicode:
                txt = pdf_safe_text(txt, full_unicode)
            prefix = f"[{i:>3}] "
            if st is not None and en is not None:
                prefix += f"[{fmt_timestamp(st)} - {fmt_timestamp(en)}] "
            pdf.set_x(pdf.l_margin)
            pdf.set_font(fam, "", 10)
            pdf.set_text_color(110, 110, 110)
            pw = pdf.get_string_width(prefix)
            pdf.cell(pw, 7, prefix)
            pdf.set_font(fam, "", 11)
            pdf.set_text_color(30, 30, 30)
            pdf.multi_cell(0, 7, txt)
        pdf.output(fp)

    # ── DOCX ────────────────────────────────────────────────────────────────

    def export_docx(self, filepath: str, include_report: bool = False) -> None:
        """Exporta la transcripción a DOCX (Word).

        Args:
            filepath: Ruta de destino (.docx).
            include_report: Si True, incluye el informe académico de Gemini.

        Raises:
            Exception: Errores de escritura.
        """
        import zipfile

        fp = validate_export_path(filepath)
        adapt_text = self.adapt_text
        if include_report and adapt_text:
            if "=" * 20 in adapt_text:
                adapt_text = adapt_text.split("=" * 20, 1)[-1].strip()

        has_ts, lines = export_lines(self.last_text, self.last_segments)
        paras = []
        paras.append(docx_paragraph("Transcripción de Clase", bold=True, size=28, center=True))
        paras.append(docx_paragraph(f"Fecha: {self._display_date()} | Modelo: {self.model}", color="808080", size=20))
        paras.append(
            docx_paragraph("Revisado por IA", bold=True, color="FFFFFF", shading="10B981", size=22, center=True)
        )
        paras.append(
            docx_paragraph(
                "Transcripción automática — puede contener errores. No constituye acta oficial.",
                color="808080",
                size=17,
            )
        )
        paras.append(docx_paragraph(""))

        if include_report and adapt_text.strip():
            sections = parse_adapt_sections(adapt_text)
            paras.append(docx_heading("Informe Académico (Gemini)", size=26))
            paras.append(docx_paragraph(""))
            for label, body in sections:
                if not body.strip():
                    continue
                paras.append(docx_paragraph(label, bold=True, size=22, color="B8860B"))
                for bl in body.split("\n"):
                    bl = bl.strip()
                    if not bl:
                        continue
                    bullet = bl if bl.startswith(("•", "-", "*", "1.", "2.", "3.", "4.", "5.")) else "• " + bl
                    paras.append(docx_paragraph(bullet, size=20))
                paras.append(docx_paragraph(""))

        paras.append(docx_heading("Transcripción Completa", size=26))
        paras.append(docx_paragraph(""))

        for i, (st, en, txt) in enumerate(lines, 1):
            prefix = f"[{i:>3}]"
            if st is not None and en is not None:
                prefix += f" [{fmt_timestamp(st)} - {fmt_timestamp(en)}]"
            paras.append(docx_paragraph(f"{prefix}  {txt}", mono=True, size=20))

        doc_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body>" + "".join(paras) + '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
            '<w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134"/>'
            "</w:sectPr></w:body></w:document>"
        )
        ct_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>"
        )
        rels_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>"
        )
        with zipfile.ZipFile(fp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", ct_xml)
            z.writestr("_rels/.rels", rels_xml)
            z.writestr("word/document.xml", doc_xml)

    # ── Markdown ────────────────────────────────────────────────────────────

    def export_markdown(self, filepath: str) -> str:
        """Exporta a Markdown y devuelve el contenido generado.

        Args:
            filepath: Ruta de destino (.md).

        Returns:
            str: Contenido Markdown generado.

        Raises:
            ValueError: Si filepath es inválido.
        """
        fp = validate_export_path(filepath)
        content = export_markdown(
            transcription_text=self.last_text,
            segments=self.last_segments if self.last_segments else None,
            adapt_text=self.adapt_text if self.adapt_text else None,
            metadata={
                "model": self.model,
                "app_ver": self.app_ver,
                "subject": self.subject,
                "title": f"Clase de {self.subject}"
                if (self.subject and self.subject.lower() != "general")
                else "Apuntes de Clase",
            },
        )
        with open(fp, "w", encoding="utf-8") as f:
            f.write(content)
        return content

    # ── Anki ────────────────────────────────────────────────────────────────

    def export_anki(self, filepath: str) -> str:
        """Exporta tarjetas de estudio para Anki (.txt TSV).

        Args:
            filepath: Ruta de destino (.txt).

        Returns:
            str: Contenido TSV generado.

        Raises:
            ValueError: Si filepath es inválido.
        """
        fp = validate_export_path(filepath)
        content = export_anki_flashcards(
            adapt_text=self.adapt_text,
            transcription_text=self.last_text,
        )
        with open(fp, "w", encoding="utf-8") as f:
            f.write(content)
        return content

    # ── Google Docs ─────────────────────────────────────────────────────────

    def export_google_docs(self, creds_path: str) -> dict:
        """Exporta la transcripción (o adaptación) a Google Docs.

        Args:
            creds_path: Ruta al archivo client_secret.json de Google OAuth.

        Returns:
            dict: {"url": str} en éxito, {"error": str} en fallo.
        """
        content = "Transcripción automática — puede contener errores. No constituye acta oficial.\n\n" + self.last_text
        kind = "Transcripcion"
        if self.adapt_text:
            content = self.adapt_text
            kind = "Adaptacion"

        base = f"{self._base_name()}_{self._timestamp()}"
        title = f"{base} - {kind} - AudioClass"

        from audioclass_core import GoogleDocsExporter

        exporter = GoogleDocsExporter(creds_path)
        if not exporter.is_configured():
            return {"error": "Configura tus credenciales OAuth y pulsa Conectar en Configuración."}

        return exporter.export(title, content)


# ── I18n del wizard ─────────────────────────────────────────────────────────
# Cadenas del wizard movidas aquí desde audioclass_v91._open_guide para
# internacionalización. El proyecto tiene locales/i18n.py pero el wizard
# embebía todo el texto hardcodeado.


WIZARD_GUIDE_TEXT = """¿CÓMO USAR AUDIOCLASS? (sin saber de computadoras)

AudioClass hace 3 cosas por ti:
1. GRABA tu clase con el micrófono.
2. TRANSCRIBE lo que dijo el profesor (convierte la voz en texto).
3. ANALIZA el texto con inteligencia artificial (resúmenes, guías, exámenes).

──────────────────────────────────────────────
PASO 1 — GRABA TU CLASE
──────────────────────────────────────────────
• Pulsa el botón rojo "Grabar mi clase".
• Mantén silencio los primeros segundos (así la app aprende el ruido del aula).
• Cuando termines, pulsa "Detener".
• La app mejora el audio automáticamente (quita ruido y silencios).

──────────────────────────────────────────────
PASO 2 — TRANSCRIBE (la voz se vuelve texto)
──────────────────────────────────────────────
• Pulsa "Transcribir" y espera.
• El texto aparecerá en la pantalla.
• Si quieres que cada frase lleve su hora, pulsa "Con tiempos".
• Modo local = rápido y sin internet. Modo cloud = más preciso.

──────────────────────────────────────────────
PASO 3 — ANALIZA CON INTELIGENCIA ARTIFICIAL
──────────────────────────────────────────────
• Pulsa "Análisis Académico Profundo": obtienes resumen, tesis,
  ideas principales, datos importantes y registro de lo filtrado.
• Otras opciones: Resumen, Guía de estudio, Tarjetas,
  Preguntas de examen, Mapa conceptual, Texto limpio, Cronología.
• Esto usa Gemini (necesita tu API Key, gratuita en aistudio.google.com/app/apikey).

──────────────────────────────────────────────
PASO 4 — GUARDA O COMPARTE
──────────────────────────────────────────────
• "Guardar PDF" crea un archivo PDF de tu transcripción.
• "Google Docs" crea un documento en tu Google Drive.
• Todo se guarda solo en tu carpeta: ~/AudioClass_Recordings

──────────────────────────────────────────────
MODO FÁCIL (recomendado)
──────────────────────────────────────────────
• Activa el interruptor verde "MODO FÁCIL" arriba.
• Grabas -> Detienes -> la app hace TODO sola (procesa, transcribe y analiza).

CONSEJOS:
• La primera vez, Whisper descarga un modelo pequeño (tardará unos minutos).
• Puedes cambiar perfil de audio, modelo y más en "Configuración".
• Si algo falla, pulsa "Cancelar" y vuelve a intentarlo.
"""


def extract_study_data(text: str) -> dict:
    """Extrae datos de estudio (tarjetas, quiz, glosario) desde texto de adaptación.

    Lógica pura sin dependencias de GUI: se puede testear sin widgets.

    Args:
        text: Texto de la adaptación académica.

    Returns:
        dict con claves:
        - cards: list[tuple[str, str]] — (pregunta, respuesta)
        - quiz: list[tuple[str, str]] — preguntas de examen
        - glossary: list[tuple[str, str]] — (término, definición)
    """
    text = text or ""
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    cards: list[tuple[str, str]] = []
    quiz_items: list[tuple[str, str]] = []
    glossary_items: list[tuple[str, str]] = []

    for idx, line in enumerate(lines):
        # Preguntas de examen o autoevaluacion
        if line.startswith("¿") or line.endswith("?") or line.lower().startswith("pregunta"):
            ans = (
                lines[idx + 1]
                if idx + 1 < len(lines) and not lines[idx + 1].endswith("?")
                else "Revisa la sección de apuntes para profundizar."
            )
            quiz_items.append((line, ans))
            cards.append((line, ans))
        # Glosario o conceptos clave con formato Termino: definicion
        elif ":" in line and not line.startswith("http"):
            parts = line.split(":", 1)
            term = parts[0].strip(" *#-•1234567890.)")
            defn = parts[1].strip()
            if 2 <= len(term) <= 60 and len(defn) > 5:
                glossary_items.append((term, defn))
                cards.append((f"¿Qué es {term}?", defn))

    if not cards and len(lines) > 0:
        for i, p in enumerate(lines[:8]):
            if len(p) > 25:
                cards.append((f"Concepto #{i + 1}", p))

    return {"cards": cards, "quiz": quiz_items, "glossary": glossary_items}


def select_study_tab(title: str) -> str:
    """Selecciona la pestaña de estudio según el título de la plantilla.

    Args:
        title: Nombre de la plantilla de adaptación.

    Returns:
        str: Nombre de pestaña ("Tarjetas", "Quiz", "Glosario", "Apuntes").
    """
    t_low = title.lower()
    if "tarjeta" in t_low or "anki" in t_low:
        return "Tarjetas"
    elif "examen" in t_low or "quiz" in t_low or "pregunta" in t_low:
        return "Quiz"
    elif "glosario" in t_low or "termin" in t_low:
        return "Glosario"
    return "Apuntes"
