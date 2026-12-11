/* KLYP STUDIO Pro Effects, Word-Perfect Transcript & Maximum Quality Export Workspace */
(function () {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = s => String(s ?? "").replace(/[&<>"']/g, m => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));

  const P = {
    cat: null,
    fx: null,
    eq: null,
    before: false,
    fxCat: "all",
    search: "",
    pvTimer: null,
    pvUrl: "",
    estTimer: null,
  };

  async function loadCatalog() {
    if (!P.cat) {
      P.cat = await window.api("/api/effects/catalog");
    }
    return P.cat;
  }

  function clone(o) { return JSON.parse(JSON.stringify(o)); }

  function ensureClipState(c) {
    const defFx = P.cat?.defaults || {
      adjust: { exposure: 0, brightness: 0, contrast: 1, highlights: 0, shadows: 0, whites: 0, blacks: 0, gamma: 1, saturation: 1, vibrance: 0, temperature: 0, tint: 0, hue: 0, red: 0, green: 0, blue: 0, clarity: 0, softness: 0, vignette: 0, grain: 0, fade_matte: 0 },
      sharpen: { preset: "none", intensity: 0, radius: 5, threshold: 4, detail: 0, edge: 0, denoise: 0 },
      filter: { id: "natural", intensity: 100, lut_path: "" },
      fades: { preset: "none", v_in_on: false, v_in_dur: 0.5, v_in_curve: "smooth", v_out_on: false, v_out_dur: 0.5, v_out_curve: "smooth", a_in_on: false, a_in_dur: 0.4, a_in_curve: "qsin", a_out_on: false, a_out_dur: 0.5, a_out_curve: "qsin" },
      motion: { zoom_type: "none", intensity: 50, start_scale: 1, end_scale: 1.12, dur: 2, pos_x: 0.5, pos_y: 0.5, curve: "ease_in_out", emphasis: "none", emphasis_at: 1, emphasis_dur: 0.6, keyframes: [] },
      fx: { soft_glow: 0, bloom: 0, lens_blur: 0, letterbox: 0, chromatic: 0, motion_blur: 0, scanlines: 0, glitch: 0, rgb_split: 0, flash_at: -1, flash_dur: 0.25 },
      audio: { preset: "natural", volume: 1, gain_db: 0, highpass: 0, eq_presence: 0, eq_warmth: 0, compressor: 0, limiter: true, loudnorm: false, denoise: 0, deesser: 0 },
      stack: [],
    };
    const fx = clone(defFx);
    if (c?.effects) {
      for (const k of Object.keys(defFx)) {
        if (k === "stack" && Array.isArray(c.effects.stack)) fx.stack = clone(c.effects.stack);
        else if (c.effects[k] && typeof c.effects[k] === "object") Object.assign(fx[k], c.effects[k]);
      }
    }
    P.fx = fx;
    P.eq = {
      tier: "high", resolution: "1080p", aspect: "9:16", codec: "auto", fps: "original",
      pix_fmt: "auto", custom_w: 1080, custom_h: 1920, preserve_color: true,
      ...(c?.export_quality || {}),
    };
  }

  function schedulePreview(beforeOnly) {
    if (beforeOnly !== undefined) P.before = !!beforeOnly;
    clearTimeout(P.pvTimer);
    P.pvTimer = setTimeout(fetchPreview, 220);
  }

  async function fetchPreview() {
    const D = window.D;
    if (!D?.jid || !D?.cid) return;
    const stage = $("#stage");
    if (!stage) return;
    const vid = $("video", stage);
    const j = window.jobOf?.(D.jid), c = j?.clips.find(x => x.id === D.cid);
    if (!c) return;
    const at = vid && isFinite(vid.currentTime) ? Number(c.start || 0) + vid.currentTime : (Number(c.start) + Number(c.end)) / 2;
    try {
      const resp = await fetch(`/api/jobs/${encodeURIComponent(D.jid)}/clips/${encodeURIComponent(D.cid)}/preview`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ at, effects: P.fx, before: P.before, w: 540, h: 960 }),
      });
      if (!resp.ok) return;
      const blob = await resp.blob();
      if (P.pvUrl) URL.revokeObjectURL(P.pvUrl);
      P.pvUrl = URL.createObjectURL(blob);
      let ov = $("#proPvImg", stage);
      if (!ov) {
        ov = document.createElement("img");
        ov.id = "proPvImg";
        ov.style.cssText = "position:absolute;inset:0;width:100%;height:100%;object-fit:contain;background:#000;z-index:4;pointer-events:none";
        stage.appendChild(ov);
      }
      ov.src = P.pvUrl;
      ov.hidden = false;
      const badge = $("#proPvBadge");
      if (badge) badge.textContent = P.before ? "BEFORE (Original)" : "AFTER (Live FX Preview)";
    } catch {}
  }

  function hidePreviewOverlay() {
    const ov = $("#proPvImg");
    if (ov) ov.hidden = true;
  }

  function slider(path, label, min, max, step, val, defVal, suffix = "") {
    const show = step >= 1 ? Math.round(val) : Number(val).toFixed(step <= 0.05 ? 2 : 1);
    return `<div class="tpe-row" data-fxrow="${esc(label.toLowerCase())}">
      <span>${esc(label)}</span>
      <div class="tpe-rng">
        <input type="range" min="${min}" max="${max}" step="${step}" value="${val}" data-fxpath="${path}" data-fxdef="${defVal}" data-fxsuf="${suffix}">
        <b>${show}${suffix}</b>
        <button type="button" class="btn sm ghost" data-fxrst="${path}" data-fxdef="${defVal}" title="Reset ${esc(label)}" style="height:24px;padding:0 6px;font-size:11px">↺</button>
      </div>
    </div>`;
  }

  function renderEffectsPane() {
    const box = $("#proEffectsPane");
    if (!box || !P.cat || !P.fx) return;
    const fx = P.fx;
    const cats = [
      ["all", "All"], ["looks", "Podcast Looks"], ["adjust", "Lighting & Color"], ["sharpen", "Sharpening"],
      ["filters", "Filters & LUT"], ["fades", "Fades"], ["motion", "Zoom & Motion"], ["fx", "Advanced FX"], ["stack", "Effect Stack"]
    ];
    const showSec = k => P.fxCat === "all" || P.fxCat === k;
    const q = (P.search || "").toLowerCase().trim();
    const matchQ = txt => !q || String(txt).toLowerCase().includes(q);

    box.innerHTML = `
      <div class="row" style="gap:6px;flex-wrap:wrap;margin-bottom:8px">
        <input id="proFxSearch" type="search" value="${esc(P.search)}" placeholder="Search effects, filters, looks…" style="flex:1;min-width:160px;height:34px">
        <button type="button" class="btn sm ${P.before ? "primary" : "ghost"}" data-proact="togglebefore">${P.before ? "Showing: Before" : "Before / After"}</button>
        <button type="button" class="btn sm ghost" data-proact="hidepv">Video</button>
        <button type="button" class="btn sm ghost" data-proact="resetall">Reset All</button>
      </div>
      <div id="proPvBadge" class="sub" style="font-size:11px;margin-bottom:6px">${P.before ? "BEFORE (Original)" : "Live FFmpeg Preview (debounced)"}</div>
      <div class="row" style="gap:4px;flex-wrap:wrap;margin-bottom:10px">
        ${cats.map(([k, l]) => `<button type="button" class="chip sm ${P.fxCat === k ? "on" : ""}" data-procat="${k}">${esc(l)}</button>`).join("")}
      </div>

      ${showSec("looks") ? `<div class="card" style="padding:10px;margin-bottom:8px">
        <div class="row" style="justify-content:space-between;margin-bottom:6px"><b>Podcast &amp; Clipping Looks</b>
          <button type="button" class="btn sm" data-proact="savepreset">Save Custom Preset</button></div>
        <div class="row" style="gap:5px;flex-wrap:wrap">
          ${(P.cat.podcast_looks || []).filter(p => matchQ(p.label)).map(p => `<button type="button" class="chip sm" data-prolook="${esc(p.id)}">${esc(p.label)}</button>`).join("")}
          ${(P.cat.custom_presets || []).filter(p => matchQ(p.name)).map(p => `<span class="chip sm" style="gap:4px"><button type="button" style="border:0;background:none;color:inherit;cursor:pointer;padding:0;font:inherit" data-procustom="${esc(p.id)}">${esc(p.name)}</button><button type="button" style="border:0;background:none;color:var(--bad);cursor:pointer;padding:0 2px" data-prodelpre="${esc(p.id)}" title="Delete preset">×</button></span>`).join("")}
        </div>
      </div>` : ""}

      ${showSec("adjust") ? `<div class="card" style="padding:10px;margin-bottom:8px"><b>Basic Adjustments (Lighting, Color &amp; Image)</b>
        ${[
          ["adjust.exposure", "Exposure", -1, 1, 0.05, fx.adjust.exposure, 0, ""],
          ["adjust.brightness", "Brightness", -0.5, 0.5, 0.02, fx.adjust.brightness, 0, ""],
          ["adjust.contrast", "Contrast", 0.5, 2.0, 0.02, fx.adjust.contrast, 1, ""],
          ["adjust.highlights", "Highlights", -1, 1, 0.05, fx.adjust.highlights, 0, ""],
          ["adjust.shadows", "Shadows", -1, 1, 0.05, fx.adjust.shadows, 0, ""],
          ["adjust.whites", "Whites", -1, 1, 0.05, fx.adjust.whites, 0, ""],
          ["adjust.blacks", "Blacks", -1, 1, 0.05, fx.adjust.blacks, 0, ""],
          ["adjust.gamma", "Gamma", 0.5, 2.0, 0.02, fx.adjust.gamma, 1, ""],
          ["adjust.saturation", "Saturation", 0, 2.5, 0.05, fx.adjust.saturation, 1, ""],
          ["adjust.vibrance", "Vibrance", -1, 1, 0.05, fx.adjust.vibrance, 0, ""],
          ["adjust.temperature", "Temperature", -100, 100, 2, fx.adjust.temperature, 0, ""],
          ["adjust.tint", "Tint", -1, 1, 0.05, fx.adjust.tint, 0, ""],
          ["adjust.hue", "Hue", -180, 180, 2, fx.adjust.hue, 0, "°"],
          ["adjust.red", "Red Channel", -0.5, 0.5, 0.02, fx.adjust.red, 0, ""],
          ["adjust.green", "Green Channel", -0.5, 0.5, 0.02, fx.adjust.green, 0, ""],
          ["adjust.blue", "Blue Channel", -0.5, 0.5, 0.02, fx.adjust.blue, 0, ""],
          ["adjust.clarity", "Clarity", 0, 1, 0.05, fx.adjust.clarity, 0, ""],
          ["adjust.softness", "Softness", 0, 1, 0.05, fx.adjust.softness, 0, ""],
          ["adjust.vignette", "Vignette", 0, 1, 0.05, fx.adjust.vignette, 0, ""],
          ["adjust.grain", "Film Grain", 0, 100, 2, fx.adjust.grain, 0, ""],
          ["adjust.fade_matte", "Fade Matte", 0, 0.5, 0.02, fx.adjust.fade_matte, 0, ""],
        ].filter(x => matchQ(x[1])).map(x => slider(...x)).join("")}
      </div>` : ""}

      ${showSec("sharpen") ? `<div class="card" style="padding:10px;margin-bottom:8px"><b>Professional Sharpening (Halo-Safe)</b>
        <div class="row" style="gap:5px;flex-wrap:wrap;margin:6px 0">
          ${(P.cat.sharpen_presets || []).map(p => `<button type="button" class="chip sm ${fx.sharpen.preset === p.id ? "on" : ""}" data-prosharp="${esc(p.id)}">${esc(p.label)}</button>`).join("")}
        </div>
        ${slider("sharpen.intensity", "Intensity", 0, 2, 0.05, fx.sharpen.intensity, 0, "")}
        ${slider("sharpen.radius", "Radius", 3, 9, 2, fx.sharpen.radius, 5, "px")}
        ${slider("sharpen.threshold", "Threshold", 0, 30, 1, fx.sharpen.threshold, 4, "")}
        ${slider("sharpen.detail", "Detail (CAS)", 0, 1, 0.05, fx.sharpen.detail, 0, "")}
        ${slider("sharpen.edge", "Edge Enhance", 0, 1, 0.05, fx.sharpen.edge, 0, "")}
        ${slider("sharpen.denoise", "Noise Reduction", 0, 1, 0.05, fx.sharpen.denoise, 0, "")}
      </div>` : ""}

      ${showSec("filters") ? `<div class="card" style="padding:10px;margin-bottom:8px"><b>Cinematic Filter Library &amp; .cube LUT</b>
        <div class="row" style="gap:5px;flex-wrap:wrap;margin:6px 0">
          ${(P.cat.filters || []).filter(f => matchQ(f.label)).map(f => `<button type="button" class="chip sm ${fx.filter.id === f.id ? "on" : ""}" data-proflt="${esc(f.id)}" title="${esc(f.desc)}">${esc(f.label)}</button>`).join("")}
        </div>
        ${slider("filter.intensity", "Filter Intensity", 0, 100, 2, fx.filter.intensity, 100, "%")}
        <div class="row" style="gap:6px;margin-top:6px;flex-wrap:wrap">
          <label class="btn sm ghost" style="cursor:pointer">Import .cube LUT<input type="file" id="proLutInput" accept=".cube" hidden></label>
          <span class="sub" style="font-size:11px">${fx.filter.lut_path ? esc(fx.filter.lut_path.split(/[\\/]/).pop()) : "No LUT loaded"}</span>
          ${fx.filter.lut_path ? `<button type="button" class="btn sm ghost" data-proact="clearlut">Clear LUT</button>` : ""}
        </div>
      </div>` : ""}

      ${showSec("fades") ? `<div class="card" style="padding:10px;margin-bottom:8px"><b>Video &amp; Audio Fades</b>
        <div class="row" style="gap:5px;flex-wrap:wrap;margin:6px 0">
          ${(P.cat.fade_presets || []).map(p => `<button type="button" class="chip sm ${fx.fades.preset === p.id ? "on" : ""}" data-profade="${esc(p.id)}">${esc(p.label)}</button>`).join("")}
        </div>
        <div class="row" style="gap:10px;flex-wrap:wrap;font-size:12px;margin:4px 0">
          <label><input type="checkbox" data-fxchk="fades.v_in_on" ${fx.fades.v_in_on ? "checked" : ""}> Video Fade In</label>
          <label><input type="checkbox" data-fxchk="fades.v_out_on" ${fx.fades.v_out_on ? "checked" : ""}> Video Fade Out</label>
          <label><input type="checkbox" data-fxchk="fades.a_in_on" ${fx.fades.a_in_on ? "checked" : ""}> Audio Fade In</label>
          <label><input type="checkbox" data-fxchk="fades.a_out_on" ${fx.fades.a_out_on ? "checked" : ""}> Audio Fade Out</label>
        </div>
        ${slider("fades.v_in_dur", "Video In Dur", 0.1, 4, 0.1, fx.fades.v_in_dur, 0.5, "s")}
        ${slider("fades.v_out_dur", "Video Out Dur", 0.1, 4, 0.1, fx.fades.v_out_dur, 0.5, "s")}
        ${slider("fades.a_in_dur", "Audio In Dur", 0.1, 4, 0.1, fx.fades.a_in_dur, 0.4, "s")}
        ${slider("fades.a_out_dur", "Audio Out Dur", 0.1, 4, 0.1, fx.fades.a_out_dur, 0.5, "s")}
      </div>` : ""}

      ${showSec("motion") ? `<div class="card" style="padding:10px;margin-bottom:8px"><b>Zoom, Motion, Emphasis &amp; Keyframes</b>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;margin:6px 0">
          <label class="f" style="font-size:12px">Zoom Type
            <select data-fxsel="motion.zoom_type">${(P.cat.zoom_types || []).map(z => `<option value="${esc(z)}" ${fx.motion.zoom_type === z ? "selected" : ""}>${esc(z.replace(/_/g, " "))}</option>`).join("")}</select>
          </label>
          <label class="f" style="font-size:12px">Emphasis Effect
            <select data-fxsel="motion.emphasis">${(P.cat.emphasis_types || []).map(z => `<option value="${esc(z)}" ${fx.motion.emphasis === z ? "selected" : ""}>${esc(z.replace(/_/g, " "))}</option>`).join("")}</select>
          </label>
        </div>
        ${slider("motion.intensity", "Zoom Intensity", 0, 100, 5, fx.motion.intensity, 50, "%")}
        ${slider("motion.dur", "Zoom Duration", 0.3, 15, 0.2, fx.motion.dur, 2.0, "s")}
        ${slider("motion.emphasis_at", "Emphasis At", 0, 60, 0.2, fx.motion.emphasis_at, 1.0, "s")}
        <div class="row" style="justify-content:space-between;margin-top:6px">
          <small class="sub">Keyframes (${(fx.motion.keyframes || []).length})</small>
          <button type="button" class="btn sm ghost" data-proact="addkf">+ Add Keyframe</button>
        </div>
        <div style="display:grid;gap:4px;margin-top:4px">
          ${(fx.motion.keyframes || []).map((kf, i) => `<div class="row" style="gap:4px;font-size:11px">
            <span>t=${kf.t}s</span><span>scale=${kf.scale}x</span>
            <button type="button" class="btn sm ghost" data-prodelkf="${i}">×</button>
          </div>`).join("")}
        </div>
      </div>` : ""}

      ${showSec("fx") ? `<div class="card" style="padding:10px;margin-bottom:8px"><b>Advanced Visual FX</b>
        ${[
          ["fx.soft_glow", "Soft Glow", 0, 1, 0.05, fx.fx.soft_glow, 0, ""],
          ["fx.bloom", "Bloom", 0, 1, 0.05, fx.fx.bloom, 0, ""],
          ["fx.lens_blur", "Lens Blur", 0, 1, 0.05, fx.fx.lens_blur, 0, ""],
          ["fx.letterbox", "Letterbox", 0, 0.25, 0.01, fx.fx.letterbox, 0, ""],
          ["fx.chromatic", "Chromatic Aberration", 0, 1, 0.05, fx.fx.chromatic, 0, ""],
          ["fx.rgb_split", "RGB Split", 0, 1, 0.05, fx.fx.rgb_split, 0, ""],
          ["fx.motion_blur", "Motion Blur", 0, 1, 0.05, fx.fx.motion_blur, 0, ""],
          ["fx.scanlines", "Scanlines", 0, 1, 0.05, fx.fx.scanlines, 0, ""],
          ["fx.glitch", "Digital Glitch", 0, 1, 0.05, fx.fx.glitch, 0, ""],
        ].filter(x => matchQ(x[1])).map(x => slider(...x)).join("")}
      </div>` : ""}

      ${showSec("stack") ? `<div class="card" style="padding:10px;margin-bottom:8px">
        <div class="row" style="justify-content:space-between;margin-bottom:6px"><b>Custom Effect Stack Order</b>
          <select id="proAddStackSel" style="height:28px;font-size:12px">
            <option value="">+ Add Layer…</option>
            <option value="color">Lighting &amp; Color</option>
            <option value="sharpen">Sharpening</option>
            <option value="fx">Vignette / Glow / FX</option>
            <option value="motion">Zoom &amp; Motion</option>
            <option value="fades">Video Fades</option>
          </select>
        </div>
        ${(fx.stack || []).length ? fx.stack.map((st, idx) => `<div class="row" style="justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--line);font-size:12px">
          <label class="row" style="gap:6px"><input type="checkbox" data-stkchk="${idx}" ${st.enabled ? "checked" : ""}><b>${idx + 1}. ${esc(st.label || st.type)}</b></label>
          <div class="row" style="gap:3px">
            <button type="button" class="btn sm ghost" data-stkup="${idx}" ${idx === 0 ? "disabled" : ""}>↑</button>
            <button type="button" class="btn sm ghost" data-stkdn="${idx}" ${idx === fx.stack.length - 1 ? "disabled" : ""}>↓</button>
            <button type="button" class="btn sm ghost" data-stkdel="${idx}">×</button>
          </div>
        </div>`).join("") : `<p class="sub" style="margin:0;font-size:11.5px">Canonical pipeline order active. Add layers above to customize rendering order.</p>`}
      </div>` : ""}

      <div class="row" style="gap:8px;margin-top:10px;justify-content:flex-end">
        <button type="button" class="btn sm" data-proact="savefx">${"Save Effects"}</button>
        <button type="button" class="btn sm primary" data-proact="applyfx">${"Apply &amp; Re-Render Clip"}</button>
      </div>
    `;
  }

  function renderAudioProPane() {
    const box = $("#proAudioExtra");
    if (!box || !P.cat || !P.fx) return;
    const au = P.fx.audio;
    box.innerHTML = `
      <div class="card" style="padding:10px;margin-bottom:8px">
        <b>Podcast Audio Presets</b>
        <div class="row" style="gap:5px;flex-wrap:wrap;margin:6px 0">
          ${(P.cat.audio_presets || []).map(p => `<button type="button" class="chip sm ${au.preset === p.id ? "on" : ""}" data-proaud="${esc(p.id)}">${esc(p.label)}</button>`).join("")}
        </div>
        ${slider("audio.gain_db", "Gain (dB)", -12, 12, 0.5, au.gain_db, 0, " dB")}
        ${slider("audio.highpass", "High-Pass / Low Cut", 0, 220, 5, au.highpass, 0, " Hz")}
        ${slider("audio.eq_warmth", "EQ Warmth (180Hz)", -6, 9, 0.5, au.eq_warmth, 0, " dB")}
        ${slider("audio.eq_presence", "EQ Presence (3.2kHz)", -6, 9, 0.5, au.eq_presence, 0, " dB")}
        ${slider("audio.compressor", "Compressor", 0, 1, 0.05, au.compressor, 0, "")}
        ${slider("audio.denoise", "Noise Reduction", 0, 1, 0.05, au.denoise, 0, "")}
        ${slider("audio.deesser", "De-esser", 0, 1, 0.05, au.deesser, 0, "")}
        <div class="row" style="gap:12px;margin-top:6px;font-size:12px">
          <label><input type="checkbox" data-fxchk="audio.loudnorm" ${au.loudnorm ? "checked" : ""}> Loudness Norm (-14 LUFS)</label>
          <label><input type="checkbox" data-fxchk="audio.limiter" ${au.limiter ? "checked" : ""}> Anti-Clip Limiter</label>
        </div>
      </div>
    `;
  }

  function renderQualityPane() {
    const box = $("#proQualityPane");
    if (!box || !P.cat || !P.eq) return;
    const eq = P.eq, tiers = P.cat.quality_tiers || {};
    box.innerHTML = `
      <div class="card" style="padding:10px;margin-bottom:8px">
        <b>Export Quality Tier</b>
        <div style="display:grid;gap:6px;margin-top:6px">
          ${Object.entries(tiers).map(([k, t]) => `<label class="row" style="align-items:flex-start;gap:8px;padding:6px 8px;border:1px solid ${eq.tier === k ? "var(--brand)" : "var(--line)"};border-radius:8px;cursor:pointer">
            <input type="radio" name="pro_tier" value="${esc(k)}" ${eq.tier === k ? "checked" : ""} data-eqfield="tier">
            <span><b>${esc(t.label)}</b>${t.lossless ? ` <span class="pill ok" style="font-size:10px">MATHEMATICALLY LOSSLESS</span>` : ""}<br><small class="sub">${esc(t.desc)}</small></span>
          </label>`).join("")}
        </div>
      </div>
      <div class="card" style="padding:10px;margin-bottom:8px">
        <b>Resolution, Aspect Ratio &amp; Codec</b>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px">
          <label class="f" style="font-size:12px">Resolution
            <select data-eqfield="resolution">
              <option value="original" ${eq.resolution === "original" ? "selected" : ""}>Preserve Original</option>
              <option value="1080p" ${eq.resolution === "1080p" ? "selected" : ""}>1080p Full HD</option>
              <option value="1440p" ${eq.resolution === "1440p" ? "selected" : ""}>1440p QHD</option>
              <option value="4k" ${eq.resolution === "4k" ? "selected" : ""}>4K UHD (2160p)</option>
              <option value="custom" ${eq.resolution === "custom" ? "selected" : ""}>Custom</option>
            </select>
          </label>
          <label class="f" style="font-size:12px">Aspect Ratio
            <select data-eqfield="aspect">
              ${(P.cat.aspects || ["9:16", "16:9", "1:1", "4:5", "4:3", "original"]).map(a => `<option value="${esc(a)}" ${eq.aspect === a ? "selected" : ""}>${esc(a)}</option>`).join("")}
            </select>
          </label>
          <label class="f" style="font-size:12px">Codec
            <select data-eqfield="codec">
              <option value="auto" ${eq.codec === "auto" ? "selected" : ""}>Auto (Best Hardware/CRF)</option>
              <option value="h264" ${eq.codec === "h264" ? "selected" : ""}>H.264 (MP4 Universal)</option>
              <option value="h265" ${eq.codec === "h265" ? "selected" : ""}>H.265 / HEVC (MP4 High Detail)</option>
              <option value="ffv1" ${eq.codec === "ffv1" ? "selected" : ""}>FFV1 (Lossless MKV + FLAC)</option>
            </select>
          </label>
          <label class="f" style="font-size:12px">Frame Rate
            <select data-eqfield="fps">
              <option value="original" ${eq.fps === "original" ? "selected" : ""}>Preserve Original FPS</option>
              <option value="24" ${eq.fps === "24" ? "selected" : ""}>24 fps</option>
              <option value="30" ${eq.fps === "30" ? "selected" : ""}>30 fps</option>
              <option value="60" ${eq.fps === "60" ? "selected" : ""}>60 fps</option>
            </select>
          </label>
        </div>
        <label class="row" style="gap:6px;margin-top:8px;font-size:12px"><input type="checkbox" data-eqchk="preserve_color" ${eq.preserve_color !== false ? "checked" : ""}> Preserve source color primaries, transfer &amp; bit-depth metadata</label>
      </div>
      <div id="proQualEst" class="card" style="padding:10px;margin-bottom:8px;font-size:12px">Calculating export estimate…</div>
      <div class="row" style="gap:8px;justify-content:flex-end">
        <button type="button" class="btn sm" data-proact="savefx">Save Quality Settings</button>
        <button type="button" class="btn sm primary" data-proact="applyfx">Export with These Settings</button>
      </div>
    `;
    refreshQualityEstimate();
  }

  async function refreshQualityEstimate() {
    const D = window.D, el = $("#proQualEst");
    if (!D?.jid || !D?.cid || !el || !P.eq) return;
    try {
      const qs = new URLSearchParams({
        tier: P.eq.tier, resolution: P.eq.resolution, aspect: P.eq.aspect, codec: P.eq.codec, fps: P.eq.fps
      }).toString();
      const r = await window.api(`/api/jobs/${encodeURIComponent(D.jid)}/clips/${encodeURIComponent(D.cid)}/quality-estimate?${qs}`);
      el.innerHTML = `<b>Pre-Export Specification</b><br>
        Output: <b>${r.width}×${r.height}</b> (${esc(r.aspect)}) · <b>${r.fps} fps</b> · Container: <b>.${esc(r.container)}</b><br>
        Mode: <b>${esc(r.tier_label)}</b> (${r.is_lossless ? "Mathematically Lossless" : "High-Quality Compressed"}) · Color: <b>${esc(r.color_status)}</b><br>
        ${r.upscaled_from_lower_res ? `<span style="color:var(--warn)">Note: Scaling up from ${esc(r.source_resolution)} using Lanczos (does not create new native detail).</span><br>` : ""}
        Estimated size: <b>~${r.estimated_mb} MB</b> · Est. render time: <b>~${r.estimated_sec}s</b> <small class="sub">(estimate)</small>`;
    } catch { el.textContent = "Estimate unavailable."; }
  }

  function openTranscriptEditorModal() {
    const D = window.D;
    if (!D?.jid || !D?.cid) return;
    const words = (D.currentWords || []).map(w => ({ ...w }));
    let dlg = $("#proTrDlg");
    if (!dlg) {
      dlg = document.createElement("dialog");
      dlg.id = "proTrDlg";
      dlg.className = "tpd";
      document.body.appendChild(dlg);
    }
    const drawRows = (filterTxt = "") => {
      const box = $("#proTrRows", dlg);
      if (!box) return;
      const q = filterTxt.toLowerCase();
      box.innerHTML = words.map((w, i) => {
        if (q && !String(w.w).toLowerCase().includes(q)) return "";
        const unc = w.uncertain || (w.conf != null && w.conf < 0.55);
        return `<div class="row" style="gap:6px;padding:4px 0;border-bottom:1px solid var(--line);align-items:center">
          <span class="sub" style="width:26px;font-size:11px">${i + 1}</span>
          <input data-trw="${i}" value="${esc(w.w)}" style="flex:1;height:30px;${unc ? "border-color:var(--warn)" : ""}">
          <input data-trs="${i}" type="number" step="0.01" value="${w.s}" style="width:74px;height:30px" title="Start (s)">
          <input data-tre="${i}" type="number" step="0.01" value="${w.e}" style="width:74px;height:30px" title="End (s)">
          <button type="button" class="btn sm ghost" data-trplay="${w.s}" title="Play audio">▶</button>
          <button type="button" class="btn sm ghost" data-tradd="${i}" title="Insert word after">+</button>
          <button type="button" class="btn sm ghost" data-trdel="${i}" title="Remove word">×</button>
        </div>`;
      }).join("");
    };
    dlg.innerHTML = `<div class="tpd-in" style="padding:16px">
      <div class="tpd-head" style="padding:0 0 12px"><h2>Word-Perfect Transcript &amp; Timing Editor</h2><span class="grow"></span>
        <button type="button" class="btn icon ghost sm" id="proTrClose">×</button></div>
      <div class="row" style="gap:6px;margin:10px 0;flex-wrap:wrap">
        <input id="proTrFind" placeholder="Find word…" style="height:32px;width:140px">
        <input id="proTrRepl" placeholder="Replace with…" style="height:32px;width:140px">
        <button type="button" class="btn sm" id="proTrReplAll">Replace All</button>
      </div>
      <div id="proTrRows" style="max-height:52vh;overflow:auto;padding-right:4px"></div>
      <div class="tpd-foot" style="padding:12px 0 0">
        <button type="button" class="btn ghost" id="proTrCancel">Cancel</button>
        <button type="button" class="btn" id="proTrSave">Save Transcript</button>
        <button type="button" class="btn primary" id="proTrApply">Save &amp; Re-Render Clip</button>
      </div>
    </div>`;
    drawRows();
    dlg.showModal();
    $("#proTrClose", dlg).onclick = () => dlg.close();
    $("#proTrCancel", dlg).onclick = () => dlg.close();
    $("#proTrFind", dlg).oninput = e => drawRows(e.target.value);
    $("#proTrReplAll", dlg).onclick = () => {
      const f = $("#proTrFind", dlg).value, r = $("#proTrRepl", dlg).value;
      if (!f) return;
      words.forEach(w => { if (w.w.toLowerCase() === f.toLowerCase()) w.w = r; });
      drawRows("");
    };
    dlg.onclick = e => {
      const b = e.target.closest("button"); if (!b) return;
      if (b.dataset.trplay != null) {
        const v = $("#stage video");
        if (v) { v.currentTime = Math.max(0, Number(b.dataset.trplay || 0)); v.play().catch(() => {}); }
      } else if (b.dataset.tradd != null) {
        const idx = Number(b.dataset.tradd), cur = words[idx];
        words.splice(idx + 1, 0, { w: "word", s: cur.e, e: Number((cur.e + 0.25).toFixed(2)) });
        drawRows($("#proTrFind", dlg).value);
      } else if (b.dataset.trdel != null) {
        words.splice(Number(b.dataset.trdel), 1);
        drawRows($("#proTrFind", dlg).value);
      }
    };
    dlg.oninput = e => {
      const t = e.target;
      if (t.dataset.trw != null) words[Number(t.dataset.trw)].w = t.value;
      if (t.dataset.trs != null) words[Number(t.dataset.trs)].s = Number(t.value);
      if (t.dataset.tre != null) words[Number(t.dataset.tre)].e = Number(t.value);
    };
    const saveTr = async apply => {
      await window.send(`/api/jobs/${encodeURIComponent(D.jid)}/clips/${encodeURIComponent(D.cid)}/transcript`, { words, apply }, "PUT");
      D.currentWords = words;
      if (typeof window.renderTranscriptWords === "function") window.renderTranscriptWords();
      window.toast(apply ? "Transcript saved — re-rendering clip…" : "Transcript saved!", "ok");
      dlg.close();
      if (typeof window.tick === "function") window.tick();
    };
    $("#proTrSave", dlg).onclick = () => saveTr(false);
    $("#proTrApply", dlg).onclick = () => saveTr(true);
  }

  function setByPath(obj, path, val) {
    const ks = path.split("."), last = ks.pop();
    const tgt = ks.reduce((o, k) => (o[k] ||= {}), obj);
    tgt[last] = val;
  }

  window.proStudioMount = async function (c) {
    if (!$("#proEffectsPane") && !$("#proAudioExtra") && !$("#proQualityPane")) return;
    await loadCatalog();
    ensureClipState(c);
    renderEffectsPane();
    renderAudioProPane();
    renderQualityPane();
  };

  window.proOpenTranscriptEditor = openTranscriptEditorModal;

  document.addEventListener("input", e => {
    const t = e.target;
    if (t.id === "proFxSearch") { P.search = t.value; renderEffectsPane(); return; }
    if (t.dataset.fxpath && P.fx) {
      const val = Number(t.value);
      setByPath(P.fx, t.dataset.fxpath, val);
      const b = t.nextElementSibling;
      if (b) b.textContent = (Number(t.step) >= 1 ? Math.round(val) : val.toFixed(Number(t.step) <= 0.05 ? 2 : 1)) + (t.dataset.fxsuf || "");
      schedulePreview(false);
    }
  });

  document.addEventListener("change", async e => {
    const t = e.target;
    if (t.id === "proLutInput" && t.files?.[0]) {
      const fd = new FormData();
      fd.append("file", t.files[0]);
      try {
        const res = await fetch("/api/effects/lut/upload", { method: "POST", body: fd });
        const d = await res.json();
        if (!res.ok) throw new Error(d.detail || "LUT upload failed");
        P.fx.filter.lut_path = d.path;
        window.toast("3D .cube LUT loaded!", "ok");
        renderEffectsPane(); schedulePreview(false);
      } catch (err) { window.toast(err.message, "bad"); }
      return;
    }
    if (t.id === "proAddStackSel" && t.value && P.fx) {
      const lbl = t.options[t.selectedIndex].text;
      P.fx.stack.push({ id: "st_" + Date.now().toString(36), type: t.value, label: lbl, enabled: true, params: {} });
      renderEffectsPane(); schedulePreview(false);
      return;
    }
    if (t.dataset.fxchk && P.fx) { setByPath(P.fx, t.dataset.fxchk, t.checked); schedulePreview(false); return; }
    if (t.dataset.fxsel && P.fx) { setByPath(P.fx, t.dataset.fxsel, t.value); schedulePreview(false); return; }
    if (t.dataset.stkchk != null && P.fx) { P.fx.stack[Number(t.dataset.stkchk)].enabled = t.checked; schedulePreview(false); return; }
    if (t.dataset.eqfield && P.eq) {
      P.eq[t.dataset.eqfield] = t.value;
      if (t.dataset.eqfield === "tier" && t.value === "lossless" && P.eq.codec === "auto") P.eq.codec = "ffv1";
      renderQualityPane();
      return;
    }
    if (t.dataset.eqchk && P.eq) { P.eq[t.dataset.eqchk] = t.checked; refreshQualityEstimate(); }
  });

  document.addEventListener("click", async e => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.procat) { P.fxCat = b.dataset.procat; renderEffectsPane(); return; }
    if (b.dataset.fxrst && P.fx) { setByPath(P.fx, b.dataset.fxrst, Number(b.dataset.fxdef)); renderEffectsPane(); schedulePreview(false); return; }
    if (b.dataset.prosharp && P.cat && P.fx) {
      const p = P.cat.sharpen_presets.find(x => x.id === b.dataset.prosharp);
      if (p) { Object.assign(P.fx.sharpen, p, { preset: p.id }); renderEffectsPane(); schedulePreview(false); }
      return;
    }
    if (b.dataset.proflt && P.fx) { P.fx.filter.id = b.dataset.proflt; renderEffectsPane(); schedulePreview(false); return; }
    if (b.dataset.profade && P.cat && P.fx) {
      const p = P.cat.fade_presets.find(x => x.id === b.dataset.profade);
      if (p) { Object.assign(P.fx.fades, p, { preset: p.id }); renderEffectsPane(); schedulePreview(false); }
      return;
    }
    if (b.dataset.proaud && P.cat && P.fx) {
      const p = P.cat.audio_presets.find(x => x.id === b.dataset.proaud);
      if (p) { Object.assign(P.fx.audio, p, { preset: p.id }); renderAudioProPane(); }
      return;
    }
    if (b.dataset.prolook && P.cat && P.fx) {
      const lk = P.cat.podcast_looks.find(x => x.id === b.dataset.prolook);
      if (lk) {
        ensureClipState(null);
        for (const k of ["adjust", "sharpen", "filter", "fades", "motion", "fx", "audio"]) {
          if (lk[k]) Object.assign(P.fx[k], lk[k]);
        }
        renderEffectsPane(); renderAudioProPane(); schedulePreview(false);
      }
      return;
    }
    if (b.dataset.procustom && P.cat && P.fx) {
      const cp = P.cat.custom_presets.find(x => x.id === b.dataset.procustom);
      if (cp?.effects) { ensureClipState({ effects: cp.effects }); renderEffectsPane(); renderAudioProPane(); schedulePreview(false); }
      return;
    }
    if (b.dataset.prodelpre) {
      await fetch(`/api/effects/presets/${encodeURIComponent(b.dataset.prodelpre)}`, { method: "DELETE" });
      P.cat.custom_presets = P.cat.custom_presets.filter(x => x.id !== b.dataset.prodelpre);
      renderEffectsPane();
      return;
    }
    if (b.dataset.stkup != null && P.fx) {
      const i = Number(b.dataset.stkup); if (i > 0) { [P.fx.stack[i - 1], P.fx.stack[i]] = [P.fx.stack[i], P.fx.stack[i - 1]]; renderEffectsPane(); schedulePreview(false); }
      return;
    }
    if (b.dataset.stkdn != null && P.fx) {
      const i = Number(b.dataset.stkdn); if (i < P.fx.stack.length - 1) { [P.fx.stack[i + 1], P.fx.stack[i]] = [P.fx.stack[i], P.fx.stack[i + 1]]; renderEffectsPane(); schedulePreview(false); }
      return;
    }
    if (b.dataset.stkdel != null && P.fx) { P.fx.stack.splice(Number(b.dataset.stkdel), 1); renderEffectsPane(); schedulePreview(false); return; }
    if (b.dataset.prodelkf != null && P.fx) { P.fx.motion.keyframes.splice(Number(b.dataset.prodelkf), 1); renderEffectsPane(); return; }
    const act = b.dataset.proact;
    if (!act) return;
    if (act === "togglebefore") { schedulePreview(!P.before); renderEffectsPane(); return; }
    if (act === "hidepv") { hidePreviewOverlay(); return; }
    if (act === "clearlut") { P.fx.filter.lut_path = ""; renderEffectsPane(); schedulePreview(false); return; }
    if (act === "resetall") { ensureClipState(null); renderEffectsPane(); renderAudioProPane(); schedulePreview(false); return; }
    if (act === "addkf") {
      const t = Number(((P.fx.motion.keyframes.at(-1)?.t ?? -0.5) + 1.0).toFixed(2));
      P.fx.motion.keyframes.push({ t, scale: 1.15, x: 0.5, y: 0.5 });
      renderEffectsPane(); return;
    }
    if (act === "savepreset") {
      const name = prompt("Name your custom preset:", "My Studio Look");
      if (!name) return;
      const r = await window.send("/api/effects/presets", { name, effects: P.fx });
      if (r?.preset) { P.cat.custom_presets.unshift(r.preset); renderEffectsPane(); window.toast("Preset saved!", "ok"); }
      return;
    }
    if (act === "savefx" || act === "applyfx") {
      const D = window.D; if (!D?.jid || !D?.cid) return;
      hidePreviewOverlay();
      await window.send(`/api/jobs/${encodeURIComponent(D.jid)}/clips/${encodeURIComponent(D.cid)}/effects`, {
        effects: P.fx,
        export_quality: P.eq,
        apply: act === "applyfx",
      }, "PUT");
      window.toast(act === "applyfx" ? "Effects & Quality applied — re-rendering clip…" : "Effects & Quality settings saved!", "ok");
      if (typeof window.tick === "function") window.tick();
    }
  });
})();
