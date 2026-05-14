// Stacks reader runtime. Runs inside the WebKitWebView that displays book
// content. Communicates with the GTK side through the
// `window.webkit.messageHandlers.stacks.postMessage(...)` channel.
(function () {
  "use strict";

  const send = (kind, payload) => {
    // WebKitGTK 6's JSCValue.to_json double-encodes when we pass a string
    // (it sees a primitive and JSON-encodes it). Posting the dict directly
    // gives the Python side a proper JSON object on first parse.
    try {
      window.webkit.messageHandlers.stacks.postMessage({
        kind,
        payload: payload || {},
      });
    } catch (e) {
      console.error("stacks bridge error", e);
    }
  };

  const state = {
    chapterIndex: 0,
    chapterCount: 1,
    longPressTimer: null,
    longPressWord: null,
    pendingHighlights: [],
    pendingBookmarks: [],
    settings: { fontFamily: "serif", fontSize: 18, lineHeight: 1.6, pageMargin: 32 },
    eInk: false,
  };

  function scrollBehavior() {
    return state.eInk ? "auto" : "smooth";
  }

  const root = () => document.documentElement;

  function applySettings(s) {
    Object.assign(state.settings, s);
    const r = root();
    r.style.setProperty("--stacks-font-family", state.settings.fontFamily);
    r.style.setProperty("--stacks-font-size", state.settings.fontSize + "px");
    r.style.setProperty("--stacks-line-height", String(state.settings.lineHeight));
    r.style.setProperty("--stacks-page-margin", state.settings.pageMargin + "px");
  }

  function applyTheme(theme) {
    document.body.dataset.theme = theme || "light";
  }

  // Build a path identifier for a node within the chapter so we can persist
  // selections across reloads. We use a simple index path from #content.
  function pathFor(node) {
    const parts = [];
    let cur = node;
    const root = document.getElementById("content");
    while (cur && cur !== root) {
      const parent = cur.parentNode;
      if (!parent) break;
      const idx = Array.prototype.indexOf.call(parent.childNodes, cur);
      parts.unshift(idx);
      cur = parent;
    }
    return parts.join("/");
  }

  function nodeFor(path) {
    const parts = path.split("/").filter((s) => s.length > 0).map(Number);
    let cur = document.getElementById("content");
    for (const idx of parts) {
      if (!cur || !cur.childNodes[idx]) return null;
      cur = cur.childNodes[idx];
    }
    return cur;
  }

  function describeRange(range) {
    return {
      startPath: pathFor(range.startContainer),
      startOffset: range.startOffset,
      endPath: pathFor(range.endContainer),
      endOffset: range.endOffset,
      text: range.toString(),
      chapter: state.chapterIndex,
    };
  }

  function rangeFromDescriptor(d) {
    const start = nodeFor(d.startPath);
    const end = nodeFor(d.endPath);
    if (!start || !end) return null;
    const r = document.createRange();
    try {
      r.setStart(start, Math.min(d.startOffset, (start.length || 0)));
      r.setEnd(end, Math.min(d.endOffset, (end.length || 0)));
    } catch (e) {
      return null;
    }
    return r;
  }

  function paintHighlight(descriptor) {
    const range = rangeFromDescriptor(descriptor);
    if (!range) return;
    const span = document.createElement("mark");
    span.className = "stacks-highlight";
    span.dataset.id = descriptor.id || "";
    if (descriptor.color) span.dataset.color = descriptor.color;
    if (descriptor.note) span.dataset.note = "1";
    try {
      range.surroundContents(span);
    } catch (e) {
      // surroundContents fails across element boundaries; fall back to
      // manual extraction.
      const frag = range.extractContents();
      span.appendChild(frag);
      range.insertNode(span);
    }
  }

  function getSelectionRect() {
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return null;
    const r = sel.getRangeAt(0).getBoundingClientRect();
    return { x: r.left, y: r.top, width: r.width, height: r.height };
  }

  function reportSelection() {
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0 || sel.isCollapsed) {
      send("selection-cleared");
      return;
    }
    const range = sel.getRangeAt(0);
    const desc = describeRange(range);
    send("selection-changed", { ...desc, rect: getSelectionRect() });
  }

  document.addEventListener("selectionchange", () => {
    // Debounce a tick so the selection settles.
    clearTimeout(state.selTimer);
    state.selTimer = setTimeout(reportSelection, 120);
  });

  // Long-press: on touchstart over a word, start a timer. If the user holds
  // for ~500ms without moving, send the word back for lookup.
  function wordAtPoint(x, y) {
    let range;
    if (document.caretRangeFromPoint) {
      range = document.caretRangeFromPoint(x, y);
    } else if (document.caretPositionFromPoint) {
      const pos = document.caretPositionFromPoint(x, y);
      if (!pos) return null;
      range = document.createRange();
      range.setStart(pos.offsetNode, pos.offset);
      range.setEnd(pos.offsetNode, pos.offset);
    }
    if (!range) return null;
    const node = range.startContainer;
    if (node.nodeType !== Node.TEXT_NODE) return null;
    const text = node.textContent;
    let start = range.startOffset;
    let end = range.startOffset;
    const re = /[\p{L}\p{N}’'-]/u;
    while (start > 0 && re.test(text[start - 1])) start--;
    while (end < text.length && re.test(text[end])) end++;
    const word = text.slice(start, end);
    if (!word.trim()) return null;
    return { word, node, start, end };
  }

  function handleLongPressStart(x, y) {
    state.longPressTimer = setTimeout(() => {
      const hit = wordAtPoint(x, y);
      if (!hit) return;
      const range = document.createRange();
      range.setStart(hit.node, hit.start);
      range.setEnd(hit.node, hit.end);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      const rect = range.getBoundingClientRect();
      send("define-word", {
        word: hit.word,
        rect: { x: rect.left, y: rect.top, width: rect.width, height: rect.height },
      });
    }, 500);
  }

  function cancelLongPress() {
    if (state.longPressTimer) {
      clearTimeout(state.longPressTimer);
      state.longPressTimer = null;
    }
  }

  // Track the initial touch position so touchend can decide between
  // "tap" (edge-zone page turn), "swipe" (horizontal page turn) and
  // "scroll" (let the browser handle vertical motion).
  let touchStart = null;
  // Touchscreens synthesize a click after touchend; the click handler
  // below uses this timestamp to ignore that follow-up so a single tap
  // doesn't turn the page twice.
  let lastTouchEndAt = 0;

  document.addEventListener("touchstart", (e) => {
    if (e.touches.length !== 1) { touchStart = null; return; }
    const t = e.touches[0];
    touchStart = { x: t.clientX, y: t.clientY, time: Date.now() };
    handleLongPressStart(t.clientX, t.clientY);
  }, { passive: true });

  document.addEventListener("touchmove", (e) => {
    cancelLongPress();
    if (!touchStart || !e.touches[0]) return;
    const dx = e.touches[0].clientX - touchStart.x;
    const dy = e.touches[0].clientY - touchStart.y;
    // Once vertical motion dominates we know the user is scrolling, not
    // swiping; drop the start so touchend won't fire a page turn.
    if (Math.abs(dy) > 12 && Math.abs(dy) > Math.abs(dx)) touchStart = null;
  }, { passive: true });

  document.addEventListener("touchend", (e) => {
    cancelLongPress();
    const start = touchStart;
    touchStart = null;
    lastTouchEndAt = Date.now();
    if (!start) return;
    const t = (e.changedTouches && e.changedTouches[0]) || null;
    if (!t) return;
    const dx = t.clientX - start.x;
    const dy = t.clientY - start.y;
    const dt = Date.now() - start.time;
    if (dt > 600) return;
    // Horizontal swipe: distinctly sideways travel.
    if (Math.abs(dx) >= 60 && Math.abs(dx) > Math.abs(dy) * 1.5) {
      if (!hasActiveSelection()) {
        if (dx < 0) goNext(); else goPrev();
      }
      return;
    }
    // Edge tap: a near-stationary touch in the left/right edge zone.
    if (Math.abs(dx) < 12 && Math.abs(dy) < 12 && dt < 350) {
      maybeEdgeTap(t.clientX, t.target);
    }
  }, { passive: true });

  document.addEventListener("touchcancel", () => {
    cancelLongPress();
    touchStart = null;
  }, { passive: true });

  // Mouse: a 600ms hold of the right button counts as a long-press, while
  // double-click triggers a quick lookup of the clicked word.
  document.addEventListener("dblclick", (e) => {
    const hit = wordAtPoint(e.clientX, e.clientY);
    if (!hit) return;
    send("define-word", { word: hit.word });
  });

  // Page navigation: keyboard arrows scroll one viewport at a time and
  // request next/prev chapter at the boundary.
  const EDGE_TAP_RATIO = 0.18;

  function hasActiveSelection() {
    const sel = window.getSelection();
    return !!(sel && sel.rangeCount > 0 && !sel.isCollapsed);
  }

  function isInteractiveTarget(target) {
    if (!target || target.nodeType !== Node.ELEMENT_NODE) return false;
    return !!target.closest("a, button, input, textarea, select, mark.stacks-highlight, [data-stacks-no-page]");
  }

  function maybeEdgeTap(clientX, target) {
    if (hasActiveSelection() || isInteractiveTarget(target)) return false;
    const w = window.innerWidth || 1;
    const edge = Math.max(48, w * EDGE_TAP_RATIO);
    if (clientX <= edge) { goPrev(); return true; }
    if (clientX >= w - edge) { goNext(); return true; }
    return false;
  }

  function pageHeight() { return window.innerHeight - 16; }
  function pageWidth() { return window.innerWidth; }
  function atTop() { return window.scrollY <= 0; }
  function atBottom() {
    return window.scrollY + window.innerHeight >= document.body.scrollHeight - 2;
  }

  // Paginated mode: one viewport-wide CSS column per "page". We compute
  // the page count from #content.scrollWidth and navigate by setting
  // scrollLeft. Only active when e-ink mode is on; fixed-layout EPUBs
  // bypass it because they own their own viewport.
  function isPaginated() {
    return state.eInk && !state.fixedLayout;
  }
  function paginatedPageCount() {
    const content = document.getElementById("content");
    if (!content) return 1;
    return Math.max(1, Math.round(content.scrollWidth / pageWidth()));
  }
  function paginatedPageIndex() {
    const content = document.getElementById("content");
    if (!content) return 0;
    return Math.round(content.scrollLeft / pageWidth());
  }

  function goNext() {
    if (isPaginated()) {
      const idx = paginatedPageIndex();
      if (idx >= paginatedPageCount() - 1) {
        send("navigate", { direction: "next-chapter" });
      } else {
        document.getElementById("content").scrollLeft = (idx + 1) * pageWidth();
        reportProgress();
      }
      return;
    }
    if (atBottom()) {
      send("navigate", { direction: "next-chapter" });
    } else {
      window.scrollBy({ top: pageHeight(), behavior: scrollBehavior() });
      reportProgress();
    }
  }

  function goPrev() {
    if (isPaginated()) {
      const idx = paginatedPageIndex();
      if (idx <= 0) {
        send("navigate", { direction: "prev-chapter" });
      } else {
        document.getElementById("content").scrollLeft = (idx - 1) * pageWidth();
        reportProgress();
      }
      return;
    }
    if (atTop()) {
      send("navigate", { direction: "prev-chapter" });
    } else {
      window.scrollBy({ top: -pageHeight(), behavior: scrollBehavior() });
      reportProgress();
    }
  }

  function applyLayoutMode() {
    document.body.classList.toggle("stacks-paginated", isPaginated());
    if (isPaginated()) {
      document.getElementById("content").scrollLeft = 0;
    }
    reportProgress();
  }

  // Edge-tap with a mouse / trackpad. Touch is handled in the touchend
  // path above so we can tell a tap from a scroll-swipe; here we just
  // catch bare clicks for desktop pointer users.
  document.addEventListener("click", (e) => {
    if (e.detail > 1) return; // double-click etc. are reserved for define-word
    // Suppress the synthesized click that follows a touchend — the touch
    // path already handled the gesture, and re-running it here would turn
    // a single tap into a two-page jump.
    if (Date.now() - lastTouchEndAt < 600) return;
    if (maybeEdgeTap(e.clientX, e.target)) {
      e.preventDefault();
      e.stopPropagation();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "ArrowRight" || e.key === "PageDown" || e.key === " ") {
      e.preventDefault();
      goNext();
    } else if (e.key === "ArrowLeft" || e.key === "PageUp" || e.key === "Backspace") {
      e.preventDefault();
      goPrev();
    }
  });

  function reportProgress() {
    let pct;
    if (isPaginated()) {
      const max = Math.max(1, paginatedPageCount() - 1);
      pct = Math.min(100, Math.max(0, (paginatedPageIndex() / max) * 100));
    } else {
      const max = Math.max(1, document.body.scrollHeight - window.innerHeight);
      pct = Math.min(100, Math.max(0, (window.scrollY / max) * 100));
    }
    send("progress", {
      chapter: state.chapterIndex,
      chapterCount: state.chapterCount,
      chapterPercent: pct,
    });
  }

  let scrollTimer = null;
  const onScroll = () => {
    clearTimeout(scrollTimer);
    scrollTimer = setTimeout(reportProgress, 200);
  };
  window.addEventListener("scroll", onScroll, { passive: true });
  // In paginated mode the body doesn't scroll — #content does. Attach a
  // listener that survives across loadChapter (which preserves #content).
  document.getElementById("content").addEventListener("scroll", onScroll, { passive: true });

  window.addEventListener("resize", () => {
    if (state.fixedLayoutFit) state.fixedLayoutFit();
    if (isPaginated()) {
      // Snap scrollLeft back to a column boundary after a resize.
      const content = document.getElementById("content");
      content.scrollLeft = paginatedPageIndex() * pageWidth();
    }
    reportProgress();
  });

  function applyFixedLayout(opts) {
    const fixed = !!opts.fixedLayout;
    state.fixedLayout = fixed;
    const w = opts.viewportWidth | 0;
    const h = opts.viewportHeight | 0;
    document.body.classList.toggle("stacks-fixed-layout", fixed);
    if (!fixed || w <= 0 || h <= 0) {
      document.body.style.removeProperty("--stacks-page-w");
      document.body.style.removeProperty("--stacks-page-h");
      return;
    }
    document.body.style.setProperty("--stacks-page-w", w + "px");
    document.body.style.setProperty("--stacks-page-h", h + "px");
    const content = document.getElementById("content");
    const fit = () => {
      const scale = Math.min(window.innerWidth / w, window.innerHeight / h);
      content.style.transformOrigin = "top left";
      content.style.transform = `scale(${scale})`;
      content.style.width = w + "px";
      content.style.height = h + "px";
    };
    fit();
    state.fixedLayoutFit = fit;
  }

  function resetContentTransform(content) {
    content.style.removeProperty("transform");
    content.style.removeProperty("width");
    content.style.removeProperty("height");
    state.fixedLayoutFit = null;
  }

  // Public API invoked by the GTK side via runJavascript(). EPUB content
  // comes from a local file the user explicitly downloaded, so the inner
  // markup is treated as trusted within this sandboxed WebView.
  window.stacks = {
    loadChapter(html, opts) {
      const content = document.getElementById("content");
      resetContentTransform(content);
      // eslint-disable-next-line no-unsanitized/property -- trusted local EPUB
      content.innerHTML = html;
      state.chapterIndex = opts.index || 0;
      state.chapterCount = opts.count || 1;
      applyFixedLayout(opts);
      applyLayoutMode();
      // Resume position. `chapterPercent` (0-100) is the layout-agnostic
      // anchor we persist; translate it to a page index in paginated mode
      // and a scroll-Y in continuous mode. `scrollY` is still honored as
      // an explicit override (used by bookmark jumps), but only in
      // continuous mode where it's meaningful.
      const pct = Math.max(0, Math.min(100, Number(opts.chapterPercent) || 0));
      if (isPaginated()) {
        const last = Math.max(0, paginatedPageCount() - 1);
        const target = Math.round((pct / 100) * last);
        content.scrollLeft = target * pageWidth();
      } else if (opts.scrollY) {
        window.scrollTo(0, opts.scrollY);
      } else if (pct > 0) {
        const max = Math.max(0, document.body.scrollHeight - window.innerHeight);
        window.scrollTo(0, Math.round((pct / 100) * max));
      } else {
        window.scrollTo(0, 0);
      }
      (opts.highlights || []).forEach(paintHighlight);
      reportProgress();
      send("chapter-loaded", { index: state.chapterIndex });
    },
    setSettings(s) {
      applySettings(s);
      // Font / margin changes resize columns; re-snap to a page boundary.
      if (isPaginated()) {
        const content = document.getElementById("content");
        content.scrollLeft = paginatedPageIndex() * pageWidth();
        reportProgress();
      }
    },
    setTheme: applyTheme,
    setEInk(enabled) {
      state.eInk = !!enabled;
      document.body.dataset.eink = state.eInk ? "1" : "0";
      applyLayoutMode();
    },
    pageNext: goNext,
    pagePrev: goPrev,
    addHighlight(descriptor) { paintHighlight(descriptor); },
    removeHighlight(id) {
      document.querySelectorAll('mark.stacks-highlight[data-id="' + id + '"]').forEach((node) => {
        const parent = node.parentNode;
        while (node.firstChild) parent.insertBefore(node.firstChild, node);
        parent.removeChild(node);
      });
    },
    scrollToDescriptor(descriptor) {
      const range = rangeFromDescriptor(descriptor);
      if (!range) return;
      const rect = range.getBoundingClientRect();
      if (isPaginated()) {
        // Find the column the descriptor lives in by translating its
        // X coordinate into the content element's scroll space, then
        // jump to that page.
        const content = document.getElementById("content");
        const cRect = content.getBoundingClientRect();
        const absX = (rect.left - cRect.left) + content.scrollLeft;
        const idx = Math.max(0, Math.floor(absX / pageWidth()));
        content.scrollLeft = idx * pageWidth();
        reportProgress();
      } else {
        window.scrollTo({ top: window.scrollY + rect.top - 80, behavior: scrollBehavior() });
      }
    },
    getCurrentLocation() {
      const path = pathFor(document.elementFromPoint(window.innerWidth / 2, 24) || document.body);
      send("location", {
        chapter: state.chapterIndex,
        scrollY: window.scrollY,
        anchorPath: path,
      });
    },
    selectionFromButtons(action) {
      const sel = window.getSelection();
      if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return;
      const desc = describeRange(sel.getRangeAt(0));
      send("annotation-action", { action, descriptor: desc });
      sel.removeAllRanges();
    },
  };

  send("ready");
})();
