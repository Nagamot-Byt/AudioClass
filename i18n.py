#!/usr/bin/env python3
"""
i18n.py — Motor de internacionalización (i18n) para AudioClass.
===============================================================

Única implementación de traducción: carga locales/es.json, locales/en.json
y locales/pt.json, con fallback a inglés y español.
"""

import json
import os
import sys

_CURRENT_LANG = "es"
_LOCALES: dict[str, dict[str, str]] = {}
AVAILABLE_LANGUAGES = {
    "es": "Español",
    "en": "English",
    "pt": "Português",
}


def _get_locales_dir():
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", "") or os.path.dirname(os.path.abspath(sys.executable))
        dir_path = os.path.join(base, "locales")
        if os.path.isdir(dir_path):
            return dir_path
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "locales")


def load_locales():
    global _LOCALES
    locales_dir = _get_locales_dir()
    for lang in AVAILABLE_LANGUAGES:
        file_path = os.path.join(locales_dir, f"{lang}.json")
        if os.path.isfile(file_path):
            try:
                with open(file_path, encoding="utf-8") as f:
                    _LOCALES[lang] = json.load(f)
                continue
            except Exception:
                pass
        _LOCALES[lang] = {}


def set_language(lang_code):
    global _CURRENT_LANG
    _CURRENT_LANG = lang_code if lang_code in AVAILABLE_LANGUAGES else "es"


def get_language():
    return _CURRENT_LANG


def get_available_languages():
    return dict(AVAILABLE_LANGUAGES)


def load_language_from_config(config):
    set_language((config or {}).get("language", "es"))


def t(key, default=None, **kwargs):
    if not _LOCALES:
        load_locales()
    dict_lang = _LOCALES.get(_CURRENT_LANG, {})
    val = dict_lang.get(key)
    if val is None and _CURRENT_LANG != "en":
        val = _LOCALES.get("en", {}).get(key)
    if val is None:
        val = _LOCALES.get("es", {}).get(key, default if default is not None else key)
    if kwargs and isinstance(val, str):
        try:
            return val.format(**kwargs)
        except Exception:
            return val
    return val
