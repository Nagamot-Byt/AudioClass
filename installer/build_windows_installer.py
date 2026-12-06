#!/usr/bin/env python3
"""Genera y, si es posible, compila el instalador de Windows con Inno Setup."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from audioclass_version import VERSION

TEMPLATE = ROOT / "installer" / "AudioClass.iss.in"
OUTPUT_ISS = ROOT / "installer" / "AudioClass.iss"


def find_exe(explicit=None):
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise SystemExit(f"No existe el ejecutable: {path}")
        return path
    canonical = ROOT / "dist_onefile" / "AudioClass.exe"
    if canonical.is_file():
        return canonical
    for path in (ROOT / "dist" / "AudioClass.exe", ROOT / "AudioClass COMPLETA.exe"):
        if path.is_file():
            return path
    return canonical


def render(exe):
    # Inno resuelve las rutas relativas contra la carpeta del .iss (installer/),
    # no contra la raíz del repo: se emiten todas ABSOLUTAS para que LicenseFile
    # y los [Files] encuentren los documentos reales en cualquier máquina.
    def _win(p):
        return os.path.abspath(p).replace("/", "\\")

    output_dir = _win(ROOT / "installer" / "output")
    output_name = f"AudioClass_{VERSION}_Setup.exe"
    text = TEMPLATE.read_text(encoding="utf-8")
    text = text.replace("{{APP_VERSION}}", VERSION)
    text = text.replace("{{APP_EXE}}", _win(exe))
    text = text.replace("{{LICENCIA}}", _win(ROOT / "LICENCIA.txt"))
    text = text.replace("{{LEEME}}", _win(ROOT / "LEEME.txt"))
    text = text.replace("{{EULA}}", _win(ROOT / "EULA.txt"))
    text = text.replace("{{AVISO}}", _win(ROOT / "AVISO_DE_PRIVACIDAD.txt"))
    text = text.replace("{{TERCEROS}}", _win(ROOT / "TERCEROS_Y_LICENCIAS.md"))
    text = text.replace("{{GUIA}}", _win(ROOT / "GUIA_DE_USO.md"))
    text = text.replace("{{OUTPUT_DIR}}", output_dir)
    text = text.replace("{{OUTPUT_NAME}}", output_name)
    OUTPUT_ISS.write_text(text, encoding="utf-8")
    return OUTPUT_ISS, output_name


def find_iscc():
    candidates = [
        shutil.which("ISCC.exe"),
        shutil.which("iscc"),
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 6" / "ISCC.exe",
    ]
    for path in candidates:
        if path and Path(path).is_file():
            return str(path)
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", help="Ruta al AudioClass.exe ya compilado")
    parser.add_argument("--compile", action="store_true", help="Compila el .iss con Inno Setup")
    args = parser.parse_args()

    exe = find_exe(args.exe)
    iss, output_name = render(exe)
    print(f"ISS_OK {iss}")

    if not args.compile:
        return 0

    iscc = find_iscc()
    if not iscc:
        raise SystemExit("Inno Setup no está instalado; instala Inno Setup 6 o ejecuta ISCC.exe manualmente.")
    print(f"ISCC {iscc}", flush=True)
    proc = subprocess.run([iscc, str(iss)], cwd=ROOT, text=True, capture_output=True)
    salida = f"{proc.stdout or ''}{proc.stderr or ''}"
    sys.stdout.write(salida)
    if proc.returncode != 0:
        # En CI los logs requieren token: las anotaciones ::error:: son públicas.
        for linea in salida.strip().splitlines()[-12:]:
            print(f"::error::{linea}")
        return proc.returncode
    installer = ROOT / "installer" / "output" / output_name
    if not installer.is_file():
        raise SystemExit(f"Inno Setup no generó {installer}")
    print(f"INSTALLER_OK {installer}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
