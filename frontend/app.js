/* VandLabs Sales Buddy – dashboard logic (no build step needed). */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icon = (id) => `<svg aria-hidden="true"><use href="#i-${id}"/></svg>`;
const firstName = (n = "") => { const p = n.split(" ").filter(Boolean); return /^(dr|mr|mrs|ms|shri|smt|prof)\.?$/i.test(p[0] || "") && p[1] ? p[0] + " " + p[1] : p[0]; };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const state = {
  status: null, leads: [], brain: null, call: null, mode: null, busy: false,
  sound: true, stopToken: 0, listening: false, recognizer: null,
};

const STATUS_TEXT = { new: "New", contacted: "Called", interested: "Interested", meeting: "Meeting", won: "Won", lost: "Not interested" };
const STATUS_PILL = { new: "grey", contacted: "", interested: "yellow", meeting: "green", won: "green", lost: "coral" };
const OUTCOME_TEXT = { meeting_booked: "Meeting booked", interested: "Interested", follow_up: "Follow up", callback: "Call back later", not_interested: "Not interested", no_answer: "No answer" };
const OUTCOME_PILL = { meeting_booked: "green", interested: "yellow", follow_up: "yellow", callback: "", not_interested: "coral", no_answer: "grey" };
const LANG_CODE = { english: "en-IN", hinglish: "en-IN", hindi: "hi-IN" };

// ---------------- api ----------------
async function api(path, opts = {}) {
  const init = { ...opts };
  if (opts.json !== undefined) {
    init.method = init.method || "POST";
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(opts.json);
  }
  const r = await fetch(path, init);
  const data = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error((data && data.detail) || `Request failed (${r.status})`);
  return data;
}

function toast(msg, ms = 3200) {
  const t = document.createElement("div");
  t.className = "toast";
  t.textContent = msg;
  t.setAttribute("role", "status");
  document.body.appendChild(t);
  setTimeout(() => t.remove(), ms);
}

function confetti() {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const colors = ["#4C5BF0", "#FFC93C", "#12865C", "#FF9EC4", "#D64535"];
  for (let i = 0; i < 60; i++) {
    const c = document.createElement("div");
    c.className = "confetti";
    c.style.left = Math.random() * 100 + "vw";
    c.style.background = colors[i % colors.length];
    c.style.animationDelay = Math.random() * 0.5 + "s";
    c.style.animationDuration = 1.4 + Math.random() + "s";
    document.body.appendChild(c);
    setTimeout(() => c.remove(), 3200);
  }
}

// ---------------- mascot ----------------
function mountMascots() {
  const tpl = $("#aria-tpl");
  $$("[data-aria]").forEach((slot) => slot.appendChild(tpl.content.cloneNode(true)));
}
function aria(mood, text) {
  const svg = $("#aria-big svg");
  svg.classList.remove("talking", "listening", "happy");
  if (mood) svg.classList.add(mood);
  if (text) $("#aria-status").textContent = text;
}

// ---------------- voice ----------------
function pickVoice(lang, other) {
  const voices = speechSynthesis.getVoices();
  const code = LANG_CODE[lang] || "en-IN";
  const match = voices.filter((v) => v.lang.replace("_", "-").startsWith(code));
  const fallback = voices.filter((v) => v.lang.startsWith(code.slice(0, 2)));
  const list = match.length ? match : fallback;
  return list.length ? list[other ? Math.min(1, list.length - 1) : 0] : null;
}

function speak(text, who = "agent") {
  return new Promise((resolve) => {
    const estimate = Math.min(9000, 900 + text.length * 55);
    if (!state.sound || !("speechSynthesis" in window)) return setTimeout(resolve, state.mode === "demo" ? Math.min(2600, estimate / 2) : 50);
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    const lang = $("#call-lang").value;
    u.lang = LANG_CODE[lang];
    const v = pickVoice(lang, who !== "agent");
    if (v) u.voice = v;
    u.rate = 1.02;
    u.pitch = who === "agent" ? 1.15 : 0.8;
    let done = false;
    const finish = () => { if (!done) { done = true; resolve(); } };
    u.onend = finish;
    u.onerror = finish;
    setTimeout(finish, estimate + 4000); // never hang if the browser drops the event
    speechSynthesis.speak(u);
  });
}

function getRecognizer() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  return SR ? new SR() : null;
}

