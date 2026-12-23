// Notetaker front end: plain JavaScript, no build step.

// Small line icons (24x24), used inside buttons.
const ICONS = {
  plus: "M12 5v14M5 12h14", pencil: "M4 20h4L19 9l-4-4L4 16z", refresh: "M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7",
  download: "M12 4v11M7 10l5 5 5-5M5 20h14", trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13",
  printer: "M7 9V4h10v5M7 17H5a1 1 0 0 1-1-1v-6a1 1 0 0 1 1-1h14a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1h-2M7 14h10v6H7z",
  check: "M5 12l5 5L19 7", next: "M12 5v14M6 13l6 6 6-6", x: "M6 6l12 12M18 6L6 18",
  mic: "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM5 11a7 7 0 0 0 14 0M12 18v3",
  play: "M8 5v14l11-7z", pause: "M7 5h4v14H7zM13 5h4v14h-4z", stop: "M6 6h12v12H6z", dot: "M12 6a6 6 0 1 0 0 12 6 6 0 0 0 0-12z",
};
const FILLED = new Set(["play", "pause", "stop", "dot"]);
function ico(name) {
  return `<svg class="i${FILLED.has(name) ? " fill" : ""}" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[name]}"/></svg>`;
}

const $view = document.getElementById("view");
let pollTimer = null;
let STATUS = {};

