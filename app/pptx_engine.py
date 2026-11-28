from __future__ import annotations

import html
import io
from pathlib import Path
from typing import Any

import pymupdf as fitz  # PyMuPDF
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.util import Emu, Pt

from .storage import format_bytes, unique_output_path

EMU_PER_PT = 12700.0
MAX_PPTX_PT = 3960.0  # PowerPoint max slide dimension is 56 inches = 4032 pt


def _int_color_to_rgb(c: int) -> tuple[int, int, int]:
    r = (c >> 16) & 255
    g = (c >> 8) & 255
    b = c & 255
    return r, g, b


def pdf_to_pptx_sync(
    pdf_path: Path,
    out_dir: Path,
    mode: str = "editable",  # "editable" | "visual"
    dpi: int = 180,
    output_name: str = "",
) -> dict[str, Any]:
    """
    Converts PDF -> PowerPoint (.pptx) 100% offline:
    - 'editable': Preserves background graphics/images cleanly (removing text glyphs from the
      background render so text isn't doubled) and places real editable PowerPoint text boxes
      with matching font sizes, colors, bold/italic, and Romanian diacritics.
    - 'visual': High-DPI 1:1 visual slides (100% pixel-identical layout).
    """
    if not pdf_path.exists() or not pdf_path.is_file():
        raise FileNotFoundError(f"Fișierul PDF nu există: {pdf_path}")

    doc = fitz.open(str(pdf_path))
    if len(doc) == 0:
        doc.close()
        raise ValueError("PDF-ul nu conține pagini.")

    prs = Presentation()
    blank_layout = prs.slide_layouts[6]

    try:
        first_rect = doc[0].rect
        base_w = max(200.0, float(first_rect.width))
        base_h = max(200.0, float(first_rect.height))
        slide_scale = min(1.0, MAX_PPTX_PT / max(base_w, base_h))
        prs.slide_width = Pt(base_w * slide_scale)
        prs.slide_height = Pt(base_h * slide_scale)

        slide_w_pt = base_w * slide_scale
        slide_h_pt = base_h * slide_scale
        dpi = max(110, min(260, int(dpi or 180)))

        editable_boxes_total = 0

        for p_idx, page in enumerate(doc):
            slide = prs.slides.add_slide(blank_layout)
            pw = max(1.0, float(page.rect.width))
            ph = max(1.0, float(page.rect.height))
            sx = slide_w_pt / pw
            sy = slide_h_pt / ph

            if mode == "visual":
                pix = page.get_pixmap(dpi=dpi, alpha=False)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=91, optimize=True)
                buf.seek(0)
                slide.shapes.add_picture(buf, Pt(0), Pt(0), width=Pt(slide_w_pt), height=Pt(slide_h_pt))
                continue

            # Editable mode:
            # 1. Extract structured text blocks before stripping text from background
            text_dict = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
            blocks = [b for b in (text_dict.get("blocks") or []) if b.get("type") == 0]

            # 2. Render clean graphic/image background WITHOUT text glyphs so text isn't duplicated
            has_visuals = bool(page.get_images(full=False)) or len(page.get_drawings()) > 0
            if has_visuals:
                bg_doc = fitz.open()
                try:
                    bg_doc.insert_pdf(doc, from_page=p_idx, to_page=p_idx)
                    bg_page = bg_doc[0]
                    for b in blocks:
                        bbox = fitz.Rect(b["bbox"])
                        bg_page.add_redact_annot(bbox, fill=False)
                    bg_page.apply_redactions(
                        images=fitz.PDF_REDACT_IMAGE_NONE,
                        graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                    )
                    pix = bg_page.get_pixmap(dpi=max(130, dpi), alpha=False)
                    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    buf = io.BytesIO()
                    img.save(buf, format="JPEG", quality=88, optimize=True)
                    buf.seek(0)
                    slide.shapes.add_picture(buf, Pt(0), Pt(0), width=Pt(slide_w_pt), height=Pt(slide_h_pt))
                except Exception:
                    pass
                finally:
                    bg_doc.close()

            # 3. Place native editable PowerPoint text boxes
            for b in blocks:
                lines = b.get("lines") or []
                if not lines:
                    continue
                x0, y0, x1, y1 = b["bbox"]
                bw = max(24.0, (x1 - x0) * sx + 8.0)
                bh = max(14.0, (y1 - y0) * sy + 4.0)
                left = max(0.0, min(slide_w_pt - 12.0, x0 * sx))
                top = max(0.0, min(slide_h_pt - 12.0, y0 * sy))

                tb = slide.shapes.add_textbox(Pt(left), Pt(top), Pt(bw), Pt(bh))
                tf = tb.text_frame
                tf.word_wrap = True
                tf.margin_left = Pt(1)
                tf.margin_right = Pt(1)
                tf.margin_top = Pt(0)
                tf.margin_bottom = Pt(0)

                first_para = True
                for ln in lines:
                    spans = [s for s in (ln.get("spans") or []) if (s.get("text") or "").strip()]
                    if not spans:
                        continue
                    p = tf.paragraphs[0] if first_para else tf.add_paragraph()
                    first_para = False
                    p.space_after = Pt(1)
                    for sp in spans:
                        txt = sp.get("text") or ""
                        if not txt:
                            continue
                        run = p.add_run()
                        run.text = txt
                        fsize = max(7.0, min(96.0, float(sp.get("size") or 11.0) * sy))
                        run.font.size = Pt(round(fsize, 1))
                        flags = int(sp.get("flags") or 0)
                        fname_low = str(sp.get("font") or "").lower()
                        run.font.bold = bool((flags & 16) or "bold" in fname_low or "black" in fname_low)
                        run.font.italic = bool((flags & 2) or "italic" in fname_low or "oblique" in fname_low)
                        r, g, bl = _int_color_to_rgb(int(sp.get("color") or 0))
                        run.font.color.rgb = RGBColor(r, g, bl)
                        run.font.name = "Segoe UI"
                editable_boxes_total += 1

        stem = output_name.strip() or pdf_path.stem
        out_path = unique_output_path(out_dir, stem, ".pptx")
        prs.save(str(out_path))
        slide_count = len(prs.slides)
    finally:
        doc.close()

    sz = out_path.stat().st_size
    return {
        "file_path": str(out_path),
        "file_name": out_path.name,
        "slide_count": slide_count,
        "mode": mode,
        "editable_boxes": editable_boxes_total,
        "size_bytes": sz,
        "size_label": format_bytes(sz),
    }


