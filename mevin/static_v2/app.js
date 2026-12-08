"use strict";
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const icon = (n, cls = "") => `<span class="ms ${cls}">${n}</span>`;
const hm = ms => ms ? new Date(ms).toLocaleTimeString("ru-RU", {hour: "2-digit", minute: "2-digit"}) : "";
const S = {chats: [], chatId: null, chat: null, settings: {}, panel: localStorage.panel !== "0", tab: localStorage.tab || "shell",
  open: new Set(), term: null, termSel: "agent", fileSel: null, filePath: "", lastFeed: "", lastSide: "", tick: 0, q: ""};
const STATUS = {working: "Работает", waiting: "Ждёт ответа", sleeping: "Спит", done: "Готово", error: "Ошибка"};

async function api(path, opts = {}) {
  const o = {method: opts.method || "GET", headers: {}, credentials: "same-origin"};
  if (opts.body !== undefined) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(opts.body); }
  const r = await fetch(path, o);
  if (r.status === 401 && path !== "/api/login") { showLogin(); throw new Error("Нужен вход"); }
  const t = await r.text();
  let d = null; try { d = t ? JSON.parse(t) : null; } catch { d = t; }
  if (!r.ok) { const e = new Error(d?.detail || r.statusText); e.status = r.status; throw e; }
  return d;
}
function toast(t) { const e = $("#toast"); e.textContent = t; e.classList.remove("hidden"); clearTimeout(toast.t); toast.t = setTimeout(() => e.classList.add("hidden"), 3000); }
function dialog(html) { $("#dialogBody").innerHTML = html; $("#dialog").classList.remove("hidden"); }
function closeDialog() { $("#dialog").classList.add("hidden"); }
$("#dialog").onclick = e => { if (e.target.id === "dialog") closeDialog(); };
document.documentElement.dataset.theme = localStorage.theme || "dark";

function md(src) {
  const blocks = [];
  let s = esc(src || "").replace(/```(\w*)\n?([\s\S]*?)(```|$)/g, (_, l, c) => { blocks.push(`<pre><code>${c}</code></pre>`); return `\u0000${blocks.length - 1}\u0000`; });
  s = s.replace(/`([^`\n]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<i>$2</i>")
    .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>').replace(/(^|\s)(https?:\/\/[^\s<]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
  const out = []; let list = null, table = null, para = [];
  const flush = () => { if (list) { out.push(`<${list.t}>${list.items.map(i => `<li>${i}</li>`).join("")}</${list.t}>`); list = null; } if (table) { out.push(`<table>${table.map((r, i) => `<tr>${r.map(c => i ? `<td>${c}</td>` : `<th>${c}</th>`).join("")}</tr>`).join("")}</table>`); table = null; } };
  const flushP = () => { if (para.length) { out.push(`<p>${para.join("<br>")}</p>`); para = []; } };
  for (const line of s.split("\n")) {
    let m;
    if (/^\s*\|.*\|\s*$/.test(line)) { flushP(); if (list) flush(); if (/^\s*\|[\s:|-]+\|\s*$/.test(line)) continue; (table ||= []).push(line.trim().slice(1, -1).split("|").map(c => c.trim())); continue; }
    if ((m = line.match(/^\s*[-*+] (.*)$/)) || (m = line.match(/^\s*\d+[.)] (.*)$/))) { flushP(); if (table) flush(); const t = /^\s*\d/.test(line) ? "ol" : "ul"; if (!list || list.t !== t) { flush(); list = {t, items: []}; } list.items.push(m[1]); continue; }
    flush();
    if ((m = line.match(/^(#{1,6}) (.*)$/))) { flushP(); const h = Math.min(m[1].length + 1, 4); out.push(`<h${h}>${m[2]}</h${h}>`); continue; }
    if (!line.trim()) { flushP(); continue; }
    para.push(line);
  }
  flushP(); flush();
  return out.join("").replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[i]);
}
const args = m => { try { return JSON.parse(m.toolArgs || "{}") || {}; } catch { return {}; } };
const agentName = () => S.settings.agentName || "Mevin";
function ago(ms) {
  if (!ms) return ""; const d = (Date.now() - ms) / 1000;
  if (d < 60) return "только что"; if (d < 3600) return Math.floor(d / 60) + " мин"; if (d < 86400) return Math.floor(d / 3600) + " ч";
  return new Date(ms).toLocaleDateString("ru-RU", {day: "numeric", month: "short"});
}

// ---------- auth / boot ----------
function showLogin() { $("#app").classList.add("hidden"); $("#login").classList.remove("hidden"); $(".loginbox .logo") || 0; }
$("#loginForm").onsubmit = async e => {
  e.preventDefault();
  try { await api("/api/login", {method: "POST", body: {password: $("#password").value}}); boot(); } catch (err) { $("#loginErr").textContent = err.message; }
};
async function boot() {
  try { S.me = await api("/api/me"); } catch { return; }
  $("#login").classList.add("hidden"); $("#app").classList.remove("hidden");
  S.settings = await api("/api/settings").catch(() => ({}));
  await refreshChats();
  if (needsOnboarding()) location.hash = "welcome";
  route();
  if (!S.loop) S.loop = setInterval(tick, 1200);
}
window.onhashchange = route;
document.addEventListener("keydown", e => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); go(""); setTimeout(() => $("#inp")?.focus(), 50); }
  if (e.key === "Escape") closeDialog();
});
function go(h) { if (location.hash.slice(1) === h) route(); else location.hash = h; closeSide(); }
function closeSide() { $("#side").classList.remove("open"); $("#scrim").classList.add("hidden"); }
$("#scrim").onclick = () => { closeSide(); if (innerWidth <= 1100 && S.panel) togglePanel(false); };

function route() {
  const h = decodeURIComponent(location.hash.slice(1));
  S.term = null; S.lastFeed = "";
  if (h.startsWith("s/")) { S.chatId = h.slice(2); S.chat = null; sessionView(); }
  else { S.chatId = null; S.chat = null; $("#panel").classList.add("hidden");
    if (h === "inbox") inboxPage(); else if (h === "bots") botsPage(); else if (h.startsWith("bot/")) botEdit(h.slice(4)); else if (h === "playbooks") playbooksPage(); else if (h.startsWith("pb/")) playbookEdit(h.slice(3)); else if (h === "schedule") schedulePage(); else if (h === "engines") enginesPage(); else if (h === "tasks") userTasksPage();
    else if (h === "welcome") onboarding();
    else if (h === "knowledge") kbPage(); else if (h === "skills") skillsPage(); else if (h === "vault") vaultPage(); else if (h === "settings") settingsPage(); else homeView(); }
  renderSide(true);
}