function listenOnce() {
  return new Promise((resolve) => {
    const rec = getRecognizer();
    if (!rec) {
      toast("Your browser can't listen. Use Chrome or Edge, or just type below.");
      return resolve("");
    }
    state.recognizer = rec;
    rec.lang = LANG_CODE[$("#call-lang").value];
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    let finalText = "";
    rec.onresult = (e) => {
      let interim = "";
      for (const r of e.results) (r.isFinal ? (finalText = r[0].transcript) : (interim = r[0].transcript));
      $("#say-input").value = finalText || interim;
    };
    rec.onerror = (e) => { if (e.error === "not-allowed") toast("Please allow the microphone, or type instead."); };
    rec.onend = () => { state.recognizer = null; resolve(finalText.trim()); };
    rec.start();
  });
}

// ---------------- call screen ----------------
function currentLead() {
  return state.leads.find((l) => String(l.id) === $("#lead-select").value);
}

function renderLeadPicker() {
  const sel = $("#lead-select");
  const keep = sel.value;
  const callable = state.leads.filter((l) => !l.dnc);
  sel.innerHTML = callable.map((l) => `<option value="${l.id}">${esc(l.name)}${l.company ? " · " + esc(l.company) : ""}</option>`).join("")
    || `<option value="">Add a customer first</option>`;
  if (callable.some((l) => String(l.id) === keep)) sel.value = keep;
  else {
    const fresh = [...callable].reverse().find((l) => l.status === "new"); // oldest new lead first
    if (fresh) sel.value = fresh.id;
  }
  onLeadChange();
}

async function onLeadChange() {
  const lead = currentLead();
  const card = $("#lead-card");
  if (!lead) { card.innerHTML = ""; $("#lead-checks").innerHTML = ""; return; }
  $("#call-lang").value = lead.language || "english";
  card.innerHTML = `
    <div class="row"><span class="pill ${STATUS_PILL[lead.status] || ""}">${STATUS_TEXT[lead.status] || lead.status}</span>${lead.service ? `<span class="pill">${esc(lead.service)}</span>` : ""}</div>
    ${lead.business_info ? `<p class="muted">${esc(lead.business_info)}</p>` : ""}
    <p class="muted">${esc(lead.phone || "No phone number")}</p>`;
  try {
    const checks = await api(`/api/leads/${lead.id}/checks`);
    $("#lead-checks").innerHTML = [{ label: "Aria says she is an AI", ok: true }, ...checks]
      .map((c) => `<li><span class="tick ${c.ok ? "" : "no"}" aria-hidden="true">${c.ok ? "✓" : "!"}</span>${esc(c.label)}${c.ok ? "" : " <span class='muted'>(needed for real calls)</span>"}</li>`).join("");
  } catch { /* lead removed */ }
}

function renderCall(call) {
  state.call = call;
  const chat = $("#chat");
  chat.innerHTML = call.transcript.map((m) => `
    <div class="msg ${m.role}"><div class="who">${m.role === "agent" ? esc(state.status?.agent_name || "Aria") + " · AI" : esc(firstName(currentLead()?.name) || "Customer")}</div>${esc(m.text)}</div>`).join("");
  chat.scrollTop = chat.scrollHeight;
  const score = Math.max(0, Math.min(100, call.score || 0));
  $("#score-ring").style.setProperty("--p", score);
  $("#score-num").textContent = score;
  $("#score-label").textContent = score >= 80 ? "Super interested!" : score >= 45 ? "Interested" : score > 12 ? "Getting to know them" : "Just started";
  $("#needs").innerHTML = call.needs.length ? call.needs.map((n) => `<span class="chip need">${esc(n)}</span>`).join("") : `<span class="muted small">Listening…</span>`;
  $("#objections").innerHTML = call.objections.length ? call.objections.map((n) => `<span class="chip obj">${esc(n)}</span>`).join("") : `<span class="muted small">None yet</span>`;
  const mc = $("#meeting-card");
  if (call.meeting) {
    mc.innerHTML = `<h2>Meeting booked!</h2><p style="font-weight:800;font-size:18px">${esc(call.meeting.label)}</p>
      <p class="small">${esc(call.meeting.topic)}. Added to Meetings, with a WhatsApp confirmation ready to send.</p>
      <a class="btn small" href="/api/meetings/${call.meeting.id}.ics">${icon("down")}Add to calendar</a>`;
    mc.classList.remove("hidden");
  } else mc.classList.add("hidden");
}

function resetInsights() {
  renderCall({ transcript: [], score: 0, needs: [], objections: [], meeting: null });
  $("#chat").innerHTML = `<div class="chat-empty">The conversation will show up here.</div>`;
  $("#score-label").textContent = "No call yet";
}

