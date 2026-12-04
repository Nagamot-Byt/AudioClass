#!/usr/bin/env python3
"""test_academic_exports.py — Pruebas unitarias para exportaciones académicas,
sincronización audio-texto, paridad i18n y nuevos motores de IA (DeepSeek & Groq).

Salida esperada: 'ACADEMIC_EXPORTS_OK' y exit code 0.
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


class TestAcademicMarkdownExport(unittest.TestCase):
    """Valida la generación de apuntes estructurados en Markdown."""

    def test_export_markdown_basic(self):
        from export_utils import export_markdown

        text = "Bienvenidos a la clase de Física Cuántica.\nHoy revisaremos la ecuación de Schrödinger."
        md = export_markdown(text, metadata={"title": "Física Cuántica I", "model": "Parakeet TDT"})

        self.assertIn('title: "Física Cuántica I"', md)
        self.assertIn('model: "Parakeet TDT"', md)
        self.assertIn("> [!NOTE]", md)
        self.assertIn("ecuación de Schrödinger", md)

    def test_export_markdown_with_segments_and_adapt(self):
        from export_utils import export_markdown

        segments = [
            {"start": 0.0, "end": 4.5, "text": "Primera idea fundamental."},
            {"start": 4.5, "end": 10.2, "text": "Segunda conclusión del experimento."},
        ]
        adapt = """
        Resumen Ejecutivo:
        La lección aborda los principios de termodinámica clásica.
        Tesis Central:
        La entropía siempre aumenta en un sistema cerrado.
        """
        md = export_markdown(
            "Texto plano",
            segments=segments,
            adapt_text=adapt,
            metadata={"title": "Termodinámica", "model": "Whisper Base"},
        )

        self.assertIn("## 🧠 Análisis Académico y Estructura Conceptual", md)
        self.assertIn("### 📌 Resumen Ejecutivo", md)
        self.assertIn("La entropía siempre aumenta", md)
        self.assertIn("- **`[00:00]`** Primera idea fundamental.", md)
        self.assertIn("- **`[00:04]`** Segunda conclusión del experimento.", md)


class TestAnkiFlashcardsExport(unittest.TestCase):
    """Valida la generación de mazos importables en Anki (TSV)."""

    def test_export_anki_cards_from_adapt(self):
        from export_utils import export_anki_flashcards

        adapt = """
        Resumen Ejecutivo:
        Estudio de la mitosis celular.
        Conceptos Clave:
        Profase: Condensación de la cromatina.
        Metafase: Alineación en la placa ecuatorial.
        """
        tsv = export_anki_flashcards(adapt, deck_tag="Biologia::Celular")
        lines = [ln for ln in tsv.strip().split("\n") if ln]

        self.assertIn("#separator:tab", lines[0])
        self.assertIn("#tags column:3", lines[2])

        # Buscar tarjeta generada para Profase
        found_profase = any(
            ln.startswith("Profase\tCondensación de la cromatina") and "Biologia::Celular" in ln for ln in lines
        )
        self.assertTrue(found_profase, f"Profase no encontrada en: {lines}")
        # Asegurar que no se generan tarjetas vacias
        self.assertFalse(any(ln.startswith("Conceptos Clave\t\t") for ln in lines))

    def test_export_anki_fallback_to_transcription(self):
        from export_utils import export_anki_flashcards

        trans = (
            "En 1905 Albert Einstein publicó su teoría de la relatividad especial.\n"
            "Esta teoría cambió para siempre la concepción del espacio y el tiempo absolutos."
        )
        tsv = export_anki_flashcards("", transcription_text=trans)
        self.assertIn("Idea Principal de la Clase #1\t", tsv)
        self.assertIn("Albert Einstein", tsv)


class TestTimestampParsingAndAudioSeek(unittest.TestCase):
    """Valida la conversión de marcas de tiempo y la lógica de sincronización."""

    def test_parse_timestamp_to_seconds(self):
        import audioclass_v91 as appmod

        parse = appmod.App._parse_timestamp_to_seconds

        self.assertEqual(parse("[00:00]"), 0.0)
        self.assertEqual(parse("[01:23]"), 83.0)
        self.assertEqual(parse("[02:15:30]"), 8130.0)
        self.assertEqual(parse("- [05:42] Comentario del profesor"), 342.0)
        self.assertIsNone(parse("Texto sin marca de tiempo"))


class TestAIProvidersExtension(unittest.TestCase):
    """Valida la integración de DeepSeek y Groq como motores de adaptación."""

    def test_deepseek_engine_properties(self):
        from audioclass_core import DeepSeekAdaptationEngine

        ds = DeepSeekAdaptationEngine(api_key="test_ds_key", model="reasoner")
        self.assertEqual(ds.PROVIDER, "DeepSeek")
        self.assertEqual(ds.base_url, "https://api.deepseek.com")
        self.assertEqual(ds._model_name(), "deepseek-reasoner")

    def test_groq_engine_properties(self):
        from audioclass_core import GroqAdaptationEngine

        groq = GroqAdaptationEngine(api_key="test_groq_key", model="llama3")
        self.assertEqual(groq.PROVIDER, "Groq")
        self.assertEqual(groq.base_url, "https://api.groq.com/openai/v1")
        self.assertEqual(groq._model_name(), "llama-3.3-70b-versatile")

    def test_registry_contains_new_providers(self):
        from ai_providers import get_registry

        reg = get_registry()
        all_adapt = reg.get_all_adaptation()
        self.assertIn("deepseek", all_adapt)
        self.assertIn("groq", all_adapt)
        self.assertIn("gemini", all_adapt)
        self.assertIn("openai", all_adapt)

    def test_build_adaptation_engine_factory(self):
        from audioclass_core import DeepSeekAdaptationEngine, GroqAdaptationEngine, build_adaptation_engine

        ds = build_adaptation_engine(provider="deepseek", deepseek_api_key="key", deepseek_model="chat")
        self.assertIsInstance(ds, DeepSeekAdaptationEngine)

        gq = build_adaptation_engine(provider="groq", groq_api_key="key", groq_model="llama3")
        self.assertIsInstance(gq, GroqAdaptationEngine)


class TestI18nCompletenessAndParity(unittest.TestCase):
    """Verifica que es, en y pt mantengan 100% de paridad sin claves faltantes."""

    def test_locales_strict_parity(self):
        locales_dir = os.path.join(HERE, "locales")
        with open(os.path.join(locales_dir, "es.json"), encoding="utf-8") as f:
            es = json.load(f)
        with open(os.path.join(locales_dir, "en.json"), encoding="utf-8") as f:
            en = json.load(f)
        with open(os.path.join(locales_dir, "pt.json"), encoding="utf-8") as f:
            pt = json.load(f)

        es_keys = set(es.keys())
        en_keys = set(en.keys())
        pt_keys = set(pt.keys())

        self.assertEqual(es_keys, en_keys, f"Diferencia ES-EN: {es_keys ^ en_keys}")
        self.assertEqual(es_keys, pt_keys, f"Diferencia ES-PT: {es_keys ^ pt_keys}")
        self.assertIn("export_md_btn", es_keys)
        self.assertIn("export_anki_btn", es_keys)
        self.assertIn("provider_deepseek", es_keys)
        self.assertIn("provider_groq", es_keys)


def run_tests():
    suite = unittest.TestLoader().loadTestsFromNames(
        [
            "test_academic_exports.TestAcademicMarkdownExport",
            "test_academic_exports.TestAnkiFlashcardsExport",
            "test_academic_exports.TestTimestampParsingAndAudioSeek",
            "test_academic_exports.TestAIProvidersExtension",
            "test_academic_exports.TestI18nCompletenessAndParity",
        ]
    )
    runner = unittest.TextTestRunner(verbosity=2)
    res = runner.run(suite)
    if res.wasSuccessful():
        print("\nACADEMIC_EXPORTS_OK")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(run_tests())
