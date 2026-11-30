const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

const state = {
  server: localStorage.getItem("pk_mob_server") || "",
  token: localStorage.getItem("pk_mob_token") || "",
  tab: localStorage.getItem("pk_mob_token") ? "videos" : "pair",
  jobs: [],
  activeJob: null,
  activeClip: null,
  edTab: "studio",
  compliance: null,
};

function toast(msg) {
  const t = $("#mToast");
  t.textContent = msg; t.hidden = false;
  setTimeout(() => t.hidden = true, 3200);
}

async function api(path, opt = {}) {
  if (!state.server || !state.token) throw new Error("Pair this phone with your PeakCut desktop first.");
  const headers = {...(opt.headers || {}), Authorization: "Bearer " + state.token};
  const r = await fetch(state.server.replace(/\/+$/, "") + path, {...opt, headers});
  if (r.status === 401) {
    state.token = ""; localStorage.removeItem("pk_mob_token");
    toast("Session expired or revoked. Pair again."); state.tab = "pair"; draw();
    throw new Error("Unauthorized");
  }
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return r.json();
}

const send = (path, body, method = "POST") => api(path, {
  method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(body ?? {}),
});

async function redeemCode(server, codeOrLink) {
  let srv = server.trim().replace(/\/+$/, "");
  let code = codeOrLink.trim();
  if (code.startsWith("peakcut://pair")) {
    const q = new URLSearchParams(code.split("?")[1] || "");
    if (q.get("server")) srv = q.get("server").replace(/\/+$/, "");
    code = q.get("token") || q.get("code") || "";
  }
  if (!srv.startsWith("http")) throw new Error("Enter full server URL (http://... or https://...)");
  const r = await fetch(srv + "/api/mobile/pair/redeem", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({code, device_name: "PeakCut Android Companion", platform: "android"}),
  });
  if (!r.ok) {
    let d = r.statusText;
    try { d = (await r.json()).detail || d; } catch {}
    throw new Error(d);
  }
  const res = await r.json();
  state.server = srv;
  state.token = res.bearer_token;
  localStorage.setItem("pk_mob_server", srv);
  localStorage.setItem("pk_mob_token", res.bearer_token);
  toast("Device paired cleanly!");
  state.tab = "videos";
  await refresh();
}

async function refresh() {
  if (!state.token) { draw(); return; }
  try {
    state.jobs = await api("/api/jobs");
    $("#connBadge").textContent = "Connected";
  } catch (e) {
    $("#connBadge").textContent = "Offline";
  }
  draw();
}

function mediaUrl(jid, file) {
  return `${state.server.replace(/\/+$/, "")}/media/${encodeURIComponent(jid)}/${encodeURIComponent(file)}`;
}

