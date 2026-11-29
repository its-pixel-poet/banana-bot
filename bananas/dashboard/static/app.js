// Bananas dashboard. Preact + htm, no build step: the files are served as they are from this PC.
import { h, render } from "./vendor/preact.js";
import { useState, useEffect, useMemo, useRef, useCallback } from "./vendor/hooks.js";
import htm from "./vendor/htm.js";

const html = htm.bind(h);

// ====================================================================== helpers
async function api(path, { method = "GET", body } = {}) {
  const opts = { method, headers: { Accept: "application/json" } };
  if (method !== "GET") {
    opts.headers["Content-Type"] = "application/json";
    opts.headers["X-Bananas"] = "1";
    opts.body = JSON.stringify(body || {});
  }
  const res = await fetch(path, opts);
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).error || msg; } catch { /* not JSON */ }
    throw new Error(msg);
  }
  return res.json();
}

const store = {
  get(k, d) { try { return localStorage.getItem(k) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
};

const dt = (s) => (s ? new Date(s) : null);
const fmtTime = (s) => dt(s)?.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) ?? "";
const fmtDate = (s) => dt(s)?.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short", year: "numeric" }) ?? "";
const fmtDay = (s) => dt(s)?.toLocaleDateString([], { day: "numeric", month: "short" }) ?? "";

function minutesBetween(a, b) {
  if (!a || !b) return null;
  return Math.max(0, Math.round((dt(b) - dt(a)) / 60000));
}
function fmtDuration(mins) {
  if (mins == null) return "";
  if (mins < 1) return "under a minute";
  if (mins < 60) return `${mins} min`;
  return `${Math.floor(mins / 60)} h ${mins % 60 ? `${mins % 60} min` : ""}`.trim();
}
function meetingTitle(m) {
  return m.title || (m.channel ? `Meeting in ${m.channel}` : "Untitled meeting");
}
function dayGroup(s) {
  const d = dt(s);
  if (!d) return "Earlier";
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const that = new Date(d); that.setHours(0, 0, 0, 0);
  const days = Math.round((today - that) / 86400000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 7) return "This week";
  if (days < 14) return "Last week";
  return d.toLocaleDateString([], { month: "long", year: "numeric" });
}
function hue(name) {
  let x = 0;
  for (const c of name || "?") x = (x * 31 + c.charCodeAt(0)) >>> 0;
  return [12, 32, 150, 190, 215, 255, 285, 325, 95, 170][x % 10];
}
function initials(name) {
  const parts = (name || "?").replace(/[^\p{L}\p{N} ]/gu, " ").trim().split(/\s+/);
  return ((parts[0]?.[0] || "?") + (parts.length > 1 ? parts[parts.length - 1][0] : parts[0]?.[1] || "")).toUpperCase();
}
const isBot = (name) => (name || "").toLowerCase() === "bananas";
const norm = (s) => (s || "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

function highlight(text, terms, cls = "") {
  const ts = (terms || []).filter((t) => t && t.length > 0);
  if (!ts.length || !text) return text;
  const re = new RegExp(`(${ts.map(escapeRe).join("|")})`, "gi");
  return text.split(re).map((part, i) => (i % 2 ? html`<mark class=${cls}>${part}</mark>` : part));
}
function searchTerms(q) {
  return (q || "").toLowerCase().match(/[\p{L}\p{N}_]{2,}/gu) || [];
}

// ---------------------------------------------------------------- routing (#/m/12?line=40, #/actions, #/search?q=)
function parseHash() {
  const raw = location.hash.replace(/^#/, "") || "/";
  const [path, qs] = raw.split("?");
  const params = new URLSearchParams(qs || "");
  const parts = path.split("/").filter(Boolean);
  if (parts[0] === "m" && parts[1]) return { page: "meeting", id: +parts[1], line: +params.get("line") || null, tab: params.get("tab") };
  if (parts[0] === "actions") return { page: "actions" };
  if (parts[0] === "tasks") return { page: "tasks", id: +parts[1] || null };
  if (parts[0] === "mind") return { page: "mind" };
  if (parts[0] === "search") return { page: "search", q: params.get("q") || "" };
  if (parts[0] === "kb") return { page: "kb", tab: params.get("tab"), source: +params.get("source") || null, meeting: +params.get("meeting") || null, area: params.get("area") || "" };
  return { page: "home" };
}
function useRoute() {
  const [route, setRoute] = useState(parseHash);
  useEffect(() => {
    const on = () => setRoute(parseHash());
    addEventListener("hashchange", on);
    return () => removeEventListener("hashchange", on);
  }, []);
  return route;
}
const go = (hash, replace = false) => {
  if (replace) { history.replaceState(null, "", hash); dispatchEvent(new HashChangeEvent("hashchange")); }
  else location.hash = hash;
};

function usePoll(fn, ms, deps) {
  useEffect(() => {
    let alive = true, timer;
    const tick = async () => {
      try { await fn(() => alive); } catch { /* keep polling */ }
      if (alive && ms) timer = setTimeout(tick, document.hidden ? ms * 3 : ms);
    };
    tick();
    return () => { alive = false; clearTimeout(timer); };
  }, deps);
}

// ---------------------------------------------------------------- icons (simple strokes, 16px)
const I = {
  search: "M11 11l4 4M12.5 7a5.5 5.5 0 1 1-11 0 5.5 5.5 0 0 1 11 0Z",
  list: "M5 4h9M5 8h9M5 12h9M2 4h.01M2 8h.01M2 12h.01",
  check: "M2.5 8.5l3.5 3.5 7.5-8",
  download: "M8 2v8M4.5 7L8 10.5 11.5 7M2.5 13.5h11",
  copy: "M5.5 5.5h8v8h-8zM10.5 5.5v-3h-8v8h3",
  up: "M4 10l4-4 4 4",
  down: "M4 6l4 4 4-4",
  menu: "M2.5 4h11M2.5 8h11M2.5 12h11",
  sun: "M8 1.5v1.5M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1M3.4 12.6l1-1M11.6 4.4l1-1M10.8 8a2.8 2.8 0 1 1-5.6 0 2.8 2.8 0 0 1 5.6 0Z",
  moon: "M13.5 9.5A6 6 0 0 1 6.5 2.5a6 6 0 1 0 7 7Z",
  auto: "M8 14.5a6.5 6.5 0 1 1 0-13 6.5 6.5 0 0 1 0 13ZM8 1.5v13",
  x: "M4 4l8 8M12 4l-8 8",
  stop: "M4.5 4.5h7v7h-7z",
  pen: "M10.5 2.5l3 3L6 13H3v-3z",
  file: "M9 1.5H4a1 1 0 0 0-1 1v11a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1V5.5zM9 1.5v4h4",
  quote: "M3 9.5h3v3.5H3zM3 9.5C3 6 4.5 4.5 6.5 4M10 9.5h3v3.5h-3zM10 9.5c0-3.5 1.5-5 3.5-5.5",
  arrow: "M3 8h10M9 4l4 4-4 4",
  back: "M13 8H3M7 4L3 8l4 4",
  brain: "M8 8m-2 0a2 2 0 1 0 4 0a2 2 0 1 0-4 0M8 6V2M8 10v4M6.3 7L3 5M9.7 9L13 11M6.3 9L3 11M9.7 7L13 5",
  book: "M3 2.5h7.5a2 2 0 0 1 2 2v9H5a2 2 0 0 1-2-2zM3 11.5a2 2 0 0 1 2-2h7.5",
  trash: "M2.5 4h11M6 4V2.5h4V4M4 4l.7 9.5h6.6L12 4M6.8 6.5v4.5M9.2 6.5v4.5",
  spark: "M8 1.5v3M8 11.5v3M1.5 8h3M11.5 8h3M3.4 3.4l2.1 2.1M10.5 10.5l2.1 2.1M3.4 12.6l2.1-2.1M10.5 5.5l2.1-2.1",
};
const Icon = ({ name, size = 16 }) => html`<svg width=${size} height=${size} viewBox="0 0 16 16" fill="none"
  stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d=${I[name]} /></svg>`;

const Avatar = ({ name, lg }) => html`<span class=${`avatar ${isBot(name) ? "bot" : ""} ${lg ? "lg" : ""}`}
  style=${`--h:${hue(name)}`} title=${name}>${isBot(name) ? html`<img src="/static/logo.svg" alt="" />` : initials(name)}</span>`;

// ---------------------------------------------------------------- toast
let showToast = () => {};
function Toast() {
  const [msg, setMsg] = useState(null);
  useEffect(() => {
    let t;
    showToast = (m) => { setMsg(m); clearTimeout(t); t = setTimeout(() => setMsg(null), 2600); };
  }, []);
  return msg ? html`<div class="toast" role="status">${msg}</div>` : null;
}

function useOutside(ref, onOut) {
  useEffect(() => {
    const on = (e) => { if (ref.current && !ref.current.contains(e.target)) onOut(); };
    const key = (e) => e.key === "Escape" && onOut();
    document.addEventListener("pointerdown", on);
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("pointerdown", on); document.removeEventListener("keydown", key); };
  }, []);
}

// ====================================================================== top bar
function ThemeButton() {
  const order = ["system", "light", "dark"];
  const [theme, setTheme] = useState(store.get("bananas-theme", "system"));
  useEffect(() => {
    if (theme === "system") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", theme);
    store.set("bananas-theme", theme);
  }, [theme]);
  const next = order[(order.indexOf(theme) + 1) % 3];
  const icon = theme === "light" ? "sun" : theme === "dark" ? "moon" : "auto";
  return html`<button class="btn ghost icon" title=${`Theme: ${theme} (switch to ${next})`} aria-label="Switch theme"
    onClick=${() => setTheme(next)}><${Icon} name=${icon} /></button>`;
}

function TopBar({ route, status, onMenu, searchRef, setStatus }) {
  const [q, setQ] = useState(route.page === "search" ? route.q : "");
  useEffect(() => { if (route.page === "search") setQ(route.q); }, [route.page === "search" && route.q]);
  const timer = useRef();
  const onInput = (e) => {
    const v = e.target.value;
    setQ(v);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      if (v.trim()) go(`#/search?q=${encodeURIComponent(v)}`, route.page === "search");
      else if (route.page === "search") history.back();
    }, 180);
  };
  const toggle = async (e) => {
    const want = e.target.checked;
    try {
      const r = await api("/api/controls", { method: "POST", body: { post_live_transcript: want } });
      setStatus((s) => ({ ...s, controls: { ...s.controls, ...r } }));
      showToast(r.post_live_transcript ? "Live transcript will be posted in Discord" : "Live transcript paused in Discord");
    } catch (err) { showToast(err.message); }
  };
  return html`<header class="topbar">
    <button class="btn ghost icon menu-btn" aria-label="Meetings" onClick=${onMenu}><${Icon} name="menu" /></button>
    <a class="brand" href="#/"><img src="/static/logo.svg" alt="" /><span>Bananas</span></a>
    <label class="search">
      <span class="sr">Search all meetings</span>
      <${Icon} name="search" />
      <input ref=${searchRef} type="search" placeholder="Search transcripts and notes" value=${q} onInput=${onInput}
        onKeyDown=${(e) => { if (e.key === "Escape") { e.target.blur(); } if (e.key === "Enter" && q.trim()) go(`#/search?q=${encodeURIComponent(q)}`, route.page === "search"); }} />
      <kbd>/</kbd>
    </label>
    <div class="top-right">
      ${status?.live && html`<a class="chip live hide-sm" href=${`#/m/${status.live.id}`} title="A meeting is being transcribed">Live · ${status.live.channel}</a>`}
      ${status?.controls && html`<label class="switch hide-sm" title="Post each transcribed line in the Discord text channel during calls">
        <input type="checkbox" checked=${status.controls.post_live_transcript} onChange=${toggle} />Transcript in Discord</label>`}
      <${ThemeButton} />
    </div>
  </header>`;
}

// ====================================================================== sidebar
function Sidebar({ meetings, route, open, openCount, taskCount, onPick }) {
  const groups = useMemo(() => {
    const out = [];
    for (const m of meetings || []) {
      const g = m.live ? "Now" : dayGroup(m.started_at);
      if (!out.length || out[out.length - 1].name !== g) out.push({ name: g, items: [] });
      out[out.length - 1].items.push(m);
    }
    return out;
  }, [meetings]);
  const activeRef = useRef();
  useEffect(() => { activeRef.current?.scrollIntoView({ block: "nearest" }); }, [route.id]);
  return html`<aside class=${`sidebar ${open ? "open" : ""}`} aria-label="Meetings">
    <nav class="nav">
      <a href=${meetings?.length ? `#/m/${route.page === "meeting" ? route.id : meetings[0].id}` : "#/"}
        class=${route.page === "meeting" || route.page === "home" ? "on" : ""} onClick=${onPick}><${Icon} name="list" />Meetings</a>
      <a href="#/actions" class=${route.page === "actions" ? "on" : ""} onClick=${onPick}><${Icon} name="check" />Actions
        ${openCount != null && html`<span class="count">${openCount}</span>`}</a>
      <a href="#/tasks" class=${route.page === "tasks" ? "on" : ""} onClick=${onPick}><${Icon} name="spark" />Tasks
        ${taskCount > 0 && html`<span class="count">${taskCount}</span>`}</a>
      <a href="#/mind" class=${route.page === "mind" ? "on" : ""} onClick=${onPick}><${Icon} name="brain" />Mind map</a>
      <a href="#/kb" class=${route.page === "kb" ? "on" : ""} onClick=${onPick}><${Icon} name="book" />Knowledge</a>
    </nav>
    <div class="list">
      ${!meetings && [1, 2, 3, 4].map(() => html`<div style="padding:8px 10px"><div class="skeleton" style="width:80%"></div><div class="skeleton" style="width:50%;height:10px"></div></div>`)}
      ${meetings && !meetings.length && html`<p class="muted" style="padding:12px 10px">No meetings yet.</p>`}
      ${groups.map((g) => html`<div>
        <div class="group">${g.name}</div>
        ${g.items.map((m) => {
          const on = route.page === "meeting" && route.id === m.id;
          const mins = minutesBetween(m.started_at, m.ended_at || m.last_line_at);
          return html`<a ref=${on ? activeRef : null} class=${`mitem ${on ? "on" : ""}`} href=${`#/m/${m.id}`} onClick=${onPick}
            aria-current=${on ? "page" : null}>
            <div class="t">${meetingTitle(m)}</div>
            <div class="meta">
              ${m.live ? html`<span class="chip live">Live</span>` : html`<span>${fmtDay(m.started_at)}, ${fmtTime(m.started_at)}</span>`}
              ${mins != null && !m.live && html`<span class="dot"></span><span>${fmtDuration(mins)}</span>`}
              ${m.minutes_status === "pending" && html`<span class="chip warn">Minutes pending</span>`}
              ${m.minutes_status === "failed" && html`<span class="chip bad">Minutes failed</span>`}
              ${m.open_actions > 0 && html`<span class="dot"></span><span>${m.open_actions} open</span>`}
              <span class="grow"></span>
              <span class="avatars">${m.participants.slice(0, 4).map((p) => html`<${Avatar} name=${p} />`)}</span>
            </div>
          </a>`;
        })}
      </div>`)}
    </div>
  </aside>`;
}

// ====================================================================== meeting
function ExportMenu({ id }) {
  const [open, setOpen] = useState(false);
  const ref = useRef();
  useOutside(ref, () => setOpen(false));
  const copy = async () => {
    setOpen(false);
    try {
      const res = await fetch(`/api/meetings/${id}/export.md`);
      await navigator.clipboard.writeText(await res.text());
      showToast("Notes copied as Markdown");
    } catch { showToast("Couldn't copy. Use Download instead."); }
  };
  return html`<div class="menu" ref=${ref}>
    <button class="btn" aria-haspopup="menu" aria-expanded=${open} onClick=${() => setOpen(!open)}><${Icon} name="download" />Export</button>
    ${open && html`<div class="menu-pop" role="menu">
      <a role="menuitem" href=${`/api/meetings/${id}/export.md?download=1`} download onClick=${() => setOpen(false)}>
        <${Icon} name="file" /><span>Notes as Markdown<small>Summary, decisions, action items</small></span></a>
      <a role="menuitem" href=${`/api/meetings/${id}/export.md?download=1&transcript=1`} download onClick=${() => setOpen(false)}>
        <${Icon} name="file" /><span>Notes + full transcript<small>Everything, as one .md file</small></span></a>
      <button role="menuitem" onClick=${copy}><${Icon} name="copy" /><span>Copy notes<small>Paste into Docs, Notion, email</small></span></button>
    </div>`}
  </div>`;
}

function findLineForQuote(lines, quote) {
  const q = norm(quote);
  if (!q || !lines?.length) return null;
  const exact = lines.find((l) => norm(l.text).includes(q) || (q.length > 12 && q.includes(norm(l.text)) && norm(l.text).length > 12));
  if (exact) return exact.id;
  const words = new Set(q.split(" ").filter((w) => w.length > 2));
  let best = null, score = 0;
  for (const l of lines) {
    const s = norm(l.text).split(" ").filter((w) => words.has(w)).length;
    if (s > score) { score = s; best = l.id; }
  }
  return score >= Math.min(3, words.size) ? best : null;
}

function Notes({ m, lines, bot, onJump, onChange }) {
  const [busy, setBusy] = useState(false);
  const toggle = async (a) => {
    const status = a.status === "done" ? "open" : "done";
    onChange({ ...m, action_items: m.action_items.map((x) => (x.id === a.id ? { ...x, status } : x)) });
    try { await api(`/api/actions/${a.id}`, { method: "POST", body: { status } }); }
    catch (e) { showToast(e.message); onChange(m); }
  };
  const retry = async () => {
    setBusy(true);
    try { await api(`/api/meetings/${m.id}/minutes`, { method: "POST" }); showToast("Writing the minutes. This takes a minute or two."); }
    catch (e) { showToast(e.message); }
    setBusy(false);
  };
  const jump = (quote) => {
    const id = findLineForQuote(lines, quote);
    if (id) onJump(id); else showToast("Couldn't find that quote in the transcript");
  };
  const done = m.minutes_status === "done";
  return html`<div class="notes">
    ${m.live && html`<div class="banner info"><span class="pulse chip live">Live</span><span class="grow">This meeting is still going. Notes are written when it ends.</span></div>`}
    ${!m.live && m.minutes_status === "pending" && html`<div class="banner"><span class="grow">The minutes are waiting to be written${bot ? "" : ". Start Bananas to write them"}.</span>
      ${bot && html`<button class="btn sm" disabled=${busy} onClick=${retry}><${Icon} name="pen" />Write now</button>`}</div>`}
    ${!m.live && m.minutes_status === "failed" && html`<div class="banner bad"><span class="grow">Writing the minutes failed${bot ? "" : ". Start Bananas to try again"}.</span>
      ${bot && html`<button class="btn sm" disabled=${busy} onClick=${retry}><${Icon} name="pen" />Try again</button>`}</div>`}
    ${!m.live && (m.minutes_status === "none" || !m.minutes_status) && html`<div class="banner info"><span class="grow">No minutes for this meeting.</span></div>`}

    ${done && html`
      <div class="card tldr-card"><h3>Summary</h3><p class="tldr">${m.tldr || html`<span class="muted">No summary.</span>`}</p>
        ${m.tags?.length > 0 && html`<div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:12px">${m.tags.map((t) => html`<span class="chip tag">${t}</span>`)}</div>`}</div>

      <div class="card"><h3>Decisions <span class="n">${m.decisions.length}</span></h3>
        ${m.decisions.length ? html`<ul class="items">${m.decisions.map((d) => html`<li><span class="bullet"></span><div class="body-t">
          <div>${d.decision}</div>
          ${d.who && html`<div class="sub">${d.who}</div>`}
          ${d.quote && html`<span class="quote" role="button" tabindex="0" title="Show in transcript" onClick=${() => jump(d.quote)}
            onKeyDown=${(e) => e.key === "Enter" && jump(d.quote)}>“${d.quote}”</span>`}
        </div></li>`)}</ul>` : html`<p class="muted">No decisions recorded.</p>`}</div>

      <div class="card"><h3>Action items <span class="n">${m.action_items.filter((a) => a.status !== "done").length} open</span></h3>
        ${m.action_items.length ? html`<ul class="items">${m.action_items.map((a) => html`<li class=${a.status === "done" ? "done" : ""}>
          <input type="checkbox" class="check" checked=${a.status === "done"} onChange=${() => toggle(a)} aria-label=${`Mark "${a.task}" ${a.status === "done" ? "open" : "done"}`} />
          <div class="body-t"><div class="task">${a.task}</div>
            <div class="sub"><span class="owner">${a.owner || "No owner"}</span>${a.due && a.due !== "no date" && html`<span class="dot"></span><span>Due ${a.due}</span>`}</div></div>
        </li>`)}</ul>` : html`<p class="muted">No action items.</p>`}</div>

      ${m.open_questions.length > 0 && html`<div class="card"><h3>Open questions <span class="n">${m.open_questions.length}</span></h3>
        <ul class="items">${m.open_questions.map((q) => html`<li><span class="bullet" style="background:var(--text-3)"></span><div class="body-t">${q.question}</div></li>`)}</ul></div>`}

      ${m.bananas_take.length > 0 && html`<div class="card"><h3><img src="/static/logo.svg" alt="" width="16" height="16" />Bananas' take</h3>
        <ul class="items">${m.bananas_take.map((t) => html`<li><span class="bullet"></span><div class="body-t">${t}</div></li>`)}</ul></div>`}

      ${m.new_facts.length > 0 && html`<div class="card"><h3>Facts Bananas remembers from this call <a class="btn sm ghost" style="margin-left:auto" href=${`#/kb?meeting=${m.id}`}>Edit</a></h3>
        <ul class="items">${m.new_facts.map((t) => html`<li><span class="bullet" style="background:var(--good)"></span><div class="body-t">${t}</div></li>`)}</ul></div>`}
    `}

    ${m.asks.length > 0 && html`<div class="card"><h3>Asked Bananas <span class="n">${m.asks.length}</span></h3>
      <div class="qa">${m.asks.map((a) => html`<div>
        <div class="q">${a.asked_by || "Someone"}: ${a.question || (a.kind === "view" ? "What do you think?" : "")}</div>
        <div class="a">${a.answer}</div>
      </div>`)}</div></div>`}
  </div>`;
}

function groupTurns(lines) {
  const turns = [];
  for (const l of lines) {
    const last = turns[turns.length - 1];
    const prevEnd = last && dt(last.lines[last.lines.length - 1].t_end || last.lines[last.lines.length - 1].t_start);
    const gapMin = prevEnd ? (dt(l.t_start) - prevEnd) / 60000 : 0;
    if (last && last.speaker === l.speaker && gapMin < 1.5) last.lines.push(l);
    else turns.push({ speaker: l.speaker, lines: [l], gapBefore: gapMin >= 5 ? Math.round(gapMin) : 0 });
  }
  return turns;
}

function Transcript({ m, lines, focusLine, scrollRef, live }) {
  const [find, setFind] = useState("");
  const [cur, setCur] = useState(0);
  const [hidden, setHidden] = useState(new Set());
  const findRef = useRef();
  const speakers = useMemo(() => {
    const counts = new Map();
    for (const l of lines || []) counts.set(l.speaker, (counts.get(l.speaker) || 0) + 1);
    return [...counts.entries()].sort((a, b) => b[1] - a[1]);
  }, [lines]);
  const shown = useMemo(() => (lines || []).filter((l) => !hidden.has(l.speaker)), [lines, hidden]);
  const terms = useMemo(() => (find.trim() ? [find.trim()] : []), [find]);
  const matches = useMemo(() => {
    if (!terms.length) return [];
    const q = terms[0].toLowerCase();
    return shown.filter((l) => l.text.toLowerCase().includes(q)).map((l) => l.id);
  }, [shown, terms]);
  const turns = useMemo(() => groupTurns(shown), [shown]);

  useEffect(() => { setCur(0); }, [find]);
  useEffect(() => {
    if (matches.length) document.getElementById(`l${matches[Math.min(cur, matches.length - 1)]}`)?.scrollIntoView({ block: "center" });
  }, [cur, matches]);
  useEffect(() => {
    if (focusLine && lines?.length) {
      requestAnimationFrame(() => document.getElementById(`l${focusLine}`)?.scrollIntoView({ block: "center", behavior: "smooth" }));
    }
  }, [focusLine, !!lines?.length]);
  useEffect(() => {
    const on = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f" && findRef.current && findRef.current.offsetParent) {
        e.preventDefault(); findRef.current.focus(); findRef.current.select();
      }
    };
    addEventListener("keydown", on);
    return () => removeEventListener("keydown", on);
  }, []);

  // While live, stay pinned to the bottom unless the reader has scrolled up.
  const [atBottom, setAtBottom] = useState(true);
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const on = () => setAtBottom(el.scrollHeight - el.scrollTop - el.clientHeight < 80);
    el.addEventListener("scroll", on, { passive: true });
    return () => el.removeEventListener("scroll", on);
  }, [scrollRef.current]);
  useEffect(() => {
    const el = scrollRef.current;
    if (live && atBottom && el && !focusLine) el.scrollTop = el.scrollHeight;
  }, [lines?.length]);

  const step = (d) => matches.length && setCur((c) => (c + d + matches.length) % matches.length);
  const toggleSpeaker = (s) => setHidden((h0) => {
    const h1 = new Set(h0);
    if (h1.has(s)) h1.delete(s);
    else if (speakers.length - h1.size > 1) h1.add(s);
    return h1;
  });
  const curId = matches[Math.min(cur, matches.length - 1)];
  const start = m.started_at;

  return html`
    <div class="tbar">
      <label class="find">
        <span class="sr">Find in transcript</span>
        <${Icon} name="search" size=${14} />
        <input ref=${findRef} type="text" placeholder="Find in transcript" value=${find} onInput=${(e) => setFind(e.target.value)}
          onKeyDown=${(e) => { if (e.key === "Enter") { e.preventDefault(); step(e.shiftKey ? -1 : 1); } if (e.key === "Escape") setFind(""); }} />
        ${find && html`<span class="ctl"><span>${matches.length ? `${Math.min(cur, matches.length - 1) + 1}/${matches.length}` : "0"}</span>
          <button aria-label="Previous match" onClick=${() => step(-1)}><${Icon} name="up" size=${14} /></button>
          <button aria-label="Next match" onClick=${() => step(1)}><${Icon} name="down" size=${14} /></button></span>`}
      </label>
      ${speakers.length > 1 && html`<div class="speakers" role="group" aria-label="Show speakers">${speakers.map(([s, n]) => html`
        <button class=${`spk ${hidden.has(s) ? "off" : ""}`} aria-pressed=${!hidden.has(s)} title=${`${n} lines. Click to ${hidden.has(s) ? "show" : "hide"}`}
          onClick=${() => toggleSpeaker(s)}><${Avatar} name=${s} />${s}</button>`)}</div>`}
    </div>
    <div class="transcript">
      ${!lines && [1, 2, 3, 4, 5].map(() => html`<div class="skeleton" style="width:${50 + Math.random() * 45}%"></div>`)}
      ${lines && !lines.length && html`<div class="empty"><h2>Nothing said yet</h2><p>${live ? "Lines appear here as people talk." : "This meeting has no transcript."}</p></div>`}
      ${turns.map((t) => html`
        ${t.gapBefore > 0 && html`<div class="gap">${fmtDuration(t.gapBefore)} pause</div>`}
        <div class=${`turn ${isBot(t.speaker) ? "bot" : ""}`}>
          <${Avatar} name=${t.speaker} lg />
          <div>
            <div class="who"><span class="name">${t.speaker}</span><span class="time" title=${fmtDate(t.lines[0].t_start)}>${fmtTime(t.lines[0].t_start)}
              ${start && html` · ${elapsed(start, t.lines[0].t_start)}`}</span></div>
            ${t.lines.map((l) => html`<div id=${`l${l.id}`} class=${`line ${l.id === focusLine ? "focus" : ""}`}>
              <span class="lt">${fmtTime(l.t_start)}</span>${highlight(l.text, terms, l.id === curId ? "cur" : "")}</div>`)}
          </div>
        </div>`)}
      ${live && !atBottom && html`<div class="jump"><button class="btn" onClick=${() => { scrollRef.current.scrollTop = scrollRef.current.scrollHeight; }}>
        <${Icon} name="down" />Latest</button></div>`}
    </div>`;
}

function elapsed(start, at) {
  const s = Math.max(0, Math.round((dt(at) - dt(start)) / 1000));
  const hh = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = s % 60;
  const p = (n) => String(n).padStart(2, "0");
  return hh ? `${hh}:${p(mm)}:${p(ss)}` : `${mm}:${p(ss)}`;
}

function MeetingView({ id, line, status, onMeetingChanged }) {
  const [m, setM] = useState(null);
  const [lines, setLines] = useState(null);
  const [err, setErr] = useState(null);
  const [tab, setTab] = useState(store.get("bananas-tab", "notes"));
  const [ending, setEnding] = useState(0);
  const notesScroll = useRef(), tScroll = useRef(), singleScroll = useRef();
  const lastId = useRef(0);

  useEffect(() => { setM(null); setLines(null); setErr(null); lastId.current = 0; setEnding(0); }, [id]);
  useEffect(() => { store.set("bananas-tab", tab); }, [tab]);
  useEffect(() => { if (line) setTab("transcript"); }, [line]);

  const live = !!(m?.live || (status?.live && status.live.id === id));
  const waiting = m && !live && m.minutes_status === "pending";
  usePoll(async (alive) => {
    const [mm, ls] = await Promise.all([
      api(`/api/meetings/${id}`),
      api(`/api/meetings/${id}/transcript?since=${lastId.current}`),
    ]);
    if (!alive()) return;
    setM(mm);
    if (ls.length) lastId.current = ls[ls.length - 1].id;
    setLines((old) => (old && ls.length ? [...old, ...ls] : old && !ls.length ? old : ls));
    setErr(null);
  }, live ? 2500 : waiting ? 8000 : 0, [id, live, waiting]);

  useEffect(() => {
    if (m) document.title = `${meetingTitle(m)} · Bananas`;
    return () => { document.title = "Bananas"; };
  }, [m?.title, m?.id]);

  const jump = (lineId) => go(`#/m/${id}?line=${lineId}`, true);
  const endMeeting = async () => {
    if (!ending) { setEnding(1); setTimeout(() => setEnding((e) => (e === 1 ? 0 : e)), 4000); return; }
    setEnding(2);
    try { await api("/api/live/end", { method: "POST" }); showToast("Meeting ended. Writing the minutes."); onMeetingChanged(); }
    catch (e) { showToast(e.message); setEnding(0); }
  };

  if (err) return html`<div class="empty"><h2>Couldn't load this meeting</h2><p>${err}</p></div>`;
  if (!m) return html`<div class="mhead"><div class="skeleton" style="width:40%;height:24px"></div><div class="skeleton" style="width:25%"></div></div>`;

  const mins = minutesBetween(m.started_at, m.ended_at || (lines?.length ? lines[lines.length - 1].t_start : null));
  const notes = html`<${Notes} m=${m} lines=${lines} bot=${status?.bot} onJump=${jump} onChange=${setM} />`;
  const transcript = (ref) => html`<${Transcript} m=${m} lines=${lines} focusLine=${line} scrollRef=${ref} live=${live} />`;

  return html`
    <div class="mhead">
      <div class="mtop">
        <div class="grow">
          <h1>${meetingTitle(m)}</h1>
          <div class="row">
            ${live && html`<span class="chip live">Live</span>`}
            <span>${fmtDate(m.started_at)}, ${fmtTime(m.started_at)}${m.ended_at ? `–${fmtTime(m.ended_at)}` : ""}</span>
            ${mins != null && html`<span class="dot"></span><span>${fmtDuration(mins)}</span>`}
            ${m.channel && html`<span class="dot"></span><span>${m.channel}</span>`}
            ${m.participants.length > 0 && html`<span class="dot"></span><span class="avatars">${m.participants.map((p) => html`<${Avatar} name=${p} />`)}</span>
              <span>${m.participants.join(", ")}</span>`}
          </div>
        </div>
        <div class="actions">
          ${live && status?.bot && html`<button class=${`btn ${ending ? "danger" : ""}`} disabled=${ending === 2} onClick=${endMeeting}>
            <${Icon} name="stop" />${ending ? "Click again to end" : "End meeting"}</button>`}
          <${ExportMenu} id=${m.id} />
        </div>
      </div>
      <div class="tabs show-tabs only-sm" role="tablist">
        <button role="tab" aria-selected=${tab === "notes"} class=${tab === "notes" ? "on" : ""} onClick=${() => setTab("notes")}>Notes</button>
        <button role="tab" aria-selected=${tab === "transcript"} class=${tab === "transcript" ? "on" : ""} onClick=${() => setTab("transcript")}>
          Transcript<span class="n">${lines ? lines.length : ""}</span></button>
      </div>
    </div>
    <div class="split both" style="border-top:1px solid var(--border)">
      <section><div class="scroll" ref=${notesScroll}>${notes}</div></section>
      <section><div class="scroll" ref=${tScroll}>${transcript(tScroll)}</div></section>
    </div>
    <div class="single only-sm">
      <div class="scroll" ref=${singleScroll}>${tab === "notes" ? notes : transcript(singleScroll)}</div>
    </div>`;
}

// ====================================================================== action items page
function ActionsPage({ onCount }) {
  const [status, setStatus] = useState(store.get("bananas-actions", "open"));
  const [owner, setOwner] = useState("");
  const [rows, setRows] = useState(null);
  useEffect(() => { store.set("bananas-actions", status); }, [status]);
  usePoll(async (alive) => {
    const r = await api(`/api/actions?status=${status}`);
    if (alive()) setRows(r);
  }, 15000, [status]);
  const owners = useMemo(() => [...new Set((rows || []).map((r) => r.owner || "No owner"))].sort(), [rows]);
  const groups = useMemo(() => {
    const g = new Map();
    for (const r of rows || []) {
      const o = r.owner || "No owner";
      if (owner && o !== owner) continue;
      if (!g.has(o)) g.set(o, []);
      g.get(o).push(r);
    }
    return [...g.entries()].sort((a, b) => b[1].length - a[1].length);
  }, [rows, owner]);
  const toggle = async (a) => {
    const next = a.status === "done" ? "open" : "done";
    setRows((rs) => rs.map((x) => (x.id === a.id ? { ...x, status: next } : x)));
    try { await api(`/api/actions/${a.id}`, { method: "POST", body: { status: next } }); onCount(); }
    catch (e) { showToast(e.message); }
  };
  const assign = async (a) => {
    try { const t = await api(`/api/actions/${a.id}/assign`, { method: "POST" }); onCount(); go(`#/tasks/${t.id}`); }
    catch (e) { showToast(e.message); }
  };
  useEffect(() => { document.title = "Action items · Bananas"; }, []);
  return html`<div class="scroll"><div class="page">
    <h1>Action items</h1>
    <p class="lead">Everything the team agreed to do, across all meetings. Tick them off as they get done.</p>
    <div class="filters">
      <div class="seg" role="group">${["open", "done", "all"].map((s) => html`<button class=${status === s ? "on" : ""} aria-pressed=${status === s}
        onClick=${() => setStatus(s)}>${s[0].toUpperCase() + s.slice(1)}</button>`)}</div>
      ${owners.length > 1 && html`<select class="sel" value=${owner} onChange=${(e) => setOwner(e.target.value)} aria-label="Owner">
        <option value="">Everyone</option>${owners.map((o) => html`<option value=${o}>${o}</option>`)}</select>`}
    </div>
    ${!rows && html`<div class="skeleton"></div><div class="skeleton" style="width:70%"></div>`}
    ${rows && !groups.length && html`<div class="empty"><h2>${status === "open" ? "Nothing open" : "Nothing here"}</h2>
      <p>${status === "open" ? "No open action items. Nice." : "No action items match."}</p></div>`}
    ${groups.map(([o, items]) => html`<div class="owner-group">
      <h2><${Avatar} name=${o} />${o}<span class="muted" style="font-weight:500">${items.length}</span></h2>
      <div class="rows">${items.map((a) => html`<div class=${`rowi ${a.status === "done" ? "done" : ""}`}>
        <input type="checkbox" class="check" checked=${a.status === "done"} onChange=${() => toggle(a)} aria-label=${`Mark "${a.task}" done`} />
        <div class="grow"><div class="task">${a.task}</div>
          <div class="sub">${a.due && a.due !== "no date" ? `Due ${a.due} · ` : ""}<a href=${`#/m/${a.meeting_id}`}>${a.title || "Meeting"}, ${fmtDay(a.started_at)}</a></div></div>
        ${a.bananas_task ? html`<a class=${`chip ${(TASK_STATUS[a.bananas_task.status] || ["", "tag"])[1]}`} href=${`#/tasks/${a.bananas_task.id}`}
            title="Open Bananas' task">Bananas: ${(TASK_STATUS[a.bananas_task.status] || [a.bananas_task.status])[0]}</a>`
          : a.status === "open" && html`<button class="btn sm ghost" title="Bananas researches or drafts it now, with web search"
          onClick=${() => assign(a)}>${isBot(a.owner) ? "Start task" : "Give to Bananas"}</button>`}
      </div>`)}</div>
    </div>`)}
  </div></div>`;
}

// ====================================================================== tasks page
// A small, safe Markdown view for reports: headings, lists, bold, links. Builds elements, never HTML strings.
function inlineMd(text) {
  const out = [];
  const re = /\*\*([^*]+)\*\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s)]+)/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    if (m[1]) out.push(html`<strong>${m[1]}</strong>`);
    else out.push(html`<a href=${m[3] || m[4]} target="_blank" rel="noopener noreferrer">${m[2] || m[4]}</a>`);
    last = re.lastIndex;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}
