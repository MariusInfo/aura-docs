from __future__ import annotations

import csv
import io
import json
import unicodedata
import zipfile
from pathlib import Path
from typing import Any

import pymupdf as fitz  # PyMuPDF
from openpyxl import Workbook
from PIL import Image

from .storage import format_bytes, sanitize_filename, unique_output_path


def search_pdf_text_sync(
    pdf_path: Path,
    query: str,
    max_hits: int = 250,
) -> dict[str, Any]:
    q = (query or "").strip()
    if not q:
        return {"query": "", "total_matches": 0, "pages": {}}

    doc = fitz.open(str(pdf_path))
    pages_hits: dict[str, list[dict[str, Any]]] = {}
    total_matches = 0
    try:
        for idx, page in enumerate(doc):
            rects = page.search_for(q, quads=False)
            if not rects:
                continue
            pw = max(1.0, float(page.rect.width))
            ph = max(1.0, float(page.rect.height))
            hit_list = []
            for r in rects:
                hit_list.append(
                    {
                        "x0": round(r.x0 / pw, 5),
                        "y0": round(r.y0 / ph, 5),
                        "x1": round(r.x1 / pw, 5),
                        "y1": round(r.y1 / ph, 5),
                    }
                )
                total_matches += 1
                if total_matches >= max_hits:
                    break
            pages_hits[str(idx)] = hit_list
            if total_matches >= max_hits:
                break
    finally:
        doc.close()

    return {
        "query": q,
        "total_matches": total_matches,
        "pages": pages_hits,
    }


def extract_pdf_page_text_sync(pdf_path: Path, page_index: int) -> str:
    doc = fitz.open(str(pdf_path))
    try:
        if page_index < 0 or page_index >= len(doc):
            return ""
        return unicodedata.normalize("NFKC", (doc[page_index].get_text("text") or "").strip())
    finally:
        doc.close()


def list_embedded_images_sync(pdf_path: Path) -> list[dict[str, Any]]:
    doc = fitz.open(str(pdf_path))
    items: list[dict[str, Any]] = []
    seen: set[int] = set()
    try:
        for p_idx, page in enumerate(doc):
            for img in page.get_images(full=True):
                xref = int(img[0])
                if xref in seen:
                    continue
                seen.add(xref)
                try:
                    info = doc.extract_image(xref)
                    raw = info.get("image") or b""
                    if not raw:
                        continue
                    w = int(info.get("width") or 0)
                    h = int(info.get("height") or 0)
                    if w < 16 or h < 16:
                        continue
                    ext = str(info.get("ext") or "png").lower()
                    items.append(
                        {
                            "xref": xref,
                            "page": p_idx + 1,
                            "width": w,
                            "height": h,
                            "ext": ext,
                            "size_bytes": len(raw),
                            "size_label": format_bytes(len(raw)),
                        }
                    )
                except Exception:
                    continue
    finally:
        doc.close()
    return items


def get_embedded_image_bytes_sync(pdf_path: Path, xref: int) -> tuple[bytes, str]:
    doc = fitz.open(str(pdf_path))
    try:
        info = doc.extract_image(int(xref))
        raw = info.get("image") or b""
        ext = str(info.get("ext") or "png").lower()
        if ext in ("jpg", "jpeg"):
            return raw, "image/jpeg"
        if ext == "png":
            return raw, "image/png"
        # Convert exotic PDF image formats (jp2, jbig2, etc.) to PNG for browser preview
        pil = Image.open(io.BytesIO(raw))
        buf = io.BytesIO()
        pil.save(buf, format="PNG")
        return buf.getvalue(), "image/png"
    finally:
        doc.close()