function draw() {
  $$("#mNav button").forEach(b => b.classList.toggle("on", b.dataset.tab === state.tab));
  $("#connBadge").textContent = state.token ? "Connected" : "Not paired";
  const main = $("#mMain");
  if (state.tab === "pair") {
    main.innerHTML = `<section class="m-card">
      <h2 style="margin-top:0">Pair PeakCut Mobile</h2>
      <p style="color:var(--dim);font-size:13px">On Desktop PeakCut, open <b>Settings -> Mobile & Pairing -> Generate Pairing Code</b> and enter the server URL and 6-digit code below. Server AI & Stock API keys never leave your desktop.</p>
      <label class="m-field">PeakCut Server URL<input id="pSrv" value="${esc(state.server || "http://192.168.1.10:8765")}" placeholder="http://192.168.1.10:8765"></label>
      <label class="m-field">6-Digit Code or peakcut://pair Link<input id="pCode" placeholder="123456 or peakcut://pair?..."></label>
      <div class="m-row">
        <button class="m-btn primary" id="pairBtn" style="flex:1">Connect Device</button>
        ${state.token ? `<button class="m-btn" id="unpairBtn">Disconnect</button>` : ""}
      </div>
    </section>`;
    $("#pairBtn").onclick = async () => {
      try { await redeemCode($("#pSrv").value, $("#pCode").value); }
      catch (e) { toast(e.message); }
    };
    $("#unpairBtn")?.addEventListener("click", () => {
      state.token = ""; localStorage.removeItem("pk_mob_token"); state.jobs = []; draw(); toast("Disconnected");
    });
    return;
  }
  if (state.tab === "add") {
    main.innerHTML = `<section class="m-card">
      <h2 style="margin-top:0">Clip New Video</h2>
      <label class="m-field">Video URL (YouTube / Twitch / Kick)<input id="addUrl" placeholder="https://..."></label>
      <button class="m-btn primary" id="addLinkBtn" style="width:100%">Make Clips</button>
      <hr style="border:0;border-top:1px solid var(--line);margin:14px 0">
      <label class="m-field">Or Upload Phone Video<input type="file" id="mobUpFile" accept="video/*"></label>
      <button class="m-btn" id="mobUpBtn" style="width:100%">Upload & Clip</button>
    </section>`;
    $("#addLinkBtn").onclick = async () => {
      try {
        await send("/api/jobs", {url: $("#addUrl").value.trim(), options: {ai_sfx: false, captions: true}});
        toast("Video queued!"); state.tab = "videos"; refresh();
      } catch (e) { toast(e.message); }
    };
    $("#mobUpBtn").onclick = async () => {
      const f = $("#mobUpFile").files?.[0]; if (!f) return toast("Pick a video file first");
      const fd = new FormData(); fd.append("file", f); fd.append("options", JSON.stringify({ai_sfx: false, captions: true}));
      try {
        await api("/api/upload", {method: "POST", body: fd});
        toast("Uploaded!"); state.tab = "videos"; refresh();
      } catch (e) { toast(e.message); }
    };
    return;
  }
  if (!state.token) { state.tab = "pair"; return draw(); }
  main.innerHTML = `<div class="m-row" style="justify-content:space-between;margin-bottom:10px"><b>Your Videos (${state.jobs.length})</b><button class="m-btn sm" id="refBtn">Refresh</button></div>`
    + (state.jobs.length ? state.jobs.map(j => `<section class="m-card">
        <div class="m-row" style="justify-content:space-between"><b>${esc(j.title || j.source?.name || "Video")}</b><small style="color:var(--dim)">${esc(j.status)} · ${Math.round((j.progress || 0)*100)}%</small></div>
        <small style="color:var(--dim)">${esc(j.stage || "")}</small>
        ${(j.clips || []).filter(c => c.status !== "dropped").map(c => `<div class="m-clip" data-jid="${esc(j.id)}" data-cid="${esc(c.id)}">
          ${c.cover ? `<img src="${mediaUrl(j.id, c.cover)}" alt="">` : ""}
          <div><b>${esc(c.title || c.hook || c.id)}</b><div style="font-size:12px;color:var(--dim);margin-top:4px">${Math.round((c.end-c.start)||0)}s · ${esc(c.status)} · ${c.captions !== false ? "With Subtitles" : "No Subtitles"}</div></div>
        </div>`).join("")}
      </section>`).join("") : `<div class="m-card">No videos yet. Tap <b>New Video</b> to clip one.</div>`);
  $("#refBtn")?.addEventListener("click", refresh);
  $$(".m-clip").forEach(el => el.addEventListener("click", () => openClip(el.dataset.jid, el.dataset.cid)));
}

async function openClip(jid, cid) {
  state.activeJob = jid; state.activeClip = cid;
  const dlg = $("#mClipDlg");
  if (!dlg.open) dlg.showModal();
  drawClipModal();
}

