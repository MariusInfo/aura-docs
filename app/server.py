from __future__ import annotations

import asyncio
import base64
import gc
import shutil
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import Body, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .convert_engine import (
    docx_to_pdf_sync,
    images_to_pdf_sync,
    pdf_to_docx_sync,
    pdf_to_images_sync,
    pdf_to_text_sync,
)
from .editor_engine import (
    get_page_text_layout_sync,
    save_pdf_edits_sync,
)
from .pptx_engine import (
    pdf_to_pptx_sync,
    pptx_to_pdf_sync,
)
from .inspector_engine import (
    export_embedded_images_sync,
    export_tables_sync,
    extract_pdf_page_text_sync,
    extract_tables_sync,
    get_embedded_image_bytes_sync,
    list_embedded_images_sync,
    search_pdf_text_sync,
    update_pdf_metadata_sync,
)
from .ocr_engine import (
    export_ocr_text_sync,
    make_searchable_pdf_sync,
    ocr_extract_sync,
    unload_ocr_models,
)
from .paths import STAGED_DIR, STATIC_DIR
from .pdf_engine import (
    compress_pdf_sync,
    inspect_pdf_sync,
    merge_pdfs_sync,
    organize_pdf_pages_sync,
    parse_page_ranges,
    render_pdf_page_bytes_sync,
    split_pdf_sync,
)
from .storage import (
    append_history,
    clear_history,
    format_bytes,
    load_history,
    load_settings,
    remove_history_entry,
    sanitize_filename,
    save_settings,
)
from .version import APP_EDITION, APP_NAME, APP_VERSION
from .webview_memory import webview_memory


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_settings()
    if STAGED_DIR.exists():
        shutil.rmtree(STAGED_DIR, ignore_errors=True)
    STAGED_DIR.mkdir(parents=True, exist_ok=True)
    yield
    unload_ocr_models()