function setCalling(on) {
  state.busy = on;
  $$("#call-buttons .btn").forEach((b) => (b.disabled = on));
  $("#lead-select").disabled = on;
  $("#call-lang").disabled = on;
  $("#composer").classList.toggle("hidden", !on);
}

async function startCall(mode) {
  const lead = currentLead();
  if (!lead) return toast("Add a customer first.");
  speechSynthesis?.cancel();
  resetInsights();
  state.mode = mode;
  const token = ++state.stopToken;
  let call;
  try {
    const body = { lead_id: lead.id, mode, language: $("#call-lang").value };
    if (mode === "phone" && state.status.online_calls) {
      // the online version asks for the call password once per browser tab
      body.password = sessionStorage.getItem("callPassword") || prompt("Password for real phone calls:") || "";
      if (!body.password) return;
      sessionStorage.setItem("callPassword", body.password);  // forgotten again if it is wrong
    }
    call = await api("/api/calls", { json: body });
  } catch (e) {
    if (e.message.includes("password")) sessionStorage.removeItem("callPassword");
    aria(null, "Oops! " + e.message);
    return toast(e.message, 5000);
  }
  setCalling(true);
  renderCall(call);
  aria("talking", "Talking…");
  if (mode === "phone") return pollPhone(call.call_id, token);
  await speak(call.transcript[0].text, "agent");
  if (token !== state.stopToken) return;
  if (mode === "demo") return runDemoScript(token);
  aria("listening", "Your turn! Speak or type as the customer.");
  autoListen(token);
}

async function sendLine(text, token) {
  if (!text || !state.call || state.call.ended) return;
  const before = state.call.transcript.length;
  state.call.transcript.push({ role: "prospect", text });
  renderCall(state.call);
  aria(null, "Thinking…");
  let call;
  try {
    call = await api(`/api/calls/${state.call.call_id}/say`, { json: { text } });
  } catch (e) {
    toast(e.message.includes("not active") ? "The call was reset. Please start it again." : e.message, 5000);
    setCalling(false);
    state.stopToken++;
    aria(null, "Oops, let's try that again!");
    return;
  }
  if (token !== state.stopToken) return;
  renderCall(call);
  const replies = call.transcript.slice(before + 1).filter((m) => m.role === "agent");
  aria("talking", "Talking…");
  for (const r of replies) await speak(r.text, "agent");
  if (token !== state.stopToken) return;
  if (call.ended) return callEnded(call);
  aria(state.mode === "demo" ? null : "listening", state.mode === "demo" ? "Listening…" : "Your turn!");
}

async function runDemoScript(token) {
  const { lines } = await api(`/api/demo/script?language=${$("#call-lang").value}`);
  for (const line of lines) {
    if (token !== state.stopToken || state.call?.ended) return;
    aria(null, "Listening…");
    await sleep(700);
    $("#say-input").value = line;
    await speak(line, "prospect");
    $("#say-input").value = "";
    if (token !== state.stopToken) return;
    await sendLine(line, token);
  }
}

async function autoListen(token) {
  // keep listening in turns while the call is live (only if the browser supports it)
  if (!getRecognizer()) return;
  while (token === state.stopToken && state.call && !state.call.ended && state.mode === "browser") {
    aria("listening", "Listening… speak now");
    const heard = await listenOnce();
    if (token !== state.stopToken) return;
    if (heard) { $("#say-input").value = ""; await sendLine(heard, token); }
    else { aria(null, "I didn't catch that. Tap the mic or type."); return; }
  }
}

async function pollPhone(callId, token) {
  aria("talking", "Ringing the customer…");
  while (token === state.stopToken) {
    await sleep(1500);
    try {
      const call = await api(`/api/calls/${callId}`);
      renderCall(call);
      if (call.ended || call.status === "done") return callEnded(call);
      aria("talking", "On the phone…");
    } catch { /* keep polling */ }
  }
}

function callEnded(call) {
  setCalling(false);
  state.stopToken++;
  const text = OUTCOME_TEXT[call.outcome] || "Call finished";
  if (call.meeting) { aria("happy", "Yay! Meeting booked!"); confetti(); }
  else aria(null, `${text}. All saved!`);
  refreshLeads();
}

async function endCall() {
  state.stopToken++;
  speechSynthesis?.cancel();
  state.recognizer?.abort();
  if (state.call && !state.call.ended) {
    try { callEnded(await api(`/api/calls/${state.call.call_id}/end`, { method: "POST" })); } catch { setCalling(false); }
  } else setCalling(false);
}

