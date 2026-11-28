from __future__ import annotations

import gc
import io
from pathlib import Path
from typing import Any

import numpy as np
import pymupdf as fitz  # PyMuPDF
from docx import Document as DocxDocument
from PIL import Image, ImageOps

from .pdf_engine import parse_page_ranges
from .storage import format_bytes, sanitize_filename, unique_output_path

_OCR_CACHE: dict[str, Any] = {}


def unload_ocr_models() -> None:
    _OCR_CACHE.clear()
    gc.collect()


def _get_ocr_engine(lang: str = "latin"):
    key = (lang or "latin").lower().strip()
    if key in _OCR_CACHE:
        return _OCR_CACHE[key]

    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

    if key == "en":
        params = {
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.lang_type": LangRec.EN,
            "Rec.model_type": ModelType.MOBILE,
        }
        engine = RapidOCR(params=params)
    elif key == "cyrillic":
        params = {
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.lang_type": LangRec.CYRILLIC,
            "Rec.model_type": ModelType.MOBILE,
        }
        engine = RapidOCR(params=params)
    elif key == "multi":
        engine = RapidOCR()
    else:
        # "latin" (RO/EN/FR/DE/ES): PP-OCRv6 multilingual has superior Romanian diacritics (ă, â, î, ș, ț)
        engine = RapidOCR()

    # Keep cache lean (max 2 loaded models in RAM)
    if len(_OCR_CACHE) >= 2:
        _OCR_CACHE.clear()
    _OCR_CACHE[key] = engine
    return engine


def _run_ocr_on_pil(pil_img: Image.Image, lang: str = "latin") -> list[dict[str, Any]]:
    img = ImageOps.exif_transpose(pil_img)
    if img.mode != "RGB":
        img = img.convert("RGB")
    arr = np.array(img)
    engine = _get_ocr_engine(lang)
    res = engine(arr)

    txts = getattr(res, "txts", None) or ()
    scores = getattr(res, "scores", None) or ()
    boxes = getattr(res, "boxes", None)
    if boxes is None:
        boxes = []

    blocks: list[dict[str, Any]] = []
    for idx, txt in enumerate(txts):
        clean_t = str(txt or "").strip()
        if not clean_t:
            continue
        score = float(scores[idx]) if idx < len(scores) else 0.0
        box = boxes[idx].tolist() if idx < len(boxes) and hasattr(boxes[idx], "tolist") else (boxes[idx] if idx < len(boxes) else None)
        blocks.append({"text": clean_t, "score": round(score, 4), "box": box})
    return blocks


def _blocks_to_readable_text(blocks: list[dict[str, Any]]) -> str:
    if not blocks:
        return ""
    # Group blocks into visual lines using box vertical center proximity
    positioned: list[tuple[float, float, float, str]] = []
    for b in blocks:
        box = b.get("box")
        if box and len(box) >= 4:
            xs = [float(pt[0]) for pt in box]
            ys = [float(pt[1]) for pt in box]
            y_mid = (min(ys) + max(ys)) / 2.0
            h = max(8.0, max(ys) - min(ys))
            positioned.append((y_mid, min(xs), h, b["text"]))
        else:
            positioned.append((999999.0, 0.0, 14.0, b["text"]))

    positioned.sort(key=lambda item: (item[0], item[1]))
    lines: list[list[tuple[float, float, float, str]]] = []
    for item in positioned:
        if not lines:
            lines.append([item])
            continue
        last_line = lines[-1]
        ref_y = sum(x[0] for x in last_line) / len(last_line)
        ref_h = max(x[2] for x in last_line)
        if abs(item[0] - ref_y) <= max(10.0, ref_h * 0.55):
            last_line.append(item)
        else:
            lines.append([item])

    out_lines: list[str] = []
    for line in lines:
        line.sort(key=lambda x: x[1])
        out_lines.append(" ".join(x[3] for x in line))
    return "\n".join(out_lines)


