// Phase 6: vanilla JS client for the FastAPI endpoints. No framework, no build step.
// Everything user- or model-supplied goes through esc() before it touches innerHTML.

const $ = (s, root = document) => root.querySelector(s);
const state = { incidents: [], current: null, busy: false };

// ---------- helpers ----------
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// ---------- login ----------
function showLogin(message = "") {
  state.me = null;
  $("#login").hidden = false;
  $("#who").hidden = true;
  const err = $("#login-error");
  err.textContent = message; err.hidden = !message;
  $("#login-form").username.focus();
}

async function startApp(me) {
  state.me = me;
  $("#login").hidden = true;
  $("#who").hidden = !me.auth_enabled;
  $("#who-name").textContent = me.username;
  $("#who-role").textContent = me.role;
  $("#users-tab").hidden = !(me.auth_enabled && me.role === "admin");
  loadIncidents(); loadDocs(); loadAudit();
}

async function boot() {
  loadHealth();
  const res = await fetch("/api/auth/me").catch(() => null);
  if (res && res.ok) startApp(await res.json());
  else if (res && res.status === 401) showLogin();
  else toast("Can't reach the server. Is it running?", "error");
}

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.json);
  }
  let res;
  try {
    res = await fetch(path, { ...opts, headers });
  } catch {
    toast("Can't reach the server. Is it running?", "error");
    throw new Error("network");
  }
  if (res.status === 401 && !path.startsWith("/api/auth/login")) {
    showLogin("Your session ended. Please sign in again.");
    throw new Error("401");
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    toast(errorText(res.status, body), "error");
    throw new Error(String(res.status));
  }
  return res.json();
}

function errorText(status, body) {
  const d = body.detail;
  if (Array.isArray(d)) return d.map((e) => `${(e.loc || []).slice(-1)[0]}: ${e.msg}`).join("; ");
  return d || `Request failed (${status})`;
}

function toast(msg, kind = "") {
  const t = document.createElement("div");
  t.className = `toast ${kind}`;
  t.textContent = msg;
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), kind === "error" ? 6000 : 3500);
}

function timeAgo(iso) {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return new Date(iso).toLocaleDateString();
}

// Minimal, safe markdown for the answer format (headings, lists, bold, code).
function renderMarkdown(text) {
  const inline = (s) => esc(s)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/CONFIRM FIRST/g, '<span class="confirm">CONFIRM FIRST</span>')
    .replace(/\(external, verify before applying\)/gi, '<span class="external">external, verify before applying</span>');

  const out = [];
  let list = null;
  const close = () => { if (list) { out.push(`</${list}>`); list = null; } };

  for (const raw of String(text || "").split("\n")) {
    const line = raw.trim();
    if (!line) { close(); continue; }
    let m;
    if ((m = line.match(/^\*\*([^*]+)\*\*(?:\s*\([^)]*\))?:?$/)) || (m = line.match(/^#{1,4}\s+(.*)$/))) {
      close(); out.push(`<h3>${inline(m[1])}</h3>`);
    } else if ((m = line.match(/^\d+[.)]\s+(.*)$/))) {
      if (list !== "ol") { close(); out.push("<ol>"); list = "ol"; }
      out.push(`<li>${inline(m[1])}</li>`);
    } else if ((m = line.match(/^[-*•]\s+(.*)$/))) {
      if (list !== "ul") { close(); out.push("<ul>"); list = "ul"; }
      out.push(`<li>${inline(m[1])}</li>`);
    } else {
      close(); out.push(`<p>${inline(line)}</p>`);
    }
  }
  close();
  return out.join("");
}

// ---------- health ----------
async function loadHealth(deep = false) {
  const el = $("#health");
  el.className = "health";
  $(".label", el).textContent = deep ? "Checking all services…" : "Checking…";
  try {
    const h = await fetch(`/health${deep ? "?deep=true" : ""}`).then((r) => r.json());
    el.classList.add(h.status === "ok" ? "ok" : "degraded");
    $(".label", el).textContent = `${({ ollama: "Ollama", openai: "OpenAI", groq: "Groq" })[h.provider] || h.provider} · ${h.status}`;
    el.title = Object.entries(h.checks)
      .map(([k, v]) => `${v.ok ? "✓" : "✗"} ${k}${v.error ? ": " + v.error : ""}${v.vectors !== undefined ? ` (${v.vectors} vectors)` : ""}`)
      .join("\n") + "\n\nClick to run a deep check";
    if (deep) toast(h.status === "ok" ? "All services reachable" : "Some services are failing; hover for details", h.status === "ok" ? "ok" : "error");
  } catch {
    el.classList.add("down");
    $(".label", el).textContent = "Server down";
  }
}

