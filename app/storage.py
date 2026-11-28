from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from .paths import DEFAULT_OUTPUT_DIR, HISTORY_FILE, ICO_PATH, SETTINGS_FILE


def sanitize_filename(name: str, default: str = "document") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name or "")
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip().rstrip(".")
    return cleaned[:150] or default


def unique_output_path(out_dir: Path, stem: str, ext: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = ext if ext.startswith(".") else f".{ext}"
    safe_stem = sanitize_filename(stem)
    candidate = out_dir / f"{safe_stem}{ext}"
    idx = 2
    while candidate.exists():
        candidate = out_dir / f"{safe_stem} ({idx}){ext}"
        idx += 1
    return candidate


def format_bytes(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.2f} MB"


def load_settings() -> dict[str, Any]:
    DEFAULT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    defaults: dict[str, Any] = {
        "output_dir": str(DEFAULT_OUTPUT_DIR),
        "theme": "dark",
        "ocr_lang": "latin",
        "default_dpi": 150,
        "default_compress_level": "balanced",
        "open_folder_after_export": False,
        "auto_add_history": True,
    }
    if SETTINGS_FILE.exists():
        try:
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                defaults.update(saved)
        except Exception:
            pass
    Path(defaults["output_dir"]).mkdir(parents=True, exist_ok=True)
    return defaults


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    current = load_settings()
    current.update({k: v for k, v in updates.items() if v is not None})
    Path(current["output_dir"]).mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")
    return current


def load_history() -> list[dict[str, Any]]:
    if not HISTORY_FILE.exists():
        return []
    try:
        items = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            return []
        valid = []
        for it in items:
            fp = it.get("file_path") or ""
            if fp and Path(fp).exists():
                it["exists"] = True
                valid.append(it)
        if len(valid) != len(items):
            HISTORY_FILE.write_text(json.dumps(valid[:200], indent=2, ensure_ascii=False), encoding="utf-8")
        return valid[:200]
    except Exception:
        return []


def append_history(
    *,
    title: str,
    action: str,
    file_path: Path,
    detail: str = "",
    file_type: str = "",
) -> dict[str, Any]:
    size_bytes = file_path.stat().st_size if file_path.exists() and file_path.is_file() else 0
    entry = {
        "id": f"doc_{int(time.time() * 1000)}_{abs(hash(str(file_path))) % 10000}",
        "title": title or file_path.stem,
        "action": action,
        "detail": detail,
        "file_path": str(file_path),
        "file_name": file_path.name,
        "file_type": (file_type or file_path.suffix.lstrip(".")).upper() or "FOLDER",
        "size_bytes": size_bytes,
        "size_label": format_bytes(size_bytes) if size_bytes else "Folder",
        "timestamp": time.time(),
        "exists": True,
    }
    items = load_history()
    items = [it for it in items if it.get("file_path") != entry["file_path"]]
    items.insert(0, entry)
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(json.dumps(items[:200], indent=2, ensure_ascii=False), encoding="utf-8")
    return entry


def remove_history_entry(file_path: str) -> list[dict[str, Any]]:
    norm = str(Path(file_path)).lower()
    items = [it for it in load_history() if str(Path(it.get("file_path", ""))).lower() != norm]
    HISTORY_FILE.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    return items


def clear_history() -> None:
    if HISTORY_FILE.exists():
        HISTORY_FILE.unlink(missing_ok=True)


def ensure_app_icon() -> Path:
    """Generates a crisp multi-size Aura Docs .ico icon if not yet created."""
    if ICO_PATH.exists() and ICO_PATH.stat().st_size > 1000:
        return ICO_PATH

    ICO_PATH.parent.mkdir(parents=True, exist_ok=True)
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded indigo-violet gradient tile
    for y in range(size):
        t = y / (size - 1)
        r = int(79 + (124 - 79) * t)
        g = int(70 + (58 - 70) * t)
        b = int(229 + (237 - 229) * t)
        draw.line([(0, y), (size, y)], fill=(r, g, b, 255))

    mask = Image.new("L", (size, size), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle([12, 12, size - 12, size - 12], radius=56, fill=255)
    img.putalpha(mask)

    # Crisp stylized document silhouette inside
    draw = ImageDraw.Draw(img)
    doc_pts = [
        (74, 52),
        (146, 52),
        (184, 90),
        (184, 204),
        (74, 204),
    ]
    draw.polygon(doc_pts, fill=(248, 250, 252, 245))
    # Folded corner
    draw.polygon([(146, 52), (184, 90), (146, 90)], fill=(199, 210, 254, 255))
    # Accent text lines on document
    draw.rounded_rectangle([94, 112, 164, 124], radius=6, fill=(99, 102, 241, 255))
    draw.rounded_rectangle([94, 138, 164, 150], radius=6, fill=(139, 92, 246, 220))
    draw.rounded_rectangle([94, 164, 140, 176], radius=6, fill=(56, 189, 248, 235))

    img.save(
        str(ICO_PATH),
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    return ICO_PATH