function Markdown({ text }) {
  const blocks = [];
  let list = null;
  const flush = () => { if (list) { blocks.push(list.ordered ? html`<ol>${list.items}</ol>` : html`<ul>${list.items}</ul>`); list = null; } };
  for (const raw of (text || "").split("\n")) {
    const line = raw.trimEnd();
    const h = line.match(/^(#{1,4})\s+(.*)$/);
    const li = line.match(/^\s*(?:([-*])|(\d+)[.)])\s+(.*)$/);
    if (h) { flush(); blocks.push(html`<h4>${inlineMd(h[2])}</h4>`); }
    else if (li) {
      const ordered = !!li[2];
      if (list && list.ordered !== ordered) flush();
      if (!list) list = { ordered, items: [] };
      list.items.push(html`<li>${inlineMd(li[3])}</li>`);
    } else if (!line.trim()) flush();
    else { flush(); blocks.push(html`<p>${inlineMd(line)}</p>`); }
  }
  flush();
  return html`<div class="md">${blocks}</div>`;
}

const TASK_STATUS = {
  queued: ["Waiting", "warn"], held: ["Not started", "tag"], running: ["Working", "warn pulse"], done: ["Done", "good"],
  partial: ["Partly done", "warn"], needs_person: ["Needs a person", "bad"], failed: ["Failed", "bad"], cancelled: ["Cancelled", "tag"],
};

function TaskFacts({ t, areas, onChange }) {
  const [facts, setFacts] = useState((t.review?.proposed || []).map((f) => ({ ...f, keep: true })));
  const [busy, setBusy] = useState(false);
  useEffect(() => { setFacts((t.review?.proposed || []).map((f) => ({ ...f, keep: true }))); }, [t.id, t.review?.status]);
  if (!t.review) return null;
  if (t.review.status !== "review") return html`<p class="muted">${t.review.kept ? `${t.review.kept} fact${t.review.kept === 1 ? "" : "s"} from this task ${t.review.kept === 1 ? "is" : "are"} in the` : "No facts from this task went into the"} <a href=${`#/kb?source=${t.source_id}`}>knowledge base</a>.</p>`;
  const set = (n, patch) => setFacts((fs) => fs.map((f, i) => (i === n ? { ...f, ...patch } : f)));
  const kept = facts.filter((f) => f.keep && f.fact.trim());
  const save = async (list) => {
    setBusy(true);
    try { const r = await api(`/api/kb/sources/${t.source_id}/accept`, { method: "POST", body: { facts: list } }); showToast(r.added ? `Bananas will remember ${r.added} fact${r.added === 1 ? "" : "s"}` : "Nothing was saved"); onChange(); }
    catch (e) { showToast(e.message); }
    setBusy(false);
  };
  return html`<div class="card task-facts">
    <h3>Facts Bananas suggests remembering</h3>
    <p class="muted" style="margin-bottom:10px">Nothing is saved until you choose. Untick what you don't want, or fix the wording.</p>
    <div class="kb-proposed">${facts.map((f, n) => html`<div class=${`kb-prop ${f.keep ? "" : "off"}`}>
      <input type="checkbox" class="check" checked=${f.keep} onChange=${() => set(n, { keep: !f.keep })} aria-label="Keep this fact" />
      <textarea class="ta" rows=${Math.max(1, Math.ceil(f.fact.length / 95))} value=${f.fact} onInput=${(e) => set(n, { fact: e.target.value })} aria-label="Fact"></textarea>
      <${AreaSelect} value=${f.area || ""} onChange=${(v) => set(n, { area: v })} areas=${areas} />
    </div>`)}</div>
    <div class="kb-tools" style="margin-top:12px"><span class="grow"></span>
      <button class="btn" disabled=${busy} onClick=${() => save([])}>Drop all</button>
      <button class="btn primary" disabled=${busy || !kept.length} onClick=${() => save(kept)}>Keep ${kept.length} fact${kept.length === 1 ? "" : "s"}</button></div>
  </div>`;
}

function TaskDetail({ t, areas, onChange }) {
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const act = async (action, msg) => {
    if (action === "delete" && !confirm) { setConfirm(true); setTimeout(() => setConfirm(false), 4000); return; }
    setBusy(true);
    try { await api(`/api/tasks/${t.id}/${action}`, { method: "POST" }); showToast(msg); onChange(action === "delete"); }
    catch (e) { showToast(e.message); }
    setBusy(false);
  };
  const [label, cls] = TASK_STATUS[t.status] || [t.status, "tag"];
  const mins = minutesBetween(t.started_at, t.finished_at);
  return html`<div class="task-detail">
    <div class="task-head">
      <span class=${`chip ${cls}`}>${label}</span>
      <span class="muted">${[t.asked_by && `Asked by ${t.asked_by}`, t.meeting_id && html`<a href=${`#/m/${t.meeting_id}`}>${t.meeting_title || "Meeting"}${t.meeting_at ? `, ${fmtDay(t.meeting_at)}` : ""}</a>`,
        t.finished_at && `finished ${fmtDay(t.finished_at)} ${fmtTime(t.finished_at)}`, mins != null && t.finished_at && `took ${fmtDuration(mins)}`]
        .filter(Boolean).map((p, n) => html`${n ? " · " : ""}${p}`)}</span>
      <span class="grow"></span>
      ${["held", "partial", "failed", "cancelled", "needs_person", "done"].includes(t.status) && html`<button class="btn sm" disabled=${busy} title="Uses your Claude plan"
        onClick=${() => act("run", "Queued. Bananas starts as soon as it can.")}>${t.status === "held" ? "Run" : "Run again"}</button>`}
      ${["queued", "running"].includes(t.status) && html`<button class="btn sm" disabled=${busy} onClick=${() => act("cancel", "Cancelled")}>Cancel</button>`}
      <button class=${`btn sm ${confirm ? "danger" : "ghost"}`} disabled=${busy} onClick=${() => act("delete", "Task deleted")}>${confirm ? "Delete task?" : "Delete"}</button>
    </div>
    ${t.note && html`<p class=${t.status === "failed" || t.status === "needs_person" ? "kb-err" : "muted"}>${t.note}</p>`}
    ${t.summary && html`<div class="card task-summary"><h3>Answer</h3><${Markdown} text=${t.summary} /></div>`}
    ${t.report && t.report !== t.summary && html`<div class="card"><h3>Full report</h3><${Markdown} text=${t.report} /></div>`}
    ${t.sources?.length > 0 && html`<div class="card"><h3>Sources <span class="n">${t.sources.length}</span></h3>
      <ol class="task-sources">${t.sources.map((s) => html`<li><a href=${s.url} target="_blank" rel="noopener noreferrer">${s.title || s.url}</a>
        <span class="muted"> ${(() => { try { return new URL(s.url).hostname; } catch { return ""; } })()}</span></li>`)}</ol></div>`}
    <${TaskFacts} t=${t} areas=${areas} onChange=${() => onChange(false)} />
    ${(t.input_tokens > 0 || t.utilization != null) && html`<p class="muted small">Used ${Math.round((t.input_tokens + t.output_tokens) / 1000)}k tokens${t.utilization != null ? `; your 5-hour Claude window was at ${Math.round(t.utilization * 100)}% afterwards` : ""}.</p>`}
  </div>`;
}

function TasksPage({ id, onCount }) {
  const areas = useAreas();
  const [data, setData] = useState(null);
  const [tick, setTick] = useState(0);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const live = data?.tasks.some((t) => ["queued", "running"].includes(t.status));
  usePoll(async (alive) => { const r = await api("/api/tasks"); if (alive()) setData(r); }, live ? 4000 : 15000, [tick, live]);
  useEffect(() => { document.title = "Tasks · Bananas"; }, []);
  const refresh = (deleted) => { setTick((x) => x + 1); onCount(); if (deleted) go("#/tasks"); };
  const add = async () => {
    setBusy(true);
    try { const t = await api("/api/tasks", { method: "POST", body: { task: text } }); setText(""); refresh(); go(`#/tasks/${t.id}`); }
    catch (e) { showToast(e.message); }
    setBusy(false);
  };
  const runTask = async (t) => {
    try { await api(`/api/tasks/${t.id}/run`, { method: "POST" }); showToast("Queued. Bananas starts as soon as it can."); refresh(); }
    catch (e) { showToast(e.message); }
  };
  const open = data?.tasks.find((t) => t.id === id);
  const counts = (data?.tasks || []).reduce((c, t) => ({ ...c, [t.status]: (c[t.status] || 0) + 1 }), {});
  const lim = data?.limits;
  return html`<div class="scroll"><div class="page">
    <h1>Tasks</h1>
    <p class="lead">What Bananas works on after your calls: anything the team asked it to look into. It uses what it knows plus web search, and reports back here and in Discord. Facts it finds wait for you before they're remembered.</p>
    ${lim && html`<p class="muted small">Limits: ${lim.per_meeting} task${lim.per_meeting === 1 ? "" : "s"} start on their own per meeting, ${lim.turns} steps and ${lim.minutes} minutes each, none while a call is on or once ${lim.usage}% of your 5-hour Claude limit is used.${lim.auto_run ? "" : " Tasks wait for you to press Run."} Change them in config.toml under [tasks].</p>`}
    ${data && html`<div class="task-status card">
      ${!data.limits ? html`<span class="chip bad">Bananas isn't running</span><span>Start it with start.bat to run tasks. You can still read the reports.</span>`
        : data.running ? html`<span class="chip warn pulse">Working</span><span>Bananas is on a task now.${counts.queued ? ` ${counts.queued} more waiting in line.` : ""}</span>`
        : counts.queued ? html`<span class="chip warn">Waiting</span><span>${data.waiting || `${counts.queued} task${counts.queued === 1 ? "" : "s"} will start in a moment.`}</span>`
        : html`<span class="chip good">Idle</span><span>Nothing is running.${counts.held ? ` ${counts.held} task${counts.held === 1 ? " waits" : "s wait"} for you to press Run.` : " New tasks start when a call's minutes are written."}</span>`}
    </div>`}
    <div class="card task-add">
      <div class="kb-tools"><input class="inp grow" type="text" placeholder="Give Bananas a task, e.g. Compare the top 3 AI video editors for agencies" value=${text}
        onInput=${(e) => setText(e.target.value)} onKeyDown=${(e) => e.key === "Enter" && text.trim().length >= 8 && !busy && add()} aria-label="New task" />
        <button class="btn primary" disabled=${busy || text.trim().length < 8 || !data?.limits} title=${data?.limits ? "Uses your Claude plan" : "Start Bananas to run tasks"} onClick=${add}>Start</button></div>
    </div>
    ${!data && html`<div class="skeleton"></div><div class="skeleton" style="width:70%"></div>`}
    ${data && !data.tasks.length && html`<div class="empty"><h2>No tasks yet</h2>
      <p>In a call, say <code>Bananas, after the call, look into …</code>. The minutes turn it into a task and Bananas starts on it once the call ends.</p></div>`}
    ${data?.tasks.length > 0 && html`<div class="rows task-list">${data.tasks.map((t) => {
      const [label, cls] = TASK_STATUS[t.status] || [t.status, "tag"];
      const on = t.id === id;
      return html`<div class=${`task-row ${on ? "on" : ""}`}>
        <a class="rowi task-link" href=${on ? "#/tasks" : `#/tasks/${t.id}`} aria-expanded=${on}>
          <div class="grow"><div class="task">${t.task}</div>
            <div class="sub">${[t.asked_by, t.meeting_title && `${t.meeting_title}${t.meeting_at ? `, ${fmtDay(t.meeting_at)}` : ""}`, !t.meeting_id && fmtDay(t.created_at)].filter(Boolean).join(" · ")}</div></div>
          ${t.review?.status === "review" && html`<span class="chip">Facts to review</span>`}
          <span class=${`chip ${cls}`}>${label}</span>
          ${t.status === "held" && data.limits && html`<button class="btn sm primary" title="Uses your Claude plan"
            onClick=${(e) => { e.preventDefault(); e.stopPropagation(); runTask(t); }}>Run</button>`}
        </a>
        ${on && html`<${TaskDetail} t=${t} areas=${areas} onChange=${refresh} />`}
      </div>`;
    })}</div>`}
    ${id && data && !open && html`<p class="muted">That task was deleted.</p>`}
  </div></div>`;
}

// ====================================================================== search page
function SearchPage({ q }) {
  const [res, setRes] = useState(null);
  useEffect(() => {
    let alive = true;
    setRes(null);
    if (!q.trim()) { setRes([]); return; }
    api(`/api/search?q=${encodeURIComponent(q)}`).then((r) => alive && setRes(r)).catch(() => alive && setRes([]));
    document.title = `“${q}” · Bananas`;
    return () => { alive = false; };
  }, [q]);
  const terms = searchTerms(q);
  const groups = useMemo(() => {
    const g = new Map();
    for (const r of res || []) {
      if (!g.has(r.meeting_id)) g.set(r.meeting_id, { title: r.title, started_at: r.started_at, items: [] });
      g.get(r.meeting_id).items.push(r);
    }
    return [...g.entries()];
  }, [res]);
  return html`<div class="scroll"><div class="page">
    <h1>Search</h1>
    <p class="lead">${res ? `${res.length}${res.length >= 150 ? "+" : ""} result${res.length === 1 ? "" : "s"} for “${q}”` : `Searching for “${q}”…`}</p>
    ${res && !res.length && html`<div class="empty"><h2>No matches</h2><p>Every word has to appear in the same line. Try fewer or different words.</p></div>`}
    ${groups.map(([mid, g]) => html`<div class="rgroup">
      <h2><a href=${`#/m/${mid}`}>${g.title || "Untitled meeting"}</a><span class="muted" style="font-weight:500;font-size:12.5px">${fmtDate(g.started_at)}</span></h2>
      <div class="rows">${g.items.slice(0, 12).map((r) => html`<a class="result" href=${r.utterance_id ? `#/m/${mid}?line=${r.utterance_id}` : `#/m/${mid}`}>
        <div class="who">${r.kind === "notes" ? html`<span class="chip">Notes</span>` : html`<${Avatar} name=${r.speaker} /><span>${r.speaker}</span><span class="dot"></span><span>${fmtTime(r.at)}</span>`}</div>
        <div>${highlight(r.text, terms)}</div></a>`)}
        ${g.items.length > 12 && html`<a class="result muted" href=${`#/m/${mid}`}>${g.items.length - 12} more in this meeting…</a>`}
      </div>
    </div>`)}
  </div></div>`;
}


// ====================================================================== mind map page
const LEVEL = {
  strong: { label: "Strong", color: "var(--good)" },
  decent: { label: "Decent", color: "var(--accent)" },
  thin: { label: "Thin", color: "var(--warn)" },
  gap: { label: "Gap", color: "var(--bad)" },
};
const KIND = {
  brief: { label: "From the company brief", color: "var(--text-2)" },
  decision: { label: "Decisions", color: "var(--accent)" },
  action: { label: "Open action items", color: "var(--good)" },
  question: { label: "Open questions", color: "var(--bad)" },
  fact: { label: "Facts", color: "var(--info)" },
  summary: { label: "Meeting summaries", color: "var(--text-3)" },
};
function ago(s) {
  const d = dt(s);
  if (!d) return "never";
  const days = Math.floor((Date.now() - d) / 86400000);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : days < 30 ? `${days} days ago` : fmtDay(s);
}

function MindMap({ data, sel, onSel }) {
  const W = 1000, H = 640, cx = W / 2, cy = H / 2;
  const n = data.areas.length;
  const nodes = data.areas.map((a, i) => {
    const ang = -Math.PI / 2 + (i * 2 * Math.PI) / n;
    const x = cx + Math.cos(ang) * 300, y = cy + Math.sin(ang) * 215;
    const leaves = [
      ...a.brief.fields.map((f) => ({ kind: "brief", text: f.label ? `${f.label}: ${f.value}` : f.value })),
      ...a.items,
    ].slice(0, 9);
    // Leaves fan out from their own node, pointing away from the centre.
    const spread = leaves.length > 1 ? Math.min(0.32, 2.2 / (leaves.length - 1)) : 0;
    return {
      a, ang, x, y,
      leaves: leaves.map((l, j) => {
        const la = ang + (j - (leaves.length - 1) / 2) * spread;
        const r = j % 2 ? 78 : 100;
        return { ...l, x: x + Math.cos(la) * r * 1.15, y: y + Math.sin(la) * r * 0.8 };
      }),
    };
  });
  const R = 40, C = 2 * Math.PI * R;
  return html`<svg class="mm" viewBox=${`0 0 ${W} ${H}`} role="img" aria-label="Mind map of what Bananas knows about the business">
    ${nodes.map((nd) => html`<g class=${sel && sel !== nd.a.key ? "dim" : ""}>
      ${nd.leaves.map((l) => html`<line x1=${nd.x} y1=${nd.y} x2=${l.x} y2=${l.y} class="mm-twig" />`)}
      <path class="mm-branch" d=${`M${cx},${cy} Q${(cx + nd.x) / 2 + Math.sin(nd.ang) * 30},${(cy + nd.y) / 2 - Math.cos(nd.ang) * 30} ${nd.x},${nd.y}`}
        style=${`stroke:${LEVEL[nd.a.level].color}`} />
      ${nd.leaves.map((l) => html`<circle cx=${l.x} cy=${l.y} r="8" class="mm-leaf" style=${`fill:${KIND[l.kind].color}`}><title>${KIND[l.kind].label}: ${l.text}</title></circle>`)}
    </g>`)}
    <g class="mm-center" onClick=${() => onSel(null)}>
      <circle cx=${cx} cy=${cy} r="70" class="mm-core" />
      <image href="/static/logo.svg" x=${cx - 22} y=${cy - 56} width="44" height="44" />
      <text x=${cx} y=${cy + 16} class="mm-big">${data.overall}%</text>
      <text x=${cx} y=${cy + 36} class="mm-small">understood</text>
    </g>
    ${nodes.map((nd) => {
      const on = sel === nd.a.key;
      const below = Math.sin(nd.ang) < 0.3;   // label on the side facing the centre, away from the leaves
      return html`<g class=${`mm-node ${on ? "on" : ""} ${sel && !on ? "dim" : ""}`} tabindex="0" role="button"
        aria-label=${`${nd.a.name}: ${nd.a.score} out of 100, ${LEVEL[nd.a.level].label}`}
        onClick=${() => onSel(on ? null : nd.a.key)} onKeyDown=${(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), onSel(on ? null : nd.a.key))}>
        <circle cx=${nd.x} cy=${nd.y} r=${R + 9} class="mm-halo" />
        <circle cx=${nd.x} cy=${nd.y} r=${R} class="mm-track" />
        ${nd.a.score > 0 && html`<circle cx=${nd.x} cy=${nd.y} r=${R} class="mm-ring" style=${`stroke:${LEVEL[nd.a.level].color}`}
          stroke-dasharray=${`${(C * nd.a.score) / 100} ${C}`} transform=${`rotate(-90 ${nd.x} ${nd.y})`} />`}
        <text x=${nd.x} y=${nd.y + 6} class="mm-score">${nd.a.score}</text>
        <text x=${nd.x} y=${below ? nd.y + R + 24 : nd.y - R - 14} class="mm-label">${nd.a.name}</text>
      </g>`;
    })}
  </svg>`;
}

function AreaPanel({ a, onBack, onChanged }) {
  const areas = useAreas();
  const groups = ["decision", "fact", "action", "question", "summary"].map((k) => [k, a.items.filter((i) => i.kind === k)]).filter(([, v]) => v.length);
  return html`<div class="card mm-panel">
    <div style="display:flex;align-items:center;gap:10px;margin-bottom:6px">
      <button class="btn ghost icon sm" aria-label="All areas" title="All areas" onClick=${onBack}><${Icon} name="back" /></button>
      <h2 style="margin:0;font-size:18px" class="grow">${a.name}</h2>
      <span class="chip" style=${`background:color-mix(in srgb, ${LEVEL[a.level].color} 18%, transparent);color:var(--text)`}>${LEVEL[a.level].label} · ${a.score}</span>
    </div>
    <div class="bar"><span style=${`width:${a.score}%;background:${LEVEL[a.level].color}`}></span></div>
    <p class="muted" style="margin:8px 0 0;font-size:12.5px">
      Brief: ${a.brief.filled} of ${a.brief.total} filled · ${a.meetings} meeting${a.meetings === 1 ? "" : "s"} · ${a.decisions} decision${a.decisions === 1 ? "" : "s"}
      · ${a.facts || 0} fact${a.facts === 1 ? "" : "s"} · last discussed ${ago(a.last_discussed)}${a.open_questions ? ` · ${a.open_questions} open question${a.open_questions === 1 ? "" : "s"}` : ""}</p>
    ${a.score < 75 && html`<div class="banner info" style="margin-top:12px;font-weight:500;font-size:13px"><span class="grow"><b>To improve:</b> ${a.hint}
      ${a.brief.missing.length > 0 && html` Missing in the brief: ${a.brief.missing.join(", ")}.`} Or <a href="#/kb?tab=add">add a document</a>.</span></div>`}
    <h3 class="mm-h"><span class="kdot" style=${`background:${KIND.brief.color}`}></span>${KIND.brief.label}</h3>
    ${a.brief.fields.length ? html`<ul class="items">${a.brief.fields.map((f) => html`<li><div class="body-t">${f.label && html`<b>${f.label}: </b>`}${f.value}</div></li>`)}</ul>`
      : html`<p class="muted" style="margin:0">Nothing in the brief for ${a.section} yet.</p>`}
    ${groups.map(([k, items]) => html`<h3 class="mm-h"><span class="kdot" style=${`background:${KIND[k].color}`}></span>${KIND[k].label}<span class="n">${items.length}</span></h3>
      <div class="rows mm-rows">${items.slice(0, 25).map((i) => html`<${KbItem} key=${i.id} item=${{ ...i, meeting_title: i.meeting, source_title: i.source }} areas=${areas} compact onChanged=${onChanged} />`)}</div>`)}
    <p style="margin:14px 0 0"><a href=${`#/kb?area=${a.key}`}>See everything in ${a.name}</a>${a.excerpts ? html` <span class="muted">(${a.excerpts} excerpts)</span>` : ""}</p>
  </div>`;
}

function MindPage() {
  const [data, setData] = useState(null);
  const [sel, setSel] = useState(null);
  const [tick, setTick] = useState(0);
  usePoll(async (alive) => { const d = await api("/api/mindmap"); if (alive()) setData(d); }, 30000, [tick]);
  useEffect(() => { document.title = "Mind map · Bananas"; }, []);
  if (!data) return html`<div class="scroll"><div class="page"><div class="skeleton" style="height:400px"></div></div></div>`;
  const area = data.areas.find((a) => a.key === sel);
  const sorted = [...data.areas].sort((x, y) => x.score - y.score);
  return html`<div class="scroll"><div class="page wide">
    <h1>What Bananas knows</h1>
    <p class="lead">How well Bananas understands each part of the business, from your company brief, ${data.meetings_with_minutes} meeting${data.meetings_with_minutes === 1 ? "" : "s"} with notes, and the <a href="#/kb">knowledge base</a>.
      ${data.onboarding && ` Onboarding: ${data.onboarding}.`} Click an area to see what it knows.</p>
    ${!data.brief_found && html`<div class="banner" style="margin-bottom:14px"><span class="grow">No company brief found in the brain folder yet. Run the onboarding interview so Bananas learns the basics.</span></div>`}
    <div class="mm-wrap">
      <div class="card mm-card">
        <${MindMap} data=${data} sel=${sel} onSel=${setSel} />
        <div class="legend">${Object.entries(KIND).map(([k, v]) => html`<span><span class="kdot" style=${`background:${v.color}`}></span>${v.label.replace(" (not added yet)", "")}</span>`)}</div>
      </div>
      <div class="mm-side">
        ${area ? html`<${AreaPanel} a=${area} onBack=${() => setSel(null)} onChanged=${() => setTick((t) => t + 1)} />` : html`<div class="card">
          <h3>Weakest areas first</h3>
          <div class="score-list">${sorted.map((a) => html`<button class="score-row" onClick=${() => setSel(a.key)}>
            <span class="grow" style="text-align:left">${a.name}</span>
            <span class="bar sm"><span style=${`width:${a.score}%;background:${LEVEL[a.level].color}`}></span></span>
            <span class="num">${a.score}</span></button>`)}</div>
          <p class="muted" style="margin:12px 0 0;font-size:12.5px">Scores combine how much of the brief is filled in (half), how many meetings and decisions touched the area, and how recently. Open questions lower it a little.</p>
        </div>`}
      </div>
    </div>
  </div></div>`;
}

// ====================================================================== knowledge base
const KB_KIND = {
  fact: "Fact", decision: "Decision", action: "Action item", question: "Open question",
  summary: "Meeting summary", chunk: "Excerpt",
};
const ORIGIN = { meeting: "From meetings", document: "From documents", task: "From Bananas' tasks", you: "Added by you" };

function useAreas() {
  const [areas, setAreas] = useState({});
  useEffect(() => { api("/api/kb/status").then((s) => setAreas(s.areas || {})).catch(() => {}); }, []);
  return areas;
}

function AreaSelect({ value, onChange, areas, label = "Area", allowAll = false }) {
  return html`<select class="sel" aria-label=${label} value=${value} onChange=${(e) => onChange(e.target.value)}>
    ${allowAll ? html`<option value="">All areas</option><option value="none">No area</option>` : html`<option value="">No area</option>`}
    ${Object.entries(areas).map(([k, v]) => html`<option value=${k}>${v}</option>`)}</select>`;
}

function SourceLine({ i }) {
  const parts = [];
  if (i.meeting_id) parts.push(html`<a href=${`#/m/${i.meeting_id}`}>${i.meeting_title || i.meeting || "Meeting"}${i.at ? `, ${fmtDay(i.at)}` : ""}</a>`);
  else if (i.source_id) parts.push(i.source_url
    ? html`<a href=${i.source_url} target="_blank" rel="noopener noreferrer">${i.source_title || i.source || "Document"}</a>`
    : html`<a href=${`#/kb?tab=docs`}>${i.source_title || i.source || "Document"}</a>`);
  else parts.push(html`<span>Added by you${i.at ? `, ${fmtDay(i.at)}` : ""}</span>`);
  if (i.who) parts.push(html`<span>${i.who}</span>`);
  return html`<span class="kb-src">${parts.map((p, n) => html`${n ? html`<span class="dot"></span>` : ""}${p}`)}</span>`;
}

// One knowledge item with edit and delete. onChanged(item) after an edit, onChanged(null) after a delete.
function KbItem({ item, areas, onChanged, selected, onSelect, compact }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(item.text);
  const [area, setArea] = useState(item.area || "");
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setText(item.text); setArea(item.area || ""); }, [item.id, item.text, item.area]);
  const save = async () => {
    setBusy(true);
    try { const r = await api(`/api/kb/${item.id}`, { method: "POST", body: { text, area } }); setEditing(false); onChanged(r); showToast("Saved"); }
    catch (e) { showToast(e.message); }
    setBusy(false);
  };
  const del = async () => {
    if (!confirm) { setConfirm(true); setTimeout(() => setConfirm(false), 4000); return; }
    setBusy(true);
    try { await api("/api/kb/delete", { method: "POST", body: { ids: [item.id] } }); onChanged(null); showToast("Deleted. Bananas won't use it again."); }
    catch (e) { showToast(e.message); setBusy(false); }
  };
  const kind = item.kind === "chunk" && item.origin === "document" ? "Document excerpt" : item.kind === "chunk" ? "Transcript excerpt" : KB_KIND[item.kind] || item.kind;
  return html`<div class=${`rowi kb-row ${selected ? "sel-on" : ""}`}>
    ${onSelect && html`<input type="checkbox" class="check" checked=${selected} onChange=${onSelect} aria-label="Select" />`}
    <div class="grow">
      ${editing ? html`<div class="kb-edit">
          <textarea class="ta" rows=${Math.min(10, Math.max(2, Math.ceil(text.length / 90)))} value=${text} onInput=${(e) => setText(e.target.value)} aria-label="Text"></textarea>
          <div class="kb-tools"><${AreaSelect} value=${area} onChange=${setArea} areas=${areas} />
            <span class="grow"></span>
            <button class="btn sm ghost" onClick=${() => { setEditing(false); setText(item.text); setArea(item.area || ""); }}>Cancel</button>
            <button class="btn sm primary" disabled=${busy || !text.trim()} onClick=${save}>Save</button></div>
        </div>`
      : html`<div class=${`kb-text ${item.kind === "chunk" ? "chunk" : ""}`}>${item.text}${item.kind === "action" && item.status === "done" ? html` <span class="chip good">done</span>` : ""}</div>`}
      ${!editing && html`<div class="sub kb-meta">
        <span class=${`chip kind-${item.kind}`}>${kind}</span>
        ${!compact && item.area && areas[item.area] && html`<span class="chip tag">${areas[item.area]}</span>`}
        <${SourceLine} i=${item} />
      </div>`}
    </div>
    ${!editing && html`<div class="kb-actions">
      <button class="btn sm ghost icon" title="Edit" aria-label="Edit" onClick=${() => setEditing(true)}><${Icon} name="pen" size=${14} /></button>
      <button class=${`btn sm ${confirm ? "danger" : "ghost icon"}`} title="Delete" aria-label="Delete" disabled=${busy} onClick=${del}>
        ${confirm ? "Delete?" : html`<${Icon} name="trash" size=${14} />`}</button>
    </div>`}
  </div>`;
}

function KbItemsTab({ areas, initial }) {
  const [q, setQ] = useState("");
  const [kind, setKind] = useState(initial.kind || store.get("bananas-kb-kind", "knowledge"));
  const [area, setArea] = useState(initial.area || "");
  const [origin, setOrigin] = useState("");
  const [data, setData] = useState(null);
  const [sel, setSel] = useState(new Set());
  const [confirm, setConfirm] = useState(false);
  const [tick, setTick] = useState(0);
  useEffect(() => { store.set("bananas-kb-kind", kind); }, [kind]);
  useEffect(() => {
    let alive = true;
    const t = setTimeout(async () => {
      const p = new URLSearchParams({ q, kind: kind === "all" ? "" : kind, area, origin, limit: "300" });
      if (initial.source) p.set("source", initial.source);
      if (initial.meeting) p.set("meeting", initial.meeting);
      try { const d = await api(`/api/kb?${p}`); if (alive) { setData(d); setSel(new Set()); } } catch (e) { showToast(e.message); }
    }, 160);
    return () => { alive = false; clearTimeout(t); };
  }, [q, kind, area, origin, tick, initial.source, initial.meeting]);
  const items = data?.items || [];
  const changed = (i) => (u) => setData((d) => ({ ...d, total: u ? d.total : d.total - 1,
    items: u ? d.items.map((x) => (x.id === i.id ? { ...x, ...u } : x)) : d.items.filter((x) => x.id !== i.id) }));
  const toggle = (id) => setSel((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const bulk = async () => {
    if (!confirm) { setConfirm(true); setTimeout(() => setConfirm(false), 4000); return; }
    try { const r = await api("/api/kb/delete", { method: "POST", body: { ids: [...sel] } }); showToast(`Deleted ${r.deleted}`); setTick((t) => t + 1); }
    catch (e) { showToast(e.message); }
    setConfirm(false);
  };
  return html`<div>
    ${(initial.source || initial.meeting) && html`<div class="banner info" style="margin-bottom:12px"><span class="grow">
      Showing only items from ${initial.source ? "one document" : html`<a href=${`#/m/${initial.meeting}`}>one meeting</a>`}.</span>
      <a class="btn sm" href="#/kb">Show everything</a></div>`}
    <div class="filters">
      <label class="find kb-find"><span class="sr">Search knowledge</span><${Icon} name="search" size=${14} />
        <input type="text" placeholder="Search what Bananas knows" value=${q} onInput=${(e) => setQ(e.target.value)} /></label>
      <select class="sel" aria-label="Type" value=${kind} onChange=${(e) => setKind(e.target.value)}>
        <option value="knowledge">Facts, decisions, actions, questions</option>
        <option value="all">Everything, with excerpts</option>
        ${Object.entries(KB_KIND).map(([k, v]) => html`<option value=${k}>${k === "chunk" ? "Excerpts only" : `${v}s`}</option>`)}
      </select>
      <${AreaSelect} value=${area} onChange=${setArea} areas=${areas} allowAll />
      <select class="sel" aria-label="Source" value=${origin} onChange=${(e) => setOrigin(e.target.value)}>
        <option value="">All sources</option>${Object.entries(ORIGIN).map(([k, v]) => html`<option value=${k}>${v}</option>`)}</select>
    </div>
    <div class="kb-bar">
      <span class="muted">${data ? `${data.total} item${data.total === 1 ? "" : "s"}${data.total > items.length ? `, showing ${items.length}` : ""}` : "Loading…"}</span>
      <span class="grow"></span>
      ${items.length > 0 && html`<button class="btn sm ghost" onClick=${() => setSel(sel.size === items.length ? new Set() : new Set(items.map((i) => i.id)))}>
        ${sel.size === items.length ? "Select none" : "Select all shown"}</button>`}
      ${sel.size > 0 && html`<button class=${`btn sm ${confirm ? "danger" : ""}`} onClick=${bulk}><${Icon} name="trash" size=${14} />
        ${confirm ? `Click again to delete ${sel.size}` : `Delete ${sel.size} selected`}</button>`}
    </div>
    ${data && !items.length && html`<div class="empty"><h2>Nothing here</h2><p>${q ? "No item has all of those words." : "Add documents, links or facts, or hold a meeting: what Bananas learns shows up here."}</p></div>`}
    ${items.length > 0 && html`<div class="rows">${items.map((i) => html`<${KbItem} key=${i.id} item=${i} areas=${areas} onChanged=${changed(i)}
      selected=${sel.has(i.id)} onSelect=${() => toggle(i.id)} />`)}</div>`}
  </div>`;
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(",", 2)[1] || "");
    r.onerror = () => reject(new Error("Couldn't read the file"));
    r.readAsDataURL(file);
  });
}

function KbAddTab({ areas, onAdded }) {
  const [mode, setMode] = useState("file");
  const [busy, setBusy] = useState(false);
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [fact, setFact] = useState("");
  const [area, setArea] = useState("");
  const fileRef = useRef();
  const send = async (body, msg) => {
    setBusy(true);
    try { await api("/api/kb/sources", { method: "POST", body }); showToast(msg); onAdded("docs"); }
    catch (e) { showToast(e.message); }
    setBusy(false);
  };
  const upload = async () => {
    const f = fileRef.current?.files?.[0];
    if (!f) return showToast("Choose a file first");
    if (f.size > 15 * 1024 * 1024) return showToast("That file is over 15 MB");
    await send({ kind: "file", filename: f.name, data_b64: await fileToBase64(f) }, "Reading the file. Review its facts in Documents.");
  };
  const addFact = async () => {
    setBusy(true);
    try { await api("/api/kb", { method: "POST", body: { text: fact, area } }); setFact(""); showToast("Added. Bananas knows this now."); }
    catch (e) { showToast(e.message); }
    setBusy(false);
  };
  return html`<div class="card kb-add">
    <div class="seg" role="group" aria-label="What to add">${[["file", "File"], ["link", "Link"], ["text", "Text"], ["fact", "One fact"]].map(([k, v]) =>
      html`<button class=${mode === k ? "on" : ""} aria-pressed=${mode === k} onClick=${() => setMode(k)}>${v}</button>`)}</div>
    ${mode === "file" && html`<div class="kb-form">
      <p class="muted">PDF, Word (.docx), .txt or .md, up to 15 MB. It's read on this PC, personal details are removed by Bananas' own redaction, then Claude picks out the key facts for you to review.</p>
      <input ref=${fileRef} type="file" accept=".pdf,.docx,.txt,.md,.markdown,.csv" />
      <div><button class="btn primary" disabled=${busy} onClick=${upload}>Add file</button></div></div>`}
    ${mode === "link" && html`<div class="kb-form">
      <p class="muted">A public web page or online PDF. Links to this PC or your local network are refused.</p>
      <input class="inp" type="url" placeholder="https://…" value=${url} onInput=${(e) => setUrl(e.target.value)} />
      <div><button class="btn primary" disabled=${busy || !url.trim()} onClick=${() => send({ kind: "link", url: url.trim() }, "Reading the page. Review its facts in Documents.").then(() => setUrl(""))}>Add link</button></div></div>`}
    ${mode === "text" && html`<div class="kb-form">
      <p class="muted">Notes, an email, a proposal: anything longer. Bananas picks out the facts for you to review.</p>
      <input class="inp" type="text" placeholder="Title (optional)" value=${title} onInput=${(e) => setTitle(e.target.value)} />
      <textarea class="ta" rows="8" placeholder="Paste text here" value=${text} onInput=${(e) => setText(e.target.value)}></textarea>
      <div><button class="btn primary" disabled=${busy || text.trim().length < 20} onClick=${() => send({ kind: "text", title, text }, "Reading the text. Review its facts in Documents.").then(() => { setText(""); setTitle(""); })}>Add text</button></div></div>`}
    ${mode === "fact" && html`<div class="kb-form">
      <p class="muted">One thing Bananas should know, in a sentence. It's saved as you write it, no Claude involved.</p>
      <textarea class="ta" rows="3" placeholder="e.g. Our retainer is ₹45,000 a month for 12 reels" value=${fact} onInput=${(e) => setFact(e.target.value)}></textarea>
      <div class="kb-tools"><${AreaSelect} value=${area} onChange=${setArea} areas=${areas} /><span class="grow"></span>
        <button class="btn primary" disabled=${busy || !fact.trim()} onClick=${addFact}>Add fact</button></div></div>`}
  </div>`;
}

function SourceCard({ s, areas, onChange }) {
  const [facts, setFacts] = useState(s.proposed.map((f) => ({ ...f, keep: true })));
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  useEffect(() => { setFacts(s.proposed.map((f) => ({ ...f, keep: true }))); }, [s.proposed.length, s.status]);
  const set = (n, patch) => setFacts((fs) => fs.map((f, i) => (i === n ? { ...f, ...patch } : f)));
  const call = async (path, body, msg) => {
    setBusy(true);
    try { const r = await api(path, { method: "POST", body }); if (msg) showToast(msg(r)); onChange(); }
    catch (e) { showToast(e.message); }
    setBusy(false);
  };
  const del = () => {
    if (!confirm) { setConfirm(true); setTimeout(() => setConfirm(false), 4000); return; }
    call(`/api/kb/sources/${s.id}/delete`, {}, (r) => `Deleted the document and ${r.deleted} item${r.deleted === 1 ? "" : "s"} from it`);
  };
  const kept = facts.filter((f) => f.keep && f.fact.trim());
  const more = s.chars > s.extracted_chars && s.extracted_chars > 0;
  return html`<div class="card kb-source">
    <div class="kb-src-head">
      <${Icon} name="file" />
      <div class="grow"><div class="t">${s.url ? html`<a href=${s.url} target="_blank" rel="noopener noreferrer">${s.title}</a>` : s.title}</div>
        <div class="sub">${s.kind === "link" ? "Link" : s.kind === "file" ? "File" : s.kind === "task" ? "Bananas' task" : "Pasted text"} · added ${fmtDay(s.added_at)}
          ${s.chars ? ` · ${Math.round(s.chars / 1000)}k characters` : ""}${s.status === "done" ? ` · ${s.facts} facts, ${s.chunks} excerpts` : ""}</div></div>
      ${s.status === "reading" && html`<span class="chip warn pulse">Reading…</span>`}
      ${s.status === "review" && html`<span class="chip">Review</span>`}
      ${s.status === "failed" && html`<span class="chip bad">Failed</span>`}
      ${s.status === "done" && html`<a class="btn sm" href=${`#/kb?source=${s.id}`}>View items</a>`}
      <button class=${`btn sm ${confirm ? "danger" : "ghost"}`} disabled=${busy} onClick=${del}>${confirm ? "Delete document?" : "Delete"}</button>
    </div>
    ${s.status === "failed" && html`<p class="kb-err">${s.error}</p>`}
    ${s.status === "review" && html`<div>
      <p class="muted" style="margin:10px 0">Untick anything you don't want Bananas to remember, or edit the wording. The whole document also becomes searchable.</p>
      ${facts.length === 0 && html`<p class="muted">Claude found no key facts in it. You can still save it as searchable text.</p>`}
      <div class="kb-proposed">${facts.map((f, n) => html`<div class=${`kb-prop ${f.keep ? "" : "off"}`}>
        <input type="checkbox" class="check" checked=${f.keep} onChange=${() => set(n, { keep: !f.keep })} aria-label="Keep this fact" />
        <textarea class="ta" rows=${Math.max(1, Math.ceil(f.fact.length / 95))} value=${f.fact} onInput=${(e) => set(n, { fact: e.target.value })} aria-label="Fact"></textarea>
        <${AreaSelect} value=${f.area || ""} onChange=${(v) => set(n, { area: v })} areas=${areas} />
      </div>`)}</div>
      <div class="kb-tools" style="margin-top:12px">
        ${more && html`<span class="muted">Facts were read from the first ${Math.round(s.extracted_chars / 1000)}k of ${Math.round(s.chars / 1000)}k characters.</span>`}
        ${more && html`<button class="btn sm" disabled=${busy} title="Uses more of your Claude plan" onClick=${() => call(`/api/kb/sources/${s.id}/more`, {}, () => "Reading the next part…")}>Read the next part</button>`}
        <span class="grow"></span>
        <button class="btn primary" disabled=${busy} onClick=${() => call(`/api/kb/sources/${s.id}/accept`, { facts: kept }, (r) => `Saved ${r.added} fact${r.added === 1 ? "" : "s"}`)}>
          Save ${kept.length} fact${kept.length === 1 ? "" : "s"}</button>
      </div></div>`}
  </div>`;
}

function KbDocsTab({ areas }) {
  const [rows, setRows] = useState(null);
  const [tick, setTick] = useState(0);
  const busy = rows?.some((s) => s.status === "reading");
  usePoll(async (alive) => { const r = await api("/api/kb/sources"); if (alive()) setRows(r); }, busy ? 3000 : 0, [tick, busy]);
  if (!rows) return html`<div class="skeleton" style="height:80px"></div>`;
  if (!rows.length) return html`<div class="empty"><h2>No documents yet</h2><p>Use <a href="#/kb?tab=add">Add knowledge</a> to give Bananas files, links or notes.</p></div>`;
  return html`<div class="kb-sources">${rows.map((s) => html`<${SourceCard} key=${s.id} s=${s} areas=${areas} onChange=${() => setTick((t) => t + 1)} />`)}</div>`;
}

function KbForgetTab({ areas }) {
  const [terms, setTerms] = useState(null);
  const [term, setTerm] = useState("");
  const [found, setFound] = useState(null);   // {term, matches}
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api("/api/kb/forget").then(setTerms).catch((e) => showToast(e.message)); }, [tick]);
  const add = async () => {
    setBusy(true);
    try { const r = await api("/api/kb/forget", { method: "POST", body: { term } }); setFound(r); setTerm(""); setTick((t) => t + 1); }
    catch (e) { showToast(e.message); }
    setBusy(false);
  };
  const check = async (t) => {
    try { const r = await api(`/api/kb/forget?term=${encodeURIComponent(t)}`); setFound({ term: t, matches: r.matches }); }
    catch (e) { showToast(e.message); }
  };
  const remove = async (id) => {
    try { await api(`/api/kb/forget/${id}/delete`, { method: "POST" }); setTick((t) => t + 1); } catch (e) { showToast(e.message); }
  };
  const purge = async () => {
    setBusy(true);
    try {
      const r = await api("/api/kb/delete", { method: "POST", body: { ids: found.matches.map((m) => m.id) } });
      showToast(`Deleted ${r.deleted} item${r.deleted === 1 ? "" : "s"} mentioning “${found.term}”`); setFound({ ...found, matches: [] });
    } catch (e) { showToast(e.message); }
    setBusy(false);
  };
  return html`<div>
    <div class="card">
      <p style="margin-top:0">Words or phrases Bananas should never remember, like jargon or a client you've dropped. They're kept out of new meeting notes and documents. Bananas still hears them live in a call, but never stores them.</p>
      <div class="kb-tools"><input class="inp grow" type="text" placeholder="Word or phrase" value=${term} onInput=${(e) => setTerm(e.target.value)}
        onKeyDown=${(e) => e.key === "Enter" && term.trim() && add()} />
        <button class="btn primary" disabled=${busy || !term.trim()} onClick=${add}>Add to Forget list</button></div>
    </div>
    ${found && html`<div class=${`banner ${found.matches.length ? "" : "info"}`} style="margin:14px 0">
      <span class="grow">${found.matches.length
        ? html`<b>${found.matches.length}</b> item${found.matches.length === 1 ? "" : "s"} already mention “${found.term}”.`
        : html`Nothing in the knowledge base mentions “${found.term}”.`}</span>
      ${found.matches.length > 0 && html`<button class="btn sm danger" disabled=${busy} onClick=${purge}>Delete them all</button>`}
      <button class="btn sm ghost" onClick=${() => setFound(null)}>Close</button></div>`}
    ${found?.matches.length > 0 && html`<div class="rows" style="margin-bottom:16px">${found.matches.slice(0, 50).map((m) =>
      html`<div class="rowi"><div class="grow"><div class="kb-text chunk">${highlight(m.text, [found.term])}</div>
        <div class="sub"><span class=${`chip kind-${m.kind}`}>${KB_KIND[m.kind]}</span></div></div></div>`)}</div>`}
    <h3 class="mm-h">On the Forget list <span class="n">${terms?.length ?? ""}</span></h3>
    ${terms && !terms.length && html`<p class="muted">Nothing yet.</p>`}
    ${terms?.length > 0 && html`<div class="rows">${terms.map((t) => html`<div class="rowi">
      <div class="grow"><b>${t.term}</b><div class="sub">added ${fmtDay(t.added_at)}</div></div>
      <button class="btn sm ghost" onClick=${() => check(t.term)}>Find mentions</button>
      <button class="btn sm ghost" onClick=${() => remove(t.id)}>Remove</button></div>`)}</div>`}
  </div>`;
}

function KbTestTab({ areas }) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    try { setRes(await api(`/api/kb/ask?q=${encodeURIComponent(q)}`)); } catch (e) { showToast(e.message); }
    setBusy(false);
  };
  return html`<div>
    <div class="card">
      <p style="margin-top:0">Type a question the way you'd ask Bananas in a call. You'll see exactly which items it would hand Claude to answer it. It's the easiest way to check that something you deleted is really gone.</p>
      <div class="kb-tools"><input class="inp grow" type="text" placeholder="e.g. What did we decide about pricing?" value=${q}
        onInput=${(e) => setQ(e.target.value)} onKeyDown=${(e) => e.key === "Enter" && q.trim() && run()} />
        <button class="btn primary" disabled=${busy || !q.trim()} onClick=${run}>Search</button></div>
    </div>
    ${res && html`<p class="muted" style="margin:14px 0 8px">${res.items.length} item${res.items.length === 1 ? "" : "s"} would go to Claude
      ${res.vector ? "(by meaning and keywords)" : "(keywords only: start Ollama for search by meaning)"}. Personal details are removed before they're sent.</p>`}
    ${res?.items.length > 0 && html`<div class="rows">${res.items.map((i) => html`<${KbItem} key=${i.id} item=${i} areas=${areas}
      onChanged=${(u) => setRes((r) => ({ ...r, items: u ? r.items.map((x) => (x.id === i.id ? { ...x, ...u } : x)) : r.items.filter((x) => x.id !== i.id) }))} />`)}</div>`}
  </div>`;
}

function KnowledgePage({ route }) {
  const areas = useAreas();
  const [status, setStatus] = useState(null);
  const tab = route.tab || (route.source || route.meeting ? "items" : store.get("bananas-kb-tab", "items"));
  useEffect(() => { store.set("bananas-kb-tab", tab); }, [tab]);
  usePoll(async (alive) => { const s = await api("/api/kb/status"); if (alive()) setStatus(s); }, 10000, []);
  useEffect(() => { document.title = "Knowledge · Bananas"; }, []);
  const tabs = [["items", "Everything"], ["add", "Add knowledge"], ["docs", "Documents"], ["forget", "Forget list"], ["test", "Test a question"]];
  const setTab = (t) => go(`#/kb?tab=${t}`);
  const o = status?.ollama;
  return html`<div class="scroll"><div class="page kb-page">
    <h1>Knowledge</h1>
    <p class="lead">Everything Bananas remembers, from meetings, documents and you. Edit or delete anything: a deleted item is gone for good, and re-reading a meeting won't bring it back.</p>
    ${status && html`<div class="kb-status">
      <span class="chip tag">${status.total} items</span>
      ${o?.ok === false ? html`<span class="chip warn" title=${o.detail}>Search by meaning paused: ${o.detail}</span>`
        : status.pending > 0 ? html`<span class="chip warn">Indexing ${status.pending}…</span>`
        : status.vector_search ? html`<span class="chip good">Search by meaning on</span>` : html`<span class="chip warn">Keyword search only</span>`}
      ${status.forget_terms > 0 && html`<span class="chip tag">${status.forget_terms} on the Forget list</span>`}
    </div>`}
    <div class="tabs kb-tabs" role="tablist">${tabs.map(([k, v]) => html`<button role="tab" aria-selected=${tab === k} class=${tab === k ? "on" : ""} onClick=${() => setTab(k)}>${v}</button>`)}</div>
    <div class="kb-body">
      ${tab === "items" && html`<${KbItemsTab} areas=${areas} initial=${{ source: route.source, meeting: route.meeting, area: route.area }} />`}
      ${tab === "add" && html`<${KbAddTab} areas=${areas} onAdded=${setTab} />`}
      ${tab === "docs" && html`<${KbDocsTab} areas=${areas} />`}
      ${tab === "forget" && html`<${KbForgetTab} areas=${areas} />`}
      ${tab === "test" && html`<${KbTestTab} areas=${areas} />`}
    </div>
  </div></div>`;
}

// ====================================================================== home / empty
function Welcome() {
  return html`<div class="scroll"><div class="empty">
    <img src="/static/logo.svg" alt="" />
    <h2>No meetings yet</h2>
    <p>Join a Discord voice channel and type <code>/bananas join</code>. Bananas transcribes the call, and when it ends the
      transcript and minutes show up here.</p>
    <p class="muted">Everything on this page comes from the database on this PC. Only this PC can open it.</p>
  </div></div>`;
}

// ====================================================================== app
function App() {
  const route = useRoute();
  const [meetings, setMeetings] = useState(null);
  const [status, setStatus] = useState(null);
  const [openCount, setOpenCount] = useState(null);
  const [taskCount, setTaskCount] = useState(0);
  const [drawer, setDrawer] = useState(false);
  const [tick, setTick] = useState(0);
  const searchRef = useRef();
  const refresh = useCallback(() => setTick((t) => t + 1), []);

  usePoll(async (alive) => {
    const [ms, st, acts, tk] = await Promise.all([api("/api/meetings"), api("/api/status"), api("/api/actions?status=open"),
      api("/api/tasks").catch(() => null)]);
    if (!alive()) return;
    setMeetings(ms); setStatus(st); setOpenCount(acts.length);
    if (tk) setTaskCount(tk.tasks.filter((t) => ["queued", "held", "running"].includes(t.status) || t.review?.status === "review").length);
  }, status?.live ? 4000 : 15000, [tick, !!status?.live]);

  // Home: open the newest meeting.
  useEffect(() => {
    if (route.page === "home" && meetings?.length) go(`#/m/${meetings[0].id}`, true);
  }, [route.page, meetings?.length]);

  useEffect(() => {
    const on = (e) => {
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable;
      if (e.key === "/" && !typing) { e.preventDefault(); searchRef.current?.focus(); searchRef.current?.select(); }
      else if (e.key === "Escape") setDrawer(false);
      else if ((e.key === "j" || e.key === "k") && !typing && !e.ctrlKey && !e.metaKey && meetings?.length) {
        const i = meetings.findIndex((m) => m.id === route.id);
        const n = Math.max(0, Math.min(meetings.length - 1, (i < 0 ? -1 : i) + (e.key === "j" ? 1 : -1)));
        go(`#/m/${meetings[n].id}`);
      }
    };
    addEventListener("keydown", on);
    return () => removeEventListener("keydown", on);
  }, [meetings, route.id]);

  let main;
  if (route.page === "actions") main = html`<${ActionsPage} onCount=${refresh} />`;
  else if (route.page === "tasks") main = html`<${TasksPage} id=${route.id} onCount=${refresh} />`;
  else if (route.page === "mind") main = html`<${MindPage} />`;
  else if (route.page === "kb") main = html`<${KnowledgePage} key=${`${route.source}-${route.meeting}`} route=${route} />`;
  else if (route.page === "search") main = html`<${SearchPage} q=${route.q} />`;
  else if (route.page === "meeting") main = html`<${MeetingView} key=${route.id} id=${route.id} line=${route.line} status=${status} onMeetingChanged=${refresh} />`;
  else if (meetings && !meetings.length) main = html`<${Welcome} />`;
  else main = null;

  return html`<div class="app">
    <${TopBar} route=${route} status=${status} setStatus=${setStatus} searchRef=${searchRef} onMenu=${() => setDrawer(!drawer)} />
    <div class="body">
      <${Sidebar} meetings=${meetings} route=${route} open=${drawer} openCount=${openCount} taskCount=${taskCount} onPick=${() => setDrawer(false)} />
      <div class=${`scrim ${drawer ? "open" : ""}`} onClick=${() => setDrawer(false)}></div>
      <main class="main">${main}</main>
    </div>
    <${Toast} />
  </div>`;
}

try {
  const t = store.get("bananas-theme", "system");
  if (t !== "system") document.documentElement.setAttribute("data-theme", t);
} catch { /* ignore */ }
render(html`<${App} />`, document.getElementById("root"));
