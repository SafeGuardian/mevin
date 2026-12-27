"use strict";
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fmt = ms => ms ? new Date(ms).toLocaleString("ru-RU", {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"}) : "—";
const hm = ms => ms ? new Date(ms).toLocaleTimeString("ru-RU", {hour: "2-digit", minute: "2-digit"}) : "";
const icon = (n, cls = "") => `<span class="ms ${cls}">${n}</span>`;
const S = {chatId: null, poll: null, chats: [], running: [], settings: null, lastHtml: "", drawer: false, input: ""};

async function api(path, opts = {}) {
  const o = {method: opts.method || "GET", headers: {}, credentials: "same-origin"};
  if (opts.body !== undefined) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(opts.body); }
  const r = await fetch(path, o);
  if (r.status === 401 && path !== "/api/login") { showLogin(); throw new Error("Нужен вход"); }
  const t = await r.text();
  let d = null; try { d = t ? JSON.parse(t) : null; } catch { d = t; }
  if (!r.ok) throw new Error(d?.detail || r.statusText);
  return d;
}
function toast(t) { const e = $("#toast"); e.textContent = t; e.classList.remove("hidden"); clearTimeout(toast.t); toast.t = setTimeout(() => e.classList.add("hidden"), 3500); }

// ---------- theme ----------
function applyTheme() {
  const t = localStorage.theme || "dark";
  const dark = t === "dark" || (t === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}
applyTheme();
const isDark = () => document.documentElement.dataset.theme === "dark";

// ---------- mascot & logo (same geometry as the Android Canvas) ----------
let gid = 0;
function mascot(size, ring = true, animate = true) {
  const id = "m" + (++gid), cx = 50, cy = 50, r = ring ? 30 : 46, dark = isDark();
  const body = dark ? ["#9C8BFF", "#4B2FC9", "#140A45"] : ["#EAF0FF", "#C9D8FF", "#A9BFFF"];
  const eye = dark ? "#fff" : "#1B1F3B", acc = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#8B6CFF";
  const rx = r * 1.75, ry = r * 0.42, pt = a => [cx + rx * Math.cos(a * Math.PI / 180), cy + ry * Math.sin(a * Math.PI / 180)];
  const [x1, y1] = pt(10), [x2, y2] = pt(170);
  const ew = r * 0.32;
  const eyes = [-0.36, 0.36].map(dx => {
    const ex = cx + dx * r, ey = cy - r * 0.02 + ew * 0.05, erx = ew / 2, ery = ew * 0.4;
    const a = d => [ex + erx * Math.cos(d * Math.PI / 180), ey + ery * Math.sin(d * Math.PI / 180)];
    const [ax, ay] = a(200), [bx, by] = a(340);
    return `<path d="M${ax} ${ay}A${erx} ${ery} 0 0 1 ${bx} ${by}" fill="none" stroke="${eye}" stroke-width="2.2" stroke-linecap="round"/>`;
  }).join("");
  return `<svg width="${size}" height="${size}" viewBox="0 0 100 100" style="overflow:visible;flex:none"><defs>
    <radialGradient id="${id}g" cx="${cx}" cy="${cy}" r="${r * 1.8}" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="${acc}" stop-opacity="${dark ? .45 : .25}"/><stop offset="1" stop-color="${acc}" stop-opacity="0"/></radialGradient>
    <radialGradient id="${id}b" cx="${cx - r * .35}" cy="${cy - r * .45}" r="${r * 1.6}" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="${body[0]}"/><stop offset=".5" stop-color="${body[1]}"/><stop offset="1" stop-color="${body[2]}"/></radialGradient></defs>
    <g class="${animate ? "mascot-bob" : ""}"><circle cx="${cx}" cy="${cy}" r="${r * 1.8}" fill="url(#${id}g)"/>
    ${ring ? `<ellipse cx="${cx}" cy="${cy}" rx="${rx}" ry="${ry}" transform="rotate(-14 ${cx} ${cy})" fill="none" stroke="${acc}" stroke-opacity=".55" stroke-width="1.2"/>` : ""}
    <circle cx="${cx}" cy="${cy}" r="${r}" fill="url(#${id}b)" stroke="#fff" stroke-opacity="${dark ? .18 : .6}" stroke-width=".8"/>
    ${ring ? `<path d="M${x1} ${y1}A${rx} ${ry} 0 0 1 ${x2} ${y2}" transform="rotate(-14 ${cx} ${cy})" fill="none" stroke="${acc}" stroke-opacity=".8" stroke-width="1.4" stroke-linecap="round"/>` : ""}
    ${eyes}</g></svg>`;
}
function logo(size = 20) {
  const w = size * 1.4, h = size * 0.9, id = "l" + (++gid);
  return `<span class="row" style="gap:8px"><svg width="${w}" height="${h}" viewBox="${-h * .15} ${-h * .15} ${w + h * .3} ${h * 1.3}"><defs><linearGradient id="${id}"><stop offset="0" stop-color="#6E8BFF"/><stop offset=".5" stop-color="#B06BFF"/><stop offset="1" stop-color="#7C5CFF"/></linearGradient></defs>
    <path d="M0 ${h * .85}C${w * .2} 0 ${w * .38} 0 ${w * .52} ${h * .5}C${w * .64} ${h * .95} ${w * .82} ${h * .9} ${w} ${h * .12}" fill="none" stroke="url(#${id})" stroke-width="${h * .24}" stroke-linecap="round"/></svg>
    <span style="font-size:${size}px;font-weight:600">Mirage</span></span>`;
}

// ---------- components ----------
const navRow = (ic, title, sub, {go, trailing = "", arrow = true, attrs = ""} = {}) =>
  `<div class="navrow ${go ? "click" : ""}" ${go ? `data-go="${esc(go)}"` : ""} ${attrs}><div class="tile">${icon(ic)}</div><div class="grow"><div class="nr-t">${esc(title)}</div>${sub ? `<div class="nr-s">${esc(sub)}</div>` : ""}</div>${trailing}${go && arrow ? icon("chevron_right", "chev") : ""}</div>`;
const sw = (on, attrs = "") => `<button class="sw ${on ? "on" : ""}" ${attrs}></button>`;
const toggleRow = (ic, title, sub, on, attrs) => `<div class="navrow click" ${attrs}><div class="tile">${icon(ic)}</div><div class="grow"><div class="nr-t">${esc(title)}</div>${sub ? `<div class="nr-s">${esc(sub)}</div>` : ""}</div>${sw(on)}</div>`;
const card = rows => `<div class="glass">${rows.filter(Boolean).join('<div class="divider"></div>')}</div>`;
const field = (id, label, value = "", type = "text", extra = "") => `<label class="field"><span>${esc(label)}</span><input id="${id}" type="${type}" value="${esc(value)}" ${extra}></label>`;
const area = (id, label, value = "", rows = 4, cls = "") => `<label class="field"><span>${esc(label)}</span><textarea id="${id}" rows="${rows}" class="${cls}">${esc(value)}</textarea></label>`;
const sect = t => `<div class="sect">${esc(t)}</div>`;
const pill = (t, ok) => `<span class="spill ${ok ? "on" : "off"}">${esc(t)}</span>`;

function page(title, body, {back = true, actions = ""} = {}) {
  stopPoll();
  $("#view").innerHTML = `<div class="page"><div class="ptop">${back ? `<button class="ib" data-back>${icon("arrow_back")}</button>` : ""}<h1>${esc(title)}</h1>${actions}</div><div class="pbody"><div class="inner">${body}</div></div></div>`;
}
function dialog(html) { $("#dialogBody").innerHTML = html; $("#dialog").classList.remove("hidden"); }
function closeDialog() { $("#dialog").classList.add("hidden"); }
$("#dialog").addEventListener("mousedown", e => { if (e.target.id === "dialog") closeDialog(); });

function md(src) {
  const blocks = [];
  let s = esc(src || "").replace(/```(\w*)\n?([\s\S]*?)(```|$)/g, (_, l, c) => { blocks.push(`<pre><code>${c}</code></pre>`); return `\u0000${blocks.length - 1}\u0000`; });
  s = s.replace(/`([^`\n]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<i>$2</i>").replace(/(^|\s)_([^_\n]+)_/g, "$1<i>$2</i>")
    .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  const out = []; let list = null, table = null;
  const flush = () => { if (list) { out.push(`<${list.t}>${list.items.map(i => `<li>${i}</li>`).join("")}</${list.t}>`); list = null; } if (table) { out.push(`<table>${table.map((r, i) => `<tr>${r.map(c => i ? `<td>${c}</td>` : `<th>${c}</th>`).join("")}</tr>`).join("")}</table>`); table = null; } };
  let para = [];
  const flushP = () => { if (para.length) { out.push(`<p>${para.join("<br>")}</p>`); para = []; } };
  for (const line of s.split("\n")) {
    let m;
    if (/^\s*\|.*\|\s*$/.test(line)) { flushP(); if (list) flush(); if (/^\s*\|[\s:|-]+\|\s*$/.test(line)) continue; (table ||= []).push(line.trim().slice(1, -1).split("|").map(c => c.trim())); continue; }
    if ((m = line.match(/^\s*[-*+] (.*)$/)) || (m = line.match(/^\s*\d+[.)] (.*)$/))) { flushP(); if (table) flush(); const t = /^\s*\d/.test(line) ? "ol" : "ul"; if (!list || list.t !== t) { flush(); list = {t, items: []}; } list.items.push(m[1]); continue; }
    flush();
    if ((m = line.match(/^(#{1,6}) (.*)$/))) { flushP(); out.push(`<h${Math.min(m[1].length + 1, 4)}>${m[2]}</h${Math.min(m[1].length + 1, 4)}>`); continue; }
    if (!line.trim()) { flushP(); continue; }
    para.push(line);
  }
  flushP(); flush();
  return out.join("").replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[i]);
}

// ---------- routing ----------
const TABS = [["chat", "Чат", "chat_bubble"], ["caps", "Возможности", "auto_awesome"], ["memory", "Память", "psychology"], ["profile", "Профиль", "person"]];
function renderRail() {
  const cur = (location.hash.slice(1) || "chat").split("/")[0];
  const tab = TABS.some(t => t[0] === cur) ? cur : ({connection: "caps", mcp: "caps", files: "caps", tasks: "caps", devices: "caps", skills: "caps", kb: "memory", agent: "profile", group: "chat", agentedit: "caps", agents: "caps", vault: "caps", vaultedit: "caps"}[cur] || "chat");
  $("#rail").innerHTML = `<div class="brand">${mascot(44, false, false)}</div>` + TABS.map(([k, t, ic]) =>
    `<a class="tab ${k === tab ? "sel" : ""}" href="#${k}"><span class="pill">${icon(ic, k === tab ? "fill" : "")}</span>${t}</a>`).join("");
}
function go(h) { if (location.hash.slice(1) === h) route(); else location.hash = h; }
window.addEventListener("hashchange", () => route());
function route() {
  closeDialog(); renderRail(); document.body.classList.remove("inchat");
  const [r, ...rest] = (location.hash.slice(1) || "chat").split("/");
  const arg = rest.map(decodeURIComponent).join("/");
  const fn = {chat: () => chatView(arg || null), caps, memory, profile, connection, mcp, mcpedit: () => mcpEdit(arg), agents, agentedit: () => agentEdit(arg), group: () => groupPage(arg), vault, vaultedit: () => vaultEdit(arg), files: () => files(arg), skills, skill: () => skillEdit(arg), kb: () => kbEdit(arg), agent: agentProfile, tasks, devices}[r] || (() => chatView(null));
  fn().catch(e => toast(e.message));
}
document.addEventListener("click", e => {
  const g = e.target.closest("[data-go]"); if (g && !e.target.closest(".sw,button:not([data-go])")) return go(g.dataset.go);
  if (e.target.closest("[data-back]")) history.length > 1 ? history.back() : go("caps");
});

// ---------- login ----------
function showLogin() { $("#app").classList.add("hidden"); $("#login").classList.remove("hidden"); $("#loginMascot").innerHTML = mascot(160); $("#loginLogo").innerHTML = logo(26); }
$("#loginForm").onsubmit = async e => {
  e.preventDefault();
  try { await api("/api/login", {method: "POST", body: {password: $("#password").value}}); boot(); } catch (err) { $("#loginErr").textContent = err.message; }
};
async function boot() {
  try { await api("/api/me"); } catch { return; }
  $("#login").classList.add("hidden"); $("#app").classList.remove("hidden");
  S.settings = await api("/api/settings");
  await refreshChats();
  route();
}
async function refreshChats() {
  const [list, me] = await Promise.all([api("/api/chats"), api("/api/me")]);
  S.chats = list.sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0)); S.running = me.running;
  renderDrawerList();
}

// ---------- chat ----------
const TOOL_TITLES = {fs_list: "Просмотр папки", fs_read: "Чтение файла", fs_view_image: "Просмотр изображения", fs_search: "Поиск по файлам", fs_write: "Запись файла", fs_mkdir: "Создание папки", fs_rename: "Переименование", fs_delete: "Удаление", memory_update: "Обновление памяти", kb_read: "Чтение базы знаний", kb_write: "Запись в базу знаний", skill_load: "Загрузка навыка", skill_save: "Сохранение навыка", web_fetch: "Загрузка страницы", web_search: "Поиск в интернете", shell_exec: "Терминал"};
const toolTitle = n => TOOL_TITLES[n] || (n?.startsWith("mcp_") ? "MCP: " + n.slice(4).replace("__", " → ") : n);
const toolIcon = n => n.startsWith("fs_view") ? "image" : n.startsWith("fs_search") ? "search" : /^fs_(write|mkdir)/.test(n) ? "note_add" : n.startsWith("fs_delete") ? "delete" : n.startsWith("fs_") ? "folder" : n.startsWith("memory") ? "psychology" : n.startsWith("skill") ? "auto_awesome" : n.startsWith("kb_") ? "menu_book" : n.startsWith("web") ? "language" : n.startsWith("mcp_") ? "hub" : n.startsWith("shell") ? "terminal" : "build";
const parseArgs = a => { try { return JSON.parse(a || "{}"); } catch { return null; } };
function argSummary(a) { const o = parseArgs(a); if (!o) return a || ""; const k = ["path", "query", "url", "name", "from", "mode", "command"].find(k => o[k] != null); const v = k ? o[k] : Object.values(o)[0]; return String(typeof v === "string" ? v : JSON.stringify(v ?? "")).replace(/\n/g, " "); }
function prettyArgs(a) { const o = parseArgs(a); if (!o) return a || ""; return Object.entries(o).map(([k, v]) => { const s = typeof v === "string" ? v : JSON.stringify(v); return `${k}: ${s.length > 600 ? s.slice(0, 600) + "…" : s}`; }).join("\n"); }
const SLASH = [["/compress", "сжать контекст"], ["/compact", "сжать контекст"], ["/сжать", "сжать контекст"]];
const SUGG = ["Проанализируй мою папку и сделай сводку", "Что ты обо мне помнишь?", "Какие у тебя есть инструменты?"];

function renderDrawerList() {
  const l = $("#dlist"); if (!l) return;
  const top = S.chats.filter(c => !c.parentId), ids = ["main", ...(S.settings?.agents || []).map(a => a.id)], by = {};
  for (const c of top.filter(c => !c.members?.length)) (by[ids.includes(c.agentId) ? c.agentId : "main"] ||= []).push(c);
  for (const k in by) by[k].sort((a, b) => lastAt(b) - lastAt(a));
  const cur = S.chats.find(c => c.id === S.chatId);
  const row = (attrs, av, title, [sub, acc], t, sel, extra = "") => `<div class="trow ${sel ? "sel" : ""}" ${attrs}>${av}<div class="tc"><div class="tl"><span class="tt">${esc(title)}</span><span class="tm">${listTime(t)}</span></div><div class="tl"><span class="ts ${acc ? "acc" : ""}">${esc(sub)}</span>${extra}</div></div></div>`;
  const del = id => `<button class="ib sm" data-delchat="${esc(id)}" title="Удалить">${icon("delete")}</button>`;
  if (S.topicsOf) {
    const w = who(S.topicsOf), list = by[w.id] || [];
    l.innerHTML = `<div class="thead"><button class="ib" data-topback>${icon("arrow_back")}</button>${memberAv(w.id, 32)}<span class="grow ell">${esc(w.name)}</span></div>` +
      row(`data-newtopic="${esc(w.id)}"`, `<span class="av" style="width:44px;height:44px;background:color-mix(in srgb,var(--accent) 18%,transparent);color:var(--accent)">${icon("add_comment")}</span>`, "Новая тема", [`Начать новый разговор с ${w.name}`, false], 0, !S.chatId && (S.newAgent || "main") === w.id) +
      list.map(c => row(`data-chat="${esc(c.id)}"`, avatar(c.title, "", c.id, 44), c.title || "Новый чат", preview(c), lastAt(c), c.id === S.chatId, del(c.id))).join("");
    return;
  }
  const q = ($("#dq")?.value || "").trim().toLowerCase();
  const items = [...ids.map(id => ({agent: id, t: by[id]?.[0] ? lastAt(by[id][0]) : 0})), ...top.filter(c => c.members?.length).map(c => ({group: c, t: lastAt(c)}))]
    .sort((a, b) => b.t - a.t || (a.agent === "main" ? -1 : 1))
    .filter(it => !q || (it.group ? it.group.title : who(it.agent).name).toLowerCase().includes(q));
  l.innerHTML = items.map(it => {
    if (it.group) { const g = it.group; return row(`data-chat="${esc(g.id)}"`, avatar(g.title, g.avatar, g.id, 50, false, true), g.title || "Группа", preview(g), it.t, g.id === S.chatId, del(g.id)); }
    const w = who(it.agent), list = by[w.id] || [], f = list[0];
    let pv = [firstLine(w.role) || "Начните разговор", false];
    if (f) { const busy = list.find(c => S.running.includes(c.id)); pv = preview(busy || f); if (list.length > 1 && !pv[1]) pv[0] = `${f.title}: ${pv[0]}`; }
    const sel = cur ? !cur.members?.length && (ids.includes(cur.agentId) ? cur.agentId : "main") === w.id : !S.chatId && S.inchat && (S.newAgent || "main") === w.id;
    return row(`data-agentrow="${esc(w.id)}"`, memberAv(w.id, 50), w.name, pv, it.t, sel, list.length > 1 ? `<span class="tb">${plural(list.length, "тема", "темы", "тем")}</span>` : "");
  }).join("") || '<div class="dim small" style="padding:8px 16px">Ничего не найдено</div>';
}
function openNew(agent) { S.newMembers = null; S.newAgent = agent && agent !== "main" ? agent : null; S.composing = true; S.input = ""; go("chat"); }

async function chatView(id) {
  stopPoll(); S.chatId = id; S.lastHtml = "";
  const s = S.settings || {};
  S.inchat = !!id || !!S.composing; S.composing = false;
  if (id) { const c = S.chats.find(x => x.id === id); if (c && !c.members?.length) S.topicsOf = (S.chats.filter(x => !x.parentId && !x.members?.length && (x.agentId || null) === (c.agentId || null)).length > 1) ? (c.agentId || "main") : null; else if (c) S.topicsOf = null; }
  document.body.classList.toggle("inchat", S.inchat);
  $("#view").innerHTML = `<div class="chatwrap ${S.inchat ? "inchat" : ""}">
    <aside class="drawer" id="drawer"><div class="dh"><span class="grow">${logo(20)}</span><button class="ib" id="newGroup" title="Новая группа" style="color:var(--accent)">${icon("group_add")}</button><button class="ib" id="newChat" title="Новый чат" style="color:var(--accent)">${icon("edit")}</button></div>
      <div class="dsearch"><input id="dq" placeholder="Поиск" autocomplete="off"></div><div class="list" id="dlist"></div></aside>
    <div class="chat">
      <div class="chead"><button class="ib onlynarrow" id="menu" title="Назад">${icon("arrow_back")}</button><span id="hav" class="hav">${mascot(40, false, false)}</span><div class="grow" style="margin-left:10px;min-width:0"><div class="name">${esc(s.agentName || "Мой агент")}</div><div class="small dim row" style="gap:0"><span class="dot" id="sdot"></span><span id="stxt"></span></div></div>
        <button class="ib" id="mem" title="Участники чата">${icon("group_add")}</button>
        <button class="ib hidden" id="cmp" title="Сжать контекст"><span class="cmp">${icon("compress")}<span id="cpct"></span></span></button>
        <button class="ib" id="newChat2" title="Новая тема">${icon("add_comment")}</button></div>
      <div class="msgs" id="msgs"><div class="inner" id="mlist"></div></div>
      <div class="slash hidden" id="slash"></div>
      <div class="ibar"><div class="attwrap"><button class="rbtn out" id="attach" title="Прикрепить">${icon("add")}</button><div class="attmenu hidden" id="attmenu"><button class="mi" id="attFile">${icon("image")}Фото или файл</button><button class="mi" id="pollb">${icon("ballot")}Опрос</button></div></div><input type="file" id="file" class="hidden" multiple>
        <div class="ipill"><textarea id="inp" rows="1" placeholder="Сообщение…"></textarea><button class="ib" id="mic" title="Голос">${icon("mic")}</button></div>
        <button class="rbtn" id="send" title="Отправить">${icon("send")}</button></div>
    </div></div>`;
  renderDrawerList();
  const inp = $("#inp");
  inp.value = S.input;
  const autosize = () => { inp.style.height = "auto"; inp.style.height = Math.min(inp.scrollHeight, 150) + "px"; };
  const updSlash = () => { const v = inp.value; const sl = $("#slash"); const mm = S.members?.length && v.match(/(?:^|\s)@([^\s@]*)$/);
    if (mm) { const ms = S.members.map(memberName).filter(n => n.toLowerCase().startsWith(mm[1].toLowerCase())); sl.classList.toggle("hidden", !ms.length); sl.innerHTML = ms.map(n => `<button class="chip" data-mention="${esc(n)}">@${esc(n)}</button>`).join(""); updSend(); return; }
    const show = v.startsWith("/") && !v.includes(" "); sl.classList.toggle("hidden", !show); if (show) sl.innerHTML = SLASH.filter(c => c[0].startsWith(v.trim())).map(([c, d]) => `<button class="chip" data-slash="${c}">${c} — ${d}</button>`).join(""); updSend(); };
  inp.oninput = () => { S.input = inp.value; autosize(); updSlash(); };
  inp.onkeydown = e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } };
  $("#slash").onclick = e => { const m = e.target.closest("[data-mention]"); if (m) { inp.value = S.input = inp.value.replace(/@[^\s@]*$/, "@" + m.dataset.mention + " "); inp.focus(); return updSlash(); } const b = e.target.closest("[data-slash]"); if (b) { inp.value = S.input = b.dataset.slash + " "; inp.focus(); updSlash(); } };
  $("#newChat").onclick = () => openNew(null);
  $("#newChat2").onclick = () => openNew(S.chatId ? (S.members?.length ? null : S.curAgent) : S.newAgent);
  $("#newGroup").onclick = () => groupDialog();
  $("#pollb").onclick = () => { $("#attmenu").classList.add("hidden"); if (!S.isRunning) pollDialog(); };
  $("#attFile").onclick = () => { $("#attmenu").classList.add("hidden"); $("#file").click(); };
  $(".chead .name").onclick = $("#hav").onclick = () => S.members?.length && S.chatId && go("group/" + S.chatId);
  $("#menu").onclick = () => { S.composing = false; S.chatId ? go("chat") : chatView(null); };
  $("#dq").oninput = renderDrawerList;
  $("#dlist").onclick = async e => {
    if (e.target.closest("[data-topback]")) { S.topicsOf = null; return renderDrawerList(); }
    const nt = e.target.closest("[data-newtopic]"); if (nt) return openNew(nt.dataset.newtopic);
    const ar = e.target.closest("[data-agentrow]");
    if (ar) { const aid = ar.dataset.agentrow, ids = ["main", ...(S.settings?.agents || []).map(a => a.id)];
      const list = S.chats.filter(c => !c.parentId && !c.members?.length && (ids.includes(c.agentId) ? c.agentId : "main") === aid);
      if (!list.length) return openNew(aid);
      if (list.length === 1) return go("chat/" + list[0].id);
      S.topicsOf = aid; return renderDrawerList(); }
    const d = e.target.closest("[data-delchat]");
    if (d) { e.stopPropagation(); if (!confirm("Удалить чат?")) return; await api(`/api/chats/${d.dataset.delchat}`, {method: "DELETE"}); await refreshChats(); if (d.dataset.delchat === S.chatId) go("chat"); return; }
    const c = e.target.closest("[data-chat]"); if (c) go("chat/" + c.dataset.chat);
  };
  $("#attach").onclick = e => { e.stopPropagation(); $("#attmenu").classList.toggle("hidden"); };
  document.addEventListener("click", e => { if (!e.target.closest?.(".attwrap")) $("#attmenu")?.classList.add("hidden"); });
  $("#file").onchange = async e => {
    for (const f of e.target.files) { if (f.size > 200000) { toast(`${f.name}: слишком большой для вставки`); continue; } inp.value += `\n\nФайл ${f.name}:\n\`\`\`\n${await f.text()}\n\`\`\``; }
    S.input = inp.value; autosize(); updSend(); e.target.value = "";
  };
  setupMic(inp, () => { S.input = inp.value; autosize(); updSend(); });
  $("#send").onclick = () => S.isRunning ? api(`/api/chats/${S.chatId}/stop`, {method: "POST"}) : send();
  $("#cmp").onclick = async () => { if (!S.chatId) return; await api(`/api/chats/${S.chatId}/compress`, {method: "POST"}).catch(e => toast(e.message)); loadChat(); };
  $("#mlist").onclick = e => {
    const sg = e.target.closest("[data-sugg]"); if (sg) { inp.value = S.input = sg.dataset.sugg; autosize(); updSend(); inp.focus(); return; }
    const h = e.target.closest("[data-toggle]"); if (h) { h.parentElement.classList.toggle("open"); const b = h.parentElement.querySelector(".tbody"); b?.classList.toggle("hidden"); return; }
    const cp = e.target.closest("[data-copy]"); if (cp) { navigator.clipboard.writeText(S.msgs.find(m => m.id === cp.dataset.copy)?.content || ""); toast("Скопировано"); return; }
    const ao = e.target.closest("[data-askopt]"); if (ao) return sendText(ao.dataset.askopt);
    const as = e.target.closest("[data-asksend]"); if (as) { const t = askAnswer(as.closest("[data-ask]")); if (t) sendText(t); else toast("Заполните ответ"); return; }
    const sp = e.target.closest("[data-speak]"); if (sp) return speak(S.msgs.find(m => m.id === sp.dataset.speak));
    const rt = e.target.closest("[data-retry]"); if (rt) { api(`/api/chats/${S.chatId}/send`, {method: "POST", body: {text: ""}}).then(loadChat).catch(e => toast(e.message)); }
  };
  autosize(); updSlash();
  S.msgs = [];
  if (!id) { renderMsgs(null); setStatus(false); return; }
  await loadChat();
}
function updSend() {
  const b = $("#send"); if (!b) return;
  b.innerHTML = icon(S.isRunning ? "stop" : "send");
  b.disabled = !S.isRunning && !$("#inp").value.trim();
  b.title = S.isRunning ? "Стоп" : "Отправить";
}
function setStatus(running) {
  S.isRunning = running;
  $("#sdot").style.background = running ? "var(--accent)" : "var(--ok)";
  $("#stxt").textContent = running ? "печатает…" : "Онлайн";
  updSend();
}
async function send() {
  const inp = $("#inp"); const t = inp.value.trim(); if (!t || S.isRunning) return;
  if (!S.chatId) { const c = await api("/api/chats", {method: "POST", body: S.newMembers?.length ? {members: S.newMembers} : {agentId: S.newAgent || null}}); S.chatId = c.id; S.newMembers = null; history.replaceState(null, "", "#chat/" + c.id); }
  inp.value = S.input = ""; inp.style.height = "auto"; $("#slash").classList.add("hidden");
  try {
    if (SLASH.some(c => c[0] === t)) await api(`/api/chats/${S.chatId}/compress`, {method: "POST"});
    else await api(`/api/chats/${S.chatId}/send`, {method: "POST", body: {text: t}});
  } catch (e) { inp.value = S.input = t; toast(e.message); }
  await refreshChats(); loadChat();
}
function sendText(t) { const inp = $("#inp"); if (!inp || S.isRunning) return; inp.value = S.input = t; send(); }
function askArgs(m) { try { return JSON.parse(m.toolArgs || "{}"); } catch { return {}; } }
function askHtml(m) {
  const a = askArgs(m), i = S.msgs.indexOf(m), ans = S.msgs.slice(i + 1).find(x => x.role === "user" && !x.pinnedCopy);
  const prev = S.msgs.slice(0, i).reverse().find(x => x.role === "assistant");
  const opts = (a.options || []).map(String), fields = (a.fields || []).map(String);
  const kind = ["choice", "multi", "text", "form"].includes(a.kind) ? a.kind : fields.length ? "form" : opts.length ? "choice" : "text";
  const dis = S.isRunning ? "disabled" : "";
  const btn = `<button class="btn tonal" data-asksend ${dis}>${icon("send")}Ответить</button>`;
  const other = `<div class="row aorow"><input class="aother" placeholder="Свой вариант" ${dis}>${kind === "choice" ? `<button class="ib" data-asksend ${dis}>${icon("send")}</button>` : ""}</div>`;
  let body;
  if (ans) body = `<div class="ansd">${icon("check_circle", "fill")}<span>${esc(ans.content)}</span></div>`;
  else if (kind === "choice") body = opts.map(o => `<button class="aopt" data-askopt="${esc(o)}" ${dis}>${esc(o)}</button>`).join("") + (a.allowOther || !opts.length ? other : "");
  else if (kind === "multi") body = opts.map(o => `<label class="aopt"><input type="checkbox" value="${esc(o)}" ${dis}><span>${esc(o)}</span></label>`).join("") + (a.allowOther ? other : "") + btn;
  else if (kind === "form") body = fields.map(f => `<label class="field"><span>${esc(f)}</span><input data-f="${esc(f)}" ${dis}></label>`).join("") + btn;
  else body = `<textarea class="atext" rows="2" placeholder="Ваш ответ" ${dis}></textarea>` + btn;
  const kl = {choice: "Выберите вариант", multi: "Можно выбрать несколько", form: "Заполните форму", text: "Напишите ответ"}[kind];
  return `<div class="amsg">${memberAv(prev?.agentId || S.curAgent || "main", 32)}<div class="col"><div class="askcard glass" data-ask="${esc(m.id)}" data-kind="${kind}"><div class="aq">${icon("help")}<span>${esc(a.question || "")}</span></div>${ans ? "" : `<div class="dim small">${kl}</div>`}${body}</div></div></div>`;
}
function askAnswer(card) {
  const k = card.dataset.kind, other = card.querySelector(".aother")?.value.trim() || "";
  if (k === "multi") { const v = [...card.querySelectorAll("input[type=checkbox]:checked")].map(x => x.value).concat(other ? [other] : []); return v.length ? "Выбрано: " + v.join(", ") : ""; }
  if (k === "form") { const v = [...card.querySelectorAll("[data-f]")].map(x => [x.dataset.f, x.value.trim()]); return v.some(x => x[1]) ? v.map(([f, x]) => `${f}: ${x || "—"}`).join("\n") : ""; }
  if (k === "text") return card.querySelector(".atext")?.value.trim() || "";
  return other;
}
function pollHtml(m) {
  const p = m.poll, vs = Object.entries(p.votes || {}), n = vs.length, total = Math.max(S.members?.length || 0, n);
  const rows = (p.options || []).map((o, i) => {
    const by = vs.filter(([, v]) => (v.choice || []).includes(i)), pct = n ? Math.round(by.length * 100 / n) : 0;
    return `<div class="popt"><div class="pbar" style="width:${pct}%"></div><div class="prow"><b class="ppct">${pct}%</b><span class="grow">${esc(o)}</span><span class="pav">${by.map(([id]) => memberAv(id, 22)).join("")}</span></div></div>`;
  }).join("");
  const reasons = vs.filter(([, v]) => v.reason).map(([id, v]) => `<div class="preason">${memberAv(id, 22)}<span><b style="color:${avColor(who(id).id)}">${esc(v.author || who(id).name)}</b> ${esc(v.reason)}</span></div>`).join("");
  const st = S.isRunning && n < total ? `<div class="dim small row"><span class="spin dimc"></span>Агенты голосуют… ${n}/${total}</div>` : `<div class="dim small">${plural(n, "голос", "голоса", "голосов")}</div>`;
  return `<div class="umsg"><div class="pollcard glass"><div class="pq">${icon("ballot")}<span>${esc(p.question)}</span></div><div class="dim small">${p.multi ? "Опрос, несколько вариантов" : "Опрос"}</div>${rows}${st}${reasons}</div><div class="time">${hm(m.createdAt)}</div></div>`;
}
function pollDialog() {
  if (!S.chatId) return;
  const opt = i => `<label class="field"><span>Вариант ${i}</span><input data-po></label>`;
  dialog(`<div class="dtitle">Новый опрос</div><div class="dim small" style="margin-bottom:8px">Агенты группы проголосуют и коротко объяснят свой выбор.</div>${field("pQ", "Вопрос")}<div id="pO">${opt(1)}${opt(2)}</div><button class="btn text" id="pAdd">${icon("add")}Добавить вариант</button>
    <label class="row small" style="margin:10px 0;gap:8px"><input type="checkbox" id="pM" style="width:auto">Можно выбрать несколько</label><div class="dacts"><button class="btn text" onclick="closeDialog()">Отмена</button><button class="btn text" id="pOk">Создать</button></div>`);
  $("#pAdd").onclick = () => { const n = $$("#pO [data-po]").length; if (n < 10) $("#pO").insertAdjacentHTML("beforeend", opt(n + 1)); if (n + 1 >= 10) $("#pAdd").classList.add("hidden"); };
  $("#pOk").onclick = async () => {
    const q = $("#pQ").value.trim(), o = $$("#pO [data-po]").map(x => x.value.trim()).filter(Boolean);
    if (!q || o.length < 2) return toast("Нужен вопрос и хотя бы 2 варианта");
    try { await api(`/api/chats/${S.chatId}/poll`, {method: "POST", body: {question: q, options: o, multi: $("#pM").checked}}); closeDialog(); await refreshChats(); loadChat(); } catch (e) { toast(e.message); }
  };
}
async function loadChat() {
  const id = S.chatId; if (!id) return;
  stopPoll();
  let c; try { c = await api(`/api/chats/${id}`); } catch (e) { if (S.chatId === id) { toast(e.message); go("chat"); } return; }
  if (S.chatId !== id || !$("#mlist")) return;
  S.msgs = c.messages || [];
  setStatus(!!c.running);
  const sa = S.msgs.map(m => m.role).lastIndexOf("summary");
  const used = Math.round(S.msgs.slice(Math.max(0, sa)).reduce((n, m) => n + (m.content?.length || 0) + (m.toolArgs?.length || 0), 0) * 100 / Math.max(1, S.settings?.contextChars || 60000));
  $("#cmp").classList.toggle("hidden", !S.msgs.some(m => m.role === "user"));
  $("#cmp").disabled = !!c.running;
  $("#cpct").textContent = Math.min(used, 999) + "%"; $("#cpct").style.color = used >= 85 ? "var(--warn)" : "";
  renderMsgs(c);
  S.poll = setTimeout(loadChat, c.running ? 800 : 4000);
}
function setHead(c) {
  if (c) { S.members = c.members || []; S.curAgent = c.agentId || null; }
  const g = c?.members?.length, w = who(c ? c.agentId : S.newAgent), nm = $(".chead .name"), hv = $("#hav");
  const key = g ? `g${c.title}${c.avatar}` : `a${w.id}${w.avatar}${w.name}`;
  if (hv && hv.dataset.k !== key) { hv.dataset.k = key; hv.innerHTML = g ? avatar(c.title || "Группа", c.avatar, c.id, 40, false, true) : memberAv(w.id, 40); }
  if (nm && !(!c && S.newMembers?.length)) nm.textContent = g ? (c.title || "Группа") : w.name;
  hv?.classList.toggle("click", !!g);
  $("#pollb")?.classList.toggle("hidden", !(g && c?.id));
}
function renderMsgs(c) {
  const box = $("#msgs"), list = $("#mlist");
  setHead(c);
  if (!c || !S.msgs.length) {
    const ew = who(c ? c.agentId : S.newAgent), eg = c?.members?.length || (!c && S.newMembers?.length);
    const html = `<div class="empty">${eg || ew.id === "main" && !ew.avatar ? mascot(180) : `<div style="margin:30px 0 10px">${memberAv(ew.id, 120)}</div>`}<h2>${eg ? "Привет! Чем помочь?" : esc(ew.name) + " на связи"}</h2>${!eg && ew.id !== "main" && ew.role ? `<div class="dim small" style="max-width:480px;text-align:center;margin-bottom:6px">${esc(firstLine(ew.role).slice(0, 160))}</div>` : ""}<div class="dim small">Работаю с файлами, MCP, памятью и терминалом на сервере</div><div style="height:20px"></div>${SUGG.map(s => `<div class="glass sugg" data-sugg="${esc(s)}">${esc(s)}</div>`).join("")}</div>`;
    if (S.lastHtml !== "empty" + ew.id + eg) { list.innerHTML = html; S.lastHtml = "empty" + ew.id + eg; }
    list.style.height = "100%"; return;
  }
  list.style.height = "";
  S.chatTitle = c.title;
  if (S.members.length && !S.isRunning) $("#stxt").textContent = `${plural(S.members.length, "участник", "участника", "участников")} • ${S.members.map(memberName).join(", ")}`;
  const open = new Set($$("#mlist .open").map(e => e.dataset.k));
  const parts = [`<div class="date">${new Date(c.createdAt || S.msgs[0].createdAt || Date.now()).toLocaleDateString("ru-RU", {day: "numeric", month: "long"})}</div>`];
  S.openSet = open; S.subs = c.subchats || {};
  for (const m of S.msgs) parts.push(msgHtml(m, open.has(m.id)));
  const last = S.msgs[S.msgs.length - 1];
  if (S.isRunning && last?.role === "tool" && last.toolStatus === "DONE") parts.push('<div class="thinking"><span class="spin"></span>Думает…</div>');
  const html = parts.join("");
  if (html === S.lastHtml) return;
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 150;
  list.innerHTML = html; S.lastHtml = html;
  if (atBottom) box.scrollTop = box.scrollHeight;
}
function msgHtml(m, open) {
  const k = `data-k="${esc(m.id)}"`;
  switch (m.role) {
    case "user": if (m.poll) return pollHtml(m);
      return `<div class="umsg">${m.content?.trim() ? `<div class="ububble">${esc(m.content)}</div>` : ""}${m.images?.length ? `<div class="dim small">${icon("image")} ${m.images.length}</div>` : ""}<div class="time">${hm(m.createdAt)}</div></div>`;
    case "assistant": {
      if (!m.content?.trim() && !m.reasoning?.trim() && !m.streaming) return "";
      const aw = who(m.agentId || S.curAgent);
      let h = m.author || S.members?.length ? `<div class="small" style="font-weight:600;color:${avColor(aw.id)};padding:2px 0">${esc(m.author || aw.name)}</div>` : "";
      if (m.reasoning?.trim()) h += `<div class="${open ? "open" : ""}" ${k}><div class="reason" data-toggle>${icon("psychology")}${m.streaming && !m.content ? "Думает…" : "Размышления"}${icon(open ? "expand_less" : "expand_more")}</div><div class="rtext tbody ${open ? "" : "hidden"}">${esc(m.reasoning.trim())}</div></div>`;
      if (m.content?.trim()) h += `<div class="acard md">${md(m.content)}</div>`;
      else if (m.streaming && m.notice) h += `<div class="row dim small" style="padding:8px 0"><span class="spin dimc"></span>${esc(m.notice)}</div>`;
      else if (m.streaming && !m.reasoning) h += `<div class="row dim small" style="padding:4px 0"><span class="spin"></span>Думает…</div>`;
      if (!m.streaming && m.content?.trim()) h += `<div class="acts"><span class="time">${hm(m.createdAt)}</span><span class="grow"></span><button class="ib" data-copy="${esc(m.id)}" title="Копировать">${icon("content_copy")}</button><button class="ib" data-speak="${esc(m.id)}" title="Озвучить">${icon(S.speaking === m.id ? "stop_circle" : "volume_up", S.speaking === m.id ? "fill" : "")}</button></div>`;
      return `<div class="amsg">${memberAv(aw.id, 32)}<div class="col">${h}</div></div>`;
    }
    case "tool": {
      const n = m.toolName || "";
      if (n === "delegate_task") return subHtml(m, open, S.subs?.[m.toolCallId]);
      if (n === "ask_user") return askHtml(m);
      const st = {RUNNING: '<span class="spin" style="width:16px;height:16px"></span>', DONE: `<span class="ms fill" style="color:var(--ok);font-size:18px">check_circle</span>`, ERROR: `<span class="ms fill" style="color:var(--err);font-size:18px">error</span>`, DENIED: `<span class="ms" style="color:var(--dim);font-size:18px">block</span>`, PENDING_APPROVAL: `<span class="ms" style="color:var(--warn);font-size:18px">shield</span>`}[m.toolStatus] || "";
      return `<div class="tool"><div class="glass ${open ? "open" : ""}" ${k}><div class="head" data-toggle><div class="tile s32">${icon(toolIcon(n))}</div><div class="grow"><div class="tt">${esc(toolTitle(n))}</div><div class="ts">${esc(argSummary(m.toolArgs))}</div></div>${st}</div>
        <div class="body tbody ${open ? "" : "hidden"}"><pre class="args">${esc(prettyArgs(m.toolArgs))}</pre><pre class="tres">${esc((m.content || "").slice(0, 4000))}</pre></div></div></div>`;
    }
    case "summary": return `<div class="summary ${open ? "open" : ""}" ${k}><div data-toggle><div class="row">${icon("compress")}<b class="grow" style="font-weight:500;font-size:14px">${m.streaming ? "Сжимаю контекст…" : "Контекст сжат"}</b><span class="dim" style="font-size:12px">${esc(m.notice || "")}</span></div>
      <div class="dim" style="font-size:12px;margin-top:2px">${open || m.streaming ? "Модель видит этот конспект вместо сообщений выше" : "Нажмите, чтобы посмотреть конспект"}</div></div><div class="tbody md ${open || m.streaming ? "" : "hidden"}" style="font-size:13px;margin-top:8px">${md(m.content)}</div></div>`;
    case "error": return `<div class="errcard"><div style="font-size:14px">${esc(m.content)}</div><div style="text-align:right"><button class="btn text red" data-retry>${(m.content || "").startsWith("Связь") ? "Продолжить" : "Повторить"}</button></div></div>`;
  }
  return "";
}
const SUB_RE = /^\[Задача от главного агента[^\]]*\]\s*/;
function subHtml(m, open, sc) {
  const k = `data-k="${esc(m.id)}"`, ms = sc?.messages || [], live = !!sc?.running, last = ms[ms.length - 1];
  const steps = ms.filter(x => x.role === "tool").length;
  let title = sc?.title?.replace(/^↳ /, ""); if (!title) { try { title = JSON.parse(m.toolArgs || "{}").title; } catch {} }
  const status = (live ? (last?.role === "tool" && last.toolStatus === "RUNNING" ? toolTitle(last.toolName || "") + "…" : "Думает…")
    : m.toolStatus === "RUNNING" ? "Запускается…" : m.toolStatus === "ERROR" ? "Ошибка" : "Готово") + (steps ? ` · шагов: ${steps}` : "");
  const st = live ? `<button class="ib" data-stopchat="${esc(sc.id)}" title="Остановить">${icon("stop_circle")}</button><span class="spin" style="width:16px;height:16px"></span>`
    : m.toolStatus === "DONE" ? `<span class="ms fill" style="color:var(--ok);font-size:18px">check_circle</span>` : m.toolStatus === "ERROR" ? `<span class="ms fill" style="color:var(--err);font-size:18px">error</span>` : "";
  const body = sc ? ms.map(x => x.role === "user" ? `<div class="dim small subtask">${esc((x.content || "").replace(SUB_RE, ""))}</div>` : msgHtml(x, S.openSet?.has(x.id))).join("")
    : `<pre class="tres">${esc((m.content || "").slice(0, 4000))}</pre>`;
  return `<div class="tool sub"><div class="glass ${open ? "open" : ""}" ${k}><div class="head" data-toggle><div class="tile s32">${icon("groups")}</div><div class="grow"><div class="tt">Субагент · ${esc(title || "подзадача")}</div><div class="ts">${esc(status)}</div></div>${st}${icon(open ? "expand_less" : "expand_more")}</div>
    <div class="body tbody subbody ${open ? "" : "hidden"}">${body}</div></div></div>`;
}
const AVC = ["#E17076", "#FAA774", "#A695E7", "#7BC862", "#6EC9CB", "#65AADD", "#EE7AAE"];
function hashStr(s) { let h = 0; for (let i = 0; i < s.length; i++) h = (Math.imul(31, h) + s.charCodeAt(i)) | 0; return h; }
const avColor = seed => AVC[(hashStr(seed || "main") & 0x7fffffff) % AVC.length];
const initials = n => (n || "").split(/[\s\-_]+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join("") || "?";
const firstLine = s => (s || "").split("\n")[0].trim();
const plural = (n, one, few, many) => `${n} ${n % 10 === 1 && n % 100 !== 11 ? one : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? few : many}`;
function avatar(name, av, seed, size, isMain = false, isGroup = false) {
  const st = `width:${size}px;height:${size}px;`;
  if (!av && isGroup) av = "/static/group.jpg";
  if (av?.startsWith("/static/")) return `<img class="av" style="${st}" src="${esc(av)}" alt="">`;
  if (av?.startsWith("data:image")) return `<img class="av" style="${st}" src="${esc(av)}" alt="">`;
  if (av) return `<span class="av" style="${st}background:${avColor(seed)}38;font-size:${Math.round(size * .5)}px">${esc(av)}</span>`;
  if (isMain) return mascot(size, false, false);
  const c = avColor(seed);
  return `<span class="av" style="${st}background:linear-gradient(135deg,${c},${c}bf);color:#fff;font-weight:600;font-size:${Math.round(size * .38)}px">${esc(initials(name))}</span>`;
}
function who(id) {
  const a = (S.settings?.agents || []).find(x => x.id === id);
  return a ? {id: a.id, name: a.name, avatar: a.avatar || "", role: a.role || ""} : {id: "main", name: S.settings?.agentName || "Мой агент", avatar: S.settings?.agentAvatar || "", role: S.settings?.agentDescription || ""};
}
const memberAv = (id, size) => { const w = who(id); return avatar(w.name, w.avatar, w.id, size, w.id === "main"); };
const memberName = id => who(id).name;
function listTime(t) {
  if (!t) return ""; const d = new Date(t), n = new Date();
  if (d.toDateString() === n.toDateString()) return hm(t);
  if (Date.now() - t < 6 * 864e5) return d.toLocaleDateString("ru-RU", {weekday: "short"});
  return d.toLocaleDateString("ru-RU", d.getFullYear() === n.getFullYear() ? {day: "numeric", month: "short"} : {day: "2-digit", month: "2-digit", year: "2-digit"});
}
const lastAt = c => c.last?.createdAt || c.updatedAt || 0;
function preview(c) {
  if (S.running.includes(c.id)) return [c.members?.length && c.typing ? `${c.typing} печатает…` : "печатает…", true];
  const m = c.last; if (!m) return ["Нет сообщений", false];
  const body = (m.content || "").split("\n").find(x => x.trim())?.trim().replace(/^#+\s*/, "") || "Фото";
  return [(m.role === "user" ? "Вы: " : c.members?.length && m.author ? m.author + ": " : "") + body, false];
}
function avPicker(id, v, name, seed, isMain = false, isGroup = false) {
  return `<div class="avpick" id="${id}"><div class="avprev" title="Загрузить фото">${avatar(name, v, seed, 84, isMain, isGroup)}</div><div class="grow"><label class="field"><span>Эмодзи</span><input class="avemo" maxlength="4" value="${esc(v?.startsWith("data:") ? "" : v || "")}"></label>
    <div class="row"><button class="btn text avphoto">${icon("photo_camera")}Фото</button><button class="btn text avclr">Сбросить</button><input type="file" accept="image/*" class="hidden avfile"></div></div></div>`;
}
function bindAvPicker(id, seed, isMain, name, onChange, isGroup = false) {
  const r = $("#" + id), set = x => { onChange(x); r.querySelector(".avprev").innerHTML = avatar(name(), x, seed, 84, isMain, isGroup); };
  r.querySelector(".avemo").oninput = e => set(e.target.value.trim());
  r.querySelector(".avphoto").onclick = r.querySelector(".avprev").onclick = () => r.querySelector(".avfile").click();
  r.querySelector(".avclr").onclick = () => { r.querySelector(".avemo").value = ""; set(""); };
  r.querySelector(".avfile").onchange = async e => {
    const f = e.target.files[0]; if (!f) return;
    try { const img = await createImageBitmap(f), s = Math.min(img.width, img.height), cv = document.createElement("canvas"); cv.width = cv.height = 192;
      cv.getContext("2d").drawImage(img, (img.width - s) / 2, (img.height - s) / 2, s, s, 0, 0, 192, 192); r.querySelector(".avemo").value = ""; set(cv.toDataURL("image/jpeg", .82)); } catch { toast("Не удалось открыть фото"); }
  };
}
function pickMembers(title, ids, preset, ok, withName, onOk) {
  if (!ids.length) return toast("Все агенты уже здесь. Новых можно создать в «Возможности → Агенты»");
  const cur = new Set(preset);
  const rows = () => ids.map(id => { const w = who(id), on = cur.has(id); return `<div class="mrow ${on ? "sel" : ""}" data-mid="${esc(id)}">${memberAv(id, 36)}<div class="grow" style="min-width:0"><div style="font-size:15px">${esc(w.name)}</div><div class="dim small ell">${esc(firstLine(w.role))}</div></div><span class="ms ck ${on ? "fill" : ""}">${on ? "check_circle" : "radio_button_unchecked"}</span></div>`; }).join("");
  dialog(`<div class="dtitle">${esc(title)}</div>${withName ? field("gN", "Название группы", "") : ""}<div id="gc" style="max-height:52vh;overflow:auto;margin-top:6px">${rows()}</div>
    <div class="row" style="justify-content:flex-end;margin-top:12px"><button class="btn text" id="gX">Отмена</button><button class="btn filled" id="gS">${esc(ok)}</button></div>`);
  $("#gc").onclick = e => { const b = e.target.closest("[data-mid]"); if (!b) return; cur.has(b.dataset.mid) ? cur.delete(b.dataset.mid) : cur.add(b.dataset.mid); $("#gc").innerHTML = rows(); };
  $("#gX").onclick = closeDialog;
  $("#gS").onclick = async () => { const ms = ids.filter(id => cur.has(id)); if (!ms.length) return toast("Отметьте хотя бы одного"); try { await onOk(ms, withName ? $("#gN").value.trim() : ""); closeDialog(); } catch (e) { toast(e.message); } };
}
function groupDialog() {
  const all = ["main", ...(S.settings?.agents || []).map(a => a.id)];
  if (all.length < 2) return toast("Сначала создайте агентов: Возможности → Агенты");
  pickMembers("Новая группа", all, all, "Создать", true, async (ms, title) => { const c = await api("/api/chats", {method: "POST", body: {members: ms, title: title || "Группа"}}); await refreshChats(); go("chat/" + c.id); });
}
async function groupPage(id) {
  S.settings = await api("/api/settings");
  const c = await api(`/api/chats/${id}`), ms = c.members || [];
  let av = c.avatar || "";
  const row = (ic, t, attrs, color = "") => `<div class="navrow click" ${attrs}><div class="tile">${icon(ic)}</div><div class="grow"><div class="nr-t" style="${color ? "color:" + color : ""}">${esc(t)}</div></div></div>`;
  page("Группа", `${avPicker("gAv", av, c.title, c.id, false, true)}${field("gName", "Название группы", c.title || "")}${sect(plural(ms.length, "участник", "участника", "участников"))}
    ${card([row("person_add", "Добавить участника", 'id="gAdd"', "var(--accent)"), ...ms.map(m => { const w = who(m); return `<div class="navrow">${memberAv(m, 40)}<div class="grow" style="min-width:0"><div class="nr-t">${esc(w.name)}</div><div class="nr-s ell">${esc(firstLine(w.role) || (m === "main" ? "главный агент" : "агент"))}</div></div>${ms.length > 1 ? `<button class="ib" data-rm="${esc(m)}" title="Удалить из группы">${icon("person_remove")}</button>` : ""}</div>`; })])}
    <div style="height:14px"></div>${card([row("cleaning_services", "Очистить историю", 'id="gClr"'), row("delete", "Удалить группу", 'id="gDel"', "var(--err)")])}`,
    {actions: '<button class="btn text" id="gSave">Сохранить</button>'});
  bindAvPicker("gAv", c.id, false, () => $("#gName").value || c.title, v => av = v, true);
  const put = members => api(`/api/chats/${id}/members`, {method: "PUT", body: {members}});
  $("#gSave").onclick = async () => { await api(`/api/chats/${id}/members`, {method: "PUT", body: {members: ms, title: $("#gName").value.trim(), avatar: av}}); await refreshChats(); go("chat/" + id); };
  $$("[data-rm]").forEach(b => b.onclick = async () => { if (!confirm(`Удалить ${who(b.dataset.rm).name} из группы? Прошлые сообщения останутся.`)) return; await put(ms.filter(x => x !== b.dataset.rm)); groupPage(id); });
  $("#gAdd").onclick = () => pickMembers("Добавить участников", ["main", ...(S.settings.agents || []).map(a => a.id)].filter(x => !ms.includes(x)), [], "Добавить", false, async add => { await put([...ms, ...add]); groupPage(id); });
  $("#gClr").onclick = async () => { if (!confirm("Очистить историю группы?")) return; await api(`/api/chats/${id}/clear`, {method: "POST"}); toast("История очищена"); };
  $("#gDel").onclick = async () => { if (!confirm(`Удалить группу «${c.title}» и её историю?`)) return; await api(`/api/chats/${id}`, {method: "DELETE"}); await refreshChats(); go("chat"); };
}
function membersDialog() {
  if (S.members?.length && S.chatId) return go("group/" + S.chatId);
  const all = ["main", ...(S.settings?.agents || []).map(a => a.id)];
  const cur = new Set(S.chatId ? (S.members?.length ? S.members : [S.curAgent || "main"]) : (S.newMembers || [S.newAgent || "main"]));
  if (all.length < 2) return toast("Сначала создайте агентов: Возможности → Агенты");
  dialog(`<div class="dtitle">Участники чата</div><div class="dim small" style="margin-bottom:8px">Отметьте агентов, которые будут в этом чате. Если их несколько, ответит тот, к чьей роли относится сообщение, или тот, кого позвали через @имя.</div>
    <div class="chips" id="memc">${all.map(id => `<button class="chip ${cur.has(id) ? "sel" : ""}" data-mid="${esc(id)}">${esc(memberName(id))}</button>`).join("")}</div>
    <div class="row" style="justify-content:flex-end;margin-top:12px"><button class="btn text" id="memX">Отмена</button><button class="btn filled" id="memS">Сохранить</button></div>`);
  $("#memc").onclick = e => { const b = e.target.closest("[data-mid]"); if (!b) return; cur.has(b.dataset.mid) ? cur.delete(b.dataset.mid) : cur.add(b.dataset.mid); b.classList.toggle("sel"); };
  $("#memX").onclick = closeDialog;
  $("#memS").onclick = async () => {
    const ms = all.filter(id => cur.has(id)); if (!ms.length) return toast("Нужен хотя бы один участник");
    const group = ms.length > 1 ? ms : [];
    if (S.chatId) { await api(`/api/chats/${S.chatId}/members`, {method: "PUT", body: {members: group}}); if (!group.length && ms[0] !== "main") toast("Чат снова обычный"); S.lastHtml = ""; await loadChat(); }
    else { S.newMembers = group; S.newAgent = group.length ? null : (ms[0] === "main" ? null : ms[0]); $(".chead .name").textContent = ms.map(memberName).join(", "); }
    closeDialog();
  };
}
document.addEventListener("click", e => {
  if (e.target.closest("#mem")) return membersDialog();
  const ag = e.target.closest("[data-agent]");
  if (ag) { S.newMembers = null; S.newAgent = ag.dataset.agent || null; S.lastHtml = ""; $$("[data-agent]").forEach(x => x.classList.toggle("sel", x === ag)); setHead(null); renderDrawerList(); return; }
  const b = e.target.closest("[data-stopchat]");
  if (b) { e.stopPropagation(); e.preventDefault(); api(`/api/chats/${b.dataset.stopchat}/stop`, {method: "POST"}).catch(err => toast(err.message)); }
}, true);
function stopPoll() { clearTimeout(S.poll); S.poll = null; }

// ---------- voice ----------
function setupMic(inp, after) {
  const R = window.SpeechRecognition || window.webkitSpeechRecognition; const b = $("#mic");
  if (!R) { b.onclick = () => toast("Браузер не поддерживает распознавание речи (нужен Chrome или Edge)"); return; }
  let rec = null;
  b.onclick = () => {
    if (rec) { rec.stop(); return; }
    rec = new R(); rec.lang = S.settings?.speechLang || "ru-RU"; rec.interimResults = true; rec.continuous = false;
    const base = inp.value ? inp.value.trimEnd() + " " : "";
    rec.onresult = e => { inp.value = base + [...e.results].map(r => r[0].transcript).join(""); after(); };
    rec.onend = () => { rec = null; b.classList.remove("on"); b.innerHTML = icon("mic"); inp.placeholder = "Сообщение…"; };
    rec.onerror = e => toast("Микрофон: " + e.error);
    rec.start(); b.classList.add("on"); b.innerHTML = icon("graphic_eq"); inp.placeholder = "Говорите…";
  };
}
function speak(m) {
  if (!m) return;
  speechSynthesis.cancel();
  if (S.speaking === m.id) { S.speaking = null; S.lastHtml = ""; return renderMsgs({createdAt: S.msgs[0]?.createdAt}); }
  const u = new SpeechSynthesisUtterance(m.content.replace(/[*_`#>|]/g, "")); u.lang = S.settings?.speechLang || "ru-RU";
  u.onend = () => { S.speaking = null; S.lastHtml = ""; renderMsgs({createdAt: S.msgs[0]?.createdAt}); };
  S.speaking = m.id; speechSynthesis.speak(u); S.lastHtml = ""; renderMsgs({createdAt: S.msgs[0]?.createdAt});
}

// ---------- capabilities ----------
const hostOf = u => (u || "").replace(/^\w+:\/\//, "").split("/")[0] || u;
async function caps() {
  const [s, mcpl, fl, sk, dev, ts, vl] = await Promise.all([api("/api/settings"), api("/api/mcp"), api("/api/files"), api("/api/skills"), api("/api/devices"), api("/api/tasks"), api("/api/vault")]);
  S.settings = s;
  page("Возможности", `<div class="center" style="height:200px;display:flex;align-items:center;justify-content:center">${mascot(200)}</div>
    <div class="hero-t">Возможности агента</div><div class="dim center small" style="font-size:14px">Что умеет ваш AI-агент на сервере</div><div style="height:16px"></div>
    ${card([navRow("cloud", hostOf(s.baseUrl), "LLM-сервер • " + s.model, {go: "connection", trailing: '<span id="llmPill">' + pill("Проверка…", true) + "</span>"}),
      navRow("hub", "MCP серверы", mcpl.length ? `${mcpl.filter(m => m.enabled).length} из ${mcpl.length} включено` : "Не добавлены", {go: "mcp"}),
      navRow("groups", "Агенты", (s.agents || []).length ? (s.agents || []).map(a => a.name).join(", ") : "Команда агентов со своими ролями", {go: "agents"}),
      navRow("lock", "Vault", vl.length ? `${vl.length} записей • ${vl.map(v => v.name).join(", ")}` : "Зашифрованные ключи и пароли для SSH и сайтов", {go: "vault"}),
      navRow("folder", "Папки с телефона", fl.length ? fl.map(f => f.name).join(", ") : "Нет синхронизированных папок", {go: "files"}),
      navRow("smartphone", "Телефоны и синхронизация", dev.length ? `${dev.length} подключено • ${dev.map(d => d.name).join(", ")}` : "Подключить по QR", {go: "devices"}),
      navRow("schedule", "Фоновые задачи", ts.length ? `${ts.filter(t => t.enabled).length} активных` : "Выполняются по расписанию, даже когда телефон выключен", {go: "tasks"}),
      navRow("description", "skills.md", `${sk.filter(x => x.enabled).length} активных навыков`, {go: "skills"}),
      navRow("psychology", "memory.md", "Долговременная память", {go: "kb/memory.md"})])}
    <div style="height:12px"></div>
    ${card([toggleRow("auto_mode", "Автономный режим", "На сервере действия выполняются без подтверждения", true, 'data-locked'),
      toggleRow("language", "Интернет", "Поиск и чтение веб-страниц", s.webTools, 'data-set="webTools"'),
      toggleRow("compress", "Авто-сжатие контекста", "Конспектировать старую часть чата при заполнении контекста (/compress — вручную)", s.autoCompress, 'data-set="autoCompress"'),
      toggleRow("travel_explore", "Браузер", "Настоящий Chromium на сервере: сайты с JS, клики, формы, логины", s.browserTool !== false, 'data-set="browserTool"'),
      toggleRow("event_repeat", "Автозадачи", "Агенты сами ставят себе фоновые задачи по расписанию", s.scheduleTool !== false, 'data-set="scheduleTool"'),
      toggleRow("dns", "SSH к серверам", "Команды и файлы на ваших серверах из Vault", s.sshTool !== false, 'data-set="sshTool"'),
      toggleRow("terminal", "Терминал", "Shell на сервере: файлы, git, curl, python", s.shellTool, 'data-set="shellTool"'),
      toggleRow("groups", "Субагенты", "Агент поручает части задачи параллельным субагентам, у каждого свой чат", !!s.subagents, 'data-set="subagents"'),
      toggleRow("psychology", "Автопамять", "После разговора агент сам дописывает в memory.md важное о вас и убирает устаревшее", s.autoMemory !== false, 'data-set="autoMemory"')])}<div style="height:24px"></div>`, {back: false});
  bindSettingToggles();
  api("/api/llm/models").then(r => { const e = $("#llmPill"); if (e) e.innerHTML = pill(r.ok ? "Подключено" : "Нет связи", r.ok); });
}
function bindSettingToggles() {
  $$("[data-set]").forEach(row => row.onclick = async () => {
    const k = row.dataset.set, v = !row.querySelector(".sw").classList.contains("on");
    row.querySelector(".sw").classList.toggle("on", v);
    S.settings = await api("/api/settings", {method: "PUT", body: {...S.settings, [k]: v}});
  });
  $$("[data-locked]").forEach(r => r.onclick = () => toast("Сервер работает без вас, поэтому подтверждения отключены"));
}

// ---------- memory ----------
async function memory() {
  const kb = await api("/api/knowledge");
  const mem = kb.find(k => k.name === "memory.md");
  page("Память", `${card([`<div class="navrow">${mascot(52, false, false)}<div class="grow"><div class="nr-t" style="font-weight:600;font-size:17px">memory.md</div><div class="nr-s">Агент сам дополняет память, когда узнаёт о вас что-то важное</div></div></div>`])}
    <div style="height:12px"></div><div class="glass md" data-go="kb/memory.md" style="padding:14px;cursor:pointer;font-size:14.5px">${md(mem?.content?.trim() ? mem.content : "_Пока пусто_")}</div>
    ${sect("Другие файлы знаний")}${card(kb.filter(k => k.name !== "memory.md").map(k => navRow("description", k.name, k.description || (k.inPrompt ? "В системном промпте" : "Читается по запросу"), {go: "kb/" + k.name})))}<div style="height:24px"></div>`,
    {back: false, actions: `<button class="ib" data-go="kb/memory.md" title="Редактировать">${icon("edit")}</button>`});
}

// ---------- profile ----------
async function profile() {
  const [s, kb, sk, mcpl, fl, dev] = await Promise.all([api("/api/settings"), api("/api/knowledge"), api("/api/skills"), api("/api/mcp"), api("/api/files"), api("/api/devices")]);
  S.settings = s;
  const ic = n => ({"memory.md": "psychology", "rules.md": "gavel", "persona.md": "face"}[n] || "description");
  const sub = k => ({"memory.md": "Долговременная память", "rules.md": "Правила и ограничения", "persona.md": "Личность и стиль общения"}[k.name] || k.description || (k.inPrompt ? "В системном промпте" : "Читается по запросу"));
  const th = localStorage.theme || "dark";
  page("Профиль", `<div class="center">${mascot(120)}<div style="font-size:22px;font-weight:700">${esc(s.agentName)}</div><div class="dim" style="font-size:14px;padding:4px 24px">${esc(s.agentDescription)}</div>
    <div class="stats">${[[S.chats.filter(c => !c.parentId).length, "чатов"], [kb.length, "файлов"], [sk.length, "навыков"], [mcpl.length, "MCP"]].map(([v, l]) => `<div class="stat"><b>${v}</b><span>${l}</span></div>`).join("")}</div></div>
    ${sect("База знаний")}${card([navRow("auto_awesome", "skills.md", `Навыки и инструкции агента • ${sk.length}`, {go: "skills"}), ...kb.map(k => navRow(ic(k.name), k.name, sub(k), {go: "kb/" + k.name})), navRow("add", "Добавить файл", "Свой .md с знаниями", {attrs: 'id="kbNew" class="navrow click"'})])}
    ${sect("Подключения")}${card([navRow("folder", "Папки с телефона", fl.length ? `${fl.length} • ` + fl.map(f => f.name).join(", ") : "Нет", {go: "files"}), navRow("hub", "MCP серверы", `${mcpl.filter(m => m.enabled).length} активно`, {go: "mcp"}), navRow("cloud", hostOf(s.baseUrl), s.model, {go: "connection"}), navRow("smartphone", "Телефоны", dev.length ? dev.map(d => d.name).join(", ") : "Подключить по QR", {go: "devices"})])}
    ${sect("Оформление")}<div class="glass" style="padding:12px"><div class="chips">${[["dark", "Тёмная"], ["light", "Светлая"], ["system", "Системная"]].map(([k, t]) => `<button class="chip ${th === k ? "sel" : ""}" data-theme-set="${k}">${th === k ? icon("check") : ""}${t}</button>`).join("")}</div></div>
    <div style="height:16px"></div><button class="btn outlined wide" id="logout">${icon("logout")}Выйти</button><div style="height:24px"></div>`,
    {back: false, actions: `<button class="ib" data-go="agent" title="Настройки">${icon("settings")}</button>`});
  $$("[data-theme-set]").forEach(b => b.onclick = () => { localStorage.theme = b.dataset.themeSet; applyTheme(); renderRail(); profile(); });
  $("#logout").onclick = async () => { await api("/api/logout", {method: "POST"}); location.reload(); };
  $("#kbNew").onclick = () => {
    dialog(`<h2>Новый файл знаний</h2>${field("nkN", "Имя, например projects.md")}<div class="dacts"><button class="btn text" onclick="closeDialog()">Отмена</button><button class="btn text" id="nkOk">Создать</button></div>`);
    $("#nkN").focus();
    $("#nkOk").onclick = async () => { let n = $("#nkN").value.trim(); if (!n) return; if (!n.endsWith(".md")) n += ".md"; await api(`/api/knowledge/${encodeURIComponent(n)}`, {method: "PUT", body: {content: "", description: "", inPrompt: false}}); closeDialog(); go("kb/" + n); };
  };
}
async function agentProfile() {
  const s = await api("/api/settings");
  let av = s.agentAvatar || "";
  page("Профиль агента", `${avPicker("apAv", av, s.agentName, "main", true)}${field("apN", "Имя агента", s.agentName)}${area("apD", "Описание", s.agentDescription, 3)}
    <div class="hint">Характер и стиль общения настраиваются в persona.md, правила — в rules.md.</div><div class="row"><button class="btn outlined" data-go="kb/persona.md">persona.md</button><button class="btn outlined" data-go="kb/rules.md">rules.md</button></div>`,
    {actions: '<button class="btn text" id="apS">Сохранить</button>'});
  $("#apS").onclick = async () => { S.settings = await api("/api/settings", {method: "PUT", body: {...s, agentName: $("#apN").value.trim() || "Мой агент", agentDescription: $("#apD").value.trim(), agentAvatar: av}}); history.back(); };
  bindAvPicker("apAv", "main", true, () => $("#apN").value || "?", v => av = v);
}

// ---------- connection ----------
async function connection() {
  const s = await api("/api/settings");
  let eff = s.reasoningEffort || "auto";
  page("Подключение к LLM", `${field("cU", "API URL (OpenAI-совместимый)", s.baseUrl)}${field("cK", "API ключ (если нужен)", s.apiKey, "password")}
    <div class="row"><span class="grow small" id="cSt"></span><button class="btn text" id="cT">Проверить</button></div>
    ${field("cM", "Модель", s.model, "text", 'list="models"')}<datalist id="models"></datalist>
    <div class="hint">Модели подгружаются с сервера по кнопке «Проверить».</div>
    ${sect("Рассуждения")}<div class="chips" id="cE">${["auto", "none", "low", "medium", "high"].map(v => `<button class="chip ${v === eff ? "sel" : ""}" data-eff="${v}">${v === eff ? icon("check") : ""}${v}</button>`).join("")}</div><div style="height:8px"></div>
    ${field("cV", "Модель для изображений (пусто — основная)", s.visionModel || "")}${field("cF", "Запасная модель (если основная не отвечает)", s.fallbackModel || "")}${field("cFU", "API URL запасной (пусто — тот же)", s.fallbackBaseUrl || "")}${field("cFK", "API ключ запасной (пусто — тот же)", s.fallbackApiKey || "", "password")}${field("cQ", "Одновременных запросов к модели", s.llmConcurrency ?? 2, "number")}${field("cTe", "Температура (пусто — по умолчанию)", s.temperature ?? "", "number", 'step="0.1"')}${field("cS", "Максимум шагов агента", s.maxSteps, "number")}${field("cC", "Бюджет истории (символов)", s.contextChars, "number")}${field("cL", "Язык голоса (ru-RU, en-US)", s.speechLang || "ru-RU")}`,
    {actions: '<button class="btn text" id="cSave">Сохранить</button>'});
  $("#cE").onclick = e => { const b = e.target.closest("[data-eff]"); if (!b) return; eff = b.dataset.eff; $$("#cE .chip").forEach(c => { const on = c.dataset.eff === eff; c.classList.toggle("sel", on); c.innerHTML = (on ? icon("check") : "") + c.dataset.eff; }); };
  const body = () => ({...s, baseUrl: $("#cU").value.trim(), apiKey: $("#cK").value.trim(), model: $("#cM").value.trim(), visionModel: $("#cV").value.trim(), fallbackModel: $("#cF").value.trim(), fallbackBaseUrl: $("#cFU").value.trim(), fallbackApiKey: $("#cFK").value.trim(), llmConcurrency: Math.max(1, +$("#cQ").value || 2), reasoningEffort: eff, temperature: $("#cTe").value === "" ? null : +$("#cTe").value, maxSteps: +$("#cS").value || 30, contextChars: +$("#cC").value || 60000, ...(+$("#cC").value !== s.contextChars ? {contextAuto: false} : {}), speechLang: $("#cL").value.trim() || "ru-RU"});
  $("#cT").onclick = async () => {
    $("#cSt").innerHTML = '<span class="dim">Проверяю…</span>';
    S.settings = await api("/api/settings", {method: "PUT", body: body()});
    const r = await api("/api/llm/models?refresh=1");
    $("#cSt").innerHTML = r.ok ? `<span class="ok">Подключено • ${r.models.length} моделей</span>` : `<span class="err">${esc(r.error)}</span>`;
    $("#models").innerHTML = r.models.map(m => `<option value="${esc(m)}">`).join("");
  };
  $("#cSave").onclick = async () => { S.settings = await api("/api/settings", {method: "PUT", body: body()}); toast("Сохранено"); history.back(); };
}

// ---------- MCP ----------
async function agents() {
  const s = S.settings = await api("/api/settings"), list = s.agents || [];
  page("Агенты", `<div class="hint" style="font-size:14px">У каждого агента своя роль, модель и рабочая память. С агентом можно говорить напрямую (выберите его в новом чате), а главный агент поручает им задачи по ролям, если включены «Субагенты». Память о вас общая.</div>
    ${list.length ? card(list.map(a => navRow("smart_toy", a.name, (a.role || "").split("\n")[0].slice(0, 90) + (a.model ? " • " + a.model : ""), {go: "agentedit/" + a.id}))) : ""}
    <div style="height:12px"></div><button class="btn filled" data-go="agentedit/new">${icon("add")}Добавить агента</button>`, {actions: `<button class="ib" data-go="agentedit/new">${icon("add")}</button>`});
}
async function agentEdit(id) {
  const s = S.settings = await api("/api/settings"), list = s.agents || [];
  const ex = list.find(a => a.id === id), a = ex ? {...ex} : {id: crypto.randomUUID().slice(0, 8), name: "", role: "", model: "", avatar: ""};
  page(ex ? a.name : "Новый агент", `${avPicker("aAv", a.avatar || "", a.name || "?", a.id)}${field("aN", "Имя (например, Исследователь)", a.name)}${area("aR", "Роль и инструкции: за что отвечает, как работает, что требует подтверждения", a.role, 8)}
    ${field("aM", "Модель (пусто — основная)", a.model || "")}${ex ? '<div style="height:16px"></div><button class="btn text" data-go="kb/memory-' + esc(a.id) + '.md">Рабочая память агента</button><button class="btn text red" id="aDel">Удалить агента</button>' : ""}`,
    {actions: '<button class="btn text" id="aS">Сохранить</button>'});
  const save = async next => { S.settings = await api("/api/settings", {method: "PUT", body: {...S.settings, agents: next}}); go("agents"); };
  bindAvPicker("aAv", a.id, false, () => $("#aN").value || "?", v => a.avatar = v);
  $("#aS").onclick = () => {
    a.name = $("#aN").value.trim(); a.role = $("#aR").value.trim(); a.model = $("#aM").value.trim();
    if (!a.name || !a.role) return toast("Укажите имя и роль");
    save(ex ? list.map(x => x.id === a.id ? a : x) : [...list, a]);
  };
  if (ex) $("#aDel").onclick = () => confirm("Удалить агента?") && save(list.filter(x => x.id !== a.id));
}
const VK = {ssh: "SSH-сервер", password: "Пароль / логин", token: "Токен / API-ключ", note: "Секретная заметка"};
async function vault() {
  const list = await api("/api/vault");
  page("Vault", `<div class="hint" style="font-size:14px">Секреты хранятся на сервере в зашифрованном виде и не показываются ни агенту, ни в панели. Агент использует их по имени: ssh_exec подключается к серверу, browser_type вводит пароль на сайте. На телефон vault не синхронизируется.</div>
    ${list.length ? card(list.map(v => navRow(v.kind === "ssh" ? "dns" : "key", v.name, VK[v.kind] + (v.host ? ` • ${v.user || "root"}@${v.host}${v.port ? ":" + v.port : ""}` : "") + (v.hasSecret ? "" : " • без секрета"), {go: "vaultedit/" + v.id}))) : ""}
    <div style="height:12px"></div><button class="btn filled" data-go="vaultedit/new">${icon("add")}Добавить запись</button>`, {actions: `<button class="ib" data-go="vaultedit/new">${icon("add")}</button>`});
}
async function vaultEdit(id) {
  const list = await api("/api/vault"), ex = list.find(v => v.id === id);
  const v = ex ? {...ex} : {id: crypto.randomUUID().slice(0, 12), name: "", kind: "ssh", host: "", port: "", user: "root", description: ""};
  const body = () => `${field("vN", "Имя (агент обращается по нему, например prod)", v.name)}
    <div class="chips" id="vK" style="margin:8px 0">${Object.entries(VK).map(([k, t]) => `<button class="chip ${v.kind === k ? "sel" : ""}" data-vk="${k}">${t}</button>`).join("")}</div>
    ${v.kind === "ssh" || v.kind === "password" ? field("vH", v.kind === "ssh" ? "Хост" : "Сайт / хост (необязательно)", v.host || "") : ""}
    ${v.kind === "ssh" ? field("vP", "Порт (22)", v.port || "") : ""}${v.kind === "ssh" || v.kind === "password" ? field("vU", "Пользователь / логин", v.user || "") : ""}
    ${area("vS", ex?.hasSecret ? "Секрет сохранён — введите новый, чтобы заменить" : (v.kind === "ssh" ? "Приватный ключ (-----BEGIN … PRIVATE KEY-----) или пароль" : "Секрет"), "", v.kind === "ssh" ? 6 : 2, "mono")}
    ${field("vD", "Описание для агента (необязательно)", v.description || "")}
    ${ex ? '<div style="height:16px"></div><button class="btn text red" id="vDel">Удалить запись</button>' : ""}`;
  const read = () => { for (const [k, f] of [["name", "#vN"], ["host", "#vH"], ["port", "#vP"], ["user", "#vU"], ["description", "#vD"]]) if ($(f)) v[k] = $(f).value.trim(); v.secret = $("#vS").value; };
  const draw = () => {
    page(ex ? v.name : "Новая запись", body(), {actions: '<button class="btn text" id="vSave">Сохранить</button>'});
    $("#vK").onclick = e => { const b = e.target.closest("[data-vk]"); if (!b) return; read(); v.kind = b.dataset.vk; const sec = v.secret; draw(); $("#vS").value = sec; };
    $("#vSave").onclick = async () => { read(); if (!v.name) return toast("Укажите имя"); if (!ex && !v.secret) return toast("Укажите секрет"); await api("/api/vault/" + encodeURIComponent(v.id), {method: "PUT", body: v}); go("vault"); };
    if (ex) $("#vDel").onclick = async () => { if (!confirm("Удалить запись?")) return; await api("/api/vault/" + encodeURIComponent(v.id), {method: "DELETE"}); go("vault"); };
  };
  draw();
}
async function mcp() {
  const list = await api("/api/mcp");
  page("MCP серверы", `<div class="hint" style="font-size:14px">Добавьте удалённый MCP-сервер (Streamable HTTP или SSE). Его инструменты станут доступны агенту. Список общий с телефоном.</div>
    ${list.length ? card(list.map(m => navRow("hub", m.name, m.url, {go: "mcpedit/" + m.id, arrow: false, trailing: sw(m.enabled, `data-mcpsw="${esc(m.id)}"`)}))) : ""}
    <div style="height:12px"></div><button class="btn filled" data-go="mcpedit/new">${icon("add")}Добавить сервер</button>`, {actions: `<button class="ib" data-go="mcpedit/new">${icon("add")}</button>`});
  $$("[data-mcpsw]").forEach(b => b.onclick = async e => { e.stopPropagation(); const m = list.find(x => x.id === b.dataset.mcpsw); m.enabled = !m.enabled; b.classList.toggle("on", m.enabled); await api("/api/mcp", {method: "PUT", body: list}); });
}
async function mcpEdit(id) {
  const list = await api("/api/mcp");
  const ex = list.find(m => m.id === id);
  const m = ex ? {...ex} : {id: crypto.randomUUID(), name: "", url: "", transport: "AUTO", headers: {}, enabled: true, autoApprove: true, disabledTools: []};
  page(ex ? "MCP сервер" : "Новый MCP сервер", `${field("mN", "Название", m.name)}${field("mU", "URL (https://…/mcp или …/sse)", m.url)}
    <div class="chips" id="mT" style="margin:8px 0">${["AUTO", "STREAMABLE_HTTP", "SSE"].map(t => `<button class="chip ${m.transport === t ? "sel" : ""}" data-tr="${t}">${{AUTO: "Авто", STREAMABLE_HTTP: "Streamable HTTP", SSE: "SSE"}[t]}</button>`).join("")}</div>
    ${area("mH", "Заголовки (Header: value, по строке)", Object.entries(m.headers || {}).map(([k, v]) => `${k}: ${v}`).join("\n"), 3)}<div style="height:8px"></div>
    ${card([toggleRow("power_settings_new", "Включён", null, m.enabled, 'data-mt="enabled"'), toggleRow("verified_user", "Без подтверждений", "Выполнять инструменты сервера сразу", m.autoApprove, 'data-mt="autoApprove"')])}
    ${ex ? '<div style="height:16px"></div><button class="btn text red" id="mDel">Удалить сервер</button>' : ""}`, {actions: '<button class="btn text" id="mS">Сохранить</button>'});
  $("#mT").onclick = e => { const b = e.target.closest("[data-tr]"); if (!b) return; m.transport = b.dataset.tr; $$("#mT .chip").forEach(c => c.classList.toggle("sel", c === b)); };
  $$("[data-mt]").forEach(r => r.onclick = () => { const k = r.dataset.mt; m[k] = !m[k]; r.querySelector(".sw").classList.toggle("on", m[k]); });
  $("#mS").onclick = async () => {
    m.name = $("#mN").value.trim(); m.url = $("#mU").value.trim();
    if (!m.name || !m.url) return toast("Укажите название и URL");
    m.headers = Object.fromEntries($("#mH").value.split("\n").map(l => l.split(/:(.*)/s)).filter(p => p[0].trim() && p[1] !== undefined).map(p => [p[0].trim(), p[1].trim()]));
    await api("/api/mcp", {method: "PUT", body: ex ? list.map(x => x.id === m.id ? m : x) : [...list, m]}); go("mcp");
  };
  if (ex) $("#mDel").onclick = async () => { if (!confirm("Удалить сервер?")) return; await api("/api/mcp", {method: "PUT", body: list.filter(x => x.id !== m.id)}); go("mcp"); };
}

// ---------- files ----------
const hsize = b => b < 1024 ? `${b} Б` : b < 1048576 ? `${(b / 1024).toFixed(1)} КБ` : `${(b / 1048576).toFixed(1)} МБ`;
async function files(folder) {
  if (!folder) {
    const fs = await api("/api/files");
    page("Папки с телефона", `<div class="hint" style="font-size:14px">Папки, которые телефон синхронизирует с сервером (включается в приложении: «Возможности» → «Сервер и фоновые задачи» → «Синхронизация папок»). Агент на сервере работает с ними как с обычными файлами.</div>
      ${fs.length ? card(fs.map(f => navRow("folder", f.name, `${f.files} файлов`, {go: "files/" + f.name}))) : '<div class="dim">Пока нет синхронизированных папок.</div>'}`);
    return;
  }
  const idx = (await api(`/api/files/${encodeURIComponent(folder)}/index`)).files.filter(f => !f.deleted).sort((a, b) => a.path.localeCompare(b.path));
  page(folder, idx.length ? card(idx.map(f => `<a class="navrow click" style="color:inherit;text-decoration:none" target="_blank" href="/api/files/${encodeURIComponent(folder)}/content?path=${encodeURIComponent(f.path)}"><div class="tile">${icon("description")}</div><div class="grow"><div class="nr-t">${esc(f.path)}</div><div class="nr-s">${hsize(f.size)} • ${fmt(f.mtime)}</div></div>${icon("open_in_new", "chev")}</a>`)) : '<div class="dim">Папка пуста</div>');
}

// ---------- skills ----------
async function skills() {
  const list = await api("/api/skills");
  page("Навыки (skills)", `<div class="hint" style="font-size:14px">Каждый навык — SKILL.md с name и description. Агент видит список и подгружает нужный навык сам.</div>
    ${list.length ? card(list.map(s => navRow("auto_awesome", s.name, s.description, {go: "skill/" + s.dir, arrow: false, trailing: sw(s.enabled, `data-sksw="${esc(s.dir)}"`)}))) : '<div class="dim">Навыки придут с телефона после синхронизации.</div>'}`,
    {actions: `<button class="ib" data-go="skill/new" title="Новый навык">${icon("add")}</button>`});
  $$("[data-sksw]").forEach(b => b.onclick = async e => {
    e.stopPropagation(); const s = list.find(x => x.dir === b.dataset.sksw); s.enabled = !s.enabled; b.classList.toggle("on", s.enabled);
    await api(`/api/skills/${encodeURIComponent(s.dir)}`, {method: "PUT", body: {text: `---\nname: ${s.name}\ndescription: ${s.description}\n---\n\n${s.body}`, enabled: s.enabled}});
  });
}
async function skillEdit(dir) {
  const s = dir === "new" ? null : (await api("/api/skills")).find(x => x.dir === dir);
  const text = s ? `---\nname: ${s.name}\ndescription: ${s.description}\n---\n\n${s.body}` : "---\nname: my-skill\ndescription: Когда использовать этот навык\n---\n\n# Инструкции\n";
  page(s?.name || "Новый навык", `<textarea id="skT" class="editor mono">${esc(text)}</textarea>${s ? '<div style="height:12px"></div><button class="btn text red" id="skX">Удалить навык</button>' : ""}`, {actions: '<button class="btn text" id="skS">Сохранить</button>'});
  $("#skS").onclick = async () => { const t = $("#skT").value; const name = s?.dir || (t.match(/name:\s*(.+)/)?.[1] || "skill").trim(); await api(`/api/skills/${encodeURIComponent(name)}`, {method: "PUT", body: {text: t, enabled: s?.enabled ?? true}}); go("skills"); };
  if (s) $("#skX").onclick = async () => { if (!confirm("Удалить навык?")) return; await api(`/api/skills/${encodeURIComponent(s.dir)}`, {method: "DELETE"}); go("skills"); };
}

// ---------- knowledge editor ----------
async function kbEdit(name) {
  const k = (await api("/api/knowledge")).find(x => x.name === name) || {name, content: "", description: "", inPrompt: false};
  page(name, `${field("kD", "Описание (для агента)", k.description || "")}<label class="row" style="margin:4px 0 10px;cursor:pointer"><input type="checkbox" id="kP" style="width:18px;height:18px;accent-color:var(--accent)" ${k.inPrompt ? "checked" : ""}> Всегда в системном промпте</label>
    <textarea id="kC" class="editor mono">${esc(k.content || "")}</textarea>${k.builtin ? "" : '<div style="height:12px"></div><button class="btn text red" id="kX">Удалить файл</button>'}`, {actions: '<button class="btn text" id="kS">Сохранить</button>'});
  $("#kS").onclick = async () => { await api(`/api/knowledge/${encodeURIComponent(name)}`, {method: "PUT", body: {content: $("#kC").value, description: $("#kD").value, inPrompt: $("#kP").checked}}); toast("Сохранено"); history.back(); };
  if ($("#kX")) $("#kX").onclick = async () => { if (!confirm("Удалить файл?")) return; await api(`/api/knowledge/${encodeURIComponent(name)}`, {method: "DELETE"}); history.back(); };
}

// ---------- tasks ----------
const PRESETS = [["0 9 * * *", "Каждый день 9:00"], ["every 1h", "Каждый час"], ["every 30m", "Каждые 30 мин"], ["0 9 * * 1", "По понедельникам"], ["once", "Один раз"]];
async function tasks() {
  const list = await api("/api/tasks");
  page("Фоновые задачи", `<div class="hint" style="font-size:14px">Сервер выполняет задачи по расписанию, даже когда телефон выключен. Результат придёт уведомлением на телефон и появится в чате задачи.</div>
    ${list.length ? card(list.map(t => navRow("schedule", t.title, `${t.agent ? memberName(t.agent) + " • " : ""}${t.schedule}${t.enabled ? "" : " • выкл"}\nСледующий: ${fmt(t.next_run)} • последний: ${fmt(t.last_run)} ${t.last_status || ""}`, {attrs: `data-task="${esc(t.id)}" class="navrow click"`,
      trailing: `<button class="ib" data-run="${esc(t.id)}" title="Запустить сейчас">${icon("play_arrow")}</button>${t.chat_id ? `<button class="ib" data-tchat="${esc(t.chat_id)}" title="Чат задачи">${icon("chat_bubble")}</button>` : ""}`}))) : '<div class="dim">Задач пока нет — нажмите +</div>'}`,
    {actions: `<button class="ib" id="tAdd" title="Новая задача">${icon("add")}</button>`});
  $("#tAdd").onclick = () => taskDialog();
  $$("[data-task]").forEach(r => r.onclick = e => { if (e.target.closest("button")) return; taskDialog(list.find(t => t.id === r.dataset.task)); });
  $$("[data-run]").forEach(b => b.onclick = async () => { await api(`/api/tasks/${b.dataset.run}/run`, {method: "POST"}).then(() => toast("Запущено")).catch(e => toast(e.message)); tasks(); });
  $$("[data-tchat]").forEach(b => b.onclick = () => go("chat/" + b.dataset.tchat));
}
function taskDialog(t) {
  let en = t ? t.enabled !== false : true, ag = t?.agent || "";
  const ags = S.settings?.agents || [];
  dialog(`<h2>${t ? "Задача" : "Новая задача"}</h2>${field("tT", "Название", t?.title || "")}${area("tP", "Что сделать агенту", t?.prompt || "", 5)}
    ${field("tS", "Расписание (cron или every 2h)", t?.schedule || "0 9 * * *")}<div class="chips" id="tPr">${PRESETS.map(([v, l]) => `<button class="chip" data-pr="${v}">${l}</button>`).join("")}</div>
    ${ags.length ? `<div class="dim small" style="margin-top:12px">Исполнитель</div><div class="chips" id="tAg">${[["", "Главный агент"], ...ags.map(a => [a.id, a.name])].map(([i, n]) => `<button class="chip ${ag === i ? "sel" : ""}" data-ag="${esc(i)}">${esc(n)}</button>`).join("")}</div>` : ""}
    <label class="field" style="margin-top:14px"><span>Однократный запуск в (для «once»)</span><input id="tAt" type="datetime-local"></label>
    <div class="row" style="cursor:pointer;margin-top:8px" id="tEn">${sw(en)}<span>Включена</span></div>
    ${t ? '<div style="margin-top:8px"><button class="btn text red" id="tDel">Удалить задачу</button></div>' : ""}<p class="err" id="tErr"></p>
    <div class="dacts"><button class="btn text" onclick="closeDialog()">Отмена</button>${t ? "" : '<button class="btn text" id="tSR">Сохранить и запустить</button>'}<button class="btn text" id="tSv">Сохранить</button></div>`);
  $("#tPr").onclick = e => { const b = e.target.closest("[data-pr]"); if (b) $("#tS").value = b.dataset.pr; };
  if ($("#tAg")) $("#tAg").onclick = e => { const b = e.target.closest("[data-ag]"); if (!b) return; ag = b.dataset.ag; $$("#tAg .chip").forEach(c => c.classList.toggle("sel", c === b)); };
  $("#tEn").onclick = () => { en = !en; $("#tEn .sw").classList.toggle("on", en); };
  const save = async runNow => {
    const body = {title: $("#tT").value.trim() || $("#tP").value.trim().slice(0, 40), prompt: $("#tP").value, schedule: $("#tS").value.trim() || "once", enabled: en, runNow, agent: ag};
    if (!body.prompt.trim()) return $("#tErr").textContent = "Опишите задачу";
    if ($("#tAt").value) body.next_run = new Date($("#tAt").value).getTime();
    try { await api(t ? `/api/tasks/${t.id}` : "/api/tasks", {method: t ? "PUT" : "POST", body}); closeDialog(); tasks(); } catch (e) { $("#tErr").textContent = e.message; }
  };
  $("#tSv").onclick = () => save(false);
  if (!t) $("#tSR").onclick = () => save(true);
  if (t) $("#tDel").onclick = async () => { if (!confirm("Удалить задачу?")) return; await api(`/api/tasks/${t.id}`, {method: "DELETE"}); closeDialog(); tasks(); };
}

// ---------- devices / QR ----------
async function devices() {
  const list = await api("/api/devices");
  page("Телефоны", `<div class="hint" style="font-size:14px">Подключите телефон к серверу: агент будет выполнять фоновые задачи, пока телефон выключен, а чаты, навыки, память, MCP и выбранные папки синхронизируются.</div>
    <button class="btn filled wide" id="pair">${icon("qr_code_2")}Подключить телефон</button><div style="height:16px"></div>
    ${list.length ? card(list.map(d => navRow("smartphone", d.name, `Подключён ${fmt(d.createdAt)} • онлайн ${fmt(d.lastSeen)}`, {trailing: `<button class="btn text red" data-unpair="${esc(d.id)}">Отключить</button>`}))) : '<div class="dim">Пока нет подключённых телефонов.</div>'}`);
  $("#pair").onclick = pairPhone;
  $$("[data-unpair]").forEach(b => b.onclick = async () => { if (confirm("Отключить телефон?")) { await api(`/api/devices/${b.dataset.unpair}`, {method: "DELETE"}); devices(); } });
}
async function pairPhone() {
  const n = (await api("/api/devices")).length;
  const p = await api("/api/pair", {method: "POST"});
  dialog(`<h2>Подключить телефон</h2><div class="qr">${p.svg || `<b style="font-size:20px">${esc(p.code)}</b>`}</div>
    <div class="dim small center">В приложении Mirage 1.5.0+: «Возможности» → «Сервер и фоновые задачи» → «Сканировать QR». Можно навести и обычную камеру.<br>Код одноразовый, действует 10 минут.</div>
    <div class="args" style="margin-top:10px;user-select:all">${esc(p.uri)}</div>
    <div class="dacts"><button class="btn text" onclick="closeDialog();devices()">Готово</button></div>`);
  const t = setInterval(async () => { if ($("#dialog").classList.contains("hidden")) return clearInterval(t); const l = await api("/api/devices").catch(() => []); if (l.length > n) { clearInterval(t); closeDialog(); toast("Телефон подключён"); if (location.hash === "#devices") devices(); } }, 2000);
}

boot().catch(() => showLogin());
setInterval(() => { if (!$("#app").classList.contains("hidden")) refreshChats().catch(() => {}); }, 8000);
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (localStorage.theme === "system") { applyTheme(); route(); } });