// ---------------- brain ----------------
async function refreshBrain() {
  const [docs, brain] = await Promise.all([api("/api/documents"), api("/api/brain")]);
  state.brain = brain;
  $("#doc-list").innerHTML = docs.map((d) => `
    <div class="item"><span class="pill green">Read</span><div class="grow"><b>${esc(d.filename)}</b><div class="muted small">${d.pages} pages · ${d.chunks} pieces learned</div></div>
    <button class="btn ghost small" data-del-doc="${d.id}" aria-label="Remove ${esc(d.filename)}">${icon("trash")}</button></div>`).join("")
    || `<p class="muted">No documents yet.</p>`;
  const list = (arr, fn) => (arr && arr.length ? arr.map(fn).join("") : `<p class="muted small">Nothing found in the documents.</p>`);
  $("#brain-view").innerHTML = `
    <div class="card tint-blue stack"><h2>What Aria knows</h2><p>${esc(brain.summary || "Upload a PDF to teach Aria about your business.")}</p></div>
    <div class="card stack"><h3>Things she can sell</h3>${list(brain.services, (s) => `
      <div class="item"><div class="grow"><b>${esc(s.name)}</b><div class="muted small">${esc(s.description)}</div></div>${s.starting_price ? `<span class="pill yellow">from ${esc(s.starting_price)}</span>` : ""}</div>`)}</div>
    <div class="card stack"><h3>Answers to worries</h3>${list(brain.objection_answers, (o) => `<div><b>“${esc(o.objection)}”</b><div class="muted small">${esc(o.answer)}</div></div>`)}</div>
    <div class="card stack"><h3>Price rules</h3>${list(brain.pricing_rules, (p) => `<div class="small">• ${esc(p)}</div>`)}</div>
    <div class="card stack"><h3>Best customers</h3><div class="chips">${(brain.ideal_customers || []).map((c) => `<span class="chip">${esc(c)}</span>`).join("") || `<span class="muted small">Not found</span>`}</div></div>
    <div class="card tint-yellow stack"><h3>Aria's rules</h3>${list(brain.guardrails, (g) => `<div class="small">• ${esc(g)}</div>`)}</div>
    <details class="card"><summary>Edit what Aria knows (advanced)</summary>
      <textarea id="brain-json" rows="14" style="margin-top:12px;font-family:monospace;font-size:13px">${esc(JSON.stringify(brain, null, 2))}</textarea>
      <div class="row" style="margin-top:10px"><button class="btn blue small" id="save-brain">Save</button><button class="btn small" id="rebuild-brain">Re-read documents</button></div>
    </details>`;
  fillServiceSelect();
}

async function uploadFiles(files) {
  if (!files.length) return;
  const fd = new FormData();
  [...files].forEach((f) => fd.append("files", f));
  toast("Aria is reading…");
  try {
    const r = await api("/api/documents", { method: "POST", body: fd });
    r.errors.forEach((e) => toast(`${e.filename}: ${e.error}`, 5000));
    if (r.added.length) toast(`Learned from ${r.added.length} document(s)!`);
  } catch (e) { toast(e.message); }
  refreshBrain();
}

function fillServiceSelect() {
  const names = (state.brain?.services || []).map((s) => s.name);
  $("#lf-service").innerHTML = `<option value="">Let Aria choose</option>` + names.map((n) => `<option>${esc(n)}</option>`).join("");
}

// ---------------- leads ----------------
async function refreshLeads() {
  state.leads = await api("/api/leads");
  renderLeadPicker();
  const counts = {};
  state.leads.forEach((l) => (counts[l.status] = (counts[l.status] || 0) + 1));
  $("#pipeline-chips").innerHTML = Object.entries(counts).map(([k, v]) => `<span class="pill ${STATUS_PILL[k] || ""}">${STATUS_TEXT[k] || k}: ${v}</span>`).join("");
  $("#lead-list").innerHTML = state.leads.map((l) => `
    <div class="item">
      <div class="grow"><b>${esc(l.name)}</b> ${l.company ? `<span class="muted">· ${esc(l.company)}</span>` : ""}
        <div class="muted small">${esc(l.phone)} ${l.service ? "· " + esc(l.service) : ""}</div></div>
      <span class="pill ${STATUS_PILL[l.status] || ""}">${STATUS_TEXT[l.status] || esc(l.status)}</span>
      ${l.score ? `<span class="pill grey">Score ${l.score}</span>` : ""}
      ${l.dnc ? `<span class="pill coral">Do not call</span>` : `<button class="btn green small" data-call-lead="${l.id}">${icon("phone")}Call</button>`}
      <button class="btn ghost small" data-del-lead="${l.id}" aria-label="Delete ${esc(l.name)}">${icon("trash")}</button>
    </div>`).join("") || `<p class="muted">No customers yet. Add one on the right.</p>`;
}

