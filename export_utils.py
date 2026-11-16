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
        ("Implicacion o Aplicabilidad", r"implicaci[oó]n\s+o\s+aplicabilidad"),
        ("Implicacion", r"implicaci[oó]n"),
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
            inline = re.sub(r"^[.:*\-#•]+", "", stripped[m.end() :]).strip()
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
