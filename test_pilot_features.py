"""Tests para las funcionalidades críticas del lanzamiento piloto de AudioClass v9.2:
1. Crash recovery de grabaciones huérfanas / interrumpidas.
2. Modo Batería / Transcripción diferida.
3. Semáforo / Comprobación acústica pre-flight.
4. Selector de materia / asignatura y metadatos.
5. Sincronización audio-texto (doble clic en marcas de tiempo).
"""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

import audioclass_v91 as ac
from export_utils import export_markdown


class TestPilotFeatures(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.orig_output_dir = ac.OUTPUT_DIR
        ac.OUTPUT_DIR = self.tmp_dir

    def tearDown(self):
        ac.OUTPUT_DIR = self.orig_output_dir
        import shutil

        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_parse_timestamp_to_seconds(self):
        """Verifica la precisión de extracción de marcas de tiempo."""
        self.assertEqual(ac.App._parse_timestamp_to_seconds("[00:45] Introducción"), 45.0)
        self.assertEqual(ac.App._parse_timestamp_to_seconds("[02:15] Punto clave"), 135.0)
        self.assertEqual(ac.App._parse_timestamp_to_seconds("[01:10:05] Clase larga"), 4205.0)
        self.assertEqual(ac.App._parse_timestamp_to_seconds("[00:10 - 00:25] Rango"), 10.0)
        self.assertIsNone(ac.App._parse_timestamp_to_seconds("Texto sin marcas"))

    def test_markdown_export_includes_subject(self):
        """Verifica que el exportador Markdown incluya la materia en YAML frontmatter."""
        text = "[00:10] Definición de derivadas e integrales"
        meta = {
            "title": "Clase de Cálculo I",
            "subject": "Cálculo I",
            "model": "Whisper-base",
            "app_ver": "9.2",
        }
        md = export_markdown(text, metadata=meta)
        self.assertIn('subject: "Cálculo I"', md)
        self.assertIn("- cálculo_i", md)
        self.assertIn("# 🎓 Clase de Cálculo I", md)

    def test_battery_saver_toggle(self):
        """Verifica que el switch de batería active el modo diferido y persista en config."""
        mock_app = MagicMock(spec=ac.App)
        mock_app.config = {"battery_saver": False}
        mock_app.battery_saver_var = MagicMock()
        mock_app.battery_saver_var.get.return_value = True

        ac.App._toggle_battery_saver(mock_app)
        self.assertTrue(mock_app.config["battery_saver"])
        mock_app._update_cfg_summary.assert_called_once()
        mock_app._show_toast.assert_called_once()

    def test_subject_changed_updates_recents(self):
        """Verifica que cambiar de materia actualice la configuración y lista de materias."""
        mock_app = MagicMock(spec=ac.App)
        mock_app.config = {
            "last_subject": "General",
            "recent_subjects": ["General", "Física"],
        }
        mock_app.subject_var = MagicMock()
        mock_app.subject_var.get.return_value = "Bioquímica"

        ac.App._on_subject_changed(mock_app)
        self.assertEqual(mock_app.config["last_subject"], "Bioquímica")
        self.assertIn("Bioquímica", mock_app.config["recent_subjects"])
        self.assertEqual(mock_app.config["recent_subjects"][0], "Bioquímica")

    def test_crash_recovery_salvages_raw_temp(self):
        """Verifica que grabaciones interrumpidas en temp (.raw) se salven a WAV."""
        mock_app = MagicMock(spec=ac.App)
        mock_app._ask.return_value = True
        mock_app._savewav = MagicMock()

        # Crear un archivo raw simulado en tempdir
        raw_name = f"ac_rec_test_{os.getpid()}.raw"
        raw_path = os.path.join(tempfile.gettempdir(), raw_name)
        # 16000 muestras float32 (1 segundo de tono)
        samples = np.sin(2 * np.pi * 440 * np.linspace(0, 1, 16000)).astype(np.float32)
        with open(raw_path, "wb") as f:
            f.write(samples.tobytes())

        try:
            ac.App._check_crash_recovery(mock_app)
            # El archivo debió ser recuperado y el temporal eliminado
            self.assertFalse(os.path.exists(raw_path))
            mock_app._savewav.assert_called_once()
            mock_app._ask.assert_called_once()
            mock_app._set_step.assert_called_with(2)
        finally:
            if os.path.exists(raw_path):
                os.remove(raw_path)

    def test_crash_recovery_prompts_untranscribed_wav(self):
        """Verifica que archivos .wav existentes sin .txt provoquen oferta de recuperación."""
        mock_app = MagicMock(spec=ac.App)
        mock_app._ask.return_value = True

        # Crear un WAV falso en OUTPUT_DIR sin .txt correspondiente
        wav_path = os.path.join(ac.OUTPUT_DIR, "clase_20261115_120000_raw.wav")
        with open(wav_path, "wb") as f:
            f.write(b"RIFF" + b"\x00" * 20000)

        ac.App._check_crash_recovery(mock_app)
        mock_app._ask.assert_called_once()
        self.assertEqual(mock_app.last_path, wav_path)
        mock_app._set_step.assert_called_with(2)


if __name__ == "__main__":
    unittest.main()
