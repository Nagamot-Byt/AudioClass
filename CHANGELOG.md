# Changelog

## [9.2.3] - 2026-12-26

### Changed
- **Refactor modular completado**: la extracción de PDF/DOCX/Markdown/Anki a `export_utils.py`, la paleta compartida `C` y `_gdocs_importable` a `theme.py`, y las constantes de versión a `audioclass_version.py` quedan integradas en `main`; `ExportManager` está cableado en `_pdf`, `_export_docx`, `_export_markdown` y `_export_anki`.
- **Ruta de grabación única**: `RecordingMixin` delega en la implementación activa de `audioclass_v91.py`, sin caminos divergentes de captura/procesamiento.
- **Empaquetado y builds**: los scripts de compilación (`build.py`, `build_linux.sh`, `build_mac*.sh`, `build_appimage.sh`, `desplegar_produccion.sh`, `install.sh`, lanzadores) usan la versión canónica o nombres actualizados en lugar de referencias fijas a `v9.1`.

### Fixed
- **Regresiones del refactor**: `theme.C` es la única paleta mutable compartida por `ui_builder` y `audioclass_v91`; `pdf_safe_text` conserva acentos; `parse_adapt_sections` limpia el `:` inline; helpers muertos de `App` eliminados.
- **Calidad de audio y micrófono**: sin falsos fallos del quality gate y captura con el micrófono por defecto recalculado.
- **Icono en builds empaquetados**: se resuelve desde `_MEIPASS`/directorio del ejecutable y se empaqueta PNG/ICO en los `.spec`.

### Added
- **Tests del refactor**: `test_theme_export_utils.py` cubre `ExportManager`, `pdf_safe_text`, `extract_study_data`, `select_study_tab` y la paleta compartida; fixtures compartidas en `conftest.py`.
- **Paquetes 9.2.3**: `.deb` amd64 con onedir Linux y ejecutable onefile `.exe` para Windows, con selftest de transcripción y E2E de UI headless.

### Testing
- Suite única `run_ci_suite.py`: **35/35 en verde** (benchmark omitido por diseño) sobre el árbol de 9.2.3.
- Ruff lint y formato sin avisos; `validate_changelog.py --check-project` y `test_versioning.py` en verde.

## [9.2.2] - 2026-12-06

### Added
- **`test_core_extra.py`**: 71 pruebas de las ramas duras de `audioclass_core.py` — medición de RAM, recomendación de motor, DSP auxiliar, `transcribe()` (cancelación temprana, silencio digital, conversión de formatos, multi-chunk con dedupe de timestamps, reintento sin VAD, idioma automático), `load()` con dobles de whisper, adaptación multi-proveedor (Gemini/OpenAI/Ollama/DeepSeek/Groq) y exportación a Google Docs. Sin red, sin claves y sin hardware de audio.
- **`test_core_extra` en la suite única** (`run_ci_suite.SUITE`): el driver del CI y `desplegar_produccion.sh` ejecutan ya esas pruebas junto al resto (36 entradas).

### Fixed
- **Cobertura representativa**: el job de cobertura mide `audioclass_core.py` (1402 statements, el módulo más grande que los tests ejercitan de verdad), que antes quedaba fuera del total. `audioclass_core.py` pasa de 25% a 60% y el total de 41% a 67%; el umbral sube de 38 a 55.
- **Scripts de verificación convertidos en tests reales** (`test_script_checks.py`): pytest los colectaba como "0 tests" y los daba por buenos sin ejecutar sus comprobaciones.
- **Empaquetado**: `build-backend = "setuptools.build_meta"` y `packages`/`py-modules` válidos, con un job nuevo que verifica `pip install` del paquete.
- **Instalador Windows**: localización de ISCC independiente de su versión y log completo de ISCC como artifact cuando la compilación falla.

### Testing
- Job de cobertura: `test_lang_auto` fuera (instala fakes de whisper al importarse y rompía el resto del fichero por orden de colección); sigue corriendo aislado en su paso de la suite.

