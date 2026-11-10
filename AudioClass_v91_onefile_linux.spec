# -*- mode: python ; coding: utf-8 -*-
"""
AudioClass_v91_onefile_linux.spec — Ultra-lean for Linux CI builds.
Goal: binary < 2 GB (GitHub release asset limit).

Key differences from the standard spec:
  - collect_data_files('faster_whisper') EXCLUDED (saves ~2GB of .so libs)
  - strip=True on EXE (removes debug symbols from ELF)
  - Aggressive excludes for modules the app never uses at runtime
"""
import os, sys
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

block_cipher = None

def _assets():
    datas = []
    for f in ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"):
        src = os.path.join("assets", f)
        if os.path.exists(src):
            datas.append((src, "assets"))
    src = os.path.join("assets", "audioclass_theme.json")
    if os.path.exists(src):
        datas.append((src, "assets"))
    # Modelo Whisper tiny
    src = os.path.join("models", "tiny.pt")
    if os.path.exists(src):
        datas.append((src, "models"))
    # Modelos CT2 (tiny + base)
    for name in ("tiny", "base"):
        d = os.path.join("models_ct2", name)
        if os.path.isdir(d) and os.path.exists(os.path.join(d, "model.bin")):
            for f in os.listdir(d):
                datas.append((os.path.join(d, f), os.path.join("models_ct2", name)))
    # Archivos de localizacion i18n (es, en, pt)
    loc_dir = "locales"
    if os.path.isdir(loc_dir):
        for f in os.listdir(loc_dir):
            if f.endswith(".json"):
                datas.append((os.path.join(loc_dir, f), "locales"))
    # Modelo Parakeet TDT INT8 (si esta disponible localmente)
    pk_dir = "models_parakeet"
    if os.path.isdir(pk_dir):
        for root, _, files in os.walk(pk_dir):
            rel_dir = os.path.relpath(root, ".")
            for f in files:
                datas.append((os.path.join(root, f), rel_dir))
    # Whisper data files (mel_filters.npz, tiktoken)
    datas += collect_data_files('whisper')
    try:
        datas += collect_data_files('sherpa_onnx')
    except Exception:
        pass
    datas += collect_data_files('faster_whisper')
    return datas

a = Analysis(
    ['audioclass_v91.py'],
    pathex=[],
    binaries=collect_dynamic_libs('sherpa_onnx') if 'sherpa_onnx' in sys.modules or os.path.exists('/usr') else [],
    datas=_assets(),
    hiddenimports=[
        'scipy.special._cdflib',
        'scipy.special.cython_special',
        'noisereduce',
        'sounddevice',
        '_sounddevice_data',
        'matplotlib.backends.backend_tkagg',
        'matplotlib.backends.backend_agg',
        'customtkinter',
        'customtkinter.windows',
        'customtkinter.windows.widgets',
        'customtkinter.windows.widgets.core_rendering',
        'customtkinter.windows.widgets.core_widget_classes',
        'customtkinter.windows.widgets.theme',
        'fpdf',
        'fpdf.fonts',
        'numpy.core._dtype_ctypes',
        'numpy.testing',
        'PIL',
        'PIL.Image',
        'PIL.ImageTk',
        'darkdetect',
        'faster_whisper',
        'faster_whisper.transcribe',
        'faster_whisper.audio',
        'faster_whisper.feature_extractor',
        'faster_whisper.tokenizer',
        'faster_whisper.utils',
        'ctranslate2',
        'av',
        'tokenizers',
        'tqdm',
        'whisper',
        'whisper.tokenizer',
        'whisper.decoding',
        'whisper.model',
        'whisper.audio',
        'whisper.transcribe',
        'whisper.utils',
        'torch',
        'torch._C',
        'torch.utils',
        'torch.utils.data',
        'torch.nn',
        'torch.serialization',
        'tiktoken',
        'tiktoken_ext',
        'audioclass_core',
        # Modulos nuevos (refactor v9.2+)
        'config_manager',
        'config_dialog',
        'mic_optimizer_ui',
        'mic_troubleshooter',
        'ai_providers',
        'update_checker',
        'theme',
        'recording_engine',
        'transcription_engines',
        'export_utils',
        'ui_builder',
        'audio_quality_checker',
        'sound_error_solver',
        'config_dialog',
        'mic_optimizer_ui',
        'ai_providers',
        'update_checker',
        'sherpa_onnx',
        'soundfile',
        '_soundfile',
        'cffi',
        'services',
        'services.transcription_service',
        'services.model_manager',
        'services.mic_service',
        'services.recording_service',
        'services.update_service',
        'toast_ui',
        'update_dialog_ui',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Heavy modules NOT needed at runtime
        'torchaudio',
        'torch.utils.tensorboard',
        'matplotlib.pyplot',
        'matplotlib.tests',
        'scipy.tests',
        'IPython',
        'jupyter',
        'notebook',
        'pandas',
        'PyQt5',
        'PyQt6',
        'PySide2',
        'PySide6',
        'tkinter.test',
        # ONNX runtime (faster_whisper can use ctranslate2 without it for int8)
        'onnxruntime',
        'onnxruntime.capi',
        # Unused heavy submodules
        'numpy.f2py',
        'numpy.distutils',
        'scipy.spatial',
        'scipy.optimize',
        'scipy.integrate',
        'scipy.interpolate',
        'scipy.signal',
        'scipy.stats',
        'matplotlib.mlab',
        'matplotlib.tri',
        'matplotlib.contour',
        'PIL.TiffImagePlugin',
        'PIL.WmfImagePlugin',
        'PIL.ImImagePlugin',
        'PIL.MicImagePlugin',
        'PIL.FliImagePlugin',
        'PIL.GifImagePlugin',
        'PIL.BlpImagePlugin',
        'PIL.TgaImagePlugin',
        'PIL.SunImagePlugin',
        'PIL.PsdImagePlugin',
        'PIL.MspImagePlugin',
        'PIL.PcxImagePlugin',
        'PIL.PpmImagePlugin',
        'PIL.SgiImagePlugin',
        'PIL.XbmImagePlugin',
        'PIL.XpmImagePlugin',
        'PIL.XvImagePlugin',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='AudioClass',
    debug=False,
    bootloader_ignore_signals=False,
    strip=True,    # Strip debug symbols from ELF — saves hundreds of MB
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=True,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
