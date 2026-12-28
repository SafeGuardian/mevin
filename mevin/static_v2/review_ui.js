// Review: GitHub pull requests with a model review, side-by-side diff, chat, comments and merge.
(() => {
const R = {repo: localStorage.rvRepo || "", pr: null, part: -1, tab: "info", chat: [], busy: ""};
const q = encodeURIComponent;
const SEV = {high: "высокая", medium: "средняя", low: "низкая"};
const KIND = {bug: "bug_report", security: "shield", note: "info"};
const OK = ["success", "neutral", "skipped"], PENDING = ["pending", "queued", "in_progress", "waiting"];
const viewedKey = f => `rv:${R.pr.repo}#${R.pr.number}:${R.pr.sha}:${f}`;
const open = () => location.hash.slice(1).split("/")[0] === "review";

window.reviewPage = async function () {
  const [, owner, name, number] = decodeURIComponent(location.hash.slice(1)).split("/");
  if (!number) return listPage();
  const want = `${owner}/${name}#${number}`;
  if (R.pr && `${R.pr.repo}#${R.pr.number}` === want) return draw();
  $("#main").innerHTML = `<div class="rvload">${icon("progress_activity", "rvsp")}Загружаю ${esc(want)}…</div>`;
  const hash = location.hash;
  try {
    const pr = await api(`/api/review/pr?repo=${q(owner + "/" + name)}&number=${q(number)}`);
    if (location.hash !== hash) return;
    Object.assign(R, {pr, part: pr.review ? 0 : -1, tab: "info", chat: [], busy: ""});
    draw();
  } catch (e) {
    if (location.hash === hash) $("#main").innerHTML = `<div class="rvload">${esc(e.message)} <button class="btn sm" data-go="review">К списку</button></div>`;
  }
};

function listPage() {
  R.pr = null;
  $("#main").innerHTML = `<div class="mhead">${menuButton()}<b>Review</b></div><div class="page"><div class="pagein">
    <div class="card"><div class="row"><input id="rvUrl" class="rvin grow" placeholder="Ссылка на PR: https://github.com/owner/repo/pull/1"><button class="btn primary" id="rvGo">Открыть</button></div>
      <div class="row" style="margin-top:8px"><input id="rvRepo" class="rvin grow" placeholder="Репозиторий owner/repo (пусто — PR с вашим участием)" value="${esc(R.repo)}"><button class="btn" id="rvList">${icon("refresh")}Показать открытые</button></div></div>
    <div id="rvPrs"></div></div></div>`;
  wireMenu();
  const openUrl = () => {
    const m = $("#rvUrl").value.trim().match(/^(?:https?:\/\/github\.com\/)?([\w.-]+\/[\w.-]+?)(?:\/pull\/|#)(\d+)(?:[\/?#].*)?$/);
    if (m) go(`review/${m[1]}/${m[2]}`); else toast("Нужна ссылка на PR или owner/repo#номер");
  };
  $("#rvGo").onclick = openUrl;
  $("#rvUrl").onkeydown = e => { if (e.key === "Enter") openUrl(); };
  const load = async () => {
    R.repo = localStorage.rvRepo = $("#rvRepo").value.trim();
    const box = $("#rvPrs");
    box.innerHTML = `<div class="rvload">${icon("progress_activity", "rvsp")}Загружаю…</div>`;
    try {
      const prs = await api(`/api/review/prs?repo=${q(R.repo)}`);
      box.innerHTML = prs.map(p => `<div class="card rvpr" data-go="review/${esc(p.repo)}/${p.number}"><b>${esc(p.title)}</b><div class="small dim">${esc(p.repo)}#${p.number} · ${esc(p.author)}${p.draft ? " · черновик" : ""}</div></div>`).join("")
        || `<div class="oempty">${icon("rate_review")}<b>Открытых PR нет</b><span class="muted small">Укажите репозиторий или вставьте ссылку на PR.</span></div>`;
    } catch (e) { box.innerHTML = `<div class="oempty">${icon("error")}<b>Не получилось</b><span class="muted small">${esc(e.message)}</span></div>`; }
  };
  $("#rvList").onclick = load;
  $("#rvRepo").onkeydown = e => { if (e.key === "Enter") load(); };
  load();
}

const menuButton = () => `<button class="ib menuonly" id="rvMenu">${icon("menu")}</button>`;
const wireMenu = () => { const b = $("#rvMenu"); if (b) b.onclick = () => { $("#side").classList.add("open"); $("#scrim").classList.remove("hidden"); }; };

// Unified patch → rows of [old number, old text, old class, new number, new text, new class].
function rows(patch) {
  const out = []; let a = 0, b = 0, del = [], add = [];
  const flush = () => {
    for (let i = 0; i < Math.max(del.length, add.length); i++) out.push([...(del[i] || ["", "", "none"]), ...(add[i] || ["", "", "none"])]);
    del = []; add = [];
  };
  for (const l of patch.split("\n")) {
    const h = l.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)/);
    if (h) { flush(); a = +h[1]; b = +h[2]; out.push(l); }
    else if (l[0] === "-") del.push([a++, l.slice(1), "del"]);
    else if (l[0] === "+") add.push([b++, l.slice(1), "add"]);
    else if (l[0] !== "\\") { flush(); out.push([a++, l.slice(1), "", b++, l.slice(1), ""]); }
  }
  flush();
  return out;
}

function fileBox(f) {
  const rv = R.pr.review, found = rv?.sha === R.pr.sha ? rv.findings.filter(x => x.path === f.path) : [];
  const notes = R.pr.comments.filter(c => c.path === f.path && c.line);
  const body = !f.patch ? `<div class="dim small" style="padding:10px">Текстового диффа нет (бинарный или слишком большой файл).</div>` :
    `<table class="rvdiff"><colgroup><col class="n"><col><col class="n"><col></colgroup>${rows(f.patch).map(r => {
      if (typeof r === "string") return `<tr class="hunk"><td colspan="4">${esc(r)}</td></tr>`;
      const [a, at, ac, b, bt, bc] = r;
      const extra = found.filter(x => x.line === b).map(x => `<div class="rvnote ${x.severity}">${icon(KIND[x.kind])}<div><b>${esc(x.title)}</b><div class="small">${esc(x.detail)}</div></div></div>`)
        .concat(notes.filter(c => c.line === (c.side === "LEFT" ? a : b)).map(c => `<div class="rvnote">${icon("chat_bubble")}<div><b>${esc(c.author)}</b><div class="small">${md(c.body)}</div></div></div>`)).join("");
      return `<tr><td class="n ${ac}">${a}</td><td class="c ${ac}">${esc(at)}</td><td class="n ${bc} ${b ? "pick" : ""}" ${b ? `data-line="${b}" title="Комментировать строку"` : ""}>${b}</td><td class="c ${bc}">${esc(bt)}</td></tr>`
        + (extra ? `<tr><td colspan="4">${extra}</td></tr>` : "");
    }).join("")}</table>`;
  const seen = localStorage[viewedKey(f.path)] === "1";
  return `<details class="rvfile" data-path="${esc(f.path)}" ${seen ? "" : "open"}><summary><span class="mono ell grow">${esc(f.path)}</span><span class="add">+${f.additions}</span><span class="del">−${f.deletions}</span>
    <label class="small dim"><input type="checkbox" data-seen="${esc(f.path)}" ${seen ? "checked" : ""}> Просмотрено</label></summary><div class="rvscroll">${body}</div></details>`;
}

const fileLine = f => `<div class="rvf" data-file="${esc(f.path)}"><span class="ell grow">${esc(f.path.split("/").pop())} <span class="dim">${esc(f.path.split("/").slice(0, -1).join("/"))}</span></span><span class="add">+${f.additions}</span><span class="del">−${f.deletions}</span></div>`;

function leftPane() {
  const {pr} = R, rv = pr.review;
  const groups = (rv?.groups || []).map((g, i) => `<div class="rvpart ${R.part === i ? "on" : ""}" data-part="${i}"><div class="row"><span class="rvnum">${i + 1}</span><b class="grow">${esc(g.title)}</b></div>
    ${pr.files.filter(f => g.files.includes(f.path)).map(fileLine).join("")}</div>`).join("");
  return `<div class="rvpart ${R.part < 0 ? "on" : ""}" data-part="-1"><b>Все файлы · ${pr.files.length}</b>${rv ? "" : pr.files.map(fileLine).join("")}</div>${groups}
    ${rv ? "" : `<div class="dim small" style="padding:8px">Запустите ревью — модель разложит дифф на части и объяснит их.</div>`}`;
}

function centerPane() {
  const {pr} = R, g = R.part >= 0 ? pr.review?.groups[R.part] : null;
  const files = g ? pr.files.filter(f => g.files.includes(f.path)) : pr.files;
  return (g ? `<div class="rvexp"><div class="dim small">Часть ${R.part + 1} из ${pr.review.groups.length}</div><h3>${esc(g.title)}</h3>${md(g.explanation)}</div>` : "") + files.map(fileBox).join("")
    + (pr.changedFiles > pr.files.length ? `<div class="dim small">Показаны первые ${pr.files.length} из ${pr.changedFiles} файлов.</div>` : "");
}

function infoTab() {
  const {pr} = R;
  const checks = pr.checks.map(c => `<div class="row small">${icon(OK.includes(c.state) ? "check_circle" : PENDING.includes(c.state) ? "schedule" : "cancel", OK.includes(c.state) ? "add" : PENDING.includes(c.state) ? "dim" : "del")}
    <span class="grow ell">${c.url.startsWith("https://") ? `<a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.name)}</a>` : esc(c.name)}</span><span class="dim">${esc(c.state)}</span></div>`).join("");
  return `<div class="rvsec"><b>Проверки</b>${checks || `<div class="dim small">${pr.checksUnavailable ? "Нет доступа к проверкам" : "Проверок нет"}</div>`}</div>
    <div class="rvsec"><b>Ревью людей</b>${pr.reviews.map(r => `<div class="small"><b>${esc(r.author)}</b> <span class="dim">${esc(r.state)}</span>${md(r.body)}</div>`).join("") || `<div class="dim small">Пока нет</div>`}</div>
    <div class="rvsec"><b>Описание</b><div class="small">${md(pr.body) || `<span class="dim">Пусто</span>`}</div></div>
    <div class="rvsec"><b>Обсуждение</b>${pr.comments.filter(c => !c.path || !c.line).map(c => `<div class="small"><b>${esc(c.author)}</b>${c.path ? ` <span class="dim">${esc(c.path)}${c.outdated ? " · устарел" : ""}</span>` : ""}${md(c.body)}</div>`).join("") || `<div class="dim small">Комментариев нет</div>`}
      <textarea id="rvCom" class="rvin" rows="2" placeholder="Комментарий в PR"></textarea><button class="btn sm" id="rvSend">Отправить</button></div>`;
}

