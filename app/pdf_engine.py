from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from typing import Any

import pymupdf as fitz  # PyMuPDF
from PIL import Image

from .storage import format_bytes, sanitize_filename, unique_output_path


def inspect_pdf_sync(pdf_path: Path) -> dict[str, Any]:
    if not pdf_path.exists() or not pdf_path.is_file():
        raise FileNotFoundError(f"Fișierul nu există: {pdf_path}")

    doc = fitz.open(str(pdf_path))
    try:
        pages_meta: list[dict[str, Any]] = []
        total_images = 0
        total_chars = 0
        for idx, page in enumerate(doc):
            rect = page.rect
            img_count = len(page.get_images(full=False))
            total_images += img_count
            if idx < 25:
                total_chars += len((page.get_text("text") or "").strip())
            pages_meta.append(
                {
                    "index": idx,
                    "number": idx + 1,
                    "width": round(rect.width, 1),
                    "height": round(rect.height, 1),
                    "rotation": int(page.rotation or 0),
                    "images": img_count,
                }
            )

        raw_meta = doc.metadata or {}
        size_bytes = pdf_path.stat().st_size
        return {
            "path": str(pdf_path),
            "file_name": pdf_path.name,
            "stem": pdf_path.stem,
            "page_count": len(doc),
            "size_bytes": size_bytes,
            "size_label": format_bytes(size_bytes),
            "is_encrypted": bool(doc.is_encrypted),
            "needs_pass": bool(doc.needs_pass),
            "is_probably_scanned": len(doc) > 0 and total_chars < 35 and total_images > 0,
            "total_images": total_images,
            "metadata": {
                "title": raw_meta.get("title") or "",
                "author": raw_meta.get("author") or "",
                "subject": raw_meta.get("subject") or "",
                "keywords": raw_meta.get("keywords") or "",
                "creator": raw_meta.get("creator") or "",
                "producer": raw_meta.get("producer") or "",
                "creationDate": raw_meta.get("creationDate") or "",
                "modDate": raw_meta.get("modDate") or "",
            },
            "pages": pages_meta,
        }
    finally:
        doc.close()


def render_pdf_page_bytes_sync(
    pdf_path: Path,
    page_index: int,
    dpi: int = 110,
    fmt: str = "jpeg",
    quality: int = 84,
) -> tuple[bytes, str]:
    dpi = max(48, min(300, int(dpi)))
    doc = fitz.open(str(pdf_path))
    try:
        if page_index < 0 or page_index >= len(doc):
            raise IndexError("Index pagină invalid.")
        page = doc[page_index]
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        if fmt.lower() == "png":
            return pix.tobytes("png"), "image/png"
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=max(50, min(95, quality)), optimize=True)
        return buf.getvalue(), "image/jpeg"
    finally:
        doc.close()


def merge_pdfs_sync(
    pdf_paths: list[Path],
    out_dir: Path,
    output_name: str = "Merged Document",
) -> dict[str, Any]:
    valid = [p for p in pdf_paths if p.exists() and p.is_file()]
    if len(valid) < 2:
        raise ValueError("Adaugă cel puțin 2 fișiere PDF pentru unire (Merge).")

    out_path = unique_output_path(out_dir, output_name or "Merged Document", ".pdf")
    merged = fitz.open()
    total_pages = 0
    try:
        for src_p in valid:
            src_doc = fitz.open(str(src_p))
            try:
                merged.insert_pdf(src_doc)
                total_pages += len(src_doc)
            finally:
                src_doc.close()
        merged.save(str(out_path), garbage=3, deflate=True)
    finally:
        merged.close()

    sz = out_path.stat().st_size
    return {
        "file_path": str(out_path),
        "file_name": out_path.name,
        "page_count": total_pages,
        "source_count": len(valid),
        "size_bytes": sz,
        "size_label": format_bytes(sz),
    }


def parse_page_ranges(range_expr: str, max_pages: int) -> list[list[int]]:
    """
    Parses expressions like '1-3, 5, 7-9' into groups of 0-based page indices.
    Groups are separated by commas or semicolons.
    """
    groups: list[list[int]] = []
    tokens = [t.strip() for t in re.split(r"[,;]+", range_expr or "") if t.strip()]
    for tok in tokens:
        if "-" in tok:
            parts = tok.split("-", 1)
            a = int(parts[0].strip()) if parts[0].strip().isdigit() else 1
            b = int(parts[1].strip()) if parts[1].strip().isdigit() else max_pages
            a = max(1, min(max_pages, a))
            b = max(1, min(max_pages, b))
            if a <= b:
                groups.append(list(range(a - 1, b)))
            else:
                groups.append(list(range(a - 1, b - 2, -1)))
        elif tok.isdigit():
            p = max(1, min(max_pages, int(tok)))
            groups.append([p - 1])
    return [g for g in groups if g]


