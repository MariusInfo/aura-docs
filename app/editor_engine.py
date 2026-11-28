from __future__ import annotations

import base64
import html
import math
import unicodedata
from pathlib import Path
from typing import Any

import pymupdf as fitz  # PyMuPDF

from .storage import format_bytes, unique_output_path


def _hex_to_rgb01(hex_str: str | None, fallback: tuple[float, float, float] = (0.06, 0.09, 0.16)) -> tuple[float, float, float]:
    s = (hex_str or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) == 6:
        try:
            return (int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0)
        except Exception:
            pass
    return fallback


def _int_color_to_hex(c: int) -> str:
    r = (c >> 16) & 255
    g = (c >> 8) & 255
    b = c & 255
    return f"#{r:02x}{g:02x}{b:02x}"


def get_page_text_layout_sync(pdf_path: Path, page_index: int) -> dict[str, Any]:
    """
    Extracts normalized text lines/spans on a PDF page so the frontend can:
    1. Render a real selectable & copyable transparent text layer over the page image,
    2. Turn any selected text directly into Highlight / Underline / Strikethrough / Redaction,
    3. Click any existing text line to edit/replace it in place!
    """
    doc = fitz.open(str(pdf_path))
    try:
        if page_index < 0 or page_index >= len(doc):
            raise IndexError("Index pagină invalid.")
        page = doc[page_index]
        pw = max(1.0, float(page.rect.width))
        ph = max(1.0, float(page.rect.height))

        raw = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
        lines_out: list[dict[str, Any]] = []

        for b in raw.get("blocks") or []:
            if b.get("type") != 0:
                continue
            for ln in b.get("lines") or []:
                spans = ln.get("spans") or []
                if not spans:
                    continue
                full_txt = unicodedata.normalize("NFKC", "".join(sp.get("text") or "" for sp in spans))
                if not full_txt.strip():
                    continue
                x0, y0, x1, y1 = ln["bbox"]
                if x1 - x0 < 1.0 or y1 - y0 < 1.0:
                    continue
                dom_sp = max(spans, key=lambda s: len(s.get("text") or ""))
                fsize = float(dom_sp.get("size") or 11.0)
                flags = int(dom_sp.get("flags") or 0)
                fname_low = str(dom_sp.get("font") or "").lower()
                lines_out.append(
                    {
                        "text": full_txt,
                        "x0": round(max(0.0, x0 / pw), 5),
                        "y0": round(max(0.0, y0 / ph), 5),
                        "x1": round(min(1.0, x1 / pw), 5),
                        "y1": round(min(1.0, y1 / ph), 5),
                        "font_size_pt": round(fsize, 1),
                        "color": _int_color_to_hex(int(dom_sp.get("color") or 0)),
                        "bold": bool((flags & 16) or "bold" in fname_low),
                        "italic": bool((flags & 2) or "italic" in fname_low),
                    }
                )

        return {
            "page": page_index,
            "width_pt": round(pw, 2),
            "height_pt": round(ph, 2),
            "lines": lines_out,
        }
    finally:
        doc.close()


def _sample_bg_color_rgb01(page: fitz.Page, rect: fitz.Rect) -> tuple[float, float, float]:
    """Samples border pixels around a text box so replaced text blends into colored backgrounds."""
    try:
        clip = (rect + (-2, -2, 2, 2)) & page.rect
        if clip.is_empty or clip.width < 2 or clip.height < 2:
            return (1.0, 1.0, 1.0)
        pix = page.get_pixmap(clip=clip, dpi=72, alpha=False)
        w, h = pix.width, pix.height
        samples = pix.samples
        border_rgb: list[tuple[int, int, int]] = []
        for x in range(w):
            for y in (0, h - 1):
                off = (y * w + x) * 3
                border_rgb.append((samples[off], samples[off + 1], samples[off + 2]))
        for y in range(h):
            for x in (0, w - 1):
                off = (y * w + x) * 3
                border_rgb.append((samples[off], samples[off + 1], samples[off + 2]))
        if not border_rgb:
            return (1.0, 1.0, 1.0)
        rs = sorted(p[0] for p in border_rgb)
        gs = sorted(p[1] for p in border_rgb)
        bs = sorted(p[2] for p in border_rgb)
        mid = len(border_rgb) // 2
        return (rs[mid] / 255.0, gs[mid] / 255.0, bs[mid] / 255.0)
    except Exception:
        return (1.0, 1.0, 1.0)