function findingsTab() {
  const rv = R.pr.review;
  if (!rv) return `<div class="dim small" style="padding:8px">Нажмите «Запустить ревью».</div>`;
  return (rv.sha !== R.pr.sha ? `<div class="rvnote medium">${icon("update")}<div>Ревью сделано до новых коммитов — запустите заново.</div></div>` : "")
    + (rv.summary ? `<div class="rvsec small">${md(rv.summary)}</div>` : "")
    + (rv.skipped?.length ? `<div class="rvnote medium">${icon("warning")}<div class="small">Модель не видела: ${esc(rv.skipped.join(", "))}</div></div>` : "")
    + (rv.findings.map((f, i) => `<div class="rvnote ${f.severity}" data-find="${i}">${icon(KIND[f.kind])}<div class="grow"><b>${esc(f.title)}</b><div class="small dim">${SEV[f.severity]} · ${esc(f.path)}${f.line ? ":" + f.line : ""}</div><div class="small">${esc(f.detail)}</div></div></div>`).join("")
      || `<div class="dim small" style="padding:8px">Ошибок не найдено.</div>`);
}

function chatTab() {
  return `<div class="rvmsgs">${R.chat.map(m => `<div class="rvmsg ${m.role}">${m.role === "user" ? esc(m.content) : md(m.content)}</div>`).join("") || `<div class="dim small">Спросите об этом PR: что меняется, где риск, как проверить.</div>`}
    ${R.busy === "chat" ? `<div class="dim small">${icon("progress_activity", "rvsp")} Думаю…</div>` : ""}</div>
    <div class="row"><textarea id="rvAsk" class="rvin grow" rows="2" placeholder="Вопрос по PR"></textarea><button class="ib" id="rvAskGo" ${R.busy === "chat" ? "disabled" : ""}>${icon("send")}</button></div>`;
}