// ---------------- meetings ----------------
const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

async function refreshMeetings() {
  const [meetings, followups, settings, slots] = await Promise.all([api("/api/meetings"), api("/api/followups"), api("/api/settings"), api("/api/slots")]);
  const upcoming = meetings.filter((m) => m.status === "scheduled");
  $("#meeting-list").innerHTML = upcoming.map((m) => {
    const d = new Date(m.start_at);
    return `<div class="item">
      <div class="datebox"><span>${d.toLocaleDateString("en-IN", { weekday: "short" }).toUpperCase()}</span><b>${d.getDate()}</b></div>
      <div class="grow"><b>${esc(m.lead_company || m.lead_name)}</b><div class="muted small">${esc(m.label)} · ${esc(m.topic)}</div></div>
      <a class="btn small" href="/api/meetings/${m.id}.ics" aria-label="Add to calendar">${icon("down")}</a>
      <button class="btn green small" data-meet-done="${m.id}">Done</button>
      <button class="btn ghost small" data-meet-cancel="${m.id}">Cancel</button></div>`;
  }).join("") || `<p class="muted">No meetings yet. Play a demo call to book one!</p>`;

  const drafts = followups.filter((f) => f.status === "draft");
  $("#followup-list").innerHTML = drafts.map((f) => `
    <div class="item" style="flex-direction:column;align-items:stretch">
      <b>To ${esc(f.lead_name)} on WhatsApp</b>
      <textarea rows="4" data-fu-body="${f.id}" aria-label="Message to ${esc(f.lead_name)}">${esc(f.body)}</textarea>
      <div class="row"><button class="btn green small" data-fu-send="${f.id}" data-phone="${esc(f.lead_phone)}">${icon("msg")}Send on WhatsApp</button>
      <button class="btn ghost small" data-fu-skip="${f.id}">Skip</button></div></div>`).join("") || `<p class="muted">Nothing waiting. Nice!</p>`;

  const av = settings.availability;
  $("#avail-days").innerHTML = DAY_NAMES.map((n, i) => `<label class="chip check"><input type="checkbox" data-day="${i}" ${av.days.includes(i) ? "checked" : ""}>${n}</label>`).join("");
  $("#avail-times").value = av.times.join(", ");
  $("#avail-dur").value = av.duration_min;
  $("#slot-list").innerHTML = slots.map((s) => `<span class="chip">${esc(s.label)}</span>`).join("") || `<span class="muted small">No free times</span>`;
}

// ---------------- results ----------------
async function refreshStats() {
  const [s, calls] = await Promise.all([api("/api/stats"), api("/api/calls")]);
  const tile = (v, label, cls = "") => `<div class="tile ${cls}"><b>${v}</b><span>${label}</span></div>`;
  $("#tiles").innerHTML = tile(s.calls, "Calls made") + tile(s.connected, "People talked") + tile(s.interested, "Interested")
    + tile(s.meetings, "Meetings booked") + tile(s.conversion + "%", "Calls → meetings") + tile("₹" + s.cost, "Phone cost");
  const total = Math.max(1, ...Object.values(s.pipeline));
  $("#pipeline-bars").innerHTML = ["new", "contacted", "interested", "meeting", "won", "lost"].map((k) => `
    <div><div class="row small" style="font-weight:800"><span class="grow">${STATUS_TEXT[k]}</span><span>${s.pipeline[k] || 0}</span></div>
    <div class="bar"><i style="width:${((s.pipeline[k] || 0) / total) * 100}%;background:${k === "lost" ? "var(--coral)" : k === "won" || k === "meeting" ? "var(--green)" : "var(--blue)"}"></i></div></div>`).join("");
  const maxO = Math.max(1, ...s.top_objections.map((o) => o[1]));
  $("#obj-bars").innerHTML = s.top_objections.map(([o, n]) => `
    <div><div class="row small" style="font-weight:800"><span class="grow">${esc(o)}</span><span>${n}</span></div><div class="bar"><i style="width:${(n / maxO) * 100}%;background:var(--coral)"></i></div></div>`).join("")
    || `<p class="muted">No worries recorded yet.</p>`;
  $("#call-rows").innerHTML = calls.filter((c) => c.status === "done").map((c) => `
    <tr><td><b>${esc(c.lead_name)}</b><div class="muted small">${esc(c.lead_company || "")}</div></td>
    <td class="small">${new Date(c.started_at).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })}<div class="muted">${c.mode === "phone" ? "Phone" : c.mode === "demo" ? "Demo" : "Browser"}</div></td>
    <td>${Math.floor(c.duration_sec / 60)}:${String(c.duration_sec % 60).padStart(2, "0")}</td>
    <td><span class="pill ${OUTCOME_PILL[c.outcome] || ""}">${OUTCOME_TEXT[c.outcome] || esc(c.outcome)}</span></td>
    <td class="small">${esc(c.summary)}<details><summary class="small">Conversation</summary>${c.transcript.map((m) => `<div class="small"><b>${m.role === "agent" ? "Aria" : "Customer"}:</b> ${esc(m.text)}</div>`).join("")}</details></td>
    <td>₹${c.cost}</td></tr>`).join("") || `<tr><td colspan="6" class="muted">No calls yet.</td></tr>`;
  calcCost();
}