def _draw_arrow_head(shape: fitz.Shape, p0: fitz.Point, p1: fitz.Point, width: float, color: tuple[float, float, float], opacity: float) -> None:
    dx = p1.x - p0.x
    dy = p1.y - p0.y
    dist = math.hypot(dx, dy)
    if dist < 2.0:
        return
    ux, uy = dx / dist, dy / dist
    head_len = max(8.0, width * 3.6)
    head_w = max(5.0, width * 2.2)
    bx = p1.x - ux * head_len
    by = p1.y - uy * head_len
    px, py = -uy * head_w, ux * head_w
    left_pt = fitz.Point(bx + px, by + py)
    right_pt = fitz.Point(bx - px, by - py)
    shape.draw_polyline([p1, left_pt, right_pt, p1])
    shape.finish(color=color, fill=color, width=max(0.5, width * 0.5), stroke_opacity=opacity, fill_opacity=opacity)


def save_pdf_edits_sync(
    pdf_path: Path,
    edits_by_page: dict[str, list[dict[str, Any]]],
    out_dir: Path,
    output_name: str = "",
) -> dict[str, Any]:
    """
    Applies interactive PDF Studio edits (freehand pen, highlighter, text selection markup,
    shapes/arrows, whiteout/permanent redactions, added/replaced Unicode text, drawn signatures,
    and stamps/images) onto a PDF and saves a crisp vector output PDF.
    """
    if not pdf_path.exists() or not pdf_path.is_file():
        raise FileNotFoundError(f"Fișierul PDF nu există: {pdf_path}")

    win_fonts = Path("C:/Windows/Fonts")
    archive = fitz.Archive(str(win_fonts)) if win_fonts.exists() else None

    doc = fitz.open(str(pdf_path))
    applied_count = 0
    modified_pages = 0

    try:
        for page_key, items in (edits_by_page or {}).items():
            if not items:
                continue
            p_idx = int(page_key)
            if p_idx < 0 or p_idx >= len(doc):
                continue
            page = doc[p_idx]
            # Normalize page rotation into geometry so [0..1] visual coords map 1:1 to page.rect
            if page.rotation != 0:
                page.remove_rotation()

            pw = float(page.rect.width)
            ph = float(page.rect.height)
            modified_pages += 1

            # Pass 1: Permanent redactions (if any) must run before drawing new overlay text
            has_perm_redact = False
            sampled_bgs: dict[int, tuple[float, float, float]] = {}

            for idx, op in enumerate(items):
                kind = str(op.get("type") or "")
                if kind == "replace_text":
                    r = fitz.Rect(
                        float(op.get("x0", 0)) * pw,
                        float(op.get("y0", 0)) * ph,
                        float(op.get("x1", 0.2)) * pw,
                        float(op.get("y1", 0.05)) * ph,
                    )
                    bg_rgb = _sample_bg_color_rgb01(page, r)
                    sampled_bgs[idx] = bg_rgb
                    # Expand slightly vertically to cleanly erase original glyphs
                    erase_r = r + (-1.0, -1.2, 1.5, 1.5)
                    page.add_redact_annot(erase_r, fill=bg_rgb)
                    has_perm_redact = True
                elif kind == "redact":
                    r = fitz.Rect(
                        float(op.get("x0", 0)) * pw,
                        float(op.get("y0", 0)) * ph,
                        float(op.get("x1", 0.1)) * pw,
                        float(op.get("y1", 0.05)) * ph,
                    )
                    fill_rgb = _hex_to_rgb01(op.get("color") or "#000000", (0.0, 0.0, 0.0))
                    page.add_redact_annot(r, fill=fill_rgb)
                    has_perm_redact = True
                    applied_count += 1

            if has_perm_redact:
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)

            # Pass 2: Vector strokes, highlights, shapes, text boxes, signatures & stamps
            for idx, op in enumerate(items):
                kind = str(op.get("type") or "")
                if kind == "redact":
                    continue

                color_rgb = _hex_to_rgb01(op.get("color") or "#6366f1")
                opacity = max(0.08, min(1.0, float(op.get("opacity", 1.0))))
                width_pt = max(0.5, min(42.0, float(op.get("width", 2.5))))

                if kind in ("pen", "highlighter"):
                    pts_raw = op.get("points") or []
                    if len(pts_raw) < 2:
                        continue
                    pts = [fitz.Point(float(pt[0]) * pw, float(pt[1]) * ph) for pt in pts_raw]
                    sh = page.new_shape()
                    sh.draw_polyline(pts)
                    is_hl = kind == "highlighter"
                    sh.finish(
                        color=color_rgb,
                        width=width_pt,
                        lineCap=1,
                        lineJoin=1,
                        stroke_opacity=min(0.36, opacity) if is_hl else opacity,
                    )
                    sh.commit()
                    applied_count += 1

                elif kind == "text_markup":
                    subtype = str(op.get("subtype") or "highlight")
                    rects_raw = op.get("rects") or []
                    for rr in rects_raw:
                        if len(rr) < 4:
                            continue
                        r = fitz.Rect(rr[0] * pw, rr[1] * ph, rr[2] * pw, rr[3] * ph)
                        if r.width < 1 or r.height < 1:
                            continue
                        if subtype == "underline":
                            ann = page.add_underline_annot(r)
                            ann.set_colors(stroke=color_rgb)
                            ann.update()
                        elif subtype == "strikeout":
                            ann = page.add_strikeout_annot(r)
                            ann.set_colors(stroke=color_rgb)
                            ann.update()
                        else:
                            ann = page.add_highlight_annot(r)
                            ann.set_colors(stroke=color_rgb)
                            ann.update()
                    applied_count += 1

                elif kind in ("rect", "ellipse", "whiteout"):
                    x0 = float(op.get("x0", 0)) * pw
                    y0 = float(op.get("y0", 0)) * ph
                    x1 = float(op.get("x1", 0)) * pw
                    y1 = float(op.get("y1", 0)) * ph
                    r = fitz.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                    if r.width < 1 or r.height < 1:
                        continue
                    sh = page.new_shape()
                    if kind == "ellipse":
                        sh.draw_oval(r)
                    else:
                        sh.draw_rect(r)
                    if kind == "whiteout":
                        w_col = _hex_to_rgb01(op.get("color") or "#ffffff", (1.0, 1.0, 1.0))
                        sh.finish(color=None, fill=w_col, width=0, fill_opacity=1.0)
                    else:
                        fill_hex = op.get("fill_color")
                        fill_rgb = _hex_to_rgb01(fill_hex) if fill_hex else None
                        sh.finish(
                            color=color_rgb,
                            fill=fill_rgb,
                            width=width_pt,
                            stroke_opacity=opacity,
                            fill_opacity=opacity * 0.25 if fill_rgb else 1.0,
                        )
                    sh.commit()
                    applied_count += 1

                elif kind in ("line", "arrow"):
                    p0 = fitz.Point(float(op.get("x0", 0)) * pw, float(op.get("y0", 0)) * ph)
                    p1 = fitz.Point(float(op.get("x1", 0)) * pw, float(op.get("y1", 0)) * ph)
                    sh = page.new_shape()
                    sh.draw_line(p0, p1)
                    sh.finish(color=color_rgb, width=width_pt, lineCap=1, stroke_opacity=opacity)
                    if kind == "arrow":
                        _draw_arrow_head(sh, p0, p1, width_pt, color_rgb, opacity)
                    sh.commit()
                    applied_count += 1

                elif kind in ("text", "replace_text"):
                    txt = str(op.get("text") or "")
                    if not txt.strip():
                        if kind == "replace_text":
                            applied_count += 1
                        continue
                    x0 = float(op.get("x0", 0)) * pw
                    y0 = float(op.get("y0", 0)) * ph
                    x1 = float(op.get("x1", min(1.0, float(op.get("x0", 0)) + 0.35))) * pw
                    y1 = float(op.get("y1", min(1.0, float(op.get("y0", 0)) + 0.08))) * ph
                    fsize = max(6.0, min(96.0, float(op.get("font_size_pt") or 13.0)))
                    # Give generous right/bottom room so edited or added text never clips
                    min_w = max(x1 - x0, min(pw - x0 - 6.0, len(txt) * fsize * 0.65 + 24.0))
                    min_h = max(y1 - y0, fsize * (txt.count("\n") + 1) * 1.45 + 8.0)
                    box_rect = fitz.Rect(x0, y0, min(pw - 2.0, x0 + min_w), min(ph - 2.0, y0 + min_h))

                    if op.get("bg_fill"):
                        bg_c = _hex_to_rgb01(str(op.get("bg_fill")), (1.0, 1.0, 1.0))
                        sh = page.new_shape()
                        sh.draw_rect(box_rect)
                        sh.finish(color=None, fill=bg_c, width=0)
                        sh.commit()

                    c_hex = str(op.get("color") or "#0f172a")
                    weight = "700" if op.get("bold") else "400"
                    fstyle = "italic" if op.get("italic") else "normal"
                    esc_txt = html.escape(txt).replace("\n", "<br/>")
                    snippet = f'<div style="color:{c_hex};font-size:{fsize}pt;font-weight:{weight};font-style:{fstyle};line-height:1.22;">{esc_txt}</div>'
                    css = 'div { font-family: "Segoe UI", Arial, sans-serif; margin: 0; padding: 0; }'
                    if archive:
                        page.insert_htmlbox(box_rect, snippet, css=css, archive=archive, scale_low=0.35)
                    else:
                        page.insert_htmlbox(box_rect, snippet, css=css, scale_low=0.35)
                    applied_count += 1

                elif kind == "sticky_note":
                    x0 = float(op.get("x0", 0.1)) * pw
                    y0 = float(op.get("y0", 0.1)) * ph
                    x1 = float(op.get("x1", 0.34)) * pw
                    y1 = float(op.get("y1", 0.28)) * ph
                    r = fitz.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                    if r.width < 12 or r.height < 12:
                        continue
                    note_hex = str(op.get("note_color") or "#fef08a")
                    fill_c = _hex_to_rgb01(note_hex, (0.996, 0.94, 0.54))
                    fold = min(14.0, r.width * 0.16, r.height * 0.16)

                    # Soft drop shadow + sticky card body + 3D folded bottom-right corner
                    sh = page.new_shape()
                    sh_rect = r + (2.2, 2.8, 2.2, 2.8)
                    sh.draw_rect(sh_rect)
                    sh.finish(color=None, fill=(0.05, 0.08, 0.15), width=0, fill_opacity=0.16)

                    body_pts = [
                        fitz.Point(r.x0, r.y0),
                        fitz.Point(r.x1, r.y0),
                        fitz.Point(r.x1, r.y1 - fold),
                        fitz.Point(r.x1 - fold, r.y1),
                        fitz.Point(r.x0, r.y1),
                        fitz.Point(r.x0, r.y0),
                    ]
                    sh.draw_polyline(body_pts)
                    sh.finish(
                        color=(max(0.0, fill_c[0] - 0.16), max(0.0, fill_c[1] - 0.16), max(0.0, fill_c[2] - 0.16)),
                        fill=fill_c,
                        width=0.8,
                    )

                    # Top adhesive header strip
                    sh.draw_rect(fitz.Rect(r.x0, r.y0, r.x1, min(r.y1, r.y0 + 11.0)))
                    sh.finish(
                        color=None,
                        fill=(max(0.0, fill_c[0] - 0.08), max(0.0, fill_c[1] - 0.08), max(0.0, fill_c[2] - 0.08)),
                        width=0,
                        fill_opacity=0.65,
                    )

                    # 3D Folded flap triangle
                    flap_pts = [
                        fitz.Point(r.x1 - fold, r.y1 - fold),
                        fitz.Point(r.x1, r.y1 - fold),
                        fitz.Point(r.x1 - fold, r.y1),
                        fitz.Point(r.x1 - fold, r.y1 - fold),
                    ]
                    sh.draw_polyline(flap_pts)
                    sh.finish(
                        color=(max(0.0, fill_c[0] - 0.2), max(0.0, fill_c[1] - 0.2), max(0.0, fill_c[2] - 0.2)),
                        fill=(max(0.0, fill_c[0] - 0.12), max(0.0, fill_c[1] - 0.12), max(0.0, fill_c[2] - 0.12)),
                        width=0.6,
                    )
                    sh.commit()

                    txt = str(op.get("text") or "").strip()
                    if txt:
                        pad_r = fitz.Rect(r.x0 + 7, r.y0 + 14, r.x1 - 7, r.y1 - 7)
                        if pad_r.width > 8 and pad_r.height > 8:
                            esc_t = html.escape(txt).replace("\n", "<br/>")
                            fsize = max(8.0, min(28.0, float(op.get("font_size_pt") or 11.5)))
                            snippet = f'<div style="color:#1e293b;font-size:{fsize}pt;font-weight:600;line-height:1.26;">{esc_t}</div>'
                            css = 'div { font-family: "Segoe UI", Arial, sans-serif; margin: 0; }'
                            if archive:
                                page.insert_htmlbox(pad_r, snippet, css=css, archive=archive, scale_low=0.4)
                            else:
                                page.insert_htmlbox(pad_r, snippet, css=css, scale_low=0.4)
                    applied_count += 1

                elif kind == "image":
                    data_url = str(op.get("data_url") or "")
                    if "," in data_url:
                        _, b64 = data_url.split(",", 1)
                    else:
                        b64 = data_url
                    if not b64:
                        continue
                    raw_img = base64.b64decode(b64)
                    x0 = float(op.get("x0", 0.1)) * pw
                    y0 = float(op.get("y0", 0.1)) * ph
                    x1 = float(op.get("x1", 0.35)) * pw
                    y1 = float(op.get("y1", 0.22)) * ph
                    r = fitz.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                    if r.width >= 4 and r.height >= 4:
                        page.insert_image(r, stream=raw_img, overlay=True)
                        applied_count += 1

        stem = output_name.strip() or f"{pdf_path.stem} (Adnotat)"
        out_path = unique_output_path(out_dir, stem, ".pdf")
        doc.save(str(out_path), garbage=4, deflate=True)
    finally:
        doc.close()

    sz = out_path.stat().st_size
    return {
        "file_path": str(out_path),
        "file_name": out_path.name,
        "applied_count": applied_count,
        "modified_pages": modified_pages,
        "size_bytes": sz,
        "size_label": format_bytes(sz),
    }
