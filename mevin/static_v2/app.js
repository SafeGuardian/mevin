"use strict";
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const icon = (n, cls = "") => `<span class="ms ${cls}">${n}</span>`;
const hm = ms => ms ? new Date(ms).toLocaleTimeString("ru-RU", {hour: "2-digit", minute: "2-digit"}) : "";
const S = {chats: [], chatId: null, chat: null, settings: {}, panel: innerWidth > 1100 && localStorage.panel !== "0", tab: localStorage.tab || "shell",
  open: new Set(), term: null, termSel: "agent", fileSel: null, filePath: "", lastFeed: "", lastSide: "", tick: 0, q: ""};
const STATUS = {working: "Работает", waiting: "Ждёт ответа", sleeping: "Спит", done: "Готово", error: "Ошибка"};

const loader = '<div class="loader"><span class="spin"></span>Загрузка…</div>';
const loadingView = () => `<div class="mhead"><button class="ib menuonly" id="menu" onclick="openSide()">${icon("menu")}</button></div>${loader}`;
function pageData(path) {
  const nav = S.nav, stale = () => new Promise(() => {});
  return api(path).then(r => nav === S.nav ? r : stale(), e => { if (nav === S.nav) throw e; return stale(); });
}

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
const plural = (n, one, few, many) => n % 10 === 1 && n % 100 !== 11 ? one : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 10 || n % 100 >= 20) ? few : many;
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
  $("#main").innerHTML = loadingView();
  [S.settings] = await Promise.all([api("/api/settings").catch(() => ({})), refreshChats()]);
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
  S.term = null; S.lastFeed = ""; S.nav = (S.nav || 0) + 1;
  const cid = h.startsWith("s/") ? h.slice(2) : null;
  S.botMode = botsOn() && (h === "bots" || h.startsWith("bot/") || (!!cid && inBots(cid)));
  $("#app").classList.toggle("botmode", S.botMode);
  if (h.startsWith("s/")) { S.chatId = h.slice(2); S.chat = null; sessionView(); }
  else { S.chatId = null; S.chat = null; $("#panel").classList.add("hidden");
    if (h && h !== "welcome") $("#main").innerHTML = loadingView();
    if (h === "inbox") inboxPage(); else if (h === "infra") infraPage(); else if (h === "review" || h.startsWith("review/")) reviewPage(); else if (h === "bots") botsPage(); else if (h.startsWith("bot/")) botEdit(h.slice(4)); else if (h === "playbooks") playbooksPage(); else if (h.startsWith("pb/")) playbookEdit(h.slice(3)); else if (h === "schedule") schedulePage(); else if (h === "engines") enginesPage(); else if (h === "tasks") userTasksPage();
    else if (h === "welcome") onboarding();
    else if (h === "knowledge") kbPage(); else if (h === "skills") skillsPage(); else if (h === "vault") vaultPage(); else if (h === "settings") settingsPage(); else homeView(); }
  renderSide(true);
}

