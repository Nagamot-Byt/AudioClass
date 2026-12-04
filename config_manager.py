#!/usr/bin/env python3
"""
config_manager.py — Gestion de configuracion persistente de AudioClass
======================================================================
Extraido de audioclass_v91.py para mejorar la mantenibilidad.
Maneja carga/guardado de config, cifrado de secretos (DPAPI/AES-GCM) y defaults.
No existe fallback reversible: si no hay backend seguro, guardar falla en vez de
dejar credenciales en texto plano o base64.
"""

import base64
import json
import os
import tempfile

from audioclass_core import get_output_dir

# ── Rutas por defecto ─────────────────────────────────────────────────────
OUTPUT_DIR = get_output_dir()
CONFIG_PATH = os.path.join(OUTPUT_DIR, "audioclass_config.json")


# ── Configuracion por defecto ─────────────────────────────────────────────
DEFAULT_CONFIG = {
    "gemini_api_key": "",
    "colab_url": "",
    "colab_key": "",
    "google_creds_path": "",
    "audio_profile": "Clase Universitaria",
    "transcription_mode": "local",
    "local_model": "base",
    # Idioma de transcripcion: "es" por defecto (evita alucinaciones en audio
    # debil); "auto" detecta el idioma; tambien se aceptan codigos ISO.
    "whisper_language": "es",
    # Modelo del servidor Colab. Clave canonica desde la migracion v3->v4;
    # "cloud_model" se conserva solo como alias de lectura para configs viejas.
    "colab_model": "large-v3",
    # Backend local: "auto" elige faster-whisper si esta disponible; también
    # se puede forzar "faster" u "openai".
    "whisper_backend": "auto",
    "vad_filter": True,
    # Procesamiento de audio: espejo de los switches "Rapido"/"VAD" de la UI.
    "fast_mode": False,
    "use_vad": True,
    "gemini_model": "flash",
    "adapt_provider": "gemini",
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
    "theme": "auto",  # dark, light, auto (sigue el tema del sistema)
    "language": "es",  # es, en, pt
    "vu_sensitivity": 0.25,
    # Microfono elegido por el usuario (por NOMBRE, para sobrevivir a
    # reordenamientos de ids de PortAudio). Vacio = predeterminado del sistema.
    "mic_device": "",
    "first_run": True,
    # Privacidad: el analisis con IA ENVIA el texto de la transcripcion a
    # servidores de Google/OpenAI. Sin consentimiento explicito (ia_consent),
    # la app pide permiso antes del primer uso y nunca envia nada.
    "ia_consent": False,
    "rec_consent_ack": False,
    # Ganancia del microfono: 1.0 = sin boost, 2.0-5.0 para mics debiles.
    "mic_gain": 1.0,
    # Modo ahorro de bateria (graba sin transcribir en vivo para ahorrar CPU/bateria)
    "battery_saver": False,
    # Asignatura / Materia academica para organizacion y exportacion
    "last_subject": "General",
    "recent_subjects": ["General", "Cálculo", "Física", "Historia", "Programación", "Derecho"],
}

# Versión del schema de configuración. Se incrementa cuando se añaden,
# renombran o eliminan claves. El migrador aplica transforms secuenciales
# de la versión del disco a la versión actual.
CONFIG_VERSION = 5


# ── Migración de configuración entre versiones ───────────────────────────
# Cada migración es una función que transforma un dict in-place de la
# versión N a la versión N+1. Se aplican en orden secuencial.


def _migrate_v1_to_v2(cfg: dict) -> dict:
    """Migración v1 -> v2: renombrar 'colab_key' trivial a vacío.

    En v1 el default de 'colab_key' era 'audioclass' (trivial). En v2
    se cambia a vacío para que el servidor rechace keys débiles.
    Si el usuario tenía 'audioclass', se resetea a vacío.
    """
    trivial_keys = {"audioclass", "admin", "password", "1234", "test"}
    if cfg.get("colab_key", "") in trivial_keys:
        cfg["colab_key"] = ""
    return cfg


def _migrate_v2_to_v3(cfg: dict) -> dict:
    """Migración v2 -> v3: normalizar nombres de modelos Gemini.

    Gemini 1.5 fue retirado en 2025. Si el usuario tenía 'gemini-pro'
    o 'gemini-flash' (nombres viejos), se mapea a los IDs actuales.
    También se normaliza 'gemini_model' a los aliases soportados.
    """
    OLD_MODEL_MAP = {
        "gemini-1.5-flash": "flash",
        "gemini-1.5-pro": "pro",
        "gemini-pro": "pro",
        "gemini-flash": "flash",
        "gemini-1.0-pro": "pro",
        "gemini-1.0-flash": "flash",
    }
    gemini_model = cfg.get("gemini_model", "flash")
    if gemini_model in OLD_MODEL_MAP:
        cfg["gemini_model"] = OLD_MODEL_MAP[gemini_model]
    # Also check full model IDs that users might have set manually
    FULL_ID_MAP = {
        "gemini-1.5-flash": "flash",
        "gemini-1.5-pro": "pro",
        "gemini-2.0-flash": "flash",
        "gemini-2.5-pro": "pro",
    }
    if gemini_model in FULL_ID_MAP:
        cfg["gemini_model"] = FULL_ID_MAP[gemini_model]
    return cfg