// ---------- incidents ----------
async function loadIncidents() {
  const status = $("#incident-filter").value;
  state.incidents = await api(`/api/incidents${status ? `?status=${status}` : ""}`);
  renderIncidents();
}

function renderIncidents() {
  const ul = $("#incident-list");
  if (!state.incidents.length) {
    ul.innerHTML = '<li class="empty-note">No incidents yet.</li>';
    return;
  }
  ul.innerHTML = state.incidents.map((i) => `
    <li data-id="${esc(i.id)}" class="${i.id === state.current?.id ? "active" : ""}">
      <span class="sev ${esc(i.severity)}">${esc(i.severity)}</span>
      <span class="pill ${esc(i.status)}">${esc(i.status)}</span>
      <span class="title">${esc(i.title)}</span>
      <span class="meta">${esc(i.id)}${i.service ? " · " + esc(i.service) : ""} · ${timeAgo(i.created_at)}</span>
    </li>`).join("");
}

async function selectIncident(id) {
  const inc = await api(`/api/incidents/${encodeURIComponent(id)}`);
  state.current = inc;
  $("#chat-empty").hidden = true;
  $("#chat-main").hidden = false;
  $("#chat-id").textContent = inc.id + (inc.service ? ` · ${inc.service}` : "");
  $("#chat-title").textContent = inc.title;
  $("#chat-status").value = inc.status;
  $("#chat-severity").value = inc.severity;
  renderIncidents();

  const history = await api(`/api/chat/${encodeURIComponent(id)}/history`);
  $("#messages").innerHTML = "";
  history.forEach((m) => addMessage(m.role === "human" ? "human" : "ai", m.content,
    m.audit_id ? { audit_id: m.audit_id } : null, m.rating));
  renderSuggestions(history.length === 0);
  $("#ask textarea").focus();
  if ($("#audit-this").checked) loadAudit();
}

async function patchIncident(changes) {
  if (!state.current) return;
  const inc = await api(`/api/incidents/${encodeURIComponent(state.current.id)}`, { method: "PATCH", json: changes });
  state.current = inc;
  toast(`Incident ${inc.id} updated`, "ok");
  await loadIncidents();
  loadAudit();
}

// ---------- chat ----------
function addMessage(role, text, meta = null, rating = null) {
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  if (role === "human") {
    div.textContent = text;
  } else {
    if (meta?.status === "degraded") div.classList.add("degraded");
    div.innerHTML = `<div class="md">${renderMarkdown(text)}</div>`;
    if (meta?.sources || meta?.route_trace) div.appendChild(answerFooter(meta));
    if (meta?.audit_id) div.appendChild(feedbackBar(meta.audit_id, rating));
  }
  $("#messages").appendChild(div);
  div.scrollIntoView({ block: "end" });
  return div;
}

function answerFooter(r) {
  const foot = document.createElement("div");
  foot.className = "msg-foot";

  const seen = new Set();
  const chips = (r.sources || []).filter((s) => {
    const key = s.source || s.title;
    if (seen.has(key)) return false;
    seen.add(key); return true;
  }).map((s) => {
    const isWeb = s.doc_type === "web";
    const label = esc(s.title || s.source);
    const tip = esc(isWeb ? s.source : `${s.doc_type || "doc"}${s.service ? " · " + s.service : ""}`);
    return isWeb && /^https?:\/\//.test(s.source || "")
      ? `<a class="chip web" href="${esc(s.source)}" target="_blank" rel="noopener noreferrer" title="${tip}">🌐 ${label}</a>`
      : `<span class="chip" title="${tip}">📘 ${label}</span>`;
  });

  const status = r.status ? `<span class="pill ${esc(r.status)}">${esc(r.status)}</span>` : "";
  foot.innerHTML = `
    <div class="chips">${status}<span class="label">Sources:</span>${chips.join("") || '<span class="muted">none</span>'}</div>
    ${r.web_used ? '<div class="muted">Your runbooks did not cover this, so web results were used. Verify external steps before applying.</div>' : ""}
    <details>
      <summary>How I got this</summary>
      <div class="trace">${(r.route_trace || []).map(traceStep).join("")}</div>
      ${graderTable(r.grader_scores || {})}
    </details>`;
  return foot;
}