// ------------------------------------------------------------------ helpers

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fmtTime(sec) {
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  const mm = String(m).padStart(2, "0"), ss = String(s).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}
function color(name) {
  let h = 0;
  for (const c of String(name).replace("?", "")) h = (h * 31 + c.charCodeAt(0)) % 360;
  return `hsl(${h} 42% 70%)`;
}
async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  const ct = res.headers.get("content-type") || "";
  return ct.includes("json") ? res.json() : res.text();
}
const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
const put = (path, body) => api(path, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
function toast(msg, ms = 3500) {
  const t = document.getElementById("toast");
  t.textContent = msg; t.classList.remove("hidden");
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hidden"), ms);
}
function stopPolling() { if (pollTimer) clearInterval(pollTimer); pollTimer = null; }

async function loadStatus() {
  STATUS = await api("/api/status");
  const key = (ok, label, title, note = ok ? "" : "missing") =>
    `<div class="key ${ok === null ? "" : ok ? "ok" : "bad"}" title="${esc(title)}"><i></i>${label}<em>${note}</em></div>`;
  const b = STATUS.backup || {};
  document.getElementById("keys").innerHTML =
    key(STATUS.groq, "Speech to text", STATUS.groq ? "Configured" : "GROQ_API_KEY missing in .env") +
    key(STATUS.gemini, "Notes AI", STATUS.gemini ? "Configured" : "GEMINI_API_KEY missing in .env") +
    key(STATUS.hf, "Voice recognition", STATUS.hf ? "Configured" : "HF_TOKEN missing in .env") +
    (b.enabled
      ? key(b.reachable, "Drive copy", `Copies to ${b.path}`, b.reachable ? "" : "not found")
      : key(null, "Drive copy", "Set MOM_BACKUP_DIR in .env to copy meetings to Google Drive", "off"));
  const nav = document.querySelector('nav a[data-nav="new"]');
  if (nav) {
    const recording = !!(window.REC && window.REC.active);
    nav.querySelector(".nav-label").textContent = recording ? "Recording" : "New meeting";
    const dot = nav.querySelector(".rec-dot");
    if (recording && !dot) nav.insertAdjacentHTML("beforeend", `<span class="rec-dot"></span>`);
    if (!recording && dot) dot.remove();
  }
}

async function quitApp() {
  if (window.REC && window.REC.active) return toast("A meeting is being recorded. End the meeting first.", 5000);
  if (!confirm("Quit Notetaker? Start it again any time with the Notetaker icon.")) return;
  try {
    await post("/api/quit");
  } catch (e) {
    if (!confirm(e.message + "\n\nQuitting now stops that. You can resume later with 'Process again'. Quit anyway?")) return;
    await post("/api/quit?force=true").catch(() => {});
  }
  document.body.innerHTML = `<div class="stopped">
    <h1>Notetaker has stopped</h1><p class="muted">You can close this window. Start it again with the Notetaker icon on your Desktop or Start menu.</p></div>`;
  setTimeout(() => window.close(), 1500);
}

// ------------------------------------------------------------------ routing

async function route() {
  stopPolling();
  if (window.REC && window.REC.active && !location.hash.startsWith("#/record/")) {
    if (!confirm("A meeting is being recorded. Leave the recording page? (Recording continues in the background.)")) {
      location.hash = `#/record/${window.REC.mid}`; return;
    }
  }
  const [_, page, id] = (location.hash || "#/meetings").split("/");
  document.querySelectorAll("nav a").forEach(a => a.classList.toggle("active", a.dataset.nav === ({ meeting: "meetings", record: "new" }[page] || page || "meetings")));
  loadStatus().catch(() => {});
  try {
    if (page === "team") await viewTeam();
    else if (page === "new") await viewNew();
    else if (page === "record") await viewRecord(id);
    else if (page === "meeting") await viewMeeting(id);
    else await viewMeetings();
  } catch (e) {
    $view.innerHTML = `<div class="banner bad">${esc(e.message)}</div>`;
  }
}
window.addEventListener("hashchange", route);
window.addEventListener("load", route);

// ------------------------------------------------------------------ meetings list

async function viewMeetings() {
  const list = await api("/api/meetings");
  const statusPill = m => {
    if (m.status === "recording") return `<span class="pill warn">not finished</span>`;
    if (m.status === "processing") return `<span class="pill plain"><span class="spinner"></span> processing</span>`;
    if (m.status === "error") return `<span class="pill bad">error</span>`;
    return m.approved ? `<span class="pill ok">approved</span>` : `<span class="pill warn">needs review</span>`;
  };
  $view.innerHTML = `
    <div class="page-head"><div><h1>Meetings</h1>
      <div class="meta-line"><span>${list.length} meeting${list.length === 1 ? "" : "s"} on file</span></div></div>
      <div class="spacer"></div><a class="btn primary" href="#/new">${ico("plus")}New meeting</a></div>
    <p class="lede">Each meeting keeps its recording, transcript, quick summary and detailed notes. Open one to read or review it.</p>
    ${list.length ? `
      <input type="text" id="search" placeholder="Search by title or date">
      <table id="meetingTable"><tr><th>Title</th><th class="num">Date</th><th class="num">Length</th><th>Status</th><th></th></tr>
      ${list.map(m => `<tr class="clickable" data-search="${esc((m.title + " " + (m.created || "")).toLowerCase())}" onclick="location.hash='#/meeting/${m.id}'">
        <td><span class="m-title">${esc(m.title)}</span></td><td class="num">${esc((m.created || "").slice(0, 16))}</td>
        <td class="num">${m.duration ? fmtTime(m.duration) : "–"}</td><td>${statusPill(m)}</td>
        <td class="right" onclick="event.stopPropagation()"><span class="text-actions" style="justify-content:flex-end">
          <button class="ghost sm" onclick="renameMeeting('${m.id}')" title="Rename">${ico("pencil")}Rename</button>
          ${m.duration ? `<a class="btn ghost sm" href="/api/meetings/${m.id}/recording" title="Download the recording (mp3)">${ico("download")}Recording</a>` : ""}
        </span></td></tr>`).join("")}
      </table>` : `<div class="card quiet"><p class="muted">No meetings yet. First add your team's voices under <a href="#/team">Team voices</a>, then start a <a href="#/new">new meeting</a>.</p></div>`}`;
  const search = document.getElementById("search");
  if (search) search.addEventListener("input", () => {
    const q = search.value.trim().toLowerCase();
    document.querySelectorAll("#meetingTable tr[data-search]").forEach(tr => {
      tr.style.display = tr.dataset.search.includes(q) ? "" : "none";
    });
  });
}

async function renameMeeting(mid) {
  const meta = await api(`/api/meetings/${mid}`);
  const title = prompt("Meeting title:", meta.title);
  if (title === null || !title.trim() || title.trim() === meta.title) return;
  try { await put(`/api/meetings/${mid}`, { title: title.trim() }); } catch (e) { return toast(e.message); }
  toast("Title updated");
  route();
}

// ------------------------------------------------------------------ team voices

async function viewTeam() {
  const team = await api("/api/team");
  const done = team.filter(m => m.has_voice).length;
  $view.innerHTML = `
    <div class="page-head"><div><h1>Team voices</h1>
      <div class="meta-line"><span>${team.length} ${team.length === 1 ? "person" : "people"}</span><span>${done} whose voice the app knows</span></div></div></div>
    ${STATUS.hf ? "" : `<div class="banner warn">Voice recognition needs the Hugging Face token (HF_TOKEN) in .env. You can still record samples now; they will be used once the token is added.</div>`}
    <p class="lede">The app learns each voice once and recognises it in every later meeting, in the room or online. There are two ways:</p>
    <ul class="plain" style="max-width:72ch;margin-bottom:18px">
      <li><b>Name them after a meeting.</b> Nothing to do beforehand: they first appear as “Speaker 1”. In the meeting's Speakers tab, play their voice, pick or type their name and keep “remember” ticked.</li>
      <li><b>Or record a sample now</b>, 15–20 seconds in English and Urdu, the way they would speak in a meeting. Then they are named from the very first meeting.</li>
    </ul>
    <div class="script">“Hi, I'm Sara. I work on design. Aaj ki meeting mein hum launch ke baare mein baat karenge, aur mujhe lagta hai ke humein timeline thori si review karni chahiye.”</div>
    <p class="muted small" style="max-width:68ch;margin-bottom:30px">Every name you confirm with “remember” ticked teaches the app a little more, so recognition gets better over time.</p>
    <div class="card">
      ${team.length ? `<table><tr><th>Name</th><th>Voice</th><th></th></tr>
      ${team.map(m => `<tr>
        <td><span class="m-title">${esc(m.name)}</span></td>
        <td>${m.has_voice ? `<span class="pill ok">known</span> <span class="small muted">${[
            m.sample_seconds ? `sample ${m.sample_seconds}s` : "",
            m.learned_meetings ? `learned from ${m.learned_meetings} meeting${m.learned_meetings > 1 ? "s" : ""}` : ""].filter(Boolean).join(" · ")}</span>`
          : `<span class="pill" title="Name them in a meeting's Speakers tab, or record a sample">not known yet</span>`}</td>
        <td class="right"><span class="row" style="justify-content:flex-end;gap:16px">
          ${m.has_voice ? `<button class="ghost sm" onclick="clearSamples('${m.id}')" title="Forget this person's voice: samples and everything learned from meetings">Forget voice</button>` : ""}
          <button class="ghost sm danger" onclick="deleteMember('${m.id}', '${esc(m.name)}')">${ico("trash")}Remove</button>
          <button class="sm" id="rec-${m.id}" onclick="recordSample('${m.id}', '${esc(m.name)}')">${ico("mic")}${m.sample_seconds ? "Add another sample" : "Record a sample"}</button>
        </span></td></tr>`).join("")}</table>` : `<p class="muted">No one added yet.</p>`}
    </div>
    <div class="card">
      <h2>Words your team uses</h2>
      <p class="muted small" style="max-width:68ch">Project names, product names, clients, places, terms: one per line or separated by commas.
        The transcriber is told about them, so they are spelled right instead of misheard.</p>
      <textarea id="vocab" rows="4" placeholder="e.g. Notetaker, Figma, onboarding flow, Q3 launch">${esc((await api("/api/vocabulary")).join(", "))}</textarea>
      <button style="margin-top:12px" onclick="saveVocab()">${ico("check")}Save words</button>
    </div>
    <div class="card">
      <h2>Add people</h2>
      <p class="muted small">Type a name and press <b>+</b> (or Enter) for another field, then <b>Save names</b>. There is no limit.</p>
      <div id="nameRows"></div>
      <button class="primary" style="margin-top:14px" onclick="saveNames()">${ico("check")}Save names</button>
    </div>`;
  addNameRow(null, false);
}

// One name field with a "+" (add another field) and "×" (remove this field).
function addNameRow(after, focus = true) {
  const box = document.getElementById("nameRows");
  const row = document.createElement("div");
  row.className = "row name-row";
  row.innerHTML = `<input type="text" class="name-field" placeholder="Name, e.g. Sara">
    <button class="icon-btn" title="Add another name">+</button>
    <button class="icon-btn" title="Remove this field">×</button>`;
  const [input, plus, minus] = row.children;
  plus.onclick = () => addNameRow(row);
  minus.onclick = () => {
    if (box.children.length > 1) row.remove();
    else input.value = "";
  };
  input.addEventListener("keydown", e => {
    if (e.key === "Enter") { e.preventDefault(); input.value.trim() ? addNameRow(row) : saveNames(); }
  });
  if (after && after.nextSibling) box.insertBefore(row, after.nextSibling); else box.appendChild(row);
  if (focus) input.focus();
}

async function saveNames() {
  const names = [...document.querySelectorAll(".name-field")].map(i => i.value.trim()).filter(Boolean);
  const unique = [...new Map(names.map(n => [n.toLowerCase(), n])).values()];
  if (!unique.length) return toast("Type at least one name");
  const added = [], failed = [];
  for (const name of unique) {
    try { await post("/api/team", { name }); added.push(name); }
    catch (e) { failed.push(`${name} (${e.message})`); }
  }
  await viewTeam();
  toast((added.length ? `Added: ${added.join(", ")}. ` : "") + (failed.length ? `Not added: ${failed.join(", ")}` : ""), 6000);
}
async function saveVocab() {
  const items = await put("/api/vocabulary", { text: document.getElementById("vocab").value });
  toast(`Saved ${items.length} word${items.length === 1 ? "" : "s"}. They are used for the next meetings you process.`);
}
async function deleteMember(id, name) {
  if (!confirm(`Remove ${name} and their voice samples?`)) return;
  await api(`/api/team/${id}`, { method: "DELETE" }); viewTeam();
}
async function clearSamples(id) {
  if (!confirm("Forget this person's voice (recorded samples and what was learned from meetings)? They will show as “Speaker N” until named again.")) return;
  await api(`/api/team/${id}/samples`, { method: "DELETE" }); viewTeam();
}

let sampleRec = null;
async function recordSample(id, name) {
  const btn = document.getElementById(`rec-${id}`);
  if (sampleRec) {           // second click = stop
    sampleRec.stop(); return;
  }
  let stream;
  try { stream = await getMic(); } catch (e) { toast("Microphone not available: " + e.message); return; }
  const chunks = [];
  const rec = new MediaRecorder(stream, recorderOptions());
  sampleRec = rec;
  const t0 = Date.now();
  const tick = setInterval(() => { btn.textContent = `Stop recording · ${Math.round((Date.now() - t0) / 1000)}s`; }, 250);
  btn.classList.remove("primary"); btn.classList.add("record");
  rec.ondataavailable = e => chunks.push(e.data);
  rec.onstop = async () => {
    clearInterval(tick); sampleRec = null;
    stream.getTracks().forEach(t => t.stop());
    btn.textContent = "Saving…";
    const fd = new FormData();
    fd.append("file", new Blob(chunks, { type: rec.mimeType }), "sample.webm");
    try {
      const r = await api(`/api/team/${id}/samples`, { method: "POST", body: fd });
      toast(`Saved ${r.seconds}s of ${name}'s voice`);
    } catch (e) { toast(e.message, 6000); }
    viewTeam();
  };
  rec.start();
  setTimeout(() => { if (rec.state === "recording") rec.stop(); }, 60000);
}

// ------------------------------------------------------------------ microphone

function recorderOptions(bits = 64000) {
  const types = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"];
  const mimeType = types.find(t => MediaRecorder.isTypeSupported(t));
  return mimeType ? { mimeType, audioBitsPerSecond: bits } : {};
}
function getMic(online = false) {
  // Room meeting: no noise suppression (it can erase quiet, far-away voices);
  // automatic gain helps people sitting far from the laptop.
  // Online meeting: only the host speaks into this microphone, so clean it up and
  // cancel any of the call's sound that leaks from the speakers.
  return navigator.mediaDevices.getUserMedia({
    audio: online
      ? { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 }
      : { echoCancellation: false, noiseSuppression: false, autoGainControl: true, channelCount: 1 },
  });
}

// Online meeting: the sound of the meeting's tab (everyone else on the call).
async function getMeetingTab() {
  const s = await navigator.mediaDevices.getDisplayMedia({
    video: { frameRate: 1, width: 320, height: 180 },          // Chrome needs video to share a tab; it is not recorded
    audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    preferCurrentTab: false, selfBrowserSurface: "exclude", surfaceSwitching: "include", systemAudio: "include",
  });
  if (!s.getAudioTracks().length) {
    s.getTracks().forEach(t => t.stop());
    throw new Error("No sound was shared. Choose the meeting's tab and make sure “Also share tab audio” is switched on.");
  }
  return s;
}

// Two-channel recording: left = this laptop's microphone (the host), right = the meeting tab.
// Keeping them apart lets the app tell the host's voice from everyone else's for certain.
class OnlineMix {
  constructor(ctx, mic, tab) {
    this.ctx = ctx; this.mic = mic;
    this.merger = ctx.createChannelMerger(2);
    this.dest = ctx.createMediaStreamDestination();
    this.dest.channelCount = 2;
    this.merger.connect(this.dest);
    const micSrc = ctx.createMediaStreamSource(mic);
    this.micAn = ctx.createAnalyser(); this.micAn.fftSize = 1024;
    micSrc.connect(this.merger, 0, 0); micSrc.connect(this.micAn);
    this.tabAn = ctx.createAnalyser(); this.tabAn.fftSize = 1024;
    this.setTab(tab);
  }
  setTab(tab) {
    if (this.tabSrc) this.tabSrc.disconnect();
    if (this.tab) this.tab.getTracks().forEach(t => t.stop());
    this.tab = tab;
    this.tabSrc = this.ctx.createMediaStreamSource(new MediaStream(tab.getAudioTracks()));
    this.tabSrc.connect(this.merger, 0, 1); this.tabSrc.connect(this.tabAn);
    tab.getTracks().forEach(t => t.addEventListener("ended", () => this.tab === tab && this.onTabEnded && this.onTabEnded()));
  }
  get stream() { return this.dest.stream; }
  stopAll() { [this.mic, this.tab].forEach(s => s && s.getTracks().forEach(t => t.stop())); }
}

// ------------------------------------------------------------------ new meeting

async function viewNew() {
  if (window.REC && window.REC.active) { location.hash = `#/record/${window.REC.mid}`; return; }
  const team = await api("/api/team");
  const unknown = team.filter(m => !m.has_voice);
  const mode = localStorage.getItem("mom.mode") || "room", host = localStorage.getItem("mom.host") || "";
  $view.innerHTML = `
    <div class="page-head"><div><h1>New meeting</h1>
      <div class="meta-line"><span>${new Date().toDateString()}</span></div></div></div>
    <div class="field" style="margin-bottom:34px">
      <label class="lbl" for="title">Title</label>
      <input type="text" id="title" class="title-input" placeholder="Weekly sync">
      <p class="muted small" style="margin-top:6px">Optional. You can change it later.</p>
    </div>
    <div class="card">
      <h2>Where is the meeting?</h2>
      <div class="choice">
        <label><input type="radio" name="mode" value="room" ${mode === "room" ? "checked" : ""} onchange="setMode()">
          <span><b>In this room</b><br><span class="muted small">The laptop sits on the table and listens to everyone.</span></span></label>
        <label><input type="radio" name="mode" value="online" ${mode === "online" ? "checked" : ""} onchange="setMode()">
          <span><b>Online</b><br><span class="muted small">Google Meet, Zoom or Teams open in Chrome on this laptop.</span></span></label>
      </div>
      <div class="mode-online field" style="margin:22px 0 0">
        <label class="lbl" for="hostSel">Which one are you?</label>
        <select id="hostSel"><option value="">– choose –</option>${team.map(m => `<option value="${m.id}" ${m.id === host ? "selected" : ""}>${esc(m.name)}</option>`).join("")}</select>
        <p class="muted small" style="margin-top:6px">Everything said into this laptop's microphone is written under your name. Not in the list? <a href="#/team">Add yourself</a>.</p>
      </div>
    </div>
    <div class="card">
      <h2>Who is taking part?</h2>
      <p class="muted small">Only ticked people are considered when recognising voices, which makes recognition more accurate. Guests don't need to be listed.</p>
      <div class="checks">${team.map(m => `<label><input type="checkbox" class="att" value="${m.id}" checked> ${esc(m.name)}${m.has_voice ? "" : ` <span class="pill" title="Voice not known yet: name them afterwards in the Speakers tab">new voice</span>`}</label>`).join("") || `<span class="muted">No team members yet. That's fine: everyone appears as “Speaker 1, 2…” and you name them afterwards.</span>`}</div>
      ${unknown.length ? `<p class="muted small" style="margin-top:14px;max-width:72ch">The app doesn't know ${unknown.length > 1 ? "these voices" : "this voice"} yet, so ${unknown.length > 1 ? "they" : "it"} will appear as “Speaker 1, 2…”.
        After the meeting, play each one in the Speakers tab and pick the name: the app remembers it for every later meeting.</p>` : ""}
      ${!STATUS.groq ? `<div class="banner bad">Speech-to-text key (GROQ_API_KEY) is missing in .env: the meeting will be recorded but can't be transcribed until it is added.</div>` : ""}
    </div>
    <div class="card">
      <h2>Live transcript</h2>
      <label><input type="checkbox" id="liveOn"> Show a rough live transcript during the meeting</label>
      <p class="muted small" style="margin-top:8px;max-width:68ch">Leave this off for meetings longer than about an hour: the live view uses up the free speech-to-text allowance
      that the accurate notes after the meeting need. The meeting is fully recorded either way.</p>
    </div>
    <div class="card">
      <h2>Before you start</h2>
      <ul class="plain mode-room">
        <li>Put the laptop in the middle of the table, lid open, nothing covering it.</li>
        <li>Plug in the charger and keep this window open until the end.</li>
        <li>Ask people not to talk over each other where possible: that is where mistakes happen.</li>
      </ul>
      <ul class="plain mode-online">
        <li>Join the call in Chrome first. Wear <b>headphones</b>, so the others' voices don't reach your microphone.</li>
        <li>After you press Start, Chrome asks what to share: choose the <b>tab with the call</b> and keep <b>“Also share tab audio”</b> switched on.
          (For the Zoom or Teams desktop app, choose “Entire screen” and switch on “Also share system audio”.)</li>
        <li><b>Tell everyone the call is being recorded.</b> The call itself won't show a recording notice.</li>
        <li>Keep the call's tab open until the end. Plug in the charger.</li>
      </ul>
      <div style="margin-top:30px"><button class="record big" id="startBtn" onclick="startMeeting()">${ico("dot")}<span>Start recording</span></button></div>
    </div>`;
  setMode();
}

function setMode() {
  const online = document.querySelector('input[name="mode"]:checked')?.value === "online";
  document.querySelectorAll(".mode-online").forEach(e => e.classList.toggle("hidden", !online));
  document.querySelectorAll(".mode-room").forEach(e => e.classList.toggle("hidden", online));
  document.querySelector("#startBtn span").textContent = online ? "Choose the call's tab and start" : "Start recording";
}

async function startMeeting() {
  const title = document.getElementById("title").value;
  const attendees = [...document.querySelectorAll(".att:checked")].map(c => c.value);
  const live = document.getElementById("liveOn").checked;
  const online = document.querySelector('input[name="mode"]:checked')?.value === "online";
  const host = online ? document.getElementById("hostSel").value : "";
  localStorage.setItem("mom.mode", online ? "online" : "room");
  if (online) localStorage.setItem("mom.host", host);
  if (!online) {
    let stream;
    try { stream = await getMic(); } catch (e) { toast("Microphone not available: " + e.message, 6000); return; }
    const meta = await post("/api/meetings", { title, attendees, live });
    window.REC = new Recorder(meta.id, stream, live);
  } else {
    // Chrome only allows tab sharing (and sound) straight after a click, so ask for the tab first
    const ctx = new AudioContext();
    let mic, tab;
    try { tab = await getMeetingTab(); } catch (e) {
      ctx.close();
      return toast(e.name === "NotAllowedError" ? "Sharing was cancelled, so nothing is being recorded." : e.message, 8000);
    }
    try { mic = await getMic(true); } catch (e) {
      tab.getTracks().forEach(t => t.stop()); ctx.close();
      return toast("Microphone not available: " + e.message, 6000);
    }
    if (!host) toast("You didn't choose which one you are: your lines will show as “Host (this laptop)”. Rename them afterwards in the Speakers tab.", 8000);
    await ctx.resume().catch(() => {});
    const mix = new OnlineMix(ctx, mic, tab);
    const meta = await post("/api/meetings", { title, attendees, live, online: true, host_member: host || null });
    window.REC = new Recorder(meta.id, mix.stream, live, { mix, ctx });
  }
  window.REC.start();
  location.hash = `#/record/${window.REC.mid}`;
}

async function reshareTab() {
  const R = window.REC; if (!R || !R.mix) return;
  try { R.mix.setTab(await getMeetingTab()); R.tabLost = false; toast("The call's sound is being recorded again"); }
  catch (e) { toast(e.name === "NotAllowedError" ? "Sharing was cancelled." : e.message, 8000); }
  renderTabState();
}

class Recorder {
  constructor(mid, stream, liveOn, online = null) {
    this.mid = mid; this.stream = stream; this.active = false; this.liveOn = liveOn;
    this.mix = online && online.mix; this.ctx = online && online.ctx; this.tabLost = false;
    this.blobs = []; this.seq = 0; this.upload = Promise.resolve();
    this.liveIndex = 0; this.liveSec = STATUS.live_chunk_seconds || 60;
    // pause / resume: while paused NOTHING is recorded (off the record)
    this.paused = false; this.pausedMs = 0; this.pauseStartedAt = null; this.pauses = [];
  }
  pause() {
    if (!this.active || this.paused) return;
    this.pauses.push({ at: this.elapsed(), started: new Date().toISOString(), seconds: null });
    this.paused = true; this.pauseStartedAt = performance.now();
    if (this.main.state === "recording") this.main.pause();
    // finish the current live piece; no new one starts until resume
    clearTimeout(this.liveTimer);
    if (this.live && this.live.state === "recording") this.live.stop();
    this.savePauses();
  }
  resume() {
    if (!this.active || !this.paused) return;
    const ms = performance.now() - this.pauseStartedAt;
    this.pausedMs += ms; this.paused = false; this.pauseStartedAt = null;
    this.pauses[this.pauses.length - 1].seconds = Math.round(ms / 1000);
    if (this.main.state === "paused") this.main.resume();
    if (this.liveOn) this.startLive();
    this.savePauses();
  }
  pausedSoFar() { return (this.paused ? performance.now() - this.pauseStartedAt : 0) / 1000; }
  savePauses() {
    put(`/api/meetings/${this.mid}/pauses`, { pauses: this.pauses }).catch(() => {});
  }
  start() {
    this.active = true;
    this.t0 = performance.now();
    const opts = recorderOptions(this.mix ? 96000 : 64000);
    // 1) continuous recording of the whole meeting (used for the final notes)
    this.main = new MediaRecorder(this.stream, opts);
    this.main.ondataavailable = e => {
      if (!e.data.size) return;
      this.blobs.push(e.data);
      const seq = this.seq++, blob = e.data;
      this.upload = this.upload.then(() => fetch(`/api/meetings/${this.mid}/audio-chunk?seq=${seq}`, { method: "POST", body: blob })).catch(() => {});
    };
    this.main.start(10000);
    // 2) short self-contained pieces for the live transcript (if switched on)
    if (this.liveOn) this.startLive();
    // keep the laptop awake
    if (navigator.wakeLock) navigator.wakeLock.request("screen").then(l => this.wake = l).catch(() => {});
    // level meters
    if (this.mix) {
      this.meters = [{ label: "You (microphone)", an: this.mix.micAn }, { label: "The call (tab sound)", an: this.mix.tabAn }];
      this.mix.onTabEnded = () => { this.tabLost = true; renderTabState(); toast("The call's sound stopped being shared: the others are not being recorded.", 10000); };
    } else {
      const ctx = new AudioContext();
      const an = ctx.createAnalyser(); an.fftSize = 1024;
      ctx.createMediaStreamSource(this.stream).connect(an);
      this.ctx = ctx; this.meters = [{ label: "Microphone", an }];
    }
    window.addEventListener("beforeunload", this.unload = e => { e.preventDefault(); e.returnValue = ""; });
  }
  // recorded time only (paused time excluded), so it matches the recording's timeline
  elapsed() {
    const pausedNow = this.paused ? performance.now() - this.pauseStartedAt : 0;
    return (performance.now() - this.t0 - this.pausedMs - pausedNow) / 1000;
  }
  level(i = 0) {
    const an = this.meters[i].an, d = new Uint8Array(an.fftSize);
    an.getByteTimeDomainData(d);
    let peak = 0; for (const v of d) peak = Math.max(peak, Math.abs(v - 128));
    return peak / 128;
  }
  startLive() {
    if (!this.active || this.paused) return;
    const start = this.elapsed(), index = this.liveIndex++, parts = [];
    const rec = new MediaRecorder(this.stream, recorderOptions(this.mix ? 96000 : 64000));
    rec.ondataavailable = e => parts.push(e.data);
    rec.onstop = () => {
      const fd = new FormData();
      fd.append("file", new Blob(parts, { type: rec.mimeType }), "chunk.webm");
      fetch(`/api/meetings/${this.mid}/live-chunk?index=${index}&start=${start.toFixed(2)}`, { method: "POST", body: fd }).catch(() => {});
      this.startLive();
    };
    rec.start();
    this.live = rec;
    this.liveTimer = setTimeout(() => rec.state === "recording" && rec.stop(), this.liveSec * 1000);
  }
  async stop() {
    if (this.paused) {                       // ended while paused: close the pause without recording again
      this.pauses[this.pauses.length - 1].seconds = Math.round((performance.now() - this.pauseStartedAt) / 1000);
      this.paused = false;
      await put(`/api/meetings/${this.mid}/pauses`, { pauses: this.pauses }).catch(() => {});
    }
    this.active = false;
    clearTimeout(this.liveTimer);
    if (this.live && this.live.state === "recording") this.live.stop();
    await new Promise(res => { this.main.addEventListener("stop", res, { once: true }); this.main.stop(); });
    this.stream.getTracks().forEach(t => t.stop());
    if (this.mix) { this.mix.onTabEnded = null; this.mix.stopAll(); }
    if (this.wake) this.wake.release().catch(() => {});
    this.ctx.close();
    window.removeEventListener("beforeunload", this.unload);
    await this.upload;
    // upload the complete recording once more, so nothing is missing
    const fd = new FormData();
    fd.append("file", new Blob(this.blobs, { type: this.main.mimeType }), "full.webm");
    await api(`/api/meetings/${this.mid}/audio-full`, { method: "POST", body: fd });
    await post(`/api/meetings/${this.mid}/finish`);
  }
}

// ------------------------------------------------------------------ recording view

async function viewRecord(mid) {
  const R = window.REC;
  if (!R || R.mid !== mid || !R.active) { location.hash = `#/meeting/${mid}`; return; }
  const meta = await api(`/api/meetings/${mid}`);
  $view.innerHTML = `
    <div class="rec-stage" id="recStage">
      <div class="rec-state" id="recState"><span class="rec-dot" id="recDot"></span><span id="recWord">Recording</span></div>
      <div class="rec-title">${esc(meta.title)}</div>
      <div class="timer" id="timer">00:00</div>
      ${R.meters.length > 1 ? R.meters.map((m, i) => `<div class="meter-row"><span>${m.label}</span><div class="meter"><div id="meter-${i}"></div></div></div>`).join("")
        : `<div class="meter" title="Microphone level"><div id="meter-0"></div></div>`}
      <p class="muted small" id="levelHint">${R.mix ? "Each line should move when that side speaks. If the call's line stays flat while others talk, their sound isn't being shared."
        : "Microphone level. The line should move whenever anyone speaks, including the people furthest from the laptop."}</p>
      <div id="tabLost" class="paused-note hidden" style="border-color:var(--red);color:var(--red)">
        <b>The call's sound is not being recorded</b><br>
        <span class="small">Sharing of the call's tab stopped, so only your microphone is recorded.
        <button class="link" onclick="reshareTab()">Share the call's tab again</button></span>
      </div>
      <div id="pausedBanner" class="paused-note hidden">
        <b>Paused. Nothing is being recorded</b> <span id="pausedFor" class="mono"></span><br>
        <span class="small">This part is off the record: it is not saved, not sent anywhere and not in the notes. Press Resume to continue.</span>
      </div>
      <div class="rec-buttons">
        <button class="big" id="pauseBtn" onclick="togglePause()" title="Stop recording for an off-the-record part; resume when done">${ico("pause")}Pause</button>
        <button class="primary big" id="endBtn" onclick="endMeeting()">${ico("stop")}End meeting</button>
      </div>
      <p class="muted small" id="pauseCount" style="margin-top:14px"></p>
    </div>
    ${R.liveOn ? `<div class="card">
      <div class="section-head"><h2 style="margin:0">Live transcript</h2><span class="muted small">rough draft, every ~${R.liveSec}s. The final notes use a more accurate second pass.</span></div>
      <div class="live" id="live"><p class="muted" id="liveEmpty">Waiting for the first ${R.liveSec} seconds…</p></div>
      <div id="liveErr"></div>
    </div>` : `<div class="card quiet"><p class="muted">Live transcript is off. Everything is being recorded; the transcript and notes are made when you end the meeting.
      Keep this window open, the laptop plugged in and the lid open.</p></div>`}`;
  let shown = 0;
  const liveBox = document.getElementById("live");
  const ui = setInterval(() => {
    if (!R.active) return clearInterval(ui);
    const t = document.getElementById("timer"); if (!t) return clearInterval(ui);
    t.textContent = fmtTime(R.elapsed());
    R.meters.forEach((m, i) => { document.getElementById("meter-" + i).style.width = R.paused ? "0%" : Math.min(100, R.level(i) * 250) + "%"; });
    if (R.paused) document.getElementById("pausedFor").textContent = `(for ${fmtTime(R.pausedSoFar())})`;
  }, 150);
  renderPauseState(); renderTabState();
  if (!R.liveOn) return;
  pollTimer = setInterval(async () => {
    try {
      const d = await api(`/api/meetings/${mid}/live?after=${shown}`);
      if (d.utterances.length) {
        document.getElementById("liveEmpty")?.remove();
        const atBottom = liveBox.scrollHeight - liveBox.scrollTop - liveBox.clientHeight < 40;
        liveBox.insertAdjacentHTML("beforeend", d.utterances.map(u => lineHtml(u, false)).join(""));
        shown += d.utterances.length;
        if (atBottom) liveBox.scrollTop = liveBox.scrollHeight;
      }
      document.getElementById("liveErr").innerHTML = d.errors.slice(-2).map(e => `<div class="banner warn small">${esc(e)}</div>`).join("");
    } catch {}
  }, 3000);
}

function renderTabState() {
  const el = document.getElementById("tabLost");
  if (el && window.REC) el.classList.toggle("hidden", !window.REC.tabLost);
}

function togglePause() {
  const R = window.REC;
  if (!R || !R.active) return;
  R.paused ? R.resume() : R.pause();
  renderPauseState();
  toast(R.paused ? "Paused: nothing is being recorded" : "Recording again");
}

function renderPauseState() {
  const R = window.REC;
  const btn = document.getElementById("pauseBtn"); if (!btn || !R) return;
  btn.innerHTML = R.paused ? `${ico("dot")}Resume recording` : `${ico("pause")}Pause`;
  btn.classList.toggle("record", R.paused);
  document.getElementById("pausedBanner").classList.toggle("hidden", !R.paused);
  document.getElementById("recStage").classList.toggle("paused-stage", R.paused);
  document.getElementById("recState").classList.toggle("paused", R.paused);
  document.getElementById("recDot").style.display = R.paused ? "none" : "";
  document.getElementById("recWord").textContent = R.paused ? "Paused · off the record" : "Recording";
  document.title = R.paused ? "Paused - Notetaker" : "Recording - Notetaker";
  const n = R.pauses.length;
  document.getElementById("pauseCount").textContent = n ? `Paused ${n} time${n > 1 ? "s" : ""} so far. The timer shows recorded time only.` : "";
}

async function endMeeting() {
  if (!confirm("End the meeting and create the notes?")) return;
  document.title = "Notetaker";
  const btn = document.getElementById("endBtn");
  btn.disabled = true; btn.textContent = "Saving recording…";
  stopPolling();
  const mid = window.REC.mid;
  try {
    await window.REC.stop();
  } catch (e) {
    toast("Problem saving: " + e.message + " (the recording backup is on the server; open the meeting and click 'Process again')", 10000);
  }
  location.hash = `#/meeting/${mid}`;
}

// ------------------------------------------------------------------ meeting review

let M = null;   // { meta, transcript, notes, tab }

async function viewMeeting(mid) {
  const meta = await api(`/api/meetings/${mid}`);
  if (meta.status === "recording" && window.REC && window.REC.active && window.REC.mid === mid) {
    location.hash = `#/record/${mid}`; return;
  }
  if (meta.status === "processing" || meta.running) {
    $view.innerHTML = `
      <div class="page-head"><div><h1>${esc(meta.title)}</h1>
        <div class="meta-line"><span>${esc((meta.created || "").slice(0, 16))}</span><span>${fmtTime(meta.duration || 0)}</span></div></div></div>
      <div class="card"><div class="processing"><span class="spinner"></span>Writing the minutes</div>
      <p id="stage" class="mono" style="margin:12px 0 18px;color:var(--ink-2)">${esc(meta.stage || "")}</p>
      <p class="muted small" style="max-width:68ch">You can leave this page; processing continues. Roughly: a 30-minute meeting takes 10–20 minutes, 1 hour takes 25–40 minutes, 3 hours take 1.5–2 hours
      (voice recognition runs on this laptop and the free AI services are sometimes busy). Keep the app open and the laptop awake.</p></div>`;
    pollTimer = setInterval(async () => {
      const m = await api(`/api/meetings/${mid}`).catch(() => null);
      if (!m) return;
      if (m.status === "processing" || m.running) {
        const s = document.getElementById("stage"); if (s) s.textContent = m.stage || "";
      } else { stopPolling(); viewMeeting(mid); }
    }, 2000);
    return;
  }
  if (meta.status === "recording" || meta.status === "error") {
    $view.innerHTML = `
      <div class="page-head"><h1>${esc(meta.title)}</h1></div>
      <div class="card">
        ${meta.status === "error" ? `<div class="banner bad">${esc(meta.error)}</div>` :
          `<div class="banner warn">This meeting was not ended properly (e.g. the tab was closed). The audio received so far is saved.</div>`}
        <div class="row"><button class="primary" onclick="reprocess('${mid}')">Process again</button>
        <button class="danger" onclick="deleteMeeting('${mid}')">Delete meeting</button></div>
      </div>`;
    return;
  }
  const [transcript, notes, team] = await Promise.all([
    api(`/api/meetings/${mid}/transcript`), api(`/api/meetings/${mid}/notes`), api("/api/team")]);
  if (!notes.quick) notes.quick = { overview: [], gists: {}, removed: [] };
  if (!notes.topics) notes.topics = [];
  M = { meta, transcript, notes, teamCache: team, tab: (M && M.meta.id === mid && M.tab) || "summary" };
  renderMeeting();
}

function renderMeeting() {
  const { meta, transcript } = M;
  const warn = [...(transcript.warnings || [])];
  const pauses = meta.pauses || [];
  const offRecord = pauses.reduce((s, p) => s + (p.seconds || 0), 0);
  $view.innerHTML = `
    <div class="page-head"><div>
      <h1>${esc(meta.title)}</h1>
      <div class="meta-line">
        <span>${esc((meta.created || "").slice(0, 16))}</span><span>${fmtTime(meta.duration || 0)} recorded</span>${meta.online ? "<span>online</span>" : ""}
        ${pauses.length ? `<span title="Markers show where in the Transcript tab">paused ${pauses.length}× · ${fmtTime(offRecord)} off the record</span>` : ""}
        ${meta.approved ? `<span class="ok">approved ${esc((meta.approved_at || "").slice(0, 16))}</span>` : `<span class="warn">not yet approved</span>`}
        ${meta.backed_up_at && !meta.backup_error ? `<span class="no-print" title="Copied to Google Drive at ${esc(meta.backed_up_at)}">in Google Drive</span>` : ""}
      </div></div>
      <div class="spacer"></div>
      <div class="text-actions no-print">
        <button class="ghost sm" onclick="renameMeeting('${meta.id}')">${ico("pencil")}Rename</button>
        <button class="ghost sm" onclick="retranscribe('${meta.id}')" title="Make the transcript and notes again from the recording, with the newest method">${ico("refresh")}Transcribe again</button>
        <a class="btn ghost sm" href="/api/meetings/${meta.id}/recording" title="Download the meeting recording (mp3)">${ico("download")}Recording</a>
        <button class="ghost sm danger" onclick="deleteMeeting('${meta.id}')" title="Delete this meeting, its recording and notes">${ico("trash")}Delete</button>
      </div></div>
    <div class="player no-print"><audio id="audio" controls preload="metadata" src="/api/meetings/${meta.id}/audio"></audio></div>
    ${warn.map(w => `<div class="banner warn no-print">${esc(w)}</div>`).join("")}
    ${meta.notes_outdated ? `<div class="banner info no-print">You changed the transcript or speaker names. <button class="link" onclick="regenNotes()">Rewrite the notes</button> to include your corrections.</div>` : ""}
    ${meta.backup_error ? `<div class="banner warn no-print">Could not copy to Google Drive: ${esc(meta.backup_error)}. The meeting is safe on this laptop; it will be copied again on the next change or restart.</div>` : ""}
    <div class="tabs">
      ${["summary", "detailed", "people", "transcript", "speakers"].map(t => `<button class="${M.tab === t ? "active" : ""}" onclick="M.tab='${t}';renderMeeting()">${{ summary: "Quick summary", detailed: "Detailed notes", people: "By person", transcript: "Transcript", speakers: "Speakers" }[t]}</button>`).join("")}
    </div>
    <div id="tab"></div>`;
  const tab = document.getElementById("tab");
  if (M.tab === "summary") tab.innerHTML = summaryHtml();
  if (M.tab === "detailed") tab.innerHTML = detailedHtml();
  if (M.tab === "people") tab.innerHTML = peopleHtml();
  if (M.tab === "transcript") tab.innerHTML = transcriptHtml();
  if (M.tab === "speakers") tab.innerHTML = speakersHtml();
}

// Play from a moment; with a line id, also jump to that line in the transcript.
function seek(sec, uid) {
  if (uid && M.tab !== "transcript") { M.tab = "transcript"; renderMeeting(); }
  if (uid) {
    const el = document.getElementById("line-" + uid);
    if (el) {
      document.querySelectorAll(".line.hl").forEach(x => x.classList.remove("hl"));
      el.classList.add("hl"); el.scrollIntoView({ block: "center" });
    }
  }
  const a = document.getElementById("audio");
  if (a) { a.currentTime = Math.max(0, sec - 1); a.play(); }
}

function citesHtml(it) {
  return `<div class="cites">${it.evidence.map(e =>
    `<button class="cite" title="Play this moment" onclick="seek(${e.start}, '${e.id}')"><span class="at">${fmtTime(e.start)}</span><span class="who">${esc(e.speaker)}</span>“${esc(e.quote)}”</button>`).join("")}</div>`;
}

function itemHtml(it, extraBefore = "") {
  const review = it.status === "needs_review";
  return `<div class="item ${review ? "review" : ""}" id="item-${it.id}">
    <span class="actions no-print"><button class="link" onclick="editItem('${it.id}')">edit</button><button class="link danger" onclick="removeItem('${it.id}')">remove</button></span>
    ${extraBefore}<span class="text" ondblclick="editItem('${it.id}')">${esc(it.text)}</span>
    ${it.kind === "action_items" ? ` <span class="muted">· deadline: ${esc(it.deadline)}</span>` : ""}
    ${review ? `<div class="note"><b>Check</b>${esc(it.review_note)}</div>` : ""}
    ${citesHtml(it)}
  </div>`;
}

function toolbarHtml(kind) {
  const all = Object.values(M.notes.sections).flat();
  const q = M.notes.quick;
  const quickLines = [...q.overview, ...Object.values(q.gists)];
  const nReview = all.filter(i => i.status === "needs_review").length + quickLines.filter(i => i.status === "needs_review").length;
  return `<div class="toolbar no-print">
      ${nReview ? `<span class="pill warn">${nReview} point${nReview > 1 ? "s" : ""} to check</span>` : `<span class="pill ok">every point fact-checked</span>`}
      <div class="spacer"></div>
      <a class="btn" href="/api/meetings/${M.meta.id}/export.md?kind=${kind}" download="${esc(M.meta.title)} - ${kind}.md" title="Download as a Markdown file">${ico("download")}Markdown</a>
      <button onclick="window.print()">${ico("printer")}Print / PDF</button>
      ${kind === "summary" ? `<button onclick="regenSummary()" title="Rebuild the summary from the detailed notes as they are now">${ico("refresh")}Rewrite summary</button>`
                           : `<button onclick="regenNotes()" title="Rewrite all notes from the transcript">${ico("refresh")}Rewrite notes</button>`}
      <button class="primary" onclick="approve()" ${M.meta.approved ? "disabled" : ""}>${ico("check")}${M.meta.approved ? "Approved" : "Approve notes"}</button>
    </div>
    ${M.notes.empty ? `<div class="banner warn">No speech was transcribed, so there are no notes.</div>` : ""}`;
}

function actionTable(items) {
  if (!items.length) return `<p class="muted">No action items.</p>`;
  return `<table><tr><th>Who</th><th>What</th><th>By when</th><th class="no-print"></th></tr>
    ${items.map(it => `<tr class="${it.status === "needs_review" ? "review" : ""}">
      <td style="white-space:nowrap"><span class="spk" style="color:${color(it.owner)}">${esc(it.owner)}</span></td>
      <td>${esc(it.text)}${it.status === "needs_review" ? `<div class="note"><b>Check</b>${esc(it.review_note)}</div>` : ""}</td>
      <td class="num">${esc(it.deadline)}</td>
      <td class="right no-print"><span class="actions"><button class="link" onclick="showDetail('${it.id}')">source</button><button class="link" onclick="editItem('${it.id}')">edit</button></span></td></tr>`).join("")}
  </table>`;
}

// a ruled section: heading, optional count, body
function sec(title, count, body, attrs = "") {
  return `<div class="card" ${attrs}><div class="section-head"><h2>${esc(title)}</h2>${count ? `<span class="count">${count}</span>` : ""}</div>${body}</div>`;
}

// Quick summary: AI-written overview + one line per topic, and ALL decisions,
// action items and open questions copied from the detailed notes by the app.
function summaryHtml() {
  const s = M.notes.sections, q = M.notes.quick;
  const srcLinks = line => line.sources?.length ? ` <span class="src no-print">${line.sources.map(id => `<button class="link" title="Open this point in the detailed notes" onclick="showDetail('${id}')">${id}</button>`).join("")}</span>` : "";
  const quickLine = (line, before = "") => `<div class="item ${line.status === "needs_review" ? "review" : ""}">
      <span class="actions no-print"><button class="link" onclick="editQuick('${line.id}')">edit</button><button class="link danger" onclick="removeQuick('${line.id}')">remove</button></span>
      ${before}<span class="text">${esc(line.text)}</span>${srcLinks(line)}
      ${line.status === "needs_review" ? `<div class="note"><b>Check</b>${esc(line.review_note)}</div>` : ""}</div>`;
  const simple = it => `<div class="item ${it.status === "needs_review" ? "review" : ""}">
      <span class="actions no-print"><button class="link" onclick="showDetail('${it.id}')">source</button><button class="link" onclick="editItem('${it.id}')">edit</button></span>
      ${esc(it.text)}${it.status === "needs_review" ? `<div class="note"><b>Check</b>${esc(it.review_note)}</div>` : ""}</div>`;
  return `${toolbarHtml("summary")}
    <p class="explain no-print">Decisions, action items and open questions are <b>all</b> of them from the detailed notes, not a selection.
      The overview and topic lines are written from the checked detailed notes; click a reference such as p3 to see that point and its quotes.</p>
    ${sec("Overview", null, `<div class="overview">${q.overview.length ? q.overview.map(l => quickLine(l)).join("") : `<p class="muted">No overview.</p>`}</div>`)}
    ${sec("Topics discussed", M.notes.topics.length, M.notes.topics.length ? M.notes.topics.map(t => {
      const g = q.gists[t.id];
      return g ? quickLine(g, `<span class="topic-title">${esc(t.title)}.</span> `) : `<div class="item"><span class="topic-title">${esc(t.title)}</span> <span class="muted small">(see detailed notes)</span></div>`;
    }).join("") : `<p class="muted">None.</p>`)}
    ${sec("Decisions", s.decisions.length, s.decisions.length ? s.decisions.map(simple).join("") : `<p class="muted">No decisions were clearly agreed.</p>`)}
    ${sec("Action items", s.action_items.length, actionTable(s.action_items))}
    ${sec("Open questions", s.open_questions.length, s.open_questions.length ? s.open_questions.map(simple).join("") : `<p class="muted">None.</p>`)}
    ${quickRemovedHtml()}`;
}

function detailedHtml() {
  const s = M.notes.sections;
  const topics = [...M.notes.topics, { id: undefined, title: "Other" }];
  const block = (title, items, owner) => items.length ? `<h3>${title}</h3>${items.map(it => itemHtml(it, owner ? `<span class="owner" style="color:${color(it.owner)}">${esc(it.owner)}:</span> ` : "")).join("")}` : "";
  const parts = topics.map(t => {
    const mine = k => s[k].filter(it => it.topic === t.id);
    if (!["discussion", "decisions", "action_items", "open_questions"].some(k => mine(k).length)) return "";
    return sec(t.title, null, `${block("Discussion", mine("discussion"))}${block("Decisions", mine("decisions"))}
      ${block("Action items", mine("action_items"), true)}${block("Open questions", mine("open_questions"))}`, `id="topic-${t.id}"`);
  }).join("");
  return `${toolbarHtml("detailed")}${parts || `<p class="muted">No notes.</p>`}${removedHtml()}`;
}

// jump from the summary to a point in the detailed notes
function showDetail(id) {
  M.tab = "detailed"; renderMeeting();
  const el = document.getElementById("item-" + id);
  if (el) { el.scrollIntoView({ block: "center" }); el.classList.add("flash"); setTimeout(() => el.classList.remove("flash"), 2000); }
}

function removedHtml() {
  const r = M.notes.removed || [];
  if (!r.length) return "";
  return `<details class="card quiet no-print"><summary>${r.length} point${r.length > 1 ? "s" : ""} removed by the accuracy checks. Show why</summary>
    ${r.map((it, i) => `<div class="item"><span class="actions"><button class="link" onclick="restoreItem(${i})">restore</button></span>
      <span class="muted">[${esc(it.kind.replace("_", " "))}${it.person ? " · " + esc(it.person) : ""}${it.owner ? " · " + esc(it.owner) : ""}]</span> ${esc(it.text)}
      <div class="note">Removed: ${esc(it.removed_reason)}</div>${it.evidence.length ? citesHtml(it) : ""}</div>`).join("")}
  </details>`;
}

function quickRemovedHtml() {
  const r = M.notes.quick.removed || [];
  if (!r.length) return "";
  return `<details class="card quiet no-print"><summary>${r.length} summary line${r.length > 1 ? "s" : ""} removed by the accuracy checks. Show why</summary>
    ${r.map((l, i) => `<div class="item"><span class="actions"><button class="link" onclick="restoreQuick(${i})">restore</button></span>
      ${esc(l.text)}<div class="note">Removed: ${esc(l.removed_reason)}</div></div>`).join("")}
  </details>`;
}

function findQuick(id) {
  const q = M.notes.quick;
  const i = q.overview.findIndex(l => l.id === id);
  if (i >= 0) return { list: q.overview, i, line: q.overview[i] };
  const g = Object.values(q.gists).find(l => l.id === id);
  return g ? { gist: g, line: g } : null;
}
async function editQuick(id) {
  const f = findQuick(id); if (!f) return;
  const text = prompt("Edit this summary line:", f.line.text);
  if (text === null) return;
  f.line.text = text.trim(); f.line.status = "verified"; f.line.review_note = ""; f.line.edited = true;
  await saveNotes();
}
async function removeQuick(id) {
  const f = findQuick(id); if (!f) return;
  if (f.list) f.list.splice(f.i, 1); else delete M.notes.quick.gists[f.gist.topic];
  f.line.removed_reason = "Removed by reviewer";
  M.notes.quick.removed.push(f.line);
  await saveNotes();
}
async function restoreQuick(idx) {
  const [l] = M.notes.quick.removed.splice(idx, 1);
  l.status = "needs_review"; l.review_note = "Restored by reviewer after being removed (" + l.removed_reason + ")";
  delete l.removed_reason;
  if (l.topic) M.notes.quick.gists[l.topic] = l; else M.notes.quick.overview.push(l);
  await saveNotes();
}
async function regenSummary() {
  if (!confirm("Rewrite the quick summary from the detailed notes as they are now (including your edits)?")) return;
  try { await post(`/api/meetings/${M.meta.id}/regenerate-summary`); } catch (e) { return toast(e.message); }
  viewMeeting(M.meta.id);
}

function peopleHtml() {
  const s = M.notes.sections;
  const people = [...new Set([...s.per_person.map(i => i.person), ...s.action_items.map(i => i.owner)])].sort();
  if (!people.length) return `<p class="muted">Nothing per person.</p>`;
  return people.map(p => {
    const said = s.per_person.filter(i => i.person === p);
    const todo = s.action_items.filter(i => i.owner === p);
    return `<div class="card"><div class="person-head"><h2 style="color:${color(p)}">${esc(p)}</h2>
      <span class="count mono muted">${said.length} point${said.length === 1 ? "" : "s"} · ${todo.length} action${todo.length === 1 ? "" : "s"}</span></div>
      <h3>Main points</h3>${said.length ? said.map(it => itemHtml(it)).join("") : `<p class="muted small">None recorded.</p>`}
      <h3>Action items</h3>${todo.length ? todo.map(it => itemHtml(it)).join("") : `<p class="muted small">None.</p>`}</div>`;
  }).join("");
}

function lineHtml(u, editable = true) {
  const uncertain = u.speaker_status === "tentative" || u.speaker_status === "unknown";
  const showOrig = u.text_original && u.text_original !== u.text;
  const check = u.check || (u.unclear ? "The audio here was unclear" : "");
  return `<div class="line ${check ? "unclear to-check" : ""}" id="line-${u.id}">
    <span class="t" onclick="seek(${u.start})">${fmtTime(u.start)}</span>
    <span class="spk ${uncertain ? "uncertain" : ""}" style="color:${color(u.speaker)}">${esc(u.speaker)}</span>
    <span><span id="txt-${u.id}">${esc(u.text)}</span>
      ${check && editable ? `<div class="note"><b>Check</b>${esc(check)}${u.alt ? `. Whisper heard: “${esc(u.alt)}”` : ""}
        <button class="link" onclick="confirmLine('${u.id}')">it's correct</button></div>` : check ? `<span class="tag">unclear</span>` : ""}
      ${u.roman_status === "check_failed" ? `<span class="tag" title="Conversion to Roman Urdu failed the safety check, so the original is shown">original script</span>` : ""}
      ${u.edited ? `<span class="tag plain">edited</span>` : ""}
      ${showOrig && editable ? `<details class="small"><summary>original</summary><div class="orig">${esc(u.text_original)}</div></details>` : ""}
    </span>
    ${editable ? `<button class="link no-print" onclick="editLine('${u.id}')">edit</button>` : "<span></span>"}
  </div>`;
}

function transcriptHtml() {
  const u = M.transcript.utterances;
  const n = u.filter(x => x.check || x.unclear).length;
  return `<div class="toolbar no-print">
      ${n ? `<span class="pill warn">${n} line${n > 1 ? "s" : ""} to check</span><button class="primary" onclick="nextCheck()">${ico("next")}Next line to check</button>`
          : `<span class="pill ok">no lines need checking</span>`}</div>
    <p class="explain">Click a time to play that moment. ${n ? "“Next line to check” jumps to each marked line and plays it: correct it with <b>edit</b>, or press <b>it's correct</b>." : ""}
    Names in <i>italics</i> are uncertain: fix them in the Speakers tab.</p>
    <div>${withPauses(u, M.transcript.pauses).join("") || `<p class="muted">Empty.</p>`}</div>`;
}

// transcript lines with "recording paused" markers in between
function withPauses(utterances, pauses) {
  const todo = [...(pauses || [])].sort((a, b) => a.at - b.at), out = [];
  const marker = p => `<div class="pause-line">${fmtTime(p.at)} · paused, off the record${p.seconds ? ` for ${fmtTime(p.seconds)}` : ""}</div>`;
  for (const x of utterances) {
    while (todo.length && todo[0].at <= x.start) out.push(marker(todo.shift()));
    out.push(lineHtml(x));
  }
  return out.concat(todo.map(marker));
}

function speakersHtml() {
  const sp = M.transcript.speakers || {};
  const key = u => (u.label == null ? "None" : String(u.label));   // matches the server's keys
  const counts = {};
  M.transcript.utterances.forEach(u => { counts[key(u)] = (counts[key(u)] || 0) + (u.end - u.start); });
  const firstLine = l => M.transcript.utterances.find(u => key(u) === l);
  return `<p class="explain">Each row is one voice the app heard. Play it and pick the right name; it changes everywhere in the transcript and notes.
    With <b>remember</b> ticked the app keeps the voice and recognises that person in every later meeting, in the room or online. Choose “Someone new…” for a name that isn't in the list yet.</p>
    <div><table><tr><th>Shown as</th><th>Match</th><th class="num">Talk time</th><th></th><th>Correct name</th></tr>
    ${Object.entries(sp).map(([label, s]) => {
      const fl = firstLine(label);
      return `<tr>
        <td><span class="spk" style="color:${color(s.display)}">${esc(s.display)}</span></td>
        <td>${{ confident: `<span class="pill ok">recognised</span>`, tentative: `<span class="pill warn">unsure</span>`, confirmed: `<span class="pill ok">confirmed</span>`, unknown: `<span class="pill bad">not recognised</span>` }[s.status] || ""}
          ${s.similarity != null ? `<span class="mono muted">${Math.round(s.similarity * 100)}%</span>` : ""}</td>
        <td class="num">${fmtTime(counts[label] || 0)}</td>
        <td>${fl ? `<button class="ghost sm" onclick="seek(${fl.start})">${ico("play")}Play</button>` : ""}</td>
        <td><div class="row"><select id="sel-${label}"><option value="">– choose –</option>
          ${M.teamCache.map(m => `<option value="${m.id}">${esc(m.name)}</option>`).join("")}<option value="__other">Someone new…</option></select>
          <label class="small"><input type="checkbox" id="learn-${label}" checked> remember</label>
          <button class="sm" onclick="renameSpeaker('${label}')">${ico("check")}Save</button></div></td></tr>`;
    }).join("")}</table></div>`;
}

async function renameSpeaker(label) {
  const sel = document.getElementById("sel-" + label).value;
  if (!sel) return toast("Choose a name first");
  let body = { learn: document.getElementById("learn-" + label).checked };
  if (sel === "__other") {
    const name = prompt("Name of this speaker:" + (body.learn ? "\n(They will be added to Team voices, so their voice is recognised in later meetings.)" : ""));
    if (!name || !name.trim()) return;
    body.name = name.trim();
  } else body.member_id = sel;
  const r = await post(`/api/meetings/${M.meta.id}/speakers/${encodeURIComponent(label)}`, body);
  toast(r.added ? `Saved. ${r.name} was added to Team voices and will be recognised in later meetings.`
      : r.learned ? `Saved. ${r.name} will be recognised in later meetings.` : "Saved", 6000);
  await viewMeeting(M.meta.id);
}

// jump to the next marked line after the current one, and play it
function nextCheck() {
  const lines = [...document.querySelectorAll(".line.to-check")];
  if (!lines.length) return toast("No lines left to check");
  const cur = document.querySelector(".line.hl");
  const i = cur ? lines.findIndex(l => l.compareDocumentPosition(cur) & Node.DOCUMENT_POSITION_PRECEDING) : 0;
  const el = lines[i >= 0 ? i : 0];
  const u = M.transcript.utterances.find(x => "line-" + x.id === el.id);
  seek(u.start, u.id);
}
async function confirmLine(uid) {
  const u = M.transcript.utterances.find(x => x.id === uid);
  await put(`/api/meetings/${M.meta.id}/utterances/${uid}`, { text: u.text, confirm: true });
  await viewMeeting(M.meta.id);
  const next = document.querySelector(".line.to-check");
  if (next) nextCheck(); else toast("All lines checked");
}

async function editLine(uid) {
  const u = M.transcript.utterances.find(x => x.id === uid);
  const text = prompt("Correct this line (exactly as it was said):", u.text);
  if (text === null || text.trim() === u.text) return;
  await put(`/api/meetings/${M.meta.id}/utterances/${uid}`, { text });
  await viewMeeting(M.meta.id);
}

function findItem(id) {
  for (const [k, arr] of Object.entries(M.notes.sections)) {
    const i = arr.findIndex(x => x.id === id);
    if (i >= 0) return [k, i];
  }
  return [null, -1];
}
async function saveNotes() {
  await put(`/api/meetings/${M.meta.id}/notes`, M.notes);
  M.meta.approved = false;
  renderMeeting();
}
async function editItem(id) {
  const [k, i] = findItem(id); if (!k) return;
  const it = M.notes.sections[k][i];
  const text = prompt("Edit this point:", it.text);
  if (text === null) return;
  it.text = text.trim();
  if (k === "action_items") {
    const owner = prompt("Owner:", it.owner); if (owner !== null) it.owner = owner.trim();
    const dl = prompt("Deadline:", it.deadline); if (dl !== null) it.deadline = dl.trim();
  }
  it.status = "verified"; it.review_note = ""; it.edited = true;
  await saveNotes();
}
async function removeItem(id) {
  const [k, i] = findItem(id); if (!k) return;
  const [it] = M.notes.sections[k].splice(i, 1);
  it.removed_reason = "Removed by reviewer";
  (M.notes.removed = M.notes.removed || []).push(it);
  await saveNotes();
}
async function restoreItem(idx) {
  const [it] = M.notes.removed.splice(idx, 1);
  it.status = "needs_review";
  it.review_note = "Restored by reviewer after being removed (" + it.removed_reason + ")";
  delete it.removed_reason;
  M.notes.sections[it.kind].push(it);
  await saveNotes();
}
async function approve() {
  const n = Object.values(M.notes.sections).flat().filter(i => i.status === "needs_review").length;
  if (n && !confirm(`${n} point(s) are still marked "needs review". Approve anyway?`)) return;
  await post(`/api/meetings/${M.meta.id}/approve`);
  await viewMeeting(M.meta.id);
}
async function regenNotes() {
  if (!confirm("Rewrite the notes from the current transcript? Your manual edits to the notes will be replaced.")) return;
  try { await post(`/api/meetings/${M.meta.id}/regenerate-notes`); } catch (e) { return toast(e.message); }
  viewMeeting(M.meta.id);
}
async function retranscribe(mid) {
  if (!confirm("Make this meeting's transcript and notes again from the recording?\n\n" +
      "Your edits to the transcript and notes, and speaker names you set by hand, will be replaced. " +
      "Voices you saved with “remember” are recognised again automatically.")) return;
  reprocess(mid);
}
async function reprocess(mid) {
  try { await post(`/api/meetings/${mid}/reprocess`); } catch (e) { return toast(e.message); }
  viewMeeting(mid);
}
async function deleteMeeting(mid) {
  if (!confirm("Delete this meeting and its recording permanently?")) return;
  await api(`/api/meetings/${mid}`, { method: "DELETE" });
  location.hash = "#/meetings";
}