def _migrate_v3_to_v4(cfg: dict) -> dict:
    """Migración v3 -> v4: renombrar 'cloud_model' a 'colab_model'.

    El campo 'cloud_model' era ambiguo (¿Gemini cloud? ¿Colab?).
    Se renombra a 'colab_model' para que sea explícito. Si el usuario
    tenía un valor personalizado en 'cloud_model', se copia a 'colab_model'.
    """
    if "cloud_model" in cfg and "colab_model" not in cfg:
        cfg["colab_model"] = cfg["cloud_model"]
    # Eliminar el campo viejo para no confundir
    cfg.pop("cloud_model", None)
    return cfg


def _migrate_v4_to_v5(cfg: dict) -> dict:
    """Migración v4 -> v5: normalizar valores de tema.

    Algunos usuarios escribieron 'Dark', 'LIGHT', 'dark ' (con espacio),
    42 (número), o None. Se normaliza a 'dark', 'light' o 'auto' (lowercase,
    sin espacios). Valores no-string o irreconocibles → fallback a 'auto'.

    Si 'theme' no existe en la config, no lo añade: el paso de defaults
    (DEFAULT_CONFIG) se encargará.
    """
    if "theme" not in cfg:
        return cfg
    theme = cfg["theme"]
    if isinstance(theme, str):
        normalized = theme.strip().lower()
        if normalized in ("dark", "light", "auto"):
            cfg["theme"] = normalized
        else:
            cfg["theme"] = "auto"
    else:
        # None, int, bool, etc.: fallback a auto (sigue el tema del sistema)
        cfg["theme"] = "auto"
    return cfg


# Registro de migraciones: lista de (desde_version, hasta_version, función)
# Se aplican en orden secuencial; cada una transforma vN -> vN+1.
_MIGRATIONS = [
    (1, 2, _migrate_v1_to_v2),
    (2, 3, _migrate_v2_to_v3),
    (3, 4, _migrate_v3_to_v4),
    (4, 5, _migrate_v4_to_v5),
]


def _migrate_config(cfg: dict) -> dict:
    """Aplica todas las migraciones necesarias para llevar la config
    a la versión actual. Devuelve el dict migrado.

    Si la config no tiene versión (configs antiguas), asume v1.
    """
    current_ver = cfg.get("_config_version", 1)
    if current_ver >= CONFIG_VERSION:
        return cfg  # Ya está actualizada

    for from_ver, to_ver, migrate_fn in _MIGRATIONS:
        if current_ver < to_ver and from_ver >= current_ver:
            try:
                cfg = migrate_fn(cfg)
            except Exception:
                pass  # No fallar la app por un error de migración

    cfg["_config_version"] = CONFIG_VERSION
    return cfg


# ── Cifrado de secretos (DPAPI en Windows, AES-256-GCM multiplataforma) ──
_SECRET_FIELDS = (
    "gemini_api_key",
    "openai_api_key",
    "colab_key",
    "deepseek_api_key",
    "groq_api_key",
)


def _get_crypto_key() -> bytes | None:
    """Deriva una clave simétrica de 256 bits para AES-GCM a partir de un identificador
    de máquina y usuario, garantizando que el archivo de configuración cifrado
    no sea trivialmente legible fuera del entorno del usuario actual."""
    try:
        import getpass
        import hashlib

        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF

        parts = [getpass.getuser(), os.path.expanduser("~")]
        # Identificadores de máquina en Linux/macOS
        for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            if os.path.exists(p):
                try:
                    with open(p, "rb") as f:
                        parts.append(f.read().strip().decode("ascii", errors="ignore"))
                        break
                except Exception:
                    pass
        seed = ":".join(parts).encode("utf-8")
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=b"AudioClass-v91-SecretKey-Salt",
            info=b"audioclass-secret-storage",
        )
        return hkdf.derive(seed)
    except Exception:
        return None