app = FastAPI(title=APP_NAME, version=APP_VERSION, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==================== REQUEST SCHEMAS ====================
class SettingsUpdateRequest(BaseModel):
    output_dir: Optional[str] = None
    theme: Optional[str] = None
    ocr_lang: Optional[str] = None
    default_dpi: Optional[int] = None
    default_compress_level: Optional[str] = None
    open_folder_after_export: Optional[bool] = None
    auto_add_history: Optional[bool] = None


class PickFilesRequest(BaseModel):
    kind: str = "pdf"  # "pdf" | "pdfs" | "images" | "docx" | "ocr"
    multi: bool = False


class RevealRequest(BaseModel):
    path: str


class ClipboardImageRequest(BaseModel):
    data_url: str


class OrganizePdfRequest(BaseModel):
    path: str
    operations: list[dict[str, Any]]
    output_name: str = ""


class MergePdfRequest(BaseModel):
    paths: list[str]
    output_name: str = "Document Unit"


class SplitPdfRequest(BaseModel):
    path: str
    mode: str = "ranges"
    ranges_expr: str = ""
    every_n: int = 2
    as_zip: bool = False
    output_prefix: str = ""


class CompressPdfRequest(BaseModel):
    path: str
    level: str = "balanced"
    output_name: str = ""


class PdfToImagesRequest(BaseModel):
    path: str
    img_format: str = "png"
    dpi: int = 150
    as_zip: bool = True
    ranges_expr: str = ""


class ImagesToPdfRequest(BaseModel):
    paths: list[str]
    page_size: str = "a4_portrait"
    margin_mm: float = 10.0
    output_name: str = "Imagini in PDF"


class PdfToDocxRequest(BaseModel):
    path: str
    output_name: str = ""


class PdfToTextRequest(BaseModel):
    path: str
    fmt: str = "txt"
    output_name: str = ""


class DocxToPdfRequest(BaseModel):
    path: str
    output_name: str = ""


class PdfToPptxRequest(BaseModel):
    path: str
    mode: str = "editable"  # "editable" | "visual"
    dpi: int = 180
    output_name: str = ""


class PptxToPdfRequest(BaseModel):
    path: str
    output_name: str = ""


class SavePdfEditsRequest(BaseModel):
    path: str
    edits_by_page: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    output_name: str = ""


class OcrExtractRequest(BaseModel):
    path: str
    lang: str = "latin"
    ranges_expr: str = ""


class OcrSearchablePdfRequest(BaseModel):
    path: str
    lang: str = "latin"
    ranges_expr: str = ""
    output_name: str = ""


class OcrExportTextRequest(BaseModel):
    text: str
    fmt: str = "txt"
    output_name: str = "Text OCR"


class ExportImagesRequest(BaseModel):
    path: str
    xrefs: Optional[list[int]] = None
    as_zip: bool = True


class ExportTablesRequest(BaseModel):
    path: str
    fmt: str = "xlsx"
    table_index: Optional[int] = None


class UpdateMetadataRequest(BaseModel):
    path: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    sanitize_all: bool = False
    output_name: str = ""


class RemoveHistoryRequest(BaseModel):
    path: str


# ==================== HELPERS ====================
def _get_out_dir() -> Path:
    out_dir = Path(load_settings()["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def _run_win_dialog(ps_script: str) -> list[str]:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    res = subprocess.run(
        ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
        capture_output=True,
        text=True,
        timeout=180,
        creationflags=creationflags,
    )
    return [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]


# ==================== SYSTEM & SETTINGS ====================
@app.get("/api/health")
async def api_health() -> dict[str, Any]:
    return {
        "ok": True,
        "name": APP_NAME,
        "version": APP_VERSION,
        "edition": APP_EDITION,
        "settings": load_settings(),
    }


@app.get("/api/settings")
async def api_get_settings() -> dict[str, Any]:
    return load_settings()


@app.post("/api/settings")
async def api_update_settings(req: SettingsUpdateRequest) -> dict[str, Any]:
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    saved = save_settings(updates)
    if "theme" in updates:
        try:
            from .desktop_app import set_native_titlebar_theme
            set_native_titlebar_theme(saved.get("theme", "dark"))
        except Exception:
            pass
    return saved


@app.post("/api/system/trim-ram")
async def api_trim_ram() -> dict[str, Any]:
    unload_ocr_models()
    gc.collect()
    stats = webview_memory.trim_process_tree()
    return {"ok": True, **stats}


@app.post("/api/pick-folder")
async def api_pick_folder() -> dict[str, Any]:
    current = load_settings()["output_dir"].replace("'", "''")
    ps_cmd = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$f.Description = 'Alege folderul unde se vor salva documentele Aura Docs'; "
        f"$f.SelectedPath = '{current}'; "
        "$f.ShowNewFolderButton = $true; "
        "$top = New-Object System.Windows.Forms.Form; $top.TopMost = $true; "
        "if ($f.ShowDialog($top) -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $f.SelectedPath }"
    )
    lines = await asyncio.to_thread(_run_win_dialog, ps_cmd)
    chosen = lines[0] if lines else ""
    if chosen:
        updated = save_settings({"output_dir": chosen})
        return {"chosen": chosen, "settings": updated}
    return {"chosen": "", "settings": load_settings()}


@app.post("/api/pick-files")
async def api_pick_files(req: PickFilesRequest) -> dict[str, Any]:
    filters = {
        "pdf": ("Alege un document PDF", "Documente PDF (*.pdf)|*.pdf|Toate fișierele (*.*)|*.*"),
        "pdfs": ("Alege fișiere PDF", "Documente PDF (*.pdf)|*.pdf|Toate fișierele (*.*)|*.*"),
        "images": ("Alege imagini", "Imagini (*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tiff)|*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tiff|Toate fișierele (*.*)|*.*"),
        "docx": ("Alege document Word (.docx)", "Documente Word (*.docx)|*.docx|Toate fișierele (*.*)|*.*"),
        "pptx": ("Alege prezentare PowerPoint (.pptx)", "Prezentări PowerPoint (*.pptx)|*.pptx|Toate fișierele (*.*)|*.*"),
        "ocr": ("Alege imagine sau PDF pentru OCR", "Imagini & PDF (*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.pdf)|*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.pdf|Toate fișierele (*.*)|*.*"),
    }
    title, flt = filters.get(req.kind, filters["pdf"])
    multi_str = "$true" if (req.multi or req.kind in ("pdfs", "images")) else "$false"
    ps_cmd = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$d = New-Object System.Windows.Forms.OpenFileDialog; "
        f"$d.Title = '{title}'; "
        f"$d.Filter = '{flt}'; "
        f"$d.Multiselect = {multi_str}; "
        "$top = New-Object System.Windows.Forms.Form; $top.TopMost = $true; "
        "if ($d.ShowDialog($top) -eq [System.Windows.Forms.DialogResult]::OK) { $d.FileNames | ForEach-Object { Write-Output $_ } }"
    )
    paths = await asyncio.to_thread(_run_win_dialog, ps_cmd)
    items = []
    for p_str in paths:
        fp = Path(p_str)
        if not fp.exists() or not fp.is_file():
            continue
        sz = fp.stat().st_size
        items.append(
            {
                "path": str(fp),
                "file_name": fp.name,
                "stem": fp.stem,
                "ext": fp.suffix.lower(),
                "size_bytes": sz,
                "size_label": format_bytes(sz),
            }
        )
    return {"items": items}