// ---------- answer feedback ----------
function feedbackBar(auditId, rating) {
  const bar = document.createElement("div");
  bar.className = "feedback";
  bar.innerHTML = `
    <span class="muted">Was this helpful?</span>
    <button type="button" class="fb up" data-rating="up" title="Helpful" aria-label="Helpful">👍</button>
    <button type="button" class="fb down" data-rating="down" title="Not helpful" aria-label="Not helpful">👎</button>
    <span class="fb-note muted"></span>
    <form class="fb-comment" hidden>
      <textarea rows="2" maxlength="1000" placeholder="What was wrong or missing? (optional, helps improve the runbooks and prompts)"></textarea>
      <div class="row"><button type="submit" class="primary">Send</button><button type="button" class="skip">Skip</button></div>
    </form>`;
  const note = $(".fb-note", bar), form = $(".fb-comment", bar);
  const mark = (r) => bar.querySelectorAll(".fb").forEach((b) => b.classList.toggle("active", b.dataset.rating === r));
  const send = async (r, comment = null, keepOpen = false) => {
    await api("/api/feedback", { method: "POST", json: { audit_id: auditId, rating: r, comment } });
    mark(r);
    if (!keepOpen) { note.textContent = "Thanks, saved."; form.hidden = true; }
    if (!$("#tab-feedback").hidden) loadFeedback();
  };
  mark(rating);
  if (rating) note.textContent = "You rated this.";
  bar.querySelectorAll(".fb").forEach((b) => b.addEventListener("click", async () => {
    if (b.dataset.rating === "up") return send("up");
    mark("down"); note.textContent = "Saved. Tell us what was wrong?";
    form.hidden = false; $("textarea", form).focus();
    await send("down", null, true);             // record the vote right away
  }));
  form.addEventListener("submit", (e) => { e.preventDefault(); send("down", $("textarea", form).value.trim() || null); });
  $(".skip", form).addEventListener("click", () => { form.hidden = true; note.textContent = "Thanks, saved."; });
  return bar;
}

async function loadFeedback() {
  const filter = $("#feedback-filter").value;
  const data = await api(`/api/feedback?limit=100${filter ? "&rating=" + filter : ""}`).catch(() => null);
  if (!data) return;
  const total = data.up + data.down;
  $("#feedback-summary").innerHTML = total
    ? `<strong>${Math.round(data.helpful_rate * 100)}%</strong> helpful <span class="muted">(${data.up} 👍 · ${data.down} 👎)</span>`
    : '<span class="muted">No ratings yet. Rate answers with 👍 or 👎 under each answer.</span>';
  $("#feedback-list").innerHTML = data.items.map((f) => `
    <details class="audit-row fb-row">
      <summary>
        <span>${f.rating === "up" ? "👍" : "👎"}</span>
        <span class="act">${esc(f.question || "")}</span>
      </summary>
      <div class="meta">${esc(f.user)} · ${timeAgo(f.ts)} · <a href="#" data-incident="${esc(f.incident_id)}">${esc(f.incident_id)}</a>${f.web_used ? " · web" : ""} · ${esc(f.status)}</div>
      ${f.comment ? `<div class="q">“${esc(f.comment)}”</div>` : ""}
      <div class="md small-md">${renderMarkdown(f.answer || "")}</div>
      <div class="meta">Sources: ${esc(f.sources.map((s) => s.title || s.source).join(", ") || "none")}</div>
    </details>`).join("") || (total ? '<div class="muted">Nothing matches this filter.</div>' : "");
}

function traceStep(step) {
  const cls = { transform_query: "loop", web_search: "web", finalize: "end", give_up: "give" }[step] || "";
  return `<span class="${cls}">${esc(step)}</span>`;
}

function graderTable(g) {
  const rows = [];
  if (g.relevant_docs !== undefined) rows.push(["Relevant docs", g.relevant_docs]);
  (g.answer_checks || []).forEach((c, i) => rows.push([`Draft ${i + 1}`, `${c.grounded ? "grounded" : "not grounded"}, ${c.useful ? "useful" : "not useful"}`]));
  if (!rows.length) return "";
  return `<div class="kv">${rows.map(([k, v]) => `<span>${esc(k)}</span><span>${esc(v)}</span>`).join("")}</div>`;
}