def _encrypt_secret(secret: str) -> str:
    """Cifra un secreto con DPAPI (Windows) o AES-GCM (multiplataforma).

    Si ningun backend seguro esta disponible, lanza RuntimeError: guardar una
    credencial sin cifrar no es acceptable, ni siquiera como fallback legado.
    """
    if not secret:
        return ""
    s = str(secret)
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class DATA_BLOB(ctypes.Structure):
                _fields_ = [
                    ("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char)),
                ]

            def _blob(data):
                buf = ctypes.create_string_buffer(data)
                return DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))

            crypt32 = ctypes.windll.crypt32
            crypt32.CryptProtectData.argtypes = [
                ctypes.POINTER(DATA_BLOB),
                wintypes.LPCWSTR,
                ctypes.POINTER(DATA_BLOB),
                ctypes.c_void_p,
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(DATA_BLOB),
            ]
            crypt32.CryptProtectData.restype = wintypes.BOOL
            try:
                from ctypes import byref

                inb = _blob(s.encode("utf-8"))
                outb = DATA_BLOB()
                if crypt32.CryptProtectData(byref(inb), "audioclass", None, None, None, 0, byref(outb)):
                    raw = ctypes.string_at(outb.pbData, outb.cbData)
                    ctypes.windll.kernel32.LocalFree(outb.pbData)
                    return "dpapi:" + base64.b64encode(raw).decode("ascii")
            except Exception:
                pass
        except Exception:
            pass

    # Cifrado seguro multiplataforma con AES-256-GCM
    key = _get_crypto_key()
    if key is not None:
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM

            aesgcm = AESGCM(key)
            nonce = os.urandom(12)
            ct = aesgcm.encrypt(nonce, s.encode("utf-8"), None)
            return "enc:" + base64.b64encode(nonce + ct).decode("ascii")
        except Exception:
            pass

    raise RuntimeError(
        "No se puede cifrar la credencial: instala 'cryptography' o ejecuta en Windows con DPAPI. "
        "La configuracion NO se guardara en texto plano."
    )


def _decrypt_secret(value: str) -> str:
    """Descifra un secreto cifrado con _encrypt_secret. Soporta 'enc:' (AES-GCM),
    'dpapi:' (Windows) y 'b64:' (legado). Valores legados en texto plano se
    devuelven tal cual."""
    if not value:
        return ""
    v = str(value)
    if v.startswith("enc:"):
        key = _get_crypto_key()
        if key is not None:
            try:
                from cryptography.hazmat.primitives.ciphers.aead import AESGCM

                raw = base64.b64decode(v[4:])
                nonce = raw[:12]
                ct = raw[12:]
                aesgcm = AESGCM(key)
                return aesgcm.decrypt(nonce, ct, None).decode("utf-8")
            except Exception:
                return ""
        return ""
    if v.startswith("b64:"):
        try:
            return base64.b64decode(v[4:]).decode("utf-8")
        except Exception:
            return ""
    if v.startswith("dpapi:") and os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class DATA_BLOB(ctypes.Structure):
                _fields_ = [
                    ("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char)),
                ]

            crypt32 = ctypes.windll.crypt32
            crypt32.CryptUnprotectData.argtypes = [
                ctypes.POINTER(DATA_BLOB),
                ctypes.POINTER(wintypes.LPCWSTR),
                ctypes.POINTER(DATA_BLOB),
                ctypes.c_void_p,
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(DATA_BLOB),
            ]
            crypt32.CryptUnprotectData.restype = wintypes.BOOL
            try:
                from ctypes import byref

                raw = base64.b64decode(v[6:])
                buf = ctypes.create_string_buffer(raw)
                inb = DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
                outb = DATA_BLOB()
                if crypt32.CryptUnprotectData(byref(inb), None, None, None, None, 0, byref(outb)):
                    out = ctypes.string_at(outb.pbData, outb.cbData).decode("utf-8")
                    ctypes.windll.kernel32.LocalFree(outb.pbData)
                    return out
            except Exception:
                return ""
        except Exception:
            return ""
    return v


# ── Carga / Guardado ──────────────────────────────────────────────────────
def load_config(path: str | None = None) -> dict:
    """Carga la configuracion desde JSON. Aplica defaults para claves faltantes,
    descifra secretos y ejecuta migraciones entre versiones. Si el archivo
    no existe, devuelve DEFAULT_CONFIG."""
    cfg_path = path or CONFIG_PATH
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, encoding="utf-8") as f:
                cfg = json.load(f)
            # Aplicar migraciones de versión
            cfg = _migrate_config(cfg)
            for k, v in DEFAULT_CONFIG.items():
                if k not in cfg:
                    cfg[k] = v
            for k in _SECRET_FIELDS:
                if cfg.get(k):
                    cfg[k] = _decrypt_secret(cfg[k])
            return cfg
        except Exception:
            return DEFAULT_CONFIG.copy()
    return DEFAULT_CONFIG.copy()


def save_config(cfg: dict, path: str | None = None) -> None:
    """Guarda la configuracion a JSON, cifrando los secretos y con permisos 0600.

    La escritura es atomica (temporal + os.replace) para no dejar una config
    half-escrita si el cifrado o el disco fallan a mitad del guardado.
    """
    cfg_path = path or CONFIG_PATH
    to_save = dict(cfg)
    for k in _SECRET_FIELDS:
        if to_save.get(k):
            to_save[k] = _encrypt_secret(to_save[k])

    directory = os.path.dirname(os.path.abspath(cfg_path)) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".audioclass-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(to_save, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        if os.name != "nt":
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, cfg_path)
    except BaseException:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def get_colab_model(cfg: dict, default: str = "large-v3") -> str:
    """Lee el modelo Colab desde la clave canonica, con alias historico."""
    return str(cfg.get("colab_model") or cfg.get("cloud_model") or default)


def set_colab_model(cfg: dict, model: str) -> None:
    """Escribe el modelo Colab en la clave canonica y limpia el alias viejo."""
    cfg["colab_model"] = str(model)
    cfg.pop("cloud_model", None)
