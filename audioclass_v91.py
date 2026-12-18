#!/usr/bin/env python3
"""
AudioClass v9.1 — Edición Académica Profesional
================================================
Para personas que no saben de terminales ni programación.
Todo se controla con botones. Todo se guarda solo.

Novedades v9.1:
• Prompt académico de élite: filtro cognitivo con identificación de orador principal,
  extracción de tesis, pilares, evidencia dura y registro de filtrado
• Transcripción condicionada para priorizar voz del docente
• Pipeline de audio profesional con 4 perfiles preconfigurados
• Modo Fácil: Grabar -> Procesar -> Transcribir -> Analizar (1 botón)
• Motor Local (Tiny/Base/Small) + Cloud Colab (Medium/Large-v3)
• Adaptación Inteligente vía Gemini API (Google AI Studio)
• Segmentación automática para textos largos (sin caídas de servidor)

Para compilar:
    pyinstaller AudioClass.spec --clean --noconfirm
"""

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import warnings
from datetime import datetime, timedelta


# ─── EXE SIN CONSOLA: red de seguridad para stdout/stderr ──────────────────
# PyInstaller con console=False (y pythonw) dejan sys.stdout/sys.stderr en
# None: cualquier libreria que escriba a stdout (p. ej. tqdm dentro de whisper)
# reventaria con AttributeError ('NoneType' object has no attribute 'write').
# El motor ya llama a whisper con verbose=None para no escribir nada, pero este
# sumidero nulo protege de cualquier otra escritura accidental.
class _NullWriter:
    def write(self, *a, **k):
        """Metodo interno: write."""
        return 0

    def flush(self, *a, **k):
        """Metodo interno: flush."""
        pass

    def writelines(self, *a, **k):
        """Metodo interno: writelines."""
        pass

    def isatty(self):
        """Metodo interno: isatty."""
        return False


if sys.stdout is None:
    sys.stdout = _NullWriter()
if sys.stderr is None:
    sys.stderr = _NullWriter()

# ─── LOGGING ROTATIVO ────────────────────────────────────────────────────────
# Todo error no critico se registra en ~/AudioClass_Recordings/logs/audioclass.log
# (con rotacion a 2 MB x 3 copias) para poder diagnosticar fallos del usuario
# sin depender de que vea la pantalla. Las excepciones se registran con su
# traceback completo; la UI muestra solo un mensaje breve.
# Logging rotativo centralizado en audioclass_core.py (mejora #9)
import numpy as np

from audioclass_core import log_exc, log_info

try:
    import sounddevice as sd
except Exception:
    # Sin PortAudio disponible (p.ej. Linux sin libportaudio2, o maquina sin
    # driver de audio): la GUI arranca igual y los tests GUI pasan; los
    # flujos de grabar/medir microfono ya tienen try/except propios y daran
    # un error claro en su contexto en vez de tumbar la app en el import.
    sd = None
from scipy.io import wavfile

# --- Verificacion de calidad de audio y solucionador de errores de sonido ---
from audio_quality_checker import check_audio_quality, check_wav_file, format_report_text
from sound_error_solver import format_fix_report, solve_audio_issues, suggest_manual_actions

AUDIO_QA = True

# ─── UI ─────────────────────────────────────────────────────────────────────
import tkinter as tk

try:
    import customtkinter as ctk

    CTK = True
    ctk.set_appearance_mode("dark")
    _CTK_THEME = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "audioclass_theme.json")
    try:
        ctk.set_default_color_theme(_CTK_THEME if os.path.exists(_CTK_THEME) else "gold")
    except Exception:
        ctk.set_default_color_theme("gold")
    from tkinter import filedialog
except ImportError:
    import tkinter as ctk
    from tkinter import filedialog, scrolledtext, ttk

    CTK = False

try:
    import matplotlib

    matplotlib.use("TkAgg")

    MPL = True
except ImportError:
    MPL = False

warnings.filterwarnings("ignore")

# ═══════════════════════════════════════════════════════════════════════════════
# CONFIGURACIÓN GLOBAL Y PERSISTENTE
# ═══════════════════════════════════════════════════════════════════════════════
APP_NAME = "AudioClass"
APP_VER = "9.2 Académica"
SAMPLE_RATE = 16000
CHANNELS = 1
DTYPE = np.float32
CHUNK_DUR = 0.1  # 100 ms por bloque: reduce desbordamientos (estatica/cortes)
CHUNK_SIZE = int(SAMPLE_RATE * CHUNK_DUR)
VISUAL_SAMPLES = int(SAMPLE_RATE * 2.0)
# Pre-check de microfono antes de grabar: mide ~1.5 s de entrada y, si el p90
# del RMS queda bajo el umbral (calibrado con optimizar_mic.py: SILENCIO < 0.005,
# DEBIL < 0.03, voz real >= 0.03), muestra una advertencia visible pidiendo
# confirmacion antes de empezar (evita clases grabadas casi en silencio).
MIC_PROBE_SECONDS = 1.5
MIC_PROBE_P90_MIN = 0.01

from audioclass_core import get_output_dir

OUTPUT_DIR = get_output_dir()


def _sweep_stale_temps(max_age=3600):
    """Borra temporales de grabacion (ac_rec_*.raw) abandonados por cierres
    abruptos, apagados o bloqueos. Solo los mas viejos que max_age segundos:
    uno reciente puede pertenecer a una grabacion en curso."""
    try:
        now = time.time()
        tdir = tempfile.gettempdir()
        for fn in os.listdir(tdir):
            if fn.startswith("ac_rec_") and fn.endswith(".raw"):
                p = os.path.join(tdir, fn)
                try:
                    if now - os.path.getmtime(p) > max_age:
                        os.remove(p)
                except OSError:
                    pass
    except Exception:
        pass


# Configuración: fuente única en config_manager. Se re-exporta aquí en un solo
# bloque para evitar los 3 imports con aliases de antes y preservar la API que
# usan los tests (ac.CONFIG_PATH, ac.load_config, ac.save_config).
from config_manager import (
    DEFAULT_CONFIG,
)
from config_manager import (
    OUTPUT_DIR as _CM_OUTPUT_DIR,
)
from config_manager import (
    get_colab_model as _get_colab_model,
)
from config_manager import (
    load_config as _cm_load_config,
)
from config_manager import (
    save_config as _cm_save_config,
)
from config_manager import (
    set_colab_model as _set_colab_model,
)

# OUTPUT_DIR/CONFIG_PATH de este namespace (tests overridean ac.CONFIG_PATH).
OUTPUT_DIR = _CM_OUTPUT_DIR
CONFIG_PATH = os.path.join(OUTPUT_DIR, "audioclass_config.json")


def load_config(path=None):
    """Carga la config; usa ac.CONFIG_PATH salvo override (tests lo redirigen)."""
    return _cm_load_config(path=path or CONFIG_PATH)


def save_config(cfg, path=None):
    """Guarda la config; usa ac.CONFIG_PATH salvo override (tests lo redirigen)."""
    return _cm_save_config(cfg, path=path or CONFIG_PATH)


# ── Tema y colores (extraidos a theme.py) ───────────────────────────────
from theme import (
    PALETTES,
)
from theme import (
    btn_text_color as _btn_text_color,
)
from theme import (
    resolve_fonts as _resolve_fonts,
)

C = PALETTES["dark"].copy()

# ── Modulos extraidos ──────────────────────────────────────────────────
from config_dialog import ConfigDialogMixin
from services.mic_service import MicService, MicTestMixin
from services.recording_service import RecordingMixin, RecordingService
from services.update_service import UpdateDialogMixin, UpdateService
from toast_ui import ToastMixin

try:
    from waveform_widget import WaveformPlayer
except ImportError:
    WaveformPlayer = None


# ── Tipografia ────────────────────────────────────────────────────────────────
def _load_bundled_fonts():
    """Registra las fuentes DejaVu empaquetadas (assets/) para Tk/CTk."""
    try:
        if not CTK:
            return
        base = os.path.dirname(os.path.abspath(__file__))
        if getattr(sys, "frozen", False):
            base = getattr(sys, "_MEIPASS", "") or os.path.dirname(os.path.abspath(sys.executable))
        for f in ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"):
            p = os.path.join(base, "assets", f)
            if os.path.exists(p):
                ctk.FontManager.load_font(p)
    except Exception:
        pass


# DEFAULT_CONFIG, _SECRET_FIELDS, _encrypt_secret, _decrypt_secret,
# load_config, save_config — importados de config_manager.py arriba
# _encrypt_secret, _decrypt_secret — importados de config_manager.py arriba
# _SECRET_FIELDS importado de config_manager.py arriba

# load_config y save_config importados de config_manager.py arriba

# ═══════════════════════════════════════════════════════════════════════════════
# NUCLEO DE PROCESAMIENTO — extraido a audioclass_core.py (mejora #9)
# Se importa aqui para que toda la UI y los tests sigan usando los mismos
# nombres (AudioPipeline, LocalWhisperEngine, ...) sin cambios.
# ═══════════════════════════════════════════════════════════════════════════════
from audioclass_core import (
    AudioPipeline,
    CloudColabEngine,
    GeminiAdaptationEngine,
    GoogleDocsExporter,
    LocalWhisperEngine,
    OllamaAdaptationEngine,
    OpenAIAdaptationEngine,
    SherpaParakeetEngine,
)
from services.transcription_service import TranscriptionService
from transcription_engines import build_local_engine

# Plugin system for custom templates
try:
    from plugin_manager_ui import PluginManagerDialog
    from template_plugins import PluginManager, get_plugin_manager

    PLUGIN_SYSTEM_AVAILABLE = True
except ImportError:
    PLUGIN_SYSTEM_AVAILABLE = False
# ═══════════════════════════════════════════════════════════════════════════════
# UI PRINCIPAL — AudioClass v9.1 (continuación)
# ═══════════════════════════════════════════════════════════════════════════════

# Simbolos tipograficos comunes -> sustituto ASCII. Solo se aplican como
# compatibilidad cuando NO hay fuente Unicode (con DejaVu no hacen falta).
_PDF_FALLBACK_CHARS = {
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

_GDOCS_IMPORTABLE = None


def _gdocs_importable():
    """True si google-auth-oauthlib + googleapiclient estan instalados
    (necesarios para exportar a Google Docs). En el exe de distribucion NO
    viajan por defecto: el boton se desactiva con mensaje claro en lugar de
    fallar al pulsarlo. Lazy + cache para no pagar el import al arrancar."""
    global _GDOCS_IMPORTABLE
    if _GDOCS_IMPORTABLE is None:
        try:
            import google.oauth2.credentials
            import google_auth_oauthlib
            import googleapiclient

            _GDOCS_IMPORTABLE = True
        except Exception:
            _GDOCS_IMPORTABLE = False
    return _GDOCS_IMPORTABLE


def _input_devices():
    """[(id, nombre)] de los microfonos disponibles (dispositivos de entrada
    activos de PortAudio). Vacio si no se pueden enumerar. Se usa para el
    selector de microfono de Configuracion."""
    try:
        import sounddevice as sd

        return [(i, str(d["name"])) for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] >= 1]
    except Exception:
        return []


def _mic_device_id_for(cfg):
    """Id de sounddevice del microfono configurado (por nombre), o None para
    usar el predeterminado del sistema. Se re-resuelve en cada uso por si el
    dispositivo cambio (desenchufado, reordenado, nombre del driver distinto):
    primero coincidencia exacta del nombre, luego parcial. Si el microfono
    configurado ya no existe, cae al default. Vacio = predeterminado del
    sistema (la deteccion explicita de microfono externo la hace el asistente
    y se persiste como nombre). cfg es el dict de config (los stubs de tests
    pasan {})."""
    name = str((cfg or {}).get("mic_device") or "").strip()
    if not name:
        return None
    if name.lower() in ("default", "predeterminado", "predeterminado del sistema"):
        return None
    try:
        import sounddevice as sd

        devs = sd.query_devices()
        for i, d in enumerate(devs):
            if d["max_input_channels"] >= 1 and str(d["name"]) == name:
                return i
        for i, d in enumerate(devs):
            if d["max_input_channels"] >= 1 and name.lower() in str(d["name"]).lower():
                return i
    except Exception:
        pass
    return None