def ocr_extract_sync(
    input_path: Path,
    lang: str = "latin",
    ranges_expr: str = "",
    dpi: int = 200,
) -> dict[str, Any]:
    if not input_path.exists() or not input_path.is_file():
        raise FileNotFoundError(f"Fișierul pentru OCR nu există: {input_path}")

    ext = input_path.suffix.lower()
    all_scores: list[float] = []
    total_blocks = 0

    if ext == ".pdf":
        doc = fitz.open(str(input_path))
        try:
            total = len(doc)
            if ranges_expr.strip().lower() in ("toate", "all"):
                target_pages = list(range(total))
            elif ranges_expr.strip():
                parsed = parse_page_ranges(ranges_expr, total)
                target_pages = [idx for grp in parsed for idx in grp]
            else:
                target_pages = list(range(min(total, 15)))

            if not target_pages:
                raise ValueError("Nicio pagină validă selectată pentru OCR.")

            page_texts: list[str] = []
            for p_idx in target_pages:
                page = doc[p_idx]
                pix = page.get_pixmap(dpi=dpi, alpha=False)
                pil = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                blocks = _run_ocr_on_pil(pil, lang=lang)
                total_blocks += len(blocks)
                all_scores.extend(b["score"] for b in blocks)
                p_txt = _blocks_to_readable_text(blocks)
                header = f"--- Pagina {p_idx + 1} ---"
                page_texts.append(f"{header}\n{p_txt}" if p_txt else f"{header}\n(Fără text detectat)")

            full_text = "\n\n".join(page_texts)
            pages_processed = len(target_pages)
        finally:
            doc.close()
    else:
        pil = Image.open(str(input_path))
        blocks = _run_ocr_on_pil(pil, lang=lang)
        total_blocks = len(blocks)
        all_scores.extend(b["score"] for b in blocks)
        full_text = _blocks_to_readable_text(blocks)
        pages_processed = 1

    avg_conf = round((sum(all_scores) / len(all_scores)) * 100.0, 1) if all_scores else 0.0
    words = len([w for w in full_text.split() if w.strip()])
    return {
        "text": full_text,
        "blocks_count": total_blocks,
        "word_count": words,
        "char_count": len(full_text),
        "avg_confidence": avg_conf,
        "pages_processed": pages_processed,
        "lang": lang,
    }


def make_searchable_pdf_sync(
    pdf_path: Path,
    out_dir: Path,
    lang: str = "latin",
    ranges_expr: str = "",
    output_name: str = "",
    dpi: int = 190,
) -> dict[str, Any]:
    """
    Runs local offline OCR on a scanned PDF and embeds an invisible (render_mode=3)
    selectable & searchable Unicode text layer directly over each page!
    """
    doc = fitz.open(str(pdf_path))
    win_font_path = Path("C:/Windows/Fonts/arial.ttf")
    use_ttf = win_font_path.exists()

    try:
        total = len(doc)
        if ranges_expr.strip() and ranges_expr.strip().lower() not in ("toate", "all"):
            parsed = parse_page_ranges(ranges_expr, total)
            target_pages = set(idx for grp in parsed for idx in grp)
        else:
            target_pages = set(range(total))

        scale = 72.0 / float(dpi)
        pages_done = 0
        blocks_added = 0

        for p_idx in range(total):
            if p_idx not in target_pages:
                continue
            page = doc[p_idx]
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            pil = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            blocks = _run_ocr_on_pil(pil, lang=lang)

            fontname = "helv"
            if use_ttf:
                try:
                    page.insert_font(fontname="aura_uni", fontfile=str(win_font_path))
                    fontname = "aura_uni"
                except Exception:
                    fontname = "helv"

            for b in blocks:
                box = b.get("box")
                txt = b.get("text") or ""
                if not box or len(box) < 4 or not txt:
                    continue
                xs = [float(pt[0]) * scale for pt in box]
                ys = [float(pt[1]) * scale for pt in box]
                x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
                box_h = max(6.0, y1 - y0)
                box_w = max(8.0, x1 - x0)
                fontsize = max(5.0, min(48.0, box_h * 0.82))
                try:
                    # render_mode=3 -> completely invisible overlay text, 100% selectable & searchable
                    page.insert_text(
                        fitz.Point(x0, y1 - box_h * 0.14),
                        txt,
                        fontsize=fontsize,
                        fontname=fontname,
                        render_mode=3,
                    )
                    blocks_added += 1
                except Exception:
                    continue
            pages_done += 1

        stem = output_name.strip() or f"{pdf_path.stem} (Searchable OCR)"
        out_path = unique_output_path(out_dir, stem, ".pdf")
        doc.save(str(out_path), garbage=4, deflate=True)
    finally:
        doc.close()

    sz = out_path.stat().st_size
    return {
        "file_path": str(out_path),
        "file_name": out_path.name,
        "pages_processed": pages_done,
        "blocks_added": blocks_added,
        "size_bytes": sz,
        "size_label": format_bytes(sz),
    }


def export_ocr_text_sync(
    text: str,
    out_dir: Path,
    fmt: str = "txt",  # "txt" | "docx"
    output_name: str = "Text OCR",
) -> dict[str, Any]:
    clean_text = text or ""
    stem = sanitize_filename(output_name or "Text OCR")
    fmt = fmt.lower().strip()

    if fmt == "docx":
        out_path = unique_output_path(out_dir, stem, ".docx")
        doc = DocxDocument()
        for block in clean_text.split("\n\n"):
            for line in block.split("\n"):
                doc.add_paragraph(line)
        doc.save(str(out_path))
    else:
        out_path = unique_output_path(out_dir, stem, ".txt")
        out_path.write_text(clean_text, encoding="utf-8")

    sz = out_path.stat().st_size
    return {
        "file_path": str(out_path),
        "file_name": out_path.name,
        "format": fmt.upper(),
        "size_bytes": sz,
        "size_label": format_bytes(sz),
    }