## [9.2.1] - 2026-11-03

### Added
- **Rediseño Integral de la Interfaz (3 Pares de Mejoras)**:
  - **Par 1 (Workspace Split & Cápsula Hero)**:
    - Espacio de trabajo dividido en 2 columnas paralelas de estudio (izquierda: Transcripción interactiva; derecha: Canvas Study Hub de IA), eliminando scroll vertical infinito y permitiendo lectura simultánea de notas y audio.
    - Cápsula central de grabación con botón `● REC` destacado, cronómetro digital `00:00` en vivo, botón `■ Detener` y separación visual del toolbar de exportación.
  - **Par 2 (Visualizador Moderno & Study Hub con Pestañas)**:
    - Visualizador de espectro de audio en tiempo real estilizado y sin bordes rígidos, con soporte de reproducción y scrub interactivo en barras.
    - Asistente de estudio organizado en pestañas funcionales (`📝 Apuntes`, `🗂️ Tarjetas`, `❓ Quiz`, `📖 Glosario`), con visor interactivo de tarjetas Anki con animación de giro front/back y selector de preguntas.
  - **Par 3 (Diálogos con Chips & Empty States Humanizados)**:
    - Formateo inteligente de párrafos con chips de tiempo `⏱ [MM:SS]` coloreados por tema y menú contextual de clic derecho para seek, copia rápida y generación de tarjetas al vuelo.
    - Empty states cercanos y motivadores con iconografía en biblioteca vacía y mensajes humanizados en notificaciones toast.
- **Exportador a Markdown Académico (.md)**:
  - Formato enriquecido con YAML frontmatter (`title`, `date`, `model`, `tags`) compatible con Obsidian, Notion y Logseq.
  - Bloques callout y lista cronológica de segmentos con marcas de tiempo `[MM:SS]`.
- **Generador de Tarjetas de Estudio para Anki**:
  - Exportación automática a formato TSV compatible con importación directa en Anki.
  - Detección y extracción inteligente de preguntas/respuestas, conceptos y definiciones clave a partir del análisis académico.
- **Sincronización Interactiva Audio-Texto (Seek)**:
  - Doble clic sobre marcas de tiempo en el visor de transcripción para saltar instantáneamente la reproducción del audio original al segundo exacto.
- **Nuevos Proveedores de IA (DeepSeek & Groq)**:
  - Implementación de `DeepSeekAdaptationEngine` para modelos `deepseek-chat` (V3) y `deepseek-reasoner` (R1).
  - Implementación de `GroqAdaptationEngine` con inferencia ultrarrápida LPU (`llama-3.3-70b-versatile`, `mixtral-8x7b-32768`).
  - Cifrado automático de API keys (`deepseek_api_key`, `groq_api_key`) con DPAPI / AES-256-GCM.
- **Suite de Pruebas Académicas (`test_academic_exports.py`)**:
  - 10 pruebas unitarias cubriendo exportación Markdown, mazos Anki, parser de timestamps, DeepSeek/Groq y paridad de idiomas.

### Fixed
- **Normalización Integral de i18n**:
  - Reestructuración de `locales/pt.json` a esquema plano idéntico a `es.json` y `en.json`, garantizando el 100% de cobertura en portugués brasileño.
- **Paridad y Sincronización de CI**:
  - Corrección del `Guard: pasos de CI == suite de run_ci_suite.py` en `.github/workflows/ci.yml`, alineando los 27 pasos automatizados.
- **Limpieza de Linter**:
  - Corrección de ordenación de imports e `__all__` en `ui_qt/qt_compat.py`.

## [9.2.0] - 2026-10-31

### Added
- **NVIDIA Parakeet TDT 0.6B INT8 Engine**:
  - Motor de transcripción local ultrarrápido (`SherpaParakeetEngine`) basado en Transducer cuantizado en INT8.
  - Velocidad de inferencia hasta 10x tiempo real en CPU estándar sin requerir GPU dedicada.
  - Soporte de ventana con overlap para transcripción continua fluida en clases magistrales.