function draw(keep = true) {
  if (!open() || !R.pr) return;
  const {pr} = R, at = keep ? $(".rvcenter")?.scrollTop || 0 : 0, drafts = ["rvCom", "rvAsk"].map(id => [id, $("#" + id)?.value]);
  const n = pr.review?.findings.length;
  $("#main").innerHTML = `<div class="mhead rvhead">${menuButton()}<button class="ib" data-go="review" title="К списку PR">${icon("arrow_back")}</button>
      <div class="grow ell"><a href="${esc(pr.url)}" target="_blank" rel="noopener">${esc(pr.repo)}#${pr.number}</a> <b>${esc(pr.title)}</b>
        <span class="small dim">${esc(pr.author)} · ${esc(pr.head)} → ${esc(pr.base)} · ${pr.state === "open" ? (pr.draft ? "черновик" : "открыт") : pr.state === "merged" ? "слит" : "закрыт"} <span class="add">+${pr.additions}</span> <span class="del">−${pr.deletions}</span></span></div>
      <button class="ib" id="rvReload" title="Обновить">${icon("refresh")}</button>
      <button class="btn sm" id="rvRun" ${R.busy === "run" ? "disabled" : ""}>${icon(R.busy === "run" ? "progress_activity" : "play_arrow", R.busy === "run" ? "rvsp" : "")}${R.busy === "run" ? "Ревью идёт…" : "Запустить ревью"}</button>
      ${pr.state === "open" && !pr.draft ? `<button class="btn sm primary" id="rvMerge" ${pr.mergeable === false ? `disabled title="Есть конфликты"` : ""}>${icon("merge")}${pr.mergeable === false ? "Конфликты" : "Merge"}</button>` : ""}</div>
    <div class="rv"><div class="rvleft">${leftPane()}</div><div class="rvcenter">${centerPane()}</div>
      <div class="rvright"><div class="rvtabs">${[["info", "Инфо"], ["findings", `Замечания${n ? " · " + n : ""}`], ["chat", "Чат"]].map(([k, t]) => `<button class="${R.tab === k ? "on" : ""}" data-tab="${k}">${t}</button>`).join("")}</div>
        <div class="rvbody">${{info: infoTab, findings: findingsTab, chat: chatTab}[R.tab]()}</div></div></div>`;
  $(".rvcenter").scrollTop = at;
  drafts.forEach(([id, v]) => { if (v && $("#" + id)) $("#" + id).value = v; });
  wire();
}