function renderSuggestions(isNew) {
  const box = $("#suggestions");
  const service = state.current?.service ? ` on ${state.current.service}` : "";
  const items = isNew
    ? [`${state.current?.title || "Describe the symptoms"}`, `What should I check first${service}?`]
    : ["What if that doesn't help?", "How do I confirm the root cause?", "Who do I escalate to?"];
  box.innerHTML = items.map((t) => `<button type="button">${esc(t)}</button>`).join("");
}

// Read a server-sent-events response body and call onEvent(name, data) for each event.
async function readSSE(res, onEvent) {
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      let event = "message", data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      if (data) onEvent(event, JSON.parse(data));
    }
  }
}

// A live answer bubble: progress steps on top, the draft typing out underneath.
function liveAnswer() {
  const div = document.createElement("div");
  div.className = "msg ai live";
  div.innerHTML = `
    <div class="live-head"><span class="spinner"></span><span class="live-label">Starting…</span><b class="live-time">0s</b></div>
    <ol class="steps"></ol>
    <div class="md draft"></div>`;
  $("#messages").appendChild(div);
  div.scrollIntoView({ block: "end" });

  const started = Date.now();
  const timer = setInterval(() => { $(".live-time", div).textContent = `${Math.round((Date.now() - started) / 1000)}s`; }, 1000);
  let draft = "", drafts = 0, needNewDraft = true, frame = 0;

  const paint = () => {
    frame = 0;
    $(".draft", div).innerHTML = renderMarkdown(draft) + '<span class="caret"></span>';
    const box = $("#messages");
    if (box.scrollHeight - box.scrollTop - box.clientHeight < 120) div.scrollIntoView({ block: "end" });
  };

  return {
    step(node, label) {
      const li = document.createElement("li");
      li.className = `step-${node}`;
      li.textContent = label;
      $(".steps", div).appendChild(li);
      $(".live-label", div).textContent = label;
      if (node === "check_answer") needNewDraft = true;
    },
    token(text) {
      if (needNewDraft) {        // first token of a new draft: start fresh
        drafts += 1;
        needNewDraft = false;
        draft = "";
        $(".live-label", div).textContent = drafts === 1 ? "Writing the answer…" : `Draft ${drafts - 1} didn't pass the checks, writing a stricter one…`;
      }
      draft += text;
      if (!frame) frame = requestAnimationFrame(paint);   // repaint at most once per frame
    },
    finish() { clearInterval(timer); if (frame) cancelAnimationFrame(frame); div.remove(); },
  };
}

async function ask(message) {
  if (!state.current || state.busy || !message.trim()) return;
  state.busy = true;
  const form = $("#ask");
  form.querySelector("button").disabled = true;
  $("#suggestions").innerHTML = "";
  addMessage("human", message.trim());
  const live = liveAnswer();

  try {
    const res = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ incident_id: state.current.id, message: message.trim() }),
    });
    if (res.status === 401) { live.finish(); showLogin("Your session ended. Please sign in again."); return; }
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(errorText(res.status, body));
    }
    let final = null, failure = null;
    await readSSE(res, (event, data) => {
      if (event === "step") live.step(data.node, data.label);
      else if (event === "token") live.token(data.text);
      else if (event === "done") final = data;
      else if (event === "error") failure = data.detail;
    });
    if (failure) throw new Error(failure);
    if (!final) throw new Error("The answer stream ended early");
    live.finish();
    addMessage("ai", final.answer, final);   // the checked answer replaces the live draft
    renderSuggestions(false);
  } catch (err) {
    live.finish();
    toast(err.message || "Request failed", "error");
    addMessage("ai", "**Request failed**\nThe copilot could not answer. Check the health indicator (top right) and try again.", { status: "error" });
  } finally {
    state.busy = false;
    form.querySelector("button").disabled = false;
    $("#ask textarea").focus();
    loadAudit();
  }
}