function calcCost() {
  const n = (id) => parseFloat($(id).value) || 0;
  const minutes = n("#cc-calls") * (n("#cc-ans") / 100) * n("#cc-min") * n("#cc-days");
  const usage = minutes * n("#cc-rate");
  const total = usage + 200 + 1000;
  $("#cc-out").textContent = "₹" + Math.round(total).toLocaleString("en-IN");
  $("#cc-detail").textContent = `${Math.round(minutes).toLocaleString("en-IN")} talk minutes = ₹${Math.round(usage).toLocaleString("en-IN")}, plus ₹200 phone number and ₹1,000 server. Estimate before GST.`;
}

// ---------------- settings ----------------
async function refreshSettings() {
  const [s, dnc] = await Promise.all([api("/api/settings"), api("/api/dnc")]);
  $("#st-company").value = s.company_name;
  $("#st-agent").value = s.agent_name;
  $("#st-lang").value = s.default_language;
  $("#st-start").value = s.call_start_hour;
  $("#st-end").value = s.call_end_hour;
  $("#st-rate").value = s.rate_per_min;
  const i = state.status.integrations;
  const items = [
    [i.groq, "Groq AI brain", "GROQ_API_KEY: smarter replies (free tier)"],
    [i.sarvam, "Sarvam voice", "SARVAM_API_KEY: natural Hindi / Hinglish voice"],
    i.phone_provider === "elevenlabs"
      ? [i.elevenlabs && i.twilio, "ElevenLabs phone calls", "ELEVENLABS_API_KEY, ELEVENLABS_AGENT_ID, TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER" + (state.status.hosted ? ", CALL_PASSWORD" : "")]
      : i.phone_provider === "twilio"
      ? [i.twilio, "Twilio phone line", "TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER"]
      : [i.plivo, "Phone line (Twilio or Plivo)", "TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER, or PLIVO_AUTH_ID, PLIVO_AUTH_TOKEN, PLIVO_FROM_NUMBER"],
    [i.public_url, "Public address", "PUBLIC_URL: so the phone company can reach this app"],
  ];
  $("#integrations").innerHTML = items.map(([ok, name, hint]) => `<li><span class="tick ${ok ? "" : "no"}" aria-hidden="true">${ok ? "✓" : "–"}</span><div><div>${name}</div><div class="muted small" style="font-weight:600">${hint}</div></div></li>`).join("");
  $("#dnc-list").innerHTML = dnc.map((d) => `<div class="item"><div class="grow"><b>${esc(d.phone)}</b><div class="muted small">${esc(d.reason)}</div></div>
    <button class="btn ghost small" data-del-dnc="${esc(d.phone)}" aria-label="Remove ${esc(d.phone)}">${icon("trash")}</button></div>`).join("") || `<p class="muted">Empty.</p>`;
}