def _find_best_mic():
    """Busca automaticamente el microfono con mejor senal entre todos los
    dispositivos de entrada. Prueba multiples sample rates y selecciona
    el dispositivo que tenga mayor RMS p90 sin ser corrupto (< 10.0).
    Devuelve (device_id, p90) o (None, 0.0) si ninguno tiene senal.

    Usa sd.InputStream (el mismo camino de PortAudio que el resto de la app
    y que los tests mockean), NO sd.rec/sd.wait: asi el auto-detect del
    pre-check es determinista en headless/CI y no abre una segunda via de
    I/O real no controlada."""
    try:
        import numpy as _np
        import sounddevice as sd

        devs = sd.query_devices()
        best_id = None
        best_p90 = 0.0
        DUR = 0.5
        # Sample rates a probar (en orden de preferencia)
        SR_TO_TRY = [SAMPLE_RATE, 44100, 48000]
        for i, d in enumerate(devs):
            if d["max_input_channels"] < 1:
                continue
            if "Altavoz" in str(d["name"]) or "output" in str(d["name"]).lower():
                continue
            for sr in SR_TO_TRY:
                try:
                    collected = []

                    def _cb(indata, frames, ti, status, _c=collected):
                        _c.append(indata.copy().flatten())

                    with sd.InputStream(
                        samplerate=sr,
                        channels=1,
                        dtype="float32",
                        device=i,
                        blocksize=int(0.1 * sr),
                        callback=_cb,
                    ):
                        time.sleep(DUR)
                    flat = _np.concatenate(collected).flatten().astype(_np.float64) if collected else _np.zeros(0)
                    if len(flat) == 0:
                        continue
                    # Verificar que no sea datos corruptos (WDM-KS puede
                    # devolver enteros enormes en vez de float32)
                    peak_val = float(_np.max(_np.abs(flat)))
                    if peak_val > 10.0:
                        continue  # Datos corruptos, skip
                    win = int(0.1 * sr)
                    frames = []
                    for j in range(0, len(flat) - win, win // 2):
                        chunk = flat[j : j + win]
                        rms = float(_np.sqrt(_np.mean(chunk**2)))
                        frames.append(rms)
                    if frames:
                        p90 = float(_np.percentile(frames, 90))
                        is_ext = any(
                            k in str(d["name"]).lower() for k in ("usb", "headset", "auricular", "wireless", "extern")
                        )
                        score = p90 * (1.3 if is_ext else 1.0)
                        if score > best_p90:
                            best_p90 = score
                            best_id = i
                except Exception:
                    continue
        return best_id, best_p90
    except Exception:
        return None, 0.0


def _same_mic(a, b):
    """True si dos nombres de microfono se refieren al mismo dispositivo:
    coincidencia exacta (case-insensitive) o comparten la parte del driver
    entre parentesis (p. ej. PortAudio 'Varios micrófonos (Realtek(R) Audio)'
    vs CoreAudio 'Micrófono (Realtek(R) Audio)')."""
    if not a or not b:
        return False
    a, b = str(a).strip().lower(), str(b).strip().lower()
    if a == b:
        return True
    try:
        import re

        ga = set(re.findall(r"\(([^()]*)\)", a))
        gb = set(re.findall(r"\(([^()]*)\)", b))
        return bool(ga & gb)
    except Exception:
        return False


class App(ToastMixin, UpdateDialogMixin, ConfigDialogMixin, MicTestMixin, RecordingMixin, ctk.CTk if CTK else tk.Tk):
    """Aplicacion principal de AudioClass v9.1.

    Interfaz grafica para grabar, transcribir y exportar clases universitarias.
    Soporta transcripcion local (faster-whisper/openai-whisper) y remota
    (Gemini/OpenAI API/Colab).

    Hereda de RecordingMixin para la logica de grabacion y usa
    export_utils para generacion de documentos.

    Attributes:
        config: Dict de configuracion persistente.
        pipeline: AudioPipeline para procesamiento de audio.
        recording: bool, True si esta grabando.
        last_text: str, ultimo texto transcrito.
        last_segments: list, ultimos segmentos con timestamps.
        last_model: str, modelo utilizado en la ultima transcripcion.
    """

    def _set_app_icon(self):
        """Aplica el icono de la app para barra de tareas/miniatura."""
        try:
            here = os.path.dirname(os.path.abspath(__file__))
            bases = [here]
            if getattr(sys, "frozen", False):
                meipass = getattr(sys, "_MEIPASS", here)
                bases.extend([meipass, os.path.dirname(os.path.abspath(sys.executable))])
            candidates = []
            for base in bases:
                candidates.extend(
                    [
                        os.path.join(base, "assets", "audioclass_icon.png"),
                        os.path.join(base, "AudioClass.AppDir", "AudioClass.png"),
                        os.path.join(base, "AudioClass.png"),
                    ]
                )
            icon_path = next((p for p in candidates if os.path.exists(p)), None)
            if not icon_path:
                return
            # CTk/Tk usa iconphoto (PNG). Guardar referencia para evitar GC.
            try:
                from PIL import Image, ImageTk

                img = Image.open(icon_path)
                self._app_icon_img = ImageTk.PhotoImage(img)
                self.iconphoto(True, self._app_icon_img)
            except Exception:
                try:
                    import tkinter as _tk

                    self._app_icon_img = _tk.PhotoImage(file=icon_path)
                    self.iconphoto(True, self._app_icon_img)
                except Exception:
                    pass
            if sys.platform.startswith("win"):
                for base in bases:
                    ico = os.path.join(base, "assets", "audioclass_icon.ico")
                    if os.path.exists(ico):
                        try:
                            self.iconbitmap(ico)
                            break
                        except Exception:
                            pass
        except Exception:
            pass

    def __init__(self):
        """Metodo interno: init  ."""
        try:
            import pyi_splash

            pyi_splash.close()
        except ImportError:
            pass
        try:
            if CTK:
                super().__init__()
            else:
                ctk.Tk.__init__(self)
                self.configure(bg=C["bg"])

            self.title(f"{APP_NAME} v{APP_VER}")
            self._set_app_icon()

            # Sistema de diseño: fuentes (serif/sans/mono) y tema persistente
            self.FH, self.FB, self.FM = _resolve_fonts()
            _load_bundled_fonts()

            self.config = load_config()

            # Manejar tema: 'auto' sigue el tema del sistema
            theme_setting = self.config.get("theme", "auto")
            self._theme_watcher_active = False

            if theme_setting == "auto":
                from theme import detect_system_theme

                system_theme = detect_system_theme()
                self.dark = system_theme == "dark"
            else:
                self.dark = theme_setting == "dark"

            C.clear()
            C.update(PALETTES["dark" if self.dark else "light"])
            if CTK:
                ctk.set_appearance_mode("dark" if self.dark else "light")

            # Ventana adaptativa: cabe en pantallas pequenas (1366x768) y
            # aprovecha las grandes. Antes fijaba 1450x1050 y en pantallas
            # menores el editor de transcripcion quedaba recortado fuera de
            # vista (el grid no comprime por debajo del tamano natural).
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            # h = sh - 70: descuenta la barra de tareas (~40px) y la de titulo
            # (~31px) para que la ventana NUNCA quede parcialmente fuera de
            # pantalla (antes el borde inferior quedaba negro en la captura).
            w = min(1450, max(900, sw))
            h = min(1050, max(600, sh - 70))
            # Modo compacto para pantallas pequenas: el contenido natural del
            # grid (~950px) no cabe en 1366x768, asi que se ocultan piezas de
            # cromo (banner de siguiente paso, subtitulo de Modo Facil, pie de
            # salida) y se encogen waveform y editor para que la transcripcion
            # quede visible.
            self._compact = bool(sh < 950)
            if self.config.get("first_run", True):
                # Asistente de bienvenida: ventana compacta que quepa en
                # portatiles (la principal se restaura al terminar).
                self.geometry("1120x720")
                self.minsize(900, 560)
            else:
                # Centrar en la pantalla (y con margen para la barra de tareas).
                px = max(0, (sw - w) // 2)
                py = max(0, (sh - 40 - h) // 2)
                self.geometry(f"{w}x{h}+{px}+{py}")
                self.minsize(1000, 620)
            if CTK:
                # El root de CTk usa por defecto el gris del tema; pintarlo con
                # la paleta activa para que el fondo nunca quede negro.
                try:
                    self.configure(fg_color=C["bg"])
                except Exception:
                    pass

            self.recording = False
            self._stop_done = False  # idempotencia de _stoprec (doble clic)
            self._proc_active = False  # _procsave en curso (race con _close)
            self.buffer = []
            self.buffer_lock = threading.Lock()
            self.vizbuf = np.zeros(VISUAL_SAMPLES, dtype=np.float32)
            self.last_path = None
            self.last_text = ""
            self.last_segments = []
            self.last_model = "Whisper"
            self.cancel = False
            self.stop_ev = threading.Event()
            self.q = queue.Queue()
            # Estabilidad: limpiar temporales abandonados de sesiones previas
            _sweep_stale_temps()
            self.history = []
            self.sel = None
            self.compile_buffer = []
            self._themeable = []  # superficies registradas para re-mapear en _apply_palette
            self._gold_bars = []  # barras de progreso doradas (pbar, vu_bar)
            self._pulse_active = False
            self._pulse_after = None
            self._next_guide_step = 1
            self._transcribing = False
            self._trans_start = 0.0
            self._trans_msg = ""
            self._pending_trans = None
            self._pending_after = None
            self._last_trans_req = (False, False)  # ultima peticion (timestamps, auto_adapt) para Reintentar
            self._audio_overflows = 0
            self.vu_clips = 0
            self.vu_low = 0
            self.vu_rms_hist = []  # historial RMS para detectar estatica (audio sin voz)
            self.vu_static = False  # flag: se detecto nivel constante (estatica)
            self.vu_rms_hist_full = []  # historial RMS ultimos 10 s (125 lecturas) para mini-grafico
            self.vu_sens = float(self.config.get("vu_sensitivity", 0.25))  # umbral CV de sensibilidad

            self.transcription_service = TranscriptionService(self.config, on_model_loaded=self._on_model_loaded)
            self.transcription_service.build()
            self.mic_service = MicService(self)
            self.recording_service = RecordingService(self)
            self.update_service = UpdateService(self)
            try:
                from locales.i18n import load_language_from_config, t

                load_language_from_config(self.config)
                self.t = t
            except Exception:
                self.t = lambda k, **kw: k
            self.cloud_engine = CloudColabEngine(
                self.config.get("colab_url", ""),
                self.config.get("colab_key", ""),
                self.config.get("whisper_language", "es"),
            )
            self.docs_exporter = GoogleDocsExporter(self.config.get("google_creds_path", ""))

            if self.config.get("first_run", True):
                self._show_wizard()
            else:
                self._build_main_ui()

            # Iniciar watcher de tema si está en modo auto
            if self.config.get("theme") == "auto":
                self._start_theme_watcher()

            self._poll()
            self._check_for_updates_async()
            self.after(800, self._check_crash_recovery)
            self.after(1200, lambda: self._check_mic_health(silent=True))
            self.protocol("WM_DELETE_WINDOW", self._close)

        except Exception as e:
            self._fatal(e)

    def _fatal(self, e):
        """Muestra un dialogo de error critico y cierra la app."""
        err_msg = f"No se pudo iniciar AudioClass:\n\n{e}\n\n{traceback.format_exc()}"
        print(f"Error fatal: {err_msg}", file=sys.stderr)
        try:
            import tkinter.messagebox as mb

            mb.showerror("Error fatal", err_msg)
        except Exception:
            pass
        sys.exit(1)

    def _msg(self, kind, title, msg):
        """Muestra un dialogo informativo o de advertencia."""
        import tkinter.messagebox as mb

        if kind == "error":
            mb.showerror(title, msg)
        elif kind == "warning":
            mb.showwarning(title, msg)
        else:
            mb.showinfo(title, msg)

    def _ask(self, t, m):
        """Pregunta al usuario si/no y devuelve la respuesta."""
        import tkinter.messagebox as mb

        return mb.askyesno(t, m)

    def _btn(self, p, txt, cmd, **kw):
        """Crea un boton CTkButton en el parent dado."""
        d = {"font": (self.FB, 12), "corner_radius": 10, "height": 40}
        d.update(kw)
        no_theme = d.pop("no_theme", False)
        # Unificacion de tema: sin fg_color explicito, el boton usaba el azul
        # por defecto del tema CTk (fuera de paleta) y texto gray60 al estar
        # disabled (contraste ~2:1 sobre azul). Default = C["button"] de la
        # paleta y registro para re-tematizado claro/oscuro.
        if not d.get("fg_color"):
            d["fg_color"] = C["button"]
        if CTK:
            w = ctk.CTkButton(p, text=txt, command=cmd, **d)
            # Texto de contraste segun el fondo del boton (WCAG AA): oscuro
            # sobre fondos claros, blanco sobre fondos oscuros.
            fg = d.get("fg_color")
            if fg and fg != "transparent":
                try:
                    w.configure(text_color=_btn_text_color(fg), text_color_disabled=C["muted"])
                except Exception:
                    pass
            # Registrar los botones para re-tematizarlos en el cambio
            # claro/oscuro (igual que _lbl/_frame). Los que usan colores
            # fijos (hover literales, estado dinamico) no se registran.
            if not no_theme:
                key = self._palette_key(fg)
                if key:
                    self._themeable.append(("btn", w, key))
            return w
        b = ctk.Button(p, text=txt, command=cmd, font=d.get("font"))
        if "state" in d:
            b.config(state=d["state"])
        if "fg_color" in d:
            b.config(bg=d["fg_color"], fg=_btn_text_color(d["fg_color"]))
        return b

    def _lbl(self, p, txt, **kw):
        # theme_key fuerza la clave de paleta cuando dos colores comparten hex
        # en un tema (p. ej. head_text == text en oscuro) y el remapeo claro/
        # oscuro iria a la clave equivocada.
        """Crea un label CTkLabel en el parent dado."""
        tkey = kw.pop("theme_key", None)
        if CTK:
            w = ctk.CTkLabel(p, text=txt, **kw)
            col = kw.get("text_color", C["text"])
            if col:
                key = tkey or self._palette_key(col)
                if key:
                    self._themeable.append(("label", w, key))
            return w
        w = ctk.Label(p, text=txt, font=kw.get("font", (self.FB, 11)), bg=C["card"], fg=C["text"])
        self._themeable.append(("label", w, self._palette_key(C["text"])))
        return w

    def _entry(self, p, **kw):
        """Crea un campo de entrada CTkEntry en el parent dado."""
        if CTK:
            return ctk.CTkEntry(p, **kw)
        return ctk.Entry(p, font=kw.get("font", (self.FB, 11)), bg=C["card"], fg=C["text"], insertbackground=C["text"])

    @property
    def _C(self):
        """Acceso a la paleta activa para mixins y helpers externos."""
        return C

    def _palette_key(self, value, forced=None):
        """Convierte un color a su CLAVE de paleta activa (primera coincidencia).
        Registrar la clave (no el valor) hace el re-mapeo de tema inequívoco
        aunque dos claves compartan el mismo hex (p. ej. bg==header en oscuro).
        forced permite fijar la clave en casos ambiguos (theme_key="header")."""
        if forced:
            return forced
        if value in (None, "transparent", ""):
            return None
        cur = PALETTES["dark" if self.dark else "light"]
        for k, v in cur.items():
            if v == value:
                return k
        return None

    def _frame(self, p, **kw):
        """Crea un frame CTkFrame en el parent dado."""
        if CTK:
            # Diseno: las tarjetas (frames con fondo) llevan un borde sutil
            # para separar visualmente secciones sin depender solo del color.
            tkey = kw.pop("theme_key", None)
            if kw.get("fg_color") not in (None, "transparent"):
                kw.setdefault("border_width", 1)
                kw.setdefault("border_color", C["border"])
            kw.setdefault("corner_radius", 12)
            w = ctk.CTkFrame(p, **kw)
            fg = kw.get("fg_color")
            if fg not in (None, "transparent"):
                self._themeable.append(("frame", w, self._palette_key(fg, tkey)))
            return w
        w = ctk.Frame(p, bg=C["card"])
        self._themeable.append(("frame", w, self._palette_key(C["card"])))
        return w

    def _show_wizard(self):
        # Contenedor del asistente: cuerpo desplazable (fila 0) + barra de
        # acciones SIEMPRE visible (fila 1). La barra se crea primero y va
        # fuera del scroll: antes, en pantallas no muy grandes, el boton
        # "Comenzar" quedaba fuera de la vista sin forma de llegar a el
        # (cuello de botella: no se podia continuar).
        """Metodo interno: show wizard."""
        self.wizard = ctk.CTkFrame(self, fg_color=C["bg"]) if CTK else ctk.Frame(self, bg=C["bg"])
        self.wizard.pack(fill="both", expand=True)
        self.wizard.grid_rowconfigure(0, weight=1)
        self.wizard.grid_columnconfigure(0, weight=1)

        _wparent = self.wizard
        bar = self._frame(_wparent, fg_color=C["card"], border_width=1, border_color=C["border"])
        bar.grid(row=1, column=0, sticky="ew")
        self._lbl(
            bar,
            "No te preocupes: todo esto se puede cambiar después en Configuración.",
            font=(self.FB, 11),
            text_color=C["muted"],
        ).pack(side="left", padx=(24, 12), pady=14)
        self._btn(
            bar,
            "Comenzar a usar AudioClass",
            self._finish_wizard,
            width=320,
            height=48,
            font=(self.FB, 16, "bold"),
            fg_color=C["accent"],
            hover_color=C["accent_hover"],
        ).pack(side="right", padx=(12, 24), pady=10)

        # Cuerpo DESPLAZABLE (CTK: CTkScrollableFrame; fallback tk: Canvas+Scrollbar)
        if CTK:
            body = ctk.CTkScrollableFrame(
                _wparent, fg_color=C["bg"], corner_radius=0, scrollbar_button_color=C["border"]
            )
            body.grid(row=0, column=0, sticky="nsew")
        else:
            from tkinter import Canvas, Scrollbar

            canvas = Canvas(_wparent, bg=C["bg"], highlightthickness=0)
            sbar = Scrollbar(_wparent, orient="vertical", command=canvas.yview)
            canvas.configure(yscrollcommand=sbar.set)
            canvas.grid(row=0, column=0, sticky="nsew")
            sbar.grid(row=0, column=1, sticky="ns")
            body = ctk.Frame(canvas, bg=C["bg"])
            body_id = canvas.create_window((0, 0), window=body, anchor="nw")

            def _on_body_conf(_e):
                """Metodo interno: on body conf."""
                canvas.configure(scrollregion=canvas.bbox("all"))

            body.bind("<Configure>", _on_body_conf)

            def _on_canvas_conf(e):
                """Metodo interno: on canvas conf."""
                canvas.itemconfigure(body_id, width=e.width)

            canvas.bind("<Configure>", _on_canvas_conf)
            canvas.bind("<MouseWheel>", lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"))
            body.bind("<MouseWheel>", lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"))

        body.grid_columnconfigure(0, weight=1)

        self._lbl(body, "¡Bienvenido a AudioClass!", font=(self.FH, 30, "bold"), text_color=C["accent"]).pack(
            pady=(34, 8)
        )
        self._lbl(body, "Configuración rápida — 2 minutos y listo", font=(self.FB, 14), text_color=C["muted"]).pack(
            pady=(0, 22)
        )

        f0 = self._frame(body, fg_color=C["card"])
        f0.pack(fill="x", padx=100, pady=10)
        self._lbl(f0, "1. ¿Cómo quieres empezar?", font=(self.FH, 14, "bold")).pack(anchor="w", padx=20, pady=(15, 5))
        self._lbl(
            f0,
            "La vista simple oculta las opciones avanzadas y muestra solo lo esencial.",
            font=(self.FB, 11),
            text_color=C["muted"],
        ).pack(anchor="w", padx=20, pady=(0, 10))

        self.wiz_level = ctk.StringVar(value="nuevo")
        if CTK:
            ctk.CTkRadioButton(
                f0,
                text="Soy nuevo — vista simple (recomendado)",
                variable=self.wiz_level,
                value="nuevo",
                font=(self.FB, 12),
                fg_color=C["accent"],
            ).pack(anchor="w", padx=30, pady=5)
            ctk.CTkRadioButton(
                f0,
                text="Soy avanzado — quiero ver todas las opciones",
                variable=self.wiz_level,
                value="avanzado",
                font=(self.FB, 12),
                fg_color=C["accent"],
            ).pack(anchor="w", padx=30, pady=5)
        else:
            ctk.Radiobutton(
                f0,
                text="Soy nuevo - vista simple (recomendado)",
                variable=self.wiz_level,
                value="nuevo",
                bg=C["card"],
                fg=C["text"],
                selectcolor=C["accent"],
            ).pack(anchor="w", padx=30, pady=5)
            ctk.Radiobutton(
                f0,
                text="Soy avanzado - quiero ver todas las opciones",
                variable=self.wiz_level,
                value="avanzado",
                bg=C["card"],
                fg=C["text"],
                selectcolor=C["accent"],
            ).pack(anchor="w", padx=30, pady=5)

        f1 = self._frame(body, fg_color=C["card"])
        f1.pack(fill="x", padx=100, pady=10)
        self._lbl(f1, "2. ¿Dónde vas a grabar tus clases?", font=(self.FH, 14, "bold")).pack(
            anchor="w", padx=20, pady=(15, 5)
        )
        self._lbl(
            f1,
            "Elige el que mejor se parezca a tu sala. AudioClass ajusta el audio solo.",
            font=(self.FB, 11),
            text_color=C["muted"],
        ).pack(anchor="w", padx=20, pady=(0, 10))

        self.wiz_profile = ctk.StringVar(value="Clase Universitaria")
        for name, info in AudioPipeline.PROFILES.items():
            if CTK:
                ctk.CTkRadioButton(
                    f1,
                    text=f"{name} — {info['desc']}",
                    variable=self.wiz_profile,
                    value=name,
                    font=(self.FB, 12),
                    fg_color=C["accent"],
                ).pack(anchor="w", padx=30, pady=5)
            else:
                ctk.Radiobutton(
                    f1,
                    text=f"{name} — {info['desc']}",
                    variable=self.wiz_profile,
                    value=name,
                    bg=C["card"],
                    fg=C["text"],
                    selectcolor=C["accent"],
                ).pack(anchor="w", padx=30, pady=5)

        fm = self._frame(body, fg_color=C["card"])
        fm.pack(fill="x", padx=100, pady=10)
        self._lbl(fm, "3. ¿Con qué micrófono grabarás?", font=(self.FH, 14, "bold")).pack(
            anchor="w", padx=20, pady=(15, 5)
        )
        self._lbl(
            fm,
            "Elige el micrófono para grabar y medir el nivel. Con 'Predeterminado del sistema' se usa el que Windows tenga activo.",
            font=(self.FB, 11),
            text_color=C["muted"],
        ).pack(anchor="w", padx=20, pady=(0, 10))
        wiz_devs = _input_devices()
        wiz_names = ["Predeterminado del sistema"] + [n for _, n in wiz_devs]
        self.wiz_mic = ctk.StringVar(value="Predeterminado del sistema")
        microw = self._frame(fm, fg_color="transparent")
        microw.pack(anchor="w", padx=20, pady=(0, 15))
        if CTK:
            self.wiz_mic_menu = ctk.CTkOptionMenu(
                microw,
                values=wiz_names,
                variable=self.wiz_mic,
                width=460,
                font=(self.FB, 12),
                fg_color=C["button"],
                text_color=C["text"],
                button_color=C["accent"],
                button_hover_color=C["accent_hover"],
                dropdown_fg_color=C["card"],
                dropdown_hover_color=C["border"],
                dropdown_text_color=C["text"],
            )
        else:
            self.wiz_mic_menu = ctk.OptionMenu(microw, self.wiz_mic, *wiz_names)
        self.wiz_mic_menu.pack(side="left", padx=(0, 8))
        if not wiz_devs:
            try:
                self.wiz_mic_menu.configure(state="disabled")
            except Exception:
                pass

        f2 = self._frame(body, fg_color=C["card"])
        f2.pack(fill="x", padx=100, pady=10)
        self._lbl(f2, "4. ¿Tienes una API Key de IA? (opcional, pero recomendada)", font=(self.FH, 14, "bold")).pack(
            anchor="w", padx=20, pady=(15, 5)
        )
        self._lbl(
            f2,
            "Sirve para analizar tus clases con IA (resúmenes, guías, exámenes). Gemini es gratis: aistudio.google.com/app/apikey. También puedes usar OpenAI (GPT): añade su clave luego en Configuración.",
            font=(self.FB, 11),
            text_color=C["muted"],
        ).pack(anchor="w", padx=20, pady=(0, 10))
        self.wiz_gemini = self._entry(
            f2,
            width=500,
            font=(self.FB, 12),
            placeholder_text="Pega aquí tu API Key de Gemini (puedes dejarlo vacío y añadirla luego)...",
        )
        self.wiz_gemini.pack(anchor="w", padx=20, pady=(0, 15))
        try:
            # Pulsar Enter en el campo de la API Key tambien continua
            self.wiz_gemini.bind("<Return>", lambda _e: self._finish_wizard())
        except Exception:
            pass

        f3 = self._frame(body, fg_color=C["card"])
        f3.pack(fill="x", padx=100, pady=10)
        self._lbl(f3, "5. ¿Cómo quieres transcribir?", font=(self.FH, 14, "bold")).pack(
            anchor="w", padx=20, pady=(15, 5)
        )
        self.wiz_mode = ctk.StringVar(value="local")
        if CTK:
            ctk.CTkRadioButton(
                f3,
                text="En mi computadora (rápido y sin internet)",
                variable=self.wiz_mode,
                value="local",
                font=(self.FB, 12),
                fg_color=C["accent"],
            ).pack(anchor="w", padx=30, pady=5)
            ctk.CTkRadioButton(
                f3,
                text="En Google Colab (mayor precisión, necesita internet)",
                variable=self.wiz_mode,
                value="cloud",
                font=(self.FB, 12),
                fg_color=C["accent"],
            ).pack(anchor="w", padx=30, pady=5)
        else:
            ctk.Radiobutton(
                f3,
                text="En mi computadora",
                variable=self.wiz_mode,
                value="local",
                bg=C["card"],
                fg=C["text"],
                selectcolor=C["accent"],
            ).pack(anchor="w", padx=30, pady=5)
            ctk.Radiobutton(
                f3,
                text="En Google Colab",
                variable=self.wiz_mode,
                value="cloud",
                bg=C["card"],
                fg=C["text"],
                selectcolor=C["accent"],
            ).pack(anchor="w", padx=30, pady=5)

        f4 = self._frame(body, fg_color=C["card"])
        f4.pack(fill="x", padx=100, pady=10)
        self._lbl(f4, "6. Privacidad y consentimiento", font=(self.FH, 14, "bold")).pack(
            anchor="w", padx=20, pady=(15, 5)
        )
        self._lbl(
            f4,
            "Tus grabaciones y transcripciones se procesan en TU equipo y se guardan en tu carpeta. "
            "Si activas el análisis con IA (Gemini u OpenAI), el TEXTO de la transcripción se envía "
            "a los servidores de Google u OpenAI (que lo retienen temporalmente: Gemini hasta 55 días, "
            "OpenAI sin usarlo para entrenar) para generar resúmenes, guías y exámenes. "
            "Al grabar a otras personas, debes informarles de que la sesión se está grabando y "
            "obtener su consentimiento cuando la ley lo exija. El contenido generado por IA es "
            "informativo y puede contener errores: no lo uses como consejo médico, legal o profesional "
            "ni como acta oficial.",
            font=(self.FB, 11),
            text_color=C["muted"],
            wraplength=760,
            justify="left",
        ).pack(anchor="w", padx=20, pady=(0, 8))
        self.wiz_priv_ack = ctk.BooleanVar(value=False)
        self.wiz_ia_consent = ctk.BooleanVar(value=False)
        if CTK:
            ctk.CTkCheckBox(
                f4,
                text="He leído y acepto el aviso de privacidad",
                variable=self.wiz_priv_ack,
                font=(self.FB, 12),
                fg_color=C["accent"],
            ).pack(anchor="w", padx=30, pady=4)
            ctk.CTkCheckBox(
                f4,
                text="Permito el análisis con IA (el texto de mis transcripciones se enviará a Gemini/OpenAI — puedo desactivarlo en Configuración)",
                variable=self.wiz_ia_consent,
                font=(self.FB, 12),
                fg_color=C["accent"],
            ).pack(anchor="w", padx=30, pady=4)
        else:
            ctk.Checkbutton(
                f4,
                text="He leido y acepto el aviso de privacidad",
                variable=self.wiz_priv_ack,
                bg=C["card"],
                fg=C["text"],
                selectcolor=C["accent"],
            ).pack(anchor="w", padx=30, pady=4)
            ctk.Checkbutton(
                f4,
                text="Permito el analisis con IA (envio a Gemini/OpenAI)",
                variable=self.wiz_ia_consent,
                bg=C["card"],
                fg=C["text"],
                selectcolor=C["accent"],
            ).pack(anchor="w", padx=30, pady=4)

        # (El boton "Comenzar" y la nota estan en la barra fija inferior)

    def _finish_wizard(self):
        # Guarda contra doble disparo (Enter rapido + clic en el boton): la
        # segunda llamada encontraria los widgets del asistente destruidos.
        """Metodo interno: finish wizard."""
        if getattr(self, "_wiz_finishing", False):
            return
        self._wiz_finishing = True
        if not self.wiz_priv_ack.get():
            self._wiz_finishing = False
            self._msg(
                "warning",
                "Aviso de privacidad",
                "Para continuar, marca la casilla: He leído y acepto el aviso de privacidad.",
            )
            return
        self.config["ia_consent"] = bool(self.wiz_ia_consent.get())
        self.config["rec_consent_ack"] = True
        self.config["audio_profile"] = self.wiz_profile.get()
        self.config["transcription_mode"] = self.wiz_mode.get()
        mic_sel = self.wiz_mic.get()
        self.config["mic_device"] = "" if mic_sel == "Predeterminado del sistema" else mic_sel
        # 'nuevo' = Modo Guiado (vista simple); 'avanzado' = todo visible
        self.config["modo_guiado"] = self.wiz_level.get() == "nuevo"
        gemini_key = self.wiz_gemini.get().strip()
        if gemini_key and len(gemini_key) > 10:
            self.config["gemini_api_key"] = gemini_key
        self.config["first_run"] = False
        save_config(self.config)

        self.transcription_service.pipeline = AudioPipeline(
            self.config["audio_profile"],
            bool(self.config.get("fast_mode", False)),
            bool(self.config.get("use_vad", True)),
        )
        self.transcription_service.adapt_engine = self.transcription_service._build_adapt_engine()

        self.wizard.destroy()
        self._build_main_ui()
        # Restaurar el tamano de ventana de la app completa (adaptativo)
        try:
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            w = min(1450, max(900, sw))
            h = min(1050, max(600, sh - 70))
            px = max(0, (sw - w) // 2)
            py = max(0, (sh - 40 - h) // 2)
            self.geometry(f"{w}x{h}+{px}+{py}")
            self.minsize(1000, 620)
        except Exception:
            pass
        try:
            if CTK:
                self.configure(fg_color=C["bg"])
        except Exception:
            pass
        # Despues del asistente el siguiente paso debe ser obvio: toast verde
        # y el banner "Siguiente paso" con el boton rojo pulsando.
        self.after(600, lambda: self._show_toast("¡Configuración lista!"))
        self._update_next_step()

    def _build_main_ui(self):
        """Construye la interfaz principal delegando en ui_builder por seccion."""
        from ui_builder import (
            build_adapt,
            build_config_bar,
            build_controls,
            build_easy_mode,
            build_footer,
            build_header,
            build_progress,
            build_sidebar,
            build_transcription,
            build_waveform,
        )

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Barra lateral izquierda (historial + botones)
        build_sidebar(self)

        # Panel principal (columna derecha)
        mn = self._frame(self, fg_color=C["bg"])
        mn.grid(row=0, column=1, sticky="nsew", padx=(8, 15), pady=8 if getattr(self, "_compact", False) else 15)
        mn.grid_columnconfigure(0, weight=1)
        mn.grid_rowconfigure(6, weight=1)

        # Cabecera (marca + pasos + banner)
        build_header(self, mn)

        # Modo Facil
        build_easy_mode(self, mn)

        # Controles (REC, Detener, Transcribir, Guardar, VU)
        build_controls(self, mn)

        # Barra de configuracion
        build_config_bar(self, mn)

        # Barra de progreso
        build_progress(self, mn)

        # Waveform
        build_waveform(self, mn)

        # Espacio de trabajo dividido en 2 columnas de estudio (Layout Split)
        # Columna 0: Transcripción interactiva (audio-sincronizada)
        # Columna 1: Asistente de estudio y notas estructuradas IA
        workspace = self._frame(mn, fg_color="transparent")
        workspace._is_workspace = True
        workspace.grid(row=6, column=0, sticky="nsew", padx=22, pady=(0, 10))
        workspace.grid_rowconfigure(0, weight=1)
        workspace.grid_columnconfigure(0, weight=3)  # Transcripción (60%)
        workspace.grid_columnconfigure(1, weight=2)  # Estudio IA (40%)
        self.workspace = workspace
        mn.grid_rowconfigure(6, weight=1)

        # Editor de transcripcion (Columna 0)
        build_transcription(self, workspace)

        # Adaptacion Inteligente (Columna 1)
        build_adapt(self, workspace)

        # Footer
        build_footer(self, mn)

        # Post-construccion: cargar estado inicial
        self._loadhist()
        self._update_adapt_status()
        self._chmode(self.mode_var.get())
        self.transcription_service.local_engine.load(callback=self._on_model_loaded)
        self._apply_guided()
        self._update_next_step()
        self._bind_shortcuts()

    def _toggle_easy(self):
        """Metodo interno: toggle easy."""
        self.config["modo_facil"] = self.easy_var.get()
        self.config["adaptacion_default"] = self.easy_template.get()
        save_config(self.config)

    def _set_panel_visible(self, frame, visible):
        """Muestra u oculta un frame colocado con grid conservando su configuracion.
        Guarda grid_info() antes de ocultar para poder restaurarlo despues."""
        try:
            if visible:
                info = getattr(frame, "_grid_restore", None)
                if info:
                    frame.grid(**info)
            else:
                if frame.winfo_manager() == "grid":
                    info = frame.grid_info()
                    # 'in' es la ruta del padre; no se pasa de vuelta a grid()
                    frame._grid_restore = {k: v for k, v in info.items() if k != "in"}
                    frame.grid_remove()
        except Exception:
            pass

    def _apply_guided(self):
        """Aplica el Modo Guiado: oculta los paneles avanzados (Perfil/Motor/Modelo
        y plantillas de adaptacion extra) y deja solo lo esencial."""
        guided = bool(self.config.get("modo_guiado", True))
        try:
            if hasattr(self, "cfg_frame"):
                self._set_panel_visible(self.cfg_frame, not guided)
            if hasattr(self, "cfg_sum_frame"):
                self._set_panel_visible(self.cfg_sum_frame, guided)
                if guided:
                    self._update_cfg_summary()
            for b in getattr(self, "adapt_extra", []):
                self._set_panel_visible(b, not guided)
            if hasattr(self, "badv"):
                self.badv.configure(text=("Opciones avanzadas" if guided else "Modo Guiado"))
        except Exception:
            pass

    def _update_cfg_summary(self):
        """Actualiza el texto resumen de la configuracion activa
        (materia, perfil, motor, modelo, bateria) que se muestra en Modo Guiado."""
        materia = self.config.get("last_subject", "General")
        perfil = self.config.get("audio_profile", "Clase Universitaria")
        modo = self.config.get("transcription_mode", "local")
        bat = " · Batería" if self.config.get("battery_saver", False) else ""
        if modo == "cloud":
            modelo = _get_colab_model(self.config)
        elif modo == "parakeet":
            modelo = "Parakeet TDT 0.6B (INT8)"
        else:
            modelo = self.config.get("local_model", "base")
        txt = f"Materia: {materia} · Perfil: {perfil} · Motor: {modo} ({modelo}) · Idioma: {self.config.get('whisper_language', 'es')}{bat}"
        try:
            if hasattr(self, "lcfg_sum") and self.lcfg_sum.winfo_exists():
                self.lcfg_sum.configure(text=txt)
        except Exception:
            pass

    def _on_subject_changed(self, val=None):
        """Guarda la materia actual y actualiza la lista de recientes."""
        try:
            val = val or (self.subject_var.get() if hasattr(self, "subject_var") else "")
            val = str(val).strip()
            if not val:
                val = "General"
            self.config["last_subject"] = val
            rec = self.config.get("recent_subjects", ["General"])
            if val not in rec:
                rec.insert(0, val)
                self.config["recent_subjects"] = rec[:10]
            save_config(self.config)
            self._update_cfg_summary()
        except Exception:
            pass

    def _toggle_battery_saver(self):
        """Alterna el modo de ahorro de bateria (solo graba, transcripcion diferida)."""
        val = bool(self.battery_saver_var.get() if hasattr(self, "battery_saver_var") else False)
        self.config["battery_saver"] = val
        save_config(self.config)
        self._update_cfg_summary()
        msg = "Modo Batería activado (solo grabará, transcripción diferida)" if val else "Modo Batería desactivado"
        self._show_toast(msg, kind="ok" if val else "info")

    def _toggle_pipeline_flags(self):
        """Persiste y aplica los switches Rapido/VAD al pipeline de audio."""
        fast = bool(self.fast_var.get() if hasattr(self, "fast_var") else False)
        vad = bool(self.vad_var.get() if hasattr(self, "vad_var") else True)
        self.config["fast_mode"] = fast
        self.config["use_vad"] = vad
        save_config(self.config)
        self.transcription_service.pipeline = AudioPipeline(
            self.config.get("audio_profile", "Clase Universitaria"), fast, vad
        )
        self._update_cfg_summary()

    def _toggle_advanced(self):
        """Alterna entre Modo Guiado (solo lo esencial) y vista completa."""
        self.config["modo_guiado"] = not bool(self.config.get("modo_guiado", True))
        save_config(self.config)
        self._apply_guided()
        estado = "activado" if self.config["modo_guiado"] else "desactivado"
        self.q.put(("log", f"\nModo Guiado {estado}.\n"))

    def _chprofile(self, name):
        """Cambia el perfil de procesamiento de audio."""
        self.config["audio_profile"] = name
        save_config(self.config)
        self.transcription_service.pipeline = AudioPipeline(name, self.fast_var.get(), self.vad_var.get())
        self._update_cfg_summary()
        self._apptxt(f"\nPerfil cambiado a: {name}\n")

    def _cfg_lbl(self, lbl, text, color):
        try:
            if CTK:
                lbl.configure(text=text, text_color=color)
            else:
                lbl.configure(text=text, fg=color)
        except Exception:
            try:
                lbl.configure(text=text)
            except Exception:
                pass

    def _chmode(self, mode=None):
        """Cambia entre motor local (whisper), parakeet y cloud."""
        if mode is None:
            mode = self.mode_var.get() if hasattr(self, "mode_var") else self.config.get("transcription_mode", "local")
        self.config["transcription_mode"] = mode
        if hasattr(self, "mode_var") and self.mode_var.get() != mode:
            self.mode_var.set(mode)
        save_config(self.config)
        self._update_cfg_summary()
        # El label de conexion vive en el header (fondo oscuro en ambos temas),
        # asi que su texto siempre va en head_text (claro) para mantener contraste.
        if mode == "local":
            local_mod = self.config.get("local_model", "base")
            if hasattr(self, "cmb_model"):
                try:
                    self.cmb_model.configure(state="normal", values=["tiny", "base", "small"])
                    self.model_var.set(local_mod)
                except Exception:
                    pass
            local_engine = self.transcription_service.local_engine
            if isinstance(local_engine, LocalWhisperEngine) and getattr(local_engine, "model_name", None) != local_mod:
                self.transcription_service.set_local_model(local_mod, self.config.get("whisper_language", "es"))
            elif not isinstance(local_engine, LocalWhisperEngine):
                self.transcription_service.rebuild_local_engine(callback=self._on_model_loaded, model_name=local_mod)
            self._cfg_lbl(self.lmodel, f"Local: {self.model_var.get()}", C["muted"])
            if hasattr(self, "lconn"):
                self._cfg_lbl(self.lconn, f"Motor local · {self.model_var.get()}", C["head_text"])
        elif mode == "parakeet":
            if hasattr(self, "cmb_model"):
                try:
                    self.cmb_model.configure(values=["0.6B INT8"], state="disabled")
                    self.model_var.set("0.6B INT8")
                except Exception:
                    pass
            if not isinstance(self.transcription_service.local_engine, SherpaParakeetEngine):
                self.transcription_service.rebuild_local_engine(callback=self._on_model_loaded)
            ready = getattr(self.transcription_service.local_engine, "ready", False)
            self._cfg_lbl(
                self.lmodel,
                "Parakeet TDT listo" if ready else "Cargando Parakeet...",
                C["ok"] if ready else C["warn"],
            )
            if hasattr(self, "lconn"):
                self._cfg_lbl(self.lconn, "Parakeet TDT · CPU", C["head_text"])
        else:
            cloud_mod = _get_colab_model(self.config)
            if hasattr(self, "cmb_model"):
                try:
                    self.cmb_model.configure(values=["large-v3", "large-v2", "medium"], state="normal")
                    self.model_var.set(cloud_mod)
                except Exception:
                    pass
            self.transcription_service.unload_engines()
            if self.config.get("colab_url"):
                self._cfg_lbl(self.lmodel, f"Cloud: Colab ({cloud_mod})", C["cloud"])
                if hasattr(self, "lconn"):
                    self._cfg_lbl(self.lconn, f"Motor Cloud · GPU ({cloud_mod})", C["head_text"])
            else:
                self._cfg_lbl(self.lmodel, "Cloud: Sin URL", C["warn"])
                if hasattr(self, "lconn"):
                    self._cfg_lbl(self.lconn, "Motor Cloud · sin URL", C["head_text"])

    def _chlocalmodel(self, name):
        """Cambia el modelo según el motor activo."""
        mode = self.mode_var.get() if hasattr(self, "mode_var") else self.config.get("transcription_mode", "local")
        if mode == "cloud":
            _set_colab_model(self.config, name)
            save_config(self.config)
            self._update_cfg_summary()
            if self.config.get("colab_url"):
                self._cfg_lbl(self.lmodel, f"Cloud: Colab ({name})", C["cloud"])
                if hasattr(self, "lconn"):
                    self._cfg_lbl(self.lconn, f"Motor Cloud · GPU ({name})", C["head_text"])
            else:
                self._cfg_lbl(self.lmodel, "Cloud: Sin URL", C["warn"])
                if hasattr(self, "lconn"):
                    self._cfg_lbl(self.lconn, "Motor Cloud · sin URL", C["head_text"])
            return
        elif mode == "parakeet":
            return
        self.config["local_model"] = name
        save_config(self.config)
        self.transcription_service.set_local_model(name)
        self._update_cfg_summary()
        self._cfg_lbl(self.lmodel, f"Cargando {name}...", C["warn"])

    def _chlang(self, name):
        """Cambia el idioma de transcripcion: 'auto' detecta solo, ISO lo fuerza.
        Aplica al motor local poseido por TranscriptionService y al cloud, sin
        recargar modelos (el idioma se resuelve en cada transcribe)."""
        lang = (name or "es").strip().lower()
        self.config["whisper_language"] = lang
        save_config(self.config)
        service = getattr(self, "transcription_service", None)
        if service is not None:
            service.set_language(lang)
        if hasattr(self, "cloud_engine") and self.cloud_engine is not None:
            self.cloud_engine.language = lang
        self._update_cfg_summary()
        self._apptxt(f"\nIdioma de transcripción: {'auto (detecta el idioma)' if lang == 'auto' else lang}\n")

    def _on_model_loaded(self, status, msg):
        """Metodo interno: on model loaded."""
        if status in ("ready", True):
            self.q.put(("model_ready", msg or "listo"))
        elif status == "downloading":
            self.q.put(("model_downloading", msg))
        else:
            self.q.put(("model_err", msg or "error"))

    def _update_adapt_status(self):
        """Metodo interno: update adapt status."""
        if not hasattr(self, "ladapt"):
            return
        prov = self.config.get("adapt_provider", "gemini")
        if prov == "openai":
            key = self.config.get("openai_api_key", "")
            label = "OpenAI"
        elif prov == "ollama":
            key = self.config.get("ollama_url", "")
            label = "Ollama"
        else:
            key = self.config.get("gemini_api_key", "")
            label = "Gemini"
        text_str = f"{label} listo" if (key and len(key) >= 5) else "Sin API Key"
        color = C["ok"] if (key and len(key) >= 5) else C["warn"]
        try:
            if CTK:
                self.ladapt.configure(text=text_str, text_color=color)
            else:
                self.ladapt.configure(text=text_str, fg=color)
        except Exception:
            pass

    def _set_step(self, n):
        """Ilumina el paso actual del flujo guiado (1=Graba, 2=Transcribe, 3=Analiza, 4=Guarda)."""
        self._cur_step = n
        if not hasattr(self, "step_lbls") or not self.step_lbls:
            return
        for step, lbl in self.step_lbls.items():
            # Pilulas: el paso actual se rellena con el acento, los completados
            # se marcan en verde y los futuros quedan en gris.
            try:
                if CTK:
                    if step == n:
                        lbl.configure(text_color=_btn_text_color(C["accent"]), fg_color=C["accent"])
                    elif step < n:
                        lbl.configure(text_color=C["ok"], fg_color=C["button"])
                    else:
                        lbl.configure(text_color=C["text"], fg_color=C["button"])
                else:
                    lbl.configure(
                        fg=(_btn_text_color(C["accent"]) if step == n else (C["ok"] if step < n else C["text"])),
                        bg=(C["accent"] if step == n else C["button"]),
                    )
            except Exception:
                pass
        # Mantener el banner "Siguiente paso" sincronizado con el paso actual
        self._update_next_step()

    def _update_next_step(self):
        """Actualiza el banner "Siguiente paso" segun el estado real del flujo:
        1=Grabar, 2=Transcribir, 3=Analizar, 4=Guardar. Tambien enciende o
        apaga el pulso del boton rojo cuando toca grabar."""
        if not hasattr(self, "lnext"):
            return
        try:
            if not self.lnext.winfo_exists():
                return
        except Exception:
            return
        rec = bool(self.recording)
        has_audio = bool(self.last_path)
        has_text = bool(self.last_text)
        has_adapt = False
        try:
            has_adapt = bool(self.adapt_txt.get("1.0", "end").strip())
        except Exception:
            pass
        if self.config.get("adapt_provider", "gemini") == "openai":
            has_key = bool(self.config.get("openai_api_key", ""))
        else:
            has_key = bool(self.config.get("gemini_api_key", ""))

        if rec:
            main = "Estás grabando..."
            sub = "Cuando termines tu clase pulsa el botón amarillo: DETENER."
            col, step = C["warn"], 1
        elif not has_audio:
            main = "Pulsa el botón rojo: GRABAR MI CLASE"
            sub = "Habla con normalidad. Cuando termines pulsa DETENER."
            col, step = C["err"], 1
        elif not has_text:
            main = "Pulsa el botón: TRANSCRIBIR"
            sub = "AudioClass convierte la voz del profesor en texto. Funciona sin internet."
            col, step = C["accent"], 2
        elif not has_adapt:
            if has_key:
                main = "Pulsa: ANÁLISIS ACADÉMICO PROFUNDO"
                sub = "Gemini convierte tu transcripción en apuntes: resumen, tesis, datos clave."
                col, step = C["academic"], 3
            else:
                main = "Añade tu API Key de IA (Gemini u OpenAI)"
                sub = "Configuración -> elige tu proveedor de IA y pega tu API Key para analizar tus clases."
                col, step = C["gemini"], 3
        else:
            main = "¡Clase lista! Guárdala o compártela"
            sub = "Pulsa GUARDAR PDF o GOOGLE DOCS para tener tus apuntes en un archivo."
            col, step = C["ok"], 4

        self._next_guide_step = step
        try:
            self.lnext.configure(text=main, text_color=col)
            self.lnext_sub.configure(text=sub)
            self.next_step_frame.configure(border_color=col)
        except Exception:
            pass
        # Pulso del boton rojo solo cuando el siguiente paso es grabar
        if step == 1 and not rec:
            self._start_pulse_rec()
        else:
            self._stop_pulse_rec()

    def _start_pulse_rec(self):
        """Animacion suave: el boton rojo de grabar parpadea para llamar la
        atencion cuando es el siguiente paso. Se detiene al grabar o al
        cambiar de paso."""
        if not hasattr(self, "brec"):
            return
        self._stop_pulse_rec()
        self._pulse_active = True
        self._pulse_on = False

        def _tick():
            """Metodo interno: tick."""
            if not getattr(self, "_pulse_active", False):
                return
            try:
                if not self.brec.winfo_exists():
                    self._pulse_active = False
                    return
            except Exception:
                self._pulse_active = False
                return
            if self.recording:
                self._pulse_active = False
                return
            self._pulse_on = not self._pulse_on
            col = C["err"] if self._pulse_on else C["mic"]
            try:
                self.brec.configure(fg_color=col, text_color=_btn_text_color(col), hover_color=C["err"])
            except Exception:
                pass
            self._pulse_after = self.after(450, _tick)

        self._pulse_after = self.after(300, _tick)

    def _stop_pulse_rec(self):
        """Metodo interno: stop pulse rec."""
        self._pulse_active = False
        if getattr(self, "_pulse_after", None):
            try:
                self.after_cancel(self._pulse_after)
            except Exception:
                pass
            self._pulse_after = None
        try:
            if hasattr(self, "brec") and self.brec.winfo_exists():
                self.brec.configure(fg_color=C["mic"], text_color=_btn_text_color(C["mic"]), hover_color=C["err"])
        except Exception:
            pass  # _show_toast movido a toast_ui.py (ToastMixin)

    def _open_guide(self, step=None):
        """Ventana de ayuda en lenguaje simple. Si step (1-4) se indica,
        salta a la seccion correspondiente de ese paso en la guia."""
        # Si la ventana ya esta abierta, reutilizarla y saltar a la seccion
        if getattr(self, "_guide_top", None) is not None:
            try:
                if self._guide_top.winfo_exists():
                    self._guide_top.lift()
                    self._guide_top.focus_force()
                    if step is not None:
                        self._jump_guide(step)
                    return
            except Exception:
                pass

        top = ctk.CTkToplevel(self) if CTK else ctk.Toplevel(self)
        top.title("Guía Rápida — AudioClass")
        top.geometry("760x680")
        top.transient(self)
        top.lift()
        # Sin grab_set: la guia no es modal, asi puedes pulsar otro paso
        # del indicador para saltar entre secciones mientras esta abierta.

        if CTK:
            box = ctk.CTkTextbox(
                top, font=(self.FB, 12), wrap="word", corner_radius=8, fg_color=C["bg"], text_color=C["text"]
            )
        else:
            box = scrolledtext.ScrolledText(top, wrap=ctk.WORD, font=(self.FB, 12), bg=C["bg"], fg=C["text"])
        box.pack(fill="both", expand=True, padx=18, pady=(18, 8))

        guia = """¿CÓMO USAR AUDIOCLASS? (sin saber de computadoras)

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
        box.insert("1.0", guia)
        self._guide_top = top
        self._guide_box = box
        # Localizar cada seccion por estructura (las barras de 46 guiones),
        # sin duplicar el texto de las cabeceras: asi las posiciones nunca
        # pueden desincronizarse del contenido de la guia.
        # Ojo: cada seccion tiene DOS barras (una encima y otra debajo de la
        # cabecera), asi que tras registrar la cabecera hay que saltar tambien
        # la barra de cierre para no desincronizarse con la seccion siguiente.
        barra = "─" * 46
        self._guide_sections = {}
        pos = 0
        for paso in (1, 2, 3, 4):
            k = guia.find(barra, pos)  # barra superior de la seccion
            if k < 0:
                break
            nl = guia.find("\n", k)
            if nl < 0:
                break
            # La cabecera del paso es la linea inmediatamente despues de la barra
            self._guide_sections[paso] = guia[: nl + 1].count("\n") + 1
            pos = guia.find("\n", nl + 1)  # fin de la linea de la cabecera
            if pos < 0:
                break
            pos = guia.find(barra, pos + 1)  # barra inferior que cierra la seccion
            if pos < 0:
                break
            pos = guia.find("\n", pos) + 1  # despues de la barra inferior
        self._guide_total = guia.count("\n") + 1
        try:
            box.tag_config("sec", background=C["card"], foreground=C["ok"], font=(self.FH, 12, "bold"))
        except Exception:
            pass
        box.configure(state="disabled")

        self._btn(top, "Entendido", top.destroy, width=200, height=40, fg_color=C["ok"], hover_color=C["ok"]).pack(
            pady=(0, 18)
        )

        if step is not None:
            self._jump_guide(step)

    def _jump_guide(self, paso):
        """Desplaza la ventana de ayuda a la seccion del paso indicado
        y resalta su cabecera en verde."""
        try:
            box = self._guide_box
            line = getattr(self, "_guide_sections", {}).get(paso)
            if box is None or not line:
                return
            total = max(getattr(self, "_guide_total", 1), 1)
            try:
                box.tag_remove("sec", "1.0", "end")
                box.tag_add("sec", f"{line}.0", f"{line}.0 lineend")
            except Exception:
                pass
            try:
                box.see(f"{line}.0")
            except Exception:
                try:
                    box.yview("moveto", max(0.0, min(1.0, (line - 2) / total)))
                except Exception:
                    pass
        except Exception:
            pass

    def _theme(self):
        """Cambia entre tema claro, oscuro y auto (sigue el sistema)."""
        current = self.config.get("theme", "auto")

        # Ciclo: dark -> light -> auto -> dark
        if current == "dark":
            new_theme = "light"
        elif current == "light":
            new_theme = "auto"
        else:  # auto
            new_theme = "dark"

        self.config["theme"] = new_theme
        save_config(self.config)

        # Aplicar tema
        if new_theme == "auto":
            from theme import detect_system_theme

            system_theme = detect_system_theme()
            self.dark = system_theme == "dark"
            self._start_theme_watcher()  # Iniciar watcher
        else:
            self.dark = new_theme == "dark"
            self._stop_theme_watcher()  # Detener watcher

        self._apply_palette()

        # Actualizar texto del botón
        theme_labels = {"dark": "Oscuro", "light": "Claro", "auto": "Auto"}
        try:
            self.btheme.configure(text=theme_labels.get(new_theme, "Tema"))
        except Exception:
            pass
        if getattr(self, "btheme_hd", None):
            try:
                self.btheme_hd.configure(text="Tema")
            except Exception:
                pass

    def _start_theme_watcher(self):
        """Inicia el watcher para detectar cambios de tema del sistema."""
        if getattr(self, "_theme_watcher_active", False):
            return  # Ya está activo

        def _on_system_theme_change(new_theme):
            """Callback cuando el tema del sistema cambia."""
            try:
                if self.config.get("theme") != "auto":
                    return  # No está en modo auto, ignorar

                new_dark = new_theme == "dark"
                if new_dark != self.dark:
                    self.dark = new_dark
                    # Actualizar en el hilo principal de Tk
                    self.after(0, self._apply_palette)
            except Exception:
                pass

        from theme import start_theme_watcher

        start_theme_watcher(_on_system_theme_change, interval_ms=5000)
        self._theme_watcher_active = True

    def _stop_theme_watcher(self):
        """Detiene el watcher de cambios de tema."""
        if not getattr(self, "_theme_watcher_active", False):
            return

        from theme import stop_theme_watcher

        stop_theme_watcher()
        self._theme_watcher_active = False

    def _apply_palette(self):
        """Cambia la paleta activa (claro/oscuro) y re-mapea las superficies
        registradas en _themeable, los textos, las barras doradas y el canvas."""
        C.clear()
        C.update(PALETTES["dark" if self.dark else "light"])
        if CTK:
            ctk.set_appearance_mode("dark" if self.dark else "light")
        for kind, w, key in list(getattr(self, "_themeable", [])):
            try:
                if not w.winfo_exists() or not key:
                    continue
                newval = C.get(key)
                if not newval:
                    continue
                if kind == "frame":
                    if CTK:
                        w.configure(fg_color=newval)
                    else:
                        w.configure(bg=newval)
                elif kind == "btn":
                    # Los botones ademas actualizan el texto de contraste
                    # (WCAG AA) y el disabled (muted de paleta) al cambiar de tema.
                    tcol = _btn_text_color(newval)
                    if CTK:
                        w.configure(fg_color=newval, text_color=tcol, text_color_disabled=C["muted"])
                    else:
                        w.configure(bg=newval, fg=tcol)
                else:
                    if CTK:
                        w.configure(text_color=newval)
                    else:
                        w.configure(fg=newval)
            except Exception:
                pass
        try:
            if hasattr(self, "txt"):
                self.txt.configure(bg=C["bg"], fg=C["text"])
                # Tags del editor: el resaltado dorado en vivo y los
                # encabezados deben seguir la paleta activa al cambiar de tema.
                self.txt.tag_configure("live", foreground=C["accent"])
                self.txt.tag_configure("head", foreground=C["accent"], font=(self.FM, 11, "bold"))
                self.txt.tag_configure("ts", foreground=C["ok"], font=(self.FM, 10, "bold"))
                self.txt.tag_configure("concept", foreground=C["accent"], font=(self.FM, 11, "bold"))
                self.txt.tag_configure("dialogue", foreground=C["text"], font=(self.FM, 11))
                self.txt.tag_configure("empty_prompt", foreground=C["muted"], font=(self.FM, 10))
            if hasattr(self, "txt_gutter"):
                self.txt_gutter.configure(bg=C["card"], fg=C["muted"])
            if hasattr(self, "vsb"):
                self.vsb.configure(bg=C["border"], troughcolor=C["bg"])
            if hasattr(self, "goldline"):
                if CTK:
                    self.goldline.configure(fg_color=C["accent"])
                else:
                    self.goldline.configure(bg=C["accent"])
            if hasattr(self, "easy_switch"):
                if CTK:
                    self.easy_switch.configure(progress_color=C["easy"], button_color=C["easy"])
                else:
                    self.easy_switch.configure(bg=C["card"], fg=C["text"])
            if hasattr(self, "easy_menu"):
                if CTK:
                    try:
                        self.easy_menu.configure(
                            fg_color=C["button"],
                            text_color=C["text"],
                            button_color=C["accent"],
                            dropdown_fg_color=C["card"],
                            dropdown_hover_color=C["border"],
                            dropdown_text_color=C["text"],
                        )
                    except Exception:
                        pass
            if hasattr(self, "mic_menu"):
                if CTK:
                    try:
                        self.mic_menu.configure(
                            fg_color=C["button"],
                            text_color=C["text"],
                            button_color=C["accent"],
                            button_hover_color=C["accent_hover"],
                            dropdown_fg_color=C["card"],
                            dropdown_hover_color=C["border"],
                            dropdown_text_color=C["text"],
                        )
                    except Exception:
                        pass
            if hasattr(self, "mic_opt_menu"):
                if CTK:
                    try:
                        self.mic_opt_menu.configure(
                            fg_color=C["button"],
                            text_color=C["text"],
                            button_color=C["accent"],
                            button_hover_color=C["accent_hover"],
                            dropdown_fg_color=C["card"],
                            dropdown_hover_color=C["border"],
                            dropdown_text_color=C["text"],
                        )
                    except Exception:
                        pass
            if hasattr(self, "wiz_mic_menu"):
                if CTK:
                    try:
                        self.wiz_mic_menu.configure(
                            fg_color=C["button"],
                            text_color=C["text"],
                            button_color=C["accent"],
                            button_hover_color=C["accent_hover"],
                            dropdown_fg_color=C["card"],
                            dropdown_hover_color=C["border"],
                            dropdown_text_color=C["text"],
                        )
                    except Exception:
                        pass
            # Cuerpo desplazable del dialogo de Configuracion (creado directo,
            # no via _frame, por eso necesita remapeo explicito como el asistente).
            if hasattr(self, "cfg_body"):
                try:
                    if CTK:
                        self.cfg_body.configure(fg_color=C["bg"], scrollbar_button_color=C["border"])
                    else:
                        self.cfg_body.configure(bg=C["bg"])
                except Exception:
                    pass
            # Pills de pasos: re-colorear segun el paso actual (el remapeo por
            # clave no cubre estos CTkLabel crudos creados fuera de _lbl).
            if getattr(self, "_cur_step", None) is not None and getattr(self, "step_lbls", None):
                self._set_step(self._cur_step)
            if hasattr(self, "hist_frame"):
                try:
                    if CTK:
                        self.hist_frame.configure(fg_color=C["card"])
                    else:
                        self.hist_frame.configure(bg=C["card"])
                except Exception:
                    pass
            # Historial: el re-mapeo resetea el fg_color de los botones al
            # default de paleta; restaurar el highlight de la seleccion activa.
            if getattr(self, "sel", None) is not None and hasattr(self, "hist_frame"):
                self._selhist(self.sel)
            if hasattr(self, "adapt_txt"):
                if CTK:
                    self.adapt_txt.configure(fg_color=C["bg"], text_color=C["text"])
                else:
                    self.adapt_txt.configure(bg=C["bg"], fg=C["text"])
            for pbar in getattr(self, "_gold_bars", []):
                try:
                    pbar.configure(progress_color=C["accent"], fg_color=C["button"])
                except Exception:
                    pass
            # Historico del VU meter: re-pintar con la paleta activa
            if hasattr(self, "vu_hist"):
                try:
                    self.vu_hist.configure(bg=C["card"], highlightbackground=C["border"])
                    self._draw_vu_hist()
                except Exception:
                    pass
            if hasattr(self, "vu_sens_slider") and CTK:
                try:
                    self.vu_sens_slider.configure(progress_color=C["accent"], button_color=C["accent"])
                except Exception:
                    pass
            if hasattr(self, "fig"):
                self.fig.set_facecolor(C["card"])
                self.ax.set_facecolor(C["card"])
                for sp in self.ax.spines.values():
                    sp.set_visible(False)
                self.line.set_color(C["accent"])
                self.canvas.draw_idle()
            if hasattr(self, "waveform_player") and self.waveform_player:
                try:
                    self.waveform_player.set_palette(C)
                except Exception:
                    pass
            if hasattr(self, "study_tabs") and CTK:
                try:
                    self.study_tabs.configure(
                        fg_color=C["card"],
                        segmented_button_fg_color=C["button"],
                        segmented_button_selected_color=C["accent"],
                        segmented_button_selected_hover_color=C["accent_hover"],
                        segmented_button_unselected_color=C["button"],
                        segmented_button_unselected_hover_color=C["border"],
                        text_color=C["text"],
                    )
                except Exception:
                    pass
            if CTK:
                self.configure(fg_color=C["bg"])
            else:
                self.configure(bg=C["bg"])
        except Exception:
            pass

    def _test_adapt(self, entry, model_var, provider="gemini"):
        """Prueba la API Key/Conexion de un proveedor (gemini/openai/ollama) desde configuracion (asincrono)."""
        lbl_attr = f"{provider}_test_lbl"
        btn_attr = f"btn_test_{provider}"
        prov_label = {"gemini": "Gemini", "openai": "OpenAI", "ollama": "Ollama"}.get(provider, provider)
        try:
            # El dialogo pudo haberse cerrado (auto-test con after): no tocar widgets destruidos
            if not (hasattr(self, lbl_attr) and getattr(self, lbl_attr).winfo_exists()):
                return
            key = entry.get().strip()
            model = model_var.get()  # leer en el hilo principal, nunca dentro del worker
        except Exception:
            return

        if provider != "ollama" and len(key) < 10:
            getattr(self, lbl_attr).configure(text="Introduce una API Key primero", text_color=C["warn"])
            return
        if hasattr(self, btn_attr) and getattr(self, btn_attr).winfo_exists():
            getattr(self, btn_attr).configure(state="disabled", text="Probando...")
        getattr(self, lbl_attr).configure(text=f"Probando conexión con {prov_label}...", text_color=C["warn"])

        def worker():
            """Metodo interno: worker."""
            try:
                if provider == "gemini":
                    engine = GeminiAdaptationEngine(key, model)
                elif provider == "openai":
                    engine = OpenAIAdaptationEngine(key, model)
                elif provider == "ollama":
                    engine = OllamaAdaptationEngine(key, model)
                else:
                    engine = GeminiAdaptationEngine(key, model)
                self.q.put(("adapt_test", (provider, engine.test_key())))
            except Exception as e:
                self.q.put(("adapt_test", (provider, (False, f"Error inesperado: {e}"))))

        threading.Thread(target=worker, daemon=True).start()

    def _connect_google(self, creds_path):
        """Conecta con Google Docs (OAuth) desde la ventana de configuracion."""
        try:
            if not (hasattr(self, "gdoc_lbl") and self.gdoc_lbl.winfo_exists()):
                return
            path = (creds_path or "").strip()
        except Exception:
            return

        if not path or not os.path.exists(path):
            self.gdoc_lbl.configure(text="Selecciona primero tu archivo client_secret.json", text_color=C["err"])
            return

        self.config["google_creds_path"] = path
        save_config(self.config)
        self.docs_exporter = GoogleDocsExporter(path)

        if hasattr(self, "btn_gdoc_connect") and self.btn_gdoc_connect.winfo_exists():
            self.btn_gdoc_connect.configure(state="disabled", text="Conectando...")
        self.gdoc_lbl.configure(text="Abriendo el navegador para autorizar...", text_color=C["warn"])

        def worker():
            """Metodo interno: worker."""
            try:
                ok = self.docs_exporter.connect()
                msg = "Conectado a Google Docs" if ok else (self.docs_exporter.error or "Error de conexion")
                self.q.put(("gdoc_connect", (ok, msg)))
            except Exception as e:
                self.q.put(("gdoc_connect", (False, f"Error inesperado: {e}")))

        threading.Thread(target=worker, daemon=True).start()

    def _export_docs(self):
        """Exporta la transcripcion (o la adaptacion) actual a Google Docs."""
        if not _gdocs_importable():
            self._msg(
                "warning",
                "Google Docs",
                "La exportación a Google Docs no está disponible en esta versión: "
                "el componente google-auth-oauthlib no está incluido en el instalador.\n\n"
                "Puedes seguir usando PDF, DOCX o copiar el texto.\n"
                "Para activarla (solo usuarios avanzados):\n"
                "  pip install google-auth-oauthlib google-api-python-client",
            )
            return
        if not self.last_text:
            self._msg("warning", "Sin contenido", "Primero transcribe o adapta una clase.")
            return

        if not self.docs_exporter.is_configured():
            self._msg(
                "warning",
                "Google Docs",
                "Configura tus credenciales en Configuracion (seccion Google Docs) y pulsa Conectar.",
            )
            return

        # El worker de export() valida y refresca el token; aqui solo evitamos el caso evidente
        if not os.path.exists(self.docs_exporter.token_path):
            self._msg(
                "warning",
                "Google Docs",
                "Conecta con Google primero (Configuracion > Google Docs > Conectar con Google).",
            )
            return

        # Preguntar que exportar: transcripcion o adaptacion (si existe)
        adapt_text = ""
        try:
            adapt_text = self.adapt_txt.get("1.0", "end").strip()
        except Exception:
            pass

        content = "Transcripción automática — puede contener errores. No constituye acta oficial.\n\n" + self.last_text
        kind = "Transcripcion"
        if adapt_text:
            if self._ask(
                "Exportar a Google Docs",
                "Exportar la ADAPTACION (Analisis/Resumen)?\n\nSi = adaptacion\nNo = transcripcion en bruto",
            ):
                content = adapt_text
                kind = "Adaptacion"

        base = os.path.splitext(os.path.basename(self.last_path))[0] if self.last_path else "clase"
        title = f"{base} - {kind} - AudioClass"

        self.bdocs.configure(state="disabled", text="Exportando...")
        self.lstatus.configure(text="Exportando a Google Docs...", text_color=C["ok"])

        def worker():
            """Metodo interno: worker."""
            res = self.docs_exporter.export(title, content)
            if "error" in res:
                self.q.put(("gdoc_done", (False, res["error"])))
            else:
                self.q.put(("gdoc_done", (True, res.get("url", ""))))

        threading.Thread(target=worker, daemon=True).start()

    def _open_output_dir(self):
        """Abre la carpeta de grabaciones en el explorador de archivos."""
        try:
            if sys.platform == "win32":
                os.startfile(OUTPUT_DIR)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", OUTPUT_DIR])
            else:
                subprocess.Popen(["xdg-open", OUTPUT_DIR])
        except Exception as e:
            self._msg("error", "Error", f"No se pudo abrir la carpeta:\n{e}")

    def _test_mic(self):
        """Ventana de prueba nativa del microfono (delega a MicService)."""
        self.mic_service.open_mic_test()

    def _mic_test_start(self):
        """Wrapper: delega a MicService."""
        self.mic_service._mic_test_start_inner()

    def _mic_test_worker(self):
        """Wrapper: delega a MicService."""
        self.mic_service._mic_test_worker_inner()

    def _mic_metrics(self, raw, proc):
        """Wrapper: delega a MicService (con fallback standalone)."""
        ms = getattr(self, "mic_service", None)
        if ms is not None and hasattr(ms, "_compute_mic_metrics"):
            return ms._compute_mic_metrics(raw, proc)
        # Fallback: implementación inline para compatibilidad con tests Fake
        return MicTestMixin._compute_mic_metrics(self, raw, proc)

    # ── Optimizador de microfono (integrado, sin salir de la app) ──────────
    def _open_mic_opt(self):
        """Ventana del optimizador de microfono (delega a MicService)."""
        self.mic_service.open_mic_optimizer()

    def _mic_opt_start(self, do_apply):
        """Wrapper: delega a MicService."""
        target = getattr(self, "mic_service", self)
        if hasattr(target, "_mic_opt_start_inner"):
            target._mic_opt_start_inner(do_apply)
        else:
            MicTestMixin._mic_opt_start_inner(self, do_apply)

    def _mic_opt_worker(self, do_apply, mic_name=""):
        """Wrapper: delega a MicService."""
        target = getattr(self, "mic_service", self)
        if hasattr(target, "_mic_opt_worker_inner"):
            target._mic_opt_worker_inner(do_apply, mic_name)
        else:
            MicTestMixin._mic_opt_worker_inner(self, do_apply, mic_name)

    def _open_config(self):
        """Abre el diálogo de configuración (delega a ConfigDialogMixin)."""
        self.open_config_dialog()

    def _loadhist(self):
        """Carga el historial de grabaciones desde disco."""
        try:
            files = sorted([f for f in os.listdir(OUTPUT_DIR) if f.endswith("_mejorado.wav")], reverse=True)[:30]
            for f in files:
                self._addhist(os.path.join(OUTPUT_DIR, f))
        except OSError:
            pass
        if not self.history:
            self._show_hist_empty_state()

    def _show_hist_empty_state(self):
        """Muestra un empty state motivador y cercano en la biblioteca de clases."""
        if not hasattr(self, "hist_frame"):
            return
        if hasattr(self, "_hist_empty_widget") and self._hist_empty_widget:
            try:
                self._hist_empty_widget.destroy()
            except Exception:
                pass
            self._hist_empty_widget = None

        ef = self._frame(self.hist_frame, fg_color="transparent")
        ef.pack(fill="both", expand=True, padx=8, pady=24)
        self._lbl(ef, "", font=(self.FH, 24), text_color=C["accent"]).pack(pady=(6, 4))
        self._lbl(ef, "Biblioteca Vacía", font=(self.FH, 11, "bold"), text_color=C["text"]).pack(pady=(0, 2))
        self._lbl(
            ef,
            "Tus grabaciones y notas aparecerán aquí para estudiar cuando quieras.",
            font=(self.FB, 9),
            text_color=C["muted"],
            wraplength=220,
            justify="center",
        ).pack(pady=(0, 6))
        self._hist_empty_widget = ef

    def _addhist(self, path):
        """Aniade una entrada al historial de grabaciones."""
        if path in [h["path"] for h in self.history]:
            return
        if hasattr(self, "_hist_empty_widget") and self._hist_empty_widget:
            try:
                self._hist_empty_widget.destroy()
            except Exception:
                pass
            self._hist_empty_widget = None
        name = os.path.basename(path).replace("_mejorado.wav", "")
        self.history.append({"path": path, "name": name})
        if CTK:
            b = ctk.CTkButton(
                self.hist_frame,
                text=" " + name,
                anchor="w",
                font=(self.FB, 11),
                height=36,
                corner_radius=8,
                fg_color=C["button"],
                text_color=C["text"],
                hover_color=C["border"],
                border_width=1,
                border_color=C["border"],
                command=lambda p=path: self._selhist(p),
            )
            b.pack(fill="x", pady=(0, 4), padx=2)
            b._path = path
            self._themeable.append(("btn", b, "button"))
        else:
            b = ctk.Button(
                self.hist_frame,
                text=name,
                anchor="w",
                font=(self.FB, 11),
                bg=C["card"],
                fg=C["text"],
                command=lambda p=path: self._selhist(p),
            )
            b.pack(fill="x", pady=(0, 4))
            b._path = path

    def _selhist(self, path):
        """Selecciona una entrada del historial."""
        self.sel = path
        for btn in ("btransh", "bdel", "bcompile"):
            b = getattr(self, btn, None)
            if b is not None:
                try:
                    b.configure(state="normal" if btn != "bcompile" or self.compile_buffer else "disabled")
                except Exception:
                    pass

        # Cargar waveform del audio seleccionado
        if hasattr(self, "waveform_player") and self.waveform_player:
            self.waveform_player.load(path)
            # Habilitar botón de play
            try:
                self.waveform_player.play_btn.configure(state="normal")
            except Exception:
                pass

        for c in self.hist_frame.winfo_children():
            if hasattr(c, "_path"):
                col = C["accent"] if c._path == path else (C["button"] if CTK else "card")
                if CTK:
                    c.configure(fg_color=col)
                else:
                    c.config(bg=col)

    def _play(self):
        """Reproduce el ultimo archivo de audio grabado."""
        if not self.sel:
            return
        try:
            if sys.platform == "win32":
                os.startfile(self.sel)
            elif sys.platform == "darwin":
                subprocess.call(["open", self.sel])
            else:
                subprocess.call(["xdg-open", self.sel])
        except Exception as e:
            self._msg("error", "Error", str(e))

    def _transh(self):
        """Transcribe una entrada del historacion."""
        if not self.sel:
            return
        self.last_path = self.sel
        self._starttrans(False)

    def _delh(self):
        """Elimina una entrada del historial."""
        if not self.sel:
            return
        if not self._ask("Eliminar", "Borrar permanentemente?"):
            return
        try:
            base = self.sel.replace("_mejorado.wav", "")
            for s in ["_mejorado.wav", "_raw.wav", "_transcripcion.txt", "_con_timestamps.txt", "_adaptacion.txt"]:
                try:
                    os.remove(base + s)
                except OSError:
                    pass
            self.history = [h for h in self.history if h["path"] != self.sel]
            for c in list(self.hist_frame.winfo_children()):
                if hasattr(c, "_path") and c._path == self.sel:
                    c.destroy()
            self.sel = None
            self.bplay.configure(state="disabled")
            self.btransh.configure(state="disabled")
            self.bdel.configure(state="disabled")
            if not self.history:
                self._show_hist_empty_state()
        except Exception as e:
            self._msg("error", "Error", str(e))

    def _compile(self):
        """Compila todas las transcripciones en un solo documento."""
        if not self.compile_buffer:
            self._msg("info", "Compilacion", "Aun no hay transcripciones. Transcribe primero algunas clases.")
            return
        if self.config.get("colab_url"):
            self._apptxt(f"\nCompilando {len(self.compile_buffer)} clases en Colab...\n")
            threading.Thread(target=self._compile_worker, daemon=True).start()
        else:
            compiled = []
            for i, item in enumerate(self.compile_buffer, 1):
                compiled.append(f"\n{'=' * 60}\nCLASE {i}\n{'=' * 60}\n{item['text']}\n")
            text = "\n".join(compiled)
            self._set_adapt_text(text, "Compilacion Local", "")
            self._msg("info", "Compilado", f"Se han unido {len(self.compile_buffer)} transcripciones.")

    def _compile_worker(self):
        """Metodo interno: compile worker."""
        try:
            import requests

            url = self.config["colab_url"].rstrip("/")
            key = self.config.get("colab_key", "")
            r = requests.post(
                f"{url}/compile",
                headers={"X-API-Key": key},
                data={"title": "Compilacion AudioClass", "mode": "full"},
                timeout=60,
            )
            if r.status_code == 200:
                data = r.json()
                self.q.put(("log", f"\nCompilacion lista\n{data.get('preview', '')[:500]}...\n"))
            else:
                self.q.put(("log", f"\nError: {r.status_code}\n"))
        except Exception as e:
            self.q.put(("log", f"\nError: {e}\n"))

    def _togglerec(self):
        """Alterna entre iniciar y pausar la grabacion."""
        if not self.recording:
            self._startrec()

    def _disk_ok(self, mb_needed):
        """Comprueba que haya al menos mb_needed MB libres en el disco
        donde se guardan las grabaciones. Si no se puede comprobar
        (otro SO, permisos), asume que hay espacio."""
        try:
            free = shutil.disk_usage(OUTPUT_DIR).free
            return free >= mb_needed * 1024 * 1024
        except Exception:
            return True

    def _mic_device_id(self):
        """Delegacion de instancia: id del microfono configurado o None."""
        return _mic_device_id_for(getattr(self, "config", None) or {})

    def _startrec(self):
        # Idempotencia: ya grabando (doble clic) o un procesamiento anterior
        # sigue en curso -> no arrancar otra vez. _proc_active (no _stop_done)
        # es la senal correcta: _stop_done se reinicia en _procsave, y guardar
        # con el bloquearia el ciclo grabar->parar->grabar para siempre.
        # _mic_probe_pending cubre el doble clic mientras dura el pre-check.
        """Inicia la grabacion de audio."""
        if (
            getattr(self, "recording", False)
            or getattr(self, "_proc_active", False)
            or getattr(self, "_mic_probe_pending", False)
        ):
            return
        if not self._disk_ok(100):
            self._msg("warning", "Espacio", "Necesitas 100 MB libres.")
            return
        # Si la prueba de microfono esta corriendo, abortarla: dos InputStreams
        # simultaneos pueden fallar en algunos host APIs de PortAudio.
        if getattr(self, "_mic_busy", False):
            try:
                if hasattr(self, "mic_test_top") and self.mic_test_top.winfo_exists():
                    self.mic_test_top.destroy()
            except Exception:
                pass
            self._mic_busy = False

        # ── Pre-check de nivel de entrada ──────────────────────────────────
        # Mide ~1.5 s ANTES de grabar (hilo; la UI sigue respondiendo). Si el
        # microfono esta muy debil (p90 < umbral), _mic_probe_done muestra una
        # advertencia visible y pide confirmacion; solo entonces arranca la
        # grabacion real (_begin_recording).
        self._mic_probe_pending = True
        try:
            self.lstatus.configure(text="Comprobando micrófono...", text_color=C["warn"])
        except Exception:
            pass
        threading.Thread(target=self._mic_probe_worker, daemon=True).start()

    def _mic_probe_worker(self):
        """Hilo del pre-check: captura ~1.5 s y calcula el p90 del RMS de
        tramos de 100 ms (misma metrica que optimizar_mic.py). Envia el nivel
        por la cola. Si el microfono no se puede abrir, el nivel reportado es
        None y _mic_probe_done lo trata como debil (abre advertencia) en vez de
        grabar en silencio.
        Si el mic configurado produce silencio, intenta auto-detectar el mejor
        microfono disponible (via _find_best_mic, que usa sd.InputStream). En
        ese caso se CONSERVA la primera medicion silenciosa para no perderla:
        si el auto-detect no encuentra nada mejor, se reporta ese nivel
        silencioso (no None) y asi se dispara la advertencia."""
        try:
            configured_dev = _mic_device_id_for(getattr(self, "config", None) or {})
            probe_sr = SAMPLE_RATE
            needs_resample = False
            import mic_troubleshooter as mt

            if sd is not None:
                try:
                    sd.check_input_settings(device=configured_dev, samplerate=SAMPLE_RATE, channels=CHANNELS)
                except Exception:
                    compat = mt.check_device_compatibility(configured_dev, target_sr=SAMPLE_RATE)
                    if compat.get("needs_resampling") and compat.get("native_sr"):
                        probe_sr = compat["native_sr"]
                        needs_resample = True
                        if configured_dev is None and compat.get("device_id") is not None:
                            configured_dev = compat["device_id"]

            win = int(0.1 * probe_sr)
            win_measure = int(0.1 * SAMPLE_RATE)
            buf = []

            def cb(indata, frames, ti, status):
                """Metodo interno: cb."""
                flat = indata.copy().flatten()
                if needs_resample and len(flat) > 0:
                    flat = mt.resample_audio(flat, probe_sr, SAMPLE_RATE)
                gain = float((getattr(self, "config", None) or {}).get("mic_gain", 1.0) or 1.0)
                if gain > 1.0 and len(flat) > 0:
                    flat = np.clip(flat * gain, -1.0, 1.0)
                buf.append(flat)

            # Intentar con el mic configurado primero
            try:
                with sd.InputStream(
                    samplerate=probe_sr,
                    channels=CHANNELS,
                    dtype=DTYPE,
                    blocksize=win,
                    callback=cb,
                    device=configured_dev,
                ):
                    time.sleep(MIC_PROBE_SECONDS)
            except Exception:
                pass

            # Medir el nivel del intento inicial (aunque sea silencio) para no
            # perderlo al entrar a auto-detectar.
            first_p90 = None
            pipe = getattr(getattr(self, "transcription_service", None), "pipeline", getattr(self, "pipeline", None))
            if buf and pipe:
                raw0 = np.concatenate(buf).flatten()
                fr0 = pipe._frame_rms(raw0.astype(np.float64), win_measure, win_measure // 2)
                first_p90 = float(np.percentile(fr0, 90)) if len(fr0) else 0.0

            # Si el mic configurado da silencio, auto-detectar el mejor microfono.
            if first_p90 is None or first_p90 < MIC_PROBE_P90_MIN:
                if not buf or all(np.max(np.abs(b)) < 0.001 for b in buf):
                    self.q.put(("status", "Buscando microfono activo..."))
                best_id, best_p90 = _find_best_mic()
                if best_id is not None and best_p90 > 0.005:
                    # Encontramos un mic con senal, usarlo
                    try:
                        buf = []
                        compat_b = mt.check_device_compatibility(best_id, target_sr=SAMPLE_RATE)
                        b_sr = compat_b.get("native_sr") or probe_sr or 44100
                        b_win = int(0.1 * b_sr)
                        b_resample = b_sr != SAMPLE_RATE

                        def cb_b(indata, frames, ti, status):
                            flat = indata.copy().flatten()
                            if b_resample and len(flat) > 0:
                                flat = mt.resample_audio(flat, b_sr, SAMPLE_RATE)
                            gain = float((getattr(self, "config", None) or {}).get("mic_gain", 1.0) or 1.0)
                            if gain > 1.0 and len(flat) > 0:
                                flat = np.clip(flat * gain, -1.0, 1.0)
                            buf.append(flat)

                        with sd.InputStream(
                            samplerate=b_sr,
                            channels=CHANNELS,
                            dtype=DTYPE,
                            blocksize=b_win,
                            callback=cb_b,
                            device=best_id,
                        ):
                            time.sleep(MIC_PROBE_SECONDS)
                        # Actualizar config con el mic encontrado
                        devs = sd.query_devices()
                        if best_id < len(devs):
                            found_name = str(devs[best_id]["name"])
                            self.config["mic_device"] = found_name
                            save_config(self.config)
                            self.q.put(("status", f"Mic auto-detectado: {found_name}"))
                    except Exception:
                        pass

            # Decidir el nivel a reportar: preferir la medicion real del buffer;
            # si el auto-detect no encontro nada, conservar el nivel silencioso
            # inicial (no None) para que se abra la advertencia en vez de grabar
            # en silencio. Solo es None si no hubo NINGUN audio en absoluto.
            if buf and pipe:
                raw = np.concatenate(buf).flatten()
                fr = pipe._frame_rms(raw.astype(np.float64), win_measure, win_measure // 2)
                p90 = float(np.percentile(fr, 90)) if len(fr) else 0.0
            elif first_p90 is not None:
                p90 = first_p90
            else:
                p90 = None
            self.q.put(("mic_probe", p90))
        except Exception:
            log_exc("mic probe")
            self.q.put(("mic_probe", None))

    def _mic_probe_done(self, level):
        """Resultado del pre-check (desde _poll): si el nivel de entrada es
        muy debil abre el dialogo de advertencia con p90 + medidor EN VIVO;
        si no, arranca la grabacion directo. Nunca bloquea la grabacion salvo
        que el usuario cancele explicitamente."""
        self._mic_probe_pending = False
        try:
            # level None (microfono no detectable / fallo de apertura) se trata
            # como debil: se abre la advertencia en vez de grabar en silencio.
            if level is None or level < MIC_PROBE_P90_MIN:
                self._open_mic_warn_dialog(level if level is not None else 0.0)
                return
        except Exception:
            # Si abrir el dialogo falla (p.ej. la ventana se cerro), no
            # bloquear nunca la grabacion: se continua con el flujo normal.
            log_exc("mic probe done")
        try:
            self._begin_recording()
        except Exception:
            log_exc("begin recording")
            self.recording = False

    def _open_mic_warn_dialog(self, level):
        """Dialogo de advertencia de microfono debil ANTES de grabar: muestra
        el p90 medido y un medidor EN VIVO para que el usuario vea cuanto
        mejora al acercarse al microfono antes de decidir Continuar/Cancelar."""
        if getattr(self, "mic_warn_top", None) is not None:
            try:
                if self.mic_warn_top.winfo_exists():
                    self.mic_warn_top.lift()
                    self.mic_warn_top.focus_force()
                    return
            except Exception:
                pass

        self._mic_warn_decided = False
        # Running max del p90 de la sesion en vivo: arranca en el p90 medido
        # por el pre-check y solo sube si el usuario alcanza mejor senal.
        self.mic_warn_frames = []
        self.mic_warn_best_p90 = level
        # Tendencia del p90 para el mini-grafico: ventanas de 0.5 s (5
        # lecturas), max 20 barras = ultimos ~10 s. Arranca con el p90
        # medido por el pre-check para ver el punto de partida.
        self.mic_warn_bucket = []
        self.mic_warn_p90_hist = [level]
        top = ctk.CTkToplevel(self) if CTK else ctk.Toplevel(self)
        top.title("Micrófono muy bajo")
        top.geometry("620x490")
        top.transient(self)
        try:
            top.grab_set()
        except Exception:
            pass
        self.mic_warn_top = top

        self._lbl(top, "Micrófono muy bajo", font=(self.FH, 17, "bold"), text_color=C["err"]).pack(pady=(16, 4))
        db = 20 * np.log10(max(level, 1e-6))
        self._lbl(
            top,
            f"Nivel medido: p90 = {level:.4f}  ({db:+.0f} dB) — por debajo del umbral de voz.",
            font=(self.FB, 11),
            text_color=C["text"],
        ).pack(pady=(0, 4))
        self._lbl(
            top,
            "Acércate al micrófono y habla: el medidor se actualiza en vivo.\n"
            "La grabación puede salir casi en silencio si el nivel no sube.",
            font=(self.FB, 11),
            text_color=C["muted"],
            wraplength=520,
        ).pack(pady=(0, 10))

        lvl_row = self._frame(top, fg_color="transparent")
        lvl_row.pack(fill="x", padx=36, pady=(0, 6))
        self._lbl(lvl_row, "Ahora:", font=(self.FB, 11)).pack(side="left", padx=(0, 8))
        if CTK:
            self.mic_warn_bar = ctk.CTkProgressBar(
                lvl_row, width=300, height=16, corner_radius=8, fg_color=C["button"], progress_color=C["muted"]
            )
            self.mic_warn_bar.set(min(1.0, level * 10))
        else:
            self.mic_warn_bar = ttk.Progressbar(lvl_row, mode="determinate", maximum=100)
            self.mic_warn_bar["value"] = min(100, level * 1000)
        self.mic_warn_bar.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.mic_warn_lbl = self._lbl(lvl_row, f"{db:+.0f} dB", font=(self.FB, 11), text_color=C["warn"])
        self.mic_warn_lbl.pack(side="left")

        best_row = self._frame(top, fg_color="transparent")
        best_row.pack(fill="x", padx=36, pady=(0, 4))
        self._lbl(best_row, "Mejor p90:", font=(self.FB, 11)).pack(side="left", padx=(0, 8))
        self.mic_warn_best_lbl = self._lbl(
            best_row,
            f"{level:.4f} ({db:+.0f} dB)  meta 0.03 (-30 dB)",
            font=(self.FH, 11, "bold"),
            text_color=C["warn"],
        )
        self.mic_warn_best_lbl.pack(side="left")

        # Mini-grafico de tendencia: la evolucion del p90 al acercarse al
        # microfono, con la linea punteada de la meta (0.03 / -30 dB).
        trend_row = self._frame(top, fg_color="transparent")
        trend_row.pack(fill="x", padx=36, pady=(2, 2))
        self._lbl(trend_row, "Tendencia p90 (10 s):", font=(self.FB, 9), text_color=C["muted"]).pack(
            side="left", padx=(0, 8)
        )
        self.mic_warn_trend = tk.Canvas(
            trend_row, width=380, height=40, bg=C["card"], highlightthickness=1, highlightbackground=C["border"]
        )
        self.mic_warn_trend.pack(side="left", fill="x", expand=True)

        self._lbl(
            top,
            "Meta: que la barra suba a verde (voz ≥ -30 dB / p90 ≥ 0.03).",
            font=(self.FB, 10),
            text_color=C["muted"],
        ).pack(pady=(0, 10))

        btns = self._frame(top, fg_color="transparent")
        btns.pack(pady=(0, 6))
        self._btn(
            btns,
            "Continuar grabando",
            lambda: self._mic_warn_decide(True),
            width=230,
            height=42,
            font=(self.FB, 12, "bold"),
            fg_color=C["err"],
            hover_color=C["err"],
        ).pack(side="left", padx=(0, 10))
        self._btn(
            btns, "Cancelar", lambda: self._mic_warn_decide(False), width=120, height=42, font=(self.FB, 12, "bold")
        ).pack(side="left")
        # Ruta de correccion sin cancelar: abre el optimizador y aplica la
        # optimizacion (nivel 100% + desmute + boost) directamente.
        opt_row = self._frame(top, fg_color="transparent")
        opt_row.pack(pady=(0, 14))
        self._btn(
            opt_row,
            "Abrir optimizador (corregir nivel ahora)",
            lambda: self._mic_warn_open_opt(),
            width=340,
            height=40,
            font=(self.FH, 12, "bold"),
            fg_color=C["ok"],
            hover_color=C["ok"],
        ).pack()
        top.protocol("WM_DELETE_WINDOW", lambda: self._mic_warn_decide(False))

        # Medidor en vivo mientras el dialogo esta abierto: el hilo mide el
        # nivel y envia el RMS de cada bloque (~100 ms) por la cola (_poll
        # actualiza la barra). Se detiene al decidir o a los 60 s.
        threading.Thread(target=self._mic_live_probe_worker, daemon=True).start()

    def _update_mic_warn_best(self, r):
        """Actualiza el 'Mejor p90' en vivo del dialogo de advertencia: ventana
        de ~3 s (30 lecturas) y running max del p90, para que el usuario sepa
        si YA alcanzo la meta (>= 0.03) aunque luego baje la voz."""
        frames = getattr(self, "mic_warn_frames", None)
        if frames is None:
            frames = []
            self.mic_warn_frames = frames
        frames.append(r)
        if len(frames) > 30:
            del frames[:-30]
        p90_now = float(np.percentile(frames, 90)) if frames else r
        best = max(getattr(self, "mic_warn_best_p90", 0.0), p90_now)
        self.mic_warn_best_p90 = best
        # Tendencia del p90: agrupa lecturas en ventanas de 0.5 s (5 lecturas)
        # y guarda su p90 (max 20 barras = ~10 s) para el mini-grafico.
        bucket = getattr(self, "mic_warn_bucket", None)
        if bucket is None:
            bucket = []
            self.mic_warn_bucket = bucket
        bucket.append(r)
        if len(bucket) >= 5:
            p90b = float(np.percentile(bucket, 90)) if bucket else r
            hist = getattr(self, "mic_warn_p90_hist", None)
            if hist is None:
                hist = []
                self.mic_warn_p90_hist = hist
            hist.append(p90b)
            if len(hist) > 20:
                del hist[:-20]
            del bucket[:]
            self._draw_mic_warn_trend()
        try:
            if getattr(self, "mic_warn_best_lbl", None) is not None and self.mic_warn_best_lbl.winfo_exists():
                bdb = 20 * np.log10(max(best, 1e-6))
                meta = "[OK] ¡Meta alcanzada!" if best >= 0.03 else "meta 0.03 (-30 dB)"
                self.mic_warn_best_lbl.configure(
                    text=f"{best:.4f} ({bdb:+.0f} dB)  {meta}", text_color=C["ok"] if best >= 0.03 else C["warn"]
                )
        except Exception:
            pass
        return best

    def _draw_mic_warn_trend(self):
        """Mini-grafico de la tendencia del p90 en el dialogo de advertencia:
        una barra por ventana de 0.5 s (ultimos ~10 s) y linea punteada de la
        meta (0.03 / -30 dB). Verde = meta alcanzada en esa ventana."""
        cv = getattr(self, "mic_warn_trend", None)
        if cv is None:
            return
        try:
            if not cv.winfo_exists():
                return
            cv.delete("all")
            w = int(cv.winfo_width())
            h = int(cv.winfo_height())
            if w < 20 or h < 10:
                return
            hist = getattr(self, "mic_warn_p90_hist", []) or []
            MAXB = 20
            bw = w / MAXB
            base = h - 2
            for i, v in enumerate(hist):
                db = 20 * np.log10(max(v, 1e-6))
                frac = min(1.0, max(0.0, (db + 60) / 60))
                bh = max(1.0, frac * (h - 6))
                x0 = i * bw
                col = C["ok"] if v >= 0.03 else (C["warn"] if v >= 0.01 else C["accent"])
                cv.create_rectangle(x0, base - bh, x0 + bw - 2, base, fill=col, outline="")
            # Linea de la meta: 0.03 ≈ -30.5 dB ≈ 49% de la escala
            fg = max(0.0, min(1.0, (20 * np.log10(0.03) + 60) / 60))
            yg = base - fg * (h - 6)
            cv.create_line(0, yg, w, yg, fill=C["ok"], dash=(2, 2))
        except Exception:
            pass

    def _mic_live_probe_worker(self):
        """Mide el nivel en vivo mientras el dialogo de advertencia esta
        abierto. Envia ("mic_live", rms) por la cola; nunca toca widgets."""
        try:
            import mic_troubleshooter as mt

            dev = _mic_device_id_for(getattr(self, "config", None) or {})
            compat = mt.check_device_compatibility(dev, target_sr=SAMPLE_RATE)
            live_sr = compat.get("native_sr") or SAMPLE_RATE
            win = int(0.1 * live_sr)
            t0 = time.time()

            gain = float((getattr(self, "config", None) or {}).get("mic_gain", 1.0) or 1.0)

            def cb(indata, frames, ti, status):
                """Metodo interno: cb."""
                r = float(np.sqrt(np.mean(indata.astype(np.float64) ** 2))) if len(indata) else 0.0
                r = min(1.0, r * gain)
                self.q.put(("mic_live", r))

            with sd.InputStream(
                samplerate=live_sr,
                channels=CHANNELS,
                dtype=DTYPE,
                blocksize=win,
                callback=cb,
                device=dev,
            ):
                while not getattr(self, "_mic_warn_decided", False) and time.time() - t0 < 60:
                    time.sleep(0.1)
        except Exception:
            log_exc("mic live probe")

    def _mic_warn_open_opt(self):
        """Boton 'Abrir optimizador' del dialogo de advertencia: cierra la
        advertencia (detiene el medidor en vivo), abre el optimizador y lanza
        la optimizacion directamente — corrige el nivel sin cancelar. La
        grabacion no arranca aqui: al terminar, el usuario pulsa Grabar y el
        pre-check ya pasa."""
        self._mic_warn_decided = True
        try:
            if getattr(self, "mic_warn_top", None) is not None:
                try:
                    if self.mic_warn_top.winfo_exists():
                        self.mic_warn_top.destroy()
                except Exception:
                    pass
                self.mic_warn_top = None
        except Exception:
            pass
        try:
            self.lstatus.configure(text="Listo", text_color=C["ok"])
        except Exception:
            pass
        try:
            self._open_mic_opt()
            self._mic_opt_start(True)
        except Exception:
            log_exc("mic warn open opt")

    def _mic_warn_decide(self, continuar):
        """Boton del dialogo de advertencia: cierra, detiene el medidor en
        vivo y arranca la grabacion (True) o cancela restaurando la UI (False)."""
        self._mic_warn_decided = True
        try:
            if getattr(self, "mic_warn_top", None) is not None:
                try:
                    if self.mic_warn_top.winfo_exists():
                        self.mic_warn_top.destroy()
                except Exception:
                    pass
                self.mic_warn_top = None
        except Exception:
            pass
        if continuar:
            try:
                self._begin_recording()
            except Exception:
                log_exc("begin recording")
                self.recording = False
        else:
            try:
                self.lstatus.configure(text="Listo", text_color=C["ok"])
            except Exception:
                pass

    def _prompt_rec_consent(self):
        """Aviso de grabacion (una vez): el usuario debe informar a los demas
        participantes de que se esta grabando (requisito en estados all-party
        y en el ambito laboral). Devuelve True si se acepta grabar."""
        return self._ask(
            "Aviso de grabación",
            "AudioClass grabará el audio de esta sesión.\n\n"
            "Si hay otras personas, debes informarles de que la sesión se está grabando "
            "y obtener su consentimiento cuando la ley lo exija (en particular en estados "
            "de consentimiento de todos los participantes y en entornos laborales).\n\n"
            "¿Quieres comenzar la grabación?",
        )

    def _begin_recording(self):
        """Arranca la grabacion real (invocada por _mic_probe_done tras el
        pre-check de nivel de entrada). Contiene el cuerpo original de
        _startrec a partir de self.recording = True."""
        # V1 Grabar sin consentimiento: aviso obligatorio la primera vez.
        if not self.config.get("rec_consent_ack", False):
            if not self._prompt_rec_consent():
                try:
                    self.lstatus.configure(text="Listo", text_color=C["ok"])
                except Exception:
                    pass
                return
            self.config["rec_consent_ack"] = True
            save_config(self.config)
        self.recording = True
        self.stop_ev.clear()
        self._stop_done = False
        with self.buffer_lock:
            self.buffer = []
        self._audio_overflows = 0
        self.vu_clips = 0
        self.vu_low = 0
        self.vu_rms_hist = []
        self.vu_static = False
        self.vu_rms_hist_full = []
        # ── Streaming a disco (#4): clases largas no acumulan cientos de MB en
        # RAM. El audio se vuelca a un archivo temporal .raw (float32) mientras
        # se graba y en memoria solo quedan las ultimas ~2s para el waveform.
        # _procsave lee el archivo completo al detener.
        # Streaming: abrir el temporal. Si falla, revertir el estado para que
        # la UI no quede colgada en "GRABANDO".
        try:
            self._rec_raw_path = os.path.join(tempfile.gettempdir(), f"ac_rec_{int(time.time() * 1000)}.raw")
            self._rec_fp = open(self._rec_raw_path, "wb")
        except Exception as e:
            log_exc("startrec open raw")
            self.recording = False
            self._msg("error", "Grabacion", f"No se pudo iniciar: {str(e)[:60]}")
            return
        self._rec_bytes = 0
        self._flusher_thread = None
        if CTK:
            self.vu_bar.set(0)
            self.vu_lbl.configure(text="-∞ dB", text_color=C["muted"])
        else:
            self.vu_bar["value"] = 0
            self.vu_lbl.configure(text="-∞ dB", fg=C["muted"])
        try:
            self.vu_warn.configure(text="")
            if hasattr(self, "vu_hist"):
                self.vu_hist.delete("all")
        except Exception:
            pass
        self.vizbuf = np.zeros(VISUAL_SAMPLES, dtype=np.float32)
        self.cancel = False
        self._set_step(1)

        self.brec.pack_forget()
        try:
            if hasattr(self, "lrec_timer") and self.bstop.master == self.lrec_timer.master:
                self.bstop.pack(side="left", padx=(16, 6), pady=10, before=self.lrec_timer)
            elif hasattr(self, "btr") and self.bstop.master == self.btr.master:
                self.bstop.pack(side="left", padx=(18, 12), pady=16, before=self.btr)
            else:
                self.bstop.pack(side="left", padx=(16, 6), pady=10)
        except Exception:
            self.bstop.pack(side="left", padx=(16, 6), pady=10)
        self.lstatus.configure(text="GRABANDO", text_color=C["err"])
        self.btr.configure(state="disabled")
        self.bts.configure(state="disabled")
        self.bpdf.configure(state="disabled")
        self.bdocx.configure(state="disabled")
        self.bdocs.configure(state="disabled")
        if hasattr(self, "bmd"):
            self.bmd.configure(state="disabled")
        if hasattr(self, "banki"):
            self.banki.configure(state="disabled")
        self._disable_adapt_buttons()
        self._cleartxt()
        self._clear_adapt()
        self._apptxt(
            f"Grabacion iniciada...\nPerfil: {self.transcription_service.pipeline.profile}\nManten silencio los primeros segundos para perfil de ruido.\n\n"
        )

        self.t0rec = time.time()
        self._updtimer()
        try:
            threading.Thread(target=self._recloop, daemon=True).start()
            self._flusher_thread = threading.Thread(target=self._rec_flusher, daemon=True)
            self._flusher_thread.start()
        except Exception as e:
            log_exc("startrec threads")
            self.recording = False
            try:
                self._rec_fp.close()
            except Exception:
                pass
            self._msg("error", "Grabacion", f"No se pudo iniciar: {str(e)[:60]}")
            return
        if MPL:
            self._updviz()
        self._updvu()

    def _stoprec(self):
        # Idempotente: un doble clic en "Detener" no debe lanzar dos _procsave
        # en paralelo sobre el mismo archivo temporal.
        """Detiene la grabacion y guarda el archivo WAV."""
        if getattr(self, "_stop_done", False):
            return
        self._stop_done = True
        self.recording = False
        self.stop_ev.set()
        # Proteger la UI: si una operacion Tk lanza (p.ej. TclError al cerrar
        # la ventana en pleno clic), _stop_done no debe quedar en True o la app
        # quedaria sin poder volver a grabar. Con esto el flujo siempre llega a
        # un punto de reinicio (camino sin audio o el finally de _procsave).
        try:
            self.bstop.pack_forget()
            if hasattr(self, "lrec_timer") and self.brec.master == self.lrec_timer.master:
                self.brec.pack(side="left", padx=(16, 6), pady=10, before=self.lrec_timer)
            elif hasattr(self, "btr") and self.brec.master == self.btr.master:
                self.brec.pack(side="left", padx=(18, 12), pady=16, before=self.btr)
            else:
                self.brec.pack(side="left", padx=(16, 6), pady=10)
            self.lstatus.configure(text="Procesando audio profesional...", text_color=C["warn"])
            self.ltime.configure(text="")
            if hasattr(self, "lrec_timer"):
                self.lrec_timer.configure(text="00:00")
        except Exception:
            pass
        # El medidor se apaga (el ticker _updvu deja de re-programarse solo)
        try:
            if CTK:
                self.vu_bar.set(0)
                self.vu_lbl.configure(text="-∞ dB", text_color=C["muted"])
            else:
                self.vu_bar["value"] = 0
                self.vu_lbl.configure(text="-∞ dB", fg=C["muted"])
            self.vu_warn.configure(text="")
            if hasattr(self, "vu_hist"):
                self.vu_hist.delete("all")
        except Exception:
            pass

        # Esperar a que el flusher termine de volcar el resto ANTES de decidir
        # si hubo audio: el flusher escribe al archivo y luego incrementa
        # _rec_bytes, asi que leerlo sin join podia dar un falso "sin audio".
        if getattr(self, "_flusher_thread", None):
            try:
                self._flusher_thread.join(timeout=10)
            except Exception:
                pass
            self._flusher_thread = None
        # Con streaming, el buffer en memoria puede estar vacio aunque haya
        # audio (ya volcado a disco): la senal de captura es el archivo .raw.
        with self.buffer_lock:
            empty_buf = not self.buffer
        if self._rec_bytes == 0 and empty_buf:
            self.lstatus.configure(text="No se capturo audio", text_color=C["warn"])
            try:
                self._rec_fp.close()
            except Exception:
                pass
            try:
                if os.path.exists(getattr(self, "_rec_raw_path", "")):
                    os.remove(self._rec_raw_path)
                    self._rec_raw_path = ""
            except Exception:
                pass
            # Reabrir el ciclo: sin audio no hay procsave que reinicie el flag.
            self._stop_done = False
            return
        threading.Thread(target=self._procsave, daemon=True).start()

    def _recloop(self):
        # El callback de audio debe ser lo mas ligero posible: si tarda mas que
        # la duracion de un bloque, PortAudio pierde muestras y la grabacion
        # sale con estatica y cortes. Solo se copia el bloque a la lista; el
        # buffer visual se reconstruye en el hilo principal (_updviz) y un
        # flusher (daemon) lo va volcando a disco en paralelo.
        """Loop principal de captura de audio en tiempo real."""
        dev_id = _mic_device_id_for(getattr(self, "config", None) or {})
        rec_sr = SAMPLE_RATE
        needs_resample = False
        import mic_troubleshooter as mt

        if sd is not None:
            try:
                sd.check_input_settings(device=dev_id, samplerate=SAMPLE_RATE, channels=CHANNELS)
            except Exception:
                compat = mt.check_device_compatibility(dev_id, target_sr=SAMPLE_RATE)
                if compat.get("needs_resampling") and compat.get("native_sr"):
                    rec_sr = compat["native_sr"]
                    needs_resample = True
                elif dev_id is not None:
                    # El dispositivo configurado no abre a 16 kHz: probar default.
                    dev_id = None
                    rec_sr = SAMPLE_RATE
                    needs_resample = False
                else:
                    dev_id = None
                    rec_sr = SAMPLE_RATE
                    needs_resample = False

        rec_bs = int(rec_sr * CHUNK_DUR)
        # Estado mutable para que el fallback pueda ajustar resampling.
        rs = {"sr": rec_sr, "needs": needs_resample}

        def cb(indata, frames, ti, status):
            """Metodo interno: cb."""
            if status and status.input_overflow:
                self._audio_overflows += 1
            if self.recording:
                # flatten() devuelve SIEMPRE una copia 1-D (CHUNK_SIZE,).
                # No usar .ravel() aqui: seria una vista del buffer interno de
                # PortAudio que se reutiliza en el siguiente bloque y corrompe
                # el audio; los bloques 2-D (CHUNK_SIZE,1) rompian v[-n:]=recent
                # en _updviz (broadcast error).
                flat = indata.flatten()
                if rs["needs"] and len(flat) > 0:
                    flat = mt.resample_audio(flat, rs["sr"], SAMPLE_RATE)
                gain = float((getattr(self, "config", None) or {}).get("mic_gain", 1.0) or 1.0)
                if gain > 1.0 and len(flat) > 0:
                    flat = np.clip(flat * gain, -1.0, 1.0)
                with self.buffer_lock:
                    self.buffer.append(flat)

        def _open_stream(device, sr, bs):
            return sd.InputStream(
                samplerate=sr,
                channels=CHANNELS,
                dtype=DTYPE,
                blocksize=bs,
                callback=cb,
                device=device,
            )

        try:
            with _open_stream(dev_id, rec_sr, rec_bs):
                self.stop_ev.wait()
        except Exception as e:
            if dev_id is not None:
                try:
                    fb_sr = SAMPLE_RATE
                    fb_needs = False
                    try:
                        sd.check_input_settings(device=None, samplerate=SAMPLE_RATE, channels=CHANNELS)
                    except Exception:
                        compat = mt.check_device_compatibility(None, target_sr=SAMPLE_RATE)
                        if compat.get("needs_resampling") and compat.get("native_sr"):
                            fb_sr = compat["native_sr"]
                            fb_needs = True
                    rs["sr"], rs["needs"] = fb_sr, fb_needs
                    with _open_stream(None, fb_sr, int(fb_sr * CHUNK_DUR)):
                        self.stop_ev.wait()
                        return
                except Exception:
                    pass
            log_exc("recloop")
            self.q.put(("rec_error", str(e)))
            self.recording = False

    def _rec_flusher(self):
        """Vuelca el audio grabado a disco por tramos. En RAM solo se conservan
        las ultimas ~2s (para el waveform); el resto se escribe como float32
        crudo al archivo temporal. Al detener, vuelca el resto y cierra."""
        KEEP = int(np.ceil(VISUAL_SAMPLES / CHUNK_SIZE)) + 4  # ~2s + margen
        try:
            while self.recording:
                time.sleep(1.0)
                arr = None
                with self.buffer_lock:
                    n = len(self.buffer)
                    if n > KEEP:
                        cut = n - KEEP
                        arr = np.concatenate(self.buffer[:cut]).flatten()
                        del self.buffer[:cut]
                if arr is not None:
                    self._rec_fp.write(np.ascontiguousarray(arr, dtype=np.float32).tobytes())
                    self._rec_bytes += len(arr) * 4
            # Vaciado final al detener
            arr = None
            with self.buffer_lock:
                if self.buffer:
                    arr = np.concatenate(self.buffer).flatten()
                    self.buffer = []
            if arr is not None:
                self._rec_fp.write(np.ascontiguousarray(arr, dtype=np.float32).tobytes())
                self._rec_bytes += len(arr) * 4
        except Exception:
            log_exc("rec_flusher")
        finally:
            try:
                self._rec_fp.close()
            except Exception:
                pass

    def _updtimer(self):
        """Actualiza el contador de tiempo durante la grabacion."""
        if self.recording:
            m, s = divmod(int(time.time() - self.t0rec), 60)
            tstr = f"{m:02d}:{s:02d}"
            # El cronometro se muestra junto a GRABANDO (area de controles,
            # siempre visible) y tambien en el pie si este cabe en pantalla.
            try:
                self.ltime.configure(text=tstr)
            except Exception:
                pass
            if hasattr(self, "lrec_timer"):
                try:
                    self.lrec_timer.configure(text=tstr)
                except Exception:
                    pass
            # Indicador REC parpadeante mientras se graba
            self.lstatus.configure(text=f"GRABANDO · {tstr}", text_color=C["err"])
            self.after(500, self._updtimer)

    def _updviz(self):
        """Actualiza la visualizacion de la onda de audio."""
        if self.recording and MPL:
            recent = None
            with self.buffer_lock:
                if self.buffer:
                    need = int(np.ceil(VISUAL_SAMPLES / CHUNK_SIZE)) + 2
                    recent = np.concatenate(self.buffer[-need:]).ravel()
            if recent is not None:
                n = len(recent)
                if n >= VISUAL_SAMPLES:
                    self.vizbuf = recent[-VISUAL_SAMPLES:]
                else:
                    v = np.zeros(VISUAL_SAMPLES, dtype=np.float32)
                    v[-n:] = recent
                    self.vizbuf = v
            self.line.set_data(np.arange(VISUAL_SAMPLES), self.vizbuf)
            mx = max(0.1, np.max(np.abs(self.vizbuf)) * 1.2)
            self.ax.set_ylim(-mx, mx)
            self.canvas.draw_idle()
            self.after(50, self._updviz)

    def _updvu(self):
        """Medidor de nivel en vivo mientras se graba: RMS de las ultimas
        muestras, dB y deteccion de recorte (picos cerca de 0 dBFS). Corre en
        el hilo principal (after), asi funciona aunque no haya matplotlib."""
        if not getattr(self, "recording", False):
            return
        try:
            rms, peak = 0.0, 0.0
            recent = None
            with self.buffer_lock:
                if self.buffer:
                    need = 6  # ultimas ~0.6 s
                    recent = np.concatenate(self.buffer[-need:])
            if recent is not None and len(recent) > 0:
                x = recent.astype(np.float64)
                rms = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
                peak = float(np.max(np.abs(x))) if len(x) else 0.0
            db = 20 * np.log10(max(rms, 1e-6))

            # Deteccion de "audio sin voz" (estatica): la voz real oscila entre
            # palabras y pausas (el RMS varia mucho), mientras que la estatica o
            # el ruido de fondo tiene un RMS CASI constante. Con una ventana de
            # ~3.2s (40 lecturas de 80ms), si el coeficiente de variacion
            # (std/mean) es muy bajo y el nivel no es silencio, es estatica.
            self.vu_rms_hist.append(rms)
            if len(self.vu_rms_hist) > 40:
                self.vu_rms_hist.pop(0)
            # Historico de los ultimos 10 s (125 lecturas de 80 ms) para el
            # mini-grafico debajo del medidor.
            self.vu_rms_hist_full.append(rms)
            if len(self.vu_rms_hist_full) > 125:
                self.vu_rms_hist_full.pop(0)
            if len(self.vu_rms_hist) >= 25 and time.time() - self.t0rec > 3.0:
                h = np.array(self.vu_rms_hist)
                hm = float(np.mean(h))
                hs = float(np.std(h))
                # Umbral de sensibilidad configurable (deslizador): mas alto =
                # detecta estatica mas facil (senal mas constante -> menor CV).
                sens = max(0.05, min(0.60, getattr(self, "vu_sens", 0.25)))
                # Des-latch: refleja la ventana ACTUAL (si luego hablas, el
                # aviso desaparece y el log final no es engañoso)
                self.vu_static = hm > 0.02 and hs / hm < sens
            self._draw_vu_hist()

            # Escala: -60 dB = 0% ... 0 dBFS = 100%
            frac = min(1.0, max(0.0, (db + 60) / 60))
            if CTK:
                self.vu_bar.set(frac)
                col = C["err"] if peak > 0.95 else (C["warn"] if db > -12 else C["accent"])
                self.vu_bar.configure(progress_color=col)
            else:
                self.vu_bar["value"] = min(100, frac * 100)
            if peak > 0.95:
                self.vu_clips += 1
                txt = f"{db:+.0f} dB RECORTE"
                col = C["err"]
            elif db < -45:
                # Micro muy bajo: se ignora durante los primeros segundos porque
                # la app pide silencio para el perfil de ruido (falso positivo).
                if time.time() - self.t0rec > 2.0:
                    self.vu_low += 1
                    txt = f"{db:+.0f} dB Bajo"
                    col = C["warn"]
                else:
                    txt = f"{db:+.0f} dB"
                    col = C["muted"]
            else:
                txt = f"{db:+.0f} dB"
                col = C["muted"]
            if CTK:
                self.vu_lbl.configure(text=txt, text_color=col)
            else:
                self.vu_lbl.configure(text=txt, fg=col)
            # Aviso en vivo de audio sin voz (estatica) mientras se graba
            if self.vu_static:
                wl = "Audio sin voz detectada"
                if CTK:
                    self.vu_warn.configure(text=wl, text_color=C["warn"])
                else:
                    self.vu_warn.configure(text=wl, fg=C["warn"])
        except Exception:
            pass
        self.after(80, self._updvu)

    def _draw_vu_hist(self):
        """Mini-grafico de los ultimos 10 s de nivel: barras proporcionales al
        RMS (escala -60..0 dBFS), doradas con la paleta activa y con franja
        ambar inferior mientras se detecte estatica (audio sin voz)."""
        cv = getattr(self, "vu_hist", None)
        if cv is None:
            return
        try:
            cv.delete("all")
            w = int(cv.winfo_width())
            h = int(cv.winfo_height())
            if w < 10 or h < 10:
                return
            hist = getattr(self, "vu_rms_hist_full", [])
            n = len(hist)
            if not n:
                return
            bw = w / 125.0
            base = h - 2
            for i, r in enumerate(hist):
                db = 20 * np.log10(max(r, 1e-6))
                frac = min(1.0, max(0.0, (db + 60) / 60))
                bh = max(1.0, frac * (h - 5))
                x0 = i * bw
                col = C["accent"]
                if db > -12:
                    col = C["warn"]
                if db > -3:
                    col = C["err"]
                cv.create_rectangle(x0, base - bh, x0 + max(bw - 0.4, 0.6), base, fill=col, outline="")
            if getattr(self, "vu_static", False):
                cv.create_rectangle(0, h - 3, w, h, fill=C["warn"], outline="")
        except Exception:
            pass

    def _vu_sens_changed(self, val):
        """Callback del deslizador de sensibilidad: guarda el umbral en config
        (persistente) y actualiza la etiqueta de valor. El guard de comparacion
        evita escribir config a cada tick del arrastre (ttk.Scale dispara el
        comando continuamente en modo fallback)."""
        try:
            v = max(0.05, min(0.60, round(float(val), 2)))
        except Exception:
            return
        self.vu_sens = v
        lbl = getattr(self, "vu_sens_val", None)
        if lbl is not None:
            try:
                if CTK:
                    lbl.configure(text=f"{v:.2f}", text_color=C["muted"])
                else:
                    lbl.configure(text=f"{v:.2f}", fg=C["muted"])
            except Exception:
                pass
        if abs(self.config.get("vu_sensitivity", 0.25) - v) > 1e-6:
            self.config["vu_sensitivity"] = v
            save_config(self.config)

    def _procsave(self):
        """Procesa y guarda el audio grabado.

        Lee el archivo temporal .raw, aplica el pipeline de audio
        profesional (reduccion de ruido, normalizacion, ecualizacion),
        guarda WAV mejorado y metadata JSON. En Modo Facil, inicia
        transcripcion automatica al terminar.

        Flags:
            _proc_active: True mientras este hilo corre (bloquea nueva grabacion).
            _stop_done: Se resetea al final para reabrir el ciclo grabar-parar.
        """
        # Flag activo: _close no debe borrar el temporal mientras este hilo lo
        # esta leyendo (el finally de aqui lo limpia al terminar, tambien en
        # error). Sin esto, cerrar justo tras detener daba un audio vacio.
        # my_raw se captura al INICIO: si el usuario vuelve a grabar antes de
        # que este finally corra, _rec_raw_path ya apunta a la grabacion nueva
        # y no debe borrarse (solo se limpia si sigue siendo el nuestro).
        my_raw = getattr(self, "_rec_raw_path", "")
        self._proc_active = True
        try:
            # #4 Streaming: el audio completo vive en el archivo temporal
            # (float32 crudo) que fue volcando el flusher durante la grabacion.
            raw = np.zeros(0, dtype=np.float32)
            if my_raw and os.path.exists(my_raw):
                with open(my_raw, "rb") as f:
                    raw = np.frombuffer(f.read(), dtype=np.float32).astype(np.float32).flatten()
            if len(raw) == 0:
                with self.buffer_lock:
                    if self.buffer:
                        raw = np.concatenate(self.buffer).flatten()

            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            dur = len(raw) / SAMPLE_RATE

            subj_obj = getattr(self, "subject_var", None)
            subj_val = subj_obj.get().strip() if subj_obj else str(self.config.get("last_subject", "General")).strip()
            if not subj_val:
                subj_val = "General"
            clean_subj = re.sub(r"[^\w\-]", "_", subj_val)
            prefix = f"clase_{clean_subj}_{ts}" if (clean_subj and clean_subj.lower() != "general") else f"clase_{ts}"

            rp = os.path.join(OUTPUT_DIR, f"{prefix}_raw.wav")
            self._savewav(rp, raw)
            log_info(f"Audio crudo guardado: {rp} ({dur:.1f}s)")
            self.q.put(("log", f"Audio original guardado ({subj_val})\n"))

            self.q.put(("status", "Aplicando pipeline profesional..."))

            def progress(step, total, name):
                """Metodo interno: progress."""
                self.q.put(("log", f"{step}/{total}: {name}\n"))
                self.q.put(("progress", (step / total, name)))

            proc = self.transcription_service.pipeline.process(raw, progress_callback=progress)

            pp = os.path.join(OUTPUT_DIR, f"{prefix}_mejorado.wav")
            self._savewav(pp, proc)

            self.last_path = pp
            self.q.put(("log", "Audio mejorado guardado\n\n"))

            # #8 Metadata por grabacion: JSON junto a los WAV con duracion,
            # perfil, modelo y metricas de calidad (para el historial e informes).
            meta: dict = {}
            try:
                meta = {
                    "fecha": ts,
                    "materia": subj_val,
                    "duracion_s": round(dur, 2),
                    "perfil": self.config.get("audio_profile", ""),
                    "modelo": getattr(self, "last_model", "Whisper"),
                    "overflows": getattr(self, "_audio_overflows", 0),
                    "vu_clips": getattr(self, "vu_clips", 0),
                    "vu_low": getattr(self, "vu_low", 0),
                    "vu_static": bool(getattr(self, "vu_static", False)),
                }
            except Exception:
                log_exc("metadata")

            if getattr(self, "_audio_overflows", 0) > 0:
                self.q.put(
                    (
                        "log",
                        f"Se detectaron {self._audio_overflows} desbordamientos de audio.\n"
                        "Puede haber cortes o estatica. Cierra programas pesados y vuelve a grabar si es necesario.\n",
                    )
                )
            if getattr(self, "vu_clips", 0) > 0:
                self.q.put(
                    (
                        "log",
                        f"Se detectaron {self.vu_clips} momentos de recorte (volumen al limite).\n"
                        "Baja el volumen del microfono o alejate un poco para mejor calidad.\n",
                    )
                )
            # Umbral minimo (5 lecturas = 0.4s) para evitar falsos positivos
            if getattr(self, "vu_low", 0) > 5:
                self.q.put(
                    (
                        "log",
                        f"Nivel de micro muy bajo detectado ({self.vu_low} lecturas).\n"
                        "Acerca el microfono o sube el volumen de entrada para mejor transcripcion.\n",
                    )
                )
            # Audio sin voz (estatica): nivel casi constante -> no hay voz real
            if getattr(self, "vu_static", False):
                self.q.put(
                    (
                        "log",
                        "Audio sin voz detectada (nivel constante / estatica).\n"
                        "La transcripcion saldra vacia. Revisa el microfono, el cable o el nivel de entrada, y vuelve a grabar.\n",
                    )
                )

            # --- VERIFICACION DE CALIDAD DE AUDIO (anti-fallo) ---
            final_qa = None
            if AUDIO_QA:
                try:
                    qa_report = check_audio_quality(raw, sr=SAMPLE_RATE, config=self.config)
                    final_qa = qa_report
                    self.q.put(("log", "\n--- Verificacion de calidad de audio ---\n"))
                    self.q.put(("log", format_report_text(qa_report) + "\n"))

                    if qa_report.auto_fixable or qa_report.verdict != "OK":
                        fixes, raw_fixed = solve_audio_issues(raw, sr=SAMPLE_RATE, report=qa_report, config=self.config)
                        if fixes:
                            self.q.put(("log", format_fix_report(fixes) + "\n"))
                            raw = raw_fixed
                            rp_fixed = os.path.join(OUTPUT_DIR, f"{prefix}_corregido.wav")
                            self._savewav(rp_fixed, raw)
                            proc = self.transcription_service.pipeline.process(raw, progress_callback=progress)
                            pp = os.path.join(OUTPUT_DIR, f"{prefix}_mejorado.wav")
                            self._savewav(pp, proc)
                            self.last_path = pp
                            final_qa = check_audio_quality(raw, sr=SAMPLE_RATE, config=self.config)
                            self.q.put(("log", f"\nCalidad tras la corrección: {final_qa.verdict}\n"))
                            self.q.put(("log", "Audio corregido y re-procesado.\n"))

                    if qa_report.verdict != "OK":
                        manual = suggest_manual_actions(qa_report)
                        if (
                            manual
                            and manual[0] != "El audio esta en buen estado. No se requieren acciones adicionales."
                        ):
                            self.q.put(("log", "\nAcciones recomendadas:\n"))
                            for act in manual:
                                self.q.put(("log", f"  {act}\n"))
                except Exception as e_qa:
                    log_exc("audio quality check")
                    self.q.put(("log", f"Verificacion de calidad: error interno ({e_qa})\n"))

            try:
                if final_qa is not None:
                    meta["quality"] = {
                        "verdict": final_qa.verdict,
                        "rms_p90": round(final_qa.rms_p90, 4),
                        "peak": round(final_qa.peak, 4),
                        "snr_db": round(final_qa.snr_db, 1),
                        "clipping_pct": round(final_qa.clipping_pct, 2),
                        "silence_ratio": round(final_qa.silence_ratio, 2),
                        "issues": final_qa.issues,
                    }
                with open(os.path.join(OUTPUT_DIR, f"{prefix}.json"), "w", encoding="utf-8") as f:
                    json.dump(meta, f, indent=2, ensure_ascii=False)
            except Exception:
                log_exc("metadata")

            self.q.put(("status", "Listo para transcribir"))
            self.q.put(("enable_rec", None))
            self.q.put(("addhist", pp))

            is_battery_mode = bool(getattr(self, "battery_saver_var", None) and self.battery_saver_var.get())
            if is_battery_mode:
                self.q.put(
                    (
                        "log",
                        "\nModo Ahorro de Batería activo: Audio procesado y guardado en grabaciones/.\nLa transcripción ha sido aplazada para ahorrar batería y CPU.\nPulsa 'Transcribir' cuando desees procesarla.\n\n",
                    )
                )
                self.q.put(("status", "Audio guardado (Modo Batería). Listo para transcribir"))
                self.after(300, lambda: self._show_toast("Modo Batería: Grabación guardada sin transcribir", kind="ok"))
            elif self.easy_var.get() and self.config.get("gemini_api_key"):
                self.q.put(("log", "\nModo Facil: iniciando transcripcion automatica...\n"))
                self.after(500, lambda: self._starttrans(False, auto_adapt=True))

        except Exception as e:
            log_exc("procsave")
            self.q.put(("status", f"Error: {str(e)[:50]}"))
            self.q.put(("log", f"Error: {e}\n"))
        finally:
            # Limpiar el temporal SIEMPRE (exito o error): no dejar .raw en
            # %TEMP% que se acumulen en cierres anormales. Se hace ANTES de
            # liberar _proc_active: mientras el flag sigue en True, _startrec
            # no puede arrancar una grabacion nueva, asi que _rec_raw_path
            # todavia es my_raw y la comparacion siempre acierta (sin race).
            try:
                if my_raw and self._rec_raw_path == my_raw and os.path.exists(my_raw):
                    os.remove(my_raw)
                    self._rec_raw_path = ""
            except Exception:
                pass
            # Reabrir el ciclo grabar->parar->grabar (exito o error).
            self._proc_active = False
            self._stop_done = False

    def _savewav(self, path, arr):
        """Guarda el buffer de audio como archivo WAV."""
        wavfile.write(path, SAMPLE_RATE, np.int16(np.clip(arr, -1.0, 1.0) * 32767))

    def _starttrans(self, timestamps, auto_adapt=False):
        """Inicia el proceso de transcripcion del audio grabado.

        Selecciona el motor segun la configuracion (local, gemini,
        openai, colab) y lanza la transcripcion en un hilo separado.
        Muestra progreso en vivo con barra y ETA.

        Args:
            timestamps: True para incluir timestamps en la transcripcion.
            auto_adapt: True para ejecutar adaptacion academica automatica
                        despues de transcribir (solo en Modo Facil).
        """
        if not self.last_path or not os.path.exists(self.last_path):
            self._msg("warning", "Sin audio", "Primero graba y deten una clase.")
            return

        # Guarda anti doble inicio (boton pulsado + auto-reanudacion pendiente)
        if self._transcribing:
            return

        mode = self.mode_var.get()

        if mode == "cloud" and not self.config.get("colab_url"):
            self._msg("warning", "Cloud", "Configura la URL de Colab en Configuracion.")
            return

        # --- GATE DE CALIDAD: verificar audio antes de transcribir ---
        if AUDIO_QA:
            try:
                qa = check_wav_file(self.last_path, sr=SAMPLE_RATE, config=self.config)
                if qa.verdict == "FAIL":
                    self._apptxt(f"\nAudio insuficiente para transcribir:\n{qa.message}\n\n")
                    for s in qa.suggestions:
                        self._apptxt(f"  {s}\n")
                    self._msg(
                        "error", "Calidad de audio insuficiente", f"{qa.message}\n\n{' | '.join(qa.suggestions[:2])}"
                    )
                    self.q.put(("status", "Audio insuficiente para transcribir"))
                    self.q.put(("enable", None))
                    return
                if qa.verdict == "WARN":
                    self._apptxt(f"\nAdvertencia de calidad: {qa.message}\n")
                    for s in qa.suggestions[:2]:
                        self._apptxt(f"  {s}\n")
                    self.q.put(("status", f"Calidad: {qa.verdict} - {qa.issues[0] if qa.issues else 'advertencia'}"))
            except Exception:
                log_exc("qa gate")

        self.cancel = False
        self._last_trans_req = (timestamps, auto_adapt)
        # Oculta la insignia 'Revisado por IA' hasta que termine esta pasada
        if hasattr(self, "lbadge"):
            try:
                self.lbadge.pack_forget()
            except Exception:
                pass
        # Limpia una cancelacion previa: si el usuario cancelo la transcripcion
        # anterior, stop_ev queda seteado y mataria la nueva (cancelled inmediato).
        self.stop_ev.clear()
        self.btr.configure(state="disabled")
        self.bts.configure(state="disabled")
        self.bpdf.configure(state="disabled")
        self.bdocx.configure(state="disabled")
        self.bdocs.configure(state="disabled")
        if hasattr(self, "bmd"):
            self.bmd.configure(state="disabled")
        if hasattr(self, "banki"):
            self.banki.configure(state="disabled")
        self.bcancel.configure(state="normal")
        self._disable_adapt_buttons()

        if CTK:
            self.pbar.set(0)
        else:
            self.pbar["value"] = 0
        self.lprog.configure(text="Iniciando transcripcion...")
        self._apptxt("\nIniciando transcripcion...\n")

        self._transcribing = True
        self._trans_start = time.time()
        self._trans_msg = "Iniciando transcripción..."
        self._trans_frac = 0.0  # progreso actual (para ETA del ticker)
        self._last_partial_len = 0  # throttle del streaming en vivo
        self._trans_ticker()

        if mode in ("local", "parakeet"):
            if not self.transcription_service.local_engine.ready:
                eng_name = "Parakeet TDT" if mode == "parakeet" else "Whisper"
                if self.transcription_service.local_engine.loading:
                    # El modelo sigue cargandose: la transcripcion se iniciara
                    # sola en cuanto termine (model_ready). No bloquear la UI.
                    self._pending_trans = (timestamps, auto_adapt)
                    self.lprog.configure(text=f"Cargando modelo {eng_name}... se iniciará solo", text_color=C["warn"])
                    self._apptxt(f"\nCargando modelo {eng_name} (la primera vez puede tardar)...\n")
                    self.q.put(("enable", None))
                    return
                if not getattr(self.transcription_service.local_engine, "error", None):
                    # El modelo estaba en reposo (idle unload): reactivarlo automaticamente
                    self._pending_trans = (timestamps, auto_adapt)
                    self.lprog.configure(text=f"Reactivando {eng_name}... se iniciará solo", text_color=C["warn"])
                    self._apptxt(f"\nReactivando modelo {eng_name} desde reposo...\n")
                    self.transcription_service.local_engine.load(callback=self._on_model_loaded)
                    self.q.put(("enable", None))
                    return
                err = self.transcription_service.local_engine.error or "causa desconocida"
                self._msg(
                    "error",
                    f"Modelo {eng_name} no disponible",
                    f"No se pudo cargar {eng_name}:\n{err}\n\nRevisa la instalación del modelo o "
                    "usa el modo Cloud () en Configuración.",
                )
                self.lprog.configure(text=f"Modelo {eng_name} no disponible", text_color=C["err"])
                self.q.put(("enable", None))
                return
            threading.Thread(
                target=self._trans_local_worker, args=(self.last_path, timestamps, auto_adapt), daemon=True
            ).start()
        else:
            threading.Thread(
                target=self._trans_cloud_worker, args=(self.last_path, timestamps, auto_adapt), daemon=True
            ).start()

    def _trans_local_worker(self, path, timestamps, auto_adapt):
        """Metodo interno: trans local worker."""
        try:

            def progress(current, total, msg):
                """Metodo interno: progress."""
                self.q.put(("progress", (current / total, msg)))

            # Streaming (mejora #3): el motor emite el texto parcial acumulado
            # por chunk; la UI lo muestra en vivo mientras transcribe.
            def partial(*args, **kwargs):
                """Metodo interno: partial."""
                if not args:
                    return
                # Soporta tanto partial(accumulated_text) como partial(idx, total, chunk_text)
                txt = args[0] if len(args) == 1 else args[-1]
                if txt:
                    self.q.put(("partial", str(txt)))

            result = self.transcription_service.transcribe(
                path, True, cancel_event=self.stop_ev, progress_callback=progress, partial_callback=partial
            )

            fallback_msg = getattr(self.transcription_service.local_engine, "model_fallback", None)
            if fallback_msg:
                self.q.put(("log", f"\nAviso: {fallback_msg}\n"))

            if result.get("cancelled"):
                self.q.put(("log", "\nCancelado.\n"))
                self.q.put(("status", "Cancelado"))
                self.q.put(("enable", None))
                return

            # Pre-validacion de silencio (mejora #2): el motor detecto que el
            # WAV es silencio digital y no gasto tiempo en transcribirlo.
            if result.get("silence"):
                self.q.put(("log", f"\n{result.get('silence_msg', 'Audio silencioso')}\n"))
                self.q.put(("status", "Audio silencioso"))
                self.q.put(("enable", None))
                return

            # Deteccion de alucinacion de whisper (audio debil/casi vacio): el
            # motor devolvio texto pero son frases repetidas que whisper
            # inventa sobre ruido (ej. el prompt academico filtrado). Se avisa
            # de forma visible y NO se guarda/exporta el texto basura, igual
            # que con el silencio digital.
            if result.get("hallucination"):
                self.q.put(("log", f"\n{result.get('hallucination_msg', 'Posible audio debil')}\n"))
                self.q.put(("status", "Audio debil: revisa el microfono"))
                self.q.put(("enable", None))
                return

            if "error" in result:
                raise Exception(result["error"])

            omit = result.get("chunks_omitidos", 0)
            if omit:
                self.q.put(
                    (
                        "log",
                        f"{omit} segmento(s) de audio no se pudieron "
                        "transcribir (whisper falló o se quedó colgado en "
                        "ellos); la transcripción es parcial.\n",
                    )
                )

            self._process_transcription_result(result, path, timestamps, auto_adapt)

        except Exception as e:
            log_exc("transcripcion local")
            self.q.put(("log", f"\nError: {e}\n"))
            self.q.put(("status", "Error de transcripcion"))
            self.q.put(("trans_err", str(e)))
            self.q.put(("enable", None))

    def _trans_cloud_worker(self, path, timestamps, auto_adapt):
        """Metodo interno: trans cloud worker."""
        try:

            def progress(current, total, msg):
                """Metodo interno: progress."""
                self.q.put(("progress", (current / total, msg)))

            result = self.cloud_engine.transcribe(
                path, timestamps, cancel_event=self.stop_ev, progress_callback=progress
            )

            if result.get("cancelled"):
                self.q.put(("log", "\nCancelado.\n"))
                self.q.put(("status", "Cancelado"))
                self.q.put(("enable", None))
                return

            if "error" in result:
                raise Exception(result["error"])

            omit = result.get("chunks_omitidos", 0)
            if omit:
                self.q.put(
                    (
                        "log",
                        f"{omit} segmento(s) de audio no se pudieron "
                        "transcribir (whisper falló o se quedó colgado en "
                        "ellos); la transcripción es parcial.\n",
                    )
                )

            self._process_transcription_result(result, path, timestamps, auto_adapt)

        except Exception as e:
            self.q.put(("log", f"\nError Cloud: {e}\n"))
            self.q.put(("status", "Error de conexion"))
            self.q.put(("trans_err", str(e)))
            self.q.put(("enable", None))

    def _process_transcription_result(self, result, path, timestamps, auto_adapt):
        """Metodo interno: process transcription result."""
        text = result.get("text", "")
        self.last_text = text
        self.last_segments = result.get("segments", [])
        self.last_model = result.get("model", "Whisper")

        base = os.path.splitext(os.path.basename(path))[0]
        if timestamps and self.last_segments:
            tp = os.path.join(OUTPUT_DIR, f"{base}_con_timestamps.txt")
            with open(tp, "w", encoding="utf-8") as f:
                f.write("Transcripcion con timestamps\n")
                f.write(f"Generada: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write(f"Modelo: {result.get('model', '?')} | {result.get('device', '?')}\n\n")
                for s in self.last_segments:
                    ts = str(timedelta(seconds=int(s["start"])))[2:]
                    te = str(timedelta(seconds=int(s["end"])))[2:]
                    f.write(f"[{ts} - {te}] {s['text'].strip()}\n")
                f.write("\nTEXTO COMPLETO:\n" + text)
        else:
            tp = os.path.join(OUTPUT_DIR, f"{base}_transcripcion.txt")
            with open(tp, "w", encoding="utf-8") as f:
                f.write(f"Generada: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write(f"Modelo: {result.get('model', '?')} | {result.get('device', '?')}\n\n" + text)

        # Garantiza que la barra muestre el 100% al terminar, aunque el ultimo
        # mensaje del motor fuese una estimacion intermedia (ej. 99%).
        self.q.put(("progress", (1.0, "100% · Transcripción completada")))
        self.q.put(("trans_done", text))
        _be = result.get("backend", "")
        _be_str = f" | {_be}" if _be else ""
        self.q.put(
            (
                "log",
                f"\nTranscripcion completada\n{result.get('model', '?')} | "
                f"{result.get('device', '?')}{_be_str}\nGuardado\n",
            )
        )
        self.q.put(("status", "Transcripcion lista"))
        self.q.put(("enable", None))

        self.compile_buffer.append({"text": text, "path": path, "ts": datetime.now().isoformat()})

        if auto_adapt or self.config.get("auto_adaptar", False):
            template = self.easy_template.get()
            self.after(500, lambda: self._adapt(template))

    def _prompt_ia_consent(self, callback):
        """Dialogo de consentimiento de privacidad: el analisis con IA ENVIA el
        texto de la transcripcion a servidores de Google/OpenAI. Se pide una vez
        y queda guardado en la config (revocable en Configuracion)."""
        top = ctk.CTkToplevel(self) if CTK else ctk.Toplevel(self)
        top.title("Privacidad y análisis con IA")
        try:
            top.attributes("-topmost", True)
        except Exception:
            pass
        f = self._frame(top, fg_color=C["card"])
        f.pack(fill="both", expand=True, padx=20, pady=20)
        self._lbl(f, "Aviso de privacidad", font=(self.FH, 16, "bold"), text_color=C["accent"]).pack(
            anchor="w", pady=(0, 8)
        )
        self._lbl(
            f,
            "Tus grabaciones y transcripciones se procesan en TU equipo. Sin embargo, el análisis con IA "
            "(Gemini u OpenAI) ENVÍA el texto de la transcripción a los servidores de Google u OpenAI "
            "(que lo retienen temporalmente: Gemini hasta 55 días; OpenAI no lo usa para entrenar) "
            "para generar resúmenes, guías y exámenes.",
            font=(self.FB, 11),
            text_color=C["muted"],
            wraplength=560,
            justify="left",
        ).pack(anchor="w", pady=(0, 8))
        self._lbl(
            f,
            "Puedes seguir usando AudioClass sin IA (transcripción local) y cambiar esta decisión "
            "en Configuración en cualquier momento.",
            font=(self.FB, 11),
            text_color=C["muted"],
            wraplength=560,
            justify="left",
        ).pack(anchor="w", pady=(0, 12))
        consent = ctk.BooleanVar(value=False)
        if CTK:
            ctk.CTkCheckBox(
                f,
                text="Acepto: permito enviar el texto de mis transcripciones a Gemini/OpenAI para análisis con IA",
                variable=consent,
                font=(self.FB, 12),
                fg_color=C["accent"],
            ).pack(anchor="w", pady=(0, 14))
        else:
            ctk.Checkbutton(
                f,
                text="Acepto: permito enviar el texto a Gemini/OpenAI para analisis con IA",
                variable=consent,
                bg=C["card"],
                fg=C["text"],
                selectcolor=C["accent"],
            ).pack(anchor="w", pady=(0, 14))

        def go():
            """Metodo interno: go."""
            if not consent.get():
                self._msg(
                    "warning",
                    "Consentimiento requerido",
                    "Marca la casilla para aceptar el envío a la IA, o cancela para seguir sin análisis con IA.",
                )
                return
            self.config["ia_consent"] = True
            save_config(self.config)
            top.destroy()
            callback()

        row = self._frame(f, fg_color="transparent")
        row.pack(fill="x")
        self._btn(row, "Cancelar (sin IA)", top.destroy, width=170, height=36, fg_color=C.get("warn", "#F59E0B")).pack(
            side="left", padx=(0, 10)
        )
        self._btn(row, "Aceptar y continuar", go, width=210, height=36, fg_color=C["accent"]).pack(side="right")
        top.transient(self)
        try:
            top.grab_set()
        except Exception:
            pass

    def _adapt(self, template_name):
        """Inicia la adaptacion con IA del texto transcrito."""
        if not self.last_text:
            self._msg("warning", "Sin transcripcion", "Primero transcribe un audio.")
            return

        # Consentimiento de privacidad: sin ia_consent no se envia nada a IA.
        if not self.config.get("ia_consent", False):
            self._prompt_ia_consent(lambda: self._run_adapt(template_name))
            return
        self._run_adapt(template_name)

    def _run_adapt(self, template_name):
        """Metodo interno: run adapt."""
        prov = self.config.get("adapt_provider", "gemini")
        if prov == "openai":
            key = self.config.get("openai_api_key", "")
            prov_lbl = "OpenAI"
            url = "platform.openai.com/api-keys"
        else:
            key = self.config.get("gemini_api_key", "")
            prov_lbl = "Gemini"
            url = "aistudio.google.com/app/apikey"
        if not key or len(key) < 10:
            self._msg("warning", "Sin API Key", f"Configura tu API Key de {prov_lbl} en Configuracion ({url})")
            return

        # Check plugin templates first, then built-in
        info = {}
        if PLUGIN_SYSTEM_AVAILABLE:
            try:
                pm = get_plugin_manager()
                pm.discover()
                plugin = pm.get_template(template_name)
                if plugin:
                    info = pm.to_compatible_dict(template_name) or plugin.to_dict()
            except Exception:
                pass
        if not info:
            info = GeminiAdaptationEngine.TEMPLATES.get(template_name, {})
        self.adapt_info.configure(text=f"{info.get('icon', '')} {info.get('desc', '')}")

        self._disable_adapt_buttons()
        self.bcancel.configure(state="normal")
        self.lstatus.configure(text=f"Adaptando: {template_name}...", text_color=C["gemini"])
        # Barra propia para la adaptacion (evita que salte de 100% a 33%).
        if CTK:
            self.pbar.set(0)
        else:
            self.pbar["value"] = 0
        self.lprog.configure(text=f"Adaptando: {template_name}...")
        self._apptxt(f"\nIniciando adaptacion: {template_name}...\n")

        threading.Thread(target=self._adapt_worker, args=(self.last_text, template_name), daemon=True).start()

    def _adapt_worker(self, text, template_name):
        """Metodo interno: adapt worker."""
        try:

            def progress(current, total, msg):
                """Metodo interno: progress."""
                self.q.put(("progress", (current / total, msg)))

            # Try plugin system first, fall back to built-in
            result = None
            if PLUGIN_SYSTEM_AVAILABLE:
                try:
                    pm = get_plugin_manager()
                    pm.discover()
                    plugin = pm.get_template(template_name)
                    if plugin:
                        result = pm.run_template(
                            template_name, text, self.transcription_service.adapt_engine, progress_callback=progress
                        )
                except Exception:
                    pass
            if result is None:
                result = self.transcription_service.adapt_engine.adapt(text, template_name, progress_callback=progress)

            if self.cancel:
                self.q.put(("log", "\nCancelado.\n"))
                self.q.put(("status", "Cancelado"))
                self.q.put(("enable", None))
                return

            if "error" in result:
                raise Exception(result["error"])

            adapted = result.get("text", "")
            icon = result.get("icon", "")

            base = os.path.splitext(os.path.basename(self.last_path))[0] if self.last_path else "adaptacion"
            safe_name = template_name.replace(" ", "_").replace("/", "_")
            ap = os.path.join(OUTPUT_DIR, f"{base}_{safe_name}.txt")
            with open(ap, "w", encoding="utf-8") as f:
                f.write(f"{icon} {template_name}\n")
                f.write(f"Generado: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write(
                    f"Motor: {result.get('provider', self.transcription_service.adapt_engine.PROVIDER)} {result.get('model', '?')}\n"
                )
                f.write("Contenido generado por IA — puede contener errores. Verifica los datos importantes.\n")
                f.write("=" * 60 + "\n\n")
                f.write(adapted)

            self.q.put(("adapt_done", (adapted, template_name, icon)))
            self.q.put(("log", f"\n{template_name} generado\nGuardado\n"))
            self.q.put(("status", f"{template_name} listo"))

        except Exception as e:
            self.q.put(("log", f"\nError adaptacion: {e}\n"))
            self.q.put(("status", "Error de adaptacion"))
        finally:
            self.q.put(("enable", None))

    def _disable_adapt_buttons(self):
        """Metodo interno: disable adapt buttons."""
        for b in self.adapt_buttons.values():
            b.configure(state="disabled")

    def _enable_adapt_buttons(self):
        """Metodo interno: enable adapt buttons."""
        for b in self.adapt_buttons.values():
            b.configure(state="normal")

    def _set_adapt_text(self, text, title, icon):
        """Metodo interno: set adapt text y actualiza el Study Hub."""
        self.adapt_txt.configure(state="normal")
        self.adapt_txt.delete("1.0", "end")
        self.adapt_txt.insert(
            "end",
            f"{icon} {title}\n{'=' * 55}\nTexto generado automáticamente — puede contener errores. Verifica los datos importantes.\n\n{text}\n",
        )
        self.adapt_txt.see("end")
        self.adapt_txt.configure(state="disabled")
        self.bsave_adapt.configure(state="normal")
        self._update_study_hub(text, title)

    def _clear_adapt(self):
        """Metodo interno: clear adapt."""
        self.adapt_txt.configure(state="normal")
        self.adapt_txt.delete("1.0", "end")
        self.adapt_txt.configure(state="disabled")
        self.bsave_adapt.configure(state="disabled")
        self._study_cards = []
        self._study_quiz = []
        self._study_glossary = []
        self._render_current_card()
        if hasattr(self, "quiz_container"):
            for child in list(self.quiz_container.winfo_children()):
                child.destroy()
        if hasattr(self, "glossary_container"):
            for child in list(self.glossary_container.winfo_children()):
                child.destroy()

    def _update_study_hub(self, text: str, title: str = ""):
        """Actualiza las pestañas de aprendizaje interactivas (Tarjetas, Quiz, Glosario)."""
        if not hasattr(self, "study_tabs"):
            return
        cards: list[tuple[str, str]] = []
        quiz_items: list[tuple[str, str]] = []
        glossary_items: list[tuple[str, str]] = []

        lines = [line.strip() for line in text.split("\n") if line.strip()]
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

        self._study_cards = cards
        self._study_quiz = quiz_items
        self._study_glossary = glossary_items
        self._card_idx = 0
        self._card_flipped = False
        self._render_current_card()
        self._render_quiz()
        self._render_glossary()

        # Seleccion automatica de pestaña segun plantilla
        try:
            t_low = title.lower()
            if "tarjeta" in t_low or "anki" in t_low:
                self.study_tabs.set("Tarjetas")
            elif "examen" in t_low or "quiz" in t_low or "pregunta" in t_low:
                self.study_tabs.set("Quiz")
            elif "glosario" in t_low or "termin" in t_low:
                self.study_tabs.set("Glosario")
            else:
                self.study_tabs.set("Apuntes")
        except Exception:
            pass

    def _render_current_card(self):
        """Muestra la tarjeta actual o mensaje vacio."""
        if not hasattr(self, "card_body_lbl"):
            return
        cards = getattr(self, "_study_cards", [])
        if not cards:
            self.card_title_lbl.configure(text="Tarjeta de Repaso", text_color=C["accent"])
            self.card_body_lbl.configure(
                text="Selecciona o genera una adaptación con la plantilla 'Tarjetas de Repaso' para visualizar tus tarjetas interactivas de estudio."
            )
            self.card_idx_lbl.configure(text="0 / 0")
            return

        self._card_idx = max(0, min(getattr(self, "_card_idx", 0), len(cards) - 1))
        front, back = cards[self._card_idx]
        self.card_idx_lbl.configure(text=f"{self._card_idx + 1} / {len(cards)}")

        if getattr(self, "_card_flipped", False):
            self.card_title_lbl.configure(text="Respuesta / Definición", text_color=C["ok"])
            self.card_body_lbl.configure(text=back)
            if hasattr(self, "bflip_card"):
                self.bflip_card.configure(text="↩ Ver Pregunta")
        else:
            self.card_title_lbl.configure(text="Pregunta / Concepto", text_color=C["accent"])
            self.card_body_lbl.configure(text=front)
            if hasattr(self, "bflip_card"):
                self.bflip_card.configure(text="Ver Respuesta")

    def _flip_card(self):
        self._card_flipped = not getattr(self, "_card_flipped", False)
        self._render_current_card()

    def _prev_card(self):
        cards = getattr(self, "_study_cards", [])
        if cards:
            self._card_idx = (getattr(self, "_card_idx", 0) - 1) % len(cards)
            self._card_flipped = False
            self._render_current_card()

    def _next_card(self):
        cards = getattr(self, "_study_cards", [])
        if cards:
            self._card_idx = (getattr(self, "_card_idx", 0) + 1) % len(cards)
            self._card_flipped = False
            self._render_current_card()

    def _render_quiz(self):
        """Muestra las preguntas del quiz interactivo."""
        if not hasattr(self, "quiz_container"):
            return
        for child in list(self.quiz_container.winfo_children()):
            child.destroy()
        quiz_items = getattr(self, "_study_quiz", [])
        if not quiz_items:
            self._lbl(
                self.quiz_container,
                "Genera una adaptación con 'Preguntas de Examen' para resolver el quiz interactivo de tu clase.",
                font=(self.FB, 11),
                text_color=C["muted"],
                wraplength=380,
            ).pack(pady=24, padx=12)
            return

        for i, (q, a) in enumerate(quiz_items[:10], 1):
            qf = self._frame(
                self.quiz_container, fg_color=C["card"], corner_radius=6, border_width=1, border_color=C["border"]
            )
            qf.pack(fill="x", padx=6, pady=4)
            self._lbl(
                qf,
                f"Pregunta {i}: {q}",
                font=(self.FB, 11, "bold"),
                text_color=C["text"],
                wraplength=360,
                justify="left",
            ).pack(anchor="w", padx=10, pady=(8, 4))
            albl = self._lbl(
                qf, f"Respuesta: {a}", font=(self.FB, 10), text_color=C["ok"], wraplength=360, justify="left"
            )
            albl.pack(anchor="w", padx=10, pady=(0, 6))

    def _render_glossary(self):
        """Muestra los terminos del glosario extraido."""
        if not hasattr(self, "glossary_container"):
            return
        for child in list(self.glossary_container.winfo_children()):
            child.destroy()
        glossary_items = getattr(self, "_study_glossary", [])
        if not glossary_items:
            self._lbl(
                self.glossary_container,
                "Genera un 'Glosario' para consultar los términos clave y conceptos fundamentales de la materia.",
                font=(self.FB, 11),
                text_color=C["muted"],
                wraplength=380,
            ).pack(pady=24, padx=12)
            return

        for term, defn in glossary_items[:15]:
            gf = self._frame(
                self.glossary_container, fg_color=C["card"], corner_radius=6, border_width=1, border_color=C["border"]
            )
            gf.pack(fill="x", padx=6, pady=4)
            self._lbl(gf, f"{term}", font=(self.FB, 11, "bold"), text_color=C["accent"]).pack(
                anchor="w", padx=10, pady=(6, 2)
            )
            self._lbl(gf, defn, font=(self.FB, 10), text_color=C["text"], wraplength=360, justify="left").pack(
                anchor="w", padx=10, pady=(0, 6)
            )

    def _save_adaptation(self):
        """Metodo interno: save adaptation."""
        fp = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Texto", "*.txt"), ("Markdown", "*.md")],
            initialdir=OUTPUT_DIR,
            initialfile=f"adaptacion_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
        )
        if not fp:
            return
        try:
            self.adapt_txt.configure(state="normal")
            content = self.adapt_txt.get("1.0", "end")
            self.adapt_txt.configure(state="disabled")
            with open(fp, "w", encoding="utf-8") as f:
                f.write(content)
            self._set_step(4)
            self._msg("info", "Guardado", f"Guardado en:\n{fp}")
        except Exception as e:
            self._msg("error", "Error", str(e))

    def _pdf_unicode_font(self, pdf):
        """Registra una fuente Unicode para los PDFs y devuelve
        (ttf_ok, full_unicode, hay_negrita).

        - DejaVu (assets/): cobertura Unicode completa (acentos, ->, ├, └, …)
          -> full_unicode=True: el texto se pasa tal cual.
        - Fuente del sistema (Windows): cubre acentos pero NO simbolos como
          -> o ├ └ -> full_unicode=False: el texto se sanitiza antes.
        - Sin fuente: fuente core "Arial" latin-1 (compatibilidad)."""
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

    def _pdf_fallback_text(self, t):
        """Prepara el texto para la fuente core latin-1 (sin fuente Unicode):
        sustituye los simbolos tipograficos por ASCII y descarta el resto."""
        for k, v in _PDF_FALLBACK_CHARS.items():
            t = t.replace(k, v)
        return t.encode("latin-1", "replace").decode("latin-1")

    def _fmt_ts(self, sec):
        """Segundos -> mm:ss para timestamps de exportacion."""
        sec = int(sec or 0)
        m, s = divmod(sec, 60)
        return f"{m:02d}:{s:02d}"

    def _export_lines(self, max_len=90):
        """Devuelve (has_ts, lines) para exportar: lineas numeradas con su
        timestamp. Si hay segmentos (transcripcion 'Con tiempos') cada linea
        lleva [mm:ss - mm:ss]; si no, el texto se parte en lineas numeradas
        (has_ts=False)."""
        segs = getattr(self, "last_segments", []) or []
        lines = []
        if segs:
            for s in segs:
                txt = str(s.get("text", "") or "").strip()
                if txt:
                    lines.append((s.get("start", 0), s.get("end", 0), txt))
            if lines:
                return True, lines
        # Sin timestamps: partir el texto en lineas numeradas
        t = (self.last_text or "").replace("\r", "").strip()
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

    def _pdf_badge(self, pdf, fam, tit_style, full_unicode):
        """Insignia verde '[OK] Revisado por IA' (bloque redondeado, texto
        blanco) centrada en la pagina. Con fuente latin-1 cae al texto plano."""
        try:
            label = "Revisado por IA" if full_unicode else "Revisado por IA"
            pdf.set_font(fam, tit_style, 10)
            bw = pdf.get_string_width(label) + 12
            bx = (210 - bw) / 2
            by = pdf.get_y()
            pdf.set_fill_color(59, 130, 246)  # azul acento (paleta activa)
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

    def _pdf(self):
        """Exporta la transcripcion como PDF."""
        if not self.last_text:
            self._msg("warning", "Sin transcripcion", "Primero transcribe un audio.")
            return
        try:
            from fpdf import FPDF
        except ImportError:
            self._msg("error", "Falta fpdf2", "pip install fpdf2")
            return

        subj_obj = getattr(self, "subject_var", None)
        subj_val = subj_obj.get().strip() if subj_obj else str(self.config.get("last_subject", "General")).strip()
        clean_subj = re.sub(r"[^\w\-]", "_", subj_val) if subj_val else ""
        init_file = (
            f"trans_{clean_subj}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
            if (clean_subj and clean_subj.lower() != "general")
            else f"trans_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        )

        fp = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf")],
            initialdir=OUTPUT_DIR,
            initialfile=init_file,
        )
        if not fp:
            return
        # Seguridad: validar contra path traversal
        try:
            from export_utils import validate_export_path

            fp = validate_export_path(fp, allowed_dir=OUTPUT_DIR)
        except ValueError as ve:
            self._msg("error", "Path no valido", str(ve))
            return
        try:
            pdf = FPDF()
            # Fuente Unicode (DejaVu de assets/ o fuente del sistema) para que
            # los acentos y simbolos no salgan como '?'.
            ttf_ok, full_unicode, has_bold = False, False, True
            try:
                ttf_ok, full_unicode, has_bold = self._pdf_unicode_font(pdf)
            except Exception:
                ttf_ok, full_unicode, has_bold = False, False, True
            fam = "Uni" if ttf_ok else "Arial"
            tit_style = "B" if has_bold else ""
            has_ts, lines = self._export_lines()
            model = getattr(self, "last_model", "Whisper")
            pdf.add_page()
            pdf.set_auto_page_break(auto=True, margin=15)
            pdf.set_font(fam, tit_style, 16)
            # Con fuente latin-1 (sin Unicode) el titulo con acento saldria '?'
            titulo = "Transcripción de Clase" if full_unicode else "Transcripcion de Clase"
            pdf.cell(0, 10, titulo, ln=True, align="C")
            pdf.ln(4)
            pdf.set_font(fam, "", 10)
            pdf.set_text_color(80, 80, 80)
            pdf.cell(0, 6, f"Fecha: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", ln=True)
            pdf.cell(0, 6, f"Modelo: {model}", ln=True)
            pdf.cell(0, 6, "Transcripción automática — puede contener errores. No constituye acta oficial.", ln=True)
            pdf.ln(4)
            # Insignia 'Revisado por IA'
            self._pdf_badge(pdf, fam, tit_style, full_unicode)
            pdf.set_draw_color(200, 200, 200)
            pdf.line(10, pdf.get_y(), 200, pdf.get_y())
            pdf.ln(6)
            # Cuerpo: numeracion de lineas + timestamps en gris, texto en oscuro
            for i, (st, en, txt) in enumerate(lines, 1):
                if not full_unicode:
                    txt = self._pdf_fallback_text(txt)
                prefix = f"[{i:>3}] "
                if st is not None and en is not None:
                    prefix += f"[{self._fmt_ts(st)} - {self._fmt_ts(en)}] "
                # multi_cell deja el cursor X en el margen derecho: se resetea
                # al margen izquierdo antes de cada linea para que el prefijo
                # de la siguiente iteracion no se desborde ("Not enough space").
                pdf.set_x(pdf.l_margin)
                pdf.set_font(fam, "", 10)
                pdf.set_text_color(110, 110, 110)
                pw = pdf.get_string_width(prefix)
                pdf.cell(pw, 7, prefix)
                pdf.set_font(fam, "", 11)
                pdf.set_text_color(30, 30, 30)
                pdf.multi_cell(0, 7, txt)
            pdf.output(fp)
            self._set_step(4)
            self._msg("info", "PDF Exportado", f"Guardado en:\n{fp}")
            self.q.put(("log", "PDF exportado\n"))
        except Exception as e:
            self._msg("error", "Error PDF", str(e))

    def _docx_p(self, text, bold=False, size=22, color=None, shading=None, center=False, mono=False):
        """Genera un parrafo WordprocessingML a partir de texto plano.
        El orden de los hijos de w:pPr debe seguir la secuencia del esquema
        OOXML (CT_PPr): w:shd va ANTES de w:spacing y w:jc; si no, Word puede
        marcar el archivo como corrupto o ignorar el sombreado."""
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

    def _docx_heading(self, text, size=24):
        """Encabezado de seccion del informe (negrita, azul marino academico)."""
        return self._docx_p(text, bold=True, size=size, color="0A1F44")

    def _parse_adapt_sections(self, text):
        """Parsea la adaptacion academica de Gemini (formato del prompt
        ACADEMIC_PROMPT) en secciones: resumen ejecutivo, tesis central,
        pilares argumentales, evidencia y datos duros, implicacion y registro
        de filtrado. Soporta dos formatos: encabezado en su propia linea con
        el cuerpo debajo, o encabezado INLINE ("**Resumen Ejecutivo:** texto").
        Si no encuentra encabezados conocidos, devuelve una sola seccion con
        el texto completo."""

        text = text.replace("\r", "")  # robustez ante CRLF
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
            # Quitar numeracion, viñetas y markdown del inicio; colapsar espacios
            norm = re.sub(r"^[\s\d.\-:()*#•]+", "", ln).strip(" *#\t")
            norm = re.sub(r"\s+", " ", norm).lower()
            for label, pat in HEADERS:
                # re.match ancla la frase al INICIO de la linea: una frase de
                # cuerpo como "La tesis central de la clase es..." no debe
                # crear una seccion falsa a mitad del informe.
                if re.match(pat, norm):
                    if not hits or hits[-1][2] != i:
                        hits.append((label, pat, i))
                    break
        if not hits:
            return [("Análisis Académico", text.strip())]
        sections = []
        for k, (label, pat, idx) in enumerate(hits):
            end = hits[k + 1][2] if k + 1 < len(hits) else len(lines)
            # Cuerpo inline: lo que queda en la MISMA linea despues del label
            # ("**Resumen Ejecutivo:** La clase explica...")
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

    def _export_docx(self):
        """Exporta la transcripcion a DOCX (Word) con timestamps, numeracion,
        insignia 'Revisado por IA' y, si existe una adaptacion de Gemini, un
        INFORME ACADEMICO completo (resumen ejecutivo, tesis, pilares,
        evidencia e implicacion). Genera el .docx directamente con XML (zip +
        WordprocessingML) para no depender de python-docx."""
        if not self.last_text:
            self._msg("warning", "Sin transcripcion", "Primero transcribe un audio.")
            return

        # Adaptacion disponible? (mismo patron que _export_docs)
        adapt_text = ""
        try:
            adapt_text = self.adapt_txt.get("1.0", "end").strip()
        except Exception:
            pass
        include_report = False
        if adapt_text:
            # Quitar el encabezado que _set_adapt_text anade (icono + titulo + ===)
            if "=" * 20 in adapt_text:
                adapt_text = adapt_text.split("=" * 20, 1)[-1].strip()
            if adapt_text.strip():
                include_report = self._ask(
                    "Exportar DOCX",
                    "Incluir el INFORME ACADEMICO de Gemini (resumen, tesis, pilares, evidencia)?\n\n"
                    "Si = informe completo + transcripcion\nNo = solo transcripcion",
                )

        subj_obj = getattr(self, "subject_var", None)
        subj_val = subj_obj.get().strip() if subj_obj else str(self.config.get("last_subject", "General")).strip()
        clean_subj = re.sub(r"[^\w\-]", "_", subj_val) if subj_val else ""
        init_file = (
            f"trans_{clean_subj}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.docx"
            if (clean_subj and clean_subj.lower() != "general")
            else f"trans_{datetime.now().strftime('%Y%m%d_%H%M%S')}.docx"
        )

        fp = filedialog.asksaveasfilename(
            defaultextension=".docx",
            filetypes=[("Word", "*.docx")],
            initialdir=OUTPUT_DIR,
            initialfile=init_file,
        )
        if not fp:
            return
        # Seguridad: validar contra path traversal
        try:
            from export_utils import validate_export_path

            fp = validate_export_path(fp, allowed_dir=OUTPUT_DIR)
        except ValueError as ve:
            self._msg("error", "Path no valido", str(ve))
            return
        try:
            import zipfile

            has_ts, lines = self._export_lines()
            model = getattr(self, "last_model", "Whisper")
            paras = []
            paras.append(self._docx_p("Transcripción de Clase", bold=True, size=28, center=True))
            paras.append(
                self._docx_p(
                    f"Fecha: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Modelo: {model}", color="808080", size=20
                )
            )
            # Insignia 'Revisado por IA' (verde, texto blanco, centrada)
            paras.append(
                self._docx_p("Revisado por IA", bold=True, color="FFFFFF", shading="10B981", size=22, center=True)
            )
            paras.append(
                self._docx_p(
                    "Transcripción automática — puede contener errores. No constituye acta oficial.",
                    color="808080",
                    size=17,
                )
            )
            paras.append(self._docx_p(""))

            # Informe academico de Gemini (si el usuario lo pidio)
            if include_report:
                sections = self._parse_adapt_sections(adapt_text)
                paras.append(self._docx_heading("Informe Académico (Gemini)", size=26))
                paras.append(self._docx_p(""))
                for label, body in sections:
                    if not body.strip():
                        continue
                    paras.append(self._docx_p(label, bold=True, size=22, color="B8860B"))
                    for bl in body.split("\n"):
                        bl = bl.strip()
                        if not bl:
                            continue
                        bullet = bl if bl.startswith(("•", "-", "*", "1.", "2.", "3.", "4.", "5.")) else "• " + bl
                        paras.append(self._docx_p(bullet, size=20))
                    paras.append(self._docx_p(""))
            paras.append(self._docx_heading("Transcripción Completa", size=26))
            paras.append(self._docx_p(""))

            # Cuerpo: numeracion + timestamps en monospace
            for i, (st, en, txt) in enumerate(lines, 1):
                prefix = f"[{i:>3}]"
                if st is not None and en is not None:
                    prefix += f" [{self._fmt_ts(st)} - {self._fmt_ts(en)}]"
                paras.append(self._docx_p(f"{prefix}  {txt}", mono=True, size=20))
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
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                "</Relationships>"
            )
            with zipfile.ZipFile(fp, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("[Content_Types].xml", ct_xml)
                z.writestr("_rels/.rels", rels_xml)
                z.writestr("word/document.xml", doc_xml)
            self._set_step(4)
            self._msg("info", "DOCX Exportado", f"Guardado en:\n{fp}")
            self.q.put(("log", "DOCX exportado\n"))
        except Exception as e:
            self._msg("error", "Error DOCX", str(e))

    def _export_markdown(self):
        """Exporta la clase actual a formato Markdown (.md) compatible con Obsidian/Notion."""
        if not self.last_text:
            self._msg("warning", "Sin transcripcion", "Primero transcribe un audio.")
            return

        adapt_text = ""
        try:
            adapt_text = self.adapt_txt.get("1.0", "end").strip()
        except Exception:
            pass

        subj_obj = getattr(self, "subject_var", None)
        subj_val = subj_obj.get().strip() if subj_obj else str(self.config.get("last_subject", "General")).strip()
        clean_subj = re.sub(r"[^\w\-]", "_", subj_val) if subj_val else ""
        init_file = (
            f"clase_{clean_subj}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
            if (clean_subj and clean_subj.lower() != "general")
            else f"clase_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
        )

        fp = filedialog.asksaveasfilename(
            defaultextension=".md",
            filetypes=[("Markdown", "*.md"), ("Texto", "*.txt")],
            initialdir=OUTPUT_DIR,
            initialfile=init_file,
        )
        if not fp:
            return

        try:
            from export_utils import export_markdown, validate_export_path

            fp = validate_export_path(fp, allowed_dir=OUTPUT_DIR)
            md_content = export_markdown(
                transcription_text=self.last_text,
                segments=getattr(self, "last_segments", None),
                adapt_text=adapt_text,
                metadata={
                    "model": getattr(self, "last_model", "Whisper"),
                    "app_ver": APP_VER,
                    "subject": subj_val,
                    "title": f"Clase de {subj_val}"
                    if (subj_val and subj_val.lower() != "general")
                    else "Apuntes de Clase",
                },
            )
            with open(fp, "w", encoding="utf-8") as f:
                f.write(md_content)

            self._set_step(4)
            self._show_toast("Markdown exportado exitosamente", kind="ok")
            self.q.put(("log", f"Markdown exportado a {os.path.basename(fp)}\n"))
        except Exception as e:
            self._msg("error", "Error Markdown", str(e))

    def _export_anki(self):
        """Exporta tarjetas de memorización para Anki (.txt / TSV importable)."""
        if not self.last_text:
            self._msg("warning", "Sin transcripcion", "Primero transcribe un audio.")
            return

        adapt_text = ""
        try:
            adapt_text = self.adapt_txt.get("1.0", "end").strip()
        except Exception:
            pass

        fp = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Tarjetas Anki (TSV)", "*.txt"), ("Todos los archivos", "*.*")],
            initialdir=OUTPUT_DIR,
            initialfile=f"anki_cards_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
        )
        if not fp:
            return

        try:
            from export_utils import export_anki_flashcards, validate_export_path

            fp = validate_export_path(fp, allowed_dir=OUTPUT_DIR)
            cards_content = export_anki_flashcards(
                adapt_text=adapt_text,
                transcription_text=self.last_text,
            )
            with open(fp, "w", encoding="utf-8") as f:
                f.write(cards_content)

            self._set_step(4)
            self._show_toast("Tarjetas Anki exportadas exitosamente", kind="ok")
            self.q.put(("log", f"Tarjetas Anki exportadas a {os.path.basename(fp)}\n"))
        except Exception as e:
            self._msg("error", "Error Anki", str(e))

    @staticmethod
    def _parse_timestamp_to_seconds(text: str) -> float | None:
        """Extrae segundos a partir de marcas de tiempo como [MM:SS] o [HH:MM:SS]."""
        m = re.search(r"\[?(\d{1,2}):(\d{2})(?::(\d{2}))?\]?", text)
        if not m:
            return None
        parts = [int(p) for p in m.groups() if p is not None]
        if len(parts) == 3:
            return float(parts[0] * 3600 + parts[1] * 60 + parts[2])
        elif len(parts) == 2:
            return float(parts[0] * 60 + parts[1])
        return None

    def _play_from_timestamp(self, seconds: float):
        """Reproduce el audio de la clase a partir del segundo indicado."""
        audio_file = getattr(self, "last_path", None) or getattr(self, "sel", None)
        if not audio_file or not os.path.exists(audio_file):
            self._show_toast("Audio original no disponible para reproducción", kind="warn")
            return

        if getattr(self, "_audio_playing_sec", None) == seconds:
            try:
                import sounddevice as sd

                sd.stop()
            except Exception:
                pass
            self._audio_playing_sec = None
            self._show_toast("Reproducción pausada", kind="info")
            return

        def _worker():
            try:
                import scipy.io.wavfile as wav
                import sounddevice as sd

                sr, data = wav.read(audio_file)
                start_sample = max(0, int(seconds * sr))
                if start_sample < len(data):
                    self._audio_playing_sec = seconds
                    sd.stop()
                    sd.play(data[start_sample:], sr)
                    mm = int(seconds // 60)
                    ss = int(seconds % 60)
                    self._show_toast(f"Reproduciendo desde {mm:02d}:{ss:02d}", kind="ok")
                else:
                    self._show_toast("Marca de tiempo fuera de rango", kind="warn")
            except Exception as exc:
                self._show_toast(f"Error reproduciendo audio: {exc}", kind="err")

        threading.Thread(target=_worker, daemon=True).start()

    def _on_transcript_double_click(self, event):
        """Manejador de evento de doble clic en transcripción para sincronización audio-texto."""
        try:
            line_idx = self.txt.index(f"@{event.x},{event.y} linestart")
            line_end = self.txt.index(f"@{event.x},{event.y} lineend")
            line_text = self.txt.get(line_idx, line_end)
            sec = self._parse_timestamp_to_seconds(line_text)
            if sec is not None:
                self._play_from_timestamp(sec)
        except Exception:
            pass

    def _cancel(self):
        """Cancela la operacion en curso."""
        self.cancel = True
        self.stop_ev.set()
        # Si el usuario cancela mientras el modelo local carga, la transcripcion
        # pendiente NO debe arrancar sola cuando termine de cargar: se cancela
        # el after agendado y se limpia la peticion pendiente.
        self._pending_trans = None
        if getattr(self, "_pending_after", None):
            try:
                self.after_cancel(self._pending_after)
            except Exception:
                pass
            self._pending_after = None
        self.lstatus.configure(text="Cancelando...", text_color=C["warn"])

    def _trans_ticker(self):
        """Muestra en vivo el tiempo transcurrido + ETA estimado (mejora #3)
        mientras se transcribe, para que el usuario sepa que el proceso avanza
        y cuánto falta (Whisper local tarda por chunk y sin esto parece
        congelado en 'Iniciando transcripcion')."""
        if not self._transcribing:
            return
        try:
            el = int(time.time() - self._trans_start)
            m, s = divmod(el, 60)
            msg = self._trans_msg or "Transcribiendo..."
            eta = ""
            frac = getattr(self, "_trans_frac", 0.0) or 0.0
            if frac > 0.02 and frac < 0.999:
                # ETA = tiempo transcurrido * fraccion restante / fraccion hecha
                rem = int(el * (1.0 - frac) / frac)
                em, es = divmod(rem, 60)
                eta = f"  ·  ETA ~{em:02d}:{es:02d}"
            self.lprog.configure(text=f"{msg}  ·  {m:02d}:{s:02d}{eta}")
            self.after(1000, self._trans_ticker)
        except Exception:
            pass

    def _init_event_dispatcher(self):
        """Inicializa la tabla de despacho de eventos UI para desacoplar el event loop."""
        self._event_handlers = {
            "status": self._handle_status,
            "log": self._handle_log,
            "enable": self._handle_enable,
            "enable_rec": self._handle_enable_rec,
            "model_ready": self._handle_model_ready,
            "model_downloading": self._handle_model_downloading,
            "rec_error": self._handle_rec_error,
            "model_err": self._handle_model_err,
            "trans_err": self._handle_trans_err,
            "adapt_test": self._handle_adapt_test,
            "gdoc_connect": self._handle_gdoc_connect,
            "gdoc_done": self._handle_gdoc_done,
            "trans_done": self._handle_trans_done,
            "adapt_done": self._handle_adapt_done,
            "mic_lvl": self._handle_mic_lvl,
            "mic_result": self._handle_mic_result,
            "mic_idle": self._handle_mic_idle,
            "progress": self._handle_progress,
            "partial": self._handle_partial,
            "mic_probe": self._handle_mic_probe,
            "mic_live": self._handle_mic_live,
            "mic_opt_log": self._handle_mic_opt_log,
            "mic_opt_lvl": self._handle_mic_opt_lvl,
            "mic_opt_state": self._handle_mic_opt_state,
            "mic_opt_done": self._handle_mic_opt_done,
            "update_available": self._handle_update_available,
            "update_progress": self._handle_update_progress,
            "update_error": self._handle_update_error,
            "update_installed": self._handle_update_installed,
            "addhist": self._handle_addhist,
            "mic_health": self._handle_mic_health,
        }

    def _handle_status(self, d):
        self.lstatus.configure(text=d)
        col = (
            C["ok"]
            if "Listo" in d
            else C["err"]
            if "Error" in d
            else C["cloud"]
            if "Cloud" in d
            else C["gemini"]
            if "Adapt" in d
            else C["warn"]
            if "Proces" in d
            else C["muted"]
        )
        self.lstatus.configure(text_color=col)

    def _handle_log(self, d):
        self._apptxt(d)

    def _handle_enable(self, d):
        self._transcribing = False
        self._trans_msg = ""
        self._trans_frac = 0.0
        self._last_partial_len = 0
        self._clear_live()
        self.btr.configure(state="normal")
        self.bts.configure(state="normal")
        self.bpdf.configure(state="normal")
        self.bdocx.configure(state="normal")
        if hasattr(self, "bmd"):
            self.bmd.configure(state="normal")
        if hasattr(self, "banki"):
            self.banki.configure(state="normal")
        self.bdocs.configure(state="normal" if _gdocs_importable() else "disabled")
        self.bcancel.configure(state="disabled")
        self._enable_adapt_buttons()

    def _handle_enable_rec(self, d):
        self.btr.configure(state="normal")
        self.bts.configure(state="normal")
        self._set_step(2)
        self._show_toast("Grabación lista")

    def _handle_model_ready(self, d):
        name = "Parakeet TDT" if "parakeet" in str(d).lower() else f"Whisper {d}"
        ready_txt = self.t("model_ready", model=name) if hasattr(self, "t") else f"{name} listo"
        self._cfg_lbl(self.lmodel, ready_txt, C["ok"])
        if getattr(self, "_pending_trans", None):
            ts, aa = self._pending_trans
            self._pending_trans = None
            self._pending_after = self.after(150, lambda ts=ts, aa=aa: self._starttrans(ts, aa))

    def _handle_model_downloading(self, d):
        down_txt = self.t("model_downloading", model=str(d)) if hasattr(self, "t") else f"Descargando: {d}"
        self._cfg_lbl(self.lmodel, down_txt, C["warn"])
        if hasattr(self, "lprog"):
            self.lprog.configure(text=down_txt, text_color=C["warn"])

    def _handle_rec_error(self, d):
        self.recording = False
        self.stop_ev.set()
        self._stop_done = False
        try:
            self.bstop.pack_forget()
            if hasattr(self, "lrec_timer") and self.brec.master == self.lrec_timer.master:
                self.brec.pack(side="left", padx=(16, 6), pady=10, before=self.lrec_timer)
            elif hasattr(self, "btr") and self.brec.master == self.btr.master:
                self.brec.pack(side="left", padx=(18, 12), pady=16, before=self.btr)
            else:
                self.brec.pack(side="left", padx=(16, 6), pady=10)
            self.lstatus.configure(text=f"Error en microfono: {str(d)[:30]}", text_color=C["err"])
            self.ltime.configure(text="")
            if hasattr(self, "lrec_timer"):
                self.lrec_timer.configure(text="00:00")
            self._show_toast(f"Error de captura: {str(d)[:40]}", kind="err")
        except Exception:
            pass

    def _handle_model_err(self, d):
        self._cfg_lbl(self.lmodel, f"Error: {d[:30]}", C["err"])
        self._pending_trans = None

    def _handle_trans_err(self, d):
        self._clear_live()
        _req = getattr(self, "_last_trans_req", (False, False))
        self._show_toast("Error de transcripción", kind="err", retry=lambda _req=_req: self._starttrans(*_req))

    def _handle_adapt_test(self, d):
        prov, (ok, msg) = d
        try:
            is_g = prov == "gemini"
            lbl_attr = "gemini_test_lbl" if is_g else "openai_test_lbl"
            btn_attr = "btn_test_gemini" if is_g else "btn_test_openai"
            if hasattr(self, lbl_attr) and getattr(self, lbl_attr).winfo_exists():
                getattr(self, lbl_attr).configure(
                    text=("[OK] " if ok else "[X] ") + msg, text_color=C["ok"] if ok else C["err"]
                )
            if hasattr(self, btn_attr) and getattr(self, btn_attr).winfo_exists():
                getattr(self, btn_attr).configure(state="normal", text="Probar Conexión")
        except Exception:
            pass

    def _handle_gdoc_connect(self, d):
        ok, msg = d
        try:
            if hasattr(self, "gdoc_lbl") and self.gdoc_lbl.winfo_exists():
                self.gdoc_lbl.configure(text=("[OK] " if ok else "[X] ") + msg, text_color=C["ok"] if ok else C["err"])
            if hasattr(self, "btn_gdoc_connect") and self.btn_gdoc_connect.winfo_exists():
                self.btn_gdoc_connect.configure(state="normal", text="Conectar con Google")
        except Exception:
            pass

    def _handle_gdoc_done(self, d):
        ok, url = d
        try:
            if hasattr(self, "bdocs") and self.bdocs.winfo_exists():
                if _gdocs_importable():
                    self.bdocs.configure(state="normal", text="Google Docs")
                else:
                    self.bdocs.configure(state="disabled", text="Google Docs (no disponible)")
        except Exception:
            pass
        if ok:
            self._set_step(4)
            self._show_toast("Exportado a Google Docs")
            self.q.put(("log", f"\nDocumento creado en Google Docs:\n{url}\n"))
            self.q.put(("status", "Exportado a Google Docs"))
            import webbrowser

            try:
                webbrowser.open(url)
                self._msg("info", "Google Docs", f"Documento creado. Se abrio en tu navegador:\n\n{url}")
            except Exception:
                self._msg("info", "Google Docs", f"Documento creado:\n\n{url}")
        else:
            self.q.put(("status", "Error al exportar a Google Docs"))
            self._msg("error", "Google Docs", url)

    def _handle_trans_done(self, d):
        self._settxt(d)
        self._set_step(3)
        self._clear_live()
        self._show_toast("Transcripción completada", kind="ok")
        if hasattr(self, "lbadge"):
            try:
                self.lbadge.pack(side="right", padx=(0, 14))
            except Exception:
                pass

    def _handle_adapt_done(self, d):
        text, title, icon = d
        self._set_adapt_text(text, title, icon)
        self._set_step(4)
        self._show_toast("Análisis listo")

    def _handle_mic_lvl(self, d):
        r = d
        try:
            if getattr(self, "mic_test_top", None) is not None and self.mic_test_top.winfo_exists():
                if CTK:
                    self.mic_lvl_bar.set(min(1.0, r * 10))
                    self.mic_lvl_bar.configure(
                        progress_color=C["ok"] if r > 0.02 else (C["warn"] if r > 0.005 else C["muted"])
                    )
                else:
                    self.mic_lvl_bar["value"] = min(100, r * 1000)
                db = 20 * np.log10(max(r, 1e-6))
                self.mic_lvl_lbl.configure(text=f"{db:+.0f} dB")
        except Exception:
            pass

    def _handle_mic_result(self, d):
        txt = d
        try:
            if getattr(self, "mic_test_top", None) is not None and self.mic_test_top.winfo_exists():
                ok = txt.startswith("[OK]")
                self.mic_state.configure(text="Prueba completada", text_color=C["ok"] if ok else C["warn"])
                self.mic_result.configure(text=txt, text_color=C["ok"] if ok else C["warn"])
        except Exception:
            pass

    def _handle_mic_idle(self, d):
        try:
            if hasattr(self, "btn_mic_test") and self.btn_mic_test.winfo_exists():
                self.btn_mic_test.configure(state="normal", text="Comenzar prueba (8 s)")
        except Exception:
            pass

    def _handle_progress(self, d):
        p, l = d
        self._trans_msg = l
        self._trans_frac = p
        if CTK:
            self.pbar.set(p)
        else:
            self.pbar["value"] = p * 100
        self.lprog.configure(text=l)

    def _handle_partial(self, d):
        if not d or not getattr(self, "_transcribing", False):
            return
        prev = getattr(self, "_last_partial_len", 0)
        if len(d) - prev >= 200:
            self._stream_live(d)
            self._last_partial_len = len(d)

    def _handle_mic_probe(self, d):
        self._mic_probe_done(d)

    def _handle_mic_live(self, d):
        r = d
        try:
            if getattr(self, "mic_warn_top", None) is not None and self.mic_warn_top.winfo_exists():
                col = C["ok"] if r > 0.02 else (C["warn"] if r > 0.005 else C["muted"])
                if CTK:
                    self.mic_warn_bar.set(min(1.0, r * 10))
                    self.mic_warn_bar.configure(progress_color=col)
                else:
                    self.mic_warn_bar["value"] = min(100, r * 1000)
                db = 20 * np.log10(max(r, 1e-6))
                self.mic_warn_lbl.configure(text=f"{db:+.0f} dB", text_color=col)
                self._update_mic_warn_best(r)
        except Exception:
            pass

    def _handle_mic_opt_log(self, d):
        try:
            if getattr(self, "mic_opt_top", None) is not None and self.mic_opt_top.winfo_exists():
                if hasattr(self, "mic_opt_txt"):
                    self.mic_opt_txt.configure(state="normal")
                    self.mic_opt_txt.insert("end", d)
                    self.mic_opt_txt.see("end")
                    self.mic_opt_txt.configure(state="disabled")
        except Exception:
            pass

    def _handle_mic_opt_lvl(self, d):
        r = d
        try:
            if getattr(self, "mic_opt_top", None) is not None and self.mic_opt_top.winfo_exists():
                if CTK:
                    self.mic_opt_lvl_bar.set(min(1.0, r * 10))
                    self.mic_opt_lvl_bar.configure(
                        progress_color=C["ok"] if r > 0.02 else (C["warn"] if r > 0.005 else C["muted"])
                    )
                else:
                    self.mic_opt_lvl_bar["value"] = min(100, r * 1000)
                db = 20 * np.log10(max(r, 1e-6))
                self.mic_opt_lvl_lbl.configure(text=f"{db:+.0f} dB")
        except Exception:
            pass

    def _handle_mic_opt_state(self, d):
        try:
            if getattr(self, "mic_opt_state_lbl", None) is not None and self.mic_opt_state_lbl.winfo_exists():
                self.mic_opt_state_lbl.configure(text=d, text_color=C["err"] if d else C["warn"])
        except Exception:
            pass

    def _handle_mic_opt_done(self, d):
        self._mic_opt_busy = False
        try:
            if getattr(self, "mic_opt_top", None) is not None and self.mic_opt_top.winfo_exists():
                for b in ("btn_mic_opt_diag", "btn_mic_opt_apply"):
                    w = getattr(self, b, None)
                    if w is not None:
                        try:
                            if w.winfo_exists():
                                w.configure(state="normal")
                        except Exception:
                            pass
                if hasattr(self, "mic_opt_state_lbl") and self.mic_opt_state_lbl.winfo_exists():
                    col = C["ok"] if d == "OK" else C["err"]
                    self.mic_opt_state_lbl.configure(text=f"Veredicto: {d}", text_color=col)
        except Exception:
            pass

    def _handle_update_available(self, d):
        latest, url, notes = d
        self._show_update_dialog(latest, url, notes)

    def _handle_update_progress(self, d):
        if hasattr(self, "_update_progress_lbl"):
            try:
                self._update_progress_lbl.configure(text=d)
            except Exception:
                pass

    def _handle_update_error(self, d):
        if hasattr(self, "_update_dialog") and self._update_dialog is not None:
            try:
                self._update_btn_download.configure(state="normal", text="Reintentar")
                self._update_btn_skip.configure(state="normal")
                self._update_progress_lbl.configure(text=f"Error: {d}", text_color=C["err"])
            except Exception:
                pass
        self._msg("error", "Error de actualización", d)

    def _handle_update_installed(self, d):
        if hasattr(self, "_update_dialog") and self._update_dialog is not None:
            try:
                self._update_progress_bar.pack_forget()
                self._update_progress_lbl.configure(text="¡Instalación completada! Reiniciando...", text_color=C["ok"])
                self._update_btn_download.configure(state="disabled", text="Reiniciando...")
            except Exception:
                pass
        self.after(2000, lambda: self._restart_app())

    def _handle_addhist(self, d):
        self._addhist(d)

    def _handle_mic_health(self, d):
        """Maneja el resultado del pre-flight acoustic check."""
        status_kind, db, text_msg, silent = d
        btn = getattr(self, "btn_mic_status", None)
        if btn is not None:
            try:
                col = C["ok"] if status_kind == "ok" else (C["warn"] if status_kind == "warn" else C["err"])
                if status_kind == "ok":
                    label = "Mic: Listo (OK)"
                elif status_kind == "warn":
                    label = "Mic: Débil"
                else:
                    label = "Mic: Sin señal"
                txt_col = _btn_text_color(col)
                if CTK:
                    btn.configure(text=label, fg_color=col, text_color=txt_col)
                else:
                    btn.configure(text=label, bg=col, fg=txt_col)
            except Exception:
                pass
        if not silent:
            kind = "ok" if status_kind == "ok" else ("warn" if status_kind == "warn" else "err")
            self._show_toast(text_msg, kind=kind)

    def _check_mic_health(self, silent=False):
        """Comprueba el microfono en segundo plano (0.7s) y actualiza el semaforo de estado acustico."""
        btn = getattr(self, "btn_mic_status", None)
        if btn is not None:
            try:
                if CTK:
                    btn.configure(
                        text="Probando...",
                        fg_color=C["button"],
                        text_color=_btn_text_color(C["button"]),
                    )
                else:
                    btn.configure(
                        text="Probando...",
                        bg=C["button"],
                        fg=_btn_text_color(C["button"]),
                    )
            except Exception:
                pass

        def _worker():
            try:
                dev_id = _mic_device_id_for(getattr(self, "config", None) or {})
                check_sr = SAMPLE_RATE
                needs_resample = False
                import mic_troubleshooter as mt

                if sd is not None:
                    try:
                        sd.check_input_settings(device=dev_id, samplerate=SAMPLE_RATE, channels=CHANNELS)
                    except Exception:
                        compat = mt.check_device_compatibility(dev_id, target_sr=SAMPLE_RATE)
                        if compat.get("needs_resampling") and compat.get("native_sr"):
                            check_sr = compat["native_sr"]
                            needs_resample = True

                win = int(0.1 * check_sr)
                buf = []

                def cb(indata, frames, ti, status):
                    flat = indata.flatten()
                    if needs_resample and len(flat) > 0:
                        flat = mt.resample_audio(flat, check_sr, SAMPLE_RATE)
                    gain = float((getattr(self, "config", None) or {}).get("mic_gain", 1.0) or 1.0)
                    if gain > 1.0 and len(flat) > 0:
                        flat = np.clip(flat * gain, -1.0, 1.0)
                    buf.append(flat)

                with sd.InputStream(
                    samplerate=check_sr,
                    channels=CHANNELS,
                    dtype=DTYPE,
                    blocksize=win,
                    callback=cb,
                    device=dev_id,
                ):
                    time.sleep(0.7)

                if buf:
                    data = np.concatenate(buf).flatten()
                    peak = float(np.max(np.abs(data))) if len(data) else 0.0
                    rms = float(np.sqrt(np.mean(data.astype(np.float64) ** 2))) if len(data) else 0.0
                    db = 20 * np.log10(max(rms, 1e-6))
                else:
                    peak, rms, db = 0.0, 0.0, -90.0

                if peak > 0.03 or db > -30:
                    status_kind = "ok"
                    msg = f"Micrófono en óptimo estado ({db:.0f} dBFS)"
                elif peak > 0.005 or db > -45:
                    status_kind = "warn"
                    msg = f"Señal débil ({db:.0f} dBFS). Acerca el micro o sube ganancia."
                else:
                    status_kind = "bad"
                    msg = "Sin señal de micrófono detectada (revisa conexión o silencio)"

                self.q.put(("mic_health", (status_kind, db, msg, silent)))
            except Exception as e:
                self.q.put(("mic_health", ("bad", -90.0, f"Error comprobando micrófono: {e}", silent)))

        threading.Thread(target=_worker, daemon=True).start()

    def _check_crash_recovery(self):
        """Detecta grabaciones previas interrumpidas o huerfanas y ofrece recuperarlas."""
        try:
            # 1. Buscar archivos .raw huerfanos en tempdir
            tdir = tempfile.gettempdir()
            salvaged = []
            for fn in os.listdir(tdir):
                if fn.startswith("ac_rec_") and fn.endswith(".raw"):
                    p = os.path.join(tdir, fn)
                    try:
                        sz = os.path.getsize(p)
                        if sz > 32000:  # Al menos 1s de audio 16kHz float32
                            with open(p, "rb") as rf:
                                raw_bytes = rf.read()
                            raw_arr = np.frombuffer(raw_bytes, dtype=np.float32)
                            if len(raw_arr) > 0 and np.max(np.abs(raw_arr)) > 0.001:
                                ts_rec = datetime.now().strftime("%Y%m%d_%H%M%S")
                                rec_wav = os.path.join(OUTPUT_DIR, f"clase_recuperada_{ts_rec}.wav")
                                self._savewav(rec_wav, raw_arr)
                                salvaged.append(rec_wav)
                        os.remove(p)
                    except Exception:
                        pass

            # 2. Buscar grabaciones no transcritas recientes en OUTPUT_DIR
            candidates = []
            if salvaged:
                candidates.extend(salvaged)
            else:
                for fn in os.listdir(OUTPUT_DIR):
                    if fn.startswith("clase_") and (
                        fn.endswith("_raw.wav") or fn.endswith("_mejorado.wav") or fn.endswith(".wav")
                    ):
                        full_p = os.path.join(OUTPUT_DIR, fn)
                        base_no_ext = os.path.splitext(full_p)[0]
                        txt_candidate = base_no_ext.replace("_raw", "").replace("_mejorado", "") + ".txt"
                        if not os.path.exists(txt_candidate):
                            try:
                                if os.path.getsize(full_p) > 10000:
                                    candidates.append(full_p)
                            except Exception:
                                pass

            if not candidates:
                return

            candidates.sort(key=lambda x: os.path.getmtime(x) if os.path.exists(x) else 0.0, reverse=True)
            best_candidate = candidates[0]
            try:
                mtime = os.path.getmtime(best_candidate)
            except OSError:
                mtime = time.time()
            if (time.time() - mtime) > 48 * 3600:
                return

            fname = os.path.basename(best_candidate)
            try:
                sz_bytes = os.path.getsize(best_candidate)
            except OSError:
                sz_bytes = 64000
            sz_mb = sz_bytes / (1024 * 1024)
            dur_min = sz_mb / (SAMPLE_RATE * 2 / (1024 * 1024)) / 60

            msg = (
                f"Se detectó una grabación previa no transcrita:\n\n"
                f"Archivo: {fname}\n"
                f"Tamaño: {sz_mb:.1f} MB (aprox. {dur_min:.1f} min)\n\n"
                f"¿Deseas recuperarla para transcribirla y generar tus apuntes ahora?"
            )
            if self._ask("Recuperación de Grabación", msg):
                self.last_path = best_candidate
                self.sel = best_candidate
                self._loadhist()
                if hasattr(self, "btr"):
                    self.btr.configure(state="normal")
                if hasattr(self, "bts"):
                    self.bts.configure(state="normal")
                if hasattr(self, "bplay"):
                    self.bplay.configure(state="normal")
                self._set_step(2)
                self.lstatus.configure(text=f"Recuperado: {fname}", text_color=C["ok"])
                self._show_toast(f"Grabación '{fname}' lista para transcribir", kind="ok")
        except Exception:
            log_exc("check_crash_recovery")

    def _poll(self):
        """Procesa mensajes de la cola de eventos UI mediante tabla de despacho."""
        if not hasattr(self, "_event_handlers"):
            self._init_event_dispatcher()

        try:
            while True:
                mt, d = self.q.get_nowait()
                handler = self._event_handlers.get(mt)
                if handler is not None:
                    try:
                        handler(d)
                    except Exception:
                        log_exc(f"event_handler_{mt}")
                else:
                    log_info(f"Evento no reconocido en UI poll: {mt}")
        except queue.Empty:
            pass

        now = time.time()
        if now - getattr(self, "_last_idle_check", 0.0) >= 30.0:
            self._last_idle_check = now
            if hasattr(self, "transcription_service") and self.transcription_service:
                try:
                    if not getattr(self, "recording", False):
                        if self.transcription_service.check_idle_unload():
                            self._cfg_lbl(self.lmodel, "En reposo (RAM libre)", C["muted"])
                except Exception:
                    pass

        self.after(100, self._poll)

    def _fill_gutter(self):
        """Reconstruye los numeros de linea del gutter de transcripcion."""
        try:
            self.txt_gutter.configure(state="normal")
            self.txt_gutter.delete("1.0", "end")
            n = int(self.txt.index("end-1c").split(".")[0]) if self.txt.get("1.0", "end-1c").strip() else 1
            self.txt_gutter.insert("end", "\n".join(str(i) for i in range(1, n + 1)))
            self.txt_gutter.configure(state="disabled")
        except Exception:
            pass

    def _txt_yscroll(self, *a):
        """Sincroniza el gutter con el scroll del area de transcripcion."""
        try:
            self._fill_gutter()
            if a:
                self.txt_gutter.yview_moveto(a[0])
        except Exception:
            pass

    def _apptxt(self, t):
        """Metodo interno: apptxt."""
        self.txt.configure(state="normal")
        start = self.txt.index("end-1c")
        self.txt.insert("end", t)
        if getattr(self, "_transcribing", False):
            # Resaltado dorado en vivo mientras la IA transcribe
            self.txt.tag_add("live", start, "end-1c")
        self.txt.see("end")
        self.txt.configure(state="disabled")
        self._txt_yscroll(self.txt.yview()[0])

    def _stream_live(self, t):
        """Muestra el texto parcial en vivo (mejora #3) mientras transcribe:
        reemplaza el contenido con lo transcrito hasta ahora, en dorado, para
        que el usuario vea el texto crecer sin esperar al 100%. Al terminar,
        _settxt() pinta la version final limpia."""
        try:
            self.txt.configure(state="normal")
            self.txt.delete("1.0", "end")
            hdr = "=" * 55 + "\n  TRANSCRIPCION EN VIVO (parcial):\n" + "=" * 55 + "\n\n"
            self.txt.insert("end", hdr)
            self.txt.tag_add("head", "1.0", "end-1c")
            self.txt.insert("end", t + "\n\nTerminando...")
            # Resaltado dorado de todo el bloque en vivo
            self.txt.tag_add("live", "1.0", "end-1c")
            self.txt.see("end")
            self.txt.configure(state="disabled")
            self._txt_yscroll(self.txt.yview()[0])
        except Exception:
            pass

    def _settxt(self, t):
        """Metodo interno: settxt con formato enriquecido de parrafos y chips de tiempo."""
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")

        # Tags de estilo enriquecido
        self.txt.tag_configure("head", foreground=C["accent"], font=(self.FM, 11, "bold"))
        self.txt.tag_configure("ts", foreground=C["ok"], font=(self.FM, 10, "bold"))
        self.txt.tag_configure("concept", foreground=C["accent"], font=(self.FM, 11, "bold"))
        self.txt.tag_configure("dialogue", foreground=C["text"], font=(self.FM, 11))

        hdr = "=" * 55 + "\n  TRANSCRIPCIÓN:\n" + "=" * 55 + "\n\n"
        self.txt.insert("end", hdr, "head")

        import re

        lines = t.split("\n")
        ts_pattern = re.compile(r"(\[(\d{1,2}:)?\d{1,2}:\d{2}(?:\s*-\s*(\d{1,2}:)?\d{1,2}:\d{2})?\])")

        for line in lines:
            line_str = line.strip()
            if not line_str:
                self.txt.insert("end", "\n")
                continue

            match = ts_pattern.search(line_str)
            if match:
                ts_chip = match.group(1)
                rest = line_str.replace(ts_chip, "", 1).strip()
                self.txt.insert("end", f"⏱ {ts_chip} ", "ts")
                self.txt.insert("end", f"{rest}\n\n", "dialogue")
            else:
                self.txt.insert("end", f"{line_str}\n\n", "dialogue")

        self.txt.insert("end", "=" * 55 + "\n", "head")
        self.txt.see("1.0")
        self.txt.configure(state="disabled")
        self._txt_yscroll(self.txt.yview()[0])

    def _show_transcript_context_menu(self, event):
        """Muestra menú contextual con micro-acciones para el párrafo seleccionado."""
        try:
            line_idx = self.txt.index(f"@{event.x},{event.y} linestart")
            line_end = self.txt.index(f"@{event.x},{event.y} lineend")
            paragraph_text = self.txt.get(line_idx, line_end).strip()
            if not paragraph_text:
                return

            menu = tk.Menu(
                self,
                tearoff=0,
                bg=C["card"],
                fg=C["text"],
                activebackground=C["accent"],
                activeforeground=_btn_text_color(C["accent"]),
            )

            # Buscar si tiene timestamp
            sec = self._parse_timestamp_to_seconds(paragraph_text)
            if sec is not None:
                mm = int(sec // 60)
                ss = int(sec % 60)
                menu.add_command(
                    label=f"Reproducir desde {mm:02d}:{ss:02d}",
                    command=lambda s=sec: self._play_from_timestamp(s),
                )
                menu.add_separator()

            menu.add_command(
                label="Copiar este párrafo",
                command=lambda p=paragraph_text: self._copy_paragraph(p),
            )

            # Opción para convertir párrafo en tarjeta de estudio
            menu.add_command(
                label="Crear tarjeta de estudio",
                command=lambda p=paragraph_text: self._create_card_from_text(p),
            )

            menu.post(event.x_root, event.y_root)
        except Exception:
            pass

    def _copy_paragraph(self, text: str):
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self._show_toast("Párrafo copiado", kind="ok")
        except Exception:
            pass

    def _create_card_from_text(self, text: str):
        try:
            clean = text.replace("⏱", "").strip()
            if ":" in clean:
                f, b = clean.split(":", 1)
            else:
                f, b = "Concepto de la Clase", clean
            cards = getattr(self, "_study_cards", [])
            cards.append((f.strip(), b.strip()))
            self._study_cards = cards
            self._card_idx = len(cards) - 1
            self._card_flipped = False
            self._render_current_card()
            if hasattr(self, "study_tabs"):
                self.study_tabs.set("Tarjetas")
            self._show_toast("Tarjeta de estudio creada", kind="ok")
        except Exception:
            pass

    def _clear_live(self):
        """Quita el resaltado dorado en vivo al terminar/cancelar la transcripcion."""
        try:
            self.txt.configure(state="normal")
            self.txt.tag_remove("live", "1.0", "end")
            self.txt.configure(state="disabled")
        except Exception:
            pass

    def _copy_trans(self):
        """Metodo interno: copy trans."""
        try:
            self.clipboard_clear()
            self.clipboard_append(self.last_text or "")
            self._show_toast("Transcripción copiada", kind="ok")
        except Exception:
            pass

    def _cleartxt(self):
        """Metodo interno: cleartxt."""
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.configure(state="disabled")
        self._fill_gutter()

    def _bind_shortcuts(self):
        """Atajos de teclado: Espacio play/pausa, Ctrl+R grabar, Ctrl+S guardar,
        Ctrl+E exportar, F1 / '?' ayuda. Se ignoran si el foco esta en un campo
        de texto o entrada (para no interferir al escribir)."""
        try:
            self.bind("<space>", self._kb_play)
            self.bind("<Control-r>", self._kb_record)
            self.bind("<Control-s>", self._kb_save)
            self.bind("<Control-e>", self._kb_export)
            self.bind("<F1>", lambda e: self._open_guide(1))
            self.bind("?", lambda e: None if self._kb_focus_text() else self._open_guide(1))
        except Exception:
            pass

    def _kb_focus_text(self):
        """Metodo interno: kb focus text."""
        try:
            w = self.focus_get()
            return w is not None and w.winfo_class() in ("Text", "Entry", "ScrolledText", "TEntry", "TCombobox")
        except Exception:
            return False

    def _kb_play(self, e):
        """Metodo interno: kb play."""
        if self._kb_focus_text():
            return None
        if getattr(self, "sel", None):
            self._play()
        return "break"

    def _kb_record(self, e):
        """Metodo interno: kb record."""
        if self._kb_focus_text():
            return None
        self._togglerec()
        return "break"

    def _kb_save(self, e):
        """Metodo interno: kb save."""
        self._show_toast("Proyecto guardado en " + OUTPUT_DIR, kind="ok")
        return "break"

    def _kb_export(self, e):
        """Metodo interno: kb export."""
        if self.last_text:
            self._pdf()
        else:
            self._show_toast("Primero transcribe una clase", kind="warn")
        return "break"

    def _check_for_updates_async(self):
        """Verifica si hay una versión más reciente en GitHub (hilo separado).
        Si hay actualización disponible, muestra un toast informativo."""

        def _worker():
            try:
                from update_checker import check_for_updates

                result = check_for_updates(APP_VER)
                if result.get("update_available"):
                    self.q.put(
                        (
                            "update_available",
                            (result["latest_version"], result["release_url"], result.get("release_notes", "")),
                        )
                    )
            except Exception:
                pass  # Silencioso: no molestar al usuario si falla

        threading.Thread(target=_worker, daemon=True).start()

    # _show_update_dialog, _format_release_notes, _insert_formatted_notes
    # movidos a update_dialog_ui.py (UpdateDialogMixin)

    def _restart_app(self):
        """Reinicia la aplicación después de una actualización."""
        try:
            from update_checker import restart_app

            # Cerrar ventanas abiertas
            for w in self.winfo_children():
                try:
                    if w.winfo_exists():
                        w.destroy()
                except Exception:
                    pass
            self.after(500, restart_app)
        except Exception:
            # Fallback: simplemente cerrar
            self.destroy()
            sys.exit(0)

    def _close(self):
        # Cancelar SIEMPRE el evento: cubre tanto la grabacion (recloop) como
        # una transcripcion en curso (el motor consulta stop_ev por chunk).
        # Sin esto, cerrar durante la transcripcion dejaba el pool procesando
        # chunks hasta que el proceso salia (hilos daemon: no cuelga, pero
        # quemaba CPU/RAM innecesariamente).
        """Metodo interno: close."""
        self.recording = False
        self.cancel = True
        try:
            self.stop_ev.set()
        except Exception:
            pass
        # Cierre limpio: unir el flusher si quedo vivo y cerrar el archivo
        # ANTES de intentar borrar el temporal (en Windows no se puede borrar
        # un archivo abierto). El flusher cierra el fp en su finally; si el
        # join expira, se cierra aqui para no filtrar el handle.
        flusher = getattr(self, "_flusher_thread", None)
        if flusher is not None and flusher.is_alive():
            flusher.join(timeout=2.0)
        try:
            fp = getattr(self, "_rec_fp", None)
            if fp is not None and not fp.closed:
                fp.close()
        except Exception:
            pass
        # Si _procsave esta leyendo el temporal, el lo borra en su finally;
        # borrarlo aqui le daria un audio vacio (race de cierre rapido).
        if not getattr(self, "_proc_active", False):
            try:
                if os.path.exists(getattr(self, "_rec_raw_path", "")):
                    os.remove(self._rec_raw_path)
                    self._rec_raw_path = ""
            except Exception:
                pass
        # Liberar modelos (RAM/VRAM) antes de cerrar, no solo al cambiar de motor.
        service = getattr(self, "transcription_service", None)
        if service is not None:
            try:
                service.unload_engines(force=True)
            except Exception:
                pass
        self.destroy()


# ═══════════════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════════


def _run_e2e_ui(scenario, out_path):
    """Modo headless de autotest de UI (E2E del exe SIN entrada sintetica):
    ejecuta los flujos reales de la interfaz DENTRO del propio proceso
    (widgets + callbacks), con la config aislada en un archivo temporal, y
    reporta el resultado por archivo + exit code. Es el complemento de
    --selftest-transcribe para la UI: funciona en cualquier entorno (CI,
    sandbox, segunda maquina) porque no depende de clics sinteticos.
        AudioClass.exe --e2e-ui <wizard|config|widgets|mic> [salida.txt]
    Escenarios:
      wizard   asistente de primer arranque: widgets, gate de privacidad
               (bloqueado sin aceptar el aviso), opt-in de IA y completado
      config   dialogo de Configuracion: selector de proveedor Gemini/OpenAI,
               seccion de privacidad y cambio de motor de adaptacion
      widgets  inventario y estados iniciales de la UI principal + piezas
               vivas (toasts, siguiente paso, cambio de tema)
      mic      selectores de microfono (Configuracion + Optimizador) y
               medicion de nivel con audio sintetico (sin microfono real)
    """
    results = []  # (nombre, ok, detalle)

    def check(name, cond, detail=""):
        """Metodo interno: check."""
        results.append((name, bool(cond), detail))

    def pump(app, n=6):
        """Metodo interno: pump."""
        for _ in range(n):
            try:
                app.update()
            except Exception:
                pass

    # Config aislada: el E2E jamas toca la config real del usuario.
    global CONFIG_PATH
    tmp_cfg = os.path.join(os.getcwd(), "_e2eui_config.json")
    CONFIG_PATH = tmp_cfg

    def write_cfg(first_run, **kw):
        """Metodo interno: write cfg."""
        cfg = DEFAULT_CONFIG.copy()
        cfg["first_run"] = first_run
        cfg["ia_consent"] = False
        cfg["theme"] = "dark"
        cfg.update(kw)
        with open(tmp_cfg, "w", encoding="utf-8") as f:
            json.dump(cfg, f)

    # Sin dialogos modales (colgarian) ni pantalla de error: registrar y seguir.
    msgs = []
    App._msg = lambda self, kind, title, msg: msgs.append((kind, title, msg))
    App._fatal = lambda self, e: (_ for _ in ()).throw(e)

    def _walk(top):
        """Metodo interno: walk."""
        out = []

        def go(w):
            """Metodo interno: go."""
            for ch in w.winfo_children():
                out.append(ch)
                go(ch)

        go(top)
        return out

    def _of_type(top, names):
        """Metodo interno: of type."""
        return [w for w in _walk(top) if type(w).__name__ in names]

    def _texts(top, names):
        """Metodo interno: texts."""
        out = []
        for w in _of_type(top, names):
            try:
                out.append(str(w.cget("text")))
            except Exception:
                out.append("")
        return out

    try:
        if scenario == "wizard":
            write_cfg(first_run=True)
            app = App()
            pump(app)
            check("wizard: casilla de privacidad", hasattr(app, "wiz_priv_ack"))
            check("wizard: casilla de consentimiento IA", hasattr(app, "wiz_ia_consent"))
            check("wizard: campo API key", hasattr(app, "wiz_gemini"))
            check(
                "wizard: selector de transcripcion (local)", hasattr(app, "wiz_mode") and app.wiz_mode.get() == "local"
            )
            check(
                "wizard: selector de perfil",
                hasattr(app, "wiz_profile") and app.wiz_profile.get() == "Clase Universitaria",
            )
            check("wizard: selector de nivel (nuevo)", hasattr(app, "wiz_level") and app.wiz_level.get() == "nuevo")
            check("wizard: selector de microfono", hasattr(app, "wiz_mic_menu"))

            # Gate: sin aceptar el aviso de privacidad NO se puede continuar
            msgs.clear()
            app._finish_wizard()
            check(
                "wizard gate: bloqueado sin aceptar aviso",
                app.config.get("first_run") is not False and any(m[0] == "warning" for m in msgs),
                str(msgs),
            )

            # Aceptar aviso + opt-in de IA -> completar asistente. Si hay
            # microfonos reales, elige el primero para verificar la persistencia.
            app.wiz_priv_ack.set(True)
            app.wiz_ia_consent.set(True)
            wiz_first_mic = None
            try:
                wv = list(app.wiz_mic_menu.cget("values") or [])
                wiz_first_mic = next((v for v in wv if v != "Predeterminado del sistema"), None)
                if wiz_first_mic:
                    app.wiz_mic.set(wiz_first_mic)
            except Exception:
                pass
            app._finish_wizard()
            pump(app)
            check("wizard: first_run=False al completar", app.config.get("first_run") is False)
            check("wizard: ia_consent=True (opt-in marcado)", app.config.get("ia_consent") is True)
            check("wizard: rec_consent_ack=True", app.config.get("rec_consent_ack") is True)
            check("wizard: perfil guardado", app.config.get("audio_profile") == "Clase Universitaria")
            check("wizard: modo transcripcion guardado", app.config.get("transcription_mode") == "local")
            # En pantallas compactas (sh<950) el banner lnext se omite a
            # proposito; las pilulas de pasos (steps_frame) siempre existen.
            banner_ok = hasattr(app, "lnext") if not getattr(app, "_compact", False) else hasattr(app, "steps_frame")
            check(
                "wizard: UI principal construida",
                hasattr(app, "brec") and hasattr(app, "btransh") and hasattr(app, "bdocs") and banner_ok,
            )
            with open(tmp_cfg, encoding="utf-8") as f:
                on_disk = json.load(f)
            check("wizard: config persistida (first_run=False)", on_disk.get("first_run") is False)
            check("wizard: config persistida (ia_consent=True)", on_disk.get("ia_consent") is True)
            check(
                "wizard: microfono persistido en disco",
                on_disk.get("mic_device") == (wiz_first_mic or ""),
                f"mic_device={on_disk.get('mic_device')!r}",
            )
            app.destroy()
            pump(app, 2)

            # Opt-in por defecto: sin marcar IA -> ia_consent=False
            write_cfg(first_run=True)
            app2 = App()
            pump(app2)
            app2.wiz_priv_ack.set(True)
            app2.wiz_ia_consent.set(False)
            app2._finish_wizard()
            pump(app2)
            check("wizard opt-in: ia_consent=False por defecto", app2.config.get("ia_consent") is False)
            check("wizard opt-in: rec_consent_ack=True aun sin IA", app2.config.get("rec_consent_ack") is True)
            app2.destroy()

        elif scenario == "config":
            write_cfg(first_run=False, adapt_provider="gemini")
            app = App()
            pump(app)
            check("config: UI principal cargada", hasattr(app, "brec") and hasattr(app, "ladapt"))
            app._open_config()
            pump(app, 8)
            top = None
            for w in _walk(app):
                if type(w).__name__ in ("CTkToplevel", "Toplevel"):
                    try:
                        if w.title() == "Configuracion de AudioClass":
                            top = w
                    except Exception:
                        pass
            check("config: dialogo abierto (titulo correcto)", top is not None)
            if top is not None:
                RAD = ("CTkRadioButton", "TRadiobutton", "Radiobutton")
                CHK = ("CTkCheckBox", "TCheckbutton", "Checkbutton")
                BTN = ("CTkButton", "TButton", "Button")
                ENT = ("CTkEntry", "TEntry", "Entry")
                rad = _texts(top, RAD)
                chk = _texts(top, CHK)
                btn = _texts(top, BTN)
                nent = len(_of_type(top, ENT))
                check("config: proveedor Gemini", any("Gemini" in t for t in rad), str(rad))
                check("config: proveedor OpenAI", any("OpenAI" in t for t in rad), str(rad))
                check(
                    "config: modelos Gemini (Flash/Pro)",
                    any("Flash" in t for t in rad) and any(t.strip() == "Pro" for t in rad),
                    str(rad),
                )
                check(
                    "config: modelos OpenAI (mini/GPT-4o)",
                    any("mini" in t for t in rad) and any("GPT-4o" in t for t in rad),
                    str(rad),
                )
                check(
                    "config: casilla de consentimiento IA",
                    any("Permito el análisis" in t or "Permito el analisis" in t for t in chk),
                    str(chk),
                )
                check("config: boton Guardar Cambios", any("Guardar Cambios" in t for t in btn), str(btn))
                check(
                    "config: botones Probar Conexion",
                    sum("Probar Conexión" in t or "Probar Conexion" in t for t in btn) >= 2,
                    str(btn),
                )
                check("config: campos de entrada >= 5", nent >= 5, f"entries={nent}")
                check("config: selector de microfono presente", hasattr(app, "mic_menu"))
                check(
                    "config: seccion de microfono en el dialogo",
                    any("Micrófono de grabación" in t for t in _texts(top, ("CTkLabel", "TLabel", "Label"))),
                    "",
                )
                check(
                    "config: botones de test accesibles",
                    hasattr(app, "btn_test_gemini") and hasattr(app, "btn_test_openai"),
                )
                from audioclass_core import GeminiAdaptationEngine, OpenAIAdaptationEngine

                check(
                    "config: motor Gemini con adapt_provider=gemini",
                    isinstance(app.transcription_service.adapt_engine, GeminiAdaptationEngine),
                )
                app.config["adapt_provider"] = "openai"
                check(
                    "config: motor OpenAI al cambiar proveedor",
                    isinstance(app.transcription_service._build_adapt_engine(), OpenAIAdaptationEngine),
                )
                app.config["adapt_provider"] = "gemini"
                check(
                    "config: motor Gemini al volver",
                    isinstance(app.transcription_service._build_adapt_engine(), GeminiAdaptationEngine),
                )
                top.destroy()

            # Optimizador de microfono: la ventana tiene su propio selector
            app._open_mic_opt()
            pump(app, 6)
            check(
                "config: optimizador con selector de microfono",
                hasattr(app, "mic_opt_menu") and hasattr(app, "mic_opt_mic_var"),
            )
            try:
                if getattr(app, "mic_opt_top", None) is not None:
                    app.mic_opt_top.destroy()
            except Exception:
                pass
            pump(app, 2)
            app.destroy()

        elif scenario == "mic":
            # Valida el selector de microfono (Configuracion + Optimizador) y
            # la medicion de nivel del pre-check con AUDIO SINTETICO: no abre
            # el microfono real, asi que funciona en CI, sandbox y segunda
            # maquina. Verifica la resolucion por nombre (_mic_device_id_for)
            # y la decision del pre-check (nivel bajo -> advertencia; nivel
            # OK -> grabar) sin construir dialogos ni grabar de verdad.
            write_cfg(first_run=False)
            app = App()
            pump(app)
            check("mic: UI principal cargada", hasattr(app, "brec"))

            # 1) Selector en el dialogo de Configuracion
            app._open_config()
            pump(app, 8)
            top = None
            for w in _walk(app):
                if type(w).__name__ in ("CTkToplevel", "Toplevel"):
                    try:
                        if w.title() == "Configuracion de AudioClass":
                            top = w
                    except Exception:
                        pass
            check("mic: dialogo de config abierto", top is not None)
            check("mic: selector en Configuracion", hasattr(app, "mic_menu"))
            mic_vals = []
            try:
                mic_vals = list(app.mic_menu.cget("values") or [])
            except Exception:
                pass
            check("mic: opcion predeterminado del sistema", "Predeterminado del sistema" in mic_vals, str(mic_vals))
            check("mic: selector con valores", len(mic_vals) >= 1, str(mic_vals))
            first_mic = next((v for v in mic_vals if v != "Predeterminado del sistema"), None)
            try:
                if top is not None:
                    top.destroy()
            except Exception:
                pass
            pump(app, 2)

            # 2) Ventana del optimizador con su propio selector
            app._open_mic_opt()
            pump(app, 6)
            check("mic: selector en el optimizador", hasattr(app, "mic_opt_menu") and hasattr(app, "mic_opt_mic_var"))
            try:
                if getattr(app, "mic_opt_top", None) is not None:
                    app.mic_opt_top.destroy()
            except Exception:
                pass
            pump(app, 2)

            # 3) Resolucion del microfono configurado (por nombre -> id)
            check("mic: sin config -> None (predeterminado)", _mic_device_id_for({}) is None)
            check("mic: nombre inexistente -> None", _mic_device_id_for({"mic_device": "zz-no-existe-xyz"}) is None)
            if first_mic:
                resolved = _mic_device_id_for({"mic_device": first_mic})
                check("mic: nombre real resuelve a id", isinstance(resolved, int) and resolved >= 0, f"id={resolved}")
            else:
                check("mic: entorno sin dispositivos (tolerado)", True)

            # 4) Medicion de nivel del pre-check con audio sintetico
            saved_stream, saved_sleep = sd.InputStream, time.sleep

            class _E2EFakeStream:
                """Entrega una vez el audio sintetico por bloque (sin microfono)."""

                def __init__(self, samples, blocksize=1600, **kw):
                    """Metodo interno: init  ."""
                    self.samples = samples
                    self.bs = blocksize
                    self.cb = kw.get("callback")

                def __enter__(self):
                    """Metodo interno: enter  ."""
                    for i in range(0, len(self.samples), self.bs):
                        blk = self.samples[i : i + self.bs]
                        self.cb(blk.reshape(len(blk), 1), len(blk), None, None)
                    return self

                def __exit__(self, *a):
                    """Metodo interno: exit  ."""
                    return False

            def run_probe(level):
                # Alimenta ~MIC_PROBE_SECONDS de audio (como el microfono real):
                # con una sola ventana _frame_rms devuelve vacio (n <= window).
                """Metodo interno: run probe."""
                sd.InputStream = lambda **kw: _E2EFakeStream(
                    np.full(int(MIC_PROBE_SECONDS * SAMPLE_RATE), level, np.float32), **kw
                )
                time.sleep = lambda *a: None
                try:
                    App._mic_probe_worker(app)
                finally:
                    sd.InputStream, time.sleep = saved_stream, saved_sleep
                out = []
                while True:
                    try:
                        m = app.q.get_nowait()
                    except Exception:
                        break
                    if m[0] == "mic_probe":
                        out.append(m)
                return out

            p = run_probe(0.1)
            check("mic: probe mide nivel alto", len(p) == 1 and p[0][1] is not None and p[0][1] >= 0.09, str(p))
            p = run_probe(1e-9)
            check(
                "mic: probe mide silencio", len(p) == 1 and p[0][1] is not None and p[0][1] < MIC_PROBE_P90_MIN, str(p)
            )

            # 5) Decision del pre-check (sin dialogos reales ni grabacion)
            app._warn_opened = None
            app._began = False
            app._open_mic_warn_dialog = lambda lvl: setattr(app, "_warn_opened", lvl)
            app._begin_recording = lambda: setattr(app, "_began", True)
            App._mic_probe_done(app, 0.003)
            check(
                "mic: nivel bajo abre advertencia",
                app._warn_opened == 0.003 and app._began is False,
                f"warn={app._warn_opened} began={app._began}",
            )
            app._mic_probe_pending = False
            app._warn_opened = None
            app._began = False
            App._mic_probe_done(app, 0.05)
            check(
                "mic: nivel OK graba directo",
                app._began is True and app._warn_opened is None,
                f"warn={app._warn_opened} began={app._began}",
            )

            # 6) Medidor en vivo del dialogo de advertencia (stream sintetico)
            app._mic_warn_decided = True
            sd.InputStream = lambda **kw: _E2EFakeStream(np.full(int(0.1 * SAMPLE_RATE), 0.05, np.float32), **kw)
            time.sleep = lambda *a: None
            try:
                App._mic_live_probe_worker(app)
            finally:
                sd.InputStream, time.sleep = saved_stream, saved_sleep
            live = []
            while True:
                try:
                    live.append(app.q.get_nowait())
                except Exception:
                    break
            check(
                "mic: medidor en vivo emite niveles",
                any(mt == "mic_live" and r > 0.04 for mt, r in live),
                str(live[:3]),
            )
            app.destroy()
            pump(app, 2)

        elif scenario == "widgets":
            write_cfg(first_run=False)
            app = App()
            pump(app)
            check("widgets: boton grabar", hasattr(app, "brec"))
            check("widgets: boton detener", hasattr(app, "bstop"))
            check("widgets: botones transcribir", hasattr(app, "btransh") and hasattr(app, "btr"))
            check("widgets: botones exportar", hasattr(app, "bpdf") and hasattr(app, "bdocx") and hasattr(app, "bdocs"))
            # En pantallas compactas (sh<950) el banner lnext se omite a
            # proposito; las pilulas de pasos (steps_frame) siempre existen.
            banner_ok = hasattr(app, "lnext") if not getattr(app, "_compact", False) else hasattr(app, "steps_frame")
            check("widgets: banner siguiente paso", banner_ok)
            check(
                "widgets: estado de adaptacion",
                hasattr(app, "ladapt") and "Sin API Key" in str(app.ladapt.cget("text")),
            )
            check(
                "widgets: pasos guiados (4)",
                hasattr(app, "step_lbls") and len(app.step_lbls) == 4,
                str(len(app.step_lbls)) if hasattr(app, "step_lbls") else "sin step_lbls",
            )
            check("widgets: historial", hasattr(app, "hist_frame"))
            # Estados iniciales reales del flujo guiado
            check("widgets: grabar habilitado", str(app.brec.cget("state")) != "disabled")
            check("widgets: transcribir deshabilitado sin grabacion", str(app.btr.cget("state")) == "disabled")
            gdoc_txt = str(app.bdocs.cget("text"))
            check(
                "widgets: Google Docs etiqueta segun disponibilidad",
                ("no disponible" in gdoc_txt) if not _gdocs_importable() else ("Google Docs" in gdoc_txt),
                gdoc_txt,
            )
            # Piezas vivas de la UI (sin efectos externos)
            app._show_toast("E2E ok", kind="ok")
            app._update_next_step()
            before = app.dark
            app._theme()
            pump(app)
            check("widgets: cambio de tema aplicado", app.dark != before)
            check("widgets: app viva tras ejercitar", bool(app.winfo_exists()))
            app.destroy()

        else:
            check(f"escenario desconocido: {scenario}", False, "usa wizard|config|widgets")
    except Exception as e:
        check("excepcion no capturada", False, f"{e}\n{traceback.format_exc()}")
    finally:
        try:
            if os.path.exists(tmp_cfg):
                os.remove(tmp_cfg)
        except Exception:
            pass

    all_ok = all(ok for _, ok, _ in results)
    lines = [
        f"E2E-UI {scenario}: {'PASS' if all_ok else 'FAIL'} ({sum(1 for _, ok, _ in results if ok)}/{len(results)})"
    ]
    for name, ok, det in results:
        lines.append(f"  {'OK ' if ok else 'FAIL'} {name}" + (f"  [{det}]" if det and not ok else ""))
    try:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except Exception:
        pass
    for ln in lines:
        print(ln)
    return 0 if all_ok else 1


if __name__ == "__main__":
    # Modo headless de E2E de UI (valida los flujos reales de la interfaz del
    # .exe SIN entrada sintetica — no depende de clics ni del escritorio):
    #   AudioClass.exe --e2e-ui <wizard|config|widgets|mic> [salida.txt]
    if "--e2e-ui" in sys.argv:
        try:
            i = sys.argv.index("--e2e-ui")
            scenario = sys.argv[i + 1] if len(sys.argv) > i + 1 else "widgets"
            out_path = sys.argv[i + 2] if len(sys.argv) > i + 2 else "e2e_ui_result.txt"
            rc = _run_e2e_ui(scenario, out_path)
        except Exception:
            try:
                with open("e2e_ui_error.txt", "w", encoding="utf-8") as f:
                    f.write(traceback.format_exc())
            except Exception:
                pass
            rc = 1
        # Salir con os._exit (no sys.exit): en Linux, la destruccion estatica
        # C++ de libtorch al apagar el interprete aborta el proceso (SIGABRT,
        # rc=134) aun cuando el escenario ya escribio su informe PASS — y el
        # padre (test_e2e_ui) exige rc==0. El informe ya esta en disco; se
        # vacian los buffers antes de salir.
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(rc)

    # Argumentos de línea de comandos CLI
    if "--help" in sys.argv or "-h" in sys.argv:
        print(f"{APP_NAME} v{APP_VER} — Asistente inteligente de audio y transcripción para clases")
        print("\nUso:")
        print("  AudioClass                             Inicia la interfaz gráfica")
        print("  AudioClass --version                   Muestra la versión instalada")
        print("  AudioClass --selftest-transcribe <in.wav> <out.txt> [prog.txt]")
        print("  AudioClass --help                      Muestra esta ayuda")
        sys.exit(0)

    if "--version" in sys.argv or "-v" in sys.argv:
        print(f"{APP_NAME} v{APP_VER}")
        sys.exit(0)

    # Modo headless de autotest (valida la transcripcion local del .exe sin GUI):
    #   AudioClass.exe --selftest-transcribe <audio.wav> <salida.txt> [progreso.txt]
    # Registra ademas los mensajes de progreso (porcentaje + tiempo restante)
    # en un archivo aparte para verificar la barra sin interfaz grafica.
    if "--selftest-transcribe" in sys.argv:
        try:
            i = sys.argv.index("--selftest-transcribe")
            wav_path = sys.argv[i + 1]
            out_path = sys.argv[i + 2] if len(sys.argv) > i + 2 else "selftest_result.txt"
            prog_path = sys.argv[i + 3] if len(sys.argv) > i + 3 else "selftest_progress.txt"
            # Usa el modelo POR DEFECTO de la config (ahora 'base'): el selftest
            # del despliegue valida asi el modelo real que recibe el usuario.
            cfg = dict(load_config())
            cfg["transcription_mode"] = "local"
            eng = build_local_engine(cfg)
            msgs = []

            def _prog(frac, total, msg):
                """Metodo interno: prog."""
                msgs.append(f"{int(frac / total * 100) if total else 0}% | {msg}")

            res = eng.transcribe(wav_path, timestamps=False, progress_callback=_prog)
            texto = res.get("text", "") or ""
            if "error" in res:
                texto = f"ERROR: {res['error']}"
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(texto if texto else "SIN TEXTO")
            with open(prog_path, "w", encoding="utf-8") as f:
                f.write("\n".join(msgs))
            sys.exit(0)
        except Exception:
            try:
                with open("selftest_error.txt", "w", encoding="utf-8") as f:
                    f.write(traceback.format_exc())
            except Exception:
                pass
            sys.exit(1)

    # Si se ejecuta sin servidor X11 / Wayland en Linux y sin argumentos CLI:
    if os.name != "nt" and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        print(f"{APP_NAME} v{APP_VER}")
        print("AudioClass requiere un entorno gráfico (X11 / Wayland) para mostrar la interfaz.")
        print("Ejecute en terminal con entorno gráfico o use: AudioClass --help")
        sys.exit(0)

    try:
        App().mainloop()
    except Exception as e:
        err_msg = f"{e}\n\n{traceback.format_exc()}"
        print(f"Error fatal: {err_msg}", file=sys.stderr)
        try:
            import tkinter.messagebox as mb

            mb.showerror("Error fatal", err_msg)
        except Exception:
            pass
        sys.exit(1)
