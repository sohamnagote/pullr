/* ============================================================================
   KLYP STUDIO — MOTION DESIGN, BUBBLE & PARTICLE ENGINE, AND TASK-SPECIFIC LOADERS
   GPU-composited transform/opacity only · Reduced-motion & Heavy-load adaptive
   ============================================================================ */
(function () {
  "use strict";

  const esc = s => String(s ?? "").replace(/[&<>"']/g, m => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
  const SPRING_EASE = "cubic-bezier(0.34, 1.38, 0.64, 1)";
  const APPLE_EASE = "cubic-bezier(0.16, 1, 0.3, 1)";
  const EXIT_EASE = "cubic-bezier(0.4, 0, 1, 1)";
  const completedOps = new Set();
  const activeAnims = new WeakMap();
  let lastOpenerEl = null;

  document.addEventListener("pointerdown", e => {
    const el = e.target?.closest?.("button, a, [role=button], .clip, .card, .tile, [data-act]");
    if (el) lastOpenerEl = el;
  }, { passive: true, capture: true });

  function getMotionPref() {
    try {
      if (document.documentElement.classList.contains("no-decor")) return "reduced";
      if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return "reduced";
      return localStorage.getItem("pullr_motion") || "full";
    } catch {
      return "full";
    }
  }

  function applyMotionPref(mode) {
    const val = ["full", "subtle", "reduced"].includes(mode) ? mode : "full";
    try { localStorage.setItem("pullr_motion", val); } catch {}
    const root = document.documentElement;
    root.classList.remove("motion-full", "motion-subtle", "motion-reduced");
    root.classList.add("motion-" + val);
    root.setAttribute("data-motion", val);
    return val;
  }

  function isReduced() {
    return getMotionPref() === "reduced";
  }

  function spring(el, keyframes, opts = {}) {
    if (!el || typeof el.animate !== "function" || isReduced()) return null;
    const durScale = getMotionPref() === "subtle" ? 0.65 : 1.0;
    return el.animate(keyframes, {
      duration: Math.max(80, Math.round((opts.duration || 280) * durScale)),
      easing: opts.easing || SPRING_EASE,
      fill: opts.fill || "both",
      delay: opts.delay || 0,
    });
  }

  function stagger(container, selector = ".clip, .card, .tile, .appcard, .key-card, .cap-card") {
    if (!container || isReduced()) return;
    let nodes = [];
    if (typeof container === "string") {
      nodes = document.querySelectorAll(container);
    } else if (container instanceof Element || container === document) {
      nodes = selector ? container.querySelectorAll(selector) : [];
    } else if (typeof container.length === "number") {
      nodes = container;
    }
    let idx = 0;
    nodes.forEach(el => {
      if (el.dataset.lgStaggered === "1") return;
      el.dataset.lgStaggered = "1";
      const delay = Math.min(idx, 10) * 26;
      idx += 1;
      el.animate(
        [
          { opacity: 0, transform: "translate3d(0, 10px, 0) scale(0.985)" },
          { opacity: 1, transform: "translate3d(0, 0, 0) scale(1)" },
        ],
        { duration: 280, delay, easing: APPLE_EASE, fill: "backwards" }
      );
    });
  }

  function shake(el) {
    if (!el || isReduced()) return;
    el.classList.remove("lg-err-shake");
    void el.offsetWidth;
    el.classList.add("lg-err-shake");
    setTimeout(() => el.classList.remove("lg-err-shake"), 320);
  }

  function cancelAnim(el) {
    const prev = activeAnims.get(el);
    if (prev) {
      try { prev.cancel(); } catch {}
      activeAnims.delete(el);
    }
  }

  function animatePage(el) {
    if (!el || typeof el.animate !== "function" || isReduced()) return null;
    cancelAnim(el);
    const dur = getMotionPref() === "subtle" ? 210 : 320;
    const a = el.animate(
      [
        { opacity: 0, transform: "translate3d(0, 10px, 0)" },
        { opacity: 1, transform: "translate3d(0, 0, 0)" },
      ],
      { duration: dur, easing: APPLE_EASE, fill: "backwards" }
    );
    activeAnims.set(el, a);
    a.onfinish = () => { if (activeAnims.get(el) === a) activeAnims.delete(el); };
    return a;
  }

  function animateRemove(el, done) {
    if (!el || typeof el.animate !== "function" || isReduced()) {
      if (typeof done === "function") done();
      return;
    }
    cancelAnim(el);
    const a = el.animate(
      [
        { opacity: 1, transform: "scale(1)" },
        { opacity: 0, transform: "scale(0.94)" },
      ],
      { duration: 150, easing: EXIT_EASE, fill: "both" }
    );
    activeAnims.set(el, a);
    a.onfinish = () => { if (typeof done === "function") done(); };
  }

  function animateReorder(container, selector = ".clip, .card, .tile, .appcard") {
    if (!container || isReduced()) return null;
    const items = Array.from(container.querySelectorAll(selector));
    const first = new Map();
    items.forEach(el => first.set(el, el.getBoundingClientRect()));
    return () => {
      items.forEach(el => {
        const a = first.get(el);
        const b = el.getBoundingClientRect();
        if (!a || !b) return;
        const dx = a.left - b.left, dy = a.top - b.top;
        if (Math.abs(dx) < 1 && Math.abs(dy) < 1) return;
        cancelAnim(el);
        const anim = el.animate(
          [
            { transform: `translate3d(${dx}px, ${dy}px, 0)` },
            { transform: "translate3d(0, 0, 0)" },
          ],
          { duration: 200, easing: SPRING_EASE, fill: "backwards" }
        );
        activeAnims.set(el, anim);
        anim.onfinish = () => { if (activeAnims.get(el) === anim) activeAnims.delete(el); };
      });
    };
  }

  function syncTabIndicator(tablist) {
    if (!tablist || isReduced()) return;
    const active = tablist.querySelector('[aria-pressed="true"], [aria-selected="true"], .on');
    let ink = tablist.querySelector(".lg-tab-ink");
    if (!active) { if (ink) ink.style.opacity = "0"; return; }
    if (!ink) {
      ink = document.createElement("span");
      ink.className = "lg-tab-ink";
      tablist.prepend(ink);
    }
    const baseW = 100;
    const x = active.offsetLeft;
    const sx = Math.max(0.2, active.offsetWidth / baseW);
    ink.style.opacity = "1";
    ink.style.transform = `translate3d(${x}px, 0, 0) scaleX(${sx})`;
  }

  function installDialogMotion() {
    if (typeof HTMLDialogElement === "undefined" || HTMLDialogElement.prototype._klypMotion) return;
    HTMLDialogElement.prototype._klypMotion = true;
    const origShowModal = HTMLDialogElement.prototype.showModal;
    const origClose = HTMLDialogElement.prototype.close;

    HTMLDialogElement.prototype.showModal = function () {
      cancelAnim(this);
      this.classList.remove("lg-closing");
      const opener = lastOpenerEl && lastOpenerEl.isConnected ? lastOpenerEl : document.activeElement;
      let dx = 0, dy = 14;
      try {
        if (opener && opener !== document.body && opener.getBoundingClientRect) {
          const or = opener.getBoundingClientRect();
          if (or.width > 0) {
            dx = Math.max(-220, Math.min(220, (or.left + or.width / 2) - (window.innerWidth / 2)));
            dy = Math.max(-180, Math.min(180, (or.top + or.height / 2) - (window.innerHeight / 2)));
          }
        }
      } catch {}
      origShowModal.call(this);
      if (isReduced() || typeof this.animate !== "function") return;
      const dur = getMotionPref() === "subtle" ? 220 : 320;
      const a = this.animate(
        [
          { opacity: 0, transform: `translate3d(${Math.round(dx * 0.25)}px, ${Math.round(dy * 0.25)}px, 0) scale(0.92)` },
          { opacity: 1, transform: "translate3d(0, 0, 0) scale(1)" },
        ],
        { duration: dur, easing: SPRING_EASE, fill: "backwards" }
      );
      activeAnims.set(this, a);
      a.onfinish = () => { if (activeAnims.get(this) === a) activeAnims.delete(this); };
    };

    HTMLDialogElement.prototype.close = function (retVal) {
      if (!this.open || this.classList.contains("lg-closing") || isReduced() || typeof this.animate !== "function") {
        cancelAnim(this);
        this.classList.remove("lg-closing");
        if (this.open) origClose.call(this, retVal);
        return;
      }
      cancelAnim(this);
      this.classList.add("lg-closing");
      const dur = getMotionPref() === "subtle" ? 160 : 240; // 25% faster exit
      const a = this.animate(
        [
          { opacity: 1, transform: "scale(1)" },
          { opacity: 0, transform: "scale(0.94)" },
        ],
        { duration: dur, easing: EXIT_EASE, fill: "both" }
      );
      activeAnims.set(this, a);
      a.onfinish = () => {
        this.classList.remove("lg-closing");
        if (this.open) origClose.call(this, retVal);
      };
    };
  }
  installDialogMotion();

  function updateDecorativePause() {
    const hidden = document.hidden;
    const heavy = document.documentElement.classList.contains("heavy-processing");
    let videoPlaying = false;
    try {
      const vids = document.querySelectorAll("video");
      for (let i = 0; i < vids.length; i++) {
        if (!vids[i].paused && !vids[i].ended) { videoPlaying = true; break; }
      }
    } catch {}
    document.documentElement.classList.toggle("lg-paused", hidden || heavy || videoPlaying);
  }

  document.addEventListener("visibilitychange", updateDecorativePause);
  document.addEventListener("play", updateDecorativePause, true);
  document.addEventListener("pause", updateDecorativePause, true);
  document.addEventListener("ended", updateDecorativePause, true);

  function setHeavyLoad(busy) {
    document.documentElement.classList.toggle("heavy-processing", !!busy);
    updateDecorativePause();
  }

  /* ---------- Restrained Translucent Glass Bubbles & Particle Bursts ---------- */
  const PullrBubbles = {
    attachAmbient(container, opts = {}) {
      if (!container || isReduced()) return;
      if (document.documentElement.classList.contains("heavy-processing")) return;
      if (container.querySelector(":scope > .lg-bubble-layer")) return;

      const count = Math.min(9, Math.max(2, Number(opts.count || 6)));
      const layer = document.createElement("div");
      layer.className = "lg-bubble-layer";
      layer.setAttribute("aria-hidden", "true");

      const seeds = [
        [10, 18, 46, 0.42, 17, 16, -18],
        [78, 16, 62, 0.34, 21, -18, 14],
        [24, 74, 34, 0.38, 15, 12, 16],
        [86, 68, 52, 0.30, 23, -14, -20],
        [52, 12, 26, 0.46, 14, 10, 14],
        [64, 80, 38, 0.32, 19, -12, 12],
        [16, 46, 22, 0.40, 16, 15, -10],
        [91, 40, 30, 0.36, 20, -16, 10],
        [42, 86, 20, 0.35, 13, 8, -14],
      ];

      for (let i = 0; i < count; i++) {
        const [x, y, sz, op, dur, dx, dy] = seeds[i % seeds.length];
        const b = document.createElement("span");
        b.className = "lg-bubble";
        b.style.left = x + "%";
        b.style.top = y + "%";
        b.style.width = sz + "px";
        b.style.height = sz + "px";
        b.style.opacity = String(op);
        b.style.setProperty("--dur", dur + "s");
        b.style.setProperty("--delay", (-i * 1.9).toFixed(1) + "s");
        b.style.setProperty("--dx", dx + "px");
        b.style.setProperty("--dy", dy + "px");
        layer.appendChild(b);
      }

      if (getComputedStyle(container).position === "static") {
        container.style.position = "relative";
      }
      container.prepend(layer);
    },

    ripple(el, ev) {
      if (!el || isReduced() || typeof el.animate !== "function") return;
      const rect = el.getBoundingClientRect();
      if (!rect.width || !rect.height || rect.width < 40) return;
      const cx = ev && ev.clientX ? ev.clientX - rect.left : rect.width * 0.5;
      const cy = ev && ev.clientY ? ev.clientY - rect.top : rect.height * 0.5;
      const ring = document.createElement("span");
      ring.className = "lg-ripple-ring";
      const size = Math.max(rect.width, rect.height) * 0.9;
      ring.style.width = size + "px";
      ring.style.height = size + "px";
      ring.style.left = cx + "px";
      ring.style.top = cy + "px";
      if (getComputedStyle(el).position === "static") el.style.position = "relative";
      el.appendChild(ring);
      const a = ring.animate(
        [
          { transform: "translate(-50%, -50%) scale(0.15)", opacity: 0.72 },
          { transform: "translate(-50%, -50%) scale(1.35)", opacity: 0 },
        ],
        { duration: 420, easing: APPLE_EASE, fill: "forwards" }
      );
      a.onfinish = () => ring.remove();
    },

    burst(targetEl, count = 8) {
      if (!targetEl || isReduced() || typeof document.body.animate !== "function") return;
      if (document.documentElement.classList.contains("heavy-processing")) return;
      const rect = targetEl.getBoundingClientRect();
      if (!rect.width) return;
      const cx = rect.left + rect.width * 0.5;
      const cy = rect.top + rect.height * 0.5;
      const n = Math.min(10, Math.max(4, count));
      for (let i = 0; i < n; i++) {
        const dot = document.createElement("span");
        dot.className = "lg-burst-dot";
        const ang = (Math.PI * 2 * i) / n + (i % 2 ? 0.18 : -0.12);
        const dist = 24 + (i % 3) * 14;
        const tx = Math.cos(ang) * dist;
        const ty = Math.sin(ang) * dist - 8;
        dot.style.left = cx + "px";
        dot.style.top = cy + "px";
        dot.style.color = i % 2 === 0 ? "var(--brand)" : "var(--blue)";
        dot.style.background = "currentColor";
        document.body.appendChild(dot);
        const anim = dot.animate(
          [
            { transform: "translate3d(-50%, -50%, 0) scale(0.4)", opacity: 0.95 },
            { transform: `translate3d(calc(-50% + ${tx}px), calc(-50% + ${ty}px), 0) scale(1)`, opacity: 0 },
          ],
          { duration: 520, easing: APPLE_EASE, fill: "forwards" }
        );
        anim.onfinish = () => dot.remove();
      }
    },
  };

  /* ---------- Dedicated Task-Specific Motion-Graphics Processing System ---------- */
  const PullrProcessMotion = {
    classify(stageText, statusText = "") {
      const st = String(statusText || "").toLowerCase();
      const t = String(stageText || "").toLowerCase();
      if (st === "done" || t === "done" || t === "ready") return "success";
      if (st === "error" || st === "failed" || /fail|stopped|error/.test(t)) return "error";
      if (st === "cancelled" || /cancel/.test(t)) return "cancelled";
      if (/model|downloading the|speech model/.test(t)) return "model_dl";
      if (/scan|folder|drive.*list/.test(t)) return "gdrive_scan";
      if (/align|forced|word/.test(t)) return "align";
      if (/transcrib|writing the transcript|reading the transcript|speech engine/.test(t)) return "transcribe";
      if (/looking|finding|moment|detect|clip-worthy/.test(t)) return "detect";
      if (/clean|retention|reclaim|delet/.test(t)) return "storage_clean";
      if (/render|verify|export|mak/.test(t)) return "render";
      if (/download|getting|fetching|extract/.test(t)) return "download";
      return "generate";
    },

    render(opts) {
      const kind = opts.kind || this.classify(opts.stage, opts.status);
      const prog = opts.progress == null ? null : Math.max(0, Math.min(1, Number(opts.progress)));
      const indet = prog == null || prog <= 0.015;
      const pctTxt = indet ? "Working" : `${Math.floor(prog * 100)}%`;
      const circ = 2 * Math.PI * 11;
      const dashOff = indet ? circ * 0.68 : circ * (1 - prog);

      let visHtml = "";
      let extraHtml = "";

      if (kind === "download" || kind === "model_dl" || kind === "render") {
        visHtml = `<div class="lg-proc-vis lg-proc-ring"><svg viewBox="0 0 28 28" aria-hidden="true">
          <circle class="ring-bg" cx="14" cy="14" r="11"></circle>
          ${indet ? `<circle class="ring-spin" cx="14" cy="14" r="11"></circle>` : `<circle class="ring-fg" cx="14" cy="14" r="11" stroke-dasharray="${circ.toFixed(1)}" stroke-dashoffset="${dashOff.toFixed(1)}"></circle>`}
        </svg></div>`;
      } else if (kind === "gdrive_scan") {
        visHtml = `<div class="lg-proc-vis"><span class="lg-scan-beam" aria-hidden="true"></span>
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="var(--brand)" stroke-width="2" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg></div>`;
      } else if (kind === "transcribe") {
        visHtml = `<div class="lg-proc-vis"><span class="lg-wave" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></span></div>`;
      } else if (kind === "align") {
        visHtml = `<div class="lg-proc-vis"><span class="lg-wave" aria-hidden="true"><i></i><i></i><i></i></span></div>`;
        extraHtml = `<div class="lg-align-track" aria-hidden="true">
          <span class="lg-align-tok locked">CTC 20ms</span>
          <span class="lg-align-tok active">Aligning words</span>
          <span class="lg-align-tok">VAD verified</span>
        </div>`;
      } else if (kind === "detect" || kind === "generate") {
        visHtml = `<div class="lg-proc-vis"><svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="var(--blue)" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg></div>`;
        extraHtml = `<div class="lg-detect-track" aria-hidden="true"><div class="lg-detect-beam"></div></div>`;
      } else if (kind === "storage_clean") {
        visHtml = `<div class="lg-proc-vis"><span class="lg-scan-beam" aria-hidden="true"></span>
          <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="var(--brand)" stroke-width="2" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg></div>`;
      } else if (kind === "success") {
        visHtml = `<div class="lg-proc-vis"><svg class="lg-check-svg" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="var(--good)" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 13l4 4L19 7"/></svg></div>`;
      } else {
        visHtml = `<div class="lg-proc-vis"><svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="var(--bad)" stroke-width="2.2" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/></svg></div>`;
      }

      const stageBadge = `<span class="pill ${kind === "error" ? "bad" : kind === "success" ? "ok" : "brand"}" style="font-size:10.5px">${esc(opts.label || opts.stage || "Processing")}</span>`;
      const metaParts = [];
      if (opts.opId) metaParts.push(`<b data-pp="${esc(opts.opId)}">${pctTxt}</b>`);
      if (opts.startedAt) metaParts.push(`<span data-jel="${opts.startedAt}">0:00</span> elapsed`);
      if (opts.etaHtml) metaParts.push(opts.etaHtml);
      if (opts.detail) metaParts.push(`<span>${esc(opts.detail)}</span>`);

      return `<div class="lg-proc" data-proc-kind="${esc(kind)}">
        ${visHtml}
        <div class="lg-proc-body">
          <div class="lg-proc-title">${stageBadge}<span>${esc(opts.headline || opts.stage || "Running task")}</span></div>
          ${metaParts.length ? `<div class="lg-proc-meta">${metaParts.join(" · ")}</div>` : ""}
          ${extraHtml}
        </div>
        ${opts.actionHtml || ""}
      </div>`;
    },

    celebrateOnce(opId, targetEl) {
      if (!opId || completedOps.has(opId)) return;
      completedOps.add(opId);
      PullrBubbles.burst(targetEl, 8);
    },
  };

  /* ---------- Accessible Level-4 Glass Tooltips & Tactile Click Ripples ---------- */
  function initInteractions() {
    let tipEl = document.getElementById("lgTooltip");
    if (!tipEl) {
      tipEl = document.createElement("div");
      tipEl.id = "lgTooltip";
      tipEl.className = "lg-tooltip";
      tipEl.setAttribute("role", "tooltip");
      tipEl.hidden = true;
      document.body.appendChild(tipEl);
    }

    let hoverTimer = 0;
    let activeTarget = null;

    function showTip(el, immediate) {
      const txt = el?.getAttribute("data-tip") || "";
      if (!txt) return;
      clearTimeout(hoverTimer);
      activeTarget = el;
      const run = () => {
        if (activeTarget !== el) return;
        tipEl.textContent = txt;
        tipEl.hidden = false;
        const r = el.getBoundingClientRect();
        const tw = Math.min(260, tipEl.offsetWidth || 160);
        const left = Math.max(10, Math.min(window.innerWidth - tw - 10, r.left + r.width * 0.5 - tw * 0.5));
        const top = r.bottom + 8 + 40 < window.innerHeight ? r.bottom + 8 : Math.max(8, r.top - 36);
        tipEl.style.left = Math.round(left) + "px";
        tipEl.style.top = Math.round(top) + "px";
        requestAnimationFrame(() => tipEl.classList.add("show"));
      };
      if (immediate) run();
      else hoverTimer = setTimeout(run, 800);
    }

    let tipHideTimer = 0;
    function hideTip() {
      clearTimeout(hoverTimer);
      clearTimeout(tipHideTimer);
      activeTarget = null;
      tipEl.classList.remove("show");
      tipHideTimer = setTimeout(() => {
        if (!activeTarget) tipEl.hidden = true;
      }, 150);
    }

    document.addEventListener("pointerenter", e => {
      const el = e.target.closest?.("[data-tip]");
      if (el) showTip(el, false);
    }, true);
    document.addEventListener("pointerleave", e => {
      if (e.target.closest?.("[data-tip]")) hideTip();
    }, true);
    document.addEventListener("focusin", e => {
      const el = e.target.closest?.("[data-tip]");
      if (el) showTip(el, true);
    });
    document.addEventListener("focusout", hideTip);
    document.addEventListener("keydown", e => {
      if (e.key === "Escape") hideTip();
    });

    // Global tactile glass ripple on clickable glass controls
    document.addEventListener("pointerdown", e => {
      const target = e.target.closest?.(".btn, .chip, .tile-o, .tabbtn, .perf-mode");
      if (target && !target.disabled) {
        PullrBubbles.ripple(target, e);
      }
    }, { passive: true });
  }

  // Initialize root motion mode immediately
  applyMotionPref(getMotionPref());
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initInteractions, { once: true });
  } else {
    initInteractions();
  }

  window.PullrMotion = {
    getPref: getMotionPref,
    setPref: applyMotionPref,
    isReduced,
    spring,
    stagger,
    shake,
    setHeavyLoad,
    animatePage,
    animateRemove,
    animateReorder,
    syncTabIndicator,
  };
  window.PullrBubbles = PullrBubbles;
  window.PullrProcessMotion = PullrProcessMotion;

  /* ---------- Primary Accent & Per-Mode Background Color Wheel ---------- */
  const ACCENT_KEY = "pullr_accent";
  const BG_DARK_KEY = "klyp_bg_dark";
  const BG_LIGHT_KEY = "klyp_bg_light";
  const DEFAULT_DARK_ACCENT = "#b7ff3c";
  const DEFAULT_LIGHT_ACCENT = "#4d7c0f";
  const DEFAULT_DARK_BG = "#000000";
  const DEFAULT_LIGHT_BG = "#eef2f7";

  function clamp01(v) { return Math.max(0, Math.min(1, v)); }

  function normalizeHex(raw) {
    let s = String(raw || "").trim().replace(/^#/, "");
    if (/^[0-9a-f]{3}$/i.test(s)) s = s.split("").map(c => c + c).join("");
    if (!/^[0-9a-f]{6}$/i.test(s)) return "";
    return "#" + s.toLowerCase();
  }

  function hexToRgb(hex) {
    const h = normalizeHex(hex);
    if (!h) return null;
    const n = parseInt(h.slice(1), 16);
    return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
  }

  function rgbToHex(r, g, b) {
    const f = n => Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2, "0");
    return "#" + f(r) + f(g) + f(b);
  }

  function mixHex(hexA, hexB, t) {
    const a = hexToRgb(hexA), b = hexToRgb(hexB);
    if (!a || !b) return hexA;
    return rgbToHex(a.r + (b.r - a.r) * t, a.g + (b.g - a.g) * t, a.b + (b.b - a.b) * t);
  }

  function relLum(rgb) {
    const ch = v => {
      const c = v / 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    };
    return 0.2126 * ch(rgb.r) + 0.7152 * ch(rgb.g) + 0.0722 * ch(rgb.b);
  }

  function rgbToHsl(r, g, b) {
    r /= 255; g /= 255; b /= 255;
    const max = Math.max(r, g, b), min = Math.min(r, g, b);
    let h = 0, s = 0;
    const l = (max + min) / 2;
    if (max !== min) {
      const d = max - min;
      s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
      if (max === r) h = (g - b) / d + (g < b ? 6 : 0);
      else if (max === g) h = (b - r) / d + 2;
      else h = (r - g) / d + 4;
      h /= 6;
    }
    return { h: h * 360, s: s * 100, l: l * 100 };
  }

  function hslToRgb(h, s, l) {
    h = ((h % 360) + 360) % 360 / 360;
    s = clamp01(s / 100);
    l = clamp01(l / 100);
    if (s === 0) {
      const v = Math.round(l * 255);
      return { r: v, g: v, b: v };
    }
    const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
    const p = 2 * l - q;
    const hue2rgb = t => {
      if (t < 0) t += 1;
      if (t > 1) t -= 1;
      if (t < 1 / 6) return p + (q - p) * 6 * t;
      if (t < 1 / 2) return q;
      if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
      return p;
    };
    return {
      r: Math.round(hue2rgb(h + 1 / 3) * 255),
      g: Math.round(hue2rgb(h) * 255),
      b: Math.round(hue2rgb(h - 1 / 3) * 255),
    };
  }

  const BRAND_VARS = ["--brand", "--brand-press", "--brand-deep", "--on-brand", "--lime-pop", "--brand-soft", "--brand-line", "--brand-glow"];

  function getAccent() {
    try {
      return normalizeHex(localStorage.getItem(ACCENT_KEY) || "");
    } catch {
      return "";
    }
  }

  function applyAccent(hexOpt) {
    const root = document.documentElement;
    const raw = hexOpt === undefined ? getAccent() : normalizeHex(hexOpt);
    if (!raw) {
      BRAND_VARS.forEach(v => root.style.removeProperty(v));
      root.removeAttribute("data-accent");
      return "";
    }
    const rgb = hexToRgb(raw);
    if (!rgb) return "";
    const theme = root.getAttribute("data-theme") || "dark";
    const lum = relLum(rgb);
    const onBrand = lum > 0.36 ? "#070a0d" : "#ffffff";
    const press = theme === "dark" ? mixHex(raw, "#ffffff", 0.16) : mixHex(raw, "#000000", 0.14);
    const deep = theme === "light" && lum > 0.42 ? mixHex(raw, "#000000", 0.34) : raw;
    root.style.setProperty("--brand", raw);
    root.style.setProperty("--lime-pop", raw);
    root.style.setProperty("--brand-press", press);
    root.style.setProperty("--brand-deep", deep);
    root.style.setProperty("--on-brand", onBrand);
    root.style.setProperty("--brand-soft", `rgba(${rgb.r}, ${rgb.g}, ${rgb.b}, 0.15)`);
    root.style.setProperty("--brand-line", `rgba(${rgb.r}, ${rgb.g}, ${rgb.b}, 0.38)`);
    root.style.setProperty("--brand-glow", `rgba(${rgb.r}, ${rgb.g}, ${rgb.b}, 0.26)`);
    root.setAttribute("data-accent", raw);
    return raw;
  }

  function setAccent(hexOpt) {
    const clean = normalizeHex(hexOpt);
    try {
      if (clean) localStorage.setItem(ACCENT_KEY, clean);
      else localStorage.removeItem(ACCENT_KEY);
    } catch {}
    return applyAccent(clean);
  }

  function getBg(themeOpt) {
    const theme = themeOpt || document.documentElement.getAttribute("data-theme") || "dark";
    const key = theme === "light" ? BG_LIGHT_KEY : BG_DARK_KEY;
    try {
      return normalizeHex(localStorage.getItem(key) || "");
    } catch {
      return "";
    }
  }

  function effectiveBgHex(themeOpt) {
    const theme = themeOpt || document.documentElement.getAttribute("data-theme") || "dark";
    return getBg(theme) || (theme === "light" ? DEFAULT_LIGHT_BG : DEFAULT_DARK_BG);
  }

  function applyBg(hexOpt) {
    const root = document.documentElement;
    const theme = root.getAttribute("data-theme") || "dark";
    const raw = hexOpt === undefined ? getBg(theme) : normalizeHex(hexOpt);
    if (!raw) {
      ["--bg", "--bg-2", "--frame"].forEach(v => root.style.removeProperty(v));
      root.removeAttribute("data-bg-custom");
      const mc = document.querySelector('meta[name="theme-color"]');
      if (mc) mc.setAttribute("content", theme === "dark" ? DEFAULT_DARK_BG : DEFAULT_LIGHT_BG);
      return "";
    }
    const bg2 = theme === "dark" ? mixHex(raw, "#ffffff", 0.03) : mixHex(raw, "#000000", 0.03);
    root.style.setProperty("--bg", raw);
    root.style.setProperty("--bg-2", bg2);
    root.style.setProperty("--frame", raw);
    root.setAttribute("data-bg-custom", raw);
    const mc = document.querySelector('meta[name="theme-color"]');
    if (mc) mc.setAttribute("content", raw);
    return raw;
  }

  function setBg(hexOpt, themeOpt) {
    const theme = themeOpt || document.documentElement.getAttribute("data-theme") || "dark";
    const key = theme === "light" ? BG_LIGHT_KEY : BG_DARK_KEY;
    const clean = normalizeHex(hexOpt);
    try {
      if (clean) localStorage.setItem(key, clean);
      else localStorage.removeItem(key);
    } catch {}
    return applyBg(clean);
  }

  function effectiveAccentHex() {
    const cur = getAccent();
    if (cur) return cur;
    const theme = document.documentElement.getAttribute("data-theme") || "dark";
    return theme === "light" ? DEFAULT_LIGHT_ACCENT : DEFAULT_DARK_ACCENT;
  }

  function mountColorWheel(rootEl, opts = {}) {
    if (!rootEl) return null;
    const canvas = rootEl.querySelector(".lg-cwheel-canvas");
    const puck = rootEl.querySelector(".lg-cwheel-puck");
    const lightRange = rootEl.querySelector("[data-cw-light]");
    const hexInput = rootEl.querySelector("[data-cw-hex]");
    const nativeInput = rootEl.querySelector("[data-cw-native]");
    if (!canvas || !puck) return null;

    const size = 184;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = size * dpr;
    canvas.height = size * dpr;
    canvas.style.width = size + "px";
    canvas.style.height = size + "px";
    const ctx = canvas.getContext("2d");

    const initHex = normalizeHex(opts.initialHex || effectiveAccentHex()) || DEFAULT_DARK_ACCENT;
    const initRgb = hexToRgb(initHex);
    let hsl = rgbToHsl(initRgb.r, initRgb.g, initRgb.b);
    if (!opts.allowDark) {
      if (hsl.l < 15) hsl.l = 52;
      if (hsl.l > 88) hsl.l = 56;
    }

    function drawWheel() {
      const w = canvas.width, h = canvas.height;
      const cx = w / 2, cy = h / 2, rad = Math.min(cx, cy) - 2 * dpr;
      const img = ctx.createImageData(w, h);
      const data = img.data;
      const lum = hsl.l;
      for (let y = 0; y < h; y++) {
        for (let x = 0; x < w; x++) {
          const dx = x - cx, dy = y - cy;
          const dist = Math.sqrt(dx * dx + dy * dy);
          if (dist <= rad) {
            const hue = ((Math.atan2(dy, dx) * 180) / Math.PI + 360) % 360;
            const sat = (dist / rad) * 100;
            const c = hslToRgb(hue, sat, lum);
            const idx = (y * w + x) * 4;
            data[idx] = c.r;
            data[idx + 1] = c.g;
            data[idx + 2] = c.b;
            data[idx + 3] = dist > rad - 1.5 * dpr ? Math.max(0, Math.round((rad - dist) / (1.5 * dpr) * 255)) : 255;
          }
        }
      }
      ctx.putImageData(img, 0, 0);
    }

    function syncUI(commit = true) {
      const rgb = hslToRgb(hsl.h, hsl.s, hsl.l);
      const hex = rgbToHex(rgb.r, rgb.g, rgb.b);
      const rad = size / 2 - 4;
      const ang = (hsl.h * Math.PI) / 180;
      const dist = (clamp01(hsl.s / 100)) * rad;
      const px = size / 2 + Math.cos(ang) * dist;
      const py = size / 2 + Math.sin(ang) * dist;
      puck.style.left = px + "px";
      puck.style.top = py + "px";
      puck.style.background = hex;
      if (lightRange && document.activeElement !== lightRange) lightRange.value = String(Math.round(hsl.l));
      if (hexInput && document.activeElement !== hexInput) hexInput.value = hex.toUpperCase();
      if (nativeInput && document.activeElement !== nativeInput) nativeInput.value = hex;
      if (commit) {
        if (typeof opts.onPick === "function") opts.onPick(hex);
        else setAccent(hex);
        if (typeof opts.onChange === "function") opts.onChange(hex);
      }
    }

    function pickAt(clientX, clientY) {
      const rect = canvas.getBoundingClientRect();
      const cx = rect.width / 2, cy = rect.height / 2, rad = Math.min(cx, cy) - 2;
      let dx = clientX - rect.left - cx;
      let dy = clientY - rect.top - cy;
      let dist = Math.sqrt(dx * dx + dy * dy);
      if (dist > rad) dist = rad;
      hsl.h = ((Math.atan2(dy, dx) * 180) / Math.PI + 360) % 360;
      hsl.s = Math.round((dist / rad) * 100);
      syncUI(true);
    }

    let dragging = false;
    canvas.addEventListener("pointerdown", e => {
      dragging = true;
      canvas.setPointerCapture?.(e.pointerId);
      pickAt(e.clientX, e.clientY);
    });
    canvas.addEventListener("pointermove", e => {
      if (dragging) pickAt(e.clientX, e.clientY);
    });
    const endDrag = () => { dragging = false; };
    canvas.addEventListener("pointerup", endDrag);
    canvas.addEventListener("pointercancel", endDrag);

    lightRange?.addEventListener("input", () => {
      hsl.l = Number(lightRange.value) || 55;
      drawWheel();
      syncUI(true);
    });
    nativeInput?.addEventListener("input", () => {
      const rgb = hexToRgb(nativeInput.value);
      if (!rgb) return;
      hsl = rgbToHsl(rgb.r, rgb.g, rgb.b);
      drawWheel();
      syncUI(true);
    });
    hexInput?.addEventListener("input", () => {
      const clean = normalizeHex(hexInput.value);
      if (!clean) return;
      const rgb = hexToRgb(clean);
      hsl = rgbToHsl(rgb.r, rgb.g, rgb.b);
      drawWheel();
      syncUI(true);
    });

    drawWheel();
    syncUI(false);
    return {
      setHex(h) {
        const rgb = hexToRgb(h || effectiveAccentHex());
        if (!rgb) return;
        hsl = rgbToHsl(rgb.r, rgb.g, rgb.b);
        drawWheel();
        syncUI(false);
      },
    };
  }

  applyAccent();
  applyBg();
  window.PullrTheme = {
    getAccent,
    setAccent,
    applyAccent,
    effectiveAccentHex,
    getBg,
    setBg,
    applyBg,
    effectiveBgHex,
    mountColorWheel,
    DEFAULT_DARK_ACCENT,
    DEFAULT_LIGHT_ACCENT,
    DEFAULT_DARK_BG,
    DEFAULT_LIGHT_BG,
  };
})();
