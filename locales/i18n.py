#!/usr/bin/env python3
"""Compatibilidad: el motor canónico de i18n vive en i18n.py."""

from pathlib import Path

import i18n

LOCALES_DIR = Path(__file__).parent

AVAILABLE_LANGUAGES = i18n.AVAILABLE_LANGUAGES
get_available_languages = i18n.get_available_languages
get_language = i18n.get_language
load_language_from_config = i18n.load_language_from_config
load_locales = i18n.load_locales
set_language = i18n.set_language
t = i18n.t

__all__ = [
    "AVAILABLE_LANGUAGES",
    "LOCALES_DIR",
    "get_available_languages",
    "get_language",
    "load_language_from_config",
    "load_locales",
    "set_language",
    "t",
]
