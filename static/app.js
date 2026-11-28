(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  const TOOL_HINTS = {
    select: "Trage cu mouse-ul peste text pentru Copiere, Highlight, Subliniere sau Redactare",
    edit_text: "Apasă pe orice rând de text existent din PDF pentru a-l modifica pe loc",
    add_text: "Apasă oriunde pe pagină pentru a plasa o casetă de text nouă",
    pen: "Ține apăsat și desenează liber pe pagină",
    highlighter: "Trage peste zone sau rânduri cu markerul semitransparent",
    arrow: "Trage pe pagină pentru a desena o săgeată vectorială",
    rect: "Trage pe pagină pentru a desena un chenar / dreptunghi",
    ellipse: "Trage pe pagină pentru a desena un cerc / elipsă",
    whiteout: "Trage peste o zonă pentru a o acoperi cu alb (corector)",
    redact: "Trage peste date sensibile pentru a le șterge definitiv din PDF",
    sticky_note: "Apasă oriunde pe pagină pentru a lipi un Post-it 3D cu colț îndoit și text editabil",
    eraser: "Apasă pe orice desen, marker, sticker sau formă pentru a o șterge",
  };

  const state = {
    view: "studio",
    studioTab: "editor",
    convTab: "compress",
    inspTab: "pages",
    settings: { output_dir: "", theme: "dark", ocr_lang: "latin" },
    history: [],

    // PDF Studio - Interactive Editor
    edPdf: null,          // inspect response
    edPage: 0,
    edZoom: 1.0,
    edTool: "select",
    edColor: "#ef4444",
    edSize: 3,            // px for strokes, mapped to pt for text
    edBold: false,
    edItalic: false,
    edLayoutCache: {},    // { [pageIdx]: { width_pt, height_pt, lines } }
    edPageOps: {},        // { [pageIdx]: [ op, ... ] }
    edRedoStack: {},      // { [pageIdx]: [ op, ... ] }
    edActiveStroke: null, // live pointer drag op
    edPendingSelRects: [],
    edPendingSelText: "",
    sigInkColor: "#0f172a",

    // PDF Studio - Organize
    orgPdf: null,
    orgPages: [],
    dragPageUid: null,

    // PDF Studio - Merge & Split
    mergeFiles: [],
    splitPdf: null,

    // Conversions
    compPdf: null,
    p2pptPdf: null,
    ppt2pFile: null,
    p2iPdf: null,
    i2pImages: [],
    p2wPdf: null,
    w2pDocx: null,

    // OCR
    ocrSource: null,

    // Reader & Inspector
    readerPdf: null,
    readerPage: 0,
    readerZoom: 1.0,
    readerSearch: { query: "", total: 0, pages: {}, matchOrder: [], cursor: 0 },
    readerImages: [],
    readerTables: [],
  };

  // ==================== UTILITIES ====================
  function escHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function showToast(msg, type = "info") {
    const stack = $("#toastStack");
    const el = document.createElement("div");
    el.className = `toast-item ${type}`;
    el.textContent = msg;
    stack.appendChild(el);
    if (type === "success") triggerSparkles();
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transform = "translateY(8px)";
      el.style.transition = "all 0.25s ease";
      setTimeout(() => el.remove(), 260);
    }, 3400);
  }

  function setBusy(active, title = "Se procesează local...", subtitle = "100% offline pe PC-ul tău") {
    const ov = $("#busyOverlay");
    $("#busyTitle").textContent = title;
    $("#busySubtitle").textContent = subtitle;
    ov.hidden = !active;
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, opts);
    if (!res.ok) {
      let detail = `Eroare HTTP ${res.status}`;
      try {
        const j = await res.json();
        detail = j.detail || detail;
      } catch (_) {}
      throw new Error(detail);
    }
    return res.json();
  }

  function postJson(url, payload) {
    return api(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  function pageImgUrl(pdfPath, pageIdx, dpi = 100) {
    return `/api/pdf/page-image?path=${encodeURIComponent(pdfPath)}&page=${pageIdx}&dpi=${dpi}&fmt=jpeg`;
  }

  function fileStreamUrl(fp) {
    return `/api/file-stream?path=${encodeURIComponent(fp)}`;
  }

  async function revealPath(fp) {
    try {
      await postJson("/api/reveal", { path: fp });
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function pickFiles(kind, multi = false) {
    const data = await postJson("/api/pick-files", { kind, multi });
    return data.items || [];
  }

  function renderResultBanner(containerEl, title, filePath, extraSub = "", canOpenPdf = false) {
    containerEl.hidden = false;
    containerEl.innerHTML = `
      <div class="rb-title">${escHtml(title)}</div>
      <div class="rb-sub">${escHtml(extraSub || filePath)}</div>
      <div class="rb-actions">
        <button type="button" class="mini-btn primary-accent" data-act="reveal">Deschide în Explorer</button>
        ${canOpenPdf ? '<button type="button" class="mini-btn" data-act="editor">Editează în Studio</button>' : ""}
        ${canOpenPdf ? '<button type="button" class="mini-btn" data-act="reader">Deschide în Reader</button>' : ""}
      </div>
    `;
    containerEl.querySelector('[data-act="reveal"]').onclick = () => revealPath(filePath);
    const edBtn = containerEl.querySelector('[data-act="editor"]');
    if (edBtn) {
      edBtn.onclick = () => {
        switchView("studio");
        switchStudioTab("editor");
        loadEditorPdf(filePath);
      };
    }
    const rBtn = containerEl.querySelector('[data-act="reader"]');
    if (rBtn) {
      rBtn.onclick = () => {
        switchView("reader");
        loadReaderPdf(filePath);
      };
    }
  }

  function renderPdfHeroCard(containerEl, info) {
    if (!info) {
      containerEl.innerHTML = '<div class="empty-box">Niciun PDF selectat.</div>';
      return;
    }
    containerEl.innerHTML = `
      <div class="loaded-file-summary">
        <img src="${pageImgUrl(info.path, 0, 90)}" alt="Prima pagină" />
        <div class="lfs-info">
          <h4>${escHtml(info.file_name)}</h4>
          <p>${info.page_count} pagini • ${escHtml(info.size_label)} • ${info.total_images} imagini</p>
          ${info.is_probably_scanned ? '<p style="color:var(--amber);margin-top:6px">Detectat ca PDF scanat — recomandat OCR Local!</p>' : ""}
        </div>
      </div>
    `;
  }

  // ==================== THEME & AMBIENT AURORA ====================
  function applyTheme(theme) {
    const t = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", t);
    $("#iconSun").hidden = t !== "dark";
    $("#iconMoon").hidden = t === "dark";
    state.settings.theme = t;
  }

  function initAuroraCanvas() {
    const canvas = $("#auroraCanvas");
    const ctx = canvas.getContext("2d");
    let w = 0, h = 0;
    const resize = () => {
      w = canvas.width = window.innerWidth;
      h = canvas.height = window.innerHeight;
    };
    window.addEventListener("resize", resize);
    resize();

    let t = 0, last = 0;
    function frame(ts) {
      requestAnimationFrame(frame);
      if (ts - last < 55) return;
      last = ts;
      t += 0.008;
      ctx.clearRect(0, 0, w, h);
      const isLight = document.documentElement.getAttribute("data-theme") === "light";
      const alpha = isLight ? 0.08 : 0.14;
      const orbs = [
        { x: w * (0.2 + 0.08 * Math.sin(t)), y: h * (0.18 + 0.06 * Math.cos(t * 0.9)), r: Math.max(w, h) * 0.42, c: `rgba(99, 102, 241, ${alpha})` },
        { x: w * (0.82 + 0.07 * Math.cos(t * 0.8)), y: h * (0.78 + 0.07 * Math.sin(t * 1.1)), r: Math.max(w, h) * 0.44, c: `rgba(139, 92, 246, ${alpha * 0.9})` },
        { x: w * (0.58 + 0.09 * Math.sin(t * 0.6)), y: h * (0.26 + 0.06 * Math.cos(t * 0.7)), r: Math.max(w, h) * 0.34, c: `rgba(56, 189, 248, ${alpha * 0.65})` },
      ];
      for (const o of orbs) {
        const g = ctx.createRadialGradient(o.x, o.y, 0, o.x, o.y, o.r);
        g.addColorStop(0, o.c);
        g.addColorStop(1, "rgba(0,0,0,0)");
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, w, h);
      }
    }
    requestAnimationFrame(frame);
  }

  // ==================== NAVIGATION ====================
  function switchView(viewName) {
    state.view = viewName;
    $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === viewName));
    const map = {
      studio: "#viewStudio",
      convert: "#viewConvert",
      ocr: "#viewOcr",
      reader: "#viewReader",
      history: "#viewHistory",
    };
    $$(".view-pane").forEach((p) => (p.hidden = true));
    const target = $(map[viewName]);
    if (target) target.hidden = false;
    if (viewName === "history") loadHistory();
  }

  function switchStudioTab(tab) {
    state.studioTab = tab;
    $$("#studioSubTabs .seg-tab").forEach((b) => b.classList.toggle("active", b.dataset.studiotab === tab));
    $("#studioPaneEditor").hidden = tab !== "editor";
    $("#studioPaneOrganize").hidden = tab !== "organize";
    $("#studioPaneMerge").hidden = tab !== "merge";
    $("#studioPaneSplit").hidden = tab !== "split";
    if (tab === "split" && !state.splitPdf) {
      if (state.orgPdf) setSplitPdf(state.orgPdf);
      else if (state.edPdf) setSplitPdf(state.edPdf);
    }
    if (tab === "organize" && !state.orgPdf && state.edPdf) {
      loadOrgPdf(state.edPdf.path);
    }
  }

  function switchConvertTab(tab) {
    state.convTab = tab;
    $$("#convertSubTabs .seg-tab").forEach((b) => b.classList.toggle("active", b.dataset.convtab === tab));
    $("#convPaneCompress").hidden = tab !== "compress";
    $("#convPanePdf2Pptx").hidden = tab !== "pdf2pptx";
    $("#convPanePptx2Pdf").hidden = tab !== "pptx2pdf";
    $("#convPanePdf2Img").hidden = tab !== "pdf2img";
    $("#convPaneImg2Pdf").hidden = tab !== "img2pdf";
    $("#convPanePdf2Word").hidden = tab !== "pdf2word";
    $("#convPaneWord2Pdf").hidden = tab !== "word2pdf";
  }

  function switchInspectorTab(tab) {
    state.inspTab = tab;
    $$("#inspectorTabs .insp-tab").forEach((b) => b.classList.toggle("active", b.dataset.insptab === tab));
    $("#inspPanePages").hidden = tab !== "pages";
    $("#inspPaneImages").hidden = tab !== "images";
    $("#inspPaneTables").hidden = tab !== "tables";
    $("#inspPaneMeta").hidden = tab !== "meta";
  }

  // ==================== INTERACTIVE PDF STUDIO EDITOR ====================
  function getPageOps(pIdx = state.edPage) {
    if (!state.edPageOps[pIdx]) state.edPageOps[pIdx] = [];
    return state.edPageOps[pIdx];
  }

  function pushEditorOp(op, pIdx = state.edPage) {
    op.id = op.id || `op_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`;
    getPageOps(pIdx).push(op);
    state.edRedoStack[pIdx] = [];
    updateEditorDirtyDots();
    redrawEditorCanvas();
    renderEditorDomObjects();
  }

  function setEditorTool(tool) {
    if (tool === "signature" || tool === "stamp_img" || tool === "stickers") return;
    state.edTool = tool;
    $$("#edToolsBar .ed-tool-btn").forEach((b) => b.classList.toggle("active", b.dataset.edtool === tool));
    $("#edSelectionMenu").hidden = true;
    $("#edToolHint").textContent = TOOL_HINTS[tool] || "";

    // Smart defaults when switching tools
    if (tool === "highlighter" && state.edColor === "#ef4444") {
      setEditorColor("#facc15");
      $("#edSizeSlider").value = "16";
      state.edSize = 16;
    } else if (tool === "pen" && state.edSize > 12) {
      $("#edSizeSlider").value = "3";
      state.edSize = 3;
    } else if ((tool === "add_text" || tool === "edit_text") && state.edSize < 9) {
      $("#edSizeSlider").value = "14";
      state.edSize = 14;
    }
    updateEditorSizeLabel();
    syncEditorLayerInteractivity();
  }

  function setEditorColor(hex) {
    state.edColor = hex;
    $("#edCustomColor").value = hex;
    $$("#edColorSwatches .swatch-dot").forEach((d) => {
      d.classList.toggle("active", (d.dataset.color || "").toLowerCase() === hex.toLowerCase());
    });
  }

  function updateEditorSizeLabel() {
    const isTxt = state.edTool === "add_text" || state.edTool === "edit_text";
    $("#edSizeTitle").textContent = isTxt ? "Font:" : "Grosime:";
    const val = isTxt ? Math.max(8, state.edSize) : state.edSize;
    $("#edSizeVal").textContent = isTxt ? `${val} pt` : `${val} px`;
  }

  function syncEditorLayerInteractivity() {
    const canvas = $("#edDrawCanvas");
    const txtLayer = $("#edTextSelectLayer");
    const drawTools = ["pen", "highlighter", "arrow", "rect", "ellipse", "whiteout", "redact", "eraser", "add_text", "sticky_note"];

    canvas.style.pointerEvents = drawTools.includes(state.edTool) ? "auto" : "none";
    canvas.style.cursor = state.edTool === "eraser" ? "pointer" : (state.edTool === "add_text" ? "text" : "crosshair");

    txtLayer.classList.remove("mode-select", "mode-edit-text");
    if (state.edTool === "select") txtLayer.classList.add("mode-select");
    else if (state.edTool === "edit_text") txtLayer.classList.add("mode-edit-text");
  }

  async function loadEditorPdf(pdfPath) {
    setBusy(true, "Se încarcă PDF-ul în Editorul Interactiv...", "Extragere text selectabil & pagini HD");
    try {
      const info = await api(`/api/pdf/inspect?path=${encodeURIComponent(pdfPath)}`);
      state.edPdf = info;
      state.edPage = 0;
      state.edZoom = 1.0;
      state.edLayoutCache = {};
      state.edPageOps = {};
      state.edRedoStack = {};
      state.edActiveStroke = null;

      $("#edEmptyState").hidden = true;
      $("#edPageStage").hidden = false;
      $("#edPageNavWrap").hidden = false;
      $("#edStyleStrip").hidden = false;
      $("#edThumbsPanel").hidden = false;
      $("#edOutName").value = `${info.stem} (Editat)`;

      const navPill = $("#navStudioPages");
      navPill.textContent = String(info.page_count);
      navPill.hidden = false;

      renderEditorThumbs();
      await renderEditorCurrentPage();
      syncEditorLayerInteractivity();
      showToast(`Deschis în Editor: ${info.file_name}`, "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setBusy(false);
    }
  }

  function renderEditorThumbs() {
    const list = $("#edThumbsList");
    if (!state.edPdf) return;
    list.innerHTML = "";
    for (let i = 0; i < state.edPdf.page_count; i++) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `ed-thumb-item${i === state.edPage ? " active" : ""}`;
      btn.dataset.pidx = String(i);
      btn.innerHTML = `
        <img src="${pageImgUrl(state.edPdf.path, i, 68)}" loading="lazy" alt="Pag ${i + 1}" />
        <span>Pag. ${i + 1}</span>
        <span class="ed-dirty-dot" hidden></span>
      `;
      btn.onclick = () => {
        state.edPage = i;
        renderEditorCurrentPage();
      };
      list.appendChild(btn);
    }
    updateEditorDirtyDots();
  }

  function updateEditorDirtyDots() {
    $$("#edThumbsList .ed-thumb-item").forEach((b) => {
      const idx = Number(b.dataset.pidx);
      b.classList.toggle("active", idx === state.edPage);
      const dot = b.querySelector(".ed-dirty-dot");
      if (dot) dot.hidden = !(state.edPageOps[idx] && state.edPageOps[idx].length > 0);
    });
  }

  async function ensurePageLayout(pdfPath, pageIdx) {
    const key = `${pdfPath}::${pageIdx}`;
    if (state.edLayoutCache[key]) return state.edLayoutCache[key];
    try {
      const layout = await api(`/api/pdf/page-layout?path=${encodeURIComponent(pdfPath)}&page=${pageIdx}`);
      state.edLayoutCache[key] = layout;
      return layout;
    } catch (_) {
      return { width_pt: 595, height_pt: 842, lines: [] };
    }
  }

  async function renderEditorCurrentPage() {
    if (!state.edPdf) return;
    const pIdx = Math.max(0, Math.min(state.edPdf.page_count - 1, state.edPage));
    state.edPage = pIdx;
    $("#edSelectionMenu").hidden = true;
    $("#edPageReadout").textContent = `${pIdx + 1} / ${state.edPdf.page_count}`;
    $("#edZoomLabel").textContent = `${Math.round(state.edZoom * 100)}%`;
    updateEditorDirtyDots();

    const pageInfo = state.edPdf.pages[pIdx] || { width: 595, height: 842 };
    const dispW = Math.round(pageInfo.width * 1.18 * state.edZoom);
    const dispH = Math.round(pageInfo.height * 1.18 * state.edZoom);
    const dpi = Math.min(250, Math.max(120, Math.round(140 * state.edZoom)));

    const img = $("#edBaseImg");
    img.style.width = `${dispW}px`;
    img.style.height = `${dispH}px`;

    const canvas = $("#edDrawCanvas");
    canvas.width = dispW;
    canvas.height = dispH;

    await new Promise((resolve) => {
      img.onload = resolve;
      img.onerror = resolve;
      img.src = pageImgUrl(state.edPdf.path, pIdx, dpi);
    });

    const layout = await ensurePageLayout(state.edPdf.path, pIdx);
    populateSelectableTextLayer($("#edTextSelectLayer"), layout, dispW, dispH, true);
    redrawEditorCanvas();
    renderEditorDomObjects();
  }

  function populateSelectableTextLayer(container, layout, dispW, dispH, allowClickToEdit = false) {
    container.innerHTML = "";
    const scalePtToPx = dispH / Math.max(1, layout.height_pt || 842);

    for (const ln of layout.lines || []) {
      const span = document.createElement("span");
      span.className = "ed-text-span";
      const leftPx = ln.x0 * dispW;
      const topPx = ln.y0 * dispH;
      const widthPx = Math.max(8, (ln.x1 - ln.x0) * dispW);
      const heightPx = Math.max(10, (ln.y1 - ln.y0) * dispH);
      const fontPx = Math.max(8, ln.font_size_pt * scalePtToPx * 0.94);

      span.style.left = `${leftPx}px`;
      span.style.top = `${topPx}px`;
      span.style.width = `${widthPx}px`;
      span.style.height = `${heightPx}px`;
      span.style.fontSize = `${fontPx}px`;
      span.textContent = ln.text;

      if (allowClickToEdit) {
        span.addEventListener("click", (e) => {
          if (state.edTool !== "edit_text") return;
          e.stopPropagation();
          openInlineReplaceText(ln);
        });
      }
      container.appendChild(span);
    }
  }

  function openInlineReplaceText(lineInfo) {
    const ops = getPageOps();
    // Check if we already created a replace_text box for this exact line
    const existing = ops.find(
      (o) => o.type === "replace_text" && Math.abs(o.x0 - lineInfo.x0) < 0.004 && Math.abs(o.y0 - lineInfo.y0) < 0.004
    );
    if (existing) {
      renderEditorDomObjects(existing.id);
      return;
    }
    const newOp = {
      id: `rep_${Date.now()}`,
      type: "replace_text",
      x0: lineInfo.x0,
      y0: lineInfo.y0,
      x1: Math.min(0.98, Math.max(lineInfo.x1 + 0.04, lineInfo.x0 + 0.14)),
      y1: Math.min(0.99, lineInfo.y1 + 0.006),
      text: lineInfo.text,
      font_size_pt: lineInfo.font_size_pt || 12,
      color: lineInfo.color || "#0f172a",
      bold: Boolean(lineInfo.bold),
      italic: Boolean(lineInfo.italic),
    };
    pushEditorOp(newOp);
    renderEditorDomObjects(newOp.id);
  }

  function redrawEditorCanvas() {
    const canvas = $("#edDrawCanvas");
    if (!canvas || !state.edPdf) return;
    const ctx = canvas.getContext("2d");
    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    const pageInfo = state.edPdf.pages[state.edPage] || { width: 595 };
    const ptToPx = w / Math.max(1, pageInfo.width);

    const allOps = [...getPageOps()];
    if (state.edActiveStroke) allOps.push(state.edActiveStroke);

    for (const op of allOps) {
      ctx.save();
      if (op.type === "pen" || op.type === "highlighter") {
        const pts = op.points || [];
        if (pts.length >= 2) {
          ctx.beginPath();
          ctx.moveTo(pts[0][0] * w, pts[0][1] * h);
          for (let i = 1; i < pts.length; i++) {
            ctx.lineTo(pts[i][0] * w, pts[i][1] * h);
          }
          ctx.strokeStyle = op.color || "#ef4444";
          ctx.lineWidth = (op.width || 3) * ptToPx;
          ctx.lineCap = "round";
          ctx.lineJoin = "round";
          if (op.type === "highlighter") {
            ctx.globalAlpha = 0.36;
            ctx.globalCompositeOperation = "multiply";
          } else {
            ctx.globalAlpha = op.opacity ?? 1.0;
          }
          ctx.stroke();
        }
      } else if (op.type === "text_markup") {
        const rects = op.rects || [];
        for (const r of rects) {
          const rx = r[0] * w, ry = r[1] * h, rw = (r[2] - r[0]) * w, rh = (r[3] - r[1]) * h;
          if (op.subtype === "underline") {
            ctx.strokeStyle = op.color || "#ef4444";
            ctx.lineWidth = Math.max(1.5, 1.4 * ptToPx);
            ctx.beginPath();
            ctx.moveTo(rx, ry + rh);
            ctx.lineTo(rx + rw, ry + rh);
            ctx.stroke();
          } else if (op.subtype === "strikeout") {
            ctx.strokeStyle = op.color || "#ef4444";
            ctx.lineWidth = Math.max(1.5, 1.4 * ptToPx);
            ctx.beginPath();
            ctx.moveTo(rx, ry + rh * 0.52);
            ctx.lineTo(rx + rw, ry + rh * 0.52);
            ctx.stroke();
          } else {
            ctx.fillStyle = op.color || "#facc15";
            ctx.globalAlpha = 0.38;
            ctx.globalCompositeOperation = "multiply";
            ctx.fillRect(rx, ry, rw, rh);
          }
        }
      } else if (op.type === "whiteout" || op.type === "redact") {
        const rx = Math.min(op.x0, op.x1) * w;
        const ry = Math.min(op.y0, op.y1) * h;
        const rw = Math.abs(op.x1 - op.x0) * w;
        const rh = Math.abs(op.y1 - op.y0) * h;
        ctx.fillStyle = op.type === "redact" ? (op.color || "#000000") : "#ffffff";
        ctx.fillRect(rx, ry, rw, rh);
      } else if (op.type === "rect" || op.type === "ellipse") {
        const rx = Math.min(op.x0, op.x1) * w;
        const ry = Math.min(op.y0, op.y1) * h;
        const rw = Math.abs(op.x1 - op.x0) * w;
        const rh = Math.abs(op.y1 - op.y0) * h;
        ctx.strokeStyle = op.color || "#ef4444";
        ctx.lineWidth = (op.width || 2.5) * ptToPx;
        if (op.type === "ellipse") {
          ctx.beginPath();
          ctx.ellipse(rx + rw / 2, ry + rh / 2, Math.max(1, rw / 2), Math.max(1, rh / 2), 0, 0, Math.PI * 2);
          ctx.stroke();
        } else {
          ctx.strokeRect(rx, ry, rw, rh);
        }
      } else if (op.type === "arrow" || op.type === "line") {
        const x0 = op.x0 * w, y0 = op.y0 * h, x1 = op.x1 * w, y1 = op.y1 * h;
        const lw = (op.width || 2.8) * ptToPx;
        ctx.strokeStyle = op.color || "#ef4444";
        ctx.fillStyle = op.color || "#ef4444";
        ctx.lineWidth = lw;
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(x0, y0);
        ctx.lineTo(x1, y1);
        ctx.stroke();
        if (op.type === "arrow") {
          const dx = x1 - x0, dy = y1 - y0;
          const dist = Math.hypot(dx, dy);
          if (dist > 4) {
            const ux = dx / dist, uy = dy / dist;
            const hl = Math.max(10, lw * 3.6);
            const hw = Math.max(6, lw * 2.2);
            ctx.beginPath();
            ctx.moveTo(x1, y1);
            ctx.lineTo(x1 - ux * hl - uy * hw, y1 - uy * hl + ux * hw);
            ctx.lineTo(x1 - ux * hl + uy * hw, y1 - uy * hl - ux * hw);
            ctx.closePath();
            ctx.fill();
          }
        }
      }
      ctx.restore();
    }
  }

  function renderEditorDomObjects(focusOpId = null) {
    const layer = $("#edObjectsLayer");
    if (!layer || !state.edPdf) return;
    layer.innerHTML = "";

    const canvas = $("#edDrawCanvas");
    const w = canvas.width || 600;
    const h = canvas.height || 800;
    const pageInfo = state.edPdf.pages[state.edPage] || { height: 842 };
    const ptToPx = h / Math.max(1, pageInfo.height);

    const ops = getPageOps();
    ops.forEach((op) => {
      if (!["text", "replace_text", "image", "sticky_note"].includes(op.type)) return;

      const box = document.createElement("div");
      box.className = `ed-obj-box${op.type === "replace_text" ? " is-replace" : ""}${op.type === "sticky_note" ? " is-sticky" : ""}`;
      if (op.type === "sticky_note") {
        box.style.background = op.note_color || "#fef08a";
      }
      const syncBoxRect = () => {
        const x0 = Math.min(op.x0, op.x1), y0 = Math.min(op.y0, op.y1);
        const bw = Math.max(0.04, Math.abs(op.x1 - op.x0));
        const bh = Math.max(0.022, Math.abs(op.y1 - op.y0));
        box.style.left = `${x0 * 100}%`;
        box.style.top = `${y0 * 100}%`;
        box.style.width = `${bw * 100}%`;
        box.style.height = `${bh * 100}%`;
      };
      syncBoxRect();

      if (op.type === "image") {
        const im = document.createElement("img");
        im.src = op.data_url;
        box.appendChild(im);
      } else {
        const ta = document.createElement("textarea");
        ta.className = "ed-obj-text-input";
        ta.value = op.text || "";
        ta.placeholder = "Scrie textul...";
        ta.style.fontSize = `${Math.max(9, (op.font_size_pt || 14) * ptToPx)}px`;
        ta.style.color = op.color || "#0f172a";
        ta.style.fontWeight = op.bold ? "700" : "400";
        ta.style.fontStyle = op.italic ? "italic" : "normal";
        ta.addEventListener("input", () => {
          op.text = ta.value;
        });
        ta.addEventListener("mousedown", (e) => e.stopPropagation());
        box.appendChild(ta);
        if (focusOpId && op.id === focusOpId) {
          setTimeout(() => {
            ta.focus();
            ta.select();
          }, 20);
        }
      }

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "ed-obj-del";
      delBtn.textContent = "✕";
      delBtn.title = "Șterge elementul";
      delBtn.onclick = (e) => {
        e.stopPropagation();
        const idx = ops.findIndex((x) => x.id === op.id);
        if (idx !== -1) {
          ops.splice(idx, 1);
          updateEditorDirtyDots();
          renderEditorDomObjects();
        }
      };
      box.appendChild(delBtn);

      const resHandle = document.createElement("div");
      resHandle.className = "ed-obj-resize";
      box.appendChild(resHandle);

      // Drag to move (not allowed on replace_text since replace_text is anchored over original line)
      if (op.type !== "replace_text") {
        box.addEventListener("mousedown", (e) => {
          if (e.target === resHandle || e.target === delBtn) return;
          e.preventDefault();
          const startX = e.clientX, startY = e.clientY;
          const origX0 = op.x0, origY0 = op.y0, origX1 = op.x1, origY1 = op.y1;
          const onMove = (ev) => {
            const dx = (ev.clientX - startX) / w;
            const dy = (ev.clientY - startY) / h;
            const bw = origX1 - origX0, bh = origY1 - origY0;
            op.x0 = Math.max(0, Math.min(1 - bw, origX0 + dx));
            op.y0 = Math.max(0, Math.min(1 - bh, origY0 + dy));
            op.x1 = op.x0 + bw;
            op.y1 = op.y0 + bh;
            syncBoxRect();
          };
          const onUp = () => {
            window.removeEventListener("mousemove", onMove);
            window.removeEventListener("mouseup", onUp);
          };
          window.addEventListener("mousemove", onMove);
          window.addEventListener("mouseup", onUp);
        });
      }

      // Drag corner to resize
      resHandle.addEventListener("mousedown", (e) => {
        e.preventDefault();
        e.stopPropagation();
        const startX = e.clientX, startY = e.clientY;
        const origX1 = op.x1, origY1 = op.y1;
        const onMove = (ev) => {
          const dx = (ev.clientX - startX) / w;
          const dy = (ev.clientY - startY) / h;
          op.x1 = Math.max(op.x0 + 0.04, Math.min(1.0, origX1 + dx));
          op.y1 = Math.max(op.y0 + 0.02, Math.min(1.0, origY1 + dy));
          syncBoxRect();
        };
        const onUp = () => {
          window.removeEventListener("mousemove", onMove);
          window.removeEventListener("mouseup", onUp);
        };
        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
      });

      layer.appendChild(box);
    });
  }

  function hitTestEraser(nx, ny) {
    const ops = getPageOps();
    for (let i = ops.length - 1; i >= 0; i--) {
      const op = ops[i];
      if (op.points && op.points.length) {
        if (op.points.some((p) => Math.hypot(p[0] - nx, p[1] - ny) < 0.025)) {
          ops.splice(i, 1);
          return true;
        }
      } else if (op.rects && op.rects.length) {
        if (op.rects.some((r) => nx >= r[0] && nx <= r[2] && ny >= r[1] && ny <= r[3])) {
          ops.splice(i, 1);
          return true;
        }
      } else if (typeof op.x0 === "number") {
        const minX = Math.min(op.x0, op.x1) - 0.015;
        const maxX = Math.max(op.x0, op.x1) + 0.015;
        const minY = Math.min(op.y0, op.y1) - 0.015;
        const maxY = Math.max(op.y0, op.y1) + 0.015;
        if (nx >= minX && nx <= maxX && ny >= minY && ny <= maxY) {
          ops.splice(i, 1);
          return true;
        }
      }
    }
    return false;
  }

  function setupEditorCanvasEvents() {
    const canvas = $("#edDrawCanvas");
    const getNormPos = (e) => {
      const r = canvas.getBoundingClientRect();
      return [
        Math.max(0, Math.min(1, (e.clientX - r.left) / Math.max(1, r.width))),
        Math.max(0, Math.min(1, (e.clientY - r.top) / Math.max(1, r.height))),
      ];
    };

    canvas.addEventListener("pointerdown", (e) => {
      if (!state.edPdf) return;
      const [nx, ny] = getNormPos(e);
      const pageInfo = state.edPdf.pages[state.edPage] || { width: 595 };
      const pxToPt = pageInfo.width / Math.max(1, canvas.width);

      if (state.edTool === "eraser") {
        if (hitTestEraser(nx, ny)) {
          updateEditorDirtyDots();
          redrawEditorCanvas();
          renderEditorDomObjects();
        }
        return;
      }

      if (state.edTool === "sticky_note") {
        const newNote = {
          id: `note_${Date.now()}`,
          type: "sticky_note",
          x0: nx,
          y0: ny,
          x1: Math.min(0.96, nx + 0.24),
          y1: Math.min(0.96, ny + 0.17),
          text: "Notiță...",
          note_color: "#fef08a",
          font_size_pt: 11.5,
        };
        pushEditorOp(newNote);
        renderEditorDomObjects(newNote.id);
        return;
      }

      if (state.edTool === "add_text") {
        const fsize = Math.max(8, state.edSize);
        const newOp = {
          id: `txt_${Date.now()}`,
          type: "text",
          x0: nx,
          y0: ny,
          x1: Math.min(0.96, nx + 0.28),
          y1: Math.min(0.97, ny + 0.065),
          text: "",
          font_size_pt: fsize,
          color: state.edColor,
          bold: state.edBold,
          italic: state.edItalic,
        };
        pushEditorOp(newOp);
        renderEditorDomObjects(newOp.id);
        return;
      }

      canvas.setPointerCapture(e.pointerId);
      const strokePt = Math.max(0.8, state.edSize * pxToPt);

      if (state.edTool === "pen" || state.edTool === "highlighter") {
        state.edActiveStroke = {
          type: state.edTool,
          color: state.edColor,
          width: strokePt,
          opacity: state.edTool === "highlighter" ? 0.38 : 1.0,
          points: [[nx, ny]],
        };
      } else if (["arrow", "rect", "ellipse", "whiteout", "redact"].includes(state.edTool)) {
        state.edActiveStroke = {
          type: state.edTool,
          color: state.edTool === "redact" ? "#000000" : state.edColor,
          width: strokePt,
          opacity: 1.0,
          x0: nx,
          y0: ny,
          x1: nx,
          y1: ny,
        };
      }
    });

    canvas.addEventListener("pointermove", (e) => {
      if (!state.edActiveStroke) return;
      const [nx, ny] = getNormPos(e);
      if (state.edActiveStroke.points) {
        const pts = state.edActiveStroke.points;
        const last = pts[pts.length - 1];
        if (Math.hypot(nx - last[0], ny - last[1]) > 0.002) {
          pts.push([nx, ny]);
          redrawEditorCanvas();
        }
      } else {
        state.edActiveStroke.x1 = nx;
        state.edActiveStroke.y1 = ny;
        redrawEditorCanvas();
      }
    });

    const finishStroke = () => {
      if (!state.edActiveStroke) return;
      const op = state.edActiveStroke;
      state.edActiveStroke = null;
      if (op.points && op.points.length < 2) {
        op.points.push([op.points[0][0] + 0.002, op.points[0][1] + 0.002]);
      }
      if (!op.points && Math.hypot(op.x1 - op.x0, op.y1 - op.y0) < 0.005) {
        redrawEditorCanvas();
        return;
      }
      pushEditorOp(op);
    };

    canvas.addEventListener("pointerup", finishStroke);
    canvas.addEventListener("pointercancel", finishStroke);

    // Text Selection Floating Toolbar inside Editor
    $("#edTextSelectLayer").addEventListener("mouseup", () => {
      if (state.edTool !== "select" || !state.edPdf) return;
      setTimeout(() => {
        const sel = window.getSelection();
        const txt = (sel?.toString() || "").trim();
        if (!txt || !sel.rangeCount) {
          $("#edSelectionMenu").hidden = true;
          return;
        }
        const range = sel.getRangeAt(0);
        const stageRect = $("#edPageStage").getBoundingClientRect();
        const clientRects = Array.from(range.getClientRects()).filter((r) => r.width > 2 && r.height > 2);
        if (!clientRects.length) return;

        state.edPendingSelText = txt;
        state.edPendingSelRects = clientRects.map((r) => [
          Math.max(0, (r.left - stageRect.left) / stageRect.width),
          Math.max(0, (r.top - stageRect.top) / stageRect.height),
          Math.min(1, (r.right - stageRect.left) / stageRect.width),
          Math.min(1, (r.bottom - stageRect.top) / stageRect.height),
        ]);

        const first = clientRects[0];
        const menu = $("#edSelectionMenu");
        menu.style.left = `${Math.max(80, Math.min(stageRect.width - 80, (first.left + first.right) / 2 - stageRect.left))}px`;
        menu.style.top = `${Math.max(36, first.top - stageRect.top)}px`;
        menu.hidden = false;
      }, 15);
    });
  }

  // Signature Pad Modal & Quick Stamps
  function setupSignatureAndStamps() {
    const modal = $("#signatureModal");
    const sigCanvas = $("#sigPadCanvas");
    const sctx = sigCanvas.getContext("2d");
    let drawing = false;
    let hasInk = false;

    const clearPad = () => {
      sctx.clearRect(0, 0, sigCanvas.width, sigCanvas.height);
      hasInk = false;
    };

    const getPadPos = (e) => {
      const r = sigCanvas.getBoundingClientRect();
      return [
        ((e.clientX - r.left) / r.width) * sigCanvas.width,
        ((e.clientY - r.top) / r.height) * sigCanvas.height,
      ];
    };

    sigCanvas.addEventListener("pointerdown", (e) => {
      sigCanvas.setPointerCapture(e.pointerId);
      drawing = true;
      hasInk = true;
      const [x, y] = getPadPos(e);
      sctx.beginPath();
      sctx.moveTo(x, y);
      sctx.strokeStyle = state.sigInkColor;
      sctx.lineWidth = 3.2;
      sctx.lineCap = "round";
      sctx.lineJoin = "round";
    });
    sigCanvas.addEventListener("pointermove", (e) => {
      if (!drawing) return;
      const [x, y] = getPadPos(e);
      sctx.lineTo(x, y);
      sctx.stroke();
    });
    const stopSig = () => (drawing = false);
    sigCanvas.addEventListener("pointerup", stopSig);
    sigCanvas.addEventListener("pointercancel", stopSig);

    $$(".sig-ink").forEach((b) => {
      b.onclick = () => {
        state.sigInkColor = b.dataset.ink;
        $$(".sig-ink").forEach((x) => x.classList.toggle("active", x === b));
      };
    });

    $("#btnEdOpenSigModal").onclick = () => {
      if (!state.edPdf) {
        showToast("Deschide mai întâi un PDF în Editor.", "error");
        return;
      }
      clearPad();
      $("#btnSigUseSaved").hidden = !localStorage.getItem("aura_docs_saved_sig");
      modal.hidden = false;
    };
    $("#btnCloseSigModal").onclick = () => (modal.hidden = true);
    $("#btnSigClear").onclick = clearPad;

    const placeDataUrlOnPage = (dataUrl, wNorm = 0.26, hNorm = 0.095) => {
      pushEditorOp({
        type: "image",
        x0: 0.58,
        y0: 0.78,
        x1: Math.min(0.95, 0.58 + wNorm),
        y1: Math.min(0.95, 0.78 + hNorm),
        data_url: dataUrl,
      });
      showToast("Element plasat pe pagină! Îl poți muta sau redimensiona din colț.", "success");
    };

    $("#btnSigUseSaved").onclick = () => {
      const saved = localStorage.getItem("aura_docs_saved_sig");
      if (saved) {
        modal.hidden = true;
        placeDataUrlOnPage(saved);
      }
    };

    $("#btnSigPlace").onclick = () => {
      if (!hasInk) {
        showToast("Desenează semnătura pe suprafața albă.", "error");
        return;
      }
      // Auto-crop transparent bounds around signature for clean placement
      const imgData = sctx.getImageData(0, 0, sigCanvas.width, sigCanvas.height);
      const d = imgData.data;
      let minX = sigCanvas.width, minY = sigCanvas.height, maxX = 0, maxY = 0;
      for (let y = 0; y < sigCanvas.height; y++) {
        for (let x = 0; x < sigCanvas.width; x++) {
          if (d[(y * sigCanvas.width + x) * 4 + 3] > 15) {
            if (x < minX) minX = x;
            if (y < minY) minY = y;
            if (x > maxX) maxX = x;
            if (y > maxY) maxY = y;
          }
        }
      }
      const pad = 8;
      minX = Math.max(0, minX - pad);
      minY = Math.max(0, minY - pad);
      const cw = Math.max(20, Math.min(sigCanvas.width - minX, maxX - minX + pad * 2));
      const ch = Math.max(20, Math.min(sigCanvas.height - minY, maxY - minY + pad * 2));
      const out = document.createElement("canvas");
      out.width = cw;
      out.height = ch;
      out.getContext("2d").drawImage(sigCanvas, minX, minY, cw, ch, 0, 0, cw, ch);
      const dataUrl = out.toDataURL("image/png");
      try {
        localStorage.setItem("aura_docs_saved_sig", dataUrl);
      } catch (_) {}
      modal.hidden = true;
      placeDataUrlOnPage(dataUrl, 0.25, 0.09);
    };

    // Insert image from PC onto page
    $("#btnEdInsertImage").onclick = async () => {
      if (!state.edPdf) {
        showToast("Deschide mai întâi un PDF în Editor.", "error");
        return;
      }
      const items = await pickFiles("images", false);
      if (!items.length) return;
      const resp = await fetch(fileStreamUrl(items[0].path));
      const blob = await resp.blob();
      const reader = new FileReader();
      reader.onload = () => placeDataUrlOnPage(reader.result, 0.24, 0.16);
      reader.readAsDataURL(blob);
    };

    // Quick Vector Stamp generator
    $("#edQuickStampSelect").addEventListener("change", (e) => {
      const val = e.target.value;
      e.target.value = "";
      if (!val || !state.edPdf) return;
      const [label, col] = val.split("|");
      const c = document.createElement("canvas");
      c.width = 420;
      c.height = 120;
      const g = c.getContext("2d");
      g.strokeStyle = col;
      g.fillStyle = col;
      g.lineWidth = 6;
      g.strokeRect(10, 10, 400, 100);
      g.lineWidth = 2;
      g.strokeRect(18, 18, 384, 84);
      g.font = "bold 36px 'Space Grotesk', 'Segoe UI', Arial, sans-serif";
      g.textAlign = "center";
      g.textBaseline = "middle";
      g.fillText(label, 210, 62);
      placeDataUrlOnPage(c.toDataURL("image/png"), 0.26, 0.065);
    });
  }

  async function saveEditedPdf() {
    if (!state.edPdf) {
      showToast("Niciun PDF deschis în Editor.", "error");
      return;
    }
    const nonEmpty = {};
    let totalOps = 0;
    for (const [k, arr] of Object.entries(state.edPageOps)) {
      if (arr && arr.length) {
        nonEmpty[k] = arr;
        totalOps += arr.length;
      }
    }
    if (totalOps === 0) {
      showToast("Nu ai făcut încă nicio modificare pe pagini.", "error");
      return;
    }

    setBusy(true, "Se aplică modificările vectoriale în PDF...", `${totalOps} elemente adăugate / editate`);
    try {
      const res = await postJson("/api/pdf/save-edits", {
        path: state.edPdf.path,
        edits_by_page: nonEmpty,
        output_name: $("#edOutName").value.trim() || `${state.edPdf.stem} (Editat)`,
      });
      showToast(`PDF salvat: ${res.file_name} (${res.size_label})!`, "success");
      loadHistory();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setBusy(false);
    }
  }

  // ==================== ORGANIZE / MERGE / SPLIT ====================
  async function loadOrgPdf(pdfPath) {
    setBusy(true, "Se încarcă paginile PDF...", "Generare miniaturi live");
    try {
      const info = await api(`/api/pdf/inspect?path=${encodeURIComponent(pdfPath)}`);
      state.orgPdf = info;
      state.orgPages = info.pages.map((p, i) => ({
        uid: `pg_${Date.now()}_${i}`,
        index: p.index,
        rotation: p.rotation || 0,
        selected: false,
      }));
      $("#orgDocMeta").hidden = false;
      $("#orgActionBar").hidden = false;
      $("#orgEmptyState").hidden = true;
      $("#orgPagesGrid").hidden = false;
      $("#orgDocName").textContent = info.file_name;
      $("#orgDocStats").textContent = `${info.page_count} pagini • ${info.size_label}`;
      $("#orgOutName").value = `${info.stem} (Reordonat)`;
      const navPill = $("#navStudioPages");
      navPill.textContent = String(info.page_count);
      navPill.hidden = false;
      renderOrgPages();
      if (!state.splitPdf) setSplitPdf(info);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setBusy(false);
    }
  }

  function renderOrgPages() {
    const grid = $("#orgPagesGrid");
    if (!state.orgPdf || !state.orgPages.length) {
      grid.innerHTML = '<div class="empty-box" style="grid-column:1/-1">Toate paginile au fost șterse. Apasă <strong>Resetează</strong> pentru a reveni.</div>';
      $("#btnOrgExtractSel").hidden = true;
      return;
    }

    const selectedCount = state.orgPages.filter((p) => p.selected).length;
    const extBtn = $("#btnOrgExtractSel");
    extBtn.hidden = selectedCount === 0;
    extBtn.textContent = `Extrage Selecția (${selectedCount})`;
    $("#orgDocStats").textContent = `${state.orgPages.length} pagini active • ${state.orgPdf.size_label}`;

    grid.innerHTML = "";
    state.orgPages.forEach((pg, pos) => {
      const card = document.createElement("div");
      card.className = `page-thumb-card${pg.selected ? " selected" : ""}`;
      card.draggable = true;
      card.dataset.uid = pg.uid;

      const origRot = state.orgPdf.pages[pg.index]?.rotation || 0;
      const visualDelta = (pg.rotation - origRot + 360) % 360;

      card.innerHTML = `
        <div class="ptc-img-wrap">
          <img src="${pageImgUrl(state.orgPdf.path, pg.index, 95)}" loading="lazy" style="transform:rotate(${visualDelta}deg)" alt="Pagina ${pos + 1}" />
          <span class="ptc-badge">#${pos + 1}${pg.rotation ? ` • ${pg.rotation}°` : ""}</span>
          <input type="checkbox" class="ptc-check" ${pg.selected ? "checked" : ""} title="Selectează pagina" />
        </div>
        <div class="ptc-actions">
          <button type="button" class="ptc-btn" data-act="rot" title="Rotește 90°">↻ 90°</button>
          <button type="button" class="ptc-btn" data-act="dup" title="Duplică pagina">⧉</button>
          <button type="button" class="ptc-btn del" data-act="del" title="Șterge pagina">✕</button>
        </div>
      `;

      card.querySelector(".ptc-check").addEventListener("change", (e) => {
        pg.selected = e.target.checked;
        renderOrgPages();
      });
      card.querySelector('[data-act="rot"]').onclick = () => {
        pg.rotation = (pg.rotation + 90) % 360;
        renderOrgPages();
      };
      card.querySelector('[data-act="dup"]').onclick = () => {
        const clone = { ...pg, uid: `pg_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`, selected: false };
        state.orgPages.splice(pos + 1, 0, clone);
        renderOrgPages();
      };
      card.querySelector('[data-act="del"]').onclick = () => {
        state.orgPages.splice(pos, 1);
        renderOrgPages();
      };

      card.addEventListener("dragstart", (e) => {
        state.dragPageUid = pg.uid;
        card.classList.add("dragging");
        e.dataTransfer.effectAllowed = "move";
      });
      card.addEventListener("dragend", () => {
        card.classList.remove("dragging");
        $$(".page-thumb-card.drag-over").forEach((el) => el.classList.remove("drag-over"));
      });
      card.addEventListener("dragover", (e) => {
        e.preventDefault();
        if (state.dragPageUid && state.dragPageUid !== pg.uid) card.classList.add("drag-over");
      });
      card.addEventListener("dragleave", () => card.classList.remove("drag-over"));
      card.addEventListener("drop", (e) => {
        e.preventDefault();
        card.classList.remove("drag-over");
        const fromIdx = state.orgPages.findIndex((x) => x.uid === state.dragPageUid);
        const toIdx = state.orgPages.findIndex((x) => x.uid === pg.uid);
        if (fromIdx !== -1 && toIdx !== -1 && fromIdx !== toIdx) {
          const [moved] = state.orgPages.splice(fromIdx, 1);
          state.orgPages.splice(toIdx, 0, moved);
          renderOrgPages();
        }
        state.dragPageUid = null;
      });

      grid.appendChild(card);
    });
  }

  async function saveOrganizedPdf(onlySelected = false) {
    if (!state.orgPdf) return;
    const list = onlySelected ? state.orgPages.filter((p) => p.selected) : state.orgPages;
    if (!list.length) {
      showToast("Selectează cel puțin o pagină.", "error");
      return;
    }
    const outName = onlySelected
      ? `${state.orgPdf.stem} (Selecție ${list.length} pag)`
      : ($("#orgOutName").value.trim() || `${state.orgPdf.stem} (Reordonat)`);

    setBusy(true, "Se salvează PDF-ul reorganizat...", `${list.length} pagini`);
    try {
      const res = await postJson("/api/pdf/organize", {
        path: state.orgPdf.path,
        operations: list.map((p) => ({ index: p.index, rotation: p.rotation })),
        output_name: outName,
      });
      showToast(`Salvat: ${res.file_name} (${res.size_label})`, "success");
      loadHistory();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setBusy(false);
    }
  }

  async function addMergePdfs(items) {
    setBusy(true, "Se analizează PDF-urile...");
    try {
      for (const it of items) {
        if (!it.path.toLowerCase().endsWith(".pdf")) continue;
        const info = await api(`/api/pdf/inspect?path=${encodeURIComponent(it.path)}`);
        state.mergeFiles.push({
          path: info.path,
          file_name: info.file_name,
          page_count: info.page_count,
          size_label: info.size_label,
        });
      }
      renderMergeList();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setBusy(false);
    }
  }

  function renderMergeList() {
    const listEl = $("#mergeFilesList");
    $("#mergeStatFiles").textContent = String(state.mergeFiles.length);
    const totalPages = state.mergeFiles.reduce((acc, f) => acc + (f.page_count || 0), 0);
    $("#mergeStatPages").textContent = String(totalPages);

    if (!state.mergeFiles.length) {
      listEl.innerHTML = `
        <div class="conv-flow-3d" data-pickbtn="btnMergeAddPdfs">
          <div class="cf-visual-row tilt-3d">
            <div class="cf-tile-3d is-pdf rot-l"><span class="cf-corner"></span><strong>PDF 1</strong><small>+ PDF 2</small></div>
            <div class="cf-bridge"><span class="cf-pill">MERGE UNIRE</span><div class="cf-arrows"><span>›</span><span>›</span><span>›</span></div></div>
            <div class="cf-tile-3d is-zip rot-r"><span class="cf-corner"></span><strong>PDF</strong><small>COMPLET</small></div>
          </div>
          <h4>Combină Mai Multe PDF-uri într-un Singur Document</h4>
          <p>Apasă aici pentru a selecta 2 sau mai multe fișiere PDF din PC</p>
        </div>`;
      return;
    }
    listEl.innerHTML = "";
    state.mergeFiles.forEach((f, idx) => {
      const row = document.createElement("div");
      row.className = "merge-item";
      row.innerHTML = `
        <img src="${pageImgUrl(f.path, 0, 64)}" alt="" />
        <div class="merge-item-meta">
          <strong>${idx + 1}. ${escHtml(f.file_name)}</strong>
          <span>${f.page_count} pagini • ${escHtml(f.size_label)}</span>
        </div>
        <div class="btn-group">
          <button type="button" class="icon-btn" data-act="up" title="Mută sus">↑</button>
          <button type="button" class="icon-btn" data-act="down" title="Mută jos">↓</button>
          <button type="button" class="icon-btn" data-act="del" title="Scoate">✕</button>
        </div>
      `;
      row.querySelector('[data-act="up"]').onclick = () => {
        if (idx > 0) {
          [state.mergeFiles[idx - 1], state.mergeFiles[idx]] = [state.mergeFiles[idx], state.mergeFiles[idx - 1]];
          renderMergeList();
        }
      };
      row.querySelector('[data-act="down"]').onclick = () => {
        if (idx < state.mergeFiles.length - 1) {
          [state.mergeFiles[idx + 1], state.mergeFiles[idx]] = [state.mergeFiles[idx], state.mergeFiles[idx + 1]];
          renderMergeList();
        }
      };
      row.querySelector('[data-act="del"]').onclick = () => {
        state.mergeFiles.splice(idx, 1);
        renderMergeList();
      };
      listEl.appendChild(row);
    });
  }

  function setSplitPdf(info) {
    state.splitPdf = info;
    $("#splitSourceSub").textContent = `${info.file_name} (${info.page_count} pagini)`;
    renderPdfHeroCard($("#splitPreviewArea"), info);
    if (!$("#splitRangesInput").value.trim() && info.page_count >= 2) {
      const mid = Math.ceil(info.page_count / 2);
      $("#splitRangesInput").value = `1-${mid}, ${mid + 1}-${info.page_count}`;
    }
  }

  // ==================== 2. COMPRESSION & CONVERSIONS ====================
  async function loadConvertPdf(targetSlot, pdfPath) {
    setBusy(true, "Se analizează PDF-ul...");
    try {
      const info = await api(`/api/pdf/inspect?path=${encodeURIComponent(pdfPath)}`);
      if (targetSlot === "compress") {
        state.compPdf = info;
        renderPdfHeroCard($("#compFileHero"), info);
        $("#compResultCompare").hidden = true;
      } else if (targetSlot === "pdf2pptx") {
        state.p2pptPdf = info;
        renderPdfHeroCard($("#p2pptFileHero"), info);
        $("#p2pptResultBox").hidden = true;
      } else if (targetSlot === "pdf2img") {
        state.p2iPdf = info;
        renderPdfHeroCard($("#p2iFileHero"), info);
        $("#p2iResultBox").hidden = true;
      } else if (targetSlot === "pdf2word") {
        state.p2wPdf = info;
        renderPdfHeroCard($("#p2wFileHero"), info);
        $("#p2wResultBox").hidden = true;
        $("#p2wTextPreview").hidden = true;
      }
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setBusy(false);
    }
  }

  function setPptxFile(item) {
    state.ppt2pFile = item;
    $("#ppt2pResultBox").hidden = true;
    $("#ppt2pFileHero").innerHTML = `
      <div class="loaded-file-summary">
        <div class="lfs-icon" style="background:rgba(249,115,22,0.16);color:#fb923c">PPTX</div>
        <div class="lfs-info">
          <h4>${escHtml(item.file_name)}</h4>
          <p>${escHtml(item.size_label || "")} • Gata pentru conversie offline în PDF</p>
        </div>
      </div>
    `;
  }

  function renderI2pGrid() {
    const grid = $("#i2pGrid");
    if (!state.i2pImages.length) {
      grid.innerHTML = `
        <div class="conv-flow-3d" data-pickbtn="btnI2pAddImgs" style="grid-column:1/-1">
          <div class="cf-visual-row tilt-3d">
            <div class="cf-tile-3d is-img rot-l"><span class="cf-corner"></span><strong>IMG</strong><small>PNG • JPG</small></div>
            <div class="cf-bridge"><span class="cf-pill">ALBUM A4 / AUTO</span><div class="cf-arrows"><span>›</span><span>›</span><span>›</span></div></div>
            <div class="cf-tile-3d is-pdf rot-r"><span class="cf-corner"></span><strong>PDF</strong><small>MULTI-PAG</small></div>
          </div>
          <h4>Transformă Fotografii &amp; Scanări în PDF</h4>
          <p>Apasă aici pentru a selecta una sau mai multe imagini (PNG, JPG, WebP, BMP)</p>
        </div>`;
      return;
    }
    grid.innerHTML = "";
    state.i2pImages.forEach((img, idx) => {
      const card = document.createElement("div");
      card.className = "i2p-card";
      card.innerHTML = `
        <img src="${fileStreamUrl(img.path)}" alt="" />
        <div class="i2p-name" title="${escHtml(img.file_name)}">${idx + 1}. ${escHtml(img.file_name)}</div>
        <div class="ptc-actions">
          <button type="button" class="ptc-btn" data-act="left">←</button>
          <button type="button" class="ptc-btn" data-act="right">→</button>
          <button type="button" class="ptc-btn del" data-act="del">✕</button>
        </div>
      `;
      card.querySelector('[data-act="left"]').onclick = () => {
        if (idx > 0) {
          [state.i2pImages[idx - 1], state.i2pImages[idx]] = [state.i2pImages[idx], state.i2pImages[idx - 1]];
          renderI2pGrid();
        }
      };
      card.querySelector('[data-act="right"]').onclick = () => {
        if (idx < state.i2pImages.length - 1) {
          [state.i2pImages[idx + 1], state.i2pImages[idx]] = [state.i2pImages[idx], state.i2pImages[idx + 1]];
          renderI2pGrid();
        }
      };
      card.querySelector('[data-act="del"]').onclick = () => {
        state.i2pImages.splice(idx, 1);
        renderI2pGrid();
      };
      grid.appendChild(card);
    });
  }

  function setWordDocx(item) {
    state.w2pDocx = item;
    $("#w2pResultBox").hidden = true;
    $("#w2pFileHero").innerHTML = `
      <div class="loaded-file-summary">
        <div class="lfs-icon">DOCX</div>
        <div class="lfs-info">
          <h4>${escHtml(item.file_name)}</h4>
          <p>${escHtml(item.size_label || "")} • Gata pentru conversie offline în PDF</p>
        </div>
      </div>
    `;
  }

  // ==================== 3. OCR LOCAL OFFLINE ====================
  async function loadOcrSource(item) {
    const ext = (item.ext || "").toLowerCase() || (item.path.toLowerCase().endsWith(".pdf") ? ".pdf" : ".png");
    const isPdf = ext === ".pdf";
    let pageCount = 1;
    if (isPdf) {
      try {
        const info = await api(`/api/pdf/inspect?path=${encodeURIComponent(item.path)}`);
        pageCount = info.page_count;
      } catch (_) {}
    }

    state.ocrSource = { ...item, ext, isPdf, page_count: pageCount };
    $("#ocrEmptyDrop").hidden = true;
    const imgEl = $("#ocrPreviewImg");
    imgEl.hidden = false;
    imgEl.src = isPdf ? pageImgUrl(item.path, 0, 110) : fileStreamUrl(item.path);

    const pill = $("#ocrSourcePill");
    pill.hidden = false;
    pill.textContent = isPdf ? `${item.file_name} (${pageCount} pag.)` : item.file_name;

    $("#ocrPdfPagesCell").hidden = !isPdf;
    $("#btnOcrSearchablePdf").hidden = !isPdf;
    $("#ocrPdfResultBox").hidden = true;
  }

  async function handleClipboardBlob(blob) {
    const reader = new FileReader();
    reader.onload = async () => {
      setBusy(true, "Se încarcă imaginea din Clipboard...");
      try {
        const res = await postJson("/api/stage-clipboard-image", { data_url: reader.result });
        if (res.item) {
          switchView("ocr");
          await loadOcrSource(res.item);
          showToast("Screenshot lipit din Clipboard! Apasă Extrage Textul.", "success");
        }
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };
    reader.readAsDataURL(blob);
  }

  // ==================== 4. PDF READER & INSPECTOR ====================
  async function loadReaderPdf(pdfPath) {
    setBusy(true, "Se deschide documentul în Reader...");
    try {
      const info = await api(`/api/pdf/inspect?path=${encodeURIComponent(pdfPath)}`);
      state.readerPdf = info;
      state.readerPage = 0;
      state.readerZoom = 1.0;
      state.readerSearch = { query: "", total: 0, pages: {}, matchOrder: [], cursor: 0 };
      state.readerTables = [];

      $("#readerEmptyState").hidden = true;
      $("#readerPageFrame").hidden = false;
      $("#readerNavGroup").hidden = false;
      $("#readerSearchGroup").hidden = false;
      $("#readerQuickFooter").hidden = false;

      $("#readerDocTitle").textContent = info.file_name;
      $("#readerPageTotal").textContent = `/ ${info.page_count}`;
      $("#readerPageInput").max = String(info.page_count);
      $("#readerFooterInfo").textContent = `${info.page_count} pagini • ${info.size_label} • ${info.total_images} imagini`;
      $("#readerSearchInput").value = "";
      $("#readerSearchHits").hidden = true;
      $("#btnReaderSearchNext").hidden = true;
      $("#btnReaderSearchClear").hidden = true;
      $("#metaResultBox").hidden = true;

      const m = info.metadata || {};
      $("#metaInTitle").value = m.title || "";
      $("#metaInAuthor").value = m.author || "";
      $("#metaInSubject").value = m.subject || "";
      $("#metaInKeywords").value = m.keywords || "";
      $("#metaInCreator").value = m.creator || "";
      $("#metaInProducer").value = m.producer || "";

      $("#inspTblCount").textContent = "0";
      $("#tablesExportBtns").hidden = true;
      $("#inspTablesList").innerHTML = '<div class="empty-box">Apasă <strong>Scanează Tabele</strong> pentru a detecta tabelele structurate din acest PDF.</div>';

      renderReaderThumbnails();
      await renderReaderCurrentPage();
      loadInspectorImages();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setBusy(false);
    }
  }

  function renderReaderThumbnails() {
    const wrap = $("#readerThumbsList");
    if (!state.readerPdf) return;
    wrap.innerHTML = "";
    const count = state.readerPdf.page_count;
    for (let i = 0; i < count; i++) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `r-thumb-btn${i === state.readerPage ? " active" : ""}`;
      btn.dataset.pidx = String(i);
      btn.innerHTML = `
        <img src="${pageImgUrl(state.readerPdf.path, i, 72)}" loading="lazy" alt="Pag ${i + 1}" />
        <span>Pag. ${i + 1}</span>
      `;
      btn.onclick = () => {
        state.readerPage = i;
        renderReaderCurrentPage();
      };
      wrap.appendChild(btn);
    }
  }

  async function renderReaderCurrentPage() {
    if (!state.readerPdf) return;
    const idx = Math.max(0, Math.min(state.readerPdf.page_count - 1, state.readerPage));
    state.readerPage = idx;
    $("#readerPageInput").value = String(idx + 1);
    $("#readerZoomVal").textContent = `${Math.round(state.readerZoom * 100)}%`;

    const img = $("#readerPageImg");
    const dpi = Math.min(260, Math.max(110, Math.round(135 * state.readerZoom)));
    const pageMeta = state.readerPdf.pages[idx] || { width: 595, height: 842 };
    const displayWidth = Math.round(pageMeta.width * 1.15 * state.readerZoom);
    const displayHeight = Math.round(pageMeta.height * 1.15 * state.readerZoom);
    img.style.width = `${displayWidth}px`;
    img.src = pageImgUrl(state.readerPdf.path, idx, dpi);

    $$("#readerThumbsList .r-thumb-btn").forEach((b) => {
      b.classList.toggle("active", Number(b.dataset.pidx) === idx);
    });

    const layout = await ensurePageLayout(state.readerPdf.path, idx);
    populateSelectableTextLayer($("#readerTextLayer"), layout, displayWidth, displayHeight, false);
    renderReaderHighlights();
  }

  function renderReaderHighlights() {
    const layer = $("#readerHighlightLayer");
    layer.innerHTML = "";
    const hits = state.readerSearch.pages[String(state.readerPage)] || [];
    for (const h of hits) {
      const box = document.createElement("div");
      box.className = "search-hl-box";
      box.style.left = `${h.x0 * 100}%`;
      box.style.top = `${h.y0 * 100}%`;
      box.style.width = `${Math.max(0.5, (h.x1 - h.x0) * 100)}%`;
      box.style.height = `${Math.max(0.5, (h.y1 - h.y0) * 100)}%`;
      layer.appendChild(box);
    }
  }

  async function loadInspectorImages() {
    if (!state.readerPdf) return;
    try {
      const data = await api(`/api/inspector/images?path=${encodeURIComponent(state.readerPdf.path)}`);
      const imgs = data.images || [];
      state.readerImages = imgs;
      $("#inspImgCount").textContent = String(imgs.length);
      $("#inspImgSummary").textContent = imgs.length ? `${imgs.length} imagini detectate` : "Fără imagini încorporate";
      $("#btnExportAllImages").hidden = imgs.length === 0;

      const grid = $("#inspImagesGrid");
      if (!imgs.length) {
        grid.innerHTML = '<div class="empty-box" style="grid-column:1/-1">Nu există imagini încorporate în acest PDF.</div>';
        return;
      }
      grid.innerHTML = "";
      imgs.forEach((im) => {
        const card = document.createElement("div");
        card.className = "insp-img-card";
        const srcUrl = `/api/inspector/image-bytes?path=${encodeURIComponent(state.readerPdf.path)}&xref=${im.xref}`;
        card.innerHTML = `
          <img src="${srcUrl}" loading="lazy" alt="Img" />
          <div class="insp-img-meta">Pag.${im.page} • ${im.width}×${im.height} • ${im.size_label}</div>
          <button type="button" class="mini-btn" data-act="save">Salvează</button>
        `;
        card.querySelector('[data-act="save"]').onclick = async () => {
          try {
            const res = await postJson("/api/inspector/export-images", {
              path: state.readerPdf.path,
              xrefs: [im.xref],
              as_zip: false,
            });
            showToast(`Salvată imaginea: ${res.file_name}`, "success");
            loadHistory();
          } catch (err) {
            showToast(err.message, "error");
          }
        };
        grid.appendChild(card);
      });
    } catch (_) {}
  }

  async function detectInspectorTables() {
    if (!state.readerPdf) {
      showToast("Deschide mai întâi un PDF în Reader.", "error");
      return;
    }
    setBusy(true, "Se scanează tabelele structurate...", "Analiză layout PyMuPDF");
    try {
      const data = await api(`/api/inspector/tables?path=${encodeURIComponent(state.readerPdf.path)}`);
      const tables = data.tables || [];
      state.readerTables = tables;
      $("#inspTblCount").textContent = String(tables.length);
      $("#tablesExportBtns").hidden = tables.length === 0;

      const wrap = $("#inspTablesList");
      if (!tables.length) {
        wrap.innerHTML = '<div class="empty-box">Nu au fost detectate tabele structurate în acest document.</div>';
        return;
      }
      wrap.innerHTML = "";
      tables.forEach((t) => {
        const card = document.createElement("div");
        card.className = "tbl-preview-card";
        const rowsHtml = t.rows
          .slice(0, 12)
          .map((r, rIdx) => {
            const tag = rIdx === 0 ? "th" : "td";
            return `<tr>${r.map((c) => `<${tag}>${escHtml(c)}</${tag}>`).join("")}</tr>`;
          })
          .join("");
        card.innerHTML = `
          <div class="tbl-card-head">
            <span>Tabel #${t.index} (Pagina ${t.page})</span>
            <span class="muted-sub">${t.rows_count}×${t.cols_count}</span>
          </div>
          <div class="tbl-scroll"><table>${rowsHtml}</table></div>
        `;
        wrap.appendChild(card);
      });
      showToast(`Detectate ${tables.length} tabele structurate!`, "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setBusy(false);
    }
  }

  async function exportInspectorTables(fmt) {
    if (!state.readerPdf) return;
    setBusy(true, `Export tabele în ${fmt.toUpperCase()}...`);
    try {
      const res = await postJson("/api/inspector/export-tables", {
        path: state.readerPdf.path,
        fmt,
      });
      showToast(`Exportat: ${res.file_name} (${res.size_label})`, "success");
      loadHistory();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setBusy(false);
    }
  }

  // ==================== 5. HISTORY ====================
  async function loadHistory() {
    try {
      const data = await api("/api/history");
      state.history = data.history || [];
      const pill = $("#navHistoryCount");
      pill.textContent = String(state.history.length);
      pill.hidden = state.history.length === 0;
      renderHistory();
    } catch (_) {}
  }

  function renderHistory() {
    const q = ($("#historySearchInput").value || "").trim().toLowerCase();
    const list = $("#historyList");
    const filtered = state.history.filter(
      (it) =>
        !q ||
        (it.title || "").toLowerCase().includes(q) ||
        (it.action || "").toLowerCase().includes(q) ||
        (it.file_type || "").toLowerCase().includes(q)
    );
    if (!filtered.length) {
      list.innerHTML = '<div class="empty-box">Niciun fișier găsit în istoric.</div>';
      return;
    }
    list.innerHTML = "";
    filtered.forEach((it) => {
      const isPdf = (it.file_type || "").toUpperCase() === "PDF";
      const row = document.createElement("div");
      row.className = "history-item";
      row.innerHTML = `
        <div class="hi-badge">${escHtml(it.file_type || "DOC")}</div>
        <div class="hi-meta">
          <strong title="${escHtml(it.file_path)}">${escHtml(it.title)}</strong>
          <span>${escHtml(it.action)}${it.detail ? ` • ${escHtml(it.detail)}` : ""} • ${escHtml(it.size_label)}</span>
        </div>
        <div class="btn-group">
          ${isPdf ? '<button type="button" class="mini-btn primary-accent" data-act="editor">Editează</button>' : ""}
          ${isPdf ? '<button type="button" class="mini-btn" data-act="reader">Reader</button>' : ""}
          <button type="button" class="mini-btn" data-act="reveal">Explorer</button>
          <button type="button" class="icon-btn" data-act="del" title="Scoate din istoric">✕</button>
        </div>
      `;
      const edBtn = row.querySelector('[data-act="editor"]');
      if (edBtn) {
        edBtn.onclick = () => {
          switchView("studio");
          switchStudioTab("editor");
          loadEditorPdf(it.file_path);
        };
      }
      const rBtn = row.querySelector('[data-act="reader"]');
      if (rBtn) {
        rBtn.onclick = () => {
          switchView("reader");
          loadReaderPdf(it.file_path);
        };
      }
      row.querySelector('[data-act="reveal"]').onclick = () => revealPath(it.file_path);
      row.querySelector('[data-act="del"]').onclick = async () => {
        await postJson("/api/history/remove", { path: it.file_path });
        loadHistory();
      };
      list.appendChild(row);
    });
  }

  // ==================== GLOBAL DRAG & DROP ====================
  function setupGlobalDrop() {
    let dragCounter = 0;
    const ov = $("#globalDropOverlay");

    window.addEventListener("dragenter", (e) => {
      if (state.dragPageUid) return;
      if (!e.dataTransfer || !Array.from(e.dataTransfer.types || []).includes("Files")) return;
      e.preventDefault();
      dragCounter++;
      ov.hidden = false;
    });
    window.addEventListener("dragover", (e) => {
      if (state.dragPageUid) return;
      if (!e.dataTransfer || !Array.from(e.dataTransfer.types || []).includes("Files")) return;
      e.preventDefault();
    });
    window.addEventListener("dragleave", () => {
      if (state.dragPageUid) return;
      dragCounter = Math.max(0, dragCounter - 1);
      if (dragCounter === 0) ov.hidden = true;
    });
    window.addEventListener("drop", async (e) => {
      if (state.dragPageUid) return;
      if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
      e.preventDefault();
      dragCounter = 0;
      ov.hidden = true;

      const fd = new FormData();
      for (const f of e.dataTransfer.files) fd.append("files", f);

      setBusy(true, "Se încarcă fișierele...", `${e.dataTransfer.files.length} fișiere`);
      try {
        const res = await fetch("/api/stage-upload", { method: "POST", body: fd });
        if (!res.ok) throw new Error("Nu s-au putut încărca fișierele.");
        const data = await res.json();
        const items = data.items || [];
        if (!items.length) return;

        const pdfs = items.filter((x) => x.ext === ".pdf");
        const pptxs = items.filter((x) => x.ext === ".pptx");
        const docxs = items.filter((x) => x.ext === ".docx");
        const imgs = items.filter((x) => [".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"].includes(x.ext));

        if (pptxs.length) {
          switchView("convert");
          switchConvertTab("pptx2pdf");
          setPptxFile(pptxs[0]);
          showToast(`PowerPoint încărcat: ${pptxs[0].file_name}`, "success");
        } else if (docxs.length) {
          switchView("convert");
          switchConvertTab("word2pdf");
          setWordDocx(docxs[0]);
          showToast(`Word încărcat: ${docxs[0].file_name}`, "success");
        } else if (state.view === "ocr") {
          await loadOcrSource(items[0]);
          showToast(`Pregătit pentru OCR: ${items[0].file_name}`, "success");
        } else if (imgs.length && !pdfs.length) {
          if (imgs.length === 1 && state.view !== "convert") {
            switchView("ocr");
            await loadOcrSource(imgs[0]);
          } else {
            switchView("convert");
            switchConvertTab("img2pdf");
            state.i2pImages.push(...imgs);
            renderI2pGrid();
          }
          showToast(`Încărcate ${imgs.length} imagini`, "success");
        } else if (pdfs.length) {
          if (state.view === "reader") {
            await loadReaderPdf(pdfs[0].path);
          } else if (state.view === "convert") {
            const slot = ["compress", "pdf2pptx", "pdf2img", "pdf2word"].includes(state.convTab) ? state.convTab : "compress";
            switchConvertTab(slot);
            await loadConvertPdf(slot, pdfs[0].path);
          } else if (state.view === "studio" && (state.studioTab === "merge" || pdfs.length > 1)) {
            switchStudioTab("merge");
            await addMergePdfs(pdfs);
          } else if (state.view === "studio" && state.studioTab === "split") {
            const info = await api(`/api/pdf/inspect?path=${encodeURIComponent(pdfs[0].path)}`);
            setSplitPdf(info);
          } else if (state.view === "studio" && state.studioTab === "organize") {
            await loadOrgPdf(pdfs[0].path);
          } else {
            switchView("studio");
            switchStudioTab("editor");
            await loadEditorPdf(pdfs[0].path);
          }
        }
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    });
  }

  // ==================== WIRE UP ALL EVENTS ====================
  function bindEvents() {
    $$(".nav-item").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));
    $$("#studioSubTabs .seg-tab").forEach((b) => b.addEventListener("click", () => switchStudioTab(b.dataset.studiotab)));
    $$("#convertSubTabs .seg-tab").forEach((b) => b.addEventListener("click", () => switchConvertTab(b.dataset.convtab)));
    $$("#inspectorTabs .insp-tab").forEach((b) => b.addEventListener("click", () => switchInspectorTab(b.dataset.insptab)));

    $$(".choice-card input[type='radio']").forEach((inp) => {
      inp.addEventListener("change", () => {
        const group = inp.closest(".choice-stack");
        group.querySelectorAll(".choice-card").forEach((c) => c.classList.remove("active"));
        inp.closest(".choice-card").classList.add("active");
        if (inp.name === "splitMode") {
          const val = inp.value;
          $("#splitRangesCell").hidden = val !== "ranges" && val !== "extract_one";
          $("#splitEveryNCell").hidden = val !== "every_n";
        }
      });
    });

    $("#btnToggleTheme").onclick = async () => {
      const next = state.settings.theme === "dark" ? "light" : "dark";
      applyTheme(next);
      try {
        await postJson("/api/settings", { theme: next });
      } catch (_) {}
    };

    $("#btnChangeFolder").onclick = async () => {
      try {
        const res = await postJson("/api/pick-folder", {});
        if (res.chosen) {
          state.settings = res.settings;
          updateFolderUi();
          showToast(`Folder salvare actualizat: ${res.chosen}`, "success");
        }
      } catch (err) {
        showToast(err.message, "error");
      }
    };
    $("#btnOpenFolder").onclick = () => revealPath(state.settings.output_dir);
    $("#btnOpenOutputsDir").onclick = () => revealPath(state.settings.output_dir);
    $("#btnTrimRam").onclick = async () => {
      const res = await postJson("/api/system/trim-ram", {});
      showToast(`Memorie RAM eliberată (${res.trimmed_processes || 1} procese).`, "success");
    };

    // ---- Interactive PDF Editor Controls ----
    const pickEd = async () => {
      const items = await pickFiles("pdf", false);
      if (items.length) await loadEditorPdf(items[0].path);
    };
    $("#btnEdPickPdf").onclick = pickEd;
    $("#btnEdEmptyPick").onclick = pickEd;

    $$("#edToolsBar .ed-tool-btn").forEach((b) => {
      const tool = b.dataset.edtool;
      if (tool !== "signature" && tool !== "stamp_img" && tool !== "stickers") {
        b.addEventListener("click", () => setEditorTool(tool));
      }
    });

    $$("#edColorSwatches .swatch-dot").forEach((d) => {
      d.onclick = () => setEditorColor(d.dataset.color);
    });
    $("#edCustomColor").addEventListener("input", (e) => setEditorColor(e.target.value));
    $("#edSizeSlider").addEventListener("input", (e) => {
      state.edSize = Number(e.target.value || 3);
      updateEditorSizeLabel();
    });
    $("#btnEdBold").onclick = () => {
      state.edBold = !state.edBold;
      $("#btnEdBold").classList.toggle("is-toggled", state.edBold);
    };
    $("#btnEdItalic").onclick = () => {
      state.edItalic = !state.edItalic;
      $("#btnEdItalic").classList.toggle("is-toggled", state.edItalic);
    };

    $("#btnEdPrevPage").onclick = () => {
      if (state.edPdf && state.edPage > 0) {
        state.edPage--;
        renderEditorCurrentPage();
      }
    };
    $("#btnEdNextPage").onclick = () => {
      if (state.edPdf && state.edPage < state.edPdf.page_count - 1) {
        state.edPage++;
        renderEditorCurrentPage();
      }
    };
    $("#btnEdZoomIn").onclick = () => {
      state.edZoom = Math.min(2.1, +(state.edZoom + 0.15).toFixed(2));
      renderEditorCurrentPage();
    };
    $("#btnEdZoomOut").onclick = () => {
      state.edZoom = Math.max(0.6, +(state.edZoom - 0.15).toFixed(2));
      renderEditorCurrentPage();
    };

    $("#btnEdUndo").onclick = () => {
      const ops = getPageOps();
      if (!ops.length) return;
      const popped = ops.pop();
      if (!state.edRedoStack[state.edPage]) state.edRedoStack[state.edPage] = [];
      state.edRedoStack[state.edPage].push(popped);
      updateEditorDirtyDots();
      redrawEditorCanvas();
      renderEditorDomObjects();
    };
    $("#btnEdRedo").onclick = () => {
      const rstack = state.edRedoStack[state.edPage] || [];
      if (!rstack.length) return;
      getPageOps().push(rstack.pop());
      updateEditorDirtyDots();
      redrawEditorCanvas();
      renderEditorDomObjects();
    };
    $("#btnEdClearPage").onclick = () => {
      state.edPageOps[state.edPage] = [];
      updateEditorDirtyDots();
      redrawEditorCanvas();
      renderEditorDomObjects();
      showToast("Modificările de pe pagina curentă au fost șterse.");
    };
    $("#btnEdSavePdf").onclick = saveEditedPdf;

    // Floating Text Selection Action Menu
    $$("#edSelectionMenu button").forEach((btn) => {
      btn.onclick = async (e) => {
        e.stopPropagation();
        const act = btn.dataset.selact;
        $("#edSelectionMenu").hidden = true;
        window.getSelection()?.removeAllRanges();

        if (act === "copy") {
          if (state.edPendingSelText) {
            await navigator.clipboard.writeText(state.edPendingSelText);
            showToast("Textul selectat a fost copiat!", "success");
          }
          return;
        }
        if (!state.edPendingSelRects.length) return;

        if (act === "redact") {
          for (const r of state.edPendingSelRects) {
            pushEditorOp({ type: "redact", x0: r[0], y0: r[1], x1: r[2], y1: r[3], color: "#000000" });
          }
          showToast("Zona selectată a fost marcată pentru redactare definitivă.", "success");
        } else {
          const markupCol = act === "highlight" ? "#facc15" : state.edColor;
          pushEditorOp({
            type: "text_markup",
            subtype: act,
            rects: state.edPendingSelRects,
            color: markupCol,
          });
        }
      };
    });

    setupEditorCanvasEvents();
    setupSignatureAndStamps();

    // ---- Organize PDF ----
    const pickOrg = async () => {
      const items = await pickFiles("pdf", false);
      if (items.length) await loadOrgPdf(items[0].path);
    };
    $("#btnOrgPickPdf").onclick = pickOrg;
    $("#btnOrgEmptyPick").onclick = pickOrg;
    $("#btnOrgOpenEditor").onclick = () => {
      if (!state.orgPdf) return;
      switchStudioTab("editor");
      loadEditorPdf(state.orgPdf.path);
    };
    $("#btnOrgSelectAll").onclick = () => {
      const allSel = state.orgPages.every((p) => p.selected);
      state.orgPages.forEach((p) => (p.selected = !allSel));
      renderOrgPages();
    };
    $("#btnOrgRotateAll").onclick = () => {
      state.orgPages.forEach((p) => (p.rotation = (p.rotation + 90) % 360));
      renderOrgPages();
    };
    $("#btnOrgReverse").onclick = () => {
      state.orgPages.reverse();
      renderOrgPages();
    };
    $("#btnOrgReset").onclick = () => {
      if (!state.orgPdf) return;
      state.orgPages = state.orgPdf.pages.map((p, i) => ({
        uid: `pg_${Date.now()}_${i}`,
        index: p.index,
        rotation: p.rotation || 0,
        selected: false,
      }));
      renderOrgPages();
      showToast("Ordinea și rotațiile au fost resetate.");
    };
    $("#btnOrgExtractSel").onclick = () => saveOrganizedPdf(true);
    $("#btnOrgSave").onclick = () => saveOrganizedPdf(false);

    // ---- Merge & Split ----
    $("#btnMergeAddPdfs").onclick = async () => {
      const items = await pickFiles("pdfs", true);
      if (items.length) await addMergePdfs(items);
    };
    $("#btnMergeClear").onclick = () => {
      state.mergeFiles = [];
      $("#mergeResultBox").hidden = true;
      renderMergeList();
    };
    $("#btnMergeRun").onclick = async () => {
      if (state.mergeFiles.length < 2) {
        showToast("Adaugă cel puțin 2 fișiere PDF pentru unire.", "error");
        return;
      }
      setBusy(true, "Se unesc documentele PDF...", `${state.mergeFiles.length} fișiere`);
      try {
        const res = await postJson("/api/pdf/merge", {
          paths: state.mergeFiles.map((f) => f.path),
          output_name: $("#mergeOutName").value.trim() || "Document Unit",
        });
        renderResultBanner($("#mergeResultBox"), `PDF Unit cu succes (${res.page_count} pagini • ${res.size_label})`, res.file_path, res.file_name, true);
        showToast(`Salvat: ${res.file_name}`, "success");
        loadHistory();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };

    $("#btnSplitPickPdf").onclick = async () => {
      const items = await pickFiles("pdf", false);
      if (!items.length) return;
      setBusy(true, "Se încarcă PDF-ul...");
      try {
        const info = await api(`/api/pdf/inspect?path=${encodeURIComponent(items[0].path)}`);
        setSplitPdf(info);
        $("#splitResultBox").hidden = true;
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };
    $("#btnSplitRun").onclick = async () => {
      if (!state.splitPdf) {
        showToast("Alege mai întâi un PDF pentru Split.", "error");
        return;
      }
      const mode = $('input[name="splitMode"]:checked')?.value || "ranges";
      setBusy(true, "Se împarte documentul PDF...");
      try {
        const res = await postJson("/api/pdf/split", {
          path: state.splitPdf.path,
          mode,
          ranges_expr: $("#splitRangesInput").value.trim(),
          every_n: Number($("#splitEveryNInput").value || 2),
          as_zip: $("#chkSplitZip").checked,
          output_prefix: $("#splitPrefixInput").value.trim(),
        });
        renderResultBanner(
          $("#splitResultBox"),
          `Split finalizat (${res.parts_count} părți • ${res.size_label})`,
          res.file_path,
          res.file_name,
          res.parts_count === 1 && !res.is_zip
        );
        showToast(`Split complet: ${res.parts_count} părți salvate!`, "success");
        loadHistory();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };

    // ---- Compress PDF ----
    $("#btnCompPickPdf").onclick = async () => {
      const items = await pickFiles("pdf", false);
      if (items.length) await loadConvertPdf("compress", items[0].path);
    };
    $("#btnCompRun").onclick = async () => {
      if (!state.compPdf) {
        showToast("Alege mai întâi un PDF de comprimat.", "error");
        return;
      }
      const level = $('input[name="compLevel"]:checked')?.value || "balanced";
      setBusy(true, "Se comprimă PDF-ul...", `Profil: ${level}`);
      try {
        const res = await postJson("/api/pdf/compress", {
          path: state.compPdf.path,
          level,
          output_name: $("#compOutName").value.trim(),
        });
        const box = $("#compResultCompare");
        box.hidden = false;
        box.innerHTML = `
          <div class="cc-row">
            <div>
              <strong>${escHtml(res.file_name)}</strong>
              <p class="muted-sub">${escHtml(res.original_label)} → <strong>${escHtml(res.new_label)}</strong> (${res.recompressed_images} imagini optimizate)</p>
            </div>
            <div class="cc-big-pct">-${res.saved_pct}%</div>
          </div>
          <div class="btn-group">
            <button type="button" class="mini-btn primary-accent" id="btnCompOpenExp">Deschide în Explorer</button>
            <button type="button" class="mini-btn" id="btnCompOpenEditor">Editează în Studio</button>
            <button type="button" class="mini-btn" id="btnCompOpenReader">Deschide în Reader</button>
          </div>
        `;
        $("#btnCompOpenExp").onclick = () => revealPath(res.file_path);
        $("#btnCompOpenEditor").onclick = () => {
          switchView("studio");
          switchStudioTab("editor");
          loadEditorPdf(res.file_path);
        };
        $("#btnCompOpenReader").onclick = () => {
          switchView("reader");
          loadReaderPdf(res.file_path);
        };
        showToast(`Comprimat cu ${res.saved_pct}% (${res.new_label})!`, "success");
        loadHistory();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };

    // ---- PDF <-> PowerPoint (.pptx) ----
    $("#btnP2pptPickPdf").onclick = async () => {
      const items = await pickFiles("pdf", false);
      if (items.length) await loadConvertPdf("pdf2pptx", items[0].path);
    };
    $("#btnP2pptRun").onclick = async () => {
      if (!state.p2pptPdf) {
        showToast("Alege mai întâi un PDF pentru conversie în PowerPoint.", "error");
        return;
      }
      const mode = $('input[name="p2pptMode"]:checked')?.value || "editable";
      const dpi = Number($("#p2pptDpiSel").value || 180);
      setBusy(true, "Se convertește PDF → PowerPoint (.pptx)...", mode === "editable" ? "Extragere TextBox-uri editabile & grafică" : "Randare slide-uri HD");
      try {
        const res = await postJson("/api/convert/pdf-to-pptx", {
          path: state.p2pptPdf.path,
          mode,
          dpi,
          output_name: $("#p2pptOutName").value.trim(),
        });
        renderResultBanner(
          $("#p2pptResultBox"),
          `PowerPoint creat (${res.slide_count} slide-uri • ${res.size_label})`,
          res.file_path,
          res.file_name,
          false
        );
        showToast(`Salvat: ${res.file_name}`, "success");
        loadHistory();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };

    $("#btnPpt2pPickPptx").onclick = async () => {
      const items = await pickFiles("pptx", false);
      if (items.length) setPptxFile(items[0]);
    };
    $("#btnPpt2pRun").onclick = async () => {
      if (!state.ppt2pFile) {
        showToast("Alege mai întâi o prezentare PowerPoint (.pptx).", "error");
        return;
      }
      setBusy(true, "Se convertește PowerPoint (.pptx) → PDF...", "Randare slide-uri, tabele, imagini și fonturi RO");
      try {
        const res = await postJson("/api/convert/pptx-to-pdf", {
          path: state.ppt2pFile.path,
          output_name: $("#ppt2pOutName").value.trim(),
        });
        renderResultBanner(
          $("#ppt2pResultBox"),
          `PDF generat (${res.page_count} slide-uri • ${res.size_label})`,
          res.file_path,
          res.file_name,
          true
        );
        showToast(`Salvat: ${res.file_name}`, "success");
        loadHistory();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };

    // ---- PDF <-> Images & Word ----
    $("#btnP2iPickPdf").onclick = async () => {
      const items = await pickFiles("pdf", false);
      if (items.length) await loadConvertPdf("pdf2img", items[0].path);
    };
    $("#btnP2iRun").onclick = async () => {
      if (!state.p2iPdf) {
        showToast("Alege un PDF pentru export imagini.", "error");
        return;
      }
      setBusy(true, "Se randează paginile ca imagini...");
      try {
        const res = await postJson("/api/convert/pdf-to-images", {
          path: state.p2iPdf.path,
          img_format: $("#p2iFormatSel").value,
          dpi: Number($("#p2iDpiSel").value || 150),
          as_zip: $("#chkP2iZip").checked,
          ranges_expr: $("#p2iRangesInp").value.trim(),
        });
        renderResultBanner($("#p2iResultBox"), `Exportate ${res.image_count} imagini ${res.format} (${res.size_label})`, res.file_path, res.file_name);
        showToast("Export imagini finalizat!", "success");
        loadHistory();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };

    $("#btnI2pAddImgs").onclick = async () => {
      const items = await pickFiles("images", true);
      if (items.length) {
        state.i2pImages.push(...items);
        renderI2pGrid();
      }
    };
    $("#btnI2pClear").onclick = () => {
      state.i2pImages = [];
      $("#i2pResultBox").hidden = true;
      renderI2pGrid();
    };
    $("#i2pMarginSlider").addEventListener("input", (e) => {
      $("#i2pMarginVal").textContent = `${e.target.value} mm`;
    });
    $("#btnI2pRun").onclick = async () => {
      if (!state.i2pImages.length) {
        showToast("Adaugă cel puțin o imagine.", "error");
        return;
      }
      setBusy(true, "Se generează PDF-ul din imagini...", `${state.i2pImages.length} imagini`);
      try {
        const res = await postJson("/api/convert/images-to-pdf", {
          paths: state.i2pImages.map((i) => i.path),
          page_size: $("#i2pPageSizeSel").value,
          margin_mm: Number($("#i2pMarginSlider").value || 10),
          output_name: $("#i2pOutName").value.trim() || "Imagini in PDF",
        });
        renderResultBanner($("#i2pResultBox"), `PDF generat (${res.page_count} pagini • ${res.size_label})`, res.file_path, res.file_name, true);
        showToast(`Salvat: ${res.file_name}`, "success");
        loadHistory();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };

    $("#btnP2wPickPdf").onclick = async () => {
      const items = await pickFiles("pdf", false);
      if (items.length) await loadConvertPdf("pdf2word", items[0].path);
    };
    $("#btnP2wRun").onclick = async () => {
      if (!state.p2wPdf) {
        showToast("Alege un PDF de convertit.", "error");
        return;
      }
      const fmt = $('input[name="p2wFmt"]:checked')?.value || "docx";
      setBusy(true, `Se convertește PDF → ${fmt.toUpperCase()}...`);
      try {
        if (fmt === "docx") {
          const res = await postJson("/api/convert/pdf-to-docx", {
            path: state.p2wPdf.path,
            output_name: $("#p2wOutName").value.trim(),
          });
          renderResultBanner($("#p2wResultBox"), `Word (.docx) creat (${res.size_label})`, res.file_path, res.file_name);
          $("#p2wTextPreview").hidden = true;
        } else {
          const res = await postJson("/api/convert/pdf-to-text", {
            path: state.p2wPdf.path,
            fmt,
            output_name: $("#p2wOutName").value.trim(),
          });
          renderResultBanner($("#p2wResultBox"), `${fmt.toUpperCase()} salvat (${res.char_count} caractere)`, res.file_path, res.file_name);
          const pre = $("#p2wTextPreview");
          pre.textContent = res.preview || "";
          pre.hidden = false;
        }
        showToast("Conversie finalizată!", "success");
        loadHistory();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };

    $("#btnW2pPickDocx").onclick = async () => {
      const items = await pickFiles("docx", false);
      if (items.length) setWordDocx(items[0]);
    };
    $("#btnW2pRun").onclick = async () => {
      if (!state.w2pDocx) {
        showToast("Alege mai întâi un fișier Word (.docx).", "error");
        return;
      }
      setBusy(true, "Se convertește Word (.docx) → PDF...", "Offline cu suport diacritice RO");
      try {
        const res = await postJson("/api/convert/docx-to-pdf", {
          path: state.w2pDocx.path,
          output_name: $("#w2pOutName").value.trim(),
        });
        renderResultBanner($("#w2pResultBox"), `PDF generat (${res.page_count} pagini • ${res.size_label})`, res.file_path, res.file_name, true);
        showToast(`Salvat: ${res.file_name}`, "success");
        loadHistory();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };

    // ---- OCR Local Offline ----
    $("#btnOcrPickFile").onclick = async () => {
      const items = await pickFiles("ocr", false);
      if (items.length) await loadOcrSource(items[0]);
    };
    $("#btnOcrPasteBtn").onclick = async () => {
      try {
        const clipItems = await navigator.clipboard.read();
        for (const ci of clipItems) {
          const imgType = ci.types.find((t) => t.startsWith("image/"));
          if (imgType) {
            const blob = await ci.getType(imgType);
            await handleClipboardBlob(blob);
            return;
          }
        }
        showToast("Nu există nicio imagine în Clipboard. Fă un screenshot (Win+Shift+S) și apasă Ctrl+V.", "error");
      } catch (_) {
        showToast("Apasă direct Ctrl+V în fereastră pentru a lipi imaginea din Clipboard.", "info");
      }
    };
    window.addEventListener("paste", (e) => {
      const tag = (document.activeElement?.tagName || "").toLowerCase();
      if (tag === "input" || tag === "textarea") return;
      const items = e.clipboardData?.items || [];
      for (const it of items) {
        if (it.type && it.type.startsWith("image/")) {
          const blob = it.getAsFile();
          if (blob) {
            e.preventDefault();
            handleClipboardBlob(blob);
            return;
          }
        }
      }
    });

    $("#btnOcrExtract").onclick = async () => {
      if (!state.ocrSource) {
        showToast("Încarcă o poză, un PDF sau lipește un screenshot cu Ctrl+V.", "error");
        return;
      }
      const lang = $("#ocrLangSelect").value;
      setBusy(true, "Recunoaștere text OCR (AI Offline)...");
      try {
        const res = await postJson("/api/ocr/extract", {
          path: state.ocrSource.path,
          lang,
          ranges_expr: $("#ocrPdfRangeInput").value.trim(),
        });
        $("#ocrOutputTextarea").value = res.text || "";
        $("#ocrStatsSub").textContent = `${res.word_count} cuvinte • ${res.char_count} caractere • ${res.avg_confidence}% acuratețe (${res.pages_processed} pag.)`;
        showToast(`OCR complet: ${res.word_count} cuvinte extrase (${res.avg_confidence}%)`, "success");
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };

    $("#btnOcrSearchablePdf").onclick = async () => {
      if (!state.ocrSource || !state.ocrSource.isPdf) return;
      const lang = $("#ocrLangSelect").value;
      setBusy(true, "Se generează Searchable PDF...", "Se aplică stratul invizibil de text căutabil peste pagini");
      try {
        const res = await postJson("/api/ocr/searchable-pdf", {
          path: state.ocrSource.path,
          lang,
          ranges_expr: $("#ocrPdfRangeInput").value.trim(),
        });
        renderResultBanner($("#ocrPdfResultBox"), `Searchable PDF creat (${res.blocks_added} blocuri text • ${res.size_label})`, res.file_path, res.file_name, true);
        showToast(`Salvat: ${res.file_name}`, "success");
        loadHistory();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };

    $("#btnOcrCopy").onclick = async () => {
      const txt = $("#ocrOutputTextarea").value;
      if (!txt.trim()) return;
      await navigator.clipboard.writeText(txt);
      showToast("Textul OCR a fost copiat în Clipboard!", "success");
    };
    const exportOcr = async (fmt) => {
      const txt = $("#ocrOutputTextarea").value;
      if (!txt.trim()) {
        showToast("Nu există text de salvat.", "error");
        return;
      }
      const base = state.ocrSource ? `${state.ocrSource.stem || "OCR"} - Text` : "Text OCR";
      try {
        const res = await postJson("/api/ocr/export-text", { text: txt, fmt, output_name: base });
        showToast(`Salvat: ${res.file_name}`, "success");
        loadHistory();
      } catch (err) {
        showToast(err.message, "error");
      }
    };
    $("#btnOcrExportTxt").onclick = () => exportOcr("txt");
    $("#btnOcrExportDocx").onclick = () => exportOcr("docx");
    $("#btnOcrClearText").onclick = () => {
      $("#ocrOutputTextarea").value = "";
      $("#ocrStatsSub").textContent = "Text curățat";
    };

    // ---- PDF Reader & Inspector ----
    const pickReader = async () => {
      const items = await pickFiles("pdf", false);
      if (items.length) await loadReaderPdf(items[0].path);
    };
    $("#btnReaderPickPdf").onclick = pickReader;
    $("#btnReaderEmptyPick").onclick = pickReader;
    $("#btnReaderPrev").onclick = () => {
      if (state.readerPdf && state.readerPage > 0) {
        state.readerPage--;
        renderReaderCurrentPage();
      }
    };
    $("#btnReaderNext").onclick = () => {
      if (state.readerPdf && state.readerPage < state.readerPdf.page_count - 1) {
        state.readerPage++;
        renderReaderCurrentPage();
      }
    };
    $("#readerPageInput").addEventListener("change", (e) => {
      if (!state.readerPdf) return;
      const p = Math.max(1, Math.min(state.readerPdf.page_count, Number(e.target.value || 1)));
      state.readerPage = p - 1;
      renderReaderCurrentPage();
    });
    $("#btnReaderZoomIn").onclick = () => {
      state.readerZoom = Math.min(2.2, +(state.readerZoom + 0.15).toFixed(2));
      renderReaderCurrentPage();
    };
    $("#btnReaderZoomOut").onclick = () => {
      state.readerZoom = Math.max(0.55, +(state.readerZoom - 0.15).toFixed(2));
      renderReaderCurrentPage();
    };
    $("#btnReaderFitWidth").onclick = () => {
      state.readerZoom = 1.0;
      renderReaderCurrentPage();
    };

    $("#readerSearchForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.readerPdf) return;
      const q = $("#readerSearchInput").value.trim();
      if (!q) return;
      try {
        const res = await api(`/api/inspector/search?path=${encodeURIComponent(state.readerPdf.path)}&q=${encodeURIComponent(q)}`);
        const pageKeys = Object.keys(res.pages || {}).map(Number).sort((a, b) => a - b);
        state.readerSearch = {
          query: q,
          total: res.total_matches || 0,
          pages: res.pages || {},
          matchOrder: pageKeys,
          cursor: 0,
        };
        const pill = $("#readerSearchHits");
        pill.textContent = `${res.total_matches} găsite`;
        pill.hidden = false;
        $("#btnReaderSearchNext").hidden = pageKeys.length <= 1;
        $("#btnReaderSearchClear").hidden = false;
        if (pageKeys.length) {
          state.readerPage = pageKeys[0];
          renderReaderCurrentPage();
        } else {
          renderReaderHighlights();
          showToast(`Nu s-a găsit „${q}” în document.`);
        }
      } catch (err) {
        showToast(err.message, "error");
      }
    });
    $("#btnReaderSearchNext").onclick = () => {
      const ord = state.readerSearch.matchOrder;
      if (!ord.length) return;
      state.readerSearch.cursor = (state.readerSearch.cursor + 1) % ord.length;
      state.readerPage = ord[state.readerSearch.cursor];
      renderReaderCurrentPage();
    };
    $("#btnReaderSearchClear").onclick = () => {
      state.readerSearch = { query: "", total: 0, pages: {}, matchOrder: [], cursor: 0 };
      $("#readerSearchInput").value = "";
      $("#readerSearchHits").hidden = true;
      $("#btnReaderSearchNext").hidden = true;
      $("#btnReaderSearchClear").hidden = true;
      renderReaderHighlights();
    };

    $("#btnReaderSendEditor").onclick = () => {
      if (!state.readerPdf) return;
      switchView("studio");
      switchStudioTab("editor");
      loadEditorPdf(state.readerPdf.path);
    };
    $("#btnReaderCopyPageText").onclick = async () => {
      if (!state.readerPdf) return;
      try {
        const res = await api(`/api/inspector/page-text?path=${encodeURIComponent(state.readerPdf.path)}&page=${state.readerPage}`);
        if (!res.text) {
          showToast("Această pagină nu conține text nativ (încearcă OCR Local!).");
          return;
        }
        await navigator.clipboard.writeText(res.text);
        showToast(`Textul paginii ${state.readerPage + 1} a fost copiat!`, "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    };
    $("#btnReaderSendStudio").onclick = () => {
      if (!state.readerPdf) return;
      switchView("studio");
      switchStudioTab("organize");
      loadOrgPdf(state.readerPdf.path);
    };
    $("#btnReaderSendCompress").onclick = () => {
      if (!state.readerPdf) return;
      switchView("convert");
      switchConvertTab("compress");
      loadConvertPdf("compress", state.readerPdf.path);
    };
    $("#btnReaderSendOcr").onclick = () => {
      if (!state.readerPdf) return;
      switchView("ocr");
      loadOcrSource({
        path: state.readerPdf.path,
        file_name: state.readerPdf.file_name,
        stem: state.readerPdf.stem,
        ext: ".pdf",
      });
    };

    $("#btnExportAllImages").onclick = async () => {
      if (!state.readerPdf) return;
      setBusy(true, "Se extrag toate imaginile în ZIP...");
      try {
        const res = await postJson("/api/inspector/export-images", {
          path: state.readerPdf.path,
          as_zip: true,
        });
        showToast(`Extrase ${res.count} imagini → ${res.file_name}`, "success");
        loadHistory();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };
    $("#btnDetectTables").onclick = detectInspectorTables;
    $("#btnExportTablesXlsx").onclick = () => exportInspectorTables("xlsx");
    $("#btnExportTablesCsv").onclick = () => exportInspectorTables("csv");
    $("#btnExportTablesJson").onclick = () => exportInspectorTables("json");

    const saveMeta = async (sanitizeAll) => {
      if (!state.readerPdf) {
        showToast("Deschide mai întâi un PDF în Reader.", "error");
        return;
      }
      setBusy(true, sanitizeAll ? "Se curăță toate metadatele..." : "Se salvează metadatele PDF...");
      try {
        const res = await postJson("/api/inspector/metadata", {
          path: state.readerPdf.path,
          sanitize_all: sanitizeAll,
          metadata: {
            title: $("#metaInTitle").value,
            author: $("#metaInAuthor").value,
            subject: $("#metaInSubject").value,
            keywords: $("#metaInKeywords").value,
            creator: $("#metaInCreator").value,
            producer: $("#metaInProducer").value,
          },
        });
        renderResultBanner(
          $("#metaResultBox"),
          sanitizeAll ? "Metadate curățate complet (PDF anonimizat)" : "Metadate salvate cu succes",
          res.file_path,
          res.file_name,
          true
        );
        showToast(`Salvat: ${res.file_name}`, "success");
        loadHistory();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        setBusy(false);
      }
    };
    $("#btnSaveMetadata").onclick = () => saveMeta(false);
    $("#btnSanitizeMetadata").onclick = () => saveMeta(true);

    $("#historySearchInput").addEventListener("input", renderHistory);
    $("#btnClearHistory").onclick = async () => {
      await fetch("/api/history", { method: "DELETE" });
      loadHistory();
      showToast("Istoricul a fost golit.");
    };

    // Global Keyboard Shortcuts (Editor Undo/Redo & Reader navigation)
    window.addEventListener("keydown", (e) => {
      const tag = (document.activeElement?.tagName || "").toLowerCase();
      if (state.view === "studio" && state.studioTab === "editor" && state.edPdf && tag !== "input" && tag !== "textarea") {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
          e.preventDefault();
          $("#btnEdUndo").click();
          return;
        }
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
          e.preventDefault();
          $("#btnEdRedo").click();
          return;
        }
      }
      if (state.view === "reader" && state.readerPdf) {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f") {
          e.preventDefault();
          $("#readerSearchInput").focus();
          $("#readerSearchInput").select();
          return;
        }
        if (tag === "input" || tag === "textarea") return;
        if (e.key === "ArrowLeft") {
          e.preventDefault();
          $("#btnReaderPrev").click();
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          $("#btnReaderNext").click();
        } else if (e.key === "+" || e.key === "=") {
          $("#btnReaderZoomIn").click();
        } else if (e.key === "-") {
          $("#btnReaderZoomOut").click();
        }
      }
    });
  }

  // ==================== 3D SPATIAL TILT, SPOTLIGHT & SPARKLES ====================
  let _sparkles = [];
  let _sparkleAnim = false;

  function triggerSparkles() {
    const canvas = $("#fxSparkleCanvas");
    if (!canvas) return;
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
    const colors = ["#818cf8", "#38bdf8", "#34d399", "#fbbf24", "#f472b6", "#ffffff"];
    const cx = window.innerWidth - 160;
    const cy = window.innerHeight - 60;
    for (let i = 0; i < 26; i++) {
      const ang = Math.random() * Math.PI * 2;
      const spd = 2.2 + Math.random() * 5.4;
      _sparkles.push({
        x: cx + (Math.random() - 0.5) * 90,
        y: cy + (Math.random() - 0.5) * 30,
        vx: Math.cos(ang) * spd,
        vy: Math.sin(ang) * spd - 2.4,
        r: 2.2 + Math.random() * 3.2,
        alpha: 1,
        color: colors[i % colors.length],
      });
    }
    if (!_sparkleAnim) {
      _sparkleAnim = true;
      const ctx = canvas.getContext("2d");
      const step = () => {
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        _sparkles = _sparkles.filter((p) => p.alpha > 0.03);
        for (const p of _sparkles) {
          p.x += p.vx;
          p.y += p.vy;
          p.vy += 0.14;
          p.alpha *= 0.94;
          ctx.save();
          ctx.globalAlpha = p.alpha;
          ctx.fillStyle = p.color;
          ctx.shadowColor = p.color;
          ctx.shadowBlur = 8;
          ctx.beginPath();
          ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }
        if (_sparkles.length) {
          requestAnimationFrame(step);
        } else {
          ctx.clearRect(0, 0, canvas.width, canvas.height);
          _sparkleAnim = false;
        }
      };
      requestAnimationFrame(step);
    }
  }

  function initSpatial3DEffects() {
    window.addEventListener("pointermove", (e) => {
      const card = e.target.closest?.(".bento-card");
      if (card) {
        const r = card.getBoundingClientRect();
        card.style.setProperty("--mx", `${e.clientX - r.left}px`);
        card.style.setProperty("--my", `${e.clientY - r.top}px`);
      }

      const scene = e.target.closest?.(".tilt-3d");
      if (scene) {
        const r = scene.getBoundingClientRect();
        const nx = (e.clientX - r.left) / r.width - 0.5;
        const ny = (e.clientY - r.top) / r.height - 0.5;
        scene.style.transform = `perspective(900px) rotateY(${(nx * 16).toFixed(2)}deg) rotateX(${(-ny * 14).toFixed(2)}deg)`;
      }
    });

    $$(".tilt-3d").forEach((sc) => {
      sc.addEventListener("pointerleave", () => {
        sc.style.transform = "perspective(900px) rotateY(0deg) rotateX(0deg)";
      });
    });

    // Clickable 3D Conversion Flow Dropzones trigger their respective Pick button
    document.addEventListener("click", (e) => {
      const flow = e.target.closest?.(".conv-flow-3d");
      if (flow && flow.dataset.pickbtn) {
        const targetBtn = document.getElementById(flow.dataset.pickbtn);
        if (targetBtn) targetBtn.click();
      }
    });
  }

  // ==================== DIE-CUT 3D STICKERS & STICKY NOTES GALLERY ====================
  const STICKER_CATALOG = [
    // Badges & Stamps
    { id: "aprob", cat: "badges", title: "APROBAT ✔", kind: "pill", text: "✔ APROBAT", c1: "#10b981", c2: "#059669", w: 0.25, h: 0.065 },
    { id: "verif", cat: "badges", title: "VERIFICAT ★", kind: "pill", text: "★ VERIFICAT", c1: "#6366f1", c2: "#8b5cf6", w: 0.26, h: 0.065 },
    { id: "semn", cat: "badges", title: "SEMNEAZĂ AICI", kind: "flag", text: "✍ SEMNEAZĂ AICI", c1: "#f59e0b", c2: "#ea580c", w: 0.28, h: 0.062 },
    { id: "urgent", cat: "badges", title: "URGENT 🔥", kind: "pill", text: "🔥 URGENT", c1: "#ef4444", c2: "#db2777", w: 0.23, h: 0.065 },
    { id: "platit", cat: "badges", title: "PLĂTIT ✔", kind: "stamp", text: "PLĂTIT", c1: "#0ea5e9", c2: "#0284c7", w: 0.22, h: 0.065 },
    { id: "confid", cat: "badges", title: "CONFIDENȚIAL", kind: "stamp", text: "CONFIDENȚIAL", c1: "#dc2626", c2: "#991b1b", w: 0.28, h: 0.065 },
    { id: "orig", cat: "badges", title: "ORIGINAL 100%", kind: "pill", text: "✦ ORIGINAL 100%", c1: "#2563eb", c2: "#06b6d4", w: 0.28, h: 0.065 },
    { id: "draft", cat: "badges", title: "DRAFT / CIORNĂ", kind: "stamp", text: "CIORNĂ / DRAFT", c1: "#64748b", c2: "#475569", w: 0.27, h: 0.065 },

    // Illustrated 3D Icon Stickers
    { id: "chk3d", cat: "icons", title: "Bifă Verde 3D", kind: "orb", glyph: "✔", c1: "#34d399", c2: "#059669", w: 0.10, h: 0.075 },
    { id: "err3d", cat: "icons", title: "Respins 3D", kind: "orb", glyph: "✕", c1: "#f87171", c2: "#dc2626", w: 0.10, h: 0.075 },
    { id: "star3d", cat: "icons", title: "Stea Aurie 3D", kind: "orb", glyph: "★", c1: "#fde047", c2: "#ea580c", w: 0.10, h: 0.075 },
    { id: "heart3d", cat: "icons", title: "Apreciat ❤️", kind: "orb", glyph: "❤", c1: "#fb7185", c2: "#e11d48", w: 0.10, h: 0.075 },
    { id: "idea3d", cat: "icons", title: "Idee / Notă 💡", kind: "orb", glyph: "💡", c1: "#facc15", c2: "#d97706", w: 0.10, h: 0.075 },
    { id: "pin3d", cat: "icons", title: "Pin Important 📌", kind: "orb", glyph: "📌", c1: "#818cf8", c2: "#4f46e5", w: 0.10, h: 0.075 },
    { id: "warn3d", cat: "icons", title: "Atenție ⚠", kind: "orb", glyph: "!", c1: "#fbbf24", c2: "#dc2626", w: 0.10, h: 0.075 },
    { id: "rock3d", cat: "icons", title: "Prioritate 🚀", kind: "orb", glyph: "🚀", c1: "#38bdf8", c2: "#6366f1", w: 0.10, h: 0.075 },

    // Callouts & Arrows
    { id: "arr_see", cat: "callouts", title: "Vezi Aici ➔", kind: "flag", text: "VEZI AICI ➔", c1: "#ec4899", c2: "#8b5cf6", w: 0.24, h: 0.06 },
    { id: "bub_imp", cat: "callouts", title: "Bulă Important!", kind: "bubble", text: "IMPORTANT!", c1: "#f97316", c2: "#ef4444", w: 0.24, h: 0.075 },
    { id: "bub_ok", cat: "callouts", title: "Bulă Perfect!", kind: "bubble", text: "PERFECT ✔", c1: "#10b981", c2: "#0ea5e9", w: 0.24, h: 0.075 },
    { id: "bub_rev", cat: "callouts", title: "De Revizuit?", kind: "bubble", text: "DE REVIZUIT?", c1: "#6366f1", c2: "#ec4899", w: 0.25, h: 0.075 },

    // 3D Editable Post-its
    { id: "note_ylw", cat: "notes", title: "Post-it Galben", kind: "sticky", note_color: "#fef08a", default_text: "De reținut:\n• Verifică acest punct" },
    { id: "note_mnt", cat: "notes", title: "Post-it Mentă", kind: "sticky", note_color: "#bbf7d0", default_text: "Aprobat ✔\nGata de trimis!" },
    { id: "note_sky", cat: "notes", title: "Post-it Sky", kind: "sticky", note_color: "#bae6fd", default_text: "Observație:\n..." },
    { id: "note_ros", cat: "notes", title: "Post-it Coral", kind: "sticky", note_color: "#fbcfe8", default_text: "Important!\nDe actualizat." },
  ];

  const _stickerDataUrlCache = {};

  function renderStickerDataUrl(item) {
    if (_stickerDataUrlCache[item.id]) return _stickerDataUrlCache[item.id];

    const c = document.createElement("canvas");
    if (item.kind === "orb") {
      c.width = 220;
      c.height = 220;
      const g = c.getContext("2d");
      // Soft 3D shadow + thick white die-cut border
      g.save();
      g.shadowColor = "rgba(15, 23, 42, 0.38)";
      g.shadowBlur = 18;
      g.shadowOffsetY = 8;
      g.fillStyle = "#ffffff";
      g.beginPath();
      g.arc(110, 104, 84, 0, Math.PI * 2);
      g.fill();
      g.restore();

      // Vibrant 3D sphere gradient
      const grad = g.createLinearGradient(40, 30, 180, 180);
      grad.addColorStop(0, item.c1);
      grad.addColorStop(1, item.c2);
      g.fillStyle = grad;
      g.beginPath();
      g.arc(110, 104, 72, 0, Math.PI * 2);
      g.fill();

      // Top glossy 3D specular highlight
      const shine = g.createLinearGradient(110, 34, 110, 105);
      shine.addColorStop(0, "rgba(255, 255, 255, 0.55)");
      shine.addColorStop(1, "rgba(255, 255, 255, 0.0)");
      g.fillStyle = shine;
      g.beginPath();
      g.ellipse(110, 68, 52, 28, 0, 0, Math.PI * 2);
      g.fill();

      g.fillStyle = "#ffffff";
      g.font = "bold 76px 'Segoe UI Emoji', 'Segoe UI Symbol', 'Plus Jakarta Sans', Arial, sans-serif";
      g.textAlign = "center";
      g.textBaseline = "middle";
      g.fillText(item.glyph, 110, 108);
    } else if (item.kind === "sticky") {
      c.width = 240;
      c.height = 190;
      const g = c.getContext("2d");
      g.save();
      g.shadowColor = "rgba(15, 23, 42, 0.28)";
      g.shadowBlur = 14;
      g.shadowOffsetY = 6;
      g.fillStyle = item.note_color;
      g.beginPath();
      g.moveTo(20, 16);
      g.lineTo(220, 16);
      g.lineTo(220, 142);
      g.lineTo(188, 174);
      g.lineTo(20, 174);
      g.closePath();
      g.fill();
      g.restore();

      g.fillStyle = "rgba(0,0,0,0.08)";
      g.fillRect(20, 16, 200, 22);
      g.fillStyle = "rgba(0,0,0,0.14)";
      g.beginPath();
      g.moveTo(188, 142);
      g.lineTo(220, 142);
      g.lineTo(188, 174);
      g.closePath();
      g.fill();

      g.fillStyle = "#1e293b";
      g.font = "bold 21px 'Plus Jakarta Sans', 'Segoe UI', sans-serif";
      g.fillText("Post-it 3D", 36, 74);
      g.font = "600 16px 'Plus Jakarta Sans', 'Segoe UI', sans-serif";
      g.fillStyle = "#475569";
      g.fillText("Text editabil...", 36, 104);
    } else {
      c.width = 520;
      c.height = 160;
      const g = c.getContext("2d");
      const r = item.kind === "stamp" ? 18 : 60;

      const drawPillPath = (x, y, w, h, rad) => {
        g.beginPath();
        if (item.kind === "flag") {
          g.moveTo(x + 14, y);
          g.lineTo(x + w - 42, y);
          g.lineTo(x + w, y + h / 2);
          g.lineTo(x + w - 42, y + h);
          g.lineTo(x + 14, y + h);
          g.quadraticCurveTo(x, y + h, x, y + h - 14);
          g.lineTo(x, y + 14);
          g.quadraticCurveTo(x, y, x + 14, y);
        } else {
          g.roundRect(x, y, w, h, rad);
        }
        g.closePath();
      };

      // Die-cut white outer border + 3D shadow
      g.save();
      g.shadowColor = "rgba(15, 23, 42, 0.36)";
      g.shadowBlur = 16;
      g.shadowOffsetY = 7;
      g.fillStyle = "#ffffff";
      drawPillPath(18, 20, 484, 112, r + 6);
      g.fill();
      if (item.kind === "bubble") {
        g.beginPath();
        g.moveTo(95, 130);
        g.lineTo(132, 130);
        g.lineTo(104, 154);
        g.closePath();
        g.fill();
      }
      g.restore();

      const grad = g.createLinearGradient(24, 24, 496, 128);
      grad.addColorStop(0, item.c1);
      grad.addColorStop(1, item.c2);
      g.fillStyle = grad;
      drawPillPath(27, 29, 466, 94, r);
      g.fill();

      if (item.kind === "bubble") {
        g.beginPath();
        g.moveTo(102, 121);
        g.lineTo(126, 121);
        g.lineTo(108, 142);
        g.closePath();
        g.fill();
      }

      // Glossy top sheen
      const shine = g.createLinearGradient(0, 29, 0, 76);
      shine.addColorStop(0, "rgba(255, 255, 255, 0.36)");
      shine.addColorStop(1, "rgba(255, 255, 255, 0.0)");
      g.fillStyle = shine;
      drawPillPath(31, 32, 458, 46, r);
      g.fill();

      g.fillStyle = "#ffffff";
      g.font = "800 38px 'Space Grotesk', 'Segoe UI', Arial, sans-serif";
      g.textAlign = "center";
      g.textBaseline = "middle";
      g.fillText(item.text, item.kind === "flag" ? 246 : 260, 78);
    }

    const url = c.toDataURL("image/png");
    _stickerDataUrlCache[item.id] = url;
    return url;
  }

  function setupStickersGallery() {
    const modal = $("#stickersModal");
    const grid = $("#stickersGrid");
    let activeCat = "all";
    let dropCascade = 0;

    const renderCatalog = () => {
      grid.innerHTML = "";
      const items = STICKER_CATALOG.filter((s) => activeCat === "all" || s.cat === activeCat);
      for (const st of items) {
        const card = document.createElement("button");
        card.type = "button";
        card.className = "sticker-pick-card";
        const previewUrl = renderStickerDataUrl(st);
        card.innerHTML = `
          <img src="${previewUrl}" alt="${escHtml(st.title)}" />
          <span>${escHtml(st.title)}</span>
        `;
        card.onclick = async () => {
          if (!state.edPdf) {
            const fallbackPdf = state.orgPdf?.path || state.readerPdf?.path || state.compPdf?.path;
            if (fallbackPdf) {
              await loadEditorPdf(fallbackPdf);
            } else {
              modal.hidden = true;
              showToast("Deschide mai întâi un PDF în Studio pentru a lipi stickere pe pagină!", "info");
              return;
            }
          }
          modal.hidden = true;
          const off = (dropCascade % 5) * 0.032;
          dropCascade++;

          if (st.kind === "sticky") {
            const noteOp = {
              id: `note_${Date.now()}`,
              type: "sticky_note",
              x0: Math.min(0.7, 0.34 + off),
              y0: Math.min(0.74, 0.28 + off),
              x1: Math.min(0.95, 0.34 + off + 0.25),
              y1: Math.min(0.95, 0.28 + off + 0.18),
              text: st.default_text || "Notiță...",
              note_color: st.note_color,
              font_size_pt: 11.5,
            };
            pushEditorOp(noteOp);
            renderEditorDomObjects(noteOp.id);
            showToast(`Post-it 3D adăugat pe pagină!`, "success");
          } else {
            pushEditorOp({
              type: "image",
              x0: Math.min(0.72, 0.36 + off),
              y0: Math.min(0.78, 0.34 + off),
              x1: Math.min(0.96, 0.36 + off + (st.w || 0.24)),
              y1: Math.min(0.96, 0.34 + off + (st.h || 0.07)),
              data_url: previewUrl,
            });
            showToast(`Sticker „${st.title}” lipit pe pagină!`, "success");
          }
        };
        grid.appendChild(card);
      }
    };

    const openBtn = $("#btnEdOpenStickers");
    if (openBtn) {
      openBtn.onclick = () => {
        renderCatalog();
        modal.hidden = false;
      };
    }
    $("#btnCloseStickersModal").onclick = () => (modal.hidden = true);
    $$("#stickerCatTabs .seg-tab").forEach((tab) => {
      tab.onclick = () => {
        activeCat = tab.dataset.stcat;
        $$("#stickerCatTabs .seg-tab").forEach((x) => x.classList.toggle("active", x === tab));
        renderCatalog();
      };
    });
  }

  function updateFolderUi() {
    const p = state.settings.output_dir || "outputs";
    const el = $("#folderPathText");
    el.textContent = p.split(/[\\/]/).filter(Boolean).slice(-2).join("\\") || p;
    el.title = p;
  }

  async function init() {
    initAuroraCanvas();
    initSpatial3DEffects();
    setupStickersGallery();
    bindEvents();
    setupGlobalDrop();
    syncEditorLayerInteractivity();
    try {
      const h = await api("/api/health");
      state.settings = h.settings || state.settings;
      $("#sidebarVerTag").textContent = `v${h.version || "1.1.0"}`;
      applyTheme(state.settings.theme || "dark");
      updateFolderUi();
      await loadHistory();
    } catch (_) {
      showToast("Backend-ul local nu răspunde.", "error");
    }
  }

  init();
})();
