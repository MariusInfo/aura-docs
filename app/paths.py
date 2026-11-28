from __future__ import annotations

import os
import sys
from pathlib import Path

IS_FROZEN = bool(getattr(sys, "frozen", False))
IS_PORTABLE = False

if IS_FROZEN:
    EXE_DIR = Path(sys.executable).resolve().parent
    MEI_DIR = Path(getattr(sys, "_MEIPASS", EXE_DIR))
    ASSET_ROOT = EXE_DIR if (EXE_DIR / "static").exists() else MEI_DIR

    if (EXE_DIR / ".portable").exists():
        IS_PORTABLE = True
        DATA_ROOT = EXE_DIR
        RUNTIME_DIR = DATA_ROOT / ".runtime"
        DEFAULT_OUTPUT_DIR = DATA_ROOT / "outputs"
    else:
        local_appdata = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        DATA_ROOT = local_appdata / "AuraDocsPro"
        RUNTIME_DIR = DATA_ROOT / ".runtime"
        DEFAULT_OUTPUT_DIR = Path.home() / "Documents" / "Aura Docs"
else:
    ASSET_ROOT = Path(__file__).resolve().parent.parent
    DATA_ROOT = ASSET_ROOT
    RUNTIME_DIR = DATA_ROOT / ".runtime"
    DEFAULT_OUTPUT_DIR = DATA_ROOT / "outputs"

ROOT_DIR = DATA_ROOT
STATIC_DIR = ASSET_ROOT / "static"
ASSETS_DIR = ASSET_ROOT / "assets"
STAGED_DIR = RUNTIME_DIR / "staged"
MODELS_DIR = RUNTIME_DIR / "models"
SETTINGS_FILE = RUNTIME_DIR / "settings.json"
HISTORY_FILE = RUNTIME_DIR / "history.json"
ICO_PATH = ASSETS_DIR / "aura_docs.ico"

for _d in (RUNTIME_DIR, STAGED_DIR, MODELS_DIR, DEFAULT_OUTPUT_DIR, ASSETS_DIR):
    _d.mkdir(parents=True, exist_ok=True)
