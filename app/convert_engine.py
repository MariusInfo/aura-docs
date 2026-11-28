from __future__ import annotations

import base64
import html
import io
import zipfile
from pathlib import Path
from typing import Any

import pymupdf as fitz  # PyMuPDF
from docx import Document as DocxDocument
from PIL import Image, ImageOps

from .storage import format_bytes, sanitize_filename, unique_output_path

PAGE_SIZES_PT = {
    "a4_portrait": (595.28, 841.89),
    "a4_landscape": (841.89, 595.28),
    "letter": (612.0, 792.0),
}


def pdf_to_images_sync(
    pdf_path: Path,
    out_dir: Path,
    img_format: str = "png",  # "png" | "jpg" | "webp"
    dpi: int = 150,
    as_zip: bool = True,
    page_indices: list[int] | None = None,
) -> dict[str, Any]:
    fmt = img_format.lower().strip()
    if fmt == "jpeg":
        fmt = "jpg"
    if fmt not in ("png", "jpg", "webp"):
        fmt = "png"
    dpi = max(72, min(300, int(dpi or 150)))

    doc = fitz.open(str(pdf_path))
    try:
        total = len(doc)
        targets = [i for i in (page_indices or list(range(total))) if 0 <= i < total]
        if not targets:
            raise ValueError("Nu există pagini selectate pentru export imagini.")

        stem = sanitize_filename(pdf_path.stem)
        created: list[Path] = []
        dest_folder = out_dir if (as_zip or len(targets) == 1) else (out_dir / f"{stem} ({fmt.upper()} {dpi}dpi)")
        dest_folder.mkdir(parents=True, exist_ok=True)

        for idx in targets:
            page = doc[idx]
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            pil = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            fname = f"{stem}_p{idx + 1:03d}"
            out_img = unique_output_path(dest_folder, fname, f".{fmt}")
            if fmt == "jpg":
                pil.save(str(out_img), format="JPEG", quality=92, optimize=True)
            elif fmt == "webp":
                pil.save(str(out_img), format="WEBP", quality=90, method=4)
            else:
                pil.save(str(out_img), format="PNG", optimize=True)
            created.append(out_img)

        if as_zip and len(created) > 1:
            zip_path = unique_output_path(out_dir, f"{stem} ({fmt.upper()} {dpi}dpi)", ".zip")
            with zipfile.ZipFile(str(zip_path), "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for fp in created:
                    zf.write(str(fp), arcname=fp.name)
            for fp in created:
                fp.unlink(missing_ok=True)
            sz = zip_path.stat().st_size
            return {
                "file_path": str(zip_path),
                "file_name": zip_path.name,
                "image_count": len(created),
                "format": fmt.upper(),
                "dpi": dpi,
                "is_zip": True,
                "size_bytes": sz,
                "size_label": format_bytes(sz),
            }

        primary = created[0] if len(created) == 1 else dest_folder
        total_sz = sum(f.stat().st_size for f in created if f.exists())
        return {
            "file_path": str(primary),
            "file_name": primary.name,
            "image_count": len(created),
            "format": fmt.upper(),
            "dpi": dpi,
            "is_zip": False,
            "size_bytes": total_sz,
            "size_label": format_bytes(total_sz),
        }
    finally:
        doc.close()


def images_to_pdf_sync(
    image_paths: list[Path],
    out_dir: Path,
    page_size: str = "a4_portrait",  # "original" | "a4_portrait" | "a4_landscape" | "letter"
    margin_mm: float = 10.0,
    output_name: str = "Imagini in PDF",
) -> dict[str, Any]:
    valid = [p for p in image_paths if p.exists() and p.is_file()]
    if not valid:
        raise ValueError("Selectează cel puțin o imagine pentru conversie în PDF.")

    margin_pt = max(0.0, min(40.0, float(margin_mm or 0.0))) * 2.83465
    out_path = unique_output_path(out_dir, output_name or "Imagini in PDF", ".pdf")
    doc = fitz.open()
    try:
        for img_p in valid:
            pil = Image.open(str(img_p))
            pil = ImageOps.exif_transpose(pil)
            if pil.mode not in ("RGB", "L"):
                bg = Image.new("RGB", pil.size, (255, 255, 255))
                if pil.mode in ("RGBA", "LA"):
                    bg.paste(pil, mask=pil.split()[-1])
                    pil = bg
                else:
                    pil = pil.convert("RGB")
            img_w, img_h = pil.size
            buf = io.BytesIO()
            pil.save(buf, format="JPEG", quality=92, optimize=True)
            img_bytes = buf.getvalue()

            if page_size in PAGE_SIZES_PT:
                pw, ph = PAGE_SIZES_PT[page_size]
                page = doc.new_page(width=pw, height=ph)
                avail_w = max(20.0, pw - 2 * margin_pt)
                avail_h = max(20.0, ph - 2 * margin_pt)
                scale = min(avail_w / img_w, avail_h / img_h)
                draw_w = img_w * scale
                draw_h = img_h * scale
                x0 = (pw - draw_w) / 2.0
                y0 = (ph - draw_h) / 2.0
                rect = fitz.Rect(x0, y0, x0 + draw_w, y0 + draw_h)
                page.insert_image(rect, stream=img_bytes)
            else:
                # Fit page directly to image aspect ratio (72 DPI normalized max ~1200pt)
                scale = min(1.0, 1200.0 / max(img_w, img_h))
                pw = img_w * scale
                ph = img_h * scale
                page = doc.new_page(width=pw, height=ph)
                page.insert_image(fitz.Rect(0, 0, pw, ph), stream=img_bytes)

        doc.save(str(out_path), garbage=3, deflate=True)
    finally:
        doc.close()

    sz = out_path.stat().st_size
    return {
        "file_path": str(out_path),
        "file_name": out_path.name,
        "page_count": len(valid),
        "size_bytes": sz,
        "size_label": format_bytes(sz),
    }


def pdf_to_docx_sync(
    pdf_path: Path,
    out_dir: Path,
    output_name: str = "",
) -> dict[str, Any]:
    """Converts PDF -> editable Word (.docx) using pdf2docx with automatic clean fallback."""
    stem = output_name.strip() or pdf_path.stem
    out_path = unique_output_path(out_dir, stem, ".docx")
    used_engine = "pdf2docx"

    try:
        from pdf2docx import Converter

        cv = Converter(str(pdf_path))
        try:
            cv.convert(str(out_path))
        finally:
            cv.close()
    except Exception:
        # Clean fallback using PyMuPDF structured text -> python-docx
        used_engine = "pymupdf-fallback"
        word_doc = DocxDocument()
        pdf_doc = fitz.open(str(pdf_path))
        try:
            for idx, page in enumerate(pdf_doc):
                txt = (page.get_text("text") or "").strip()
                if idx > 0:
                    word_doc.add_page_break()
                for para in txt.split("\n\n"):
                    clean_p = para.strip()
                    if clean_p:
                        word_doc.add_paragraph(clean_p)
            word_doc.save(str(out_path))
        finally:
            pdf_doc.close()

    sz = out_path.stat().st_size
    return {
        "file_path": str(out_path),
        "file_name": out_path.name,
        "engine": used_engine,
        "size_bytes": sz,
        "size_label": format_bytes(sz),
    }


def _docx_to_html(docx_path: Path) -> str:
    doc = DocxDocument(str(docx_path))
    parts: list[str] = []

    # Map relationships to inline base64 images
    rel_images: dict[str, str] = {}
    for rid, rel in doc.part.rels.items():
        if "image" in (rel.reltype or ""):
            try:
                blob = rel.target_part.blob
                ctype = rel.target_part.content_type or "image/png"
                b64 = base64.b64encode(blob).decode("ascii")
                rel_images[rid] = f"data:{ctype};base64,{b64}"
            except Exception:
                pass

    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            p = Paragraph(child, doc)
            style_name = (p.style.name or "").lower() if p.style else ""
            run_html: list[str] = []

            # Check inline images inside runs
            for run in p.runs:
                for blip in run._element.xpath(".//*[local-name()='blip']"):
                    for k, v in blip.attrib.items():
                        if k.endswith("embed") and v in rel_images:
                            run_html.append(
                                f'<img src="{rel_images[v]}" style="max-width:100%;height:auto;margin:6px 0;" />'
                            )
                txt = html.escape(run.text or "")
                if not txt:
                    continue
                if run.bold:
                    txt = f"<strong>{txt}</strong>"
                if run.italic:
                    txt = f"<em>{txt}</em>"
                if run.underline:
                    txt = f"<u>{txt}</u>"
                run_html.append(txt)

            inner = "".join(run_html).strip()
            if not inner:
                parts.append('<p style="margin:4px 0;">&nbsp;</p>')
                continue

            if "heading 1" in style_name or "title" in style_name:
                parts.append(f"<h1>{inner}</h1>")
            elif "heading 2" in style_name:
                parts.append(f"<h2>{inner}</h2>")
            elif "heading 3" in style_name:
                parts.append(f"<h3>{inner}</h3>")
            elif "list" in style_name:
                parts.append(f'<p class="list-item">&bull; {inner}</p>')
            else:
                parts.append(f"<p>{inner}</p>")

        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            rows_html: list[str] = []
            for r_idx, row in enumerate(tbl.rows):
                tag = "th" if r_idx == 0 else "td"
                cells = "".join(f"<{tag}>{html.escape((c.text or '').strip())}</{tag}>" for c in row.cells)
                rows_html.append(f"<tr>{cells}</tr>")
            parts.append(f"<table>{''.join(rows_html)}</table>")

    body = "\n".join(parts) or "<p>(Document gol)</p>"
    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>
  body {{ font-family: "Segoe UI", Arial, sans-serif; font-size: 11pt; line-height: 1.5; color: #111827; }}
  h1 {{ font-size: 20pt; margin: 14px 0 8px; color: #0f172a; }}
  h2 {{ font-size: 15pt; margin: 12px 0 6px; color: #1e293b; }}
  h3 {{ font-size: 12.5pt; margin: 10px 0 4px; color: #334155; }}
  p {{ margin: 0 0 8px; }}
  p.list-item {{ padding-left: 14px; margin: 0 0 4px; }}
  table {{ width: 100%; border-collapse: collapse; margin: 10px 0; font-size: 10pt; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 6px 8px; text-align: left; }}
  th {{ background: #f1f5f9; font-weight: bold; }}
</style>
</head>
<body>{body}</body>
</html>"""


def docx_to_pdf_sync(
    docx_path: Path,
    out_dir: Path,
    output_name: str = "",
) -> dict[str, Any]:
    """
    Converts Word (.docx) -> PDF 100% offline using python-docx + PyMuPDF Story HTML renderer,
    preserving Romanian diacritics (Segoe UI / Arial), headings, bold/italic, tables, and images.
    """
    stem = output_name.strip() or docx_path.stem
    out_path = unique_output_path(out_dir, stem, ".pdf")

    html_content = _docx_to_html(docx_path)
    win_fonts = Path("C:/Windows/Fonts")
    archive = fitz.Archive(str(win_fonts)) if win_fonts.exists() else None
    story = fitz.Story(html=html_content, archive=archive) if archive else fitz.Story(html=html_content)

    mediabox = fitz.paper_rect("a4")
    where = mediabox + (48, 48, -48, -48)

    buf = io.BytesIO()
    writer = fitz.DocumentWriter(buf)
    page_count = 0
    try:
        more = 1
        while more:
            dev = writer.begin_page(mediabox)
            more, _ = story.place(where)
            story.draw(dev)
            writer.end_page()
            page_count += 1
            if page_count > 500:
                break
    finally:
        writer.close()
    out_path.write_bytes(buf.getvalue())

    sz = out_path.stat().st_size
    return {
        "file_path": str(out_path),
        "file_name": out_path.name,
        "page_count": page_count,
        "size_bytes": sz,
        "size_label": format_bytes(sz),
    }


def pdf_to_text_sync(
    pdf_path: Path,
    out_dir: Path,
    fmt: str = "txt",  # "txt" | "md"
    output_name: str = "",
) -> dict[str, Any]:
    ext = ".md" if fmt.lower() == "md" else ".txt"
    stem = output_name.strip() or pdf_path.stem
    out_path = unique_output_path(out_dir, stem, ext)

    doc = fitz.open(str(pdf_path))
    chunks: list[str] = []
    try:
        for idx, page in enumerate(doc, 1):
            txt = (page.get_text("text") or "").strip()
            if ext == ".md":
                chunks.append(f"## Pagina {idx}\n\n{txt}")
            else:
                chunks.append(f"--- Pagina {idx} ---\n{txt}")
    finally:
        doc.close()

    full_text = "\n\n".join(chunks).strip() + "\n"
    out_path.write_text(full_text, encoding="utf-8")
    sz = out_path.stat().st_size
    return {
        "file_path": str(out_path),
        "file_name": out_path.name,
        "char_count": len(full_text),
        "preview": full_text[:3000],
        "size_bytes": sz,
        "size_label": format_bytes(sz),
    }
