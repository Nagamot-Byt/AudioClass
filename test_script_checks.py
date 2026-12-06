"""Tests pytest de los scripts de verificación del repo.

Histórico: 23 ficheros ``test_*.py`` son suites de integración (GUI real,
micrófono, modelos o el exe empaquetado) escritas como scripts con su propio
``check()`` e informe final. pytest los colectaba como "0 tests" y los daba por
buenos sin comprobar nada: un script roto seguía apareciendo como verde (así
estaba ``test_gdocs_gate.py``, que reventaba en cualquier entorno con
google-auth-oauthlib instalado).

Este módulo los convierte en tests reales y ejecutables con pytest: cada script
es un caso parametrizado que se lanza con el driver único del repo
(``run_ci_suite.py``) —mismo patrón de éxito, mismo timeout y mismo xvfb para
las suites de GUI— y falla con la cola de su salida si no cumple el patrón. No
se duplica la lógica de ejecución: la fuente de verdad sigue siendo el driver.

Uso:
    python -m pytest test_script_checks.py -q                  # todas
    python -m pytest test_script_checks.py -q -k versioning    # una
"""

import os

import pytest

import run_ci_suite as suite

# Scripts de la suite única del CI: patrón y ejecución viven en el driver.
CASES = dict(suite.SUITE)

# Scripts fuera de la suite del CI que sí se pueden verificar aquí (no
# necesitan modelos whisper, credenciales ni el exe compilado).
CASES.update(
    {
        "test_gdocs_gate": r"RESULTADO: GDOCS_GATE_OK",
        "test_grabar_prueba": r"RESULTADO: TODO OK",
    }
)

CASES_LIST = sorted(CASES.items())

# Scripts que dependen de algo que no está en el repo: se declaran como skip
# explícito (con motivo) en vez de quedarse "sin tests".
EXTERNAL = {
    "test_gemini_v91": "necesita GEMINI_API_KEY y acceso a la API de Google",
    "test_mic_warn_on_exe": "necesita dist_onefile/AudioClass.exe compilado",
}


@pytest.mark.parametrize(("script", "pattern"), CASES_LIST, ids=[name for name, _ in CASES_LIST])
def test_script_check_suite(script, pattern):
    ok, rc, out, secs = suite.run_one(script, pattern)
    assert ok, f"{script}: rc={rc} en {secs:.0f}s, sin el patrón {pattern!r}\n{out[-3000:]}"


@pytest.mark.parametrize(("script", "motivo"), sorted(EXTERNAL.items()))
def test_script_check_requiere_entorno_externo(script, motivo):
    assert os.path.isfile(os.path.join(suite.HERE, script + ".py")), f"falta {script}.py"
    pytest.skip(f"{script}: {motivo}")