- **`ModelManager` Centralizado (`services/model_manager.py`)**:
  - Descargas reanudables automáticas mediante cabeceras HTTP `Range` (`bytes={offset}-`).
  - Verificación criptográfica estricta SHA-256 previa a la instalación de modelos.
  - Búsqueda y resolución de modelos en jerarquía unificada (`sys._MEIPASS` $\rightarrow$ rutas de desarrollo $\rightarrow$ `~/.cache/audioclass/models/`).
  - Métodos de telemetría de disco (`get_storage_summary`) y limpieza segura de caché (`clean_cache`).
- **Gestión de Ciclo de Vida y Memoria VRAM/RAM (ADR-011)**:
  - Métodos `unload()` en motores de transcripción (`LocalWhisperEngine` y `SherpaParakeetEngine`).
  - Monitor de inactividad que libera recursos de memoria tras 5 minutos de reposo.
  - Liberación inmediata de memoria al conmutar entre motores local, Parakeet o nube.
  - Reactivación transparente bajo demanda al solicitar una nueva transcripción.
- **Motor de Diagnóstico y Reparación de Micrófono (`mic_troubleshooter.py`)**:
  - Detección de zumbidos de línea eléctrica (50/60 Hz), silencio digital y clipping/saturación.
  - Filtrado correctivo automático y asistente guiado para el usuario.
- **Ampliación de Internacionalización (i18n)**:
  - Nuevas claves en `locales/es.json`, `locales/en.json` y `locales/pt.json` para estado de descargas, control de memoria y gestión de almacenamiento.
  - Integración en la interfaz de configuración (`config_dialog.py`).
- **Mejoras en Empaquetado PyInstaller y `build.py`**:
  - Inclusión de `services.model_manager` en `hiddenimports` en todas las especificaciones (`.spec`).
  - Inclusión de modelos empaquetados y todos los catálogos i18n en los bundles portables.
  - Soporte para la bandera `--include-parakeet` en el orquestador de compilación.

### Testing & CI
- Integración de `test_model_manager.py` (15 pruebas unitarias) en `run_ci_suite.py`.
- Suite integral consolidada en 25 de 25 pruebas pasando exitosamente al 100%.

## [9.1.2] - 2026-08-24

### Security
- **Path traversal protection**: `validate_export_path()` en `export_utils.py` bloquea paths con `..`, `~`, o escapes fuera del directorio permitido
- Integrado en `_pdf()` y `_export_docx()` — valida el path después del file dialog
- Tests: 12 tests de seguridad en `test_security_audit.py`

### Added
- **`app_metrics.py`**: Módulo de métricas de uso con formato Prometheus-compatible (`to_prometheus_text()`)
- **`config_backup.py`**: Backup/restore de configuración con metadata (versión, timestamp, app version)
- **`PRIVACY.md`**: Política de privacidad declarando manejo de datos de audio y servicios externos
- **`NOTICE`**: Licencias de terceros para todas las dependencias principales
- **`test_integration_mocks.py`**: 35 tests de integración con mocks de APIs (AI providers, update checker, config, theme, plugins, i18n, metrics, backup)
- **`test_security_audit.py`**: 16 tests de auditoría (path traversal, hardcoded credentials, config integrity)
- **CI security job**: Bandit SAST scan + Safety dependency check + artifact upload
- **CI audit-tests job**: Tests de seguridad automatizados

### Architecture
- **UI extraction**: `_show_toast` extraído a `toast_ui.py` (ToastMixin, 231 líneas)
- **UI extraction**: `_show_update_dialog` + `_format_release_notes` + `_insert_formatted_notes` extraídos a `update_dialog_ui.py` (UpdateDialogMixin, 329 líneas)
- `audioclass_v91.py` reducido de 5604 → 5208 líneas (-396, -7%)
- App class ahora hereda de: ToastMixin, UpdateDialogMixin, ConfigDialogMixin, MicTestMixin