// ---------- sidebar ----------
const NAV = [["inbox", "Нужно вам", "inbox"], ["bots", "Боты", "smart_toy"], ["playbooks", "Плейбуки", "menu_book"], ["schedule", "Расписание", "schedule"], ["tasks", "Мои задачи", "task_alt"], ["engines", "Движки", "settings"], ["knowledge", "Знания", "psychology"], ["skills", "Навыки", "bolt"], ["vault", "Сейф", "key"], ["settings", "Настройки", "settings"]];
async function refreshChats() { try { S.chats = await api("/api/chats"); S.inboxN = (await api("/api/inbox")).length; } catch {} }
function sessRow(c, child) {
  const st = c.status || "done";
  return `<div class="sess ${child ? "child" : ""} ${c.id === S.chatId ? "on" : ""}" data-go="s/${esc(c.id)}"><span class="dot ${st}" title="${STATUS[st] || ""}"></span>
    <div class="grow"><div class="t ell">${esc((c.title || "Сессия").replace(/^↳ /, ""))}</div><div class="sub ell">${st === "done" ? ago(c.updatedAt) : STATUS[st] + " · " + ago(c.updatedAt)}</div></div>
    <button class="ib x" data-del="${esc(c.id)}" title="Удалить">${icon("delete")}</button></div>`;
}
function renderSide(force) {
  const q = S.q.trim().toLowerCase();
  const all = S.chats.filter(c => !q || (c.title || "").toLowerCase().includes(q) || (c.last?.content || "").toLowerCase().includes(q));
  const kids = {}; all.filter(c => c.parentId).forEach(c => (kids[c.parentId] ||= []).push(c));
  const roots = all.filter(c => !c.parentId || !all.some(p => p.id === c.parentId));
  const day = 86400000, now = Date.now(), groups = [["Сейчас в работе", c => ["working", "waiting", "sleeping"].includes(c.status)], ["Сегодня", c => now - c.updatedAt < day], ["На этой неделе", c => now - c.updatedAt < 7 * day], ["Ранее", () => true]];
  const used = new Set(); let list = "";
  for (const [name, f] of groups) {
    const items = roots.filter(c => !used.has(c.id) && f(c)); items.forEach(c => used.add(c.id));
    if (!items.length) continue;
    list += `<div class="sgroup">${name}</div>` + items.map(c => sessRow(c) + (kids[c.id] || []).map(k => sessRow(k, true)).join("")).join("");
  }
  const h = location.hash.slice(1);
  const html = `<div class="shead"><div class="brand"><span class="logo"></span>Mevin</div><button class="ib" id="theme" title="Тема">${icon(document.documentElement.dataset.theme === "dark" ? "light_mode" : "dark_mode")}</button></div>
    <button class="newbtn" data-go="">${icon("add")}Новая сессия<kbd>Ctrl K</kbd></button>
    <div class="search">${icon("search", "dim")}<input id="q" placeholder="Поиск сессий" value="${esc(S.q)}"></div>
    <div class="snav">${NAV.map(([k, t, i]) => `<div class="nitem ${h === k ? "on" : ""}" data-go="${k}">${icon(i)}${t}${k === "inbox" && S.inboxN ? `<span class="cnt">${S.inboxN}</span>` : ""}</div>`).join("")}</div>
    <div class="slist">${list || '<div class="dim small" style="padding:16px 10px">Сессий пока нет</div>'}</div>
    <div class="sfoot"><div class="me"><div class="av">${esc(agentName()[0] || "M")}</div><div class="grow ell small">${esc(agentName())}</div>
      ${S.me?.classic ? `<a class="ib" href="${esc(S.me.classic)}" target="_blank" title="Классический интерфейс">${icon("open_in_new")}</a>` : ""}<button class="ib" id="logout" title="Выйти">${icon("logout")}</button></div></div>`;
  if (!force && html === S.lastSide) return;
  const had = document.activeElement?.id === "q", pos = had ? $("#q").selectionStart : 0, sc = $(".slist")?.scrollTop || 0;
  $("#side").innerHTML = html; S.lastSide = html; $(".slist").scrollTop = sc;
  if (had) { const i = $("#q"); i.focus(); i.setSelectionRange(pos, pos); }
  $("#q").oninput = e => { S.q = e.target.value; renderSide(); };
  $("#theme").onclick = () => { const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark"; document.documentElement.dataset.theme = localStorage.theme = t; renderSide(true); };
  $("#logout").onclick = async () => { await api("/api/logout", {method: "POST"}); location.reload(); };
}
document.addEventListener("click", async e => {
  const d = e.target.closest("[data-del]");
  if (d) { e.stopPropagation(); if (!confirm("Удалить сессию?")) return; await api(`/api/chats/${d.dataset.del}`, {method: "DELETE"}); await refreshChats(); if (d.dataset.del === S.chatId) go(""); else renderSide(true); return; }
  const g = e.target.closest("[data-go]"); if (g) { go(g.dataset.go); return; }
});

// ---------- composer ----------
function composer(placeholder, home) {
  return `<div class="composer"><textarea id="inp" rows="${home ? 3 : 1}" placeholder="${esc(placeholder)}"></textarea>
    <div class="cbar"><button class="ib" id="cplus" title="Добавить: сессия, навык, плейбук, папка, секрет">${icon("add")}</button><button class="mpick" id="mpick" title="Модель для этого чата">${icon("neurology")}<span class="ell">${esc(modelLabel(curModel()))}</span>${icon("expand_more")}</button><button class="mpick" id="mmode" title="Режим"></button><button class="mpick" id="meff" title="Размышления модели"></button><span class="grow"></span><button class="ib ${S.voice ? "on" : ""}" id="cmic" title="Голосовой режим: говорите, агент отвечает голосом">${icon(S.voice ? "graphic_eq" : "mic")}</button>
    ${home ? "" : `<button class="ib" id="cmp" title="Сжать контекст">${icon("compress")}</button>`}<button class="send" id="send" title="Отправить">${icon("arrow_upward")}</button></div></div>`;
}
// ---------- model picker ----------
const curModel = () => (S.chatId ? S.chat?.model : S.nextModel) || S.settings.model || "";
function modelLabel(m) {
  const [pid, name] = m.includes("|") ? m.split(/\|(.*)/s) : ["", m];
  const p = (S.settings.providers || []).find(x => x.id === pid);
  return pid ? `${p?.name || pid} · ${name}` : m;
}
const CAPS = {thinking: ["psychology", "Размышления"], tools: ["build", "Инструменты"], vision: ["image", "Картинки"], search: ["travel_explore", "Поиск"], audio: ["mic", "Аудио"]};
function capsHtml(i) {
  if (!i) return "";
  const k = i.ctx ? (i.ctx >= 1e6 ? (i.ctx / 1e6).toFixed(1).replace(".0", "") + "M" : Math.round(i.ctx / 1000) + "K") : "";
  const t = i.src === "guess" ? " (угадано по названию)" : i.src === "manual" ? " (задано вручную)" : "";
  return `<span class="caps ${i.src}">${(i.caps || []).filter(c => CAPS[c]).map(c => `<span title="${CAPS[c][1]}${t}">${icon(CAPS[c][0])}</span>`).join("")}${k ? `<span class="ctxk" title="Контекст">${k}</span>` : ""}</span>`;
}
// ---------- mode, reasoning, + menu, slash macros, voice ----------
const MODES = {lite: ["Экономия", "eco", "Меньше токенов: вдвое меньше шагов и истории, мало размышлений, без критика, планировщика, уроков и подсказок навыков"], normal: ["Оптимальный", "bolt", "Баланс качества и расхода"], ultra: ["Максимум", "rocket_launch", "Лучшее качество: вдвое больше шагов, в 1,5 раза больше истории, максимум размышлений, критик, Ultra-модель"]};
const EFF = {auto: "Авто", off: "Выкл", low: "Низко", medium: "Средне", high: "Высоко"};
const curMode = () => (S.chatId ? S.chat?.mode : S.nextMode) || S.settings?.defaultMode || "normal";
const curEff = () => (S.chatId ? S.chat?.effort : S.nextEffort) || "auto";
function popMenu(anchor, html, bind) {
  $(".mmenu")?.remove();
  const box = document.createElement("div"); box.className = "mmenu"; box.innerHTML = html;
  anchor.closest(".composer").appendChild(box);
  const close = e => { if (!box.contains(e.target) && !anchor.contains(e.target)) { box.remove(); document.removeEventListener("mousedown", close); } };
  document.addEventListener("mousedown", close);
  bind(box, () => { box.remove(); document.removeEventListener("mousedown", close); });
  return box;
}
function updChips() {
  const m = $("#mmode"), e = $("#meff"), md = MODES[curMode()] || MODES.normal;
  if (m) m.innerHTML = icon(md[1]) + `<span>${md[0]}</span>`;
  if (e) e.innerHTML = icon(curEff() === "off" ? "do_not_disturb_on" : "psychology") + `<span>${curEff() === "auto" ? "Думает: авто" : "Думает: " + EFF[curEff()].toLowerCase()}</span>`;
}
async function setChatOpt(k, v) {
  if (S.chatId) S.chat = await api(`/api/chats/${S.chatId}/mode`, {method: "PUT", body: {[k]: v}});
  else S[k === "mode" ? "nextMode" : "nextEffort"] = v;
  updChips();
}
function pickList(anchor, title, items, onPick) {
  popMenu(anchor, `${title ? `<div class="sgroup">${title}</div>` : ""}<div class="mlist">${items.map((x, i) => `<div class="mitem ${x.on ? "on" : ""}" data-i="${i}">${x.icon ? icon(x.icon) : ""}<span class="grow" style="min-width:0"><span class="ell" style="display:block">${esc(x.name)}</span>${x.sub ? `<span class="dim small ell" style="display:block">${esc(x.sub)}</span>` : ""}</span>${x.on ? icon("check") : ""}</div>`).join("") || '<div class="dim small" style="padding:8px">Пусто</div>'}</div>`,
    (box, done) => box.querySelectorAll("[data-i]").forEach(e => e.onclick = () => { done(); onPick(items[+e.dataset.i]); }));
}
function insertText(s) { const i = $("#inp"); i.value = (i.value && !i.value.endsWith(" ") ? i.value + " " : i.value) + s; i.focus(); i.dispatchEvent(new Event("input")); }
async function openPlus(btn) {
  pickList(btn, "", [{icon: "forum", name: "Сессия", sub: "Дать агенту историю другой сессии", k: "s"}, {icon: "auto_awesome", name: "Навык", sub: "Попросить загрузить SKILL.md", k: "k"},
    {icon: "menu_book", name: "Плейбук", sub: "Вставить инструкцию плейбука", k: "p"}, {icon: "folder", name: "Папка телефона", sub: "Работать с подключённой папкой", k: "f"},
    {icon: "key", name: "Секрет", sub: "Сослаться на запись сейфа (значение агент не видит)", k: "v"}], async x => {
    if (x.k === "s") pickList(btn, "Сессия", S.chats.filter(c => c.id !== S.chatId).slice(0, 60).map(c => ({icon: "forum", name: c.title || "Сессия", sub: c.id, id: c.id})), c => insertText(`[сессия «${c.name}»: прочитай через chat_read(chat_id="${c.id}")] `));
    if (x.k === "k") { const sk = (await api("/api/skills").catch(() => [])).filter(k => k.enabled); pickList(btn, "Навык", sk.slice(0, 300).map(k => ({icon: "auto_awesome", name: k.name, sub: k.description, dir: k.dir})), k => insertText(`[используй навык ${k.dir}: skill_load] `)); }
    if (x.k === "p") { const pb = await api("/api/playbooks").catch(() => []); pickList(btn, "Плейбук", pb.map(p => ({icon: "menu_book", name: p.title, sub: p.description, p})), x => insertText(`\n[Плейбук «${x.p.title}»]\n${x.p.body || x.p.content || ""}\n`)); }
    if (x.k === "f") { const fs = await api("/api/files").catch(() => []); pickList(btn, "Папка телефона", fs.map(f => ({icon: "folder", name: f.name})), f => insertText(`[папка телефона ${f.name}/] `)); }
    if (x.k === "v") { const vs = await api("/api/vault").catch(() => []); pickList(btn, "Секрет", vs.map(v => ({icon: "key", name: v.name, sub: v.type})), v => insertText(`[секрет «${v.name}» из сейфа] `)); }
  });
}
const BUILTIN = [["compress", "Сжать контекст сессии"]];
function slashMenu() {
  const i = $("#inp"), v = i.value; if (!/^\/\S*$/.test(v)) { if ($(".mmenu.slash")) $(".mmenu").remove(); return; }
  const q = v.slice(1).toLowerCase();
  const all = [...BUILTIN, ...(S.settings.macros || []).map(m => [m.name.replace(/^\//, ""), m.text])].filter(([n]) => n.toLowerCase().startsWith(q));
  if (!all.length) { $(".mmenu")?.remove(); return; }
  pickList($("#mpick"), "Команды", all.map(([n, d]) => ({icon: "bolt", name: "/" + n, sub: d})), x => { i.value = x.name + " "; i.focus(); });
  $(".mmenu").classList.add("slash");
}
function voiceToggle() {
  const R = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!R || !window.speechSynthesis) return toast("Браузер не поддерживает распознавание речи");
  S.voice = !S.voice; S.spoken = new Set((S.chat?.messages || []).map(m => m.id));
  const b = $("#cmic"); if (b) { b.classList.toggle("on", S.voice); b.innerHTML = icon(S.voice ? "graphic_eq" : "mic"); }
  if (S.voice) listen(); else { speechSynthesis.cancel(); S.rec?.abort(); }
}
function listen() {
  if (!S.voice || S.listening) return;
  const R = window.SpeechRecognition || window.webkitSpeechRecognition, r = new R(); S.rec = r;
  r.lang = "ru-RU"; r.interimResults = false; S.listening = true;
  r.onresult = e => { const t = e.results[0][0].transcript.trim(); if (t && $("#inp")) { $("#inp").value = t; $("#send").disabled = false; $("#send").click(); } };
  r.onend = () => { S.listening = false; if (S.voice && S.chat?.status !== "working" && !speechSynthesis.speaking) setTimeout(listen, 400); };
  r.start();
}
function voiceTick() {
  if (!S.voice || !S.chat) return;
  const m = [...(S.chat.messages || [])].reverse().find(x => x.role === "assistant" && x.content?.trim() && !x.streaming);
  if (!m || S.spoken.has(m.id) || S.chat.status === "working") return;
  S.spoken.add(m.id);
  const u = new SpeechSynthesisUtterance(m.content.replace(/```[\s\S]*?```/g, " код ").replace(/[*_`#>|]/g, "").slice(0, 1500));
  u.lang = "ru-RU"; u.onend = () => listen(); S.rec?.abort(); speechSynthesis.speak(u);
}
function updModel() { const b = $("#mpick span.ell"); if (b) b.textContent = modelLabel(curModel()); }
async function loadModels(force) {
  if (!S.models || force) S.models = (await api("/api/llm/models").catch(() => ({groups: []}))).groups || [];
  return S.models;
}
async function openModelMenu(btn) {
  $(".mmenu")?.remove();
  const box = document.createElement("div"); box.className = "mmenu";
  box.innerHTML = `<input id="mFind" placeholder="Найти модель…"><div class="mlist"><div class="dim small" style="padding:8px">Загружаю…</div></div>`;
  btn.parentElement.appendChild(box);
  const close = e => { if (!box.contains(e.target) && e.target !== btn) { box.remove(); document.removeEventListener("mousedown", close); } };
  document.addEventListener("mousedown", close);
  const groups = await loadModels(), cur = curModel(), def = S.settings.model;
  const draw = q => {
    box.querySelector(".mlist").innerHTML = groups.map(g => {
      const ms = g.models.filter(m => !q || m.toLowerCase().includes(q));
      if (!ms.length && !(g.error && !q)) return "";
      return `<div class="sgroup">${esc(g.name)}${g.error ? ` <span class="dim" title="${esc(g.error)}">· недоступен</span>` : ""}</div>` +
        ms.map(m => `<div class="mitem ${m === cur ? "on" : ""}" data-m="${esc(m)}"><span class="ell">${esc(m.includes("|") ? m.split(/\|(.*)/s)[1] : m)}</span>${capsHtml(g.info?.[m])}${m === def ? '<span class="dim small">по умолчанию</span>' : ""}${m === cur ? icon("check") : ""}</div>`).join("");
    }).join("") || `<div class="dim small" style="padding:8px">Нет моделей. Добавьте провайдера в настройках.</div>`;
    box.querySelectorAll("[data-m]").forEach(e => e.onclick = async () => {
      const m = e.dataset.m;
      if (S.chatId) { S.chat = await api(`/api/chats/${S.chatId}/model`, {method: "PUT", body: {model: m === def ? "" : m}}); }
      else S.nextModel = m === def ? "" : m;
      box.remove(); updModel();
    });
  };
  draw(""); const f = box.querySelector("#mFind"); f.oninput = () => draw(f.value.trim().toLowerCase()); f.focus();
}
function bindComposer(onSend) {
  const inp = $("#inp"), btn = $("#send");
  $("#mpick").onclick = e => { e.preventDefault(); $(".mmenu") ? $(".mmenu").remove() : openModelMenu($("#mpick")); };
  $("#mmode").onclick = e => { e.preventDefault(); $(".mmenu") ? $(".mmenu").remove() : pickList($("#mmode"), "Режим", Object.entries(MODES).map(([k, m]) => ({k, icon: m[1], name: m[0], sub: m[2], on: k === curMode()})), x => setChatOpt("mode", x.k)); };
  $("#meff").onclick = e => { e.preventDefault(); $(".mmenu") ? $(".mmenu").remove() : pickList($("#meff"), "Размышления модели", Object.entries(EFF).map(([k, n]) => ({k, name: n, sub: k === "off" ? "Модель отвечает сразу, без размышлений" : k === "auto" ? "Как в настройках" : "", on: k === curEff()})), x => setChatOpt("effort", x.k)); };
  $("#cplus").onclick = e => { e.preventDefault(); $(".mmenu") ? $(".mmenu").remove() : openPlus($("#cplus")); };
  $("#cmic").onclick = e => { e.preventDefault(); voiceToggle(); };
  updChips();
  const fit = () => { inp.style.height = "auto"; inp.style.height = Math.min(inp.scrollHeight, 260) + "px"; };
  inp.oninput = () => { fit(); updSend(); slashMenu(); };
  inp.onkeydown = e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (inp.value.trim()) onSend(); } };
  btn.onclick = () => { if (btn.classList.contains("stop") && !inp.value.trim()) api(`/api/chats/${S.chatId}/stop`, {method: "POST"}).then(loadChat); else if (inp.value.trim()) onSend(); };
  updSend();
}
function updSend() {
  const b = $("#send"), inp = $("#inp"); if (!b || !inp) return;
  const run = S.chat?.status === "working", stop = run && !inp.value.trim();
  b.classList.toggle("stop", stop); b.innerHTML = icon(stop ? "stop" : "arrow_upward"); b.disabled = !stop && !inp.value.trim();
  b.title = stop ? "Остановить" : run ? "В очередь: агент увидит после текущего шага" : "Отправить";
}

// ---------- home ----------
async function homeView() {
  const pbs = await api("/api/playbooks").catch(() => []);
  const recent = S.chats.filter(c => !c.parentId).slice(0, 5);
  $("#main").innerHTML = `<div class="mhead"><button class="ib menuonly" id="menu">${icon("menu")}</button><span class="grow"></span></div>
    <div class="home"><h1>Чем займёмся?</h1><div class="cin">${composer("Опишите задачу — агент спланирует, выполнит и напишет, если понадобится ваше решение", true)}</div>
    <div class="chips">${pbs.slice(0, 8).map(p => `<button class="chip" data-pb="${esc(p.id)}">${icon("menu_book")}${esc(p.title)}</button>`).join("")}<button class="chip" data-go="pb/new">${icon("add")}Плейбук</button></div>
    ${recent.length ? `<div class="recent"><div class="sgroup">Недавние сессии</div>${recent.map(c => sessRow(c)).join("")}</div>` : ""}</div>`;
  $("#menu").onclick = openSide;
  $$("[data-pb]").forEach(b => b.onclick = () => runPlaybook(pbs.find(p => p.id === b.dataset.pb)));
  bindComposer(async () => {
    const t = $("#inp").value.trim(); $("#inp").value = "";
    const c = await api("/api/chats", {method: "POST", body: S.nextModel ? {model: S.nextModel} : {}}); S.nextModel = "";
    if (S.nextMode || S.nextEffort) { await api(`/api/chats/${c.id}/mode`, {method: "PUT", body: {mode: S.nextMode || "normal", effort: S.nextEffort || "auto"}}); S.nextMode = S.nextEffort = ""; }
    await api(`/api/chats/${c.id}/send`, {method: "POST", body: {text: t}});
    await refreshChats(); go("s/" + c.id);
  });
  $("#inp").focus();
}
async function pairDialog(after) {
  const p = await api("/api/pair", {method: "POST"}).catch(e => toast(e.message)); if (!p) return;
  dialog(`<h2>Подключить телефон</h2><div class="qr">${p.svg || `<b class="mono">${esc(p.code)}</b>`}</div>
    <div class="dim small" style="text-align:center">В приложении: «Возможности» → «Сервер и фоновые задачи» → «Сканировать QR». Можно навести и обычную камеру.<br>Код одноразовый, действует 10 минут.</div>
    <div class="row" style="justify-content:flex-end;margin-top:12px"><button class="btn primary" id="pairOk" type="button">Готово</button></div>`);
  $("#pairOk").onclick = () => { closeDialog(); after && after(); };
}
async function pcCommand(name, folder) {
  const r = await api("/api/pc/token", {method: "POST", body: {name, folder}}).catch(e => toast(e.message)); if (!r) return "";
  const args = `--server ${location.origin} --token ${r.token} --name "${r.name}"${r.folder === null ? " --no-sync" : ""}`;
  return `Linux / Mac (запустится службой и будет стартовать сам):\ncurl -fsSLo mevin_pc.py ${location.origin}/api/pc/agent.py && python3 mevin_pc.py ${args} --install\n\nWindows (PowerShell):\niwr ${location.origin}/api/pc/agent.py -OutFile mevin_pc.py; python mevin_pc.py ${args} --install\n\nПапка на ПК: ~/mevin-workspace (другая: --workspace ПУТЬ) ↔ ${r.folder === null ? "без синхронизации" : "/workspace/" + r.folder}. Без --install — работает, пока открыт терминал. Удалить: python3 mevin_pc.py --uninstall`;
}

// ---------- first-run setup ----------
function needsOnboarding() {
  const s = S.settings || {};
  return !s.onboarded && !(s.baseUrl && s.model) && !(s.providers || []).length;
}
const PRESETS = [["Свой сервер (OpenAI-совместимый)", "", true], ["OpenAI", "https://api.openai.com/v1", true], ["Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", true],
  ["Anthropic", "https://api.anthropic.com/v1", true], ["OpenRouter", "https://openrouter.ai/api/v1", true], ["Ollama на этом компьютере", "http://127.0.0.1:11434/v1", false]];
async function onboarding(step = 1) {
  const s = S.settings || {}, dots = [1, 2, 3, 4].map(i => `<span class="dot ${i <= step ? "done" : ""}"></span>`).join("");
  const done = async () => { await api("/api/onboarding/done", {method: "POST"}); S.settings = await api("/api/settings"); go(""); };
  const nav = (back, next = "Дальше") => `<div class="row" style="margin-top:16px">${back ? '<button class="btn ghost" id="obBack">Назад</button>' : ""}<span class="grow"></span>
    <button class="btn ghost" id="obSkip">Пропустить настройку</button><button class="btn primary" id="obNext">${next}</button></div>`;
  const wire = () => { $("#obSkip").onclick = done; $("#obBack") && ($("#obBack").onclick = () => onboarding(step - 1)); };
  if (step === 1) {
    page("Добро пожаловать в Mevin", `Шаг 1 из 4 · ${dots}`, `<div class="card"><h3 style="margin-top:0">Модель</h3>
      <div class="muted small">Агент работает на любой модели с API, совместимым с OpenAI: облачной или на вашем сервере (Ollama, Strata, vLLM, llama.cpp).</div>
      <label class="field"><span>Где модель</span><select id="obP">${PRESETS.map((p, i) => `<option value="${i}">${p[0]}</option>`).join("")}</select></label>
      <label class="field"><span>Адрес API</span><input id="obU" placeholder="https://…/v1" value="${esc(s.baseUrl || "")}"></label>
      <label class="field"><span>API-ключ (если нужен)</span><input id="obK" type="password" value="${esc(s.apiKey || "")}"></label>
      <div class="row"><button class="btn" id="obChk">${icon("wifi_tethering")}Проверить связь</button><span id="obRes" class="small grow"></span></div>
      <label class="field"><span>Модель</span><input id="obM" list="obML" value="${esc(s.model || "")}" placeholder="сначала проверьте связь"><datalist id="obML"></datalist></label>
      ${nav(false)}</div>`);
    $("#obP").onchange = () => { const p = PRESETS[+$("#obP").value]; if (p[1]) $("#obU").value = p[1]; $("#obK").closest("label").style.display = p[2] ? "" : "none"; };
    $("#obChk").onclick = async () => {
      $("#obRes").textContent = "Проверяю…";
      const r = await api("/api/llm/check", {method: "POST", body: {baseUrl: $("#obU").value, apiKey: $("#obK").value}}).catch(e => ({ok: false, error: e.message}));
      $("#obRes").innerHTML = r.ok ? `<span style="color:var(--ok,#2a8)">Есть связь, моделей: ${r.models.length}</span>` : `<span style="color:var(--err,#c33)">${esc(r.error)}</span>`;
      $("#obML").innerHTML = (r.models || []).map(m => `<option value="${esc(m)}">`).join("");
      if (r.ok && r.models.length && !$("#obM").value) $("#obM").value = r.models[0];
    };
    wire();
    $("#obNext").onclick = async () => {
      const u = $("#obU").value.trim(), m = $("#obM").value.trim();
      if (!u || !m) return toast("Укажите адрес API и модель или нажмите «Пропустить настройку»");
      S.settings = await api("/api/settings", {method: "PUT", body: {baseUrl: u.replace(/\/+$/, ""), apiKey: $("#obK").value.trim(), model: m}});
      onboarding(2);
    };
  } else if (step === 2) {
    page("Добро пожаловать в Mevin", `Шаг 2 из 4 · ${dots}`, `<div class="card"><h3 style="margin-top:0">Агент</h3>
      <label class="field"><span>Имя агента</span><input id="obN" value="${esc(s.agentName || "")}"></label>
      <label class="field"><span>Кто он и чем занимается (попадает в инструкции модели)</span><textarea id="obD" style="min-height:80px;font-family:inherit">${esc(s.agentDescription || "")}</textarea></label>
      <div class="muted small">Память, правила и навыки можно дополнить потом в разделах «Знания» и «Навыки».</div>${nav(true)}</div>`);
    wire();
    $("#obNext").onclick = async () => { S.settings = await api("/api/settings", {method: "PUT", body: {agentName: $("#obN").value.trim() || "Мой агент", agentDescription: $("#obD").value.trim()}}); onboarding(3); };
  } else if (step === 3) {
    page("Добро пожаловать в Mevin", `Шаг 3 из 4 · ${dots}`, `<div class="card"><h3 style="margin-top:0">Телефон</h3>
      <div class="muted small">Приложение Mevin для Android синхронизирует чаты, навыки, знания и настройки с этой панелью.
      ${S.me?.server?.includes("127.0.0.1") ? "<br><b>Сейчас адрес панели — 127.0.0.1, телефон до него не достанет.</b> Укажите публичный адрес: <span class=mono>mevin setup</span>." : ""}</div>
      <div class="row" style="margin-top:10px"><button class="btn" id="obPair">${icon("qr_code_2")}Показать QR-код</button></div>${nav(true)}</div>`);
    wire();
    $("#obPair").onclick = () => pairDialog();
    $("#obNext").onclick = () => onboarding(4);
  } else {
    page("Добро пожаловать в Mevin", `Шаг 4 из 4 · ${dots}`, `<div class="card"><h3 style="margin-top:0">Компьютер</h3>
      <div class="muted small">Небольшой агент на ПК или сервере выполняет там команды и синхронизирует папку с рабочей папкой агента.</div>
      <div class="row" style="flex-wrap:wrap;margin-top:10px"><input id="obPc" placeholder="Имя компьютера" style="max-width:220px"><button class="btn" id="obPcGo">Получить команду</button></div>
      <pre id="obPcCmd" style="white-space:pre-wrap;font-size:12px"></pre>${nav(true, "Готово")}</div>`);
    wire();
    $("#obPcGo").onclick = async () => { const t = await pcCommand($("#obPc").value.trim(), $("#obPc").value.trim() || undefined); if (t) $("#obPcCmd").textContent = t; };
    $("#obNext").onclick = done;
  }
}
function openSide() { $("#side").classList.add("open"); $("#scrim").classList.remove("hidden"); }
function runPlaybook(p) {
  if (!p) return;
  dialog(`<h3>${esc(p.title)}</h3><div class="muted small">${esc(p.description || "")}</div><label class="field"><span>Вводные (необязательно)</span><textarea id="pbIn" style="min-height:90px;font-family:inherit"></textarea></label>
    <div class="row" style="justify-content:flex-end"><button class="btn ghost" onclick="closeDialog()">Отмена</button><button class="btn primary" id="pbGo">${icon("play_arrow")}Запустить</button></div>`);
  $("#pbIn").focus();
  $("#pbGo").onclick = async () => { const r = await api(`/api/playbooks/${p.id}/run`, {method: "POST", body: {input: $("#pbIn").value}}); closeDialog(); await refreshChats(); go("s/" + r.chatId); };
}

// ---------- session ----------
const TOOLS = {
  shell_exec: ["terminal", "Выполнил", "command"], shell_start: ["play_circle", "Запустил в фоне", "command"], shell_output: ["terminal", "Вывод терминала", "id"],
  shell_input: ["keyboard", "Ввод в терминал", "text"], shell_kill: ["cancel", "Остановил процесс", "id"], shell_list: ["list", "Список терминалов", ""],
  fs_read: ["description", "Прочитал", "path"], fs_write: ["edit_document", "Записал", "path"], fs_edit: ["edit_note", "Изменил", "path"], grep: ["search", "Искал в коде", "pattern"], fs_list: ["folder_open", "Открыл папку", "path"], fs_search: ["search", "Искал в файлах", "query"],
  fs_mkdir: ["create_new_folder", "Создал папку", "path"], fs_rename: ["drive_file_move", "Переименовал", "from"], fs_delete: ["delete", "Удалил", "path"],
  web_fetch: ["language", "Открыл страницу", "url"], memory_update: ["psychology", "Обновил память", "mode"], chat_search: ["manage_search", "Искал в прошлых сессиях", "query"],
  chat_read: ["forum", "Прочитал сессию", "chat_id"], kb_read: ["menu_book", "Прочитал знания", "name"], kb_write: ["menu_book", "Записал в знания", "name"],
  skill_load: ["auto_awesome", "Загрузил навык", "name"], skill_save: ["auto_awesome", "Сохранил навык", "name"], plan_update: ["checklist", "Обновил план", ""],
  git: ["commit", "git", "args"], github_pr: ["merge", "Открыл PR", "title"], github_api: ["hub", "GitHub API", "path"],
  playbook_list: ["menu_book", "Плейбуки", ""], playbook_read: ["menu_book", "Прочитал плейбук", "name"], playbook_save: ["menu_book", "Сохранил плейбук", "title"],
  ssh_exec: ["dns", "SSH", "command"], vault_list: ["key", "Сейф", ""], agent_memory_update: ["psychology", "Рабочая память", "mode"],
};
function toolMeta(n) {
  if (TOOLS[n]) return TOOLS[n];
  if (n.startsWith("browser_")) return ["public", "Браузер: " + n.slice(8), "url"];
  if (n.startsWith("mcp_")) return ["extension", n.replace(/^mcp_/, "").replace("__", " · "), ""];
  if (n.startsWith("task_") || n.startsWith("schedule")) return ["schedule", "Расписание", "title"];
  return ["build", n, ""];
}
function stepLine(m) {
  const a = args(m), [ic, label, key] = toolMeta(m.toolName || ""), v = key ? a[key] : m.toolName === "plan_update" ? `${(a.items || []).filter(x => x.status === "done").length}/${(a.items || []).length}` : m.toolName?.startsWith("mcp_") ? Object.values(a)[0] : "";
  const st = m.toolStatus === "RUNNING" ? '<span class="spin st"></span>' : m.toolStatus === "ERROR" ? `<span class="st" style="color:var(--err)">${icon("error")}</span>` : "";
  const open = S.open.has(m.id);
  const body = open ? `<div class="stepbody"><pre>${esc(Object.entries(a).map(([k, x]) => `${k}: ${typeof x === "string" ? x : JSON.stringify(x)}`).join("\n").slice(0, 4000))}</pre>${m.content ? `<pre>${esc(m.content.slice(0, 12000))}</pre>` : ""}${(m.images || []).map(n => `<a href="/api/images/${encodeURIComponent(n)}" target="_blank"><img class="shot" src="/api/images/${encodeURIComponent(n)}" loading="lazy"></a>`).join("")}${m.toolName === "fs_write" && /\.(html?|svg)$/i.test(a.path || "") && a.content ? `<iframe class="pv" sandbox="allow-scripts" srcdoc="${esc(a.content)}"></iframe>` : ""}</div>` : "";
  return `<div class="step" data-open="${esc(m.id)}">${icon(ic)}<span class="lbl">${esc(label)}</span>${v != null && v !== "" ? `<code>${esc(String(typeof v === "string" ? v : JSON.stringify(v)).replace(/\n/g, " ").slice(0, 160))}</code>` : ""}${st}</div>${m.progress && (m.toolStatus === "RUNNING" || open) ? checksCard(m.progress, m.toolStatus === "RUNNING") : ""}${body}`;
}
const CHECK_NAMES = {build: "Сборка", lint: "Линтер", test: "Тесты", custom: "Своя команда"};
function checksCard(p, live) {
  const st = p.steps || [], done = st.filter(x => !["pending", "running"].includes(x.status)).length;
  const ic = {PASSED: ["check_circle", "var(--ok)"], FAILED: ["cancel", "var(--err)"], TIMEOUT: ["timer_off", "var(--err)"], NOT_RUN: ["schedule", "var(--dim)"], SKIPPED: ["block", "var(--dim)"], ERROR: ["error", "var(--err)"]};
  const rows = st.map(x => {
    const [k, sub] = x.step.split(":"), name = (CHECK_NAMES[k] || k) + (sub ? " · " + sub : "");
    const right = x.status === "running" ? `${Math.round(+x.seconds || 0)} / ${Math.round(+x.limit || 0)} с` : x.status === "pending" ? "Ожидание" : x.status === "NOT_RUN" ? "не успели" : x.status === "SKIPPED" ? "пропущено" : `${+x.seconds || 0} с${x.resumed ? " · из прошлого прогона" : ""}`;
    const mark = x.status === "running" ? '<span class="spin"></span>' : x.status === "pending" ? icon("radio_button_unchecked", "dim") : `<span style="color:${ic[x.status]?.[1] || "var(--dim)"}">${icon(ic[x.status]?.[0] || "help")}</span>`;
    return `<div class="ckrow ${x.status === "pending" ? "dim" : ""}">${mark}<span class="grow">${esc(name)}</span><span class="dim small">${right}</span></div>`;
  }).join("");
  const head = live ? `${done}/${st.length}` : esc(p.status || "");
  return `<div class="ckcard"><div class="row"><b class="grow">${esc(p.title || "Проверки")}</b><span class="dim small">${head} · ${Math.round(+p.elapsed || 0)} из ${Math.round(+p.budget || 0)} с</span></div>
    <div class="ckbar"><i style="width:${st.length ? Math.round(done / st.length * 100) : 0}%"></i></div>${rows}${live && p.tail ? `<pre class="cktail">${esc(p.tail)}</pre>` : ""}</div>`;
}
function dur(ms) { const s = Math.max(1, Math.round(ms / 1000)); return s < 60 ? `${s}с` : s < 3600 ? `${Math.floor(s / 60)}м ${s % 60}с` : `${Math.floor(s / 3600)}ч ${Math.floor(s % 3600 / 60)}м`; }
function lines(x) { return typeof x === "string" && x ? x.split("\n").length : 0; }
function diffOf(steps) {
  let add = 0, del = 0;
  steps.forEach(m => { const a = args(m); if (m.toolName === "fs_edit") { add += lines(a.new); del += lines(a.old); } else if (m.toolName === "fs_write") add += lines(a.content); });
  return add || del ? ` <span class="dadd">+${add}</span> <span class="ddel">−${del}</span>` : "";
}
function thoughtLine(m, next) {
  const open = S.open.has(m.id), live = m.streaming && !m.content;
  return `<div class="step" data-open="${esc(m.id)}">${icon("psychology")}<span class="lbl">${live ? '<span class="shimmer">Размышляет…</span>' : "Размышлял " + dur((next || m.createdAt) - m.createdAt)}</span>${icon(open ? "expand_less" : "chevron_right")}</div>${open ? `<div class="reason">${esc(m.reasoning || "")}</div>` : ""}`;
}
function agentHead(m) { return `<div class="aname">${esc(m.author || agentName())}<span class="time">${hm(m.createdAt)}</span></div>`; }
function feedHtml(c) {
  const ms = c.messages || [], out = [], running = c.status === "working";
  let steps = [];
  const flushSteps = (endAt) => {
    if (!steps.length) return;
    const k = "g" + steps[0].id, live = running && endAt == null, show = live ? !S.open.has(k) : S.open.has(k);
    const tools = steps.filter(m => m.role === "tool"), end = live ? Date.now() : endAt || steps[steps.length - 1].createdAt;
    const head = `<div class="work" data-open="${k}">${icon(show ? "expand_more" : "chevron_right")}<b>${live ? "Работает" : "Работал"} ${dur(end - steps[0].createdAt)}</b>${diffOf(tools)}<span class="dim">· шагов: ${tools.length}</span>${live ? '<span class="spin st"></span>' : ""}</div>`;
    const body = show ? `<div class="steps">${steps.map((m, j) => m.role === "assistant" ? thoughtLine(m, steps[j + 1]?.createdAt || endAt) : stepLine(m)).join("")}</div>` : "";
    out.push(`<div class="a"><div style="width:26px"></div><div class="abody">${head}${body}</div></div>`);
    steps = [];
  };
  for (let i = 0; i < ms.length; i++) {
    const m = ms[i];
    if (m.role === "tool" && !["message_user", "ask_user", "delegate_task", "wait"].includes(m.toolName)) { steps.push(m); continue; }
    if (m.role === "assistant" && !m.content?.trim() && (m.reasoning?.trim() || (steps.length && m.streaming))) { steps.push(m); continue; }
    if (m.role === "assistant" && !m.content?.trim() && !m.reasoning?.trim() && !m.streaming) continue;
    flushSteps(m.createdAt);
    if (m.role === "user") {
      if (m.system) out.push(`<div class="sysline"><span class="in">${icon("alarm")}<span class="ell">${esc(m.content.replace(/^\[|\]$/g, "").split("\n")[0])}</span></span></div>`);
      else if (m.poll) out.push(`<div class="sysline"><span class="in">${icon("ballot")}Опрос: ${esc(m.poll.question || "")}</span></div>`);
      else out.push(`<div class="msg u ${m.queued ? "queued" : ""}"><div class="ububble">${esc(m.content)}${m.images?.length ? `<div class="dim small">${icon("image")} ${m.images.length}</div>` : ""}</div>${m.queued ? `<div class="qtag">${icon("schedule")}В очереди — агент увидит после текущего шага</div>` : m.midRun ? `<div class="qtag">${icon("bolt")}Отправлено во время работы</div>` : ""}</div>`);
    } else if (m.role === "assistant") {
      const r = m.reasoning?.trim(), t = m.content?.trim();
      if (!t && !r && !m.streaming) continue;
      let h = "";
      if (r) h += S.open.has(m.id) ? `<div class="stepsum" data-open="${esc(m.id)}">${icon("expand_less")}Размышления</div><div class="reason">${esc(r)}</div>` : `<div class="stepsum" data-open="${esc(m.id)}">${icon("psychology")}${m.streaming && !t ? '<span class="shimmer">Размышляет…</span>' : "Размышления"}</div>`;
      if (t) h += `<div class="md">${md(m.content)}</div>`;
      else if (m.streaming && !r) h += `<div class="row dim small"><span class="spin"></span><span class="shimmer">${esc(m.notice || "Думает…")}</span></div>`;
      if (m.truncated && !m.streaming) h += `<div class="row dim small">Ответ оборван на лимите длины генерации</div>`;
      if (m.verification === "UNVERIFIED" && !m.streaming) h += `<div class="row dim small">Итог не проверен автоматически${m.verifyNote ? ": " + esc(m.verifyNote) : ""}</div>`;
      if (m.perf && !m.streaming && S.settings.inferenceController) h += `<div class="row dim small" title="Время до первого токена, скорость чтения промпта и генерации, токены из кеша">${perfLine(m)}</div>`;
      if (m.escalated) h = `<div class="qtag">${icon("upgrade")}Шаг выполнила ${esc(m.escalated)}: агент застрял</div>` + h;
      out.push(`<div class="msg a"><div class="av">${esc((m.author || agentName())[0])}</div><div class="abody">${agentHead(m)}${h}</div></div>`);
    } else if (m.role === "tool") {
      const a = args(m);
      if (m.toolName === "message_user") out.push(`<div class="msg a"><div class="av">${esc(agentName()[0])}</div><div class="abody">${agentHead(m)}<div class="note ${a.block ? "block" : ""} md">${md(a.message || "")}</div>${a.block ? `<div class="blocktag">${icon("pause_circle")}Ждёт вашего ответа</div>` : ""}</div></div>`);
      else if (m.toolName === "wait") { const w = [a.minutes ? `${a.minutes} мин` : "", a.shell_id ? `до завершения ${a.shell_id}` : "", a.task_id ? `до задачи ${a.task_id}` : "", a.webhook ? "до вебхука" : ""].filter(Boolean).join(", ");
        out.push(`<div class="sysline"><span class="in">${icon("bedtime")}<span class="ell">Сон: ${esc(w || "пауза")}${a.reason ? " — " + esc(a.reason) : ""}</span></span></div>`); }
      else if (m.toolName === "ask_user") out.push(askHtml(m, ms.slice(i + 1).find(x => x.role === "user" && !x.system)));
      else if (m.toolName === "delegate_task") { const sc = c.subchats?.[m.toolCallId];
        out.push(`<div class="a"><div style="width:26px"></div><div class="abody"><div class="subc" ${sc ? `data-go="s/${esc(sc.id)}"` : ""}>${icon("account_tree")}<div class="grow"><div class="ell">Дочерняя сессия · ${esc(a.title || sc?.title || "подзадача")}</div><div class="dim small">${sc?.running ? "работает" : m.toolStatus === "RUNNING" ? "запускается" : m.toolStatus === "ERROR" ? "ошибка" : "готово"}</div></div>${sc?.running ? '<span class="spin"></span>' : icon("chevron_right", "dim")}</div></div></div>`); }
    } else if (m.role === "summary") out.push(`<div class="sysline"><span class="in">${icon("compress")}${m.streaming ? "Сжимаю контекст…" : "Контекст сжат"}</span></div>`);
    else if (m.role === "error") out.push(`<div class="msg errbox">${icon("error")}<div class="grow">${esc(m.content)}</div><button class="btn sm" data-retry>Продолжить</button></div>`);
  }
  flushSteps();
  const last = ms[ms.length - 1];
  if (running && last && (last.role !== "assistant" || !last.streaming)) out.push(`<div class="thinking"><span class="spin"></span><span class="shimmer">Работает…</span></div>`);
  return out.join("");
}
function askHtml(m, ans) {
  const a = args(m), opts = (a.options || []).map(String), dis = S.chat?.status === "working" ? "disabled" : "";
  const body = ans ? `<div class="row small">${icon("check_circle", "fill")}${esc(ans.content)}</div>` :
    (opts.length ? opts.map(o => `<button class="opt" data-answer="${esc(o)}" ${dis}>${esc(o)}</button>`).join("") : "") + `<div class="dim small" style="margin-top:6px">${opts.length ? "Или напишите свой вариант ниже" : "Ответьте в поле ниже"}</div>`;
  return `<div class="msg a"><div class="av">${esc(agentName()[0])}</div><div class="abody">${agentHead(m)}<div class="ask"><div class="q">${esc(a.question || "")}</div>${body}</div></div></div>`;
}
function tk(n) { return n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "K" : String(n || 0); }
function perfLine(m) {
  const p = m.perf, x = [];
  if (p.ttft_ms != null) x.push(`TTFT ${(p.ttft_ms / 1000).toFixed(1)} с`);
  if (p.prefill_tps) x.push(`чтение ${Math.round(p.prefill_tps)} ток/с (${p.prefill_n})`);
  if (p.decode_tps) x.push(`генерация ${Math.round(p.decode_tps)} ток/с`);
  if (p.cached != null) x.push(`кеш ${p.cached}`);
  if (m.effort) x.push(`размышления: ${m.effort}${m.thinkBudget ? " ≤" + m.thinkBudget : ""}${m.thinkWhy ? " — " + esc(m.thinkWhy) : ""}`);
  if (p.think_n != null || p.think_ms != null) x.push(`думал ${p.think_n != null ? (p.think_est ? "≈" : "") + p.think_n + " ток" : ""}${p.think_ms != null ? " за " + (p.think_ms / 1000).toFixed(1) + " с" : ""}${p.think_cut ? " (остановлены по времени)" : ""}${m.thinkBudget && !p.think_cut && p.think_n > m.thinkBudget * 1.5 + 256 ? " (API не соблюдает бюджет)" : ""}`);
  return x.join(" · ");
}
function usageCard(u) {
  const days = Object.keys(u || {}).sort().reverse().slice(0, 14);
  if (!days.length) return "";
  const tot = {}; days.forEach(d => Object.entries(u[d]).forEach(([m, r]) => { const t = tot[m] = tot[m] || {in: 0, out: 0, calls: 0, est: 0}; ["in", "out", "calls", "est", "perf_n", "ttft_ms", "cached", "pf_tok", "pf_ms", "dec_tok", "dec_ms"].forEach(k => t[k] = (t[k] || 0) + (r[k] || 0)); }));
  const sp = r => r.perf_n ? `${(r.ttft_ms / r.perf_n / 1000).toFixed(1)} с · ${r.pf_ms ? Math.round(r.pf_tok / r.pf_ms * 1000) : "—"} / ${r.dec_ms ? Math.round(r.dec_tok / r.dec_ms * 1000) : "—"} ток/с · кеш ${r.in ? Math.round(r.cached / r.in * 100) : 0}%` : "";
  const rows = Object.entries(tot).sort((a, b) => (b[1].in + b[1].out) - (a[1].in + a[1].out)).map(([m, r]) => `<tr><td>${esc(m)}</td><td>${tk(r.in)}</td><td>${tk(r.out)}</td><td>${r.calls}${r.est ? ` <span class="dim" title="Провайдер не прислал счётчик: ${r.est} запросов оценены по длине текста">~</span>` : ""}</td><td class="dim" title="TTFT в среднем · чтение / генерация · доля входа из кеша">${sp(r)}</td></tr>`).join("");
  const byDay = days.map(d => { const v = Object.values(u[d]).reduce((s, r) => s + r.in + r.out, 0); return `<span class="small dim">${d.slice(5)}: ${tk(v)}</span>`; }).join(" · ");
  return `<div class="card"><h3 style="margin:0 0 6px;font-size:14px">Расход токенов за ${days.length} дн.</h3><table class="small" style="width:100%"><tr class="dim"><td>Модель</td><td>Вход</td><td>Выход</td><td>Запросов</td><td>Скорость</td></tr>${rows}</table><div style="margin-top:6px">${byDay}</div></div>`;
}
function ctxPct(c) {
  if (c.ctxChars != null) return Math.round(c.ctxChars / (S.settings.contextChars || 60000) * 100);
  const ms = c.messages || [], at = ms.map(m => m.role).lastIndexOf("summary");
  const n = ms.slice(Math.max(at, 0)).reduce((s, m) => s + (m.content || "").length + (m.toolArgs || "").length, 0);
  return Math.round(n / (S.settings.contextChars || 60000) * 100);
}
async function sessionView() {
  $("#main").innerHTML = `<div class="mhead"><button class="ib menuonly" id="menu">${icon("menu")}</button><div class="title ell grow" id="ttl">…</div><span id="badge"></span>
    <button class="btn sm ghost ctx" id="ctx" title="Заполнение контекста — нажмите, чтобы сжать (/compress)"></button><span id="hbtns" class="row" style="gap:2px"></span>
    <button class="ib ${S.panel ? "on" : ""}" id="ptog" title="Панель: терминал, браузер, файлы, план">${icon("dock_to_left")}</button></div>
    <div class="feed" id="feed"><div class="feedin" id="feedin"></div></div>
    <div class="cwrap"><div class="cin"><div id="banner"></div>${composer("Напишите агенту… (Enter — отправить, /compress — сжать контекст)")}</div></div>`;
  $("#menu").onclick = openSide;
  $("#ptog").onclick = () => togglePanel();
  $("#cmp").onclick = $("#ctx").onclick = compressNow;
  bindComposer(sendMsg);
  $("#feed").onclick = e => {
    const o = e.target.closest("[data-open]"); if (o) { const k = o.dataset.open; S.open.has(k) ? S.open.delete(k) : S.open.add(k); S.lastFeed = ""; renderFeed(); return; }
    const a = e.target.closest("[data-answer]"); if (a) { $("#inp").value = a.dataset.answer; sendMsg(); return; }
    if (e.target.closest("[data-more]")) { S.tail += 500; loadChat(); return; }
    if (e.target.closest("[data-retry]")) api(`/api/chats/${S.chatId}/send`, {method: "POST", body: {text: ""}}).then(loadChat).catch(err => toast(err.message));
  };
  renderPanel();
  await loadChat(true);
}
function togglePanel(v) { S.panel = v ?? !S.panel; localStorage.panel = S.panel ? "1" : "0"; $("#ptog")?.classList.toggle("on", S.panel); renderPanel(); }
async function compressNow() {
  if (S.chat?.status === "working") return toast("Дождитесь окончания шага или остановите агента");
  toast("Сжимаю контекст…");
  const r = await api(`/api/chats/${S.chatId}/compress`, {method: "POST"}).catch(e => (toast(e.message), null));
  if (r) toast(r.ok ? "Контекст сжат" : "Сжимать пока нечего");
  loadChat();
}
async function sendMsg() {
  const inp = $("#inp"), t = inp.value.trim(); if (!t) return;
  inp.value = ""; inp.style.height = "auto"; updSend();
  if (["/compress", "/compact", "/сжать"].includes(t.toLowerCase())) return compressNow();
  try { await api(`/api/chats/${S.chatId}/send`, {method: "POST", body: {text: t}}); }
  catch (e) { toast(e.message); inp.value = t; }
  loadChat(); refreshChats().then(() => renderSide());
}
async function loadChat(scroll) {
  const id = S.chatId; if (!id) return;
  if (S.tailFor !== id) { S.tailFor = id; S.tail = 150; }
  const prev = S.chat && S.chat.id === id ? S.chat : null;
  const since = !scroll && prev && prev.status !== "working" && prev.msgOffset === Math.max(0, (prev.msgTotal || 0) - S.tail) ? `&since=${prev.updatedAt}` : "";
  let c; try { c = await api(`/api/chats/${id}?tail=${S.tail}${since}`); } catch (e) { if (e.status === 404) { toast("Сессия не найдена"); go(""); } return; }
  if (id !== S.chatId) return;
  if (c.unchanged) { if (prev && prev.status === c.status) return; c = {...prev, status: c.status, running: c.running}; }
  S.chat = c; updModel();
  renderHead(); renderFeed(scroll); updSend(); voiceTick();
  if (S.panel && (S.tab === "plan" || (S.tab === "shell" && S.termSel === "agent"))) renderPanelBody();
}
function renderHead() {
  const c = S.chat, st = c.status || "done";
  $("#ttl").textContent = (c.title || "Сессия").replace(/^↳ /, "");
  const pl = c.plan || [], pd = pl.filter(x => x.status === "done").length;
  $("#badge").innerHTML = (pl.length ? `<span class="pprog" title="План: ${pd} из ${pl.length}"><i style="width:${Math.round(pd / pl.length * 100)}%"></i></span><span class="small dim hide-m">${pd}/${pl.length}</span> ` : "") + `<span class="badge ${st}">${st === "working" ? '<span class="spin" style="width:10px;height:10px"></span>' : `<span class="dot ${st}"></span>`}${STATUS[st]}</span>`;
  if (c.usage) $("#badge").innerHTML += ` <span class="small dim hide-m" title="Токены сессии: вход / выход, запросов: ${c.usage.calls}">${icon("token")}${tk(c.usage.in)} / ${tk(c.usage.out)}</span>`;
  const p = ctxPct(c); $("#ctx").innerHTML = icon("compress") + p + "%"; $("#ctx").classList.toggle("hot", p >= 85);
  const parent = c.parentId ? `<button class="btn sm ghost" data-go="s/${esc(c.parentId)}">${icon("arrow_upward")}Родитель</button>` : "";
  const b = st === "working" ? `<button class="btn sm ghost" id="hstop">${icon("stop")}Стоп</button><button class="btn sm ghost hide-m" id="hsleep">${icon("bedtime")}Усыпить</button>`
    : st === "sleeping" ? `<button class="btn sm" id="hwake">${icon("alarm_on")}Разбудить</button>` : `<button class="btn sm ghost hide-m" id="hsleep">${icon("bedtime")}Усыпить</button>`;
  const html = parent + b; if ($("#hbtns").dataset.h !== html) { $("#hbtns").innerHTML = html; $("#hbtns").dataset.h = html;
    $("#hstop") && ($("#hstop").onclick = () => api(`/api/chats/${S.chatId}/stop`, {method: "POST"}).then(loadChat));
    $("#hwake") && ($("#hwake").onclick = () => api(`/api/chats/${S.chatId}/wake`, {method: "POST"}).then(loadChat));
    $("#hsleep") && ($("#hsleep").onclick = sleepDialog); }
  const w = c.sleep || {};
  const ban = st === "waiting" ? `<div class="banner waiting">${icon("pause_circle")}<span class="grow ell">${esc(agentName())} ждёт вашего ответа${c.waiting ? ": " + esc(c.waiting.replace(/[*_`#>]/g, "").trim().split("\n")[0].slice(0, 140)) : ""}</span></div>`
    : st === "sleeping" ? `<div class="banner sleeping">${icon("bedtime")}<span class="grow ell">Спит${w.untilText ? " до " + esc(w.untilText) : ""}${w.shell ? " · ждёт " + esc(w.shell) : ""}${w.task ? " · ждёт задачу" : ""}${w.hookUrl ? " · ждёт вебхук" : ""}${w.reason ? " — " + esc(w.reason) : ""}</span><button class="btn sm" data-wake>Разбудить</button></div>` : "";
  if ($("#banner").dataset.h !== ban) { $("#banner").innerHTML = ban; $("#banner").dataset.h = ban; const wb = $("[data-wake]"); if (wb) wb.onclick = () => api(`/api/chats/${S.chatId}/wake`, {method: "POST"}).then(loadChat); }
}
function sleepDialog() {
  dialog(`<h3>Усыпить сессию</h3><div class="muted small">Агент остановится и проснётся сам по таймеру (или когда вы напишете).</div>
    <label class="field"><span>Через сколько минут разбудить (пусто — не будить)</span><input id="slM" type="number" min="1" value="60"></label>
    <div class="row" style="justify-content:flex-end"><button class="btn ghost" onclick="closeDialog()">Отмена</button><button class="btn primary" id="slGo">Усыпить</button></div>`);
  $("#slGo").onclick = async () => { await api(`/api/chats/${S.chatId}/sleep`, {method: "POST", body: {minutes: $("#slM").value || null}}); closeDialog(); loadChat(); };
}
function renderFeed(scroll) {
  const box = $("#feed"); if (!box) return;
  const c = S.chat, more = c.msgOffset ? `<div style="text-align:center;margin:8px 0"><button class="btn sm ghost" data-more>Показать ранние сообщения (${c.msgOffset})</button></div>` : "";
  const html = (c.messages || []).length ? more + feedHtml(c) : `<div class="empty">${icon("forum")}Сессия пуста — напишите задачу</div>`;
  if (html === S.lastFeed) return;
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 160;
  $("#feedin").innerHTML = html; S.lastFeed = html;
  if (scroll || atBottom) box.scrollTop = box.scrollHeight;
}

// ---------- right panel ----------
const PTABS = [["shell", "Терминал", "terminal"], ["browser", "Браузер", "public"], ["files", "Файлы", "folder"], ["plan", "План", "checklist"]];
function renderPanel() {
  const p = $("#panel");
  if (!S.chatId || !S.panel) { p.classList.add("hidden"); if (innerWidth <= 1100) $("#scrim").classList.add("hidden"); return; }
  p.classList.remove("hidden");
  if (innerWidth <= 1100) $("#scrim").classList.remove("hidden");
  p.innerHTML = `<div class="ptabs">${PTABS.map(([k, t, i]) => `<button class="ptab ${S.tab === k ? "on" : ""}" data-tab="${k}">${icon(i)}<span class="hide-m">${t}</span></button>`).join("")}<span class="grow"></span><button class="ib" id="pclose">${icon("close")}</button></div><div class="pbody" id="pbody"></div>`;
  $$("[data-tab]").forEach(b => b.onclick = () => { S.tab = localStorage.tab = b.dataset.tab; S.term = null; renderPanel(); });
  $("#pclose").onclick = () => togglePanel(false);
  renderPanelBody(true);
}
function renderPanelBody(init) {
  if (S.tab === "shell") shellTab(init); else if (S.tab === "browser") { if (init) browserTab(); } else if (S.tab === "files") { if (init) filesTab(); } else planTab();
}
function planTab() {
  const items = S.chat?.plan || [], done = items.filter(x => x.status === "done").length;
  const ic = {done: ["check_circle", "var(--ok)", "fill"], in_progress: ["radio_button_partial", "var(--accent)", ""], pending: ["radio_button_unchecked", "var(--dim)", ""]};
  const html = items.length ? `<div class="plan"><div class="row small muted"><span class="grow">Выполнено ${done} из ${items.length}</span></div><div class="prog"><i style="width:${Math.round(done / items.length * 100)}%"></i></div>
    ${items.map(x => { const [n, col, f] = ic[x.status] || ic.pending; return `<div class="pitem ${x.status}"><span class="ms ${f}" style="color:${col}">${n}</span><div class="tx">${esc(x.title)}</div></div>`; }).join("")}</div>`
    : `<div class="empty">${icon("checklist")}Агент ещё не составил план.<div class="small">Для многошаговых задач он ведёт его через plan_update.</div></div>`;
  const b = $("#pbody"); if (b && b.dataset.h !== html) { b.innerHTML = html; b.dataset.h = html; }
}
async function shellTab(init) {
  const b = $("#pbody"); if (!b) return;
  if (init || !$("#tsel")) {
    const shells = await api(`/api/shells`).catch(() => []);
    S.shells = shells;
    b.innerHTML = `<div class="pbar"><select id="tsel"><option value="agent">Команды агента</option>${shells.map(s => `<option value="${esc(s.id)}" ${S.termSel === s.id ? "selected" : ""}>${s.running ? "● " : ""}${esc(s.id)} — ${esc(s.command.slice(0, 40))}</option>`).join("")}</select>
      <span class="grow"></span><button class="btn sm" id="tnew">${icon("add")}Терминал</button><button class="btn sm ghost" id="tkill" title="Остановить процесс">${icon("stop")}</button></div>
      <pre class="term" id="term"></pre><div class="tin"><span>$</span><input id="tinp" placeholder="Ввод в выбранный терминал"></div>`;
    $("#tsel").value = shells.some(s => s.id === S.termSel) ? S.termSel : "agent"; S.termSel = $("#tsel").value;
    $("#tsel").onchange = e => { S.termSel = e.target.value; S.term = null; $("#term").innerHTML = ""; shellTab(); };
    $("#tnew").onclick = async () => { const id = "t" + Date.now().toString(36).slice(-4); try { await api("/api/shells", {method: "POST", body: {id, command: "sh -i 2>&1", chatId: S.chatId}}); S.termSel = id; S.term = null; shellTab(true); } catch (e) { toast(e.message); } };
    $("#tkill").onclick = () => S.termSel !== "agent" && api(`/api/shells/${S.termSel}/kill`, {method: "POST"});
    $("#tinp").onkeydown = async e => {
      if (e.key !== "Enter") return;
      const v = e.target.value; e.target.value = "";
      if (S.termSel === "agent") { const id = "t" + Date.now().toString(36).slice(-4); await api("/api/shells", {method: "POST", body: {id, command: v, chatId: S.chatId}}).catch(err => toast(err.message)); S.termSel = id; S.term = null; shellTab(true); }
      else api(`/api/shells/${S.termSel}/input`, {method: "POST", body: {text: v + "\n"}}).catch(err => toast(err.message));
    };
  }
  const t = $("#term"), atBottom = t.scrollHeight - t.scrollTop - t.clientHeight < 60;
  if (S.termSel === "agent") {
    const cmds = (S.chat?.messages || []).filter(m => m.role === "tool" && ["shell_exec", "shell_start", "ssh_exec", "git"].includes(m.toolName));
    const html = cmds.map(m => { const a = args(m), out = (m.content || "").replace(/^exit (\d+)\n/, ""), code = (m.content || "").match(/^exit (-?\d+)/)?.[1];
      return `<span class="cmd">$ ${esc(m.toolName === "git" ? "git " + a.args : a.command || "")}</span>${m.toolName === "ssh_exec" ? `<span class="sep">  [${esc(a.name || a.host || "ssh")}]</span>` : ""}\n${esc(out.slice(-8000))}${m.toolStatus === "RUNNING" ? '<span class="sep">…</span>' : code ? `<span class="${code === "0" ? "ok" : "bad"}">[exit ${code}]</span>` : ""}\n`; }).join("\n")
      || '<span class="sep">Агент ещё не запускал команд в этой сессии.</span>';
    if (t.dataset.h !== html) { t.innerHTML = html; t.dataset.h = html; t.scrollTop = t.scrollHeight; }
    return;
  }
  const off = S.term?.id === S.termSel ? S.term.size : 0;
  const r = await api(`/api/shells/${S.termSel}?offset=${off}`).catch(() => null); if (!r || S.tab !== "shell") return;
  if (!S.term || S.term.id !== S.termSel) { S.term = {id: S.termSel, size: 0}; t.textContent = ""; }
  if (r.text) t.append(r.text);
  S.term.size = r.size;
  if (atBottom || !off) t.scrollTop = t.scrollHeight;
}
function browserTab() {
  const b = $("#pbody");
  b.innerHTML = `<div class="pbar"><button class="ib" id="bback" title="Назад">${icon("arrow_back")}</button><input id="burl" class="grow" placeholder="Адрес"><button class="btn sm" id="bgo">Открыть</button></div>
    <div class="shot" id="shot"><img id="bimg" class="hidden" alt=""><div class="empty" id="bempty">${icon("public")}Браузер в этой сессии ещё не открыт.<div class="small">Когда агент откроет страницу, здесь будет живой экран — можно кликать и печатать.</div></div></div>
    <div class="tin"><span>${icon("keyboard")}</span><input id="btype" placeholder="Напечатать на странице (Enter — отправить с Enter)"></div>`;
  const act = body => api(`/api/browser/${S.chatId}/act`, {method: "POST", body}).then(() => setTimeout(refreshShot, 400)).catch(e => toast(e.message));
  $("#bimg").onclick = e => { const i = e.target, k = i.naturalWidth / i.clientWidth; act({action: "click", x: e.offsetX * k, y: e.offsetY * k}); };
  $("#bimg").onwheel = e => { e.preventDefault(); act({action: "scroll", dy: e.deltaY}); };
  $("#bgo").onclick = () => act({action: "goto", url: $("#burl").value});
  $("#burl").onkeydown = e => e.key === "Enter" && act({action: "goto", url: e.target.value});
  $("#bback").onclick = () => act({action: "back"});
  $("#btype").onkeydown = async e => { if (e.key !== "Enter") return; const v = e.target.value; e.target.value = ""; await act({action: "type", text: v}); act({action: "key", key: "Enter"}); };
  refreshShot();
}
async function refreshShot() {
  if (S.tab !== "browser" || !S.panel || !$("#bimg")) return;
  try {
    const r = await fetch(`/api/browser/${S.chatId}/shot`, {credentials: "same-origin"});
    if (!r.ok) throw 0;
    const url = URL.createObjectURL(await r.blob()), img = $("#bimg"), old = img.src;
    img.src = url; img.classList.remove("hidden"); $("#bempty").classList.add("hidden");
    if (old.startsWith("blob:")) URL.revokeObjectURL(old);
    const u = r.headers.get("X-Url"); if (u && document.activeElement?.id !== "burl") $("#burl").value = u;
  } catch { $("#bimg")?.classList.add("hidden"); $("#bempty")?.classList.remove("hidden"); }
}
async function filesTab() {
  const b = $("#pbody"), folders = await api("/api/files").catch(() => []);
  const root = S.fileRoot || "ws";
  b.innerHTML = `<div class="pbar"><select id="froot"><option value="ws">Рабочая папка сервера</option><option value="changes">Изменения агента</option>${folders.map(f => `<option value="f:${esc(f.name)}">Телефон: ${esc(f.name)}</option>`).join("")}</select><span class="grow"></span><span class="dim small mono ell" id="fpath"></span></div>
    <div class="files"><div class="tree" id="tree"></div><pre class="viewer" id="viewer"><span class="dim">Выберите файл</span></pre></div>`;
  $("#froot").value = root; $("#froot").onchange = e => { S.fileRoot = e.target.value; S.filePath = ""; filesTab(); };
  const tree = $("#tree");
  const view = (name, text) => { $("#fpath").textContent = name; $("#viewer").textContent = text; };
  if (root === "changes") {
    const ws = (S.chat?.messages || []).filter(m => m.role === "tool" && ["fs_write", "kb_write", "skill_save"].includes(m.toolName));
    tree.innerHTML = ws.map((m, i) => `<div class="fitem" data-i="${i}">${icon("edit_document")}<span class="ell">${esc(args(m).path || args(m).name || m.toolName)}</span></div>`).join("") || '<div class="dim small" style="padding:8px">Агент ещё ничего не записывал</div>';
    tree.onclick = e => { const f = e.target.closest("[data-i]"); if (!f) return; $$(".fitem").forEach(x => x.classList.remove("on")); f.classList.add("on"); const a = args(ws[+f.dataset.i]); view(a.path || a.name, a.content ?? JSON.stringify(a, null, 2)); };
    return;
  }
  if (root === "ws") {
    const r = await api(`/api/workspace?path=${encodeURIComponent(S.filePath)}`).catch(e => ({items: [], err: e.message}));
    const up = S.filePath ? `<div class="fitem" data-up>${icon("arrow_upward")}..</div>` : "";
    tree.innerHTML = up + (r.items || []).map(x => `<div class="fitem" data-n="${esc(x.name)}" data-d="${x.dir ? 1 : 0}">${icon(x.dir ? "folder" : "draft")}<span class="ell">${esc(x.name)}</span></div>`).join("") || up + '<div class="dim small" style="padding:8px">Пусто</div>';
    $("#fpath").textContent = "/" + S.filePath;
    tree.onclick = async e => {
      if (e.target.closest("[data-up]")) { S.filePath = S.filePath.split("/").slice(0, -1).join("/"); return filesTab(); }
      const f = e.target.closest("[data-n]"); if (!f) return; const p = (S.filePath ? S.filePath + "/" : "") + f.dataset.n;
      if (f.dataset.d === "1") { S.filePath = p; return filesTab(); }
      $$(".fitem").forEach(x => x.classList.remove("on")); f.classList.add("on");
      const r = await api(`/api/workspace?path=${encodeURIComponent(p)}`).catch(e => ({text: e.message})); view(p, r.text);
    };
    return;
  }
  const folder = root.slice(2), idx = await api(`/api/files/${encodeURIComponent(folder)}/index`).catch(() => []);
  const list = (Array.isArray(idx) ? idx : idx.files || []).filter(x => !x.deleted).map(x => x.path).sort();
  tree.innerHTML = list.slice(0, 1000).map(p => `<div class="fitem" data-p="${esc(p)}">${icon("draft")}<span class="ell">${esc(p)}</span></div>`).join("") || '<div class="dim small" style="padding:8px">Пусто</div>';
  tree.onclick = async e => {
    const f = e.target.closest("[data-p]"); if (!f) return; $$(".fitem").forEach(x => x.classList.remove("on")); f.classList.add("on");
    const r = await fetch(`/api/files/${encodeURIComponent(folder)}/content?path=${encodeURIComponent(f.dataset.p)}`, {credentials: "same-origin"});
    view(folder + "/" + f.dataset.p, r.ok ? (await r.text()).slice(0, 400000) : "Не удалось открыть");
  };
}

// ---------- polling ----------
async function tick() {
  S.tick++;
  if (document.hidden && S.tick % 5) return;
  if (S.tick % 3 === 0) { await refreshChats(); renderSide(); }
  if (S.chatId) {
    const fast = S.chat?.status === "working";
    if (fast || S.tick % 3 === 0) await loadChat();
    if (S.panel && S.tab === "shell" && S.termSel !== "agent") shellTab();
    if (S.panel && S.tab === "browser" && (fast ? S.tick % 2 === 0 : S.tick % 4 === 0)) refreshShot();
  }
}

// ---------- pages ----------
function page(title, sub, body, actions = "") {
  $("#main").innerHTML = `<div class="mhead"><button class="ib menuonly" id="menu">${icon("menu")}</button><div class="title grow">${esc(title)}</div>${actions}</div><div class="page"><div class="pagein">${sub ? `<p class="muted" style="margin-top:0">${sub}</p>` : ""}${body}</div></div>`;
  $("#menu").onclick = openSide;
}
async function playbooksPage() {
  const pbs = await api("/api/playbooks");
  page("Плейбуки", "Сохранённые сценарии «как делать X». Запуск создаёт новую сессию; агент тоже может сохранять плейбуки сам.",
    pbs.map(p => `<div class="card row"><div class="grow"><div style="font-weight:600">${esc(p.title)}</div><div class="muted small ell">${esc(p.description || p.body.split("\n")[0])}</div></div>
      <button class="btn sm" data-run="${esc(p.id)}">${icon("play_arrow")}Запустить</button><button class="ib" data-go="pb/${esc(p.id)}">${icon("edit")}</button></div>`).join("") || '<div class="empty">Плейбуков пока нет</div>',
    `<button class="btn sm primary" data-go="pb/new">${icon("add")}Новый</button>`);
  $$("[data-run]").forEach(b => b.onclick = () => runPlaybook(pbs.find(p => p.id === b.dataset.run)));
}
async function playbookEdit(id) {
  const p = id === "new" ? {id: "pb" + Date.now().toString(36), title: "", description: "", body: ""} : (await api("/api/playbooks")).find(x => x.id === id);
  if (!p) return go("playbooks");
  page(id === "new" ? "Новый плейбук" : p.title, "", `<label class="field"><span>Название</span><input id="pT" value="${esc(p.title)}"></label>
    <label class="field"><span>Когда применять</span><input id="pD" value="${esc(p.description)}"></label>
    <label class="field"><span>Шаги (Markdown)</span><textarea id="pB" style="min-height:320px">${esc(p.body)}</textarea></label>
    <div class="row"><button class="btn primary" id="pS">Сохранить</button>${id === "new" ? "" : `<button class="btn" id="pR">${icon("play_arrow")}Запустить</button><span class="grow"></span><button class="btn danger" id="pX">Удалить</button>`}</div>`);
  $("#pS").onclick = async () => { try { await api(`/api/playbooks/${p.id}`, {method: "PUT", body: {title: $("#pT").value, description: $("#pD").value, body: $("#pB").value}}); toast("Сохранено"); go("playbooks"); } catch (e) { toast(e.message); } };
  $("#pR") && ($("#pR").onclick = () => runPlaybook(p));
  $("#pX") && ($("#pX").onclick = async () => { if (confirm("Удалить плейбук?")) { await api(`/api/playbooks/${p.id}`, {method: "DELETE"}); go("playbooks"); } });
}
async function schedulePage() {
  const ts = await api("/api/tasks");
  const rows = ts.map(t => '<div class="card row"><span class="dot '+(t.last_status==="running"?"working":t.enabled?"done":"")+'"></span><div class="grow"><b>'+esc(t.title)+'</b><div class="muted small mono">'+esc(t.schedule)+' · '+(t.next_run?esc(new Date(t.next_run).toLocaleString("ru-RU")):"без следующего запуска")+'</div></div><button class="btn sm" data-trun="'+esc(t.id)+'">Сейчас</button><button class="btn sm" data-tedit="'+esc(t.id)+'">Изменить</button><button class="ib" data-tdel="'+esc(t.id)+'" title="Удалить">'+icon("delete")+'</button></div>').join("");
  page("Расписание","Управление фоновыми задачами. Удаление расписания не останавливает уже запущенный чат.",rows||'<div class="empty">Задач нет</div>','<button id="tNew" class="btn primary">Новая</button>');
  const edit = t => {
    dialog('<h3>'+(t.id?"Изменить задачу":"Новая задача")+'</h3><label class="field"><span>Название</span><input id="tTitle" value="'+esc(t.title)+'"></label><label class="field"><span>Инструкция</span><textarea id="tPrompt">'+esc(t.prompt)+'</textarea></label><label class="field"><span>Расписание (cron, every 30m, once или manual)</span><input id="tSchedule" value="'+esc(t.schedule||"manual")+'"></label><label class="field"><span>ID профиля (пусто — основной)</span><input id="tAgent" value="'+esc(t.agent||"")+'"></label><label class="row"><input type="checkbox" id="tEnabled" '+(t.enabled!==false?"checked":"")+'> Включена</label><button class="btn primary" id="tSave">Сохранить</button>');
    $("#tSave").onclick=async()=>{try{await api(t.id?"/api/tasks/"+encodeURIComponent(t.id):"/api/tasks",{method:t.id?"PUT":"POST",body:{title:$("#tTitle").value,prompt:$("#tPrompt").value,schedule:$("#tSchedule").value,agent:$("#tAgent").value,enabled:$("#tEnabled").checked}});closeDialog();schedulePage();}catch(e){toast(e.message);}};
  };
  $("#tNew").onclick=()=>edit({});
  $$("[data-tedit]").forEach(b=>b.onclick=()=>edit(ts.find(t=>t.id===b.dataset.tedit)));
  $$("[data-tdel]").forEach(b=>b.onclick=async()=>{if(!confirm("Удалить расписание?"))return;try{await api("/api/tasks/"+encodeURIComponent(b.dataset.tdel),{method:"DELETE"});schedulePage();}catch(e){toast(e.message);}});
  $$("[data-trun]").forEach(b=>b.onclick=async()=>{try{await api("/api/tasks/"+encodeURIComponent(b.dataset.trun)+"/run",{method:"POST"});toast("Запущено");schedulePage();}catch(e){toast(e.message);}});
}

// ----------- Personal task registry -----------
const TR = {scope:"user",view:"board",q:"",project:"",priority:"",status:"",date:"",page:0};
async function userTasksPage(){
  try {
    const config=await api("/api/ops/config");
    if(!config.config.modules?.tasks){page("Мои задачи","Task Registry выключен",'<button class="btn primary" id="trEnable">Настройки движков</button>');$("#trEnable").onclick=()=>go("engines");return;}
    const localDate=()=>{const n=new Date();return new Date(n.getTime()-n.getTimezoneOffset()*60000).toISOString().slice(0,10);};
    const dt=ms=>{if(!ms)return "";const n=new Date(ms);return new Date(ms-n.getTimezoneOffset()*60000).toISOString().slice(0,16);};
    const today=TR.date||localDate();
    const labels={proposed:"Предложено",open:"К выполнению",in_progress:"В работе",waiting:"Ожидание",done:"Готово",cancelled:"Отменено",rejected:"Отклонено"};
    const states=Object.keys(labels), closed=["done","cancelled","rejected"];
    const option=(values,v)=>values.map(x=>'<option value="'+esc(x[0])+'" '+(x[0]===v?"selected":"")+'>'+esc(x[1])+'</option>').join("");
    const dash=await api("/api/ops/task-dashboard?"+new URLSearchParams({today,scope:TR.scope}));
    if(location.hash.slice(1)!=="tasks")return;
    const q=new URLSearchParams({scope:TR.scope,q:TR.q,project:TR.project,priority:TR.priority,state:TR.status,today,limit:"200",offset:String(TR.page*200)});
    const list=TR.view==="today"?dash.plan:await api("/api/ops/records/task?"+q);
    if(location.hash.slice(1)!=="tasks")return;
    const active=dash.counts.open+dash.counts.in_progress+dash.counts.waiting;
    const tile=(title,n)=>'<div class="card" style="min-width:110px;flex:1"><div class="muted small">'+esc(title)+'</div><div style="font-size:24px;font-weight:600">'+esc(n)+'</div></div>';
    page("Мои задачи","Личный план и поручения агентов · единый Task Registry",
      '<div class="row" style="flex-wrap:wrap;gap:8px">'+tile("Активные",active)+tile("Просрочено",dash.overdue)+tile("На согласовании",dash.counts.proposed)+tile("Готово",dash.counts.done)+tile("Учтено, мин",dash.spentMinutes)+'</div>'+
      '<div class="card"><div class="row" style="flex-wrap:wrap;gap:6px"><select id="trScope">'+option([["user","Мои задачи"],["agent","Задачи ИИ"]],TR.scope)+'</select><select id="trView">'+option([["board","Kanban"],["list","По проектам"],["today","План дня"],["stats","Статистика"]],TR.view)+'</select><input id="trDate" type="date" value="'+esc(today)+'"><button class="btn primary" id="trNew">+ Задача</button></div>'+
      '<div class="row" style="flex-wrap:wrap;gap:6px;margin-top:8px"><input id="trQ" placeholder="Поиск" value="'+esc(TR.q)+'"><select id="trProject">'+option([["","Все проекты"],...dash.projects.map(x=>[x,x])],TR.project)+'</select><select id="trPriority">'+option([["","Все приоритеты"],...["P0","P1","P2","P3"].map(x=>[x,x])],TR.priority)+'</select><select id="trStatus">'+option([["","Все статусы"],...states.map(x=>[x,labels[x]])],TR.status)+'</select><button class="btn" id="trFind">Найти</button></div></div><div id="trContent"></div>');
    const root=$("#trContent");
    const rerender=()=>userTasksPage();
    const action=(label,fn,parent,primary=false)=>{const b=document.createElement("button");b.className="btn sm"+(primary?" primary":"");b.textContent=label;b.onclick=async()=>{try{await fn();}catch(e){toast(e.message);}};parent.append(b);return b;};
    const text=(parent,tag,value,cls)=>{const el=document.createElement(tag);el.textContent=value;if(cls)el.className=cls;parent.append(el);return el;};
    const change=async(t,patch)=>{await api("/api/ops/tasks/"+encodeURIComponent(t.id),{method:"PUT",body:{...patch,revision:t.revision}});await rerender();};
    const controls=()=>{TR.scope=$("#trScope").value;TR.view=$("#trView").value;TR.date=$("#trDate").value;TR.q=$("#trQ").value;TR.project=$("#trProject").value;TR.priority=$("#trPriority").value;TR.status=$("#trStatus").value;TR.page=0;};
    for(const id of ["trScope","trView","trDate","trProject","trPriority","trStatus"]){$("#"+id).onchange=()=>{const old=TR.scope;controls();if(old!==TR.scope){TR.project="";TR.status="";}rerender();};}
    $("#trFind").onclick=()=>{controls();rerender();};
    $("#trQ").onkeydown=e=>{if(e.key==="Enter"){controls();rerender();}};
    const form=t=>{
      const parentId=t.parent||"";
      let checks=(t.checklist||[]).map(x=>({...x}));
      dialog('<h3>'+esc(t.id?"Редактировать задачу":"Новая задача")+'</h3>'+
        '<label class="field"><span>Название</span><input id="ttTitle" value="'+esc(t.title||"")+'"></label>'+
        '<label class="field"><span>Проект</span><input id="ttProject" value="'+esc(t.project||"")+'"></label>'+
        '<label class="field"><span>Описание</span><textarea id="ttDetails">'+esc(t.details||"")+'</textarea></label>'+
        '<div class="row" style="flex-wrap:wrap"><label class="field"><span>Приоритет</span><select id="ttPriority">'+option(["P0","P1","P2","P3"].map(x=>[x,x]),t.priority||"P2")+'</select></label>'+
        '<label class="field"><span>Статус</span><select id="ttState">'+option(states.filter(x=>!["proposed","rejected"].includes(x)||x===t.state).map(x=>[x,labels[x]]),t.state||"open")+'</select></label></div>'+
        '<div class="row" style="flex-wrap:wrap"><label class="field"><span>Дедлайн</span><input type="date" id="ttDue" value="'+esc(t.due||"")+'"></label><label class="field"><span>Запланировано</span><input type="date" id="ttPlan" value="'+esc(t.plannedDate||"")+'"></label></div>'+
        '<label class="field"><span>Напоминание (местное время)</span><input type="datetime-local" id="ttReminder" value="'+esc(dt(t.reminderAt))+'"></label>'+
        '<div class="row" style="flex-wrap:wrap"><label class="field"><span>Оценка, мин</span><input type="number" min="0" max="525600" id="ttEstimate" value="'+esc(t.estimateMinutes||0)+'"></label><label class="field"><span>Затрачено, мин</span><input type="number" min="0" max="525600" id="ttSpent" value="'+esc(t.spentMinutes||0)+'"></label></div>'+
        '<label class="field"><span>Источник</span><input id="ttSource" value="'+esc(t.source||"")+'"></label><label class="field"><span>ID родительской задачи</span><input id="ttParent" value="'+esc(parentId)+'"></label>'+
        '<div id="ttChecks"></div><button class="btn sm" id="ttAdd">+ Пункт чек-листа</button><div class="row" style="justify-content:flex-end;margin-top:12px"><button class="btn primary" id="ttSave">Сохранить</button></div>');
      $(".dlg").style.width="min(760px,100%)";
      const sync=()=>{checks=$$("#ttChecks .ttCheck").map(el=>({title:el.querySelector("input[type=text]").value,done:el.querySelector("input[type=checkbox]").checked}));};
      const draw=()=>{$("#ttChecks").innerHTML=checks.map((x,i)=>'<div class="row ttCheck"><input type="checkbox" '+(x.done?"checked":"")+'><input type="text" value="'+esc(x.title)+'"><button class="btn sm" data-remove-check="'+i+'">×</button></div>').join("");$$("[data-remove-check]").forEach(b=>b.onclick=()=>{sync();checks.splice(+b.dataset.removeCheck,1);draw();});};
      $("#ttAdd").onclick=()=>{sync();checks.push({title:"",done:false});draw();};draw();
      $("#ttSave").onclick=async()=>{try{sync();const reminder=$("#ttReminder").value;const body={title:$("#ttTitle").value,project:$("#ttProject").value,details:$("#ttDetails").value,priority:$("#ttPriority").value,state:$("#ttState").value,due:$("#ttDue").value,plannedDate:$("#ttPlan").value,reminderAt:reminder?new Date(reminder).getTime():0,estimateMinutes:Number($("#ttEstimate").value),spentMinutes:Number($("#ttSpent").value),source:$("#ttSource").value,parent:$("#ttParent").value,checklist:checks};
        if(t.id)body.revision=t.revision;else body.scope=TR.scope;
        await api("/api/ops/tasks/"+encodeURIComponent(t.id||"new"),{method:"PUT",body});closeDialog();await rerender();}catch(e){toast(e.message);}};
    };
    $("#trNew").onclick=()=>form({plannedDate:TR.view==="today"?today:"",project:TR.project});
    const taskCard=(t,parent)=>{
      const el=document.createElement("div");el.className="card";el.style.minWidth="0";el.style.margin="6px 0";
      const head=document.createElement("div");head.className="row";head.style.flexWrap="wrap";
      text(head,"b",t.priority+" · "+t.title);if(t.overdue){const z=text(head,"span","Просрочено","small");z.style.color="#dc4444";}el.append(head);
      text(el,"div",labels[t.state]+" · "+(t.project||"Без проекта")+(t.due?" · до "+t.due:""),"muted small");
      if(t.details)text(el,"p",t.details,"small");
      if(t.parent)text(el,"div","Подзадача: "+(list.find(x=>x.id===t.parent)?.title||t.parent),"muted small");
      if(t.checklist.length){
        text(el,"div","Чек-лист "+t.checklist.filter(x=>x.done).length+"/"+t.checklist.length,"muted small");
        t.checklist.forEach((x,i)=>{const label=document.createElement("label");label.className="row";const ck=document.createElement("input");ck.type="checkbox";ck.checked=x.done;ck.onchange=async()=>{try{await change(t,{checklist:t.checklist.map((v,j)=>j===i?{...v,done:ck.checked}:v)});}catch(e){ck.checked=x.done;toast(e.message);}};label.append(ck,document.createTextNode(x.title));el.append(label);});
      }
      text(el,"div","Время: "+t.spentMinutes+" / "+t.estimateMinutes+" мин"+(t.timerStarted?" · таймер запущен":""),"muted small");
      if(t.plannedDate)text(el,"div","План: "+t.plannedDate,"muted small");
      if(t.reminderAt)text(el,"div","Напоминание: "+new Date(t.reminderAt).toLocaleString("ru-RU"),"muted small");
      const row=document.createElement("div");row.className="row";row.style.flexWrap="wrap";el.append(row);
      action("Изменить",()=>form(t),row);
      if(t.state==="proposed"){
        for(const accept of [true,false])action(accept?"Принять":"Отклонить",async()=>{await api("/api/ops/tasks/"+encodeURIComponent(t.id)+"/decision",{method:"POST",body:{accept,revision:t.revision}});await rerender();},row,accept);
      }else{
        const status=document.createElement("select");status.innerHTML=option(states.filter(x=>!["proposed","rejected"].includes(x)||x===t.state).map(x=>[x,labels[x]]),t.state);status.onchange=async()=>{try{await change(t,{state:status.value});}catch(e){status.value=t.state;toast(e.message);}};row.append(status);
        if(!closed.includes(t.state)){
          action("На "+today,()=>change(t,{plannedDate:today}),row);
          if(t.scope==="user")action(t.timerStarted?"Стоп":"Старт",async()=>{await api("/api/ops/tasks/"+encodeURIComponent(t.id)+"/timer",{method:"POST",body:{start:!t.timerStarted,revision:t.revision}});await rerender();},row);
          action("+ Подзадача",()=>form({parent:t.id,project:t.project,priority:t.priority}),row);
        }
        if(TR.view==="board"&&!closed.includes(t.state)){el.draggable=true;el.ondragstart=e=>e.dataTransfer.setData("text/plain",t.id);}
      }
      action("Удалить",async()=>{if(confirm("Удалить задачу?")){await api("/api/ops/tasks/"+encodeURIComponent(t.id),{method:"DELETE"});await rerender();}},row);
      const history=document.createElement("details");const sum=document.createElement("summary");sum.textContent="Источник и история";history.append(sum);text(history,"div",t.source||"Нет источника","small");text(history,"div","Профиль: "+t.owner+" · ID: "+t.id,"muted small");
      if(t.chat){const a=document.createElement("a");a.href="#s/"+encodeURIComponent(t.chat);a.textContent="Исходный чат";history.append(a);}
      for(const h of [...t.history].reverse())text(history,"div",new Date(h.at).toLocaleString("ru-RU")+" · "+h.actor+" · "+h.action+" · "+h.fields.join(", "),"small");
      el.append(history);parent.append(el);
    };
    if(TR.view==="stats"){
      text(root,"h3","Выполнено за 7 дней (UTC)");
      const max=Math.max(1,...dash.completedByDay.map(x=>x.completed));
      for(const x of dash.completedByDay){const r=document.createElement("div");r.className="row";text(r,"span",x.date,"small");const b=document.createElement("div");b.style.cssText="height:12px;border-radius:5px;background:#528ad5;width:"+Math.round(100*x.completed/max)+"%;max-width:60%";r.append(b);text(r,"span",String(x.completed));root.append(r);}
      text(root,"p","Затрачено за всё время: "+dash.spentMinutes+" мин. Повторно открытые задачи не считаются завершёнными.","muted");
    }else if(TR.view==="today"){
      text(root,"h3","План на "+today+" · осталось по оценкам "+dash.plannedMinutes+" мин");
      text(root,"p","Запланированные, срочные P0 и задачи с наступившим дедлайном. Список не меняет задачи автоматически.","muted small");
      list.forEach(t=>taskCard(t,root));
    }else if(TR.view==="board"){
      const board=document.createElement("div");board.style.cssText="display:flex;gap:10px;overflow-x:auto;align-items:flex-start;padding-bottom:10px";
      for(const s of states.filter(x=>(TR.scope==="user"||!["proposed","rejected"].includes(x))&&(!TR.status||x===TR.status))){
        const col=document.createElement("div");col.style.cssText="flex:0 0 270px;min-width:0";text(col,"h3",labels[s]+" · "+list.filter(t=>t.state===s).length);
        col.ondragover=e=>{if(!["proposed","rejected"].includes(s))e.preventDefault();};
        col.ondrop=async e=>{e.preventDefault();const t=list.find(x=>x.id===e.dataTransfer.getData("text/plain"));if(t&&t.state!=="proposed"&&!["proposed","rejected"].includes(s)){try{await change(t,{state:s});}catch(err){toast(err.message);}}};
        list.filter(t=>t.state===s).forEach(t=>taskCard(t,col));board.append(col);
      }root.append(board);
    }else{
      for(const project of [...new Set(list.map(t=>t.project))].sort()){text(root,"h3",project||"Без проекта");list.filter(t=>t.project===project).forEach(t=>taskCard(t,root));}
    }
    if(!list.length&&TR.view!=="stats")text(root,"p","Задач нет","muted");
    if(["board","list"].includes(TR.view)){const r=document.createElement("div");r.className="row";root.append(r);action("←",()=>{TR.page=Math.max(0,TR.page-1);return rerender();},r).disabled=TR.page===0;text(r,"span","Страница "+(TR.page+1),"muted small");action("→",()=>{TR.page++;return rerender();},r).disabled=list.length<200;}
  }catch(e){if(location.hash.slice(1)==="tasks")page("Мои задачи","",'<div class="card">'+esc(e.message)+'</div>');}
}
async function enginesPage() {
  try {
    const {available,config}=await api("/api/ops/config");
    const names={tasks:"Реестр задач",events:"События",workflows:"Workflow",artifacts:"Артефакты",inspector:"Инспектор инструментов",observability:"Метрики",permissions:"Разрешения профилей",providers:"Лимиты провайдеров",data_policy:"Политика модельных адресов",benchmark:"Бенчмарк",backup:"Резервирование",memory:"Память v2",sharding:"Шардирование SQLite"};
    const conf={...config,modules:{...(config.modules||{})}};
    const toggles=available.map(k=>'<label class="row" style="padding:6px 0"><input type="checkbox" data-engine="'+esc(k)+'" '+(conf.modules[k]?"checked":"")+'><span>'+esc(names[k]||k)+'</span><span class="grow"></span><span class="muted small">'+esc(k)+'</span></label>').join("");
    page("Дополнительные движки","Независимые модули, выключенные по умолчанию. Управление администратором.",
      '<details class="card"><summary><b>Конфигурация модулей</b></summary>'+toggles+
      '<label class="field"><span>Точные списки инструментов по ID профиля (JSON)</span><textarea id="ePerm">'+esc(JSON.stringify(conf.permissions||{},null,2))+'</textarea></label>'+
      '<label class="field"><span>Целевой размер шарда (МиБ)</span><input type="number" min="1" max="1024" id="eShardSize" value="'+esc(conf.shardMiB||64)+'"></label>'+
      '<label class="field"><span>Разрешённые base URL (JSON)</span><textarea id="eUrls">'+esc(JSON.stringify(conf.endpoints||[],null,2))+'</textarea></label>'+
      '<label class="field"><span>Лимиты по base URL (JSON: concurrency, dailyCalls)</span><textarea id="eLimits">'+esc(JSON.stringify(conf.providerLimits||{},null,2))+'</textarea></label>'+
      '<p class="muted small">Permissions отключает обычные device-токены; сначала настройте списки инструментов.</p>'+
      '<button class="btn primary" id="eSave">Сохранить</button></details><div class="card"><div class="row" style="flex-wrap:wrap" id="eActions"></div><div id="eRows" style="margin-top:12px"></div></div>');
    $("#eSave").onclick=async()=>{try{const mods=Object.fromEntries($$("[data-engine]").map(x=>[x.dataset.engine,x.checked]));
      if(mods.permissions&&!conf.modules.permissions&&!confirm("Включение Permission Engine ограничит инструменты и отключит обычные device-токены. Продолжить?"))return;
      await api("/api/ops/config",{method:"PUT",body:{modules:mods,shardMiB:Number($("#eShardSize").value),permissions:JSON.parse($("#ePerm").value),endpoints:JSON.parse($("#eUrls").value),providerLimits:JSON.parse($("#eLimits").value)}});toast("Сохранено");enginesPage();}catch(e){toast(e.message);}};
    const buttons=$("#eActions"),out=$("#eRows");
    const button=(label,fn,root=buttons,primary=false)=>{const b=document.createElement("button");b.className="btn sm"+(primary?" primary":"");b.textContent=label;b.onclick=async()=>{try{await fn();}catch(e){toast(e.message);}};root.append(b);return b;};
    const card=(title,subtitle)=>{const e=document.createElement("div");e.className="card";const h=document.createElement("b");h.textContent=title;e.append(h);if(subtitle){const p=document.createElement("div");p.className="muted small";p.textContent=subtitle;e.append(p);}out.append(e);return e;};
    const detail=(root,data)=>{const x=document.createElement("details"),s=document.createElement("summary"),p=document.createElement("pre");s.textContent="Подробности";p.style.whiteSpace="pre-wrap";p.style.overflowWrap="anywhere";p.textContent=JSON.stringify(data,null,2);x.append(s,p);root.append(x);};
    const show=data=>{out.innerHTML="";detail(out,data);out.firstChild.open=true;};
    const edit=(label,path,method,body,refresh)=>{dialog("<h3>"+esc(label)+"</h3><textarea id='eBody' style='width:100%;min-height:180px'>"+esc(JSON.stringify(body,null,2))+"</textarea><button class='btn primary' id='eGo'>Сохранить</button>");
      $("#eGo").onclick=async()=>{const go=$("#eGo");go.disabled=true;try{const r=await api("/api/ops/"+path,{method,body:JSON.parse($("#eBody").value)});closeDialog();if(refresh)await refresh(r);else show(r);}catch(e){toast(e.message);go.disabled=false;}};};
    const remove=async(path,refresh)=>{if(confirm("Удалить запись?")){await api("/api/ops/"+path,{method:"DELETE"});await refresh();}};
    const select=(id,values,value)=>'<select id="'+id+'">'+values.map(x=>'<option value="'+esc(x)+'" '+(x===value?"selected":"")+'>'+esc(x)+'</option>').join("")+'</select>';
    let taskPage=0;
    const tasks=async()=>{const oldQ=$("#eTaskQ")?.value||"",oldState=$("#eTaskState")?.value||"";
      out.innerHTML='<div class="row"><input id="eTaskQ" placeholder="Поиск" value="'+esc(oldQ)+'">'+select("eTaskState",["","open","waiting","done","cancelled"],oldState)+'<button class="btn sm" id="eTaskFind">Найти</button><button class="btn sm primary" id="eTaskNew">Новая</button></div>';
      $("#eTaskFind").onclick=()=>{taskPage=0;tasks().catch(e=>toast(e.message));};$("#eTaskNew").onclick=()=>taskForm({});
      const q=new URLSearchParams({q:oldQ,state:oldState,limit:"50",offset:String(taskPage*50)});
      const rows=await api("/api/ops/records/task?"+q);if(!out.isConnected)return;
      for(const t of rows){const c=card(t.priority+" · "+t.title,t.state+" · "+(t.due||"Без срока")+" · "+t.owner);if(t.details){const p=document.createElement("p");p.textContent=t.details;c.append(p);}button("Изменить",()=>taskForm(t),c);button("Удалить",()=>remove("tasks/"+encodeURIComponent(t.id),tasks),c);}
      button("←",async()=>{taskPage=Math.max(0,taskPage-1);await tasks();},out).disabled=taskPage===0;
      button("→",async()=>{taskPage++;await tasks();},out).disabled=rows.length<50;
    };
    const taskForm=t=>{dialog('<h3>Задача</h3><label class="field"><span>Название</span><input id="etTitle" value="'+esc(t.title||"")+'"></label>'+
      '<label class="field"><span>Приоритет</span>'+select("etPriority",["P0","P1","P2","P3"],t.priority||"P2")+'</label><label class="field"><span>Статус</span>'+select("etState",["open","waiting","done","cancelled"],t.state||"open")+'</label>'+
      '<label class="field"><span>Срок</span><input type="date" id="etDue" value="'+esc(t.due||"")+'"></label><label class="field"><span>Описание</span><textarea id="etDetails">'+esc(t.details||"")+'</textarea></label>'+
      '<label class="field"><span>Источник</span><input id="etSource" value="'+esc(t.source||"")+'"></label><button class="btn primary" id="etSave">Сохранить</button>');
      $("#etSave").onclick=async()=>{try{await api("/api/ops/tasks/"+encodeURIComponent(t.id||"new"),{method:"PUT",body:{title:$("#etTitle").value,priority:$("#etPriority").value,state:$("#etState").value,due:$("#etDue").value,details:$("#etDetails").value,source:$("#etSource").value}});closeDialog();await tasks();}catch(e){toast(e.message);}};};
    const sources=async()=>{const rows=await api("/api/ops/sources");out.innerHTML="";button("Новый источник",()=>edit("Источник событий","sources","POST",{title:"",kinds:["mail.received"],perMinute:10,perDay:200},async r=>{
      dialog('<h3>Токен источника — показан один раз</h3><p class="muted">Сохраните в защищённом месте. Используйте Authorization: Bearer.</p><input readonly style="width:100%" value="'+esc(r.token)+'"><p class="small">'+esc("/api/ops/ingress/"+r.id)+'</p><button class="btn" id="esDone">Закрыть</button>');$("#esDone").onclick=()=>{closeDialog();sources().catch(e=>toast(e.message));};
    }),out,true);
      rows.forEach(s=>{const c=card(s.title,(s.enabled?"Активен":"Отозван")+" · "+s.kinds.join(", ")+" · "+s.perMinute+"/мин");detail(c,s);if(s.enabled)button("Отозвать",()=>remove("sources/"+encodeURIComponent(s.id),sources),c);});};
    const workflows=async()=>{const rows=await api("/api/ops/records/workflow");out.innerHTML="";button("Новый workflow",()=>workflowForm({}),out,true);
      rows.forEach(w=>{const c=card(w.title,(w.enabled?"Активен":"Выключен")+" · "+w.event+" · "+w.steps.length+" шагов");const p=document.createElement("p");p.textContent=w.steps.map(x=>x.id+": "+x.type).join(" → ");c.append(p);button("Редактировать",()=>workflowForm(w),c);button("Удалить",()=>remove("workflows/"+encodeURIComponent(w.id),workflows),c);});};
    const workflowForm=async w=>{const src=conf.modules.events?await api("/api/ops/sources"):[],sched=await api("/api/tasks");let steps=(w.steps||[]).map(x=>({...x}));let serial=steps.length;
      const opts=(xs,val)=>xs.map(x=>'<option value="'+esc(x.id)+'" '+(x.id===val?"selected":"")+'>'+esc(x.title||x.id)+'</option>').join("");
      dialog('<h3>Workflow · зависимости шагов</h3><label class="field"><span>Название</span><input id="ewTitle" value="'+esc(w.title||"")+'"></label>'+
        '<label class="field"><span>Тип события</span><input id="ewEvent" value="'+esc(w.event||"mail.received")+'"></label><label class="field"><span>Источник</span><select id="ewSource">'+opts([{id:"admin",title:"Администратор"},...src.filter(x=>x.enabled)],w.source||"admin")+'</select></label>'+
        '<label class="field"><span>Поле условия (необязательно)</span><input id="ewField" value="'+esc(w.condition?.field||"")+'"></label><label class="field"><span>Равенство (JSON)</span><input id="ewEquals" value="'+esc(JSON.stringify(w.condition?.equals??true))+'"></label>'+
        '<label class="row"><input id="ewEnabled" type="checkbox" '+(w.enabled?"checked":"")+'> Активен</label><div id="ewNodes"></div><div class="row"><button class="btn sm" id="ewAdd">+ Шаг</button><button class="btn primary" id="ewSave">Сохранить</button></div>');
      const sync=()=>{steps=$$("#ewNodes .ewNode").map(n=>{const get=k=>n.querySelector('[data-k="'+k+'"]');const type=get("type").value;
        const x={id:get("id").value,after:get("after").value.split(",").map(s=>s.trim()).filter(Boolean),type};
        if(type==="dispatch"){x.task=get("task").value;x.requireVerified=get("verified").checked;}else{x.title=get("title").value;if(type==="record")x.priority=get("priority").value;}return x;});};
      const draw=()=>{$("#ewNodes").innerHTML=steps.map((x,i)=>'<div class="card ewNode"><div class="row"><b>Шаг '+(i+1)+'</b><span class="grow"></span><button class="btn sm" data-remove="'+i+'">Удалить</button></div>'+
        '<label class="field"><span>ID шага</span><input data-k="id" value="'+esc(x.id)+'"></label><label class="field"><span>После (ID через запятую)</span><input data-k="after" value="'+esc((x.after||[]).join(", "))+'"></label>'+
        '<label class="field"><span>Тип</span><select data-k="type">'+["record","approval","dispatch"].map(t=>'<option '+(t===x.type?"selected":"")+'>'+t+'</option>').join("")+'</select></label>'+
        (x.type==="dispatch"?'<label class="field"><span>Расписание</span><select data-k="task">'+opts(sched.filter(t=>t.enabled),x.task)+'</select></label><label class="row"><input type="checkbox" data-k="verified" '+(x.requireVerified?"checked":"")+'> Требовать PASSED</label>':
        '<label class="field"><span>Название действия</span><input data-k="title" value="'+esc(x.title||"")+'"></label>'+(x.type==="record"?'<label class="field"><span>Приоритет</span><select data-k="priority">'+["P0","P1","P2","P3"].map(t=>'<option '+(t===(x.priority||"P2")?"selected":"")+'>'+t+'</option>').join("")+'</select></label>':""))+'</div>').join("");
        $$("#ewNodes [data-remove]").forEach(b=>b.onclick=()=>{sync();steps.splice(+b.dataset.remove,1);draw();});
        $$("#ewNodes [data-k=type]").forEach((s,i)=>s.onchange=()=>{const wanted=s.value;s.value=steps[i].type;sync();steps[i]={id:steps[i].id,after:steps[i].after,type:wanted};draw();});};
      $("#ewAdd").onclick=()=>{sync();let id;do{id="step"+(++serial)}while(steps.some(x=>x.id===id));steps.push({id,type:"record",after:steps.length?[steps[steps.length-1].id]:[],title:"",priority:"P2"});draw();};
      $("#ewSave").onclick=async()=>{try{sync();const field=$("#ewField").value.trim();await api("/api/ops/workflows/"+encodeURIComponent(w.id||"new"),{method:"PUT",body:{title:$("#ewTitle").value,event:$("#ewEvent").value,source:$("#ewSource").value,condition:field?{field,equals:JSON.parse($("#ewEquals").value)}:null,enabled:$("#ewEnabled").checked,steps}});closeDialog();await workflows();}catch(e){toast(e.message);}};draw();};
    const runs=async()=>{const rows=await api("/api/ops/records/workflow_run");out.innerHTML="";button("Обновить",runs,out);
      rows.forEach(r=>{const c=card(r.definition?.title||r.workflow,r.status+" · "+new Date(r.at).toLocaleString("ru-RU"));for(const [id,n] of Object.entries(r.nodes||{})){const row=document.createElement("div");row.className="row";const label=document.createElement("span");label.textContent=id+" · "+n.status+(n.verification?" · "+n.verification:"");row.append(label);c.append(row);
        if(n.chat){const a=document.createElement("a");a.textContent="Чат";a.href="#s/"+encodeURIComponent(n.chat);row.append(a);}
        if(n.status==="waiting"&&!["done","failed","unverified","cancelled"].includes(r.status)){for(const approve of [true,false])button(approve?"Подтвердить":"Отклонить",async()=>{if(confirm("Применить решение к шагу "+id+"?")){await api("/api/ops/runs/"+encodeURIComponent(r.id)+"/nodes/"+encodeURIComponent(id)+"/decision",{method:"POST",body:{approve}});await runs();}},row);}
      }detail(c,r);if(!["done","failed","unverified","cancelled"].includes(r.status))button("Отменить дальнейшие шаги",async()=>{if(confirm("Уже запущенный агент может продолжать работу. Отменить дальнейшие шаги?")){await api("/api/ops/runs/"+encodeURIComponent(r.id)+"/cancel",{method:"POST",body:{}});await runs();}},c);});};
    const artifacts=async()=>{const rows=await api("/api/ops/records/artifact");out.innerHTML="";button("Зарегистрировать файл",()=>edit("Артефакт","artifacts","POST",{path:"report.pdf"},artifacts),out,true);rows.forEach(r=>{const c=card(r.name,Math.round(r.size/1024)+" КБ · "+(r.owner||"admin"));const a=document.createElement("a");a.className="btn sm";a.textContent="Скачать";a.href="/api/ops/artifacts/"+encodeURIComponent(r.id);c.append(a);button("Удалить",()=>remove("artifacts/"+encodeURIComponent(r.id),artifacts),c);detail(c,r);});};
    const memory=async()=>{const rows=await api("/api/ops/records/memory");out.innerHTML="";rows.forEach(r=>{const c=card(r.source,r.owner+" · "+r.confidence+(r.expires?" · до "+r.expires:""));const p=document.createElement("p");p.textContent=r.text;c.append(p);button("Удалить",()=>remove("memory/"+encodeURIComponent(r.id),memory),c);});};
    const simple=async(path,formatter)=>{const rows=await api("/api/ops/"+path);out.innerHTML="";if(!Array.isArray(rows)){show(rows);return;}rows.forEach(r=>{const [h,s]=formatter(r);detail(card(h,s),r);});};
    if(conf.modules.tasks)button("Мои задачи",()=>go("tasks"));
    if(conf.modules.events){button("Источники",sources);button("События",()=>simple("records/event",r=>[r.kind,r.source+" · "+r.id]));button("Опубликовать",()=>edit("Событие","events","POST",{id:"",kind:"mail.received",data:{}}));}
    if(conf.modules.workflows){button("Сценарии",workflows);button("Запуски",runs);}
    if(conf.modules.artifacts)button("Артефакты",artifacts);
    if(conf.modules.memory)button("Память",memory);
    button("SQLite",async()=>show(await api("/api/ops/shards")));
    if(conf.modules.providers)button("Провайдеры",()=>simple("providers",r=>[r.endpoint,r.calls+"/"+r.dailyCalls+" запросов · активных "+r.active+"/"+r.concurrency]));
    if(conf.modules.inspector)button("Инспектор",async()=>{const rs=await api("/api/ops/inspector");out.innerHTML="";for(const [id,r] of Object.entries(rs)){const c=card(r.profile,id+" · "+new Date(r.at).toLocaleString("ru-RU"));detail(c,r.tools);}});
    if(conf.modules.observability)button("Метрики",()=>simple("metrics",r=>[r.tool+" · "+r.status,r.count+" вызовов · среднее "+Math.round(r.total_ms/Math.max(r.count,1))+" мс"]));
    if(conf.modules.benchmark){button("Бенчмарки",()=>simple("records/benchmark",r=>[r.model,r.status+" · "+(r.cases||[]).filter(x=>x.status==="passed").length+"/"+(r.cases||[]).length]));button("Запустить тест",()=>{if(confirm("Тест делает реальные запросы к выбранной модели. Продолжить?"))edit("Бенчмарк","benchmark","POST",{model:S.settings.model||"",suite:"standard",timeout:30});});}
    if(conf.modules.backup){const a=document.createElement("a");a.className="btn sm";a.href="/api/ops/snapshot";a.textContent="Экспорт метаданных";buttons.append(a);}
    if(conf.modules.tasks){out.innerHTML='<button class="btn primary" id="openTaskRegistry">Открыть реестр задач</button>';$("#openTaskRegistry").onclick=()=>go("tasks");}
    else if(conf.modules.workflows)await runs();
    else if(!Object.values(conf.modules).some(Boolean)){out.textContent="Все модули выключены. Откройте конфигурацию и включите нужные.";}
  } catch(e){page("Дополнительные движки","",'<div class="card">'+esc(e.message)+'</div>');}
}
async function kbPage() {
  const kb = await api("/api/knowledge");
  page("Знания", "memory.md, persona.md, rules.md и другие файлы, общие с телефоном.",
    kb.map(k => `<div class="card row" data-kb="${esc(k.name)}" style="cursor:pointer">${icon("description")}<div class="grow"><div style="font-weight:600">${esc(k.name)}</div><div class="muted small ell">${esc(k.description || (k.content || "").slice(0, 120))}</div></div></div>`).join(""));
  $$("[data-kb]").forEach(c => c.onclick = () => {
    const k = kb.find(x => x.name === c.dataset.kb);
    dialog(`<h3>${esc(k.name)}</h3><label class="field"><textarea id="kbT" style="min-height:360px">${esc(k.content || "")}</textarea></label><div class="row" style="justify-content:flex-end"><button class="btn ghost" onclick="closeDialog()">Закрыть</button><button class="btn primary" id="kbS">Сохранить</button></div>`);
    $(".dlg").style.width = "min(820px,100%)";
    $("#kbS").onclick = async () => { await api(`/api/knowledge/${encodeURIComponent(k.name)}`, {method: "PUT", body: {...k, content: $("#kbT").value}}); closeDialog(); toast("Сохранено"); kbPage(); };
  });
}
const skPerm = k => (k.tools?.length || k.permissions?.length || k.scripts) ? `<div class="dim small">${[k.tools?.length ? "инструменты: " + k.tools.join(", ") : "", k.permissions?.length ? "разрешения: " + k.permissions.join(", ") : "", k.scripts ? "есть скрипты" : ""].filter(Boolean).map(esc).join(" · ")}</div>` : "";
async function skillVersions(d) {
  const vs = await api(`/api/skills/${encodeURIComponent(d)}/versions`).catch(e => (toast(e.message), []));
  dialog(`<h3>Версии навыка ${esc(d)}</h3><div class="muted small">Прежние версии сохраняются при каждом обновлении, хранятся последние 10. Возврат тоже сохраняет текущую версию.</div>
    <div style="max-height:50vh;overflow:auto;margin:10px 0">${vs.map(v => `<div class="card row small"><div class="grow">${new Date(v.t).toLocaleString("ru-RU")}${v.version ? ` · v${esc(v.version)}` : ""} · файлов ${v.files}<div class="dim ell">${esc(v.description)}</div></div><button class="btn sm ghost" data-skrv="${esc(v.id)}">${icon("restore")}Вернуть</button></div>`).join("") || '<div class="dim small">Прежних версий нет</div>'}</div>
    <div class="row" style="justify-content:flex-end"><button class="btn" onclick="closeDialog()">Закрыть</button></div>`);
  $$("[data-skrv]").forEach(b => b.onclick = async () => { b.disabled = true;
    try { await api(`/api/skills/${encodeURIComponent(d)}/versions/${b.dataset.skrv}/restore`, {method: "POST"}); toast("Версия возвращена"); closeDialog(); skillsPage("installed"); }
    catch (e) { toast(e.message); b.disabled = false; } });
}
function pkgDialog(title, skills, install) {
  dialog(`<h3>${esc(title)}</h3><div class="muted small">Найдено навыков: ${skills.length}. Скрипты из пакета не запускаются при установке.</div>
    <div style="max-height:50vh;overflow:auto;margin:10px 0">${skills.map((k, i) => `<label class="card row small" style="align-items:flex-start"><input type="checkbox" data-pk="${i}" checked>
      <div class="grow" style="min-width:0"><b>${esc(k.name)}</b>${k.version ? ` <span class="dim">v${esc(k.version)}</span>` : ""} <span class="dim">${esc(k.path || "/")} · файлов ${+k.fileCount || 0}</span>
      <div class="muted">${esc((k.description || "").slice(0, 240))}</div>${skPerm(k)}${k.skipped?.length ? `<div class="dim">Пропущено: ${esc(k.skipped.slice(0, 5).join("; "))}${k.skipped.length > 5 ? "…" : ""}</div>` : ""}</div></label>`).join("")}</div>
    <label class="row small"><input type="checkbox" id="pkEn" checked> Сразу включить</label>
    <div class="row" style="justify-content:flex-end;gap:8px;margin-top:12px"><button class="btn ghost" onclick="closeDialog()">Отмена</button><button class="btn primary" id="pkGo">Установить</button></div>`);
  $("#pkGo").onclick = async () => { const only = skills.filter((_, i) => $(`[data-pk="${i}"]`).checked).map(k => k.dir); if (!only.length) return toast("Ничего не выбрано");
    $("#pkGo").disabled = true;
    try { const x = await install(only, $("#pkEn").checked); toast("Установлено: " + x.installed.map(k => k.name + (k.updated ? " (обновлён)" : "")).join(", ")); closeDialog(); skillsPage("installed"); }
    catch (e) { toast(e.message); $("#pkGo").disabled = false; } };
}
async function skillsPage(tab = S.skTab || "installed") {
  S.skTab = tab;
  const tabs = `<div class="row" style="gap:6px;margin-bottom:12px">${[["installed", "Установленные"], ["market", "Магазин Claude"]].map(([k, n]) => `<button class="btn ${k === tab ? "primary" : "ghost"} sm" data-sktab="${k}">${n}</button>`).join("")}</div>`;
  const bindTabs = () => $$("[data-sktab]").forEach(b => b.onclick = () => skillsPage(b.dataset.sktab));
  if (tab === "installed") {
    const sk = await api("/api/skills");
    page("Навыки", `Установлено: ${sk.length}. В промпт они не попадают: агент находит нужные через skill_search и загружает через skill_load.`,
      tabs + `<div class="row" style="gap:8px;margin:0 0 10px"><div class="search grow" style="margin:0">${icon("search", "dim")}<input id="skQ" placeholder="Фильтр"></div>
      <button class="btn ghost sm" id="skZip">${icon("folder_zip")}Импорт ZIP</button><button class="btn ghost sm" id="skGit">${icon("cloud_download")}Из git</button><a class="btn ghost sm" href="/api/skills/export" download>${icon("download")}Экспорт ZIP</a><input type="file" id="skZipF" accept=".zip,application/zip" class="hidden"></div>
      <div id="skRepos"></div><div id="skL"></div>`);
    const st = await api("/api/settings").catch(() => ({}));
    $("#skRepos").innerHTML = (st.skillGitRepos || []).map((r, i) => `<div class="card row small">${icon("lock", "dim")}<div class="grow ell">${esc(r.url)}${r.ref ? " · " + esc(r.ref) : ""}${r.secret ? ` · сейф: ${esc(r.secret)}` : ""}</div>
      <button class="btn sm ghost" data-rup="${i}">${icon("sync")}Обновить</button><button class="ib" data-rdel="${i}" title="Убрать источник">${icon("close")}</button></div>`).join("");
    $$("[data-rup]").forEach(b => b.onclick = async () => { const r = st.skillGitRepos[+b.dataset.rup]; b.disabled = true;
      try { const x = await api("/api/skills/import/git", {method: "POST", body: {url: r.url, ref: r.ref, secret: r.secret, only: r.only}}); toast("Обновлено: " + (x.installed.map(k => k.name).join(", ") || "ничего") + (x.missing.length ? ". Нет в репозитории: " + x.missing.join(", ") : "")); skillsPage(); }
      catch (e) { toast(e.message); b.disabled = false; } });
    $$("[data-rdel]").forEach(b => b.onclick = async () => { const repos = st.skillGitRepos.filter((_, i) => i !== +b.dataset.rdel);
      await api("/api/skills/git-repos", {method: "PUT", body: {repos}}); skillsPage(); });
    $("#skZip").onclick = () => $("#skZipF").click();
    $("#skZipF").onchange = async e => { const f = e.target.files[0]; if (!f) return; const buf = await f.arrayBuffer();
      const send = async q => { const r = await fetch("/api/skills/import/zip?" + q, {method: "POST", body: buf, headers: {"Content-Type": "application/zip"}, credentials: "same-origin"});
        const d = await r.json().catch(() => ({})); if (!r.ok) throw new Error(d.detail || r.statusText); return d; };
      try { const p = await send("dry=1"); pkgDialog("ZIP: " + f.name, p.skills, async (only, enabled) => send(`enabled=${enabled ? 1 : 0}&only=${encodeURIComponent(only.join(","))}`)); }
      catch (err) { toast(err.message); } e.target.value = ""; };
    $("#skGit").onclick = async () => {
      const v = await api("/api/vault").catch(() => []);
      dialog(`<h3>Навыки из git-репозитория</h3><div class="muted small">HTTPS-адрес репозитория или магазина навыков. Для закрытого выберите запись сейфа: логин из поля «Пользователь», пароль или токен из секрета. В модель они не попадают, хост должен быть в «Сайтах» записи.</div>
        <label class="field">Адрес<input id="gU" placeholder="https://git.company.ru/team/skills.git"></label><label class="field">Ветка или тег<input id="gR" placeholder="по умолчанию"></label>
        <label class="field">Учётные данные<select id="gS"><option value="">Открытый репозиторий</option>${v.map(e => `<option value="${esc(e.name)}">${esc(e.name)}${e.user ? " · " + esc(e.user) : ""}</option>`).join("")}</select></label>
        <label class="row small"><input type="checkbox" id="gSave" checked> Запомнить источник для обновлений</label>
        <div class="row" style="justify-content:flex-end;gap:8px;margin-top:12px"><button class="btn ghost" onclick="closeDialog()">Отмена</button><button class="btn primary" id="gGo">Найти навыки</button></div>`);
      $("#gGo").onclick = async () => { const b = {url: $("#gU").value.trim(), ref: $("#gR").value.trim(), secret: $("#gS").value}, save = $("#gSave").checked;
        $("#gGo").disabled = true; $("#gGo").textContent = "Клонирую…";
        try { const p = await api("/api/skills/import/git", {method: "POST", body: {...b, dry: true}});
          pkgDialog(b.url + (p.commit ? " @ " + p.commit.slice(0, 12) : ""), p.skills, (only, enabled) => api("/api/skills/import/git", {method: "POST", body: {...b, only, enabled, save, commit: p.commit}})); }
        catch (e) { toast(e.message); $("#gGo").disabled = false; $("#gGo").textContent = "Найти навыки"; } };
    };
    const draw = q => { $("#skL").innerHTML = sk.filter(k => !q || (k.name + " " + (k.description || "")).toLowerCase().includes(q)).slice(0, 300).map(k => `<div class="card row">${icon("bolt")}<div class="grow" style="min-width:0"><div style="font-weight:600">${esc(k.name)}${k.version ? ` <span class="dim small">v${esc(k.version)}</span>` : ""}</div><div class="muted small ell">${esc(k.description || "")}</div>${skPerm(k)}</div>
      <button class="ib" data-skver="${esc(k.dir)}" title="Версии">${icon("history")}</button><a class="ib" href="/api/skills/export?dirs=${encodeURIComponent(k.dir)}" download title="Экспорт ZIP">${icon("download")}</a>
      <label class="row small"><input type="checkbox" data-sken="${esc(k.dir)}" ${k.enabled ? "checked" : ""}>Вкл</label><button class="ib" data-skdel="${esc(k.dir)}" title="Удалить">${icon("delete")}</button></div>`).join("") || '<div class="dim small">Нет навыков</div>';
      $$("[data-sken]").forEach(c => c.onchange = () => api(`/api/skills/${encodeURIComponent(c.dataset.sken)}/enabled`, {method: "PUT", body: {enabled: c.checked}}).then(() => toast(c.checked ? "Включён" : "Выключен")));
      $$("[data-skver]").forEach(b => b.onclick = () => skillVersions(b.dataset.skver));
      $$("[data-skdel]").forEach(b => b.onclick = async () => { if (confirm("Удалить навык?")) { await api(`/api/skills/${encodeURIComponent(b.dataset.skdel)}`, {method: "DELETE"}); skillsPage(); } }); };
    draw(""); $("#skQ").oninput = e => draw(e.target.value.trim().toLowerCase()); bindTabs(); return;
  }
  page("Навыки", "Магазин Claude: официальные anthropics/skills и anthropics/claude-plugins-official, плюс свои репозитории (любой Claude-маркетплейс или репозиторий с SKILL.md).",
    tabs + `<div class="row" style="gap:8px;margin-bottom:10px"><select id="mkS"><option value="">Все источники</option></select><div class="search grow" style="margin:0">${icon("search", "dim")}<input id="mkQ" placeholder="Поиск: pdf, excel, frontend…"></div><button class="btn ghost sm" id="mkSrc">${icon("tune")}Источники</button></div><div id="mkL"><div class="dim small">Загружаю…</div></div>`);
  bindTabs();
  const load = async () => {
    const r = await api(`/api/market/plugins?q=${encodeURIComponent($("#mkQ").value.trim())}&source=${encodeURIComponent($("#mkS").value)}`).catch(e => ({error: e.message}));
    if (r.error) { $("#mkL").innerHTML = `<div class="card note block">${esc(r.error)}</div>`; return; }
    const sel = $("#mkS"); if (sel.options.length === 1) r.sources.forEach(s => sel.add(new Option(s, s)));
    $("#mkL").innerHTML = r.plugins.slice(0, 120).map((p, i) => `<div class="card"><div class="row" style="cursor:pointer" data-mkp="${i}">${icon("extension")}<div class="grow" style="min-width:0"><div style="font-weight:600">${esc(p.name)} <span class="dim small">${esc(p.marketplace)}${p.category ? " · " + esc(p.category) : ""}</span></div><div class="muted small">${esc((p.description || "").slice(0, 240))}</div></div>
      ${p.repo ? `<button class="btn sm" data-mkall="${i}">${icon("download")}Все</button>` : '<span class="dim small">не на GitHub</span>'}</div><div class="mksk" id="mk${i}"></div></div>`).join("") || '<div class="dim small">Ничего не найдено</div>';
    const install = async (p, skill, btn) => { btn.disabled = true; btn.textContent = "Ставлю…";
      try { const x = await api("/api/market/install", {method: "POST", body: {plugin: p.name, source: p.marketplace, skill}}); toast("Установлено: " + x.installed.join(", ")); btn.textContent = "Установлен"; }
      catch (e) { toast(e.message); btn.disabled = false; btn.textContent = "Установить"; } };
    $$("[data-mkall]").forEach(b => b.onclick = e => { e.stopPropagation(); install(r.plugins[+b.dataset.mkall], "", b); });
    $$("[data-mkp]").forEach(row => row.onclick = async () => {
      const i = +row.dataset.mkp, p = r.plugins[i], box = $("#mk" + i);
      if (box.innerHTML) { box.innerHTML = ""; return; }
      if (!p.repo) return;
      box.innerHTML = '<div class="dim small" style="padding:8px 0 0 30px">Загружаю навыки…</div>';
      const s = await api(`/api/market/skills?plugin=${encodeURIComponent(p.name)}&source=${encodeURIComponent(p.marketplace)}`).catch(e => ({error: e.message}));
      box.innerHTML = s.error ? `<div class="dim small" style="padding:8px 0 0 30px">${esc(s.error)}</div>` : (s.skills.map((k, j) => `<div class="row small" style="padding:8px 0 0 30px"><div class="grow" style="min-width:0"><b>${esc(k.name)}</b> <span class="muted">${esc((k.description || "").slice(0, 200))}</span></div><button class="btn sm ghost" data-mks="${j}">Установить</button></div>`).join("") || '<div class="dim small" style="padding:8px 0 0 30px">Навыков нет: только команды, агенты или MCP</div>');
      box.querySelectorAll("[data-mks]").forEach(b => b.onclick = () => install(p, s.skills[+b.dataset.mks].dir, b));
    });
  };
  let tm; $("#mkQ").oninput = () => { clearTimeout(tm); tm = setTimeout(load, 400); }; $("#mkS").onchange = load;
  $("#mkSrc").onclick = async () => {
    const st = await api("/api/settings");
    dialog(`<h3>Источники навыков</h3><div class="muted small">GitHub-репозитории (owner/repo или ссылка), по одному в строке.</div><label class="field"><textarea id="srcT" style="min-height:140px">${esc((st.skillSources || []).join("\n"))}</textarea></label>
      <div class="row" style="justify-content:flex-end"><button class="btn ghost" onclick="closeDialog()">Отмена</button><button class="btn primary" id="srcOk">Сохранить</button></div>`);
    $("#srcOk").onclick = async () => { await api("/api/settings", {method: "PUT", body: {...st, skillSources: $("#srcT").value.split("\n").map(x => x.trim()).filter(Boolean)}}); closeDialog(); skillsPage("market"); };
  };
  load();
}
async function vaultPage() {
  let vs;
  try { vs = await api("/api/vault"); }
  catch (e) { return page("Сейф", "", `<div class="card note block row">${icon("error")}<div class="grow">Сейф не открылся: ${esc(e.message)}</div><button class="btn sm" onclick="vaultPage()">Повторить</button></div>`); }
  const gh = vs.some(v => (v.name || "").toLowerCase().includes("github"));
  page("Сейф", "Секреты агента хранятся зашифрованными и вычищаются из вывода. Для git и PR нужна запись с именем github (тип token).",
    (gh ? "" : `<div class="card note block row">${icon("info")}<div class="grow">GitHub-токен не задан — git push и PR работать не будут.</div><button class="btn sm" id="addGh">Добавить</button></div>`) +
    vs.map(v => `<div class="card row">${icon(v.kind === "ssh" ? "dns" : v.kind === "token" ? "key" : "password")}<div class="grow"><div style="font-weight:600">${esc(v.name)}</div><div class="muted small">${esc(v.kind)}${v.host ? " · " + esc(v.host) : ""}${v.domains ? " · сайты: " + esc(v.domains) : ""}${v.description ? " · " + esc(v.description) : ""}</div></div><button class="ib" data-vdel="${esc(v.id)}">${icon("delete")}</button></div>`).join(""),
    `<button class="btn sm ghost" id="vLog">${icon("history")}Журнал</button><button class="btn sm primary" id="vAdd">${icon("add")}Добавить</button>`);
  $("#vLog").onclick = async () => { const l = await api("/api/vault/audit").catch(e => (toast(e.message), [])); dialog(`<h3>Использование секретов</h3><div class="small" style="max-height:60vh;overflow:auto">${l.map(x => `<div class="row" style="gap:8px"><span class="dim">${new Date(x.t).toLocaleString("ru-RU")}</span><b>${esc(x.entry)}</b><span class="grow">${esc(x.use)}</span><span class="dim">${esc(x.who)}</span></div>`).join("") || "Пока пусто"}</div><div class="row" style="justify-content:flex-end"><button class="btn" onclick="closeDialog()">Закрыть</button></div>`); };
  const add = (name = "", kind = "token") => {
    dialog(`<h3>Новый секрет</h3><div class="grid2"><label class="field"><span>Имя</span><input id="vN" value="${esc(name)}"></label><label class="field"><span>Тип</span><select id="vK">${["token", "password", "ssh", "note"].map(k => `<option ${k === kind ? "selected" : ""}>${k}</option>`).join("")}</select></label></div>
      <label class="field"><span>Хост (для ssh)</span><input id="vH" placeholder="host"></label><label class="field"><span>Пользователь / логин</span><input id="vU"></label>
      <label class="field"><span>Сайты, где можно вводить (для password): через запятую</span><input id="vD" placeholder="mail.company.ru, sso.company.ru"></label><label class="field"><span>Секрет</span><input id="vS" type="password"></label>
      <div class="row" style="justify-content:flex-end"><button class="btn ghost" onclick="closeDialog()">Отмена</button><button class="btn primary" id="vOk">Сохранить</button></div>`);
    $("#vOk").onclick = async () => { await api(`/api/vault/v${Date.now().toString(36)}`, {method: "PUT", body: {name: $("#vN").value, kind: $("#vK").value, host: $("#vH").value, user: $("#vU").value, domains: $("#vD").value, secret: $("#vS").value}}).catch(e => toast(e.message)); closeDialog(); vaultPage(); };
  };
  $("#vAdd").onclick = () => add(); $("#addGh") && ($("#addGh").onclick = () => add("github", "token"));
  $$("[data-vdel]").forEach(b => b.onclick = async () => { if (confirm("Удалить секрет?")) { await api(`/api/vault/${b.dataset.vdel}`, {method: "DELETE"}); vaultPage(); } });
}
// ---------- bots & inbox ----------
const KIND = {decision: ["Решение", "alt_route"], review_pr: ["Ревью PR", "rate_review"], merge_pr: ["Мёрж PR", "merge"], permission: ["Доступ", "verified_user"], report: ["Отчёт", "summarize"], fyi: ["К сведению", "info"]};
async function inboxPage() {
  const [items, {bots}] = await Promise.all([api("/api/inbox"), api("/api/bots")]);
  const bn = id => bots.find(b => b.id === id)?.name || "Mevin";
  page("Нужно вам", "Решения, ревью, запросы доступа и отчёты ботов. Ответ уходит боту сообщением в его чат.",
    items.map(i => `<div class="card"><div class="row"><span class="badge">${icon(KIND[i.kind]?.[1] || "info")}${KIND[i.kind]?.[0] || i.kind}</span><div class="grow" style="font-weight:600">${esc(i.title)}</div><span class="dim small">${esc(bn(i.bot))} · ${ago(i.created_at)}</span></div>
      ${i.text ? `<div class="md small">${md(i.text)}</div>` : ""}${i.url ? `<div class="small"><a href="${esc(i.url)}" target="_blank">${esc(i.url)}</a></div>` : ""}
      <div class="row" style="flex-wrap:wrap;margin-top:8px">${(i.options || []).map(o => `<button class="btn sm ${o === i.recommended ? "primary" : ""}" data-ans="${esc(i.id)}" data-v="${esc(o)}">${esc(o)}${o === i.recommended ? " · рекомендую" : ""}</button>`).join("")}
        <input class="grow" data-txt="${esc(i.id)}" placeholder="Ответить текстом…" style="min-width:160px"><button class="ib" data-send="${esc(i.id)}" title="Отправить">${icon("send")}</button>
        ${i.chat_id ? `<button class="ib" data-go="s/${esc(i.chat_id)}" title="Открыть чат">${icon("forum")}</button>` : ""}<button class="ib" data-snz="${esc(i.id)}" title="Отложить на 4 ч">${icon("snooze")}</button><button class="ib" data-dis="${esc(i.id)}" title="Скрыть">${icon("close")}</button></div></div>`).join("")
    || '<div class="empty">Ничего не ждёт вашего решения</div>');
  const answer = async (id, v) => { if (!v.trim()) return; await api(`/api/inbox/${id}/answer`, {method: "POST", body: {answer: v}}).catch(e => toast(e.message)); toast("Отправлено"); await refreshChats(); inboxPage(); renderSide(true); };
  $$("[data-ans]").forEach(b => b.onclick = () => answer(b.dataset.ans, b.dataset.v));
  $$("[data-send]").forEach(b => b.onclick = () => answer(b.dataset.send, $(`[data-txt="${b.dataset.send}"]`).value));
  $$("[data-txt]").forEach(i => i.onkeydown = e => { if (e.key === "Enter") answer(i.dataset.txt, i.value); });
  $$("[data-snz]").forEach(b => b.onclick = async () => { await api(`/api/inbox/${b.dataset.snz}/snooze`, {method: "POST", body: {hours: 4}}); inboxPage(); });
  $$("[data-dis]").forEach(b => b.onclick = async () => { await api(`/api/inbox/${b.dataset.dis}/dismiss`, {method: "POST"}); inboxPage(); });
}
async function botsPage() {
  const {bots, templates} = await api("/api/bots");
  page("Боты", "Постоянные агенты, которые владеют своим участком работы: свой чат, инструкции, память, секреты и MCP. Задачи ведут в дочерних сессиях, работают по расписанию.",
    bots.map(b => `<div class="card row">${icon(b.avatar || "smart_toy")}<div class="grow"><div style="font-weight:600">${esc(b.name)}${b.inbox ? ` <span class="badge waiting">${b.inbox} ждут вас</span>` : ""}</div><div class="muted small ell">${esc(b.description || (b.role || "").split("\n")[0])}</div>
      <div class="dim small">${b.model ? esc(b.model.split("|").pop()) : "модель по умолчанию"} · автоматизаций: ${b.tasks.filter(t => t.enabled).length}/${b.tasks.length}</div></div>
      <button class="btn sm" data-go="s/${esc(b.chatId)}">${icon("forum")}Чат</button><button class="ib" data-go="bot/${esc(b.id)}">${icon("tune")}</button></div>`).join("") || '<div class="empty">Ботов пока нет. Создайте из шаблона или с нуля.</div>',
    `<button class="btn sm primary" id="bNew">${icon("add")}Новый бот</button>`);
  $("#bNew").onclick = () => {
    dialog(`<h3>Новый бот</h3><div class="muted small">Шаблон даёт только инструкции. Память, секреты и подключения у каждого бота свои.</div>
      ${[{id: "", name: "С нуля", icon: "add", description: "Пустые инструкции"}, ...templates].map(t => `<div class="card row" data-tpl="${esc(t.id)}" style="cursor:pointer">${icon(t.icon)}<div class="grow"><div style="font-weight:600">${esc(t.name)}</div><div class="muted small">${esc(t.description)}</div></div></div>`).join("")}
      <label class="field"><span>Имя (необязательно)</span><input id="bN"></label><div class="row" style="justify-content:flex-end"><button class="btn ghost" onclick="closeDialog()">Отмена</button></div>`);
    $$("[data-tpl]").forEach(e => e.onclick = async () => {
      const name = $("#bN").value.trim() || (e.dataset.tpl ? "" : prompt("Имя бота") || "");
      try { const b = await api("/api/bots", {method: "POST", body: {template: e.dataset.tpl, name}}); closeDialog(); await refreshChats(); go("bot/" + b.id); } catch (x) { toast(x.message); }
    });
  };
}
async function botEdit(id) {
  const [{bots}, vs, mcp, mem, groups] = await Promise.all([api("/api/bots"), api("/api/vault"), api("/api/mcp").catch(() => []), api(`/api/bots/${id}/memory`).catch(() => ({content: ""})), loadModels()]);
  const b = bots.find(x => x.id === id); if (!b) return go("bots");
  const chk = (cls, list, on) => list.map(n => `<label class="row small" style="gap:6px"><input type="checkbox" class="${cls}" value="${esc(n)}" ${on.includes(n) ? "checked" : ""}>${esc(n)}</label>`).join("") || '<span class="dim small">нет</span>';
  const models = groups.flatMap(g => g.models);
  page(b.name, "", `<div class="grid2"><label class="field"><span>Имя</span><input id="bN" value="${esc(b.name)}"></label>
      <label class="field"><span>Модель</span><select id="bM"><option value="">по умолчанию</option>${models.map(m => `<option value="${esc(m)}" ${m === b.model ? "selected" : ""}>${esc(m.split("|").pop())}</option>`).join("")}</select></label></div>
    <label class="field"><span>Описание</span><input id="bD" value="${esc(b.description || "")}"></label>
    <label class="field"><span>Инструкции (бот читает их в начале каждой сессии)</span><textarea id="bI" style="min-height:220px">${esc(b.role || "")}</textarea></label>
    <div class="grid2"><div class="field"><span>Секреты из сейфа, доступные боту</span>${chk("bS", vs.map(v => v.name), b.secrets || [])}</div>
      <div class="field"><span>MCP-серверы бота</span>${chk("bC", (mcp || []).map(m => m.name), b.mcp || [])}</div></div>
    <label class="field"><span>Память бота (пишет сам бот, общая для всех его сессий)</span><textarea id="bMem" style="min-height:140px">${esc(mem.content || "")}</textarea></label>
    <div class="field"><span>Автоматизации</span>${b.tasks.map(t => `<div class="row small"><span class="dot ${t.enabled ? "done" : ""}"></span><span class="grow">${esc(t.title)} <span class="mono dim">${esc(t.schedule)}</span></span><button class="btn sm" data-tog="${esc(t.id)}" data-on="${t.enabled ? 1 : 0}">${t.enabled ? "Выключить" : "Включить"}</button><button class="ib" data-go="s/${esc(t.chat_id)}">${icon("forum")}</button></div>`).join("") || '<span class="dim small">Нет. Попросите бота в его чате: «каждый день в 9 проверяй…» — он создаст автоматизацию и попросит подтверждение.</span>'}</div>
    <div class="row"><button class="btn primary" id="bSave">Сохранить</button><button class="btn" data-go="s/${esc(b.chatId)}">${icon("forum")}Чат бота</button><button class="btn" id="bShare">${icon("share")}Шаблон</button><span class="grow"></span><button class="btn danger" id="bDel">Удалить</button></div>`);
  $("#bSave").onclick = async () => {
    try {
      await api(`/api/bots/${id}`, {method: "PUT", body: {name: $("#bN").value, model: $("#bM").value, description: $("#bD").value, role: $("#bI").value,
        secrets: $$(".bS:checked").map(e => e.value), mcp: $$(".bC:checked").map(e => e.value)}});
      if ($("#bMem").value !== (mem.content || "")) await api(`/api/bots/${id}/memory`, {method: "PUT", body: {content: $("#bMem").value}});
      toast("Сохранено"); botEdit(id);
    } catch (e) { toast(e.message); }
  };
  $$("[data-tog]").forEach(x => x.onclick = async () => { await api(`/api/tasks/${x.dataset.tog}`, {method: "PUT", body: {enabled: x.dataset.on !== "1"}}); botEdit(id); });
  $("#bShare").onclick = async () => { const t = await api(`/api/bots/${id}/template`); await navigator.clipboard?.writeText(JSON.stringify(t, null, 2)).catch(() => {}); toast("Шаблон (только инструкции) скопирован"); };
  $("#bDel").onclick = async () => { if (confirm("Удалить бота? Его чаты останутся, автоматизации выключатся.")) { await api(`/api/bots/${id}`, {method: "DELETE"}); go("bots"); } };
}
async function settingsPage() {
  const s = await api("/api/settings"), models = await api("/api/llm/models").catch(() => ({})), usage = await api("/api/usage").catch(() => ({}));
  const ml = (models.groups ? models.groups.flatMap(g => g.models || []) : (models.models || models.data || [])).map(m => m.id || m.name || m).filter(x => typeof x === "string");
  page("Настройки", `Основные параметры.${S.me?.classic ? ` Остальное (MCP, агенты) — в <a href="${esc(S.me.classic)}" target="_blank">классическом интерфейсе</a>; данные общие.` : ""} <a href="#welcome">Мастер первой настройки</a>`,
    `${usageCard(usage)}<div class="card"><div class="grid2"><label class="field"><span>Модель</span><input id="sM" list="mlist" value="${esc(s.model)}"><datalist id="mlist">${ml.map(m => `<option value="${esc(m)}">`).join("")}</datalist></label>
      <label class="field"><span>Бюджет истории (символов)</span><input id="sC" type="number" value="${s.contextChars}"></label>
      <label class="field"><span>Максимум шагов за ход</span><input id="sSt" type="number" value="${s.maxSteps}"></label><label class="field"><span>Имя агента</span><input id="sN" value="${esc(s.agentName)}"></label>
      <label class="field"><span>Машина: память на команду, МБ</span><input id="vM" type="number" value="${(s.vmLimits || {}).memMb || 3072}"></label><label class="field"><span>Машина: диск, ГБ</span><input id="vD" type="number" value="${(s.vmLimits || {}).diskGb || 6}"></label>
      <label class="field"><span>Машина: процессов</span><input id="vP" type="number" value="${(s.vmLimits || {}).procs || 1024}"></label></div>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sT" ${s.sessionTools !== false ? "checked" : ""}> Инструменты v2: ожидание, wait, план, терминалы, git, плейбуки</label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sA" ${s.autoCompress ? "checked" : ""}> Авто-сжатие контекста</label>
      <h3 style="margin:18px 0 4px;font-size:14px">Помощь слабой модели</h3>
      <label class="field"><span>Модель-планировщик и критик (пусто — основная модель; например qwen3-coder:30b)</span><input id="sPl" list="mlist" value="${esc(s.plannerModel || "")}"></label>
      <label class="field"><span>Запасная модель, если основная недоступна (любой провайдер; пусто — без запасной)</span><input id="sFb" list="mlist" value="${esc(s.fallbackModel || "")}"></label>
      <label class="field"><span>Режим по умолчанию для новых чатов</span><select id="sDm">${Object.entries(MODES).map(([k, m]) => `<option value="${k}" ${(s.defaultMode || "normal") === k ? "selected" : ""}>${m[0]}</option>`).join("")}</select></label>
      <label class="field"><span>Модель для режима «Максимум» (пусто — текущая модель чата)</span><input id="sUl" list="mlist" value="${esc(s.ultraModel || "")}"></label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sDr" ${s.diffReview !== false ? "checked" : ""}> Ревью диффа планировщиком перед git commit</label>
      <h3 style="margin:18px 0 4px;font-size:14px">Inference Controller (бета)</h3>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sIc" ${s.inferenceController ? "checked" : ""}> Включить: размышления по сложности шага, быстрая модель для служебных задач, история по скорости модели</label>
      <label class="field"><span>Быстрая модель для сжатия истории, памяти и маршрутизации (пусто — основная)</span><input id="sFm" list="mlist" value="${esc(s.fastModel || "")}"></label>
      <div class="dim small">Progressive Adaptive Reasoning: новый запрос — стартовый бюджет; успешный рабочий шаг — уровнем ниже; повторная ошибка или шаги без прогресса — уровнем выше (архитектурная — на два); на потолке с повторными ошибками — более сильная модель.</div>
      <label class="field"><span>Уровни бюджета размышлений, токены</span><input id="sTl" value="${esc((s.thinkLevels || [256, 512, 1024, 2048, 4096]).join(", "))}"></label>
      <div class="row" style="flex-wrap:wrap">
        <label class="field"><span>Старт для нового запроса</span><input id="sTst" type="number" value="${s.thinkStart || 1024}"></label>
        <label class="field"><span>Минимум</span><input id="sTmn" type="number" value="${s.thinkMin || 256}"></label>
        <label class="field"><span>Потолок (и для high)</span><input id="sTm" type="number" value="${s.thinkMax || 4096}"></label>
        <label class="field"><span>Целевое время, с (по скорости decode)</span><input id="sTsec" type="number" value="${s.thinkMaxSec ?? 60}"></label>
        <label class="field"><span>Жёсткий предел, с (0 — нет)</span><input id="sThs" type="number" value="${s.thinkHardSec ?? 90}"></label>
        <label class="field"><span>Шагов без прогресса до повышения</span><input id="sTnp" type="number" value="${s.thinkNoProgressSteps || 5}"></label>
        <label class="field"><span>Ошибок на потолке до эскалации</span><input id="sTea" type="number" value="${s.thinkEscalateAfter || 2}"></label>
        <label class="field"><span>Файлов с ошибками — архитектурная</span><input id="sTaf" type="number" value="${s.thinkArchFiles || 4}"></label>
      </div>
      <label class="field"><span>Модель для эскалации (пусто — модель планировщика)</span><input id="sTem" list="mlist" value="${esc(s.escalateModel || "")}"></label>
      <label class="field"><span>Параметр бюджета в API модели (пусто — reasoning_budget_tokens, как у Strata; none — только reasoning_effort)</span><input id="sTbp" value="${esc(s.thinkBudgetParam || "")}"></label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sSh" ${s.skillHints !== false ? "checked" : ""}> Подсказывать агенту подходящие навыки (только названия, загрузка через skill_load)</label>
      <div class="field"><span>Компьютеры: агент выполняет команды на ваших ПК и серверах (mevin_pc.py, нужен Python 3), а их папка workspace синхронизируется с /workspace в машине Mevin в обе стороны</span><div id="pcList" class="dim small">Загружаю…</div>
        <div class="row" style="flex-wrap:wrap"><input id="pcN" placeholder="Имя компьютера" style="max-width:180px"><input id="pcF" placeholder="Папка в /workspace (пусто — вся)" style="max-width:240px"><label class="row small" style="gap:6px"><input type="checkbox" id="pcS" checked>синхронизировать</label><button class="btn" id="sPc" type="button">Подключить компьютер</button></div><pre id="sPcCmd" style="white-space:pre-wrap;font-size:12px"></pre></div>
      <div class="field"><span>Телефоны: приложение Mevin подключается по QR-коду, чаты, задачи и папки синхронизируются с панелью</span><div id="devList" class="dim small">Загружаю…</div>
        <div class="row"><button class="btn" id="sPair" type="button">${icon("qr_code_2")}Подключить телефон</button></div></div>
      <label class="field"><span>Telegram: id пользователей, которым можно писать боту (через пробел). Токен бота — запись «telegram» в сейфе</span><input id="sTg" value="${esc(s.telegramAllowed || "")}"></label>
      <label class="field"><span>Команды «/» — по одной в строке: /имя = текст ({args} — что написано после команды)</span><textarea id="sMac" style="min-height:90px;font-family:var(--mono);font-size:12.5px">${esc((s.macros || []).map(m => `/${m.name.replace(/^\//, "")} = ${m.text.replace(/\n/g, "\\n")}`).join("\n"))}</textarea></label>
      <label class="field"><span>Возможности моделей вручную — по одной в строке: модель = thinking, tools, vision, search, audio</span><textarea id="sCaps" style="min-height:60px;font-family:var(--mono);font-size:12.5px">${esc(Object.entries(s.modelCaps || {}).map(([k, v]) => `${k} = ${v.join(", ")}`).join("\n"))}</textarea></label>
      <label class="field"><span>Публичный адрес для сайтов агента (site_publish)</span><input id="sPu" value="${esc(s.publicUrl || "")}" placeholder="https://devin.sf-family.ru"></label>
      <label class="field"><span>Бюджет памяти и знаний в промпте (символов на файл)</span><input id="sMem" type="number" value="${s.memoryChars || 6000}"></label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sTs" ${s.toolSelect !== false ? "checked" : ""}> Отбирать инструменты под шаг (меньше путаницы)</label>
      <label class="field"><span>Уровень безопасности</span><select id="sSec"><option value="standard">Обычный</option><option value="strict" ${s.securityLevel === "strict" ? "selected" : ""}>Усиленный: без команд вне VM, любая SSH-команда и чужие секреты только с подтверждением/по назначению, список сейфа только в панели</option><option value="maximum" ${s.securityLevel === "maximum" ? "selected" : ""}>Максимальный: как усиленный, плюс каждый вызов инструмента проверяет Policy Engine — установка навыков, запись по SSH и секреты в командах только с подтверждением, пароли только по HTTPS, модели, MCP и подтверждения только из панели, журнал решений</option></select></label>
      ${s.securityLevel === "maximum" ? `<button class="btn sm" id="sPol" style="margin:4px 0 8px">${icon("policy")}Журнал политики</button>` : ""}
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sHs" ${s.hostShell ? "checked" : ""} ${(s.securityLevel || "standard") !== "standard" ? "disabled" : ""}> Команды на сервере вне VM без подтверждения (агент получит доступ к данным Mevin; без этого каждая такая команда ждёт вашего «Выполнить»)</label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sCr" ${s.critic !== false ? "checked" : ""}> Критик перед «готово»: сверка с требованиями задачи</label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sAt" ${s.autoTest !== false ? "checked" : ""}> Автопроверка после правок: синтаксис и тесты проекта</label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sLe" ${s.lessons !== false ? "checked" : ""}> Уроки после задач (lessons.md) и подсказки из них в похожих задачах</label>
      <label class="field"><span>Максимум символов результата инструмента</span><input id="sTo" type="number" value="${s.toolOutputChars || 12000}"></label>
      <h3 style="margin:18px 0 4px;font-size:14px">Провайдеры моделей</h3>
      <div class="muted small">Основной сервер — поле «Модель» выше. Здесь можно добавить OpenAI, Gemini, Anthropic или любой OpenAI-совместимый сервер; их модели появятся в выборе модели в чате.</div>
      <label class="field"><span>Прокси для основного сервера (http://… или socks5://user:pass@host:port, пусто — напрямую)</span><input id="sPx" value="${esc(s.proxy || "")}"></label>
      <div id="provList"></div><button class="btn ghost" id="pAdd">${icon("add")}Добавить провайдера</button>
      <div style="margin-top:14px"><button class="btn primary" id="sS">Сохранить</button></div></div>`);
  const provs = (s.providers || []).map(p => ({...p})), TYPES = {openai: "OpenAI", gemini: "Google Gemini", anthropic: "Anthropic", compat: "OpenAI-совместимый", gigacode: "GigaCode CLI"};
  const URLS = {openai: "https://api.openai.com/v1", gemini: "https://generativelanguage.googleapis.com/v1beta/openai", anthropic: "https://api.anthropic.com/v1", compat: "https://…/v1", gigacode: "не нужен"};
  const pull = () => $$("#provList [data-pi]").forEach(r => { const p = provs[+r.dataset.pi], v = k => r.querySelector(`[data-k=${k}]`);
    Object.assign(p, {name: v("name").value.trim(), type: v("type").value, baseUrl: v("baseUrl").value.trim(), apiKey: v("apiKey").value.trim(), proxy: v("proxy").value.trim(), command: v("command").value.trim(), models: v("models").value.split(",").map(x => x.trim()).filter(Boolean), enabled: v("enabled").checked}); });
  const drawP = () => { $("#provList").innerHTML = provs.map((p, i) => `<div class="card prov" data-pi="${i}"><div class="grid2">
      <label class="field"><span>Название</span><input data-k="name" value="${esc(p.name || "")}"></label>
      <label class="field"><span>Тип</span><select data-k="type">${Object.entries(TYPES).map(([k, n]) => `<option value="${k}" ${k === (p.type || "compat") ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      <label class="field"><span>Адрес API (пусто — стандартный)</span><input data-k="baseUrl" value="${esc(p.baseUrl || "")}" placeholder="${esc(URLS[p.type || "compat"])}"></label>
      <label class="field"><span>API-ключ</span><input data-k="apiKey" type="password" value="${esc(p.apiKey || "")}"></label>
      <label class="field"><span>Прокси (http:// или socks5://)</span><input data-k="proxy" value="${esc(p.proxy || "")}"></label>
      <label class="field"${p.type === "gigacode" ? "" : ' style="display:none"'}><span>Команда gigacode (пусто — найти в PATH)</span><input data-k="command" value="${esc(p.command || "")}" placeholder="gigacode"></label>
      <label class="field"><span>Модели вручную через запятую (дополнительно к списку провайдера)</span><input data-k="models" value="${esc((p.models || []).join(", "))}"></label></div>
      <div class="row small"><label class="row"><input type="checkbox" data-k="enabled" ${p.enabled !== false ? "checked" : ""}> Включён</label><span class="grow"></span><span class="dim mono">${esc(p.id)}</span><button class="btn ghost" data-pdel="${i}">${icon("delete")}Удалить</button></div></div>`).join("");
    $$("[data-pdel]").forEach(b => b.onclick = () => {
      if (!b.dataset.sure) { b.dataset.sure = "1"; b.classList.add("danger"); b.innerHTML = `${icon("delete")}Точно удалить?`; setTimeout(() => { if (b.isConnected) { delete b.dataset.sure; b.classList.remove("danger"); b.innerHTML = `${icon("delete")}Удалить`; } }, 4000); return; }
      pull(); provs.splice(+b.dataset.pdel, 1); drawP(); toast("Провайдер удалён. Нажмите «Сохранить»"); });
    $$("#provList [data-k=type]").forEach(sel => sel.onchange = () => { pull(); drawP(); }); };
  drawP();
  const drawPc = async () => {
    const {machines = []} = await api("/api/pc").catch(() => ({}));
    $("#pcList").innerHTML = machines.map(m => `<div class="row small"><span class="dot ${m.online ? "done" : ""}"></span><span class="grow"><b>${esc(m.name)}</b> · ${m.online ? "на связи" : m.last_seen ? "был " + ago(m.last_seen) : "ещё не подключался"} · ${m.folder === null ? "без синхронизации" : "↔ /workspace/" + esc(m.folder)}${m.last_sync ? " · синхр. " + ago(m.last_sync) : ""}</span><button class="btn sm danger" type="button" data-pcdel="${esc(m.id)}">Отозвать</button></div>`).join("") || "Компьютеров пока нет";
    $$("[data-pcdel]").forEach(b => b.onclick = async () => { if (confirm("Отозвать токен? Компьютер отключится.")) { await api(`/api/pc/${b.dataset.pcdel}`, {method: "DELETE"}); drawPc(); } });
  };
  drawPc();
  const drawDev = async () => {
    const list = await api("/api/devices").catch(() => []);
    $("#devList").innerHTML = list.map(d => `<div class="row small"><span class="dot ${Date.now() - d.lastSeen < 600000 ? "done" : ""}"></span><span class="grow"><b>${esc(d.name)}</b> · подключён ${ago(d.createdAt)} · в сети ${ago(d.lastSeen)}</span><button class="btn sm danger" type="button" data-devdel="${esc(d.id)}">Отключить</button></div>`).join("") || "Телефонов пока нет";
    $$("[data-devdel]").forEach(b => b.onclick = async () => { if (confirm("Отключить телефон? Он перестанет синхронизироваться.")) { await api(`/api/devices/${b.dataset.devdel}`, {method: "DELETE"}); drawDev(); } });
  };
  drawDev();
  $("#sPair").onclick = () => pairDialog(drawDev);
  $("#sPc").onclick = async () => {
    const t = await pcCommand($("#pcN").value.trim(), $("#pcS").checked ? $("#pcF").value.trim() : null); if (!t) return;
    $("#sPcCmd").textContent = t;
    drawPc();
  };
  $("#pAdd").onclick = () => { pull(); provs.push({id: "p" + Date.now().toString(36).slice(-5), name: "", type: "openai", enabled: true, models: []}); drawP(); };
  $("#sSec").onchange = () => { $("#sHs").disabled = $("#sSec").value !== "standard"; };
  if ($("#sPol")) $("#sPol").onclick = async () => {
    const log = await api("/api/policy/audit?n=300").catch(e => (toast(e.message), []));
    const EF = {allow: "разрешено", ask: "спросить", deny: "запрещено"}, ch = await api("/api/policy/audit/verify").catch(() => null);
    const chain = ch ? (ch.ok ? `<div class="small dim">Цепочка записей цела (${ch.records}), последний хеш ${esc((ch.head || "").slice(0, 16))}</div>` : `<div class="small" style="color:var(--red,#e55)">Цепочка нарушена на записи ${ch.broken + 1} из ${ch.records}: журнал изменяли</div>`) : "";
    dialog(`<h3>Журнал политики</h3>${chain}<div style="max-height:60vh;overflow:auto">${log.map(r => `<div class="small" style="padding:4px 0;border-bottom:1px solid var(--line)"><b>${esc(EF[r.effect] || r.effect)}</b> · ${esc(r.tool)} · ${new Date(r.t).toLocaleString("ru-RU")}${r.rule ? ` · ${esc(r.rule)}` : ""}<div class="dim ell">${esc(JSON.stringify(r.args))}</div></div>`).join("") || '<div class="dim">Пока пусто</div>'}</div><div class="row" style="justify-content:flex-end;margin-top:10px"><button class="btn" onclick="closeDialog()">Закрыть</button></div>`);
  };
  $("#sS").onclick = async () => { await api("/api/settings/security", {method: "PUT", body: {level: $("#sSec").value, hostShell: $("#sHs").checked}}).catch(e => toast(e.message)); S.settings = await api("/api/settings", {method: "PUT", body: {...s, model: $("#sM").value.trim(), contextChars: +$("#sC").value || 60000, vmLimits: {...(s.vmLimits || {}), memMb: +$("#vM").value || 3072, diskGb: +$("#vD").value || 6, procs: +$("#vP").value || 1024}, maxSteps: +$("#sSt").value || 30, agentName: $("#sN").value.trim() || s.agentName, sessionTools: $("#sT").checked, autoCompress: $("#sA").checked,
    plannerModel: $("#sPl").value.trim(), fallbackModel: $("#sFb").value.trim(), ultraModel: $("#sUl").value.trim(), defaultMode: $("#sDm").value, diffReview: $("#sDr").checked, skillHints: $("#sSh").checked, inferenceController: $("#sIc").checked, fastModel: $("#sFm").value.trim(),
    thinkLevels: $("#sTl").value.split(/[\s,;]+/).map(Number).filter(x => x > 0), thinkStart: +$("#sTst").value || 1024, thinkMin: +$("#sTmn").value || 256, thinkMax: +$("#sTm").value || 4096,
    thinkMaxSec: +$("#sTsec").value || 0, thinkHardSec: +$("#sThs").value || 0, thinkNoProgressSteps: +$("#sTnp").value || 5, thinkEscalateAfter: +$("#sTea").value || 2, thinkArchFiles: +$("#sTaf").value || 4,
    escalateModel: $("#sTem").value.trim(), thinkBudgetParam: $("#sTbp").value.trim(), publicUrl: $("#sPu").value.trim(),
    telegramAllowed: $("#sTg").value.trim(),
    macros: $("#sMac").value.split("\n").map(l => l.match(/^\s*\/?([\wа-яё-]+)\s*=\s*(.+)$/i)).filter(Boolean).map(m => ({name: m[1], text: m[2].replace(/\\n/g, "\n")})),
    modelCaps: Object.fromEntries($("#sCaps").value.split("\n").map(l => l.split("=")).filter(x => x.length === 2 && x[0].trim()).map(([k, v]) => [k.trim(), v.split(",").map(x => x.trim()).filter(Boolean)])), memoryChars: +$("#sMem").value || 6000, toolSelect: $("#sTs").checked, critic: $("#sCr").checked, autoTest: $("#sAt").checked, lessons: $("#sLe").checked, toolOutputChars: +$("#sTo").value || 12000, proxy: $("#sPx").value.trim(), providers: (pull(), provs.map(p => ({...p, name: p.name || TYPES[p.type]})))}}); S.models = null; toast("Сохранено"); renderSide(true); };
}

boot();