def _extract_pptx_rgb(color_format) -> tuple[float, float, float] | None:
    try:
        if color_format is None:
            return None
        rgb = getattr(color_format, "rgb", None)
        if rgb is not None:
            return (rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
    except Exception:
        pass
    return None


def _extract_pptx_hex(color_format, default: str = "#111827") -> str:
    try:
        if color_format is not None:
            rgb = getattr(color_format, "rgb", None)
            if rgb is not None:
                return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"
    except Exception:
        pass
    return default


def _text_frame_to_html(tf, default_hex: str = "#0f172a") -> str:
    paras_html: list[str] = []
    for para in tf.paragraphs:
        align_map = {
            PP_ALIGN.CENTER: "center",
            PP_ALIGN.RIGHT: "right",
            PP_ALIGN.JUSTIFY: "justify",
        }
        align_css = align_map.get(para.alignment, "left")
        lvl = int(para.level or 0)
        pad_left = lvl * 14

        runs_parts: list[str] = []
        if para.runs:
            for run in para.runs:
                raw_t = run.text or ""
                if not raw_t:
                    continue
                esc = html.escape(raw_t).replace("\n", "<br/>")
                styles: list[str] = []
                if run.font.size:
                    styles.append(f"font-size:{round(run.font.size.pt, 1)}pt")
                c_hex = _extract_pptx_hex(run.font.color, "")
                if c_hex:
                    styles.append(f"color:{c_hex}")
                if run.font.bold:
                    esc = f"<b>{esc}</b>"
                if run.font.italic:
                    esc = f"<i>{esc}</i>"
                if run.font.underline:
                    esc = f"<u>{esc}</u>"
                if styles:
                    esc = f'<span style="{";".join(styles)}">{esc}</span>'
                runs_parts.append(esc)
        elif para.text:
            runs_parts.append(html.escape(para.text))

        inner = "".join(runs_parts).strip()
        if not inner:
            paras_html.append('<div style="height:6pt"></div>')
            continue

        bullet = "&bull; " if lvl > 0 else ""
        paras_html.append(
            f'<div style="text-align:{align_css};padding-left:{pad_left}pt;margin-bottom:4pt;color:{default_hex};">{bullet}{inner}</div>'
        )
    return "".join(paras_html)


def _render_pptx_shape_on_page(
    page: fitz.Page,
    shape,
    archive: fitz.Archive | None,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
) -> None:
    left = offset_x + (float(shape.left or 0) / EMU_PER_PT)
    top = offset_y + (float(shape.top or 0) / EMU_PER_PT)
    width = max(1.0, float(shape.width or 0) / EMU_PER_PT)
    height = max(1.0, float(shape.height or 0) / EMU_PER_PT)
    rect = fitz.Rect(left, top, left + width, top + height)

    # Group shape recursion
    if hasattr(shape, "shapes"):
        for sub in shape.shapes:
            _render_pptx_shape_on_page(page, sub, archive, 0.0, 0.0)
        return

    # 1. Picture shape
    if hasattr(shape, "image"):
        try:
            blob = shape.image.blob
            try:
                page.insert_image(rect, stream=blob)
            except Exception:
                pil = Image.open(io.BytesIO(blob)).convert("RGBA")
                buf = io.BytesIO()
                pil.save(buf, format="PNG")
                page.insert_image(rect, stream=buf.getvalue())
            return
        except Exception:
            pass

    # 2. Table shape
    if getattr(shape, "has_table", False):
        tbl = shape.table
        rows = list(tbl.rows)
        cols = list(tbl.columns)
        if rows and cols:
            total_w = sum(float(c.width or 0) for c in cols) or 1.0
            total_h = sum(float(r.height or 0) for r in rows) or 1.0
            cy = top
            for r_idx, row in enumerate(rows):
                rh = (float(row.height or 0) / total_h) * height
                cx = left
                for c_idx, col in enumerate(cols):
                    cw = (float(col.width or 0) / total_w) * width
                    cell_rect = fitz.Rect(cx, cy, cx + cw, cy + rh)
                    cell = tbl.cell(r_idx, c_idx)
                    fill_rgb = None
                    try:
                        if cell.fill and cell.fill.type is not None:
                            fill_rgb = _extract_pptx_rgb(cell.fill.fore_color)
                    except Exception:
                        pass
                    if fill_rgb is None and r_idx == 0:
                        fill_rgb = (0.93, 0.95, 0.98)
                    sh = page.new_shape()
                    sh.draw_rect(cell_rect)
                    sh.finish(color=(0.75, 0.8, 0.86), fill=fill_rgb, width=0.6)
                    sh.commit()

                    if cell.text_frame and cell.text.strip():
                        cell_html = _text_frame_to_html(cell.text_frame)
                        pad_rect = cell_rect + (4, 3, -4, -3)
                        if pad_rect.width > 4 and pad_rect.height > 4:
                            css = 'div { font-family: "Segoe UI", Arial, sans-serif; font-size: 10pt; line-height: 1.25; }'
                            if archive:
                                page.insert_htmlbox(pad_rect, cell_html, css=css, archive=archive, scale_low=0.4)
                            else:
                                page.insert_htmlbox(pad_rect, cell_html, css=css, scale_low=0.4)
                    cx += cw
                cy += rh
        return

    # 3. Shape background fill / border if explicitly styled
    fill_rgb = None
    try:
        if hasattr(shape, "fill") and shape.fill.type == 1:  # MSO_FILL.SOLID
            fill_rgb = _extract_pptx_rgb(shape.fill.fore_color)
    except Exception:
        pass

    line_rgb = None
    line_w = 0.8
    try:
        if hasattr(shape, "line") and shape.line and shape.line.fill and shape.line.fill.type == 1:
            line_rgb = _extract_pptx_rgb(shape.line.color)
            if shape.line.width:
                line_w = max(0.5, float(shape.line.width) / EMU_PER_PT)
    except Exception:
        pass

    if fill_rgb is not None or line_rgb is not None:
        sh = page.new_shape()
        sh.draw_rect(rect)
        sh.finish(color=line_rgb, fill=fill_rgb, width=line_w if line_rgb else 0)
        sh.commit()

    # 4. Text Frame
    if getattr(shape, "has_text_frame", False) and shape.text_frame:
        raw_txt = (shape.text_frame.text or "").strip()
        if raw_txt:
            # Auto-contrast default text color if shape has dark solid fill
            default_hex = "#0f172a"
            if fill_rgb and (0.299 * fill_rgb[0] + 0.587 * fill_rgb[1] + 0.114 * fill_rgb[2]) < 0.45:
                default_hex = "#f8fafc"
            tf_html = _text_frame_to_html(shape.text_frame, default_hex=default_hex)
            pad_rect = rect + (4, 3, -4, -3)
            if pad_rect.width < 8 or pad_rect.height < 8:
                pad_rect = rect
            css = 'div { font-family: "Segoe UI", Calibri, Arial, sans-serif; font-size: 16pt; line-height: 1.28; }'
            if archive:
                page.insert_htmlbox(pad_rect, tf_html, css=css, archive=archive, scale_low=0.3)
            else:
                page.insert_htmlbox(pad_rect, tf_html, css=css, scale_low=0.3)


def pptx_to_pdf_sync(
    pptx_path: Path,
    out_dir: Path,
    output_name: str = "",
) -> dict[str, Any]:
    """
    Converts PowerPoint (.pptx) -> PDF 100% offline using python-pptx + PyMuPDF 2.2,
    preserving slide aspect ratio, backgrounds, images, tables, shapes, colors, and Romanian fonts.
    """
    if not pptx_path.exists() or not pptx_path.is_file():
        raise FileNotFoundError(f"Fișierul PowerPoint nu există: {pptx_path}")

    prs = Presentation(str(pptx_path))
    slide_w = max(200.0, float(prs.slide_width or Emu(9144000)) / EMU_PER_PT)
    slide_h = max(200.0, float(prs.slide_height or Emu(5143500)) / EMU_PER_PT)

    win_fonts = Path("C:/Windows/Fonts")
    archive = fitz.Archive(str(win_fonts)) if win_fonts.exists() else None

    pdf_doc = fitz.open()
    try:
        for slide in prs.slides:
            page = pdf_doc.new_page(width=slide_w, height=slide_h)

            # Check slide or layout solid background color
            bg_rgb = None
            for bg_holder in (slide.background, slide.slide_layout.background):
                try:
                    if bg_holder and bg_holder.fill and bg_holder.fill.type == 1:
                        bg_rgb = _extract_pptx_rgb(bg_holder.fill.fore_color)
                        if bg_rgb:
                            break
                except Exception:
                    continue
            if bg_rgb:
                sh = page.new_shape()
                sh.draw_rect(fitz.Rect(0, 0, slide_w, slide_h))
                sh.finish(color=None, fill=bg_rgb, width=0)
                sh.commit()

            for shape in slide.shapes:
                _render_pptx_shape_on_page(page, shape, archive)

        if len(pdf_doc) == 0:
            pdf_doc.new_page(width=slide_w, height=slide_h)

        stem = output_name.strip() or pptx_path.stem
        out_path = unique_output_path(out_dir, stem, ".pdf")
        pdf_doc.save(str(out_path), garbage=4, deflate=True)
        slide_count = len(pdf_doc)
    finally:
        pdf_doc.close()

    sz = out_path.stat().st_size
    return {
        "file_path": str(out_path),
        "file_name": out_path.name,
        "page_count": slide_count,
        "size_bytes": sz,
        "size_label": format_bytes(sz),
    }