const ref = () => ({repo: R.pr.repo, number: R.pr.number, sha: R.pr.sha});

async function reload() {
  const pr = R.pr;
  const next = await api(`/api/review/pr?repo=${q(pr.repo)}&number=${pr.number}`);
  if (R.pr === pr) { R.pr = next; if (R.part >= (next.review?.groups.length || 0)) R.part = -1; draw(); }
}

function jump(path, line) {
  if (R.part >= 0 && !R.pr.review.groups[R.part].files.includes(path)) { R.part = -1; draw(false); }
  const box = $$(".rvfile").find(e => e.dataset.path === path);
  if (!box) return;
  box.open = true;
  const at = line && box.querySelector(`[data-line="${line}"]`);
  (at || box).scrollIntoView({block: at ? "center" : "start"});
}

function wire() {
  wireMenu();
  $$("[data-tab]").forEach(b => b.onclick = () => { R.tab = b.dataset.tab; draw(); });
  $$("[data-part]").forEach(d => d.onclick = () => { R.part = +d.dataset.part; draw(false); });
  $$("[data-file]").forEach(d => d.onclick = e => { e.stopPropagation(); const i = d.closest("[data-part]").dataset.part; if (+i !== R.part) { R.part = +i; draw(false); } jump(d.dataset.file); });
  $$("[data-find]").forEach(d => d.onclick = () => { const rv = R.pr.review, f = rv.findings[+d.dataset.find]; jump(f.path, rv.sha === R.pr.sha ? f.line : null); });
  $$("[data-seen]").forEach(c => c.onchange = () => { localStorage[viewedKey(c.dataset.seen)] = c.checked ? "1" : "0"; c.closest("details").open = !c.checked; });
  $$("[data-line]").forEach(td => td.onclick = () => {
    const path = td.closest(".rvfile").dataset.path, line = +td.dataset.line, at = ref();
    dialog(`<h3>Комментарий к ${esc(path)}:${line}</h3><textarea id="rvLine" class="rvin" rows="4"></textarea><div class="row" style="justify-content:flex-end;margin-top:8px"><button class="btn primary" id="rvLineGo">Опубликовать</button></div>`);
    $("#rvLineGo").onclick = async () => {
      const body = $("#rvLine").value.trim();
      if (!body) return;
      $("#rvLineGo").disabled = true;
      try { await api("/api/review/comment", {method: "POST", body: {...at, path, line, body}}); closeDialog(); toast("Комментарий опубликован"); await reload(); }
      catch (e) { $("#rvLineGo").disabled = false; toast(e.message); }
    };
  });
  $("#rvReload").onclick = () => reload().catch(e => toast(e.message));
  $("#rvRun").onclick = async () => {
    const pr = R.pr;
    R.busy = "run"; draw();
    try {
      const review = await api("/api/review/run", {method: "POST", body: ref()});
      if (R.pr !== pr) return;
      pr.review = review; R.busy = ""; R.part = 0; R.tab = "findings";
      if (review.sha !== pr.sha) return reload();
      draw(false);
    } catch (e) { if (R.pr === pr) { R.busy = ""; draw(); } toast(e.message); }
  };
  const send = $("#rvSend");
  if (send) send.onclick = async () => {
    const body = $("#rvCom").value.trim();
    if (!body) return;
    send.disabled = true;
    try { await api("/api/review/comment", {method: "POST", body: {...ref(), body}}); $("#rvCom").value = ""; toast("Комментарий опубликован"); await reload(); }
    catch (e) { send.disabled = false; toast(e.message); }
  };
  const ask = $("#rvAskGo");
  if (ask) {
    ask.onclick = async () => {
      const text = $("#rvAsk").value.trim(), pr = R.pr, history = R.chat;
      if (!text || R.busy) return;
      $("#rvAsk").value = "";
      history.push({role: "user", content: text}); R.busy = "chat"; draw();
      try {
        const r = await api("/api/review/chat", {method: "POST", body: {...ref(), messages: history}});
        history.push({role: "assistant", content: r.content});
      } catch (e) { history.push({role: "assistant", content: e.message}); }
      if (R.pr === pr) { R.busy = ""; draw(); const m = $(".rvbody"); if (m) m.scrollTop = m.scrollHeight; }
    };
    $("#rvAsk").onkeydown = e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask.onclick(); } };
  }
  const merge = $("#rvMerge");
  if (merge) merge.onclick = () => {
    const at = {...ref(), base: R.pr.base}, high = (R.pr.review?.findings || []).filter(f => f.severity === "high").length;
    dialog(`<h3>Слить ${esc(at.repo)}#${at.number}?</h3><p class="small">${esc(R.pr.head)} → <b>${esc(R.pr.base)}</b>${high ? `<br><span class="del">Есть замечания высокой важности: ${high}</span>` : ""}</p>
      <select id="rvMethod" class="rvin"><option value="merge">Merge commit</option><option value="squash">Squash</option><option value="rebase">Rebase</option></select>
      <div class="row" style="justify-content:flex-end;margin-top:10px"><button class="btn" id="rvNo">Отмена</button><button class="btn primary" id="rvYes">Слить</button></div>`);
    $("#rvNo").onclick = closeDialog;
    $("#rvYes").onclick = async () => {
      $("#rvYes").disabled = true;
      try { const r = await api("/api/review/merge", {method: "POST", body: {...at, method: $("#rvMethod").value}}); closeDialog(); toast(r.merged ? "PR слит" : r.message); await reload(); }
      catch (e) { closeDialog(); toast(e.message); }
    };
  };
}
if (open() && !$("#app").classList.contains("hidden")) window.reviewPage();
})();
