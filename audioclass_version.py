#!/usr/bin/env python3
"""
audioclass_version.py — Versión única de AudioClass.
Fuente de verdad importada por audioclass_core.py y audioclass_v91.py.
"""

VERSION = "9.2.3"
APP_NAME = "AudioClass"
APP_VER = VERSION  # Alias para compatibilidad


def release_tag() -> str:
    return f"v{VERSION}"