// ---------------- status / tabs ----------------
async function refreshStatus() {
  state.status = await api("/api/status");
  const demo = state.status.demo;
  $("#demo-switch").setAttribute("aria-checked", String(demo));
  if (state.status.hosted) $("#demo-banner div").textContent = state.status.online_calls
    ? "This is the online version: sample data, and real phone calls to customers you add (needs the call password). Data resets now and then."
    : "This is the online demo: sample data and a pretend phone line. Download the app to use your own data and real calls.";
  $("#demo-banner").classList.toggle("hidden", !demo);
  const pill = $("#brain-pill");
  pill.textContent = state.status.ai_brain === "groq" ? "AI brain: Groq" : "AI brain: offline";
  pill.className = "pill " + (state.status.ai_brain === "groq" ? "green" : "grey");
  $("#phone-hint").textContent = state.status.online_calls ? "Real call (password)" : state.status.hosted && state.status.integrations.phone_provider === "elevenlabs" ? "Pretend line (setup: hover)" : demo ? "Pretend phone line" : state.status.phone_ready ? "Real phone line" : "Needs setup";
  $("#btn-phone").title = state.status.phone_reason || "";
  $(".brand-name").textContent = `${state.status.company_name} Sales Buddy`;
}

const REFRESH = { brain: refreshBrain, leads: refreshLeads, meetings: refreshMeetings, stats: refreshStats, settings: refreshSettings, call: refreshLeads };

function showTab(name) {
  $$(".tab").forEach((t) => t.setAttribute("aria-selected", String(t.dataset.tab === name)));
  $$(".view").forEach((v) => v.classList.toggle("hidden", v.id !== "view-" + name));
  history.replaceState(null, "", "#" + name);
  REFRESH[name]?.().catch((e) => toast(e.message));
}

async function refreshAll() {
  await refreshStatus();
  await Promise.all([refreshLeads(), refreshBrain()]);
  const tab = location.hash.slice(1) || "call";
  showTab(REFRESH[tab] ? tab : "call");
}

