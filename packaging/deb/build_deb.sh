#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

if [[ -x venv/bin/python ]]; then
  PYTHON="venv/bin/python"
else
  PYTHON="$(command -v python3 || command -v python)"
fi
if [[ -z "$PYTHON" ]]; then
  echo "No se encontro un interprete de Python (python3) en el sistema." >&2
  exit 1
fi

VERSION="$("$PYTHON" -c 'from audioclass_version import VERSION; print(VERSION)')"
ARCH="${ARCH:-$(dpkg --print-architecture)}"
MODE="onefile"

for arg in "$@"; do
  case "$arg" in
    --onedir) MODE="onedir" ;;
    --onefile) MODE="onefile" ;;
    --help)
      echo "Uso: build_deb.sh [--onefile|--onedir]"
      exit 0
      ;;
    *)
      echo "Argumento desconocido: $arg" >&2
      exit 2
      ;;
  esac
done

if [[ "$MODE" == "onedir" ]]; then
  SRC="dist/AudioClass"
else
  SRC="dist_onefile/AudioClass"
fi

if [[ ! -e "$SRC" ]]; then
  echo "Falta $SRC: ejecuta primero PyInstaller con el spec correspondiente." >&2
  exit 1
fi

BUILD="$(mktemp -d)"
trap 'rm -rf "$BUILD"' EXIT
PKG="$BUILD/audioclass"

mkdir -p "$PKG/DEBIAN" \
  "$PKG/opt/audioclass" \
  "$PKG/usr/bin" \
  "$PKG/usr/share/applications" \
  "$PKG/usr/share/icons/hicolor/256x256/apps" \
  "$PKG/usr/share/doc/audioclass"

if [[ -d "$SRC" ]]; then
  cp -a "$SRC/." "$PKG/opt/audioclass/"
else
  install -m 0755 "$SRC" "$PKG/opt/audioclass/AudioClass"
fi

ln -s /opt/audioclass/AudioClass "$PKG/usr/bin/audioclass"

cat > "$PKG/DEBIAN/control" <<EOF
Package: audioclass
Version: $VERSION
Section: education
Priority: optional
Architecture: $ARCH
Maintainer: AudioClass <audioclass@example.invalid>
Depends: libc6, libgcc-s1, libgomp1, libgl1, libglib2.0-0, libx11-6, libasound2 | libasound2t64
Description: Grabador y transcriptor de clases con IA
 AudioClass graba clases, transcribe audio localmente y exporta apuntes.
 Incluye los motores Whisper y Parakeet empaquetados.
EOF

cat > "$PKG/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database /usr/share/applications 2>/dev/null || true
fi
EOF
chmod 0755 "$PKG/DEBIAN/postinst"

cat > "$PKG/usr/share/applications/audioclass.desktop" <<'EOF'
[Desktop Entry]
Version=1.0
Type=Application
Name=AudioClass
Comment=Graba, transcribe y exporta clases universitarias con IA
Exec=audioclass
Icon=audioclass
Terminal=false
Categories=Audio;Education;
StartupWMClass=AudioClass
EOF

if [[ -f "assets/audioclass_icon.png" ]]; then
  cp "assets/audioclass_icon.png" "$PKG/usr/share/icons/hicolor/256x256/apps/audioclass.png"
else
  "$PYTHON" - "$PKG/usr/share/icons/hicolor/256x256/apps/audioclass.png" <<'PY'
import sys
from PIL import Image, ImageDraw, ImageFont

out = sys.argv[1]
img = Image.new("RGBA", (256, 256), "#0f172a")
draw = ImageDraw.Draw(img)
draw.rounded_rectangle((8, 8, 248, 248), radius=32, fill="#0f172a", outline="#60a5fa", width=4)
try:
    font = ImageFont.truetype("assets/DejaVuSans-Bold.ttf", 104)
except OSError:
    font = ImageFont.load_default()
draw.text((128, 126), "AC", font=font, fill="#60a5fa", anchor="mm")
img.save(out)
PY
fi

for doc in LEEME.txt LICENCIA.txt EULA.txt AVISO_DE_PRIVACIDAD.txt TERCEROS_Y_LICENCIAS.md GUIA_DE_USO.md; do
  if [[ -f "$doc" ]]; then
    cp "$doc" "$PKG/usr/share/doc/audioclass/"
  fi
done

find "$PKG" -type d -exec chmod 0755 {} +
if [[ -f "$PKG/opt/audioclass/AudioClass" ]]; then
  chmod 0755 "$PKG/opt/audioclass/AudioClass"
fi

mkdir -p releases
OUT="releases/AudioClass_${VERSION}_${ARCH}.deb"
dpkg-deb --build --root-owner-group "$PKG" "$OUT"
dpkg-deb --info "$OUT" | sed -n '1,20p'
echo "DEB_OK $OUT"