// ---------- runbooks ----------
async function loadDocs() {
  const docs = await api("/api/documents");
  $("#doc-list").innerHTML = docs.length
    ? docs.map((d) => `
      <li><button class="del" type="button" data-doc="${esc(d.doc_id)}" data-name="${esc(d.filename)}" title="Remove from the index">✕</button>
      <div class="name">${esc(d.filename)}</div>
      <div class="meta">${esc(d.doc_type)} · ${esc(d.service || "general")} · ${esc(d.chunks)} chunk${d.chunks === 1 ? "" : "s"} · ${timeAgo(d.ingested_at)}</div></li>`).join("")
    : '<li class="muted">No documents indexed yet. Run <code>python scripts/seed_ingest.py</code> or upload one above.</li>';
}

function upload(form) {
  const file = form.file.files[0];
  if (!file) { toast("Choose a file first", "error"); return; }
  if (file.size > 10 * 1024 * 1024) { toast("File is larger than 10 MB", "error"); return; }

  const data = new FormData(form);
  if (!data.get("doc_type")) data.delete("doc_type");
  if (!data.get("service")) data.delete("service");

  const bar = $("#upload-progress");
  const btn = form.querySelector("button");
  bar.hidden = false; $("div", bar).style.width = "0%"; btn.disabled = true;

  // XHR (not fetch) so we can show upload progress.
  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/ingest");
  xhr.upload.onprogress = (e) => { if (e.lengthComputable) $("div", bar).style.width = `${(e.loaded / e.total) * 90}%`; };
  xhr.onload = () => {
    $("div", bar).style.width = "100%";
    let body = {};
    try { body = JSON.parse(xhr.responseText); } catch { /* ignore */ }
    if (xhr.status >= 200 && xhr.status < 300) {
      const msg = { ingested: `Indexed ${file.name} (${body.chunks} chunks)`, updated: `Updated ${file.name}: old vectors replaced`, duplicate: `${file.name} is already indexed` }[body.status] || `Upload: ${body.status}`;
      toast(msg, body.status === "duplicate" ? "" : "ok");
      form.reset(); $("#drop-label").innerHTML = "Drop a file or click to choose<br /><small>PDF, Markdown, TXT, DOCX · max 10 MB</small>";
      loadDocs();
    } else {
      toast(errorText(xhr.status, body), "error");
    }
    finishUpload();
  };
  xhr.onerror = () => { toast("Upload failed: server unreachable", "error"); finishUpload(); };
  xhr.send(data);

  function finishUpload() {
    btn.disabled = false;
    setTimeout(() => { bar.hidden = true; }, 600);
    loadAudit();
  }
}

$("#doc-list").addEventListener("click", async (e) => {
  const btn = e.target.closest("button.del");
  if (!btn || !confirm(`Remove ${btn.dataset.name} from the index? The copilot will stop citing it.`)) return;
  await api(`/api/documents/${encodeURIComponent(btn.dataset.doc)}`, { method: "DELETE" });
  toast(`Removed ${btn.dataset.name}`, "ok");
  loadDocs(); loadAudit();
});

// ---------- audit ----------
async function loadAudit() {
  const params = new URLSearchParams({ limit: "50" });
  if ($("#audit-action").value) params.set("action", $("#audit-action").value);
  if ($("#audit-status").value) params.set("status", $("#audit-status").value);
  if ($("#audit-this").checked && state.current) params.set("incident_id", state.current.id);
  const rows = await api(`/api/audit?${params}`).catch(() => []);
  $("#audit-list").innerHTML = rows.length ? rows.map(auditRow).join("") : '<div class="muted">No audit entries match.</div>';
}

function auditRow(r) {
  const t = new Date(r.ts);
  const detail = {
    user: r.user, incident: r.incident_id, web_used: !!r.web_used,
    rewritten_queries: r.rewritten_queries, docs: r.doc_ids, route: r.route_trace,
    graders: r.grader_scores, error: r.error,
  };
  Object.keys(detail).forEach((k) => (detail[k] == null || (Array.isArray(detail[k]) && !detail[k].length)) && delete detail[k]);
  return `
    <details class="audit-row">
      <summary>
        <span class="time">${t.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</span>
        <span class="act">${esc(r.action)}</span>
        <span class="pill ${esc(r.status)}">${esc(r.status)}</span>
        <span class="ms">${r.latency_ms != null ? (r.latency_ms / 1000).toFixed(1) + "s" : ""}</span>
      </summary>
      ${r.question ? `<div class="q">${esc(r.question)}</div>` : ""}
      <pre>${esc(JSON.stringify(detail, null, 2))}</pre>
    </details>`;
}