// ---------- sidebar ----------
const NAV = [["inbox", "Нужно вам", "inbox"], ["bots", "Боты", "smart_toy"], ["review", "Review", "rate_review"], ["infra", "Инфраструктура", "dns"], ["playbooks", "Плейбуки", "menu_book"], ["schedule", "Расписание", "schedule"], ["tasks", "Мои задачи", "task_alt"], ["engines", "Движки", "manufacturing"], ["knowledge", "Знания", "psychology"], ["skills", "Навыки", "bolt"], ["vault", "Сейф", "key"], ["settings", "Настройки", "settings"]];
const botsOn = () => S.settings.botsSection !== false, infraOn = () => S.settings.infraSection !== false;
async function refreshChats() {
  await Promise.all([api("/api/chats").then(r => S.chats = r), api(S.botMode ? "/api/inbox?all=1" : "/api/inbox").then(r => { S.inbox = r; S.inboxN = r.filter(i => i.status === "open").length; }), botsOn() && api("/api/bots").then(r => S.bots = r.bots)]).catch(() => {});
}
function botOfChat(c) {
  const seen = new Set();
  for (; c && !seen.has(c.id); c = S.chats.find(x => x.id === c.parentId)) {
    seen.add(c.id);
    const b = (S.bots || []).find(b => b.id === c.agentId || b.chatId === c.id);
    if (b) return b;
  }
}
const inBots = id => { const c = S.chats.find(x => x.id === id); return c ? !!botOfChat(c) : S.botMode; };
function needsYou(bots) {
  const items = (S.inbox || []).filter(i => bots.some(b => b.id === i.bot)), day = new Date().toDateString();
  const open = items.filter(i => i.status === "open"), done = items.filter(i => i.status === "done" && new Date(i.updated_at).toDateString() === day);
  const row = (i, cls) => `<div class="sess ${cls}" data-go="${cls && i.chat_id ? "s/" + esc(i.chat_id) : "inbox"}"><span class="dot ${cls ? "" : "waiting"}"></span><div class="grow"><div class="t ell">${esc(i.title)}</div><div class="sub ell">${esc(bots.find(b => b.id === i.bot).name)}</div></div></div>`;
  return `<div class="sidehd sess-hd"><b class="grow">Нужно вам</b></div>${open.map(i => row(i, "")).join("") || '<div class="dim small" style="padding:4px 10px">Ничего не ждёт</div>'}
    ${done.length ? `<div class="sgroup">Решено сегодня ${done.length}</div>${done.map(i => row(i, "resolved")).join("")}` : ""}`;
}
function botCard(b, h) {
  const c = S.chats.find(x => x.id === b.chatId), on = S.chatId === b.chatId || h === "bot/" + b.id;
  const sub = b.inbox ? "Ждут вас: " + b.inbox : c?.status === "working" ? "Работает…" : (c?.last?.content || b.description || "Диалогов пока нет").split("\n")[0];
  return `<div class="botcard ${on ? "on" : ""}" data-go="s/${esc(b.chatId)}"><span class="bav">${icon(esc(b.avatar || "smart_toy"))}</span><div class="grow"><div class="t ell">${esc(b.name)}</div><div class="sub ell">${esc(sub)}</div></div><button class="ib" data-go="bot/${esc(b.id)}" title="Настройки бота">${icon("tune")}</button></div>`;
}
function railHtml(active) {
  const items = [["", "Сессии", "home"], ...NAV.filter(([k]) => !(!botsOn() && k === "bots") && !(!infraOn() && k === "infra"))];
  return `<nav class="rail"><span class="logo"></span>${items.map(([k, t, i]) => `<button class="ib ${active === k ? "on" : ""}" data-go="${k}" title="${t}">${icon(i)}${k === "inbox" && S.inboxN ? `<span class="cnt">${S.inboxN}</span>` : ""}</button>`).join("")}<span class="grow"></span>
    <button class="ib" id="theme" title="Тема">${icon(document.documentElement.dataset.theme === "dark" ? "light_mode" : "dark_mode")}</button>${S.me?.classic ? `<a class="ib" href="${esc(S.me.classic)}" target="_blank" title="Классический интерфейс">${icon("open_in_new")}</a>` : ""}<button class="ib" id="logout" title="Выйти (${esc(agentName())})">${icon("logout")}</button></nav>`;
}
function sessRow(c, child) {
  const st = c.status || "done";
  return `<div class="sess ${child ? "child" : ""} ${c.id === S.chatId ? "on" : ""}" data-go="s/${esc(c.id)}"><span class="dot ${st}" title="${STATUS[st] || ""}"></span>
    <div class="grow"><div class="t ell">${esc((c.title || "Сессия").replace(/^↳ /, ""))}</div><div class="sub ell ${st}">${st === "done" ? ago(c.updatedAt) : STATUS[st] + " · " + ago(c.updatedAt)}</div></div>
    <button class="ib x" data-del="${esc(c.id)}" title="Удалить">${icon("delete")}</button></div>`;
}
function renderSide(force) {
  const q = S.q.trim().toLowerCase();
  const bots = botsOn() ? S.bots || [] : [], main = new Set(bots.map(b => b.chatId));
  const found = c => !q || (c.title || "").toLowerCase().includes(q) || (c.last?.content || "").toLowerCase().includes(q);
  const all = S.chats.filter(c => !main.has(c.id) && (!botsOn() || !!botOfChat(c) === !!S.botMode) && found(c));
  const roots = all.filter(c => !c.parentId || !all.some(p => p.id === c.parentId));
  const tree = (c, child) => sessRow(c, child) + all.filter(k => k.parentId === c.id).map(k => tree(k, true)).join("");
  const list = roots.map(c => tree(c)).join("") || '<div class="dim small" style="padding:4px 10px">Сессий пока нет</div>';
  const h = location.hash.slice(1);
  const search = `<div class="search">${icon("search", "dim")}<input id="q" placeholder="Поиск сессий" value="${esc(S.q)}"></div>`;
  const column = S.botMode ? `<div class="sidehd"><b class="grow">Боты</b><button class="ib" id="botAdd" title="Новый бот">${icon("add")}</button><button class="ib" data-go="bots" title="Все боты">${icon("tune")}</button></div>${search}
      <div class="slist">${bots.filter(b => !q || b.name.toLowerCase().includes(q) || S.chats.some(c => c.id === b.chatId && found(c))).map(b => botCard(b, h)).join("") || '<div class="dim small" style="padding:4px 10px">Ботов пока нет</div>'}
      ${needsYou(bots)}<div class="sidehd sess-hd"><b class="grow">Сессии</b></div>${list}</div>`
    : `<div class="sidehd"><b class="grow">Сессии</b></div>
      <button class="newbtn" data-go="">${icon("add")}Новая сессия<kbd>Ctrl K</kbd></button>${search}
      <div class="slist"><div class="sgroup">${icon("schedule")}Недавние ${all.length}</div>${list}</div>`;
  const html = `${railHtml(S.botMode ? "bots" : h.startsWith("s/") ? "" : h.split("/")[0])}<div class="sidecol">${column}</div>`;
  if (!force && html === S.lastSide) return;
  const had = document.activeElement?.id === "q", pos = had ? $("#q").selectionStart : 0, sc = $(".slist")?.scrollTop || 0;
  $("#side").innerHTML = html; S.lastSide = html; $(".slist").scrollTop = sc;
  if (had) { const i = $("#q"); i.focus(); i.setSelectionRange(pos, pos); }
  $("#q").oninput = e => { S.q = e.target.value; renderSide(); };
  $("#theme").onclick = () => { const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark"; document.documentElement.dataset.theme = localStorage.theme = t; renderSide(true); };
  $("#logout").onclick = async () => { await api("/api/logout", {method: "POST"}); location.reload(); };
  if ($("#botAdd")) $("#botAdd").onclick = async () => newBotDialog((await api("/api/bots")).templates);
}
document.addEventListener("click", async e => {
  const d = e.target.closest("[data-del]");
  if (d) { e.stopPropagation(); if (!confirm("Удалить сессию?")) return; await api(`/api/chats/${d.dataset.del}`, {method: "DELETE"}); await refreshChats(); if (d.dataset.del === S.chatId) go(""); else renderSide(true); return; }
  const g = e.target.closest("[data-go]"); if (g) { go(g.dataset.go); return; }
});

// ---------- composer ----------
function composer(placeholder, home) {
  return `<div class="composer"><div class="cimgs" id="cimgs"></div><textarea id="inp" rows="${home ? 3 : 1}" placeholder="${esc(placeholder)}"></textarea>
    <div class="cbar"><button class="ib" id="cplus" title="Добавить: сессия, навык, плейбук, папка, секрет">${icon("add")}</button><button class="ib" id="cimg" title="Прикрепить изображение (можно вставить Ctrl+V)">${icon("image")}</button><input type="file" id="cfile" accept="image/png,image/jpeg,image/gif,image/webp" multiple hidden><button class="mpick" id="mpick" title="Модель для этого чата">${icon("neurology")}<span class="ell">${esc(modelLabel(curModel()))}</span>${icon("expand_more")}</button><button class="mpick" id="mmode" title="Режим"></button><button class="mpick" id="meff" title="Размышления модели"></button><span class="grow"></span><button class="ib ${S.voice ? "on" : ""}" id="cmic" title="Голосовой режим: говорите, агент отвечает голосом">${icon(S.voice ? "graphic_eq" : "mic")}</button>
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
    if (x.k === "k") { const sk = (await api("/api/skills?brief=1").catch(() => [])).filter(k => k.enabled); pickList(btn, "Навык", sk.slice(0, 300).map(k => ({icon: "auto_awesome", name: k.name, sub: k.description, dir: k.dir})), k => insertText(`[используй навык ${k.dir}: skill_load] `)); }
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
  S.pending = []; drawPending();
  $("#cimg").onclick = e => { e.preventDefault(); $("#cfile").click(); };
  $("#cfile").onchange = e => { [...e.target.files].forEach(uploadImage); e.target.value = ""; };
  inp.onpaste = e => { const fs = [...(e.clipboardData?.files || [])].filter(f => f.type.startsWith("image/")); if (fs.length) { e.preventDefault(); fs.forEach(uploadImage); } };
  updChips();
  const fit = () => { inp.style.height = "auto"; inp.style.height = Math.min(inp.scrollHeight, 260) + "px"; };
  inp.oninput = () => { fit(); updSend(); slashMenu(); };
  const ready = () => inp.value.trim() || S.pending.length;
  inp.onkeydown = e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (ready()) onSend(); } };
  btn.onclick = () => { if (btn.classList.contains("stop") && !ready()) api(`/api/chats/${S.chatId}/stop`, {method: "POST"}).then(loadChat); else if (ready()) onSend(); };
  updSend();
}
async function uploadImage(f) {
  if (f.size > 10 << 20) return toast("Изображение больше 10 МБ");
  try {
    const r = await fetch("/api/images", {method: "POST", body: f, credentials: "same-origin", headers: {"Content-Type": f.type || "application/octet-stream"}});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || r.statusText);
    S.pending.push(d.name); drawPending(); updSend();
  } catch (e) { toast(e.message); }
}
function drawPending() {
  const box = $("#cimgs"); if (!box) return;
  box.innerHTML = (S.pending || []).map((n, i) => `<span class="cimg"><img src="/api/images/${encodeURIComponent(n)}"><button data-unimg="${i}" title="Убрать">${icon("close")}</button></span>`).join("");
  box.querySelectorAll("[data-unimg]").forEach(b => b.onclick = e => { e.preventDefault(); S.pending.splice(+b.dataset.unimg, 1); drawPending(); updSend(); });
}
function updSend() {
  const b = $("#send"), inp = $("#inp"); if (!b || !inp) return;
  const has = inp.value.trim() || S.pending?.length, run = S.chat?.status === "working", stop = run && !has;
  b.classList.toggle("stop", stop); b.innerHTML = icon(stop ? "stop" : "arrow_upward"); b.disabled = !stop && !has;
  b.title = stop ? "Остановить" : run ? "В очередь: агент увидит после текущего шага" : "Отправить";
}

// ---------- home ----------
async function homeView() {
  const bots = botsOn() ? S.bots || [] : [];
  $("#main").innerHTML = `<div class="mhead"><button class="ib menuonly" id="menu">${icon("menu")}</button><span class="grow"></span></div>
    <div class="home"><div class="brand big"><span class="logo"></span>Mevin</div><div class="cin">${composer("Опишите задачу — агент спланирует, выполнит и напишет, если понадобится ваше решение", true)}</div>
    <div class="chips"><span class="spin" id="pbwait"></span><button class="chip" data-go="pb/new">${icon("add")}Плейбук</button></div>
    ${bots.length ? `<div class="yourbots"><div class="sidehd"><span class="grow">Ваши боты</span><button class="btn sm ghost" data-go="bots">Все</button></div>${bots.map(b => botCard(b, "")).join("")}</div>` : ""}</div>`;
  $("#menu").onclick = openSide;
  pageData("/api/playbooks").catch(() => []).then(pbs => {
    const wait = $("#pbwait"); if (!wait) return;
    wait.outerHTML = pbs.slice(0, 8).map(p => `<button class="chip" data-pb="${esc(p.id)}">${icon("menu_book")}${esc(p.title)}</button>`).join("");
    $$("[data-pb]").forEach(b => b.onclick = () => runPlaybook(pbs.find(p => p.id === b.dataset.pb)));
  });
  bindComposer(async () => {
    const t = $("#inp").value.trim(), images = (S.pending || []).splice(0); $("#inp").value = ""; drawPending();
    const c = await api("/api/chats", {method: "POST", body: S.nextModel ? {model: S.nextModel} : {}}); S.nextModel = "";
    if (S.nextMode || S.nextEffort) { await api(`/api/chats/${c.id}/mode`, {method: "PUT", body: {mode: S.nextMode || "normal", effort: S.nextEffort || "auto"}}); S.nextMode = S.nextEffort = ""; }
    await api(`/api/chats/${c.id}/send`, {method: "POST", body: {text: t, images}});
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
      else out.push(`<div class="msg u ${m.queued ? "queued" : ""}"><div class="ububble">${m.images?.length ? `<div class="uimgs">${m.images.map(n => `<a href="/api/images/${encodeURIComponent(n)}" target="_blank"><img src="/api/images/${encodeURIComponent(n)}" loading="lazy" onerror="this.parentNode.outerHTML='<span class=&quot;dim small&quot;>[изображение на устройстве]</span>'"></a>`).join("")}</div>` : ""}${esc(m.content)}</div>${m.queued ? `<div class="qtag">${icon("schedule")}В очереди — агент увидит после текущего шага</div>` : m.midRun ? `<div class="qtag">${icon("bolt")}Отправлено во время работы</div>` : ""}</div>`);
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
      else if (m.toolName === "ask_user") out.push(askHtml(m, ms.slice(i + 1).find(x => x.role === "user" && !x.system && !x.pinnedCopy)));
      else if (m.toolName === "delegate_task") { const sc = c.subchats?.[m.toolCallId];
        out.push(`<div class="a"><div style="width:26px"></div><div class="abody"><div class="subc" ${sc ? `data-go="s/${esc(sc.id)}"` : ""}>${icon("account_tree")}<div class="grow"><div class="ell">Дочерняя сессия · ${esc(a.title || sc?.title || "подзадача")}</div><div class="dim small">${sc?.running ? "работает" : m.toolStatus === "RUNNING" ? "запускается" : m.toolStatus === "ERROR" ? "ошибка" : "готово"}</div></div>${sc?.running ? '<span class="spin"></span>' : icon("chevron_right", "dim")}</div></div></div>`); }
    } else if (m.role === "summary") {
      const cs = (S.chat?.compressions || []).slice().reverse().find(x => x.at <= (m.createdAt || m.at || 0) + 5) || (S.chat?.compressions || []).slice(-1)[0];
      const info = cs && !m.streaming ? ` · ${((cs.charsBefore || 0) / 1600).toFixed(1)}K → ${((cs.summaryChars || 0) / 1600).toFixed(1)}K | ${((cs.ms || 0) / 1000).toFixed(1)} с${cs.nums ? ` | числа ${cs.numsKept}/${cs.nums}` : ""}` : "";
      out.push(`<div class="sysline"><span class="in" title="Сжатие контекста: размер истории до и после, длительность, сохранность чисел">${icon("compress")}${m.streaming ? "Сжимаю контекст…" : "Контекст сжат"}${info}</span></div>`);
    }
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
  if (c.ctxChars != null) return Math.round(c.ctxChars / (c.ctxBudget || S.settings.contextChars || 60000) * 100);
  const ms = c.messages || [], at = ms.map(m => m.role).lastIndexOf("summary");
  const n = ms.slice(Math.max(at, 0)).reduce((s, m) => s + (m.content || "").length + (m.toolArgs || "").length, 0);
  return Math.round(n / (S.settings.contextChars || 60000) * 100);
}
async function sessionView() {
  const bot = S.botMode && botOfChat(S.chats.find(c => c.id === S.chatId));
  S.tab = S.botMode ? localStorage.btab || "progress" : localStorage.tab || "shell"; S.ev = null;
  $("#main").innerHTML = `<div class="mhead"><button class="ib menuonly" id="menu">${icon("menu")}</button><span id="crumb" class="row" style="gap:4px"></span><div class="title ell grow" id="ttl">…</div><span id="badge"></span>
    <button class="btn sm ghost ctx" id="ctx" title="Заполнение контекста — нажмите, чтобы сжать (/compress)"></button><span id="hbtns" class="row" style="gap:2px"></span>
    <button class="ib ${S.panel ? "on" : ""}" id="ptog" title="Панель: терминал, браузер, файлы, план">${icon("dock_to_left")}</button></div>
    <div class="feed" id="feed"><div class="feedin" id="feedin">${loader}</div></div>
    <div class="cwrap"><div class="cin"><div id="banner"></div>${composer(bot ? `Напишите боту «${bot.name}»… (Enter — отправить)` : "Напишите агенту… (Enter — отправить, /compress — сжать контекст)")}</div></div>`;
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
  const inp = $("#inp"), t = inp.value.trim(); if (!t && !S.pending?.length) return;
  if (["/compress", "/compact", "/сжать"].includes(t.toLowerCase())) { inp.value = ""; updSend(); return compressNow(); }
  const images = S.pending.splice(0);
  inp.value = ""; inp.style.height = "auto"; drawPending(); updSend();
  try { await api(`/api/chats/${S.chatId}/send`, {method: "POST", body: {text: t, images}}); }
  catch (e) { toast(e.message); inp.value = t; S.pending.push(...images); drawPending(); updSend(); }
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
  if (S.panel && (S.tab === "progress" || S.tab === "plan" || (S.tab === "shell" && S.termSel === "agent"))) renderPanelBody();
}
function renderHead() {
  const c = S.chat, st = c.status || "done", bot = S.botMode && botOfChat(c);
  const crumb = bot ? `<button class="ib bav" data-go="bot/${esc(bot.id)}" title="Настройки бота «${esc(bot.name)}»">${icon(esc(bot.avatar || "smart_toy"))}</button>${icon("chevron_right", "dim")}` : "";
  if ($("#crumb").dataset.h !== crumb) { $("#crumb").innerHTML = crumb; $("#crumb").dataset.h = crumb; }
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
  p.innerHTML = `<div class="ptabs">${(S.botMode ? [["progress", "Прогресс", "timeline"], ...PTABS] : PTABS).map(([k, t, i]) => `<button class="ptab ${S.tab === k ? "on" : ""}" data-tab="${k}">${icon(i)}<span class="${S.botMode && S.tab !== k ? "hidden" : "hide-m"}">${t}</span></button>`).join("")}<span class="grow"></span><button class="ib" id="pclose">${icon("close")}</button></div><div class="pbody" id="pbody"></div>`;
  $$("[data-tab]").forEach(b => b.onclick = () => { S.tab = localStorage[S.botMode ? "btab" : "tab"] = b.dataset.tab; S.term = null; renderPanel(); });
  $("#pclose").onclick = () => togglePanel(false);
  renderPanelBody(true);
}
function renderPanelBody(init) {
  if (S.tab === "progress") progressTab(init); else if (S.tab === "shell") shellTab(init); else if (S.tab === "browser") { if (init) browserTab(); } else if (S.tab === "files") { if (init) filesTab(); } else planTab();
}
function progressEvents(c) {
  return (c.messages || []).flatMap(m => {
    if (m.role === "user" && !m.system) return [{m, kind: "user", icon: "chat_bubble", title: "", text: m.content || ""}];
    if (m.role === "assistant" && m.content?.trim()) return [{m, kind: "message", icon: "forum", title: m.author || agentName(), text: m.content}];
    if (m.role === "error") return [{m, kind: "error", status: "failed", icon: "error", title: "Ошибка", text: m.content || ""}];
    if (m.role !== "tool") return [];
    const [ic, label, key] = toolMeta(m.toolName || ""), v = key ? args(m)[key] : "";
    return [{m, kind: m.toolName || "tool", status: ["ERROR", "DENIED"].includes(m.toolStatus) || /^(\[?exit (?!0\b)-?\d|run_checks: FAILED)/.test(m.content || "") ? "failed" : m.toolStatus === "RUNNING" ? "running" : "done", icon: ic, title: label, text: typeof v === "string" ? v : JSON.stringify(v ?? "")}];
  });
}
function eventMatches(e, query) {
  return query.toLowerCase().split(/\s+/).filter(Boolean).every(word => {
    const not = word.startsWith("-"), [k, v] = (not ? word.slice(1) : word).split(/:(.*)/s);
    const hit = k === "type" && v != null ? e.kind.toLowerCase().includes(v) : k === "status" && v != null ? (e.status || "") === v : `${e.title} ${e.text}`.toLowerCase().includes(not ? word.slice(1) : word);
    return hit !== not;
  });
}
function progressTab(init) {
  const b = $("#pbody"); if (!b) return;
  if (init || !$("#evlist")) {
    b.innerHTML = `<div class="pbar"><input id="evq" class="grow" placeholder="Поиск или фильтр (type:shell, status:failed)…" value="${esc(S.evq || "")}"></div><div class="evlist" id="evlist"></div><div class="evdetail" id="evdetail"></div>`;
    $("#evq").oninput = e => { S.evq = e.target.value; progressTab(); };
    $("#evlist").onclick = e => { const r = e.target.closest("[data-ev]"); if (r) { S.ev = r.dataset.ev; progressTab(); } };
  }
  const all = progressEvents(S.chat || {}), shown = all.filter(e => eventMatches(e, S.evq || "")), list = $("#evlist");
  const typing = S.chat?.status === "working" ? `<div class="ev dim"><span class="spin"></span><span class="shimmer">${esc(botOfChat(S.chat)?.name || agentName())} работает…</span></div>` : "";
  const html = shown.map(e => `<div class="ev ${e.kind === "user" ? "head" : ""} ${e.status || ""} ${S.ev === String(e.m.id) ? "on" : ""}" data-ev="${esc(String(e.m.id))}">${icon(e.icon)}<span class="grow ell"><b>${esc(e.title)}</b> ${esc(e.text.replace(/\s+/g, " ").slice(0, 200))}</span><span class="dim small">${hm(e.m.createdAt)}</span></div>`).join("") + typing
    || `<div class="dim small" style="padding:12px">${all.length ? "Ничего не найдено" : "Событий пока нет"}</div>`;
  if (list.dataset.h !== html) {
    const atBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 60;
    list.innerHTML = html; list.dataset.h = html; if (atBottom) list.scrollTop = list.scrollHeight;
  }
  const sel = all.find(e => String(e.m.id) === S.ev), d = $("#evdetail");
  const detail = !sel ? `<div class="empty">Выберите событие, чтобы посмотреть подробности<button class="btn sm" data-watch>${icon("play_arrow")}Смотреть терминал</button></div>`
    : sel.m.role === "tool" ? `<pre>${esc(Object.entries(args(sel.m)).map(([k, x]) => `${k}: ${typeof x === "string" ? x : JSON.stringify(x)}`).join("\n").slice(0, 4000))}</pre>${sel.m.content ? `<pre>${esc(sel.m.content.slice(0, 12000))}</pre>` : ""}`
    : `<div class="md">${md(sel.text)}</div>`;
  if (d.dataset.h !== detail) {
    d.innerHTML = detail; d.dataset.h = detail;
    const watch = d.querySelector("[data-watch]"); if (watch) watch.onclick = () => $('[data-tab="shell"]').click();
  }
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
function guide(ic, title, text, steps = [], button = "", target = "") {
  return `<div class="guide">${icon(ic)}<b>${title}</b><div class="muted small">${text}</div>${steps.length ? `<ol class="steps">${steps.map(x => `<li>${x}</li>`).join("")}</ol>` : ""}${button ? `<button class="btn sm primary" onclick="document.getElementById('${target}').click()">${button}</button>` : ""}</div>`;
}
async function playbooksPage() {
  const pbs = await pageData("/api/playbooks");
  page("Плейбуки", "Сохранённые сценарии «как делать X». Запуск создаёт новую сессию; агент тоже может сохранять плейбуки сам.",
    pbs.map(p => `<div class="card row"><div class="grow"><div style="font-weight:600">${esc(p.title)}</div><div class="muted small ell">${esc(p.description || p.body.split("\n")[0])}</div></div>
      <button class="btn sm" data-run="${esc(p.id)}">${icon("play_arrow")}Запустить</button><button class="ib" data-go="pb/${esc(p.id)}">${icon("edit")}</button></div>`).join("") || guide("menu_book", "Плейбуков пока нет", "Плейбук — сохранённая инструкция для повторяющейся задачи.", ["Опишите шаги словами, как коллеге.", "Запускайте одной кнопкой или из чипов на главной.", "Можно попросить агента в чате: «сохрани это как плейбук»."], "Создать плейбук", "pbNew"),
    `<button class="btn sm primary" data-go="pb/new" id="pbNew">${icon("add")}Новый</button>`);
  $$("[data-run]").forEach(b => b.onclick = () => runPlaybook(pbs.find(p => p.id === b.dataset.run)));
}
async function playbookEdit(id) {
  const p = id === "new" ? {id: "pb" + Date.now().toString(36), title: "", description: "", body: ""} : (await pageData("/api/playbooks")).find(x => x.id === id);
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
  const ts = await pageData("/api/tasks");
  const rows = ts.map(t => '<div class="card row"><span class="dot '+(t.last_status==="running"?"working":t.enabled?"done":"")+'"></span><div class="grow"><b>'+esc(t.title)+'</b><div class="muted small mono">'+esc(t.schedule)+(t.deliver?" → "+(t.deliver.platform==="slack"?"Slack":"Telegram"):"")+' · '+(t.next_run?esc(new Date(t.next_run).toLocaleString("ru-RU")):"без следующего запуска")+'</div></div><button class="btn sm" data-trun="'+esc(t.id)+'">Сейчас</button><button class="btn sm" data-tedit="'+esc(t.id)+'">Изменить</button><button class="ib" data-tdel="'+esc(t.id)+'" title="Удалить">'+icon("delete")+'</button></div>').join("");
  page("Расписание","Управление фоновыми задачами. Удаление расписания не останавливает уже запущенный чат.",rows||guide("schedule","Расписание пустое","Задачи, которые агент выполняет сам по таймеру.",["Нажмите «Новая» и опишите, что делать.","Задайте расписание: every 30m, cron (0 9 * * *) или once.","Или попросите в чате: «каждый день в 9 присылай сводку»."],"Создать задачу","tNew"),'<button id="tNew" class="btn primary">Новая</button>');
  const edit = t => {
    dialog('<h3>'+(t.id?"Изменить задачу":"Новая задача")+'</h3><label class="field"><span>Название</span><input id="tTitle" value="'+esc(t.title)+'"></label><label class="field"><span>Инструкция</span><textarea id="tPrompt">'+esc(t.prompt)+'</textarea></label><label class="field"><span>Расписание (cron, every 30m, once или manual)</span><input id="tSchedule" value="'+esc(t.schedule||"manual")+'"></label><label class="field"><span>ID профиля (пусто — основной)</span><input id="tAgent" value="'+esc(t.agent||"")+'"></label><label class="row"><input type="checkbox" id="tEnabled" '+(t.enabled!==false?"checked":"")+'> Включена</label><button class="btn primary" id="tSave">Сохранить</button>');
    $("#tSave").onclick=async()=>{try{await api(t.id?"/api/tasks/"+encodeURIComponent(t.id):"/api/tasks",{method:t.id?"PUT":"POST",body:{title:$("#tTitle").value,prompt:$("#tPrompt").value,schedule:$("#tSchedule").value,agent:$("#tAgent").value,enabled:$("#tEnabled").checked}});closeDialog();schedulePage();}catch(e){toast(e.message);}};
  };
  $("#tNew").onclick=()=>edit({});
  $$("[data-tedit]").forEach(b=>b.onclick=()=>edit(ts.find(t=>t.id===b.dataset.tedit)));
  $$("[data-tdel]").forEach(b=>b.onclick=async()=>{if(!confirm("Удалить расписание?"))return;try{await api("/api/tasks/"+encodeURIComponent(b.dataset.tdel),{method:"DELETE"});schedulePage();}catch(e){toast(e.message);}});
  $$("[data-trun]").forEach(b=>b.onclick=async()=>{try{await api("/api/tasks/"+encodeURIComponent(b.dataset.trun)+"/run",{method:"POST"});toast("Запущено");schedulePage();}catch(e){toast(e.message);}});
}

async function kbPage() {
  const kb = await pageData("/api/knowledge");
  page("Знания", "memory.md, persona.md, rules.md и другие файлы, общие с телефоном.",
    `<div class="note small">Что агент помнит между сессиями: memory.md — факты, persona.md — характер, rules.md — правила. Откройте файл, допишите пару строк и сохраните.</div>` +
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
    const sk = await pageData("/api/skills?brief=1");
    page("Навыки", `Установлено: ${sk.length}. В промпт они не попадают: агент находит нужные через skill_search и загружает через skill_load.`,
      tabs + `<div class="row" style="gap:8px;margin:0 0 10px"><div class="search grow" style="margin:0">${icon("search", "dim")}<input id="skQ" placeholder="Фильтр"></div>
      <button class="btn ghost sm" id="skZip">${icon("folder_zip")}Импорт ZIP</button><button class="btn ghost sm" id="skGit">${icon("cloud_download")}Из git</button><a class="btn ghost sm" href="/api/skills/export" download>${icon("download")}Экспорт ZIP</a><input type="file" id="skZipF" accept=".zip,application/zip" class="hidden"></div>
      <div id="skRepos"></div><div id="skL"></div>`);
    const st = await pageData("/api/settings").catch(() => ({}));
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
    const draw = q => { $("#skL").innerHTML = !sk.length ? guide("bolt", "Навыков пока нет", "Навык — готовая инструкция с файлами, которую агент подключает сам, когда она нужна.", ["Выберите навык в «Магазине Claude».", "Или импортируйте ZIP или git-репозиторий."]) : sk.filter(k => !q || (k.name + " " + (k.description || "")).toLowerCase().includes(q)).slice(0, 300).map(k => `<div class="card row">${icon("bolt")}<div class="grow" style="min-width:0"><div style="font-weight:600">${esc(k.name)}${k.version ? ` <span class="dim small">v${esc(k.version)}</span>` : ""}</div><div class="muted small ell">${esc(k.description || "")}</div>${skPerm(k)}</div>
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
  try { vs = await pageData("/api/vault"); }
  catch (e) { return page("Сейф", "", `<div class="card note block row">${icon("error")}<div class="grow">Сейф не открылся: ${esc(e.message)}</div><button class="btn sm" onclick="vaultPage()">Повторить</button></div>`); }
  const gh = vs.some(v => (v.name || "").toLowerCase().includes("github"));
  page("Сейф", "Секреты агента хранятся зашифрованными и вычищаются из вывода. Для git и PR нужна запись с именем github (тип token).",
    (gh ? "" : `<div class="card note block row">${icon("info")}<div class="grow">GitHub-токен не задан — git push и PR работать не будут.</div><button class="btn sm" id="addGh">Добавить</button></div>`) +
    (vs.map(v => `<div class="card row">${icon(v.kind === "ssh" ? "dns" : v.kind === "token" ? "key" : "password")}<div class="grow"><div style="font-weight:600">${esc(v.name)}</div><div class="muted small">${esc(v.kind)}${v.host ? " · " + esc(v.host) + (v.port && v.port != 22 ? ":" + esc(v.port) : "") : ""}${v.domains ? " · сайты: " + esc(v.domains) : ""}${v.description ? " · " + esc(v.description) : ""}</div></div><button class="ib" data-vdel="${esc(v.id)}">${icon("delete")}</button></div>`).join("") || guide("key", "Сейф пуст", "Здесь хранятся пароли, токены и SSH-ключи. Агент пользуется ими, не видя значений.", ["Нажмите «Добавить» и выберите тип записи.", "Дайте понятное имя, например github или tg-bot.", "Выдайте запись боту в его настройках."], "Добавить секрет", "vAdd")),
    `<button class="btn sm ghost" id="vLog">${icon("history")}Журнал</button><button class="btn sm primary" id="vAdd">${icon("add")}Добавить</button>`);
  $("#vLog").onclick = async () => { const l = await api("/api/vault/audit").catch(e => (toast(e.message), [])); dialog(`<h3>Использование секретов</h3><div class="small" style="max-height:60vh;overflow:auto">${l.map(x => `<div class="row" style="gap:8px"><span class="dim">${new Date(x.t).toLocaleString("ru-RU")}</span><b>${esc(x.entry)}</b><span class="grow">${esc(x.use)}</span><span class="dim">${esc(x.who)}</span></div>`).join("") || "Пока пусто"}</div><div class="row" style="justify-content:flex-end"><button class="btn" onclick="closeDialog()">Закрыть</button></div>`); };
  const add = (name = "", kind = "token") => {
    dialog(`<h3>Новый секрет</h3><div class="grid2"><label class="field"><span>Имя</span><input id="vN" value="${esc(name)}"></label><label class="field"><span>Тип</span><select id="vK">${["token", "password", "ssh", "note"].map(k => `<option ${k === kind ? "selected" : ""}>${k}</option>`).join("")}</select></label></div>
      <div class="grid2 vssh"><label class="field"><span>Хост (для ssh; для ключа, общего для нескольких серверов, оставьте пустым)</span><input id="vH" placeholder="host"></label><label class="field"><span>Порт</span><input id="vP" type="number" placeholder="22"></label></div><label class="field"><span>Пользователь / логин</span><input id="vU"></label>
      <label class="field"><span>Сайты, где можно вводить (для password): через запятую</span><input id="vD" placeholder="mail.company.ru, sso.company.ru"></label><label class="field"><span id="vSl">Секрет</span><input id="vS" type="password"><textarea id="vSk" class="hidden mono" style="min-height:140px" placeholder="-----BEGIN OPENSSH PRIVATE KEY-----"></textarea></label>
      <div class="row" style="justify-content:flex-end"><button class="btn ghost" onclick="closeDialog()">Отмена</button><button class="btn primary" id="vOk">Сохранить</button></div>`);
    const vkind = () => { const ssh = $("#vK").value === "ssh"; $("#vS").classList.toggle("hidden", ssh); $("#vSk").classList.toggle("hidden", !ssh); $(".vssh").classList.toggle("hidden", !ssh); $("#vSl").textContent = ssh ? "Приватный ключ (или пароль)" : "Секрет"; };
    $("#vK").onchange = vkind; vkind();
    $("#vOk").onclick = async () => { const ssh = $("#vK").value === "ssh"; await api(`/api/vault/v${Date.now().toString(36)}`, {method: "PUT", body: {name: $("#vN").value, kind: $("#vK").value, host: ssh ? $("#vH").value : "", port: ssh && +$("#vP").value || "", user: $("#vU").value, domains: $("#vD").value, secret: ssh ? $("#vSk").value.trim() + ($("#vSk").value.includes("PRIVATE KEY") ? "\n" : "") : $("#vS").value}}).catch(e => toast(e.message)); closeDialog(); vaultPage(); };
  };
  $("#vAdd").onclick = () => add(); $("#addGh") && ($("#addGh").onclick = () => add("github", "token"));
  $$("[data-vdel]").forEach(b => b.onclick = async () => { if (confirm("Удалить секрет?")) { await api(`/api/vault/${b.dataset.vdel}`, {method: "DELETE"}); vaultPage(); } });
}
// ---------- infrastructure ----------
const cores = n => n % 10 === 1 && n % 100 !== 11 ? "ядро" : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? "ядра" : "ядер";
const cpuPct = d => d.cpu != null ? d.cpu : d.load != null ? Math.min(100, 100 * d.load / (d.cpus || 1)) : null;
const gb = b => (b / 2 ** 30).toFixed(b >= 100 * 2 ** 30 ? 0 : 1) + " ГБ";
const bar = (pct, warn) => `<div class="ibar"><i style="width:${Math.min(100, Math.max(0, pct)).toFixed(0)}%" class="${pct >= warn ? "bad" : pct >= warn - 10 ? "warn" : ""}"></i></div>`;
function spark(pts, color, max) {
  const v = pts.filter(p => p.y != null);
  if (v.length < 2) return '<span class="dim small">мало данных</span>';
  const t0 = v[0].x, t1 = v[v.length - 1].x || t0 + 1, top = Math.max(max || 0, ...v.map(p => p.y), 1);
  const d = v.map((p, i) => `${i ? "L" : "M"}${(300 * (p.x - t0) / (t1 - t0 || 1)).toFixed(1)},${(40 - 38 * p.y / top).toFixed(1)}`).join("");
  return `<svg viewBox="0 0 300 42" class="spark" preserveAspectRatio="none"><path d="${d}" fill="none" stroke="${color}" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg>`;
}
function hostCard(h, th) {
  const d = h.last, st = !d ? "idle" : d.error ? "bad" : h.alerts.length ? "warn" : "ok";
  let body = "";
  if (!d) body = '<div class="dim small">Ещё не опрашивался</div>';
  else if (d.error) body = `<div class="small" style="color:var(--err)">Не отвечает: ${esc(d.error)}</div>`;
  else {
    const m = d.mem, rows = [], known = (d.failed || []).filter(u => (h.knownFailed || []).includes(u)), fresh = (d.failed || []).filter(u => !known.includes(u));
    if (d.cpu != null || d.load != null) rows.push(["Процессор", (d.cpu != null ? `${d.cpu.toFixed(0)}% · ` : "") + `${d.cpus || "?"} ${cores(d.cpus)}` + (d.load != null ? ` <span class="dim" title="load average: очередь задач, включая ожидание диска">· очередь ${d.load.toFixed(2)}</span>` : ""), bar(cpuPct(d), 90)]);
    if (m && m.total) { const p = 100 * (m.total - m.avail) / m.total; rows.push(["Память", `${gb(m.total - m.avail)} из ${gb(m.total)}`, bar(p, th.mem)]); }
    (d.disks || []).forEach(x => { const p = 100 * x.used / x.total; rows.push([`Диск ${esc(x.mount)}`, `${p.toFixed(0)}%, свободно ${gb(x.total - x.used)}`, bar(p, th.disk)]); });
    (d.gpus || []).forEach(g => rows.push([esc(g.name), `${(g.temp ?? 0).toFixed(0)} °C · ${(g.clock ?? 0).toFixed(0)} МГц · ${(g.util ?? 0).toFixed(0)}% · ${((g.memUsed ?? 0) / 1024).toFixed(1)}/${((g.memTotal ?? 0) / 1024).toFixed(1)} ГБ${g.power != null ? " · " + g.power.toFixed(0) + " Вт" : ""}`, bar(100 * (g.temp ?? 0) / 100, th.gpuTemp)]));
    body = `<div class="imet">${rows.map(([k, v, b]) => `<div class="dim small">${k}</div><div class="small">${v}</div>${b}`).join("")}</div>` +
      ((d.containers || []).length ? `<div class="ichips">${d.containers.map(c => `<span class="ichip ${c.up ? "" : "bad"}" title="${esc(c.status)}">${esc(c.name)}</span>`).join("")}</div>` : "") +
      (fresh.length ? `<div class="small" style="color:var(--err)">Упали службы: ${fresh.map(esc).join(", ")}</div>` : "") +
      (known.length ? `<div class="dim small">Не работали уже при начале наблюдения: ${known.map(esc).join(", ")}</div>` : "");
  }
  return `<div class="card ihost" data-hid="${esc(h.id)}"><div class="row"><span class="idot ${st}"></span><div class="grow"><div style="font-weight:600">${esc(h.name)}</div>
    <div class="muted small">${h.local ? "здесь работает Mevin" : esc((h.user || "root") + "@" + h.host + ":" + (h.port || 22)) + (h.key ? " · ключ «" + esc(h.key) + "»" : " · ключ не выбран") + (h.viaName ? " · через «" + esc(h.viaName) + "»" : "")}${d ? " · " + ago(d.ts) : ""}</div></div>
    <button class="ib" data-ihist="${esc(h.id)}" title="История за сутки">${icon("monitoring")}</button><button class="ib" data-icheck="${esc(h.id)}" title="Проверить сейчас">${icon("refresh")}</button>
    ${h.local ? "" : `<button class="ib" data-iedit="${esc(h.id)}" title="Изменить">${icon("edit")}</button><button class="ib" data-idel="${esc(h.id)}" title="Удалить">${icon("delete")}</button>`}</div>
    ${h.alerts.length ? `<div class="ialerts">${h.alerts.map(a => `<div class="small">${icon("warning")} ${esc(a)}</div>`).join("")}</div>` : ""}${body}<div class="ihistory hidden"></div></div>`;
}
const MAPK = {internet: ["Интернет", "public"], router: ["Роутер", "router"], pc: ["ПК", "computer"], cloud: ["Облако", "cloud"], other: ["Узел", "radio_button_unchecked"]};
const MW = 200, MH = 70, lk = l => "l:" + JSON.stringify([l.a, l.b]);
const hostSt = h => !h.last ? "idle" : h.last.error ? "bad" : h.alerts.length ? "warn" : "ok";
function hostLine(h) {
  const d = h.last;
  if (!d) return "не опрашивался";
  if (d.error) return "не отвечает";
  const r = [];
  if (cpuPct(d) != null) r.push("CPU " + cpuPct(d).toFixed(0) + "%");
  if (d.mem && d.mem.total) r.push("RAM " + (100 * (d.mem.total - d.mem.avail) / d.mem.total).toFixed(0) + "%");
  if ((d.disks || []).length) r.push("диск " + Math.max(...d.disks.map(x => 100 * x.used / x.total)).toFixed(0) + "%");
  (d.gpus || []).forEach(g => r.push((g.temp ?? 0).toFixed(0) + " °C"));
  return r.join(" · ");
}
function infraMap(inf, box) {
  const mids = Object.keys(inf.maps), col = {ok: "var(--ok)", warn: "var(--warn)", bad: "var(--err)", idle: "var(--dim)"};
  let mid = mids.includes(S.infraMapId) ? S.infraMapId : mids[0] || null;
  if (!mid) { mid = "m" + Date.now().toString(36); inf.maps[mid] = {nodes: [], links: [], pos: {}, rev: 0, name: "Карта 1"}; }
  S.infraMapId = localStorage.infraMapId = mid;
  const m = inf.maps[mid];
  let sel = S.infraSel || null, tSave;
  let saving = false, again = false;
  const save = () => { clearTimeout(tSave); tSave = setTimeout(() => {
    if (saving) { again = true; return; }
    saving = true; S.infraSaving = true;
    api("/api/infra/map", {method: "PUT", body: {...m, id: mid}}).then(r => { m.rev = r.rev; }).catch(e => { toast(e.message); if (e.status === 409) setTimeout(infraPage); }).finally(() => { saving = false; S.infraSaving = false; if (again) { again = false; save(); } });
  }, 400); };
  const pick = id => { sel = S.infraSel = id; draw(); };
  const items = () => [...inf.hosts.map(h => ({id: h.id, host: h, label: h.name})), ...m.nodes.map(n => ({id: n.id, node: n, label: n.label || MAPK[n.kind][0], kind: n.kind}))];
  box.innerHTML = `<div class="wfbar"><select id="mSel" class="in" style="max-width:180px">${Object.entries(inf.maps).map(([x, mm]) => `<option value="${x}" ${x === mid ? "selected" : ""}>${esc(mm.name || x)}</option>`).join("")}</select><button class="btn sm" id="mAdd" title="Новая карта">${icon("add")}</button>${Object.entries(MAPK).map(([k, [t, i]]) => `<button class="btn sm" data-madd="${k}">${icon(i)}${esc(t)}</button>`).join("")}</div>
    <div class="wfed"><div class="wfcanvas mmap" id="mG"></div><div class="wfins" id="mI"></div></div>
    <p class="dim small">Тяните узел, чтобы переместить. Тяните из точки справа на другой узел, чтобы связать. Щелчок по узлу или связи открывает их справа.</p>`;
  const inspector = () => {
    const I = $("#mI"), li = sel && sel.startsWith("l:") ? m.links.findIndex(x => lk(x) === sel) : -1, l = m.links[li];
    if (l) {
      const nm = id => items().find(x => x.id === id)?.label || id;
      I.innerHTML = `<div class="wfih">${icon("link")}Связь</div><div class="small" style="margin-bottom:8px">${esc(nm(l.a))} — ${esc(nm(l.b))}</div>
        <label class="field"><span>Подпись</span><input id="mL" value="${esc(l.label)}" placeholder="VPN, SSH 2224, 1 Гбит/с"></label><button class="btn sm ghost danger" id="mDel">${icon("delete")}Удалить связь</button>`;
      $("#mL").oninput = e => { l.label = e.target.value; save(); }; $("#mL").onchange = draw;
      $("#mDel").onclick = () => { m.links.splice(li, 1); save(); pick(null); };
      return;
    }
    const it = items().find(x => x.id === sel);
    if (!it) { I.innerHTML = `<div class="wfih">${icon("hub")}Карта</div><label class="field"><span>Название карты</span><input id="mT" value="${esc(m.name)}"></label><div class="dim small">Серверы из раздела появляются на каждой карте сами. Карт может быть несколько, у каждой свои узлы, связи и расположение. Бот, которому выданы оба сервера связи, видит её в infra_status и может рисовать через infra_map.</div>${Object.keys(inf.maps).length > 1 ? `<button class="btn sm ghost danger" id="mDelMap">${icon("delete")}Удалить карту</button>` : ""}`;
      $("#mT").oninput = e => { m.name = e.target.value; save(); }; $("#mT").onchange = draw;
      const dm = $("#mDelMap"); if (dm) dm.onclick = async () => { if (confirm("Удалить карту «" + m.name + "»?")) { await api("/api/infra/map/" + mid, {method: "DELETE"}).catch(e => toast(e.message)); delete inf.maps[mid]; S.infraMapId = localStorage.infraMapId = Object.keys(inf.maps)[0] || ""; infraPage(); } };
      return; }
    if (it.host) {
      const h = it.host;
      I.innerHTML = `<div class="wfih"><span class="idot ${hostSt(h)}"></span>${esc(h.name)}</div><div class="muted small">${h.local ? "здесь работает Mevin" : esc((h.user || "root") + "@" + h.host + ":" + (h.port || 22))}</div>
        ${h.alerts.map(a => `<div class="small" style="color:var(--warn);margin-top:6px">${icon("warning")} ${esc(a)}</div>`).join("")}<div class="small" style="margin:8px 0">${esc(hostLine(h))}</div>
        <button class="btn sm" id="mList">${icon("view_list")}Подробно в списке</button>`;
      $("#mList").onclick = () => { S.infraView = localStorage.infraView = "list"; infraPage(); };
      return;
    }
    const n = it.node;
    I.innerHTML = `<div class="wfih">${icon(MAPK[n.kind][1])}${esc(MAPK[n.kind][0])}</div><label class="field"><span>Название</span><input id="mN" value="${esc(n.label)}"></label>
      <label class="field"><span>Тип</span><select id="mK">${Object.entries(MAPK).map(([k, [t]]) => `<option value="${k}" ${k === n.kind ? "selected" : ""}>${esc(t)}</option>`).join("")}</select></label>
      <button class="btn sm ghost danger" id="mDel">${icon("delete")}Удалить узел</button>`;
    $("#mN").oninput = e => { n.label = e.target.value; save(); }; $("#mN").onchange = draw;
    $("#mK").onchange = e => { n.kind = e.target.value; save(); draw(); };
    $("#mDel").onclick = () => { m.nodes = m.nodes.filter(x => x !== n); m.links = m.links.filter(x => x.a !== n.id && x.b !== n.id); delete m.pos[n.id]; save(); pick(null); };
  };
  const draw = () => {
    const its = items(), pos = {}, G = $("#mG"), sx = G.scrollLeft, sy = G.scrollTop;
    let hi = 0, ni = 0;
    its.forEach(it => { const k = it.host ? hi++ : ni++; pos[it.id] = m.pos[it.id] || {x: 30 + k * (MW + 60), y: it.host ? 40 : 40 + MH + 110}; });
    const W = Math.max(900, ...Object.values(pos).map(p => p.x + MW + 60)), H = Math.max(420, ...Object.values(pos).map(p => p.y + MH + 60));
    G.innerHTML = `<div class="wfworld" style="width:${W}px;height:${H}px"><svg class="wfsvg" width="${W}" height="${H}"><g class="edges"></g><path class="wftmp" d=""/></svg></div>`;
    const world = G.firstChild, eg = world.querySelector(".edges"), tmp = world.querySelector(".wftmp");
    its.forEach(it => {
      const st = it.host ? hostSt(it.host) : null, [kl, ki] = it.host ? [it.host.local ? "Сервер Mevin" : "Сервер", "dns"] : MAPK[it.kind];
      const n = document.createElement("div");
      n.className = "wfnode" + (sel === it.id ? " sel" : ""); n.dataset.id = it.id;
      n.style.cssText = `left:${pos[it.id].x}px;top:${pos[it.id].y}px;width:${MW}px;height:${MH}px;--k:${st ? col[st] : "var(--accent)"}`;
      n.innerHTML = `<div class="wfh">${icon(ki)}${esc(kl)}${st ? `<span class="idot ${st}" style="margin-left:auto"></span>` : ""}</div><div class="wft ell">${esc(it.label)}</div>
        <div class="wfs ell">${esc(it.host ? it.host.alerts[0] || hostLine(it.host) : "")}</div><span class="port in"></span><span class="port out"></span>`;
      world.append(n);
    });
    const mid = id => ({x: pos[id].x + MW / 2, y: pos[id].y + MH / 2});
    const edges = () => {
      eg.innerHTML = "";
      m.links.forEach((l, i) => {
        if (!pos[l.a] || !pos[l.b]) return;
        const a = mid(l.a), b = mid(l.b), d = `M${a.x} ${a.y}L${b.x} ${b.y}`;
        eg.insertAdjacentHTML("beforeend", `<path class="wfe${sel === lk(l) ? " on" : ""}" d="${d}"/><path class="wfhit" data-l="${i}" d="${d}"/>` +
          (l.label ? `<text class="mlbl" x="${(a.x + b.x) / 2}" y="${(a.y + b.y) / 2 - 6}" text-anchor="middle">${esc(l.label)}</text>` : ""));
      });
      inf.hosts.filter(h => h.via && pos[h.id] && pos[h.via] && !m.links.some(l => [l.a, l.b].includes(h.id) && [l.a, l.b].includes(h.via))).forEach(h => {
        const a = mid(h.via), b = mid(h.id);
        eg.insertAdjacentHTML("beforeend", `<path class="wfe" style="stroke-dasharray:6 5" d="M${a.x} ${a.y}L${b.x} ${b.y}"/><text class="mlbl" x="${(a.x + b.x) / 2}" y="${(a.y + b.y) / 2 - 6}" text-anchor="middle">SSH через</text>`);
      });
      eg.querySelectorAll(".wfhit").forEach(p => p.onclick = () => pick(lk(m.links[+p.dataset.l])));
    };
    edges();
    world.querySelectorAll(".wfnode").forEach(n => {
      const id = n.dataset.id;
      n.onpointerdown = e => {
        if (e.button !== 0) return;
        const r = world.getBoundingClientRect(), out = e.target.classList.contains("out"), x0 = e.clientX, y0 = e.clientY, ox = pos[id].x, oy = pos[id].y;
        let moved = false; e.preventDefault(); S.infraDrag = true;
        const mv = ev => {
          if (out) { const a = {x: pos[id].x + MW, y: pos[id].y + MH / 2}, b = {x: ev.clientX - r.left, y: ev.clientY - r.top}; tmp.setAttribute("d", `M${a.x} ${a.y}L${b.x} ${b.y}`); return; }
          const dx = ev.clientX - x0, dy = ev.clientY - y0;
          if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
          pos[id] = {x: Math.max(0, ox + dx), y: Math.max(0, oy + dy)}; n.style.left = pos[id].x + "px"; n.style.top = pos[id].y + "px"; edges();
        };
        const up = ev => {
          removeEventListener("pointermove", mv); removeEventListener("pointerup", up); S.infraDrag = false;
          if (out) {
            tmp.setAttribute("d", "");
            const t = document.elementFromPoint(ev.clientX, ev.clientY)?.closest(".wfnode")?.dataset.id;
            if (t && t !== id && !m.links.some(l => (l.a === id && l.b === t) || (l.a === t && l.b === id))) { m.links.push({a: id, b: t, label: ""}); save(); pick(lk(m.links[m.links.length - 1])); }
            return;
          }
          if (moved) { m.pos[id] = {x: Math.round(pos[id].x), y: Math.round(pos[id].y)}; save(); } else pick(id);
        };
        addEventListener("pointermove", mv); addEventListener("pointerup", up);
      };
    });
    G.scrollLeft = sx; G.scrollTop = sy;
    inspector();
  };
  $$("[data-madd]").forEach(b => b.onclick = () => { const k = b.dataset.madd, id = "n" + Date.now().toString(36); m.nodes.push({id, label: MAPK[k][0], kind: k}); save(); pick(id); });
  $("#mSel").onchange = e => { S.infraMapId = localStorage.infraMapId = e.target.value; S.infraSel = null; infraPage(); };
  $("#mAdd").onclick = async () => { const x = "m" + Date.now().toString(36), nm = {nodes: [], links: [], pos: {}, rev: 0, name: "Карта " + (Object.keys(inf.maps).length + 1)}; await api("/api/infra/map", {method: "PUT", body: {nodes: [], links: [], pos: {}, name: nm.name, id: x}}).then(r => { nm.rev = r.rev; }).catch(e => toast(e.message)); inf.maps[x] = nm; S.infraMapId = localStorage.infraMapId = x; S.infraSel = null; infraPage(); };
  draw();
}
async function infraPage() {
  let inf, vs;
  try { [inf, vs] = await Promise.all([pageData("/api/infra"), pageData("/api/vault").catch(() => [])]); }
  catch (e) { return page("Инфраструктура", "", `<div class="card note block">${esc(e.message)}</div>`); }
  if (location.hash.slice(1) !== "infra") return;
  S.infraView ??= localStorage.infraView || "list";
  const keys = vs.filter(v => v.kind === "ssh"), th = inf.thresholds;
  page("Инфраструктура", `Серверы опрашиваются по SSH раз в ${inf.interval} с. Ключ хранится в «Сейфе» одной записью типа ssh и подходит любому числу серверов. Боту сервер выдаётся на его странице: он видит состояние (infra_status) и выполняет команды (ssh_exec), не видя ключа. Тревоги приходят в «Нужно вам» и в канал отчётов ботов, которым выдан сервер.`,
    S.infraView === "map" ? '<div id="iMap"></div>' : inf.hosts.map(h => hostCard(h, th)).join("") + (inf.hosts.some(h => !h.local) ? "" : guide("dns", "Добавьте свои серверы", "Mevin опрашивает серверы по SSH и предупреждает о проблемах.", [`Добавьте в <a href="#vault">«Сейф»</a> запись типа ssh с приватным ключом.`, "Добавьте сервер: имя, адрес, пользователь и ключ.", "Выдайте сервер боту в его настройках."])),
    `<div class="seg" id="iView"><button data-v="list" class="${S.infraView === "map" ? "" : "on"}">Список</button><button data-v="map" class="${S.infraView === "map" ? "on" : ""}">Карта</button></div><button class="btn sm ghost" id="iTh">${icon("tune")}Пороги</button><button class="btn sm primary" id="iAdd">${icon("add")}Сервер</button>`);
  $$("#iView button").forEach(b => b.onclick = () => { S.infraView = localStorage.infraView = b.dataset.v; infraPage(); });
  if (S.infraView === "map") { $(".pagein")?.classList.add("wide"); infraMap(inf, $("#iMap")); }
  const edit = (h = {}) => {
    dialog(`<h3>${h.id ? "Сервер" : "Новый сервер"}</h3><div class="grid2"><label class="field"><span>Имя (по нему обращается бот)</span><input id="iN" value="${esc(h.name || "")}" placeholder="gpu"></label>
      <label class="field"><span>Адрес</span><input id="iH" value="${esc(h.host || "")}" placeholder="81.31.247.245"></label><label class="field"><span>Порт</span><input id="iP" type="number" value="${esc(h.port || 22)}"></label>
      <label class="field"><span>Пользователь</span><input id="iU" value="${esc(h.user || "root")}"></label></div>
      <label class="field"><span>Ключ из сейфа (записи типа ssh)</span><select id="iK"><option value="">—</option>${keys.map(k => `<option ${k.name === h.key ? "selected" : ""}>${esc(k.name)}</option>`).join("")}</select></label>
      ${keys.length ? "" : '<div class="dim small">В сейфе нет ключей: добавьте запись типа ssh и вставьте приватный ключ.</div>'}
      <label class="field"><span>Через сервер (если напрямую до него не достучаться)</span><select id="iV"><option value="">напрямую</option>${inf.hosts.filter(x => !x.local && x.id !== h.id).map(x => `<option value="${esc(x.id)}" ${x.id === h.via ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select></label>
      <label class="field"><span>Описание</span><input id="iD" value="${esc(h.description || "")}"></label>
      <div class="row" style="justify-content:flex-end"><button class="btn ghost" onclick="closeDialog()">Отмена</button><button class="btn primary" id="iOk">Сохранить</button></div>`);
    $("#iOk").onclick = async () => {
      try { await api(`/api/infra/hosts/${h.id || "h" + Date.now().toString(36)}`, {method: "PUT", body: {name: $("#iN").value, host: $("#iH").value, port: +$("#iP").value || 22, user: $("#iU").value, key: $("#iK").value, via: $("#iV").value, description: $("#iD").value}}); closeDialog(); infraPage(); }
      catch (e) { toast(e.message); }
    };
  };
  $("#iAdd").onclick = () => edit();
  $("#iTh").onclick = () => {
    dialog(`<h3>Пороги тревог</h3><div class="grid2"><label class="field"><span>Диск, %</span><input id="tD" type="number" value="${th.disk}"></label><label class="field"><span>Память, %</span><input id="tM" type="number" value="${th.mem}"></label>
      <label class="field"><span>Температура GPU, °C</span><input id="tG" type="number" value="${th.gpuTemp}"></label><label class="field"><span>Опрос, раз в N секунд</span><input id="tI" type="number" value="${inf.interval}"></label></div>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="tL" ${inf.local ? "checked" : ""}> Следить и за сервером, где работает Mevin</label>
      <div class="dim small">Контейнер, который работал и остановился, и упавшая служба systemd тоже дают тревогу. Сервер, не ответивший 3 раза подряд, считается недоступным.</div>
      <div class="row" style="justify-content:flex-end"><button class="btn ghost" onclick="closeDialog()">Отмена</button><button class="btn primary" id="tOk">Сохранить</button></div>`);
    $("#tOk").onclick = async () => { S.settings = await api("/api/settings", {method: "PUT", body: {infraAlerts: {disk: +$("#tD").value || 95, mem: +$("#tM").value || 95, gpuTemp: +$("#tG").value || 85}, infraInterval: Math.max(15, +$("#tI").value || 60), infraLocal: $("#tL").checked}}).catch(e => (toast(e.message), S.settings)); closeDialog(); infraPage(); };
  };
  $$("[data-iedit]").forEach(b => b.onclick = () => edit(inf.hosts.find(h => h.id === b.dataset.iedit)));
  $$("[data-idel]").forEach(b => b.onclick = async () => { if (confirm("Убрать сервер из инфраструктуры? Ключ в сейфе останется.")) { await api(`/api/infra/hosts/${b.dataset.idel}`, {method: "DELETE"}); infraPage(); } });
  $$("[data-icheck]").forEach(b => b.onclick = async () => { b.disabled = true; await api(`/api/infra/hosts/${b.dataset.icheck}/check`, {method: "POST"}).catch(e => toast(e.message)); infraPage(); });
  $$("[data-ihist]").forEach(b => b.onclick = async () => {
    const box = b.closest(".ihost").querySelector(".ihistory");
    if (!box.classList.toggle("hidden")) {
      const pts = (await api(`/api/infra/hosts/${b.dataset.ihist}/history`).catch(() => [])).filter(p => !p.error);
      const ser = f => pts.map(p => ({x: p.ts, y: f(p)}));
      const lines = [["Процессор, %", "var(--accent)", cpuPct, 100], ["Память, %", "var(--warn)", p => p.mem && p.mem.total ? 100 * (p.mem.total - p.mem.avail) / p.mem.total : null, 100],
        ["Диск (самый полный), %", "var(--accent2)", p => (p.disks || []).length ? Math.max(...p.disks.map(x => 100 * x.used / x.total)) : null, 100]];
      if (pts.some(p => (p.gpus || []).length)) lines.push(["GPU, °C", "var(--err)", p => (p.gpus || []).length ? Math.max(...p.gpus.map(g => g.temp ?? 0)) : null, 100], ["GPU, МГц", "var(--ok)", p => (p.gpus || []).length ? Math.min(...p.gpus.map(g => g.clock ?? 0)) : null, 0]);
      box.innerHTML = lines.map(([n, c, f, max]) => { const v = ser(f).filter(p => p.y != null), last = v.length ? v[v.length - 1].y : null; return `<div class="ispark"><div class="dim small">${n}${last != null ? ": " + last.toFixed(0) : ""}</div>${spark(v, c, max)}</div>`; }).join("") || '<span class="dim small">Истории пока нет</span>';
    }
  });
  const tick = () => {
    if (location.hash.slice(1) !== "infra") return;
    if ($(".ihistory:not(.hidden)") || !$("#dialog").classList.contains("hidden") || S.infraDrag || S.infraSaving || document.activeElement?.closest("#mI")) S.infraT = setTimeout(tick, 5000);
    else infraPage();
  };
  clearTimeout(S.infraT); S.infraT = setTimeout(tick, 20000);
}
// ---------- bots & inbox ----------
const KIND = {decision: ["Решение", "alt_route"], review_pr: ["Ревью PR", "rate_review"], merge_pr: ["Мёрж PR", "merge"], permission: ["Доступ", "verified_user"], report: ["Отчёт", "summarize"], fyi: ["К сведению", "info"]};
async function inboxPage() {
  const [items, {bots}] = await Promise.all([pageData("/api/inbox"), pageData("/api/bots")]);
  const bn = id => bots.find(b => b.id === id)?.name || "Mevin";
  page("Нужно вам", "Решения, ревью, запросы доступа и отчёты ботов. Ответ уходит боту сообщением в его чат.",
    items.map(i => `<div class="card"><div class="row"><span class="badge">${icon(KIND[i.kind]?.[1] || "info")}${KIND[i.kind]?.[0] || i.kind}</span><div class="grow" style="font-weight:600">${esc(i.title)}</div><span class="dim small">${esc(bn(i.bot))} · ${ago(i.created_at)}</span></div>
      ${i.text ? `<div class="md small">${md(i.text)}</div>` : ""}${i.url ? `<div class="small"><a href="${esc(i.url)}" target="_blank">${esc(i.url)}</a></div>` : ""}
      <div class="row" style="flex-wrap:wrap;margin-top:8px">${(i.options || []).map(o => `<button class="btn sm ${o === i.recommended ? "primary" : ""}" data-ans="${esc(i.id)}" data-v="${esc(o)}">${esc(o)}${o === i.recommended ? " · рекомендую" : ""}</button>`).join("")}
        <input class="grow" data-txt="${esc(i.id)}" placeholder="Ответить текстом…" style="min-width:160px"><button class="ib" data-send="${esc(i.id)}" title="Отправить">${icon("send")}</button>
        ${i.chat_id ? `<button class="ib" data-go="s/${esc(i.chat_id)}" title="Открыть чат">${icon("forum")}</button>` : ""}<button class="ib" data-snz="${esc(i.id)}" title="Отложить на 4 ч">${icon("snooze")}</button><button class="ib" data-dis="${esc(i.id)}" title="Скрыть">${icon("close")}</button></div></div>`).join("")
    || '<div class="empty">Ничего не ждёт вашего решения</div>',
    items.length ? `<button class="btn sm ghost" id="inboxClear">${icon("delete_sweep")}Очистить всё</button>` : "");
  if (items.length) $("#inboxClear").onclick = async e => {
    if (!confirm(`Скрыть все пункты (${items.length})?`)) return;
    e.currentTarget.disabled = true;
    await Promise.all(items.map(i => api(`/api/inbox/${i.id}/dismiss`, {method: "POST"}))).catch(x => toast(x.message));
    await refreshChats(); inboxPage(); renderSide(true);
  };
  const answer = async (id, v) => { if (!v.trim()) return; await api(`/api/inbox/${id}/answer`, {method: "POST", body: {answer: v}}).catch(e => toast(e.message)); toast("Отправлено"); await refreshChats(); inboxPage(); renderSide(true); };
  $$("[data-ans]").forEach(b => b.onclick = () => answer(b.dataset.ans, b.dataset.v));
  $$("[data-send]").forEach(b => b.onclick = () => answer(b.dataset.send, $(`[data-txt="${b.dataset.send}"]`).value));
  $$("[data-txt]").forEach(i => i.onkeydown = e => { if (e.key === "Enter") answer(i.dataset.txt, i.value); });
  $$("[data-snz]").forEach(b => b.onclick = async () => { await api(`/api/inbox/${b.dataset.snz}/snooze`, {method: "POST", body: {hours: 4}}); inboxPage(); });
  $$("[data-dis]").forEach(b => b.onclick = async () => { await api(`/api/inbox/${b.dataset.dis}/dismiss`, {method: "POST"}); inboxPage(); });
}
async function botsPage() {
  const {bots, templates} = await pageData("/api/bots");
  page("Боты", "Постоянные агенты, которые владеют своим участком работы: свой чат, инструкции, память, секреты и MCP. Задачи ведут в дочерних сессиях, работают по расписанию.",
    bots.map(b => `<div class="card row">${icon(b.avatar || "smart_toy")}<div class="grow"><div style="font-weight:600">${esc(b.name)}${b.inbox ? ` <span class="badge waiting">${b.inbox} ждут вас</span>` : ""}</div><div class="muted small ell">${esc(b.description || (b.role || "").split("\n")[0])}</div>
      <div class="dim small">${b.model ? esc(b.model.split("|").pop()) : "модель по умолчанию"} · автоматизаций: ${b.tasks.filter(t => t.enabled).length}/${b.tasks.length}</div></div>
      <button class="btn sm" data-go="s/${esc(b.chatId)}">${icon("forum")}Чат</button><button class="ib" data-go="bot/${esc(b.id)}">${icon("tune")}</button></div>`).join("") || guide("smart_toy", "Ботов пока нет", "Бот — постоянный агент со своим чатом, памятью и доступами.", ["Создайте бота из шаблона или с нуля.", "Опишите в настройках, за что он отвечает.", "По желанию подключите Telegram и выдайте секреты."], "Создать бота", "bNew"),
    `<button class="btn sm primary" id="bNew">${icon("add")}Новый бот</button>`);
  $("#bNew").onclick = () => newBotDialog(templates);
}
function newBotDialog(templates) {
  dialog(`<h3>Новый бот</h3><div class="muted small">Шаблон даёт только инструкции. Память, секреты и подключения у каждого бота свои.</div>
    ${[{id: "", name: "С нуля", icon: "add", description: "Пустые инструкции"}, ...templates].map(t => `<div class="card row" data-tpl="${esc(t.id)}" style="cursor:pointer">${icon(t.icon)}<div class="grow"><div style="font-weight:600">${esc(t.name)}</div><div class="muted small">${esc(t.description)}</div></div></div>`).join("")}
    <label class="field"><span>Имя (необязательно)</span><input id="bN"></label><div class="row" style="justify-content:flex-end"><button class="btn ghost" onclick="closeDialog()">Отмена</button></div>`);
  $$("[data-tpl]").forEach(e => e.onclick = async () => {
    const name = $("#dialogBody #bN").value.trim() || (e.dataset.tpl ? "" : prompt("Имя бота") || "");
    try { const b = await api("/api/bots", {method: "POST", body: {template: e.dataset.tpl, name}}); closeDialog(); await refreshChats(); go("bot/" + b.id); } catch (x) { toast(x.message); }
  });
}
async function botEdit(id) {
  const [{bots}, vs, mcp, mem, groups, soc, inf] = await Promise.all([pageData("/api/bots"), pageData("/api/vault"), pageData("/api/mcp").catch(() => []), pageData(`/api/bots/${id}/memory`).catch(() => ({content: ""})), loadModels(), pageData("/api/socials").catch(() => ({slack: false, status: {}})), pageData("/api/infra").catch(() => ({hosts: []}))]);
  const b = bots.find(x => x.id === id); if (!b) return go("bots");
  const chk = (cls, list, on) => list.map(x => { const [v, t] = Array.isArray(x) ? x : [x, x]; return `<label class="row small" style="gap:6px"><input type="checkbox" class="${cls}" value="${esc(v)}" ${on.includes(v) ? "checked" : ""}>${esc(t)}</label>`; }).join("") || '<span class="dim small">нет</span>';
  const models = groups.flatMap(g => g.models.map(m => [m, `${g.name} / ${g.id ? m.slice(g.id.length + 1) : m}`]));
  if (b.model && !models.some(([m]) => m === b.model)) models.unshift([b.model, b.model.replace("|", " / ")]);
  const so = b.socials || {}, tg = so.telegram || {}, sl = so.slack || {}, st = soc.status[id] || {};
  const vsel = (sid, cur) => `<select id="${sid}"><option value="">не выбран</option>${vs.map(v => `<option value="${esc(v.name)}" ${v.name === cur ? "selected" : ""}>${esc(v.name)}</option>`).join("")}</select>`;
  let tokenName = tg.token;
  const badge = (p, on) => { const t = st[p]; return `<span class="badge ${!t ? "" : t.startsWith("работает") ? "working" : t.startsWith("ошибка") || t.startsWith("нет") ? "error" : "waiting"}">${esc(t || (on ? "подключается…" : "не подключён"))}</span>`; };
  const socialsHtml = `<div class="card social"><div class="row">${icon("send")}<b class="grow">Telegram</b>${badge("telegram", tg.token)}</div>
    ${tg.token ? '<div class="dim small">Пишите боту в личку или упоминайте его в группе.</div>' : `<ol class="steps"><li>Откройте <a href="https://t.me/BotFather" target="_blank" rel="noopener">@BotFather</a>, отправьте /newbot и скопируйте токен.</li><li>Вставьте токен ниже: он сохранится в «Сейфе».</li><li>Укажите свой id и нажмите «Подключить». Не знаете id — напишите боту, он пришлёт его в ответ.</li></ol>`}
    <div class="grid2"><label class="field"><span>${tg.token ? "Новый токен (если нужно заменить)" : "Токен от BotFather"}</span><input id="bTgNew" type="password" autocomplete="off" placeholder="123456:AA…"></label>
      <label class="field"><span>Или токен из сейфа</span>${vsel("bTgT", tg.token)}</label></div>
    <label class="field"><span>Кто может писать боту: id через пробел</span><input id="bTgA" value="${esc(tg.allowed || "")}" placeholder="123456789"></label>
    <div class="row"><button class="btn sm primary" id="bTgGo">${tg.token ? "Сохранить" : "Подключить"}</button></div></div>
  <details class="card social" ${sl.botToken ? "open" : ""}><summary class="row">${icon("tag")}<b class="grow">Slack</b>${badge("slack", sl.botToken)}</summary>
    ${soc.slack ? "" : '<div class="dim small">Для Slack нужен модуль: pip install "mevin[socials]"</div>'}
    <div class="grid2"><label class="field"><span>Токен бота xoxb- из сейфа</span>${vsel("bSlB", sl.botToken)}</label>
      <label class="field"><span>Токен приложения xapp- из сейфа</span>${vsel("bSlA", sl.appToken)}</label></div>
    <label class="field"><span>Кто может писать боту: id (U…) через пробел</span><input id="bSlU" value="${esc(sl.allowed || "")}"></label></details>
  <details class="card social" ${so.channels?.length ? "open" : ""}><summary class="row">${icon("campaign")}<b class="grow">Каналы и отчёты</b></summary>
    <div class="dim small">Куда бот может публиковать сообщения и присылать итоги автоматизаций.</div>
    <label class="field"><span>Каналы: по строке «имя telegram|slack id»</span><textarea id="bCh" style="min-height:70px" placeholder="новости telegram -1001234567890&#10;релизы slack C0123456">${esc((so.channels || []).map(c => `${c.name} ${c.platform} ${c.id}`).join("\n"))}</textarea></label>
    <label class="field"><span>Канал для итогов (имя из списка)</span><input id="bRep" value="${esc(so.report || "")}"></label></details>`;
  page(b.name, "", `<div class="grid2"><label class="field"><span>Имя</span><input id="bN" value="${esc(b.name)}"></label>
      <label class="field"><span>Модель</span><select id="bM"><option value="">по умолчанию</option>${models.map(([m, label]) => `<option value="${esc(m)}" ${m === b.model ? "selected" : ""}>${esc(label)}</option>`).join("")}</select></label></div>
    <label class="field"><span>Описание</span><input id="bD" value="${esc(b.description || "")}"></label>
    <label class="field"><span>Инструкции (бот читает их в начале каждой сессии)</span><textarea id="bI" style="min-height:220px">${esc(b.role || "")}</textarea></label>
    <div class="grid2"><div class="field"><span>Секреты из сейфа, доступные боту</span>${chk("bS", vs.map(v => v.name), b.secrets || [])}</div>
      <div class="field"><span>MCP-серверы бота</span>${chk("bC", (mcp || []).map(m => m.name), b.mcp || [])}</div></div>
    ${infraOn() ? `<div class="field"><span>Серверы из «Инфраструктуры»: бот видит их состояние и подключается по SSH, не видя ключа</span>${chk("bH", inf.hosts.filter(h => !h.local).map(h => [h.id, h.name]), b.infra || [])}</div>` : ""}
    ${socialsHtml}
    <label class="field"><span>Память бота (пишет сам бот, общая для всех его сессий)</span><textarea id="bMem" style="min-height:140px">${esc(mem.content || "")}</textarea></label>
    <div class="field"><span>Автоматизации</span>${b.tasks.map(t => `<div class="row small"><span class="dot ${t.enabled ? "done" : ""}"></span><span class="grow">${esc(t.title)} <span class="mono dim">${esc(t.schedule)}</span></span><button class="btn sm" data-tog="${esc(t.id)}" data-on="${t.enabled ? 1 : 0}">${t.enabled ? "Выключить" : "Включить"}</button><button class="ib" data-go="s/${esc(t.chat_id)}">${icon("forum")}</button></div>`).join("") || '<span class="dim small">Нет. Попросите бота в его чате: «каждый день в 9 проверяй…» — он создаст автоматизацию и попросит подтверждение.</span>'}</div>
    <div class="row"><button class="btn primary" id="bSave">Сохранить</button><button class="btn" data-go="s/${esc(b.chatId)}">${icon("forum")}Чат бота</button><button class="btn" id="bShare">${icon("share")}Шаблон</button><span class="grow"></span><button class="btn danger" id="bDel">Удалить</button></div>`);
  $("#bSave").onclick = async () => {
    try {
      const fresh = $("#bTgNew").value.trim();
      if (fresh) {
        const base = `Telegram · ${$("#bN").value.trim()}`.slice(0, 74), taken = n => vs.find(v => (v.name || "").trim().toLowerCase() === n.toLowerCase());
        const mine = n => n === tokenName && !bots.some(x => x.id !== id && x.socials?.telegram?.token === n);
        let name = base;
        for (let i = 2; taken(name) && !mine(name); i++) name = `${base} ${i}`;
        const eid = taken(name)?.id || "tg" + Date.now().toString(36);
        await api(`/api/vault/${eid}`, {method: "PUT", body: {name, kind: "token", secret: fresh}});
        $("#bTgT").add(new Option(name, name, false, true));
        if (!vs.some(v => v.id === eid)) vs.push({id: eid, name});
        tokenName = name;
        $("#bTgNew").value = "";
      }
      await api(`/api/bots/${id}`, {method: "PUT", body: {name: $("#bN").value, model: $("#bM").value, description: $("#bD").value, role: $("#bI").value,
        secrets: $$(".bS:checked").map(e => e.value), ...(infraOn() ? {infra: $$(".bH:checked").map(e => e.value)} : {}), mcp: $$(".bC:checked").map(e => e.value),
        socials: {telegram: {token: $("#bTgT").value, allowed: $("#bTgA").value}, slack: {botToken: $("#bSlB").value, appToken: $("#bSlA").value, allowed: $("#bSlU").value},
          report: $("#bRep").value.trim(), channels: $("#bCh").value.split("\n").map(l => l.trim().split(/\s+/)).filter(x => x.length >= 3).map(([name, platform, cid]) => ({name, platform: platform.toLowerCase(), id: cid}))}}});
      if ($("#bMem").value !== (mem.content || "")) await api(`/api/bots/${id}/memory`, {method: "PUT", body: {content: $("#bMem").value}});
      toast("Сохранено"); botEdit(id);
    } catch (e) { toast(e.message); }
  };
  $("#bTgGo").onclick = () => $("#bSave").click();
  $$("[data-tog]").forEach(x => x.onclick = async () => { await api(`/api/tasks/${x.dataset.tog}`, {method: "PUT", body: {enabled: x.dataset.on !== "1"}}); botEdit(id); });
  $("#bShare").onclick = async () => { const t = await api(`/api/bots/${id}/template`); await navigator.clipboard?.writeText(JSON.stringify(t, null, 2)).catch(() => {}); toast("Шаблон (только инструкции) скопирован"); };
  $("#bDel").onclick = async () => { if (confirm("Удалить бота? Его чаты останутся, автоматизации выключатся.")) { await api(`/api/bots/${id}`, {method: "DELETE"}); go("bots"); } };
}
const SET_ICONS = {"Основная модель": "tune", "Интерфейс и разделы": "dashboard", "Управление контекстом": "compress", "Помощь слабой модели": "support", "Inference Controller (бета)": "speed", "Устройства": "devices", "Кэширование и производительность": "bolt", "Безопасность": "shield", "Проверки и уроки": "fact_check", "Провайдеры моделей": "dns", "Расход токенов": "bar_chart"};
// Плитки разделов сверху: открыт только выбранный, выбор запоминается в localStorage
function settingsBlocks() {
  const cards = $$(".pagein > .card").filter(c => c.querySelector(":scope > h3"));
  if (!cards.length) return;
  const nav = document.createElement("div");
  nav.className = "blknav";
  const blocks = cards.map(card => {
    const title = card.querySelector(":scope > h3").textContent.replace(/ за \d+ дн\.$/, "").trim(), tile = document.createElement("button");
    tile.type = "button";
    tile.className = "blktile";
    tile.innerHTML = `${icon(SET_ICONS[title] || "settings")}<span>${esc(title)}</span>`;
    tile.onclick = () => { show(localStorage.setSec = title); card.scrollIntoView({behavior: "smooth", block: "nearest"}); };
    nav.appendChild(tile);
    return {title, card, tile};
  });
  const show = title => {
    const open = blocks.find(b => b.title === title) || blocks[0];
    blocks.forEach(b => {
      b.card.classList.toggle("hidden", b !== open);
      b.tile.classList.toggle("on", b === open);
      b.tile.setAttribute("aria-pressed", b === open);
    });
  };
  cards[0].before(nav);
  show(localStorage.setSec);
}

async function settingsPage() {
  const [s, models, usage] = await Promise.all([pageData("/api/settings"), pageData("/api/llm/models").catch(() => ({})), pageData("/api/usage").catch(() => ({}))]);
  const ml = (models.groups ? models.groups.flatMap(g => g.models || []) : (models.models || models.data || [])).map(m => m.id || m.name || m).filter(x => typeof x === "string");
  const rvm = (models.groups || []).flatMap(g => (g.models || []).map(m => [m, `${g.name} / ${g.id ? m.slice(g.id.length + 1) : m}`]));
  if (s.reviewModel && !rvm.some(([m]) => m === s.reviewModel)) rvm.unshift([s.reviewModel, s.reviewModel.replace("|", " / ")]);
  page("Настройки", `Основные параметры.${S.me?.classic ? ` Остальное (MCP, агенты) — в <a href="${esc(S.me.classic)}" target="_blank">классическом интерфейсе</a>; данные общие.` : ""} <a href="#welcome">Мастер первой настройки</a>`,
    `<div class="card"><h3 style="margin:0 0 8px;font-size:14px">Основная модель</h3><div class="grid2"><label class="field"><span>Модель</span><input id="sM" list="mlist" value="${esc(s.model)}"><datalist id="mlist">${ml.map(m => `<option value="${esc(m)}">`).join("")}</datalist></label>
      <label class="field"><span>Модель для Review</span><select id="sRv"><option value="">Основная модель</option>${rvm.map(([m, label]) => `<option value="${esc(m)}" ${m === s.reviewModel ? "selected" : ""}>${esc(label)}</option>`).join("")}</select></label>
      <label class="field"><span>Бюджет истории (символов, если окно модели неизвестно или авто выключено)</span><input id="sC" type="number" value="${s.contextChars}"></label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sCa" ${s.contextAuto !== false ? "checked" : ""}> Бюджет по модели: 85% её окна контекста</label>
      <label class="field"><span>Максимум шагов за ход</span><input id="sSt" type="number" value="${s.maxSteps}"></label><label class="field"><span>Имя агента</span><input id="sN" value="${esc(s.agentName)}"></label>
      <label class="field"><span>Машина: память на команду, МБ</span><input id="vM" type="number" value="${(s.vmLimits || {}).memMb || 3072}"></label><label class="field"><span>Машина: диск, ГБ</span><input id="vD" type="number" value="${(s.vmLimits || {}).diskGb || 6}"></label>
      <label class="field"><span>Машина: процессов</span><input id="vP" type="number" value="${(s.vmLimits || {}).procs || 1024}"></label></div>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sT" ${s.sessionTools !== false ? "checked" : ""}> Инструменты v2: ожидание, wait, план, терминалы, git, плейбуки</label></div>
    <div class="card"><h3 style="margin:0 0 8px;font-size:14px">Интерфейс и разделы</h3>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sBs" ${s.botsSection !== false ? "checked" : ""}> Раздел «Mevin Bots» в боковой панели: боты и их диалоги отдельно от сессий</label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sIs" ${s.infraSection !== false ? "checked" : ""}> Раздел «Инфраструктура»: серверы, их метрики и тревоги, доступ ботов к серверам</label>
      <label class="field"><span>Публичный адрес для сайтов агента (site_publish)</span><input id="sPu" value="${esc(s.publicUrl || "")}" placeholder="https://devin.sf-family.ru"></label></div>
    <div class="card"><h3 style="margin:0 0 8px;font-size:14px">Управление контекстом</h3>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sA" ${s.autoCompress ? "checked" : ""}> Авто-сжатие контекста</label>
      <div class="grid2">
      <label class="field"><span>Начало сжатия истории, токенов (0 — по бюджету)</span><input id="sCs" type="number" value="${s.compressStartTok || 0}"></label>
      <label class="field"><span>Принудительное сжатие, токенов</span><input id="sCf" type="number" value="${s.compressForceTok || 0}"></label>
      <label class="field"><span>Резерв под ответ, токенов (0 — автоматически)</span><input id="sCr2" type="number" value="${s.answerReserveTok || 0}"></label>
      <label class="field"><span>Хвост без сжатия, токенов (0 — автоматически)</span><input id="sCt" type="number" value="${s.compressTailTok || 0}"></label>
      <label class="field"><span>Сегмент иерархии, токенов (0 — автоматически)</span><input id="sCg" type="number" value="${s.compressSegTok || 0}"></label>
      <label class="field"><span>Окно контекста модели, токенов (для строки метрик)</span><input id="sCw" type="number" value="${s.contextWindowTok || 32768}"></label></div>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sAc" ${s.adaptiveCompress ? "checked" : ""}> Адаптивные пороги: мерять по истории, а не по всему промпту</label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sPt" ${s.pinTask ? "checked" : ""}> Закреплять исходное задание: дословная копия всегда в контексте после сжатия</label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sSpt" ${s.slimPrefixTools ? "checked" : ""}> Компактный набор инструментов в префиксе (кэш модели)</label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sSr" ${s.slimRules ? "checked" : ""}> Сокращённые правила и память в системном промпте</label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sKb" ${s.kbIndexOnly ? "checked" : ""}> Знания — только индекс, содержимое по запросу (kb_read)</label>
      <div class="dim small">Пороги в токенах меряются по истории (при адаптивных) или по полному промпту. При сжатии задание, решения, пути, ошибки и числа сохраняются в конспекте.</div></div>
    <div class="card"><h3 style="margin:0 0 8px;font-size:14px">Помощь слабой модели</h3>
      <label class="field"><span>Модель-планировщик и критик (пусто — основная модель; например qwen3-coder:30b)</span><input id="sPl" list="mlist" value="${esc(s.plannerModel || "")}"></label>
      <label class="field"><span>Запасная модель, если основная недоступна (любой провайдер; пусто — без запасной)</span><input id="sFb" list="mlist" value="${esc(s.fallbackModel || "")}"></label>
      <label class="field"><span>Модель для изображений, если модель чата их не видит: она опишет картинку текстом (пусто — без описания)</span><input id="sVm" list="mlist" value="${esc(s.visionModel || "")}"></label>
      <label class="field"><span>Режим по умолчанию для новых чатов</span><select id="sDm">${Object.entries(MODES).map(([k, m]) => `<option value="${k}" ${(s.defaultMode || "normal") === k ? "selected" : ""}>${m[0]}</option>`).join("")}</select></label>
      <label class="field"><span>Модель для режима «Максимум» (пусто — текущая модель чата)</span><input id="sUl" list="mlist" value="${esc(s.ultraModel || "")}"></label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sDr" ${s.diffReview !== false ? "checked" : ""}> Ревью диффа планировщиком перед git commit</label>
    </div>
    <div class="card"><h3 style="margin:0 0 8px;font-size:14px">Inference Controller (бета)</h3>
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
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sSh" ${s.skillHints !== false ? "checked" : ""}> Подсказывать агенту подходящие навыки (только названия, загрузка через skill_load)</label></div>
    <div class="card"><h3 style="margin:0 0 8px;font-size:14px">Устройства</h3>
      <div class="field"><span>Компьютеры: агент выполняет команды на ваших ПК и серверах (mevin_pc.py, нужен Python 3), а их папка workspace синхронизируется с /workspace в машине Mevin в обе стороны</span><div id="pcList" class="dim small">Загружаю…</div>
        <div class="row" style="flex-wrap:wrap"><input id="pcN" placeholder="Имя компьютера" style="max-width:180px"><input id="pcF" placeholder="Папка в /workspace (пусто — вся)" style="max-width:240px"><label class="row small" style="gap:6px"><input type="checkbox" id="pcS" checked>синхронизировать</label><button class="btn" id="sPc" type="button">Подключить компьютер</button></div><pre id="sPcCmd" style="white-space:pre-wrap;font-size:12px"></pre></div>
      <div class="field"><span>Телефоны: приложение Mevin подключается по QR-коду, чаты, задачи и папки синхронизируются с панелью</span><div id="devList" class="dim small">Загружаю…</div>
        <div class="row"><button class="btn" id="sPair" type="button">${icon("qr_code_2")}Подключить телефон</button></div></div>
      <label class="field"><span>Telegram: id пользователей, которым можно писать боту (через пробел). Токен бота — запись «telegram» в сейфе</span><input id="sTg" value="${esc(s.telegramAllowed || "")}"></label>
      <label class="field"><span>Команды «/» — по одной в строке: /имя = текст ({args} — что написано после команды)</span><textarea id="sMac" style="min-height:90px;font-family:var(--mono);font-size:12.5px">${esc((s.macros || []).map(m => `/${m.name.replace(/^\//, "")} = ${m.text.replace(/\n/g, "\\n")}`).join("\n"))}</textarea></label>
      <label class="field"><span>Возможности моделей вручную — по одной в строке: модель = thinking, tools, vision, search, audio</span><textarea id="sCaps" style="min-height:60px;font-family:var(--mono);font-size:12.5px">${esc(Object.entries(s.modelCaps || {}).map(([k, v]) => `${k} = ${v.join(", ")}`).join("\n"))}</textarea></label>
    </div>
    <div class="card"><h3 style="margin:0 0 8px;font-size:14px">Кэширование и производительность</h3>
      <label class="field"><span>Бюджет памяти и знаний в промпте (символов на файл)</span><input id="sMem" type="number" value="${s.memoryChars || 6000}"></label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sTs" ${s.toolSelect !== false ? "checked" : ""}> Отбирать инструменты под шаг (меньше путаницы)</label>
    </div>
    <div class="card"><h3 style="margin:0 0 8px;font-size:14px">Безопасность</h3>
      <label class="field"><span>Уровень безопасности</span><select id="sSec"><option value="standard">Обычный</option><option value="strict" ${s.securityLevel === "strict" ? "selected" : ""}>Усиленный: без команд вне VM, любая SSH-команда и чужие секреты только с подтверждением/по назначению, список сейфа только в панели</option><option value="maximum" ${s.securityLevel === "maximum" ? "selected" : ""}>Максимальный: как усиленный, плюс каждый вызов инструмента проверяет Policy Engine — установка навыков, запись по SSH и секреты в командах только с подтверждением, пароли только по HTTPS, модели, MCP и подтверждения только из панели, журнал решений</option></select></label>
      ${s.securityLevel === "maximum" ? `<button class="btn sm" id="sPol" style="margin:4px 0 8px">${icon("policy")}Журнал политики</button>` : ""}
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sHs" ${s.hostShell ? "checked" : ""} ${(s.securityLevel || "standard") !== "standard" ? "disabled" : ""}> Команды на сервере вне VM без подтверждения (агент получит доступ к данным Mevin; без этого каждая такая команда ждёт вашего «Выполнить»)</label>
    </div>
    <div class="card"><h3 style="margin:0 0 8px;font-size:14px">Проверки и уроки</h3>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sCr" ${s.critic !== false ? "checked" : ""}> Критик перед «готово»: сверка с требованиями задачи</label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sAt" ${s.autoTest !== false ? "checked" : ""}> Автопроверка после правок: синтаксис и тесты проекта</label>
      <label class="row small" style="margin:8px 0"><input type="checkbox" id="sLe" ${s.lessons !== false ? "checked" : ""}> Уроки после задач (lessons.md) и подсказки из них в похожих задачах</label>
      <label class="field"><span>Максимум символов результата инструмента</span><input id="sTo" type="number" value="${s.toolOutputChars || 12000}"></label>
    </div>
    <div class="card"><h3 style="margin:0 0 8px;font-size:14px">Провайдеры моделей</h3>
      <div class="muted small">Основной сервер — поле «Модель» в разделе «Основная модель». Здесь можно добавить OpenAI, Gemini, Anthropic или любой OpenAI-совместимый сервер; их модели появятся в выборе модели в чате.</div>
      <label class="field"><span>Прокси для основного сервера (http://… или socks5://user:pass@host:port, пусто — напрямую)</span><input id="sPx" value="${esc(s.proxy || "")}"></label>
      <div id="provList"></div><button class="btn ghost" id="pAdd">${icon("add")}Добавить провайдера</button></div>
    ${usageCard(usage)}
      <div style="margin-top:14px"><button class="btn primary" id="sS">Сохранить</button></div>`);
  settingsBlocks();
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
  $("#sS").onclick = async () => { await api("/api/settings/security", {method: "PUT", body: {level: $("#sSec").value, hostShell: $("#sHs").checked}}).catch(e => toast(e.message)); S.settings = await api("/api/settings", {method: "PUT", body: {...s, model: $("#sM").value.trim(), contextChars: +$("#sC").value || 60000, vmLimits: {...(s.vmLimits || {}), memMb: +$("#vM").value || 3072, diskGb: +$("#vD").value || 6, procs: +$("#vP").value || 1024}, maxSteps: +$("#sSt").value || 30, agentName: $("#sN").value.trim() || s.agentName, sessionTools: $("#sT").checked, contextAuto: $("#sCa").checked, autoCompress: $("#sA").checked,
    plannerModel: $("#sPl").value.trim(), reviewModel: $("#sRv").value, fallbackModel: $("#sFb").value.trim(), visionModel: $("#sVm").value.trim(), ultraModel: $("#sUl").value.trim(), defaultMode: $("#sDm").value, diffReview: $("#sDr").checked, skillHints: $("#sSh").checked, inferenceController: $("#sIc").checked, botsSection: $("#sBs").checked, infraSection: $("#sIs").checked, fastModel: $("#sFm").value.trim(),
    thinkLevels: $("#sTl").value.split(/[\s,;]+/).map(Number).filter(x => x > 0), thinkStart: +$("#sTst").value || 1024, thinkMin: +$("#sTmn").value || 256, thinkMax: +$("#sTm").value || 4096,
    compressStartTok: +$("#sCs").value || 0, compressForceTok: +$("#sCf").value || 0, answerReserveTok: +$("#sCr2").value || 0, compressTailTok: +$("#sCt").value || 0, compressSegTok: +$("#sCg").value || 0, contextWindowTok: +$("#sCw").value || 32768,
    adaptiveCompress: $("#sAc").checked, pinTask: $("#sPt").checked, slimPrefixTools: $("#sSpt").checked, slimRules: $("#sSr").checked, kbIndexOnly: $("#sKb").checked,
    thinkMaxSec: +$("#sTsec").value || 0, thinkHardSec: +$("#sThs").value || 0, thinkNoProgressSteps: +$("#sTnp").value || 5, thinkEscalateAfter: +$("#sTea").value || 2, thinkArchFiles: +$("#sTaf").value || 4,
    escalateModel: $("#sTem").value.trim(), thinkBudgetParam: $("#sTbp").value.trim(), publicUrl: $("#sPu").value.trim(),
    telegramAllowed: $("#sTg").value.trim(),
    macros: $("#sMac").value.split("\n").map(l => l.match(/^\s*\/?([\wа-яё-]+)\s*=\s*(.+)$/i)).filter(Boolean).map(m => ({name: m[1], text: m[2].replace(/\\n/g, "\n")})),
    modelCaps: Object.fromEntries($("#sCaps").value.split("\n").map(l => l.split("=")).filter(x => x.length === 2 && x[0].trim()).map(([k, v]) => [k.trim(), v.split(",").map(x => x.trim()).filter(Boolean)])), memoryChars: +$("#sMem").value || 6000, toolSelect: $("#sTs").checked, critic: $("#sCr").checked, autoTest: $("#sAt").checked, lessons: $("#sLe").checked, toolOutputChars: +$("#sTo").value || 12000, proxy: $("#sPx").value.trim(), providers: (pull(), provs.map(p => ({...p, name: p.name || TYPES[p.type]})))}}); S.models = null; toast("Сохранено"); await refreshChats(); renderSide(true); };
}

boot();