def split_pdf_sync(
    pdf_path: Path,
    out_dir: Path,
    mode: str = "ranges",  # "ranges" | "every_n" | "all_single" | "extract_one"
    ranges_expr: str = "",
    every_n: int = 1,
    as_zip: bool = False,
    output_prefix: str = "",
) -> dict[str, Any]:
    doc = fitz.open(str(pdf_path))
    try:
        total = len(doc)
        if total == 0:
            raise ValueError("PDF-ul nu conține pagini.")

        prefix = sanitize_filename(output_prefix or pdf_path.stem)
        groups: list[tuple[str, list[int]]] = []

        if mode == "extract_one":
            parsed = parse_page_ranges(ranges_expr, total)
            flat = [idx for grp in parsed for idx in grp]
            if not flat:
                raise ValueError("Specifică cel puțin o pagină sau un interval valid (ex: 1-3, 5).")
            groups = [(f"{prefix} - Extras", flat)]
        elif mode == "every_n":
            step = max(1, min(total, int(every_n or 1)))
            for start in range(0, total, step):
                end = min(total, start + step)
                groups.append((f"{prefix} - Pag {start + 1}-{end}", list(range(start, end))))
        elif mode == "all_single":
            for i in range(total):
                groups.append((f"{prefix} - Pagina {i + 1:02d}", [i]))
        else:
            parsed = parse_page_ranges(ranges_expr, total)
            if not parsed:
                raise ValueError("Introdu intervale valide, ex: 1-3, 4-6, 8.")
            for idx, grp in enumerate(parsed, 1):
                label = f"{grp[0] + 1}" if len(grp) == 1 else f"{grp[0] + 1}-{grp[-1] + 1}"
                groups.append((f"{prefix} - Partea {idx} (p.{label})", grp))

        created_files: list[Path] = []
        target_dir = out_dir
        if len(groups) > 1 and not as_zip:
            target_dir = out_dir / sanitize_filename(f"{prefix} (Split)")
            target_dir.mkdir(parents=True, exist_ok=True)

        for name, idxs in groups:
            sub = fitz.open()
            try:
                for pi in idxs:
                    sub.insert_pdf(doc, from_page=pi, to_page=pi)
                out_p = unique_output_path(target_dir, name, ".pdf")
                sub.save(str(out_p), garbage=3, deflate=True)
                created_files.append(out_p)
            finally:
                sub.close()

        if as_zip and len(created_files) > 1:
            zip_path = unique_output_path(out_dir, f"{prefix} - Split", ".zip")
            with zipfile.ZipFile(str(zip_path), "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for fp in created_files:
                    zf.write(str(fp), arcname=fp.name)
            for fp in created_files:
                fp.unlink(missing_ok=True)
            sz = zip_path.stat().st_size
            return {
                "file_path": str(zip_path),
                "file_name": zip_path.name,
                "parts_count": len(groups),
                "is_zip": True,
                "size_bytes": sz,
                "size_label": format_bytes(sz),
            }

        primary = created_files[0] if len(created_files) == 1 else target_dir
        total_sz = sum(f.stat().st_size for f in created_files if f.exists())
        return {
            "file_path": str(primary),
            "file_name": primary.name,
            "files": [str(f) for f in created_files],
            "parts_count": len(created_files),
            "is_zip": False,
            "size_bytes": total_sz,
            "size_label": format_bytes(total_sz),
        }
    finally:
        doc.close()


def organize_pdf_pages_sync(
    pdf_path: Path,
    operations: list[dict[str, Any]],
    out_dir: Path,
    output_name: str = "",
) -> dict[str, Any]:
    """
    Rebuilds PDF from ordered page specs:
    operations = [{"index": 0, "rotation": 90}, {"index": 2, "rotation": 0}, ...]
    Supports reordering, rotating, duplicating, and deleting pages in one lossless pass!
    """
    if not operations:
        raise ValueError("Nu poți salva un document fără nicio pagină.")

    src = fitz.open(str(pdf_path))
    dst = fitz.open()
    try:
        total = len(src)
        for op in operations:
            idx = int(op.get("index", 0))
            if idx < 0 or idx >= total:
                continue
            dst.insert_pdf(src, from_page=idx, to_page=idx)
            extra_rot = int(op.get("rotation", 0)) % 360
            new_page = dst[-1]
            # operations rotation is absolute target rotation
            new_page.set_rotation(extra_rot)

        if len(dst) == 0:
            raise ValueError("Nicio pagină validă nu a fost inclusă.")

        stem = output_name.strip() or f"{pdf_path.stem} (Editat)"
        out_path = unique_output_path(out_dir, stem, ".pdf")
        dst.save(str(out_path), garbage=4, deflate=True)
        sz = out_path.stat().st_size
        return {
            "file_path": str(out_path),
            "file_name": out_path.name,
            "page_count": len(dst),
            "size_bytes": sz,
            "size_label": format_bytes(sz),
        }
    finally:
        dst.close()
        src.close()


def compress_pdf_sync(
    pdf_path: Path,
    out_dir: Path,
    level: str = "balanced",  # "smart" | "balanced" | "extreme"
    output_name: str = "",
) -> dict[str, Any]:
    """
    Real offline PDF compression:
    - smart: lossless stream/font/object compaction + gentle re-encoding of huge raw images
    - balanced: downsamples images > 1600px, JPEG quality 74, strips redundant objects
    - extreme: downsamples images > 1100px, JPEG quality 52, aggressive stream compaction
    """
    orig_size = pdf_path.stat().st_size
    presets = {
        "smart": {"max_dim": 2400, "jpeg_q": 86, "min_bytes": 180_000},
        "balanced": {"max_dim": 1550, "jpeg_q": 72, "min_bytes": 45_000},
        "extreme": {"max_dim": 1050, "jpeg_q": 50, "min_bytes": 18_000},
    }
    cfg = presets.get(level, presets["balanced"])

    doc = fitz.open(str(pdf_path))
    recompressed_images = 0
    try:
        seen_xrefs: set[int] = set()
        for page in doc:
            for img_info in page.get_images(full=True):
                xref = img_info[0]
                smask = img_info[1]
                if xref in seen_xrefs or smask:
                    # Skip alpha-masked images to preserve transparency cleanly
                    continue
                seen_xrefs.add(xref)
                try:
                    extracted = doc.extract_image(xref)
                    raw = extracted.get("image") or b""
                    if len(raw) < cfg["min_bytes"]:
                        continue
                    pil = Image.open(io.BytesIO(raw))
                    if pil.mode in ("RGBA", "LA", "P") and "transparency" in pil.info:
                        continue
                    if pil.mode not in ("RGB", "L"):
                        pil = pil.convert("RGB")

                    w, h = pil.size
                    max_side = max(w, h)
                    if max_side > cfg["max_dim"]:
                        scale = cfg["max_dim"] / float(max_side)
                        pil = pil.resize(
                            (max(1, int(w * scale)), max(1, int(h * scale))),
                            Image.Resampling.LANCZOS,
                        )

                    out_buf = io.BytesIO()
                    pil.save(out_buf, format="JPEG", quality=cfg["jpeg_q"], optimize=True, progressive=True)
                    new_bytes = out_buf.getvalue()
                    if len(new_bytes) < len(raw) * 0.90:
                        page.replace_image(xref, stream=new_bytes)
                        recompressed_images += 1
                except Exception:
                    continue

        stem = output_name.strip() or f"{pdf_path.stem} (Comprimat)"
        out_path = unique_output_path(out_dir, stem, ".pdf")
        doc.save(
            str(out_path),
            garbage=4,
            deflate=True,
            deflate_images=True,
            deflate_fonts=True,
            clean=True,
        )
    finally:
        doc.close()

    new_size = out_path.stat().st_size
    saved_bytes = max(0, orig_size - new_size)
    ratio_pct = round((saved_bytes / orig_size) * 100.0, 1) if orig_size > 0 else 0.0
    return {
        "file_path": str(out_path),
        "file_name": out_path.name,
        "level": level,
        "original_bytes": orig_size,
        "original_label": format_bytes(orig_size),
        "new_bytes": new_size,
        "new_label": format_bytes(new_size),
        "saved_bytes": saved_bytes,
        "saved_label": format_bytes(saved_bytes),
        "saved_pct": ratio_pct,
        "recompressed_images": recompressed_images,
    }