// ---------------- events ----------------
function bind() {
  $$(".tab").forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("button, a");
    if (!b) return;
    const d = b.dataset;
    try {
      if (d.goto) showTab(d.goto);
      else if (d.callLead) { showTab("call"); $("#lead-select").value = d.callLead; onLeadChange(); }
      else if (d.delLead) { if (confirm("Delete this customer?")) { await api(`/api/leads/${d.delLead}`, { method: "DELETE" }); refreshLeads(); } }
      else if (d.delDoc) { await api(`/api/documents/${d.delDoc}`, { method: "DELETE" }); refreshBrain(); }
      else if (d.delDnc) { await api(`/api/dnc/${encodeURIComponent(d.delDnc)}`, { method: "DELETE" }); refreshSettings(); refreshLeads(); }
      else if (d.meetDone) { await api(`/api/meetings/${d.meetDone}`, { method: "PUT", json: { status: "done" } }); refreshMeetings(); }
      else if (d.meetCancel) { await api(`/api/meetings/${d.meetCancel}`, { method: "PUT", json: { status: "cancelled" } }); refreshMeetings(); }
      else if (d.fuSkip) { await api(`/api/followups/${d.fuSkip}`, { method: "PUT", json: { status: "skipped" } }); refreshMeetings(); }
      else if (d.fuSend) {
        const body = $(`[data-fu-body="${d.fuSend}"]`).value;
        await api(`/api/followups/${d.fuSend}`, { method: "PUT", json: { status: "sent", body } });
        if (!state.status.demo) window.open(`https://wa.me/${(d.phone || "").replace(/\D/g, "")}?text=${encodeURIComponent(body)}`, "_blank", "noopener");
        else toast("Demo mode: message marked as sent (WhatsApp not opened).");
        refreshMeetings();
      } else if (b.id === "save-brain") {
        await api("/api/brain", { method: "PUT", json: JSON.parse($("#brain-json").value) });
        toast("Saved!"); refreshBrain();
      } else if (b.id === "rebuild-brain") { await api("/api/brain/rebuild", { method: "POST" }); toast("Re-read!"); refreshBrain(); }
    } catch (err) { toast(err.message); }
  });

  $("#lead-select").addEventListener("change", onLeadChange);
  $("#btn-demo").addEventListener("click", () => startCall("demo"));
  $("#btn-talk").addEventListener("click", () => startCall("browser"));
  $("#btn-phone").addEventListener("click", () => startCall(state.status.demo && !state.status.online_calls ? "demo" : "phone"));
  $("#btn-end").addEventListener("click", endCall);
  const send = () => { const v = $("#say-input").value.trim(); $("#say-input").value = ""; if (v) { state.recognizer?.abort(); sendLine(v, state.stopToken); } };
  $("#btn-send").addEventListener("click", send);
  $("#say-input").addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
  $("#btn-mic").addEventListener("click", async () => {
    speechSynthesis?.cancel();
    if (state.recognizer) return state.recognizer.stop();
    aria("listening", "Listening… speak now");
    const heard = await listenOnce();
    $("#say-input").value = "";
    if (heard) sendLine(heard, state.stopToken);
  });
  $("#btn-sound").addEventListener("click", (e) => {
    state.sound = !state.sound;
    if (!state.sound) speechSynthesis?.cancel();
    e.currentTarget.setAttribute("aria-pressed", String(state.sound));
    $("#btn-sound span").textContent = state.sound ? "Sound on" : "Sound off";
  });

  $("#demo-switch").addEventListener("click", async () => {
    if (state.busy) return toast("Finish the call first.");
    const on = $("#demo-switch").getAttribute("aria-checked") !== "true";
    try {
      await api("/api/demo", { json: { on } });
    } catch (err) {
      return toast(err.message, 5000);  // e.g. the online version is demo only
    }
    resetInsights();
    aria(null, on ? "Demo mode on. Let's show off!" : "Real mode. Your own data now.");
    toast(on ? "Demo mode ON: sample data, nothing is dialled." : "Demo mode OFF: your real data.");
    await refreshAll();
  });

  const dz = $("#dropzone");
  ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("over"); }));
  dz.addEventListener("drop", (e) => uploadFiles(e.dataTransfer.files));
  $("#file-input").addEventListener("change", (e) => { uploadFiles(e.target.files); e.target.value = ""; });

  $("#ask-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = $("#ask-input").value.trim();
    if (!q) return;
    const r = await api(`/api/knowledge/ask?q=${encodeURIComponent(q)}`);
    const src = r.sources[0];
    $("#ask-answer").innerHTML = `<div class="msg agent" style="max-width:100%"><div class="who">Aria</div>${esc(r.answer || "I don't know that yet. My team would confirm it in the meeting.")}
      ${src && r.answer ? `<div class="muted small" style="margin-top:6px">Found in ${esc(src.filename)}, page ${src.page}</div>` : ""}</div>`;
  });

  $("#lead-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/leads", { json: {
        name: $("#lf-name").value, company: $("#lf-company").value, phone: $("#lf-phone").value, language: $("#lf-lang").value,
        service: $("#lf-service").value, business_info: $("#lf-info").value, consent: $("#lf-consent").checked,
      } });
      e.target.reset();
      toast("Customer saved!");
      refreshLeads();
    } catch (err) { toast(err.message); }
  });
  $("#csv-input").addEventListener("change", async (e) => {
    const fd = new FormData();
    fd.append("file", e.target.files[0]);
    e.target.value = "";
    try { const r = await api("/api/leads/import", { method: "POST", body: fd }); toast(`Added ${r.imported} customers`); refreshLeads(); } catch (err) { toast(err.message); }
  });

  $("#save-avail").addEventListener("click", async () => {
    const days = $$("[data-day]").filter((c) => c.checked).map((c) => +c.dataset.day);
    const times = $("#avail-times").value.split(",").map((t) => t.trim()).filter((t) => /^\d{1,2}:\d{2}$/.test(t));
    if (!days.length || !times.length) return toast("Pick at least one day and one time like 11:00");
    await api("/api/settings", { method: "PUT", json: { availability: { days, times, duration_min: +$("#avail-dur").value || 30 } } });
    toast("Saved!");
    refreshMeetings();
  });

  $("#settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await api("/api/settings", { method: "PUT", json: {
      company_name: $("#st-company").value, agent_name: $("#st-agent").value, default_language: $("#st-lang").value,
      call_start_hour: +$("#st-start").value, call_end_hour: +$("#st-end").value, rate_per_min: +$("#st-rate").value,
    } });
    toast("Saved!");
    refreshStatus();
  });
  $("#reset-demo").addEventListener("click", async () => {
    if (!confirm("Put all demo data back to the start?")) return;
    await api("/api/demo/reset", { method: "POST" });
    toast("Demo data is fresh again!");
    refreshAll();
  });
  $("#dnc-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await api("/api/dnc", { json: { phone: $("#dnc-input").value } });
    $("#dnc-input").value = "";
    refreshSettings();
    refreshLeads();
  });
  $$("#view-stats input, #view-stats select").forEach((el) => el.addEventListener("input", calcCost));
}

// ---------------- start ----------------
// Any failed request that no button handled still tells the user what went wrong.
window.addEventListener("unhandledrejection", (e) => {
  e.preventDefault();
  toast(e.reason?.message || "Something went wrong. Please try again.", 5000);
});
mountMascots();
bind();
if ("speechSynthesis" in window) speechSynthesis.onvoiceschanged = () => {};
refreshAll().catch((e) => toast("Can't reach the server: " + e.message, 6000));
