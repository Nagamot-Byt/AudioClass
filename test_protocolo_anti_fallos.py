#!/usr/bin/env python3
"""Pruebas aisladas del protocolo anti fallos (sin modelos reales)."""

import json
import os
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import protocolo_anti_fallos as paf

FAILED = []


def check(label, condition, detail=""):
    state = "OK" if condition else "FAIL"
    print(f"{state}  {label}" + (f" | {detail}" if detail else ""))
    if not condition:
        FAILED.append(label)


def fake_engine():
    engine = type("Engine", (), {})()
    engine.unload = lambda: None
    return engine


def main():
    cfg = {"whisper_backend": "auto", "local_model": "base", "vad_filter": True}
    strict = paf.candidates(cfg, allow_fallback=False)
    loose = paf.candidates(cfg, allow_fallback=True)
    check("sin sustitución silenciosa", strict == [("faster", "base")], str(strict))
    check("fallback explícito conserva primario", loose[0] == strict[0] and len(loose) > 1, str(loose))

    result = {"text": "hola", "language": "es", "_partials": 1, "_seconds": 0.1, "chunks_omitidos": 2}
    paf.FAILURES.clear()
    check("chunks omitidos rechazados", paf.validate_result(result, "es") is False)
    paf.FAILURES.clear()
    check("chunks omitidos permitidos", paf.validate_result(result, "es", True) is True)

    with tempfile.TemporaryDirectory() as tmp:
        report = os.path.join(tmp, "informe.json")
        paf.FAILURES.clear()
        with (
            patch.object(paf.os.path, "isfile", return_value=True),
            patch.object(paf.os.path, "getsize", return_value=1024),
            patch.object(paf, "ensure_venv", return_value=True),
            patch.object(paf, "check_dependencies", return_value=False),
        ):
            rc = paf.run_protocol("fake.wav", {}, False, report)
        payload = json.load(open(report, encoding="utf-8"))
        check("dependencias fallidas bloquean", rc == 1 and payload["status"] == "ANTI_FALLOS_FAIL", payload["status"])

        report2 = os.path.join(tmp, "informe_ok.json")
        cfg_ok = {
            "whisper_language": "es",
            "whisper_backend": "faster",
            "vad_filter": True,
            "local_model": "tiny",
        }
        good = {"text": "texto valido", "language": "es", "_partials": 1, "_seconds": 0.2}
        with (
            patch.object(paf.os.path, "isfile", return_value=True),
            patch.object(paf.os.path, "getsize", return_value=1024),
            patch.object(paf, "ensure_venv", return_value=True),
            patch.object(paf, "check_dependencies", return_value=True),
            patch.object(paf, "normalize_config", return_value=cfg_ok),
            patch.object(paf, "candidates", return_value=[("faster", "tiny")]),
            patch.object(paf, "load_engine", return_value=fake_engine()),
            patch.object(paf, "transcribe", return_value=good),
        ):
            rc2 = paf.run_protocol("fake.wav", {}, False, report2)
        payload2 = json.load(open(report2, encoding="utf-8"))
        check(
            "estado no arrastra fallos previos", rc2 == 0 and payload2["status"] == "ANTI_FALLOS_OK", payload2["status"]
        )
        check("informe limpio", payload2["fallos"] == [], str(payload2["fallos"]))

    print("PROTOCOLO_ANTI_FALLOS_OK" if not FAILED else f"PROTOCOLO_ANTI_FALLOS_FAIL {FAILED}")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