@app.post("/api/reveal")
async def api_reveal(req: RevealRequest) -> dict[str, Any]:
    target = Path(req.path)
    if target.exists():
        if target.is_file():
            subprocess.Popen(["explorer.exe", f"/select,{str(target)}"])
        else:
            subprocess.Popen(["explorer.exe", str(target)])
        return {"ok": True}
    if target.parent.exists():
        subprocess.Popen(["explorer.exe", str(target.parent)])
        return {"ok": True}
    raise HTTPException(status_code=404, detail="Fișierul sau folderul nu mai există.")


@app.post("/api/stage-upload")
async def api_stage_upload(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    STAGED_DIR.mkdir(parents=True, exist_ok=True)
    staged = []
    for uf in files:
        orig_name = uf.filename or "document"
        ext = Path(orig_name).suffix.lower() or ".bin"
        stem = sanitize_filename(Path(orig_name).stem)
        dest = STAGED_DIR / f"{stem}_{int(time.time() * 1000) % 100000}{ext}"
        with open(dest, "wb") as out_f:
            while True:
                chunk = await uf.read(1024 * 256)
                if not chunk:
                    break
                out_f.write(chunk)
        sz = dest.stat().st_size
        staged.append(
            {
                "path": str(dest),
                "file_name": orig_name,
                "stem": Path(orig_name).stem,
                "ext": ext,
                "size_bytes": sz,
                "size_label": format_bytes(sz),
            }
        )
    return {"items": staged}


@app.post("/api/stage-clipboard-image")
async def api_stage_clipboard_image(req: ClipboardImageRequest) -> dict[str, Any]:
    raw = (req.data_url or "").strip()
    if "," in raw:
        header, b64 = raw.split(",", 1)
        ext = ".jpg" if "jpeg" in header else (".webp" if "webp" in header else ".png")
    else:
        b64 = raw
        ext = ".png"
    try:
        img_bytes = base64.b64decode(b64)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Imagine clipboard invalidă: {exc}")

    STAGED_DIR.mkdir(parents=True, exist_ok=True)
    dest = STAGED_DIR / f"clipboard_{int(time.time() * 1000)}{ext}"
    dest.write_bytes(img_bytes)
    sz = dest.stat().st_size
    return {
        "item": {
            "path": str(dest),
            "file_name": f"Screenshot Clipboard{ext}",
            "stem": "Screenshot Clipboard",
            "ext": ext,
            "size_bytes": sz,
            "size_label": format_bytes(sz),
        }
    }


@app.get("/api/file-stream")
async def api_file_stream(path: str = Query(...)):
    fp = Path(path).resolve()
    if not fp.exists() or not fp.is_file():
        raise HTTPException(status_code=404, detail="Fișier inexistent.")
    return FileResponse(str(fp))


# ==================== PDF CORE STUDIO ====================
@app.get("/api/pdf/inspect")
async def api_pdf_inspect(path: str = Query(...)) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(inspect_pdf_sync, Path(path))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/pdf/page-image")
async def api_pdf_page_image(
    path: str = Query(...),
    page: int = Query(0, ge=0),
    dpi: int = Query(110, ge=48, le=300),
    fmt: str = Query("jpeg"),
):
    try:
        data, mtype = await asyncio.to_thread(render_pdf_page_bytes_sync, Path(path), page, dpi, fmt)
        return Response(content=data, media_type=mtype, headers={"Cache-Control": "public, max-age=180"})
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/pdf/organize")
async def api_pdf_organize(req: OrganizePdfRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(
            organize_pdf_pages_sync, Path(req.path), req.operations, _get_out_dir(), req.output_name
        )
        append_history(
            title=res["file_name"],
            action="Organizator Pagini",
            file_path=Path(res["file_path"]),
            detail=f"{res['page_count']} pagini",
            file_type="PDF",
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/pdf/page-layout")
async def api_pdf_page_layout(path: str = Query(...), page: int = Query(0, ge=0)) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(get_page_text_layout_sync, Path(path), page)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/pdf/save-edits")
async def api_pdf_save_edits(req: SavePdfEditsRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(
            save_pdf_edits_sync, Path(req.path), req.edits_by_page, _get_out_dir(), req.output_name
        )
        append_history(
            title=res["file_name"],
            action="Editor PDF",
            file_path=Path(res["file_path"]),
            detail=f"{res['applied_count']} modificări pe {res['modified_pages']} pagini",
            file_type="PDF",
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/pdf/merge")
async def api_pdf_merge(req: MergePdfRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(
            merge_pdfs_sync, [Path(p) for p in req.paths], _get_out_dir(), req.output_name
        )
        append_history(
            title=res["file_name"],
            action="Merge PDF",
            file_path=Path(res["file_path"]),
            detail=f"{res['source_count']} fișiere → {res['page_count']} pagini",
            file_type="PDF",
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/pdf/split")
async def api_pdf_split(req: SplitPdfRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(
            split_pdf_sync,
            Path(req.path),
            _get_out_dir(),
            req.mode,
            req.ranges_expr,
            req.every_n,
            req.as_zip,
            req.output_prefix,
        )
        append_history(
            title=res["file_name"],
            action="Split PDF",
            file_path=Path(res["file_path"]),
            detail=f"{res['parts_count']} părți",
            file_type="ZIP" if res["is_zip"] else ("PDF" if res["parts_count"] == 1 else "FOLDER"),
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ==================== COMPRESSION & CONVERSIONS ====================
@app.post("/api/pdf/compress")
async def api_pdf_compress(req: CompressPdfRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(
            compress_pdf_sync, Path(req.path), _get_out_dir(), req.level, req.output_name
        )
        append_history(
            title=res["file_name"],
            action=f"Compresie ({req.level})",
            file_path=Path(res["file_path"]),
            detail=f"{res['original_label']} → {res['new_label']} (-{res['saved_pct']}%)",
            file_type="PDF",
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/convert/pdf-to-images")
async def api_convert_pdf_to_images(req: PdfToImagesRequest) -> dict[str, Any]:
    try:
        indices = None
        if req.ranges_expr.strip():
            info = await asyncio.to_thread(inspect_pdf_sync, Path(req.path))
            groups = parse_page_ranges(req.ranges_expr, info["page_count"])
            indices = [i for g in groups for i in g]
        res = await asyncio.to_thread(
            pdf_to_images_sync, Path(req.path), _get_out_dir(), req.img_format, req.dpi, req.as_zip, indices
        )
        append_history(
            title=res["file_name"],
            action=f"PDF → {res['format']}",
            file_path=Path(res["file_path"]),
            detail=f"{res['image_count']} imagini • {res['dpi']} DPI",
            file_type="ZIP" if res["is_zip"] else res["format"],
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/convert/images-to-pdf")
async def api_convert_images_to_pdf(req: ImagesToPdfRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(
            images_to_pdf_sync,
            [Path(p) for p in req.paths],
            _get_out_dir(),
            req.page_size,
            req.margin_mm,
            req.output_name,
        )
        append_history(
            title=res["file_name"],
            action="Imagini → PDF",
            file_path=Path(res["file_path"]),
            detail=f"{res['page_count']} pagini",
            file_type="PDF",
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/convert/pdf-to-docx")
async def api_convert_pdf_to_docx(req: PdfToDocxRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(pdf_to_docx_sync, Path(req.path), _get_out_dir(), req.output_name)
        append_history(
            title=res["file_name"],
            action="PDF → Word",
            file_path=Path(res["file_path"]),
            detail=res["size_label"],
            file_type="DOCX",
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/convert/pdf-to-text")
async def api_convert_pdf_to_text(req: PdfToTextRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(pdf_to_text_sync, Path(req.path), _get_out_dir(), req.fmt, req.output_name)
        append_history(
            title=res["file_name"],
            action=f"PDF → {req.fmt.upper()}",
            file_path=Path(res["file_path"]),
            detail=f"{res['char_count']} caractere",
            file_type=req.fmt.upper(),
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/convert/docx-to-pdf")
async def api_convert_docx_to_pdf(req: DocxToPdfRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(docx_to_pdf_sync, Path(req.path), _get_out_dir(), req.output_name)
        append_history(
            title=res["file_name"],
            action="Word → PDF",
            file_path=Path(res["file_path"]),
            detail=f"{res['page_count']} pagini",
            file_type="PDF",
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/convert/pdf-to-pptx")
async def api_convert_pdf_to_pptx(req: PdfToPptxRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(
            pdf_to_pptx_sync, Path(req.path), _get_out_dir(), req.mode, req.dpi, req.output_name
        )
        append_history(
            title=res["file_name"],
            action="PDF → PowerPoint",
            file_path=Path(res["file_path"]),
            detail=f"{res['slide_count']} slide-uri ({res['mode']})",
            file_type="PPTX",
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/convert/pptx-to-pdf")
async def api_convert_pptx_to_pdf(req: PptxToPdfRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(pptx_to_pdf_sync, Path(req.path), _get_out_dir(), req.output_name)
        append_history(
            title=res["file_name"],
            action="PowerPoint → PDF",
            file_path=Path(res["file_path"]),
            detail=f"{res['page_count']} slide-uri",
            file_type="PDF",
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ==================== OCR LOCAL OFFLINE ====================
@app.post("/api/ocr/extract")
async def api_ocr_extract(req: OcrExtractRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(ocr_extract_sync, Path(req.path), req.lang, req.ranges_expr)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/ocr/searchable-pdf")
async def api_ocr_searchable_pdf(req: OcrSearchablePdfRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(
            make_searchable_pdf_sync,
            Path(req.path),
            _get_out_dir(),
            req.lang,
            req.ranges_expr,
            req.output_name,
        )
        append_history(
            title=res["file_name"],
            action="OCR Searchable PDF",
            file_path=Path(res["file_path"]),
            detail=f"{res['pages_processed']} pagini • {res['blocks_added']} blocuri text",
            file_type="PDF",
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/ocr/export-text")
async def api_ocr_export_text(req: OcrExportTextRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(export_ocr_text_sync, req.text, _get_out_dir(), req.fmt, req.output_name)
        append_history(
            title=res["file_name"],
            action=f"Export OCR ({res['format']})",
            file_path=Path(res["file_path"]),
            detail=res["size_label"],
            file_type=res["format"],
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ==================== READER & INSPECTOR ====================
@app.get("/api/inspector/search")
async def api_inspector_search(path: str = Query(...), q: str = Query("")) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(search_pdf_text_sync, Path(path), q)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/inspector/page-text")
async def api_inspector_page_text(path: str = Query(...), page: int = Query(0, ge=0)) -> dict[str, Any]:
    try:
        txt = await asyncio.to_thread(extract_pdf_page_text_sync, Path(path), page)
        return {"text": txt, "page": page}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/inspector/images")
async def api_inspector_images(path: str = Query(...)) -> dict[str, Any]:
    try:
        images = await asyncio.to_thread(list_embedded_images_sync, Path(path))
        return {"images": images}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/inspector/image-bytes")
async def api_inspector_image_bytes(path: str = Query(...), xref: int = Query(...)):
    try:
        raw, mtype = await asyncio.to_thread(get_embedded_image_bytes_sync, Path(path), xref)
        return Response(content=raw, media_type=mtype, headers={"Cache-Control": "public, max-age=300"})
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/inspector/export-images")
async def api_inspector_export_images(req: ExportImagesRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(export_embedded_images_sync, Path(req.path), _get_out_dir(), req.xrefs, req.as_zip)
        append_history(
            title=res["file_name"],
            action="Extragere Imagini",
            file_path=Path(res["file_path"]),
            detail=f"{res['count']} imagini",
            file_type=Path(res["file_path"]).suffix.lstrip(".").upper() or "FOLDER",
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/inspector/tables")
async def api_inspector_tables(path: str = Query(...)) -> dict[str, Any]:
    try:
        tables = await asyncio.to_thread(extract_tables_sync, Path(path))
        return {"tables": tables}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/inspector/export-tables")
async def api_inspector_export_tables(req: ExportTablesRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(
            export_tables_sync, Path(req.path), _get_out_dir(), req.fmt, req.table_index
        )
        append_history(
            title=res["file_name"],
            action=f"Tabele → {res['format']}",
            file_path=Path(res["file_path"]),
            detail=f"{res['tables_count']} tabele",
            file_type=res["format"],
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/inspector/metadata")
async def api_inspector_metadata(req: UpdateMetadataRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(
            update_pdf_metadata_sync,
            Path(req.path),
            req.metadata,
            _get_out_dir(),
            req.sanitize_all,
            req.output_name,
        )
        append_history(
            title=res["file_name"],
            action="Curățare Metadate" if req.sanitize_all else "Editare Metadate",
            file_path=Path(res["file_path"]),
            detail=res["size_label"],
            file_type="PDF",
        )
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ==================== HISTORY ====================
@app.get("/api/history")
async def api_get_history() -> dict[str, Any]:
    return {"history": load_history()}


@app.post("/api/history/remove")
async def api_remove_history(req: RemoveHistoryRequest) -> dict[str, Any]:
    return {"history": remove_history_entry(req.path)}


@app.delete("/api/history")
async def api_clear_history() -> dict[str, Any]:
    clear_history()
    return {"ok": True, "history": []}


# Serve static frontend
app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