async function drawClipModal() {
  const j = state.jobs.find(x => x.id === state.activeJob);
  const c = j?.clips?.find(x => x.id === state.activeClip);
  const dlg = $("#mClipDlg");
  if (!j || !c) { dlg.close(); return; }
  const tBtn = (k, lbl) => `<button class="${state.edTab === k ? "on" : ""}" data-ed="${k}">${lbl}</button>`;
  dlg.innerHTML = `
    <div class="m-row" style="justify-content:space-between;margin-bottom:8px">
      <b>${esc(c.title || c.id)}</b>
      <button class="m-btn sm" id="mCloseDlg">Close</button>
    </div>
    ${c.file ? `<video src="${mediaUrl(j.id, c.file)}?v=${c.version || 0}" controls playsinline></video>` : `<p>Clip status: ${esc(c.status)}</p>`}
    <div class="m-tabs">
      ${tBtn("studio", "Subtitles & Editor")}
      ${tBtn("social", "Social Captions")}
      ${tBtn("compliance", "Compliance")}
      ${tBtn("audio", "Audio & SFX")}
    </div>
    <div id="mDlgBody" class="m-card">Loading…</div>`;
  $("#mCloseDlg").onclick = () => dlg.close();
  $$(".m-tabs button").forEach(b => b.onclick = () => { state.edTab = b.dataset.ed; drawClipModal(); });

  const body = $("#mDlgBody");
  if (state.edTab === "studio") {
    body.innerHTML = `
      <div class="m-row" style="margin-bottom:10px">
        <button class="m-btn sm ${c.captions !== false ? "primary" : ""}" id="mCapOn">With Subtitles</button>
        <button class="m-btn sm ${c.captions === false ? "primary" : ""}" id="mCapOff">Without Subtitles</button>
        <button class="m-btn sm" id="mSplit">Split Half</button>
      </div>
      <label class="m-field">Social Caption<textarea id="mSocTxt" rows="3">${esc(c.social_caption || "")}</textarea></label>
      <button class="m-btn primary" id="mSaveSoc" style="width:100%">Save Post Text</button>`;
    $("#mCapOn").onclick = async () => { await send(`/api/jobs/${j.id}/clips/${c.id}/render`, {captions: true}); toast("Rendering WITH subtitles"); refresh(); };
    $("#mCapOff").onclick = async () => { await send(`/api/jobs/${j.id}/clips/${c.id}/render`, {captions: false}); toast("Rendering WITHOUT subtitles"); refresh(); };
    $("#mSplit").onclick = async () => { await send(`/api/jobs/${j.id}/clips/${c.id}/split`, {split_at: (c.end - c.start) / 2}); toast("Clip split cleanly!"); refresh(); dlg.close(); };
    $("#mSaveSoc").onclick = async () => { await send(`/api/jobs/${j.id}/clips/${c.id}`, {social_caption: $("#mSocTxt").value}, "PATCH"); toast("Saved"); refresh(); };
  } else if (state.edTab === "social") {
    body.innerHTML = `<button class="m-btn sm primary" id="mSocGen" style="margin-bottom:8px">Generate 7 Options</button>
      ${(c.social_captions?.captions || []).map(x => `<div style="padding:8px;border:1px solid var(--line);border-radius:10px;margin-bottom:6px">
        <b>${esc(x.style)}</b><p style="font-size:12.5px;margin:4px 0">${esc(x.main_caption)}</p>
      </div>`).join("") || `<p style="color:var(--dim);font-size:13px">Tap Generate to create 7 caption options.</p>`}`;
    $("#mSocGen").onclick = async () => { const res = await send(`/api/jobs/${j.id}/clips/${c.id}/social-captions`, {count: 7}); c.social_captions = res.data; toast("Generated 7 options!"); drawClipModal(); };
  } else if (state.edTab === "compliance") {
    const cmp = await api(`/api/jobs/${j.id}/clips/${c.id}/compliance`);
    body.innerHTML = `<button class="m-btn sm primary" id="mCompChk" style="margin-bottom:8px">Run Compliance Check</button>
      ${(cmp.results || []).map(r => `<div style="padding:8px;border:1px solid var(--line);border-radius:10px;margin-bottom:6px">
        <b>${esc(r.status.toUpperCase())}: ${esc(r.title)}</b><div style="font-size:12px;color:var(--dim)">${esc(r.evidence)}</div>
      </div>`).join("") || `<p style="color:var(--dim);font-size:13px">No campaign rules attached yet.</p>`}`;
    $("#mCompChk").onclick = async () => { await send(`/api/jobs/${j.id}/clips/${c.id}/compliance/check`, {}); toast("Compliance updated!"); drawClipModal(); };
  } else if (state.edTab === "audio") {
    body.innerHTML = `<button class="m-btn sm primary" id="mAudApply">Apply Audio Settings</button>`;
    $("#mAudApply").onclick = async () => { await send(`/api/jobs/${j.id}/clips/${c.id}/audio`, {apply: true}, "PUT"); toast("Updating audio..."); refresh(); };
  }
}

$("#themeBtn").onclick = () => {
  const nxt = document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", nxt);
};
$$("#mNav button").forEach(b => b.onclick = () => { state.tab = b.dataset.tab; draw(); });
refresh();
