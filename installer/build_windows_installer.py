#!/usr/bin/env python3
"""Genera y, si es posible, compila el instalador de Windows con Inno Setup."""

import argparse
import atexit
import os
import shutil
import subprocess
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from audioclass_version import VERSION

TEMPLATE = ROOT / "installer" / "AudioClass.iss.in"
OUTPUT_ISS = ROOT / "installer" / "AudioClass.iss"


class _Tee:
    """Duplica lo escrito a stdout/stderr en un segundo stream (el log)."""

    def __init__(self, *streams):
        self._streams = streams

    def write(self, data):
        for stream in self._streams:
            stream.write(data)

    def flush(self):
        for stream in self._streams:
            stream.flush()

    def __getattr__(self, nombre):
        # Sin esto, sys.stdout.isatty() y compañía dejarían de funcionar.
        return getattr(self._streams[0], nombre)


def instalar_log(ruta):
    """Duplica stdout y stderr a 'ruta' para poder subirlo como artifact.

    Si no se puede abrir el log se avisa y se sigue: no diagnosticar no debe
    impedir que el paso del instalador intente compilar.
    """
    try:
        archivo = open(ruta, "w", encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"AVISO: no se pudo abrir el log {ruta}: {exc}")
        return None
    original_out, original_err = sys.stdout, sys.stderr
    sys.stdout = _Tee(original_out, archivo)
    sys.stderr = _Tee(original_err, archivo)

    def _cerrar():
        # Restaurar ANTES de cerrar: el apagado del interprete vuelve a
        # flushear sys.stdout y, si sigue apuntando al fichero cerrado, el
        # proceso terminaria con codigo 120 en vez del codigo real.
        sys.stdout, sys.stderr = original_out, original_err
        archivo.flush()
        archivo.close()

    atexit.register(_cerrar)
    return archivo


def annotate(mensaje):
    """Emite una anotacion ::error:: (visible en la API publica del run).

    Los logs de Actions requieren token; las anotaciones no. Este es el unico
    canal para ver desde fuera por que falla el paso del instalador.
    """
    for linea in str(mensaje).splitlines():
        if linea.strip():
            print(f"::error::{linea}")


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
    # Inno espera UTF-8 CON BOM para interpretar el script como Unicode (si no,
    # lo trata como ANSI y los acentos de los comentarios salen corruptos).
    OUTPUT_ISS.write_text(text, encoding="utf-8-sig")
    return OUTPUT_ISS, output_name


def _candidate_paths():
    """Rutas candidatas a ISCC.exe, en orden de preferencia.

    Chocolatey instala Inno Setup en 'Program Files (x86)\\Inno Setup <N>',
    donde <N> puede ser 6 o 7 segun la version del paquete, y ademas deja un
    shim en el bin de Chocolatey. Se cubren todas: si solo se mira la carpeta
    'Inno Setup 6', una subida de version rompe el paso.
    """
    candidatos = []
    for nombre in ("ISCC.exe", "iscc"):
        encontrado = shutil.which(nombre)
        if encontrado:
            candidatos.append(encontrado)

    for var in ("ProgramFiles(x86)", "ProgramFiles", "ProgramW6432"):
        raiz = os.environ.get(var)
        if not raiz or not Path(raiz).is_dir():
            continue
        candidatos.append(str(Path(raiz) / "Inno Setup 6" / "ISCC.exe"))
        try:
            instalaciones = sorted(Path(raiz).glob("Inno Setup*"), reverse=True)
        except OSError:
            instalaciones = []
        for carpeta in instalaciones:
            candidatos.append(str(carpeta / "ISCC.exe"))

    choco = os.environ.get("ChocolateyInstall")
    if choco:
        candidatos.append(str(Path(choco) / "bin" / "ISCC.exe"))

    # Sin duplicados, conservando el orden.
    vistos = set()
    unicos = []
    for c in candidatos:
        clave = os.path.normcase(c)
        if clave not in vistos:
            vistos.add(clave)
            unicos.append(c)
    return unicos


def find_iscc(explicit=None):
    if explicit:
        if Path(explicit).is_file():
            return explicit
        raise SystemExit(f"El ISCC.exe indicado no existe: {explicit}")
    for path in _candidate_paths():
        if Path(path).is_file():
            return path
    return None


def _diagnostico_iscc():
    lineas = ["Inno Setup no encontrado. Rutas probadas:"]
    for path in _candidate_paths():
        lineas.append(f"  {path} (existe={Path(path).is_file()})")
    if not _candidate_paths():
        lineas.append("  (ninguna ruta candidata: ni PATH ni Program Files ni Chocolatey)")
    for var in ("ProgramFiles(x86)", "ProgramFiles", "ChocolateyInstall", "PATH"):
        valor = os.environ.get(var, "")
        if var == "PATH":
            valor = valor[:300]
        lineas.append(f"{var}={valor}")
    return "\n".join(lineas)


def _compilar(iscc, iss, output_name):
    print(f"ISCC {iscc}", flush=True)
    proc = subprocess.run(
        [iscc, str(iss)],
        cwd=ROOT,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
    )
    salida = f"{proc.stdout or ''}{proc.stderr or ''}"
    sys.stdout.write(salida)
    if proc.returncode != 0:
        lineas = [ln for ln in salida.strip().splitlines() if ln.strip()][-15:]
        annotate("\n".join(lineas) or f"ISCC termino con codigo {proc.returncode} sin salida")
        return proc.returncode

    installer = ROOT / "installer" / "output" / output_name
    if not installer.is_file():
        salida_dir = ROOT / "installer" / "output"
        contenido = sorted(p.name for p in salida_dir.glob("*")) if salida_dir.is_dir() else []
        annotate(f"Inno Setup no genero {installer}. Contenido de {salida_dir}: {contenido or 'vacio'}")
        raise SystemExit(f"Inno Setup no generó {installer}")
    print(f"INSTALLER_OK {installer}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", help="Ruta al AudioClass.exe ya compilado")
    parser.add_argument("--iscc", help="Ruta explicita a ISCC.exe (Inno Setup)")
    parser.add_argument("--compile", action="store_true", help="Compila el .iss con Inno Setup")
    parser.add_argument("--log", help="Duplica stdout/stderr a este fichero (para subirlo como artifact)")
    args = parser.parse_args(argv)

    if args.log:
        instalar_log(args.log)

    exe = find_exe(args.exe)
    if not exe.is_file():
        # Sin exe, ISCC falla con un mensaje opaco: se avisa aqui (publico).
        raise SystemExit(f"No existe el ejecutable a empaquetar: {exe}")
    iss, output_name = render(exe)
    print(f"ISS_OK {iss}")

    if not args.compile:
        return 0

    iscc = find_iscc(args.iscc)
    if not iscc:
        raise SystemExit(_diagnostico_iscc())
    return _compilar(iscc, iss, output_name)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit as exc:
        # SystemExit con mensaje es el patron de error de este script: se
        # publica como anotacion para no depender de los logs (que piden token).
        # Un codigo numerico (sys.exit(1)) ya se explico con su anotacion.
        if isinstance(exc.code, str) and exc.code.strip():
            annotate(exc.code)
        raise
    except Exception:
        traza = traceback.format_exc()
        sys.stderr.write(traza)
        annotate("\n".join(traza.strip().splitlines()[-8:]))
        sys.exit(1)