def export_embedded_images_sync(
    pdf_path: Path,
    out_dir: Path,
    xrefs: list[int] | None = None,
    as_zip: bool = True,
) -> dict[str, Any]:
    doc = fitz.open(str(pdf_path))
    stem = sanitize_filename(pdf_path.stem)
    saved_items: list[tuple[str, bytes]] = []
    seen: set[int] = set()
    target_set = set(xrefs) if xrefs else None

    try:
        counter = 1
        for p_idx, page in enumerate(doc):
            for img in page.get_images(full=True):
                xref = int(img[0])
                if xref in seen:
                    continue
                if target_set is not None and xref not in target_set:
                    continue
                seen.add(xref)
                try:
                    info = doc.extract_image(xref)
                    raw = info.get("image") or b""
                    if not raw:
                        continue
                    ext = str(info.get("ext") or "png").lower()
                    if ext not in ("png", "jpg", "jpeg", "webp"):
                        pil = Image.open(io.BytesIO(raw))
                        buf = io.BytesIO()
                        pil.save(buf, format="PNG")
                        raw = buf.getvalue()
                        ext = "png"
                    fname = f"{stem}_img{counter:03d}_p{p_idx + 1}.{ext}"
                    saved_items.append((fname, raw))
                    counter += 1
                except Exception:
                    continue
    finally:
        doc.close()

    if not saved_items:
        raise ValueError("Nu au fost găsite imagini de extras în acest PDF.")

    if len(saved_items) == 1:
        fname, raw = saved_items[0]
        p = Path(fname)
        out_p = unique_output_path(out_dir, p.stem, p.suffix)
        out_p.write_bytes(raw)
        sz = out_p.stat().st_size
        return {
            "file_path": str(out_p),
            "file_name": out_p.name,
            "count": 1,
            "size_bytes": sz,
            "size_label": format_bytes(sz),
        }

    if as_zip:
        zip_path = unique_output_path(out_dir, f"{stem} - Imagini Extrase", ".zip")
        with zipfile.ZipFile(str(zip_path), "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fname, raw in saved_items:
                zf.writestr(fname, raw)
        sz = zip_path.stat().st_size
        return {
            "file_path": str(zip_path),
            "file_name": zip_path.name,
            "count": len(saved_items),
            "size_bytes": sz,
            "size_label": format_bytes(sz),
        }

    folder = out_dir / f"{stem} - Imagini Extrase"
    folder.mkdir(parents=True, exist_ok=True)
    total_sz = 0
    for fname, raw in saved_items:
        dest = folder / fname
        dest.write_bytes(raw)
        total_sz += len(raw)
    return {
        "file_path": str(folder),
        "file_name": folder.name,
        "count": len(saved_items),
        "size_bytes": total_sz,
        "size_label": format_bytes(total_sz),
    }


def extract_tables_sync(pdf_path: Path, max_pages: int = 80) -> list[dict[str, Any]]:
    doc = fitz.open(str(pdf_path))
    tables_out: list[dict[str, Any]] = []
    try:
        limit = min(len(doc), max_pages)
        t_counter = 1
        for p_idx in range(limit):
            page = doc[p_idx]
            try:
                finder = page.find_tables()
                found = list(finder.tables) if finder else []
            except Exception:
                found = []
            for tbl in found:
                raw_rows = tbl.extract() or []
                cleaned_rows = [
                    [("" if cell is None else str(cell).replace("\n", " ").strip()) for cell in row]
                    for row in raw_rows
                ]
                # Filter empty noise rows
                cleaned_rows = [r for r in cleaned_rows if any(c for c in r)]
                if len(cleaned_rows) < 2:
                    continue
                cols = max(len(r) for r in cleaned_rows)
                norm_rows = [r + [""] * (cols - len(r)) for r in cleaned_rows]
                tables_out.append(
                    {
                        "id": f"tbl_{t_counter}",
                        "index": t_counter,
                        "page": p_idx + 1,
                        "rows_count": len(norm_rows),
                        "cols_count": cols,
                        "rows": norm_rows,
                    }
                )
                t_counter += 1
    finally:
        doc.close()
    return tables_out


def export_tables_sync(
    pdf_path: Path,
    out_dir: Path,
    fmt: str = "xlsx",  # "xlsx" | "csv" | "json"
    table_index: int | None = None,
) -> dict[str, Any]:
    tables = extract_tables_sync(pdf_path)
    if not tables:
        raise ValueError("Nu au fost detectate tabele structurate în acest PDF.")

    selected = [t for t in tables if t["index"] == table_index] if table_index else tables
    if not selected:
        selected = tables

    stem = sanitize_filename(pdf_path.stem)
    fmt = fmt.lower().strip()

    if fmt == "json":
        out_path = unique_output_path(out_dir, f"{stem} - Tabele", ".json")
        out_path.write_text(json.dumps(selected, indent=2, ensure_ascii=False), encoding="utf-8")
    elif fmt == "csv":
        out_path = unique_output_path(out_dir, f"{stem} - Tabele", ".csv")
        # UTF-8 with BOM so Microsoft Excel opens Romanian diacritics cleanly
        with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            for idx, t in enumerate(selected):
                if idx > 0:
                    writer.writerow([])
                if len(selected) > 1:
                    writer.writerow([f"=== Tabel #{t['index']} (Pagina {t['page']}) ==="])
                for row in t["rows"]:
                    writer.writerow(row)
    else:
        out_path = unique_output_path(out_dir, f"{stem} - Tabele", ".xlsx")
        wb = Workbook()
        # Remove default empty sheet
        wb.remove(wb.active)
        for t in selected:
            ws = wb.create_sheet(title=f"Tabel_{t['index']}_P{t['page']}"[:31])
            for row in t["rows"]:
                ws.append(row)
        wb.save(str(out_path))

    sz = out_path.stat().st_size
    return {
        "file_path": str(out_path),
        "file_name": out_path.name,
        "tables_count": len(selected),
        "format": fmt.upper(),
        "size_bytes": sz,
        "size_label": format_bytes(sz),
    }


def update_pdf_metadata_sync(
    pdf_path: Path,
    metadata: dict[str, Any],
    out_dir: Path,
    sanitize_all: bool = False,
    output_name: str = "",
) -> dict[str, Any]:
    doc = fitz.open(str(pdf_path))
    try:
        if sanitize_all:
            doc.set_metadata(
                {
                    "title": "",
                    "author": "",
                    "subject": "",
                    "keywords": "",
                    "creator": "",
                    "producer": "",
                    "creationDate": "",
                    "modDate": "",
                }
            )
            try:
                doc.del_xml_metadata()
            except Exception:
                pass
            suffix = "Curățat"
        else:
            existing = doc.metadata or {}
            clean_meta = {
                "title": str(metadata.get("title", existing.get("title") or "")),
                "author": str(metadata.get("author", existing.get("author") or "")),
                "subject": str(metadata.get("subject", existing.get("subject") or "")),
                "keywords": str(metadata.get("keywords", existing.get("keywords") or "")),
                "creator": str(metadata.get("creator", existing.get("creator") or "Aura Docs Pro")),
                "producer": str(metadata.get("producer", existing.get("producer") or "Aura Docs Pro")),
            }
            doc.set_metadata(clean_meta)
            suffix = "Metadate"

        stem = output_name.strip() or f"{pdf_path.stem} ({suffix})"
        out_path = unique_output_path(out_dir, stem, ".pdf")
        doc.save(str(out_path), garbage=4, deflate=True)
        saved_meta = dict(doc.metadata or {})
    finally:
        doc.close()

    sz = out_path.stat().st_size
    return {
        "file_path": str(out_path),
        "file_name": out_path.name,
        "metadata": saved_meta,
        "sanitized": sanitize_all,
        "size_bytes": sz,
        "size_label": format_bytes(sz),
    }