### Improved
- `export_utils.py`: Type hints completos con `from __future__ import annotations`
- `app_metrics.py`: Type hints completos en todas las funciones públicas
- Ruff linting: 5 unused imports eliminados automáticamente

## [9.1.1] - 2026-08-24

### Fixed
- **Linux recording pipeline**: `recording_engine.py` importaba `sounddevice` sin try/except, causando crash si PortAudio no está instalado
- **Linux mic device resolution**: `mic_device_id_for()` solo aceptaba IDs numéricos; ahora resuelve por nombre ("pulse", "pipewire", "default") con búsqueda exacta y parcial case-insensitive
- **Waveform widget import**: `audioclass_v91.py` importaba `waveform_widget` sin try/except, causando crash en binarios compilados si el módulo falta
- **Linux PyInstaller spec**: 5 hiddenimports faltantes (`template_plugins`, `plugin_manager_ui`, `waveform_widget`, `locales`, `locales.i18n`)
- **Update dialog crash**: `_show_update_dialog` pasaba `corner_radius=8` pero `_frame()` ya lo fija en 12 → TypeError
- **Formatted notes crash**: `_insert_formatted_notes` usaba variable local `top` del caller sin recibirla como parámetro → NameError

### Added
- `launch_linux.sh`: lanzador un clic que verifica dependencias (Python, PortAudio, tkinter, PulseAudio) y ejecuta la app desde binario, AppImage o source
- Verificación E2E del pipeline completo: device resolution → check_input_settings → mic probe → recording → WAV save

## [9.1] - 2026-08-20

### Added
- Selector de microfono en Configuracion y Asistente de primer arranque
- Modo headless `--e2e-ui` con 4 escenarios (wizard, config, widgets, mic)
- Segundo proveedor de IA: OpenAI (GPT-4o-mini / GPT-4o)
- Selector de proveedor de IA en Configuracion (Gemini / OpenAI)
- Builds multiplataforma: Windows (onefile + onedir), Linux (onedir split), macOS (onefile)
- CI completo con 13 tests automatizados
- Documentos legales: LICENCIA.txt, EULA.txt, AVISO_DE_PRIVACIDAD.txt, TERCEROS_Y_LICENCIAS.md
- GUIA_PROYECTO.md con guia de edicion rapida
- Nota de release profesional (NOTA_RELEASE.md)

### Fixed
- Alucinaciones de Whisper: el selftest detecta frases plantilla
- Contraste WCAG AA en todos los botones
- Timeout del reporter de progreso paralelo (ultimo mensaje puede ser viejo)
- Upload de assets grandes en GitHub Releases (Linux split en partes <1GB)

### Changed
- Refactor de config_manager.py y export_utils.py (separados del monolito)
- Tipografia unificada en toda la interfaz
- Headers de seguridad en el servidor Colab
- Emojis eliminados de todo el codigo fuente

## [9.0] - 2026-07-30

### Added
- Transcripcion local con faster-whisper (CT2 format)
- Pipeline de audio profesional con 4 perfiles preconfigurados
- Prompt academico de élite: filtro cognitivo con identificacion de orador
- Modo Facil: Grabar > Procesar > Transcribir > Analizar
- Exportacion PDF y DOCX con timestamps y diseno profesional
- Optimizador de microfono (Windows COM)
- Asistente de primer arranque

### Fixed
- PyInstaller bundle: todos los modelos y dependencias empaquetados correctamente
- Exclusion de modulos que rompian scipy (unittest, pydoc)

## [8.0] - 2026-07-15

### Added
- Transcripcion en la nube con Gemini API (Google AI Studio)
- Adaptacion inteligente: analisis academico automatico
- Exportacion a Google Docs
- Servidor Flask para Colab

### Changed
- Migracion de whisper original a faster-whisper (CT2)