// ---------- wiring ----------
$("#incident-list").addEventListener("click", (e) => {
  const li = e.target.closest("li[data-id]");
  if (li) selectIncident(li.dataset.id);
});
$("#incident-filter").addEventListener("change", loadIncidents);

$("#new-incident").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = Object.fromEntries(new FormData(e.target));
  if (!body.service) delete body.service;
  const inc = await api("/api/incidents", { method: "POST", json: body });
  e.target.reset();
  $("#incident-filter").value = "";
  await loadIncidents();
  await selectIncident(inc.id);
  toast(`Created ${inc.id}`, "ok");
});

$("#chat-status").addEventListener("change", (e) => patchIncident({ status: e.target.value }));
$("#chat-severity").addEventListener("change", (e) => patchIncident({ severity: e.target.value }));

$("#ask").addEventListener("submit", (e) => {
  e.preventDefault();
  const ta = e.target.message;
  const msg = ta.value;
  ta.value = "";
  ask(msg);
});
$("#ask textarea").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#ask").requestSubmit(); }
});
$("#suggestions").addEventListener("click", (e) => {
  if (e.target.tagName === "BUTTON") ask(e.target.textContent);
});

$("#upload").addEventListener("submit", (e) => { e.preventDefault(); upload(e.target); });
const drop = $("#drop");
drop.querySelector("input").addEventListener("change", (e) => {
  const f = e.target.files[0];
  if (f) $("#drop-label").textContent = `${f.name} (${Math.ceil(f.size / 1024)} KB)`;
});
["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => {
  const input = drop.querySelector("input");
  input.files = e.dataTransfer.files;
  input.dispatchEvent(new Event("change"));
});

document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t === tab));
  $("#tab-runbooks").hidden = tab.dataset.tab !== "runbooks";
  $("#tab-audit").hidden = tab.dataset.tab !== "audit";
  $("#tab-users").hidden = tab.dataset.tab !== "users";
  $("#tab-feedback").hidden = tab.dataset.tab !== "feedback";
  if (tab.dataset.tab === "feedback") loadFeedback();
  if (tab.dataset.tab === "audit") loadAudit();
  if (tab.dataset.tab === "users") loadUsers();
}));
["#audit-action", "#audit-status", "#audit-this"].forEach((s) => $(s).addEventListener("change", loadAudit));

$("#health").addEventListener("click", () => loadHealth(true));

$("#feedback-filter").addEventListener("change", loadFeedback);
$("#feedback-list").addEventListener("click", (e) => {
  const a = e.target.closest("[data-incident]");
  if (a) { e.preventDefault(); selectIncident(a.dataset.incident); }
});

// ---------- users (admins) ----------
async function loadUsers() {
  const users = await api("/api/users");
  $("#user-list").innerHTML = users.map((u) => `
    <li><div class="name">${esc(u.username)} <span class="pill ${u.role === "admin" ? "mitigated" : ""}">${esc(u.role)}</span></div>
    <div class="meta">last sign-in: ${u.last_login ? timeAgo(u.last_login) : "never"}</div></li>`).join("");
}

$("#new-user").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = Object.fromEntries(new FormData(e.target));
  const u = await api("/api/users", { method: "POST", json: body });
  toast(`Added ${u.role} ${u.username}. Share the temporary password privately.`, "ok");
  e.target.reset(); loadUsers();
});

$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  const btn = f.querySelector("button"); btn.disabled = true;
  try {
    const res = await fetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: f.username.value, password: f.password.value }) });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) { showLogin(errorText(res.status, body)); f.password.value = ""; f.password.focus(); return; }
    f.reset();
    startApp(body);
  } catch {
    showLogin("Can't reach the server.");
  } finally { btn.disabled = false; }
});

$("#logout").addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST" });
  state.current = null;
  $("#chat-main").hidden = true; $("#chat-empty").hidden = false;
  showLogin();
});

$("#change-password").addEventListener("click", async () => {
  const pw = prompt("New password (10+ characters):");
  if (!pw) return;
  if (pw !== prompt("Repeat the new password:")) { toast("Passwords don't match", "error"); return; }
  await api("/api/auth/password", { method: "POST", json: { password: pw } });
  toast("Password changed. You were signed out everywhere else.", "ok");
});

boot();
setInterval(loadHealth, 30000);
