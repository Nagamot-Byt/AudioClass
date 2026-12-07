#!/usr/bin/env python3
"""Verifica una única versión canónica entre código, pyproject y changelog."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

from audioclass_version import VERSION, release_tag
from validate_changelog import validate_changelog, validate_project_versions, validate_version

FAILED = []


def check(label, condition, detail=""):
    state = "OK" if condition else "FAIL"
    print(f"{state}  {label}" + (f" | {detail}" if detail else ""))
    if not condition:
        FAILED.append(label)


def main():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    pyproject_version = re.search(r'^version = "([^"]+)"$', pyproject, re.MULTILINE).group(1)
    check("version canonica", pyproject_version == VERSION, f"{pyproject_version} / {VERSION}")
    check("tag canonico", release_tag() == f"v{VERSION}", release_tag())
    check("changelog", not validate_changelog(), str(validate_changelog()))
    check("version en changelog", not validate_version(VERSION), str(validate_version(VERSION)))
    check("consistencia de proyecto", not validate_project_versions(), str(validate_project_versions()))

    release = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    check("SHA256SUMS generado", "sha256sum > SHA256SUMS" in release)
    check("SHA256SUMS publicado", "PRIVACY.md NOTICE SHA256SUMS" in release)
    check("sin uploads tolerantes a fallo", not re.search(r"gh release upload[^\n]*\|\| true", release))
    check("selftest estricto en release", not re.search(r"--selftest-transcribe[^\n]*\|\| true", release))

    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    check("CI valida version del proyecto", "validate_changelog.py --check-project" in ci)

    iss = (ROOT / "installer/AudioClass.iss").read_text(encoding="utf-8")
    check("instalador Windows usa la version canonica", f'#define MyAppVersion "{VERSION}"' in iss)
    check("instalador Windows publica Setup", f"AudioClass_{VERSION}_Setup.exe" in iss)
    check("script .deb presente", (ROOT / "packaging/deb/build_deb.sh").is_file())

    mobile = (ROOT / "mobile/app.json").read_text(encoding="utf-8")
    check("app movil usa la version canonica", f'"version": "{VERSION}"' in mobile)
    check("app movil pide microfono", "NSMicrophoneUsageDescription" in mobile)
    check("workflow movil presente", (ROOT / ".github/workflows/mobile.yml").is_file())

    print("VERSIONING_OK" if not FAILED else f"VERSIONING_FAIL {FAILED}")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
