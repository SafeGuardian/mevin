// Optional engines: task board and workflow canvas.
(()=>{
const enc=encodeURIComponent;
const PRI={P0:"var(--err)",P1:"var(--warn)",P2:"var(--accent)",P3:"var(--dim)"};
const TS={proposed:"Предложено",open:"К выполнению",in_progress:"В работе",waiting:"Ожидание",done:"Готово",cancelled:"Отменено",rejected:"Отклонено"};
const CLOSED=["done","cancelled","rejected"];
const TR={scope:"user",view:"board",q:"",project:"",priority:"",date:"",page:0};
const mk=(tag,cls,html)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(html!=null)e.innerHTML=html;return e;};
const safe=fn=>async(...a)=>{try{return await fn(...a);}catch(e){toast(e.message);}};
const seg=(id,items,v)=>'<div class="seg" id="'+id+'">'+items.map(([k,t])=>'<button data-v="'+esc(k)+'" class="'+(k===v?"on":"")+'">'+esc(t)+'</button>').join("")+'</div>';
const onSeg=(id,fn)=>$$("#"+id+" button").forEach(b=>b.onclick=()=>fn(b.dataset.v));
const opts=(xs,v)=>xs.map(([k,t])=>'<option value="'+esc(k)+'" '+(k===v?"selected":"")+'>'+esc(t)+'</option>').join("");
const localDay=()=>{const n=new Date();return new Date(n-n.getTimezoneOffset()*6e4).toISOString().slice(0,10);};
const localDT=ms=>{if(!ms)return "";const n=new Date(ms);return new Date(ms-n.getTimezoneOffset()*6e4).toISOString().slice(0,16);};
const mins=m=>m>=60?Math.floor(m/60)+" ч"+(m%60?" "+m%60+" мин":""):(m||0)+" мин";
const day=d=>new Date(d+"T00:00").toLocaleDateString("ru-RU",{day:"numeric",month:"short"});
const when=ms=>ms?new Date(ms).toLocaleString("ru-RU",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"}):"";
const emptyBox=(ic,title,sub,extra="")=>'<div class="oempty">'+icon(ic)+'<b>'+esc(title)+'</b><span class="muted small">'+esc(sub)+'</span>'+extra+'</div>';
const kpi=(t,v,cls="")=>'<div class="kpi '+cls+'"><span>'+esc(t)+'</span><b>'+esc(v)+'</b></div>';
const wide=()=>$(".pagein")?.classList.add("wide");

// ---------------- Tasks ----------------
async function tasksPage(){
  const cfg=await pageData("/api/ops/config");
  if(!cfg.config.modules?.tasks){page("Мои задачи","",emptyBox("task_alt","Реестр задач выключен","Включите модуль «Задачи» в разделе «Движки».",'<button class="btn primary" id="trOn">Открыть движки</button>'));$("#trOn").onclick=()=>go("engines");return;}
  const today=TR.date||localDay();
  const dash=await pageData("/api/ops/task-dashboard?"+new URLSearchParams({today,scope:TR.scope}));
  const list=TR.view==="today"?dash.plan:await api("/api/ops/records/task?"+new URLSearchParams({scope:TR.scope,q:TR.q,project:TR.project,priority:TR.priority,today,limit:"200",offset:String(TR.page*200)}));
  if(location.hash.slice(1)!=="tasks")return;
  const c=dash.counts;
  page("Мои задачи","",
    '<div class="opbar">'+seg("trScope",[["user","Мои"],["agent","Задачи ИИ"]],TR.scope)+seg("trView",[["board","Доска"],["list","Список"],["today","Сегодня"],["stats","Статистика"]],TR.view)+
    '<span class="grow"></span><div class="osearch">'+icon("search")+'<input id="trQ" placeholder="Поиск" value="'+esc(TR.q)+'"></div>'+
    '<select id="trProject" class="osel">'+opts([["","Все проекты"],...dash.projects.map(x=>[x,x])],TR.project)+'</select>'+
    '<select id="trPriority" class="osel">'+opts([["","Любой приоритет"],...["P0","P1","P2","P3"].map(x=>[x,x])],TR.priority)+'</select></div>'+
    '<div class="kpis">'+kpi("Активные",c.open+c.in_progress+c.waiting)+kpi("Просрочено",dash.overdue,dash.overdue?"bad":"")+(TR.scope==="user"?kpi("Ждут решения",c.proposed,c.proposed?"warn":""):"")+kpi("Готово",c.done)+kpi("Учтено времени",mins(dash.spentMinutes))+'</div><div id="trBody"></div>',
    '<button class="btn primary sm" id="trNew">'+icon("add")+'Задача</button>');
  wide();
  const rerender=()=>tasksPage().catch(e=>toast(e.message));
  onSeg("trScope",v=>{TR.scope=v;TR.project="";TR.page=0;rerender();});
  onSeg("trView",v=>{TR.view=v;TR.page=0;rerender();});
  $("#trProject").onchange=e=>{TR.project=e.target.value;TR.page=0;rerender();};
  $("#trPriority").onchange=e=>{TR.priority=e.target.value;TR.page=0;rerender();};
  $("#trQ").onkeydown=e=>{if(e.key==="Enter"){TR.q=e.target.value;TR.page=0;rerender();}};
  $("#trNew").onclick=()=>openTask({state:"open",project:TR.project,plannedDate:TR.view==="today"?today:""},list,rerender);
  const change=async(t,patch)=>{await api("/api/ops/tasks/"+enc(t.id),{method:"PUT",body:{...patch,revision:t.revision}});rerender();};
  const create=async body=>{await api("/api/ops/tasks/new",{method:"PUT",body:{scope:TR.scope,project:TR.project,...body}});rerender();};
  const root=$("#trBody");
  const card=t=>{
    const n=t.checklist.filter(x=>x.done).length,el=mk("div","tcard"+(t.overdue?" overdue":"")+(CLOSED.includes(t.state)?" closed":""));
    el.innerHTML='<div class="row"><span class="pri" style="--c:'+PRI[t.priority]+'">'+t.priority+'</span>'+(t.project?'<span class="tag ell">'+esc(t.project)+'</span>':"")+'<span class="grow"></span>'+(t.timerStarted?'<span class="dot working" title="Идёт таймер"></span>':"")+(t.chat?icon("smart_toy","dim"):"")+'</div>'+
      '<div class="tt">'+esc(t.title)+'</div><div class="tmeta">'+(t.due?'<span class="'+(t.overdue?"bad":"")+'">'+icon("event")+day(t.due)+'</span>':"")+(t.plannedDate&&t.plannedDate!==t.due?'<span>'+icon("today")+day(t.plannedDate)+'</span>':"")+
      (t.checklist.length?'<span>'+icon("checklist")+n+'/'+t.checklist.length+'</span>':"")+(t.estimateMinutes||t.spentMinutes?'<span>'+icon("timer")+mins(t.spentMinutes)+(t.estimateMinutes?" / "+mins(t.estimateMinutes):"")+'</span>':"")+(t.parent?'<span>'+icon("subdirectory_arrow_right")+'подзадача</span>':"")+'</div>'+
      (t.checklist.length?'<div class="tprog"><i style="width:'+Math.round(100*n/t.checklist.length)+'%"></i></div>':"")+
      (t.state==="proposed"?'<div class="row" style="margin-top:10px"><button class="btn sm primary" data-acc="1">'+icon("check")+'Принять</button><button class="btn sm ghost" data-acc="0">Отклонить</button></div>':"");
    el.onclick=e=>{if(!e.target.closest("button"))openTask(t,list,rerender);};
    el.querySelectorAll("[data-acc]").forEach(b=>b.onclick=safe(async()=>{await api("/api/ops/tasks/"+enc(t.id)+"/decision",{method:"POST",body:{accept:b.dataset.acc==="1",revision:t.revision}});rerender();}));
    if(!["proposed","rejected"].includes(t.state)){el.draggable=true;el.ondragstart=e=>{e.dataTransfer.setData("text/plain",t.id);el.classList.add("drag");};el.ondragend=()=>el.classList.remove("drag");}
    return el;};
  const row=t=>{
    const el=mk("div","trow"+(CLOSED.includes(t.state)?" closed":""));
    el.innerHTML='<button class="ck '+(t.state==="done"?"on":"")+'" title="Готово">'+icon(t.state==="done"?"check_circle":"radio_button_unchecked")+'</button><span class="pri" style="--c:'+PRI[t.priority]+'">'+t.priority+'</span><span class="grow ell">'+esc(t.title)+'</span>'+
      (t.due?'<span class="small '+(t.overdue?"bad":"muted")+'">'+day(t.due)+'</span>':"")+'<span class="schip s-'+t.state+'">'+TS[t.state]+'</span>'+
      (TR.view==="today"&&t.scope==="user"?'<button class="ib tm" title="Таймер">'+icon(t.timerStarted?"stop_circle":"play_circle")+'</button>':"");
    const ck=el.querySelector(".ck");ck.disabled=t.state==="proposed";ck.onclick=safe(()=>change(t,{state:t.state==="done"?"open":"done"}));
    const tm=el.querySelector(".tm");if(tm)tm.onclick=safe(async()=>{await api("/api/ops/tasks/"+enc(t.id)+"/timer",{method:"POST",body:{start:!t.timerStarted,revision:t.revision}});rerender();});
    el.onclick=e=>{if(!e.target.closest("button"))openTask(t,list,rerender);};return el;};
  if(TR.view==="board"){
    const board=mk("div","board");
    for(const s of Object.keys(TS)){
      const items=list.filter(t=>t.state===s);
      if(TR.scope==="agent"&&["proposed","rejected"].includes(s)||["cancelled","rejected","proposed"].includes(s)&&!items.length)continue;
      const col=mk("div","bcol",'<div class="bhead"><span class="sdot s-'+s+'"></span>'+TS[s]+'<span class="cnt">'+items.length+'</span></div>'),body=mk("div","bbody");
      items.forEach(t=>body.append(card(t)));col.append(body);
      if(!["proposed","rejected"].includes(s)){
        col.ondragover=e=>{e.preventDefault();col.classList.add("over");};col.ondragleave=e=>{if(!col.contains(e.relatedTarget))col.classList.remove("over");};
        col.ondrop=safe(async e=>{e.preventDefault();col.classList.remove("over");const t=list.find(x=>x.id===e.dataTransfer.getData("text/plain"));if(t&&t.state!==s)await change(t,{state:s});});
        const add=mk("button","qadd",icon("add")+"Добавить");
        add.onclick=()=>{const i=mk("input","qin");i.placeholder="Название и Enter";add.replaceWith(i);i.focus();i.onkeydown=safe(async e=>{if(e.key==="Escape")rerender();if(e.key==="Enter"&&i.value.trim())await create({title:i.value.trim(),state:s});});i.onblur=()=>{if(!i.value.trim())i.replaceWith(add);};};
        col.append(add);
      }
      board.append(col);
    }
    root.append(board);
  }else if(TR.view==="stats"){
    const max=Math.max(1,...dash.completedByDay.map(x=>x.completed)),total=Object.values(c).reduce((a,b)=>a+b,0)||1;
    root.innerHTML='<div class="grid2"><div class="card"><b>Выполнено за неделю</b><div class="bars">'+dash.completedByDay.map(x=>'<div class="bar"><i style="height:'+Math.max(3,Math.round(100*x.completed/max))+'%"></i><span>'+x.completed+'</span><small>'+day(x.date)+'</small></div>').join("")+'</div></div>'+
      '<div class="card"><b>По статусам</b><div class="stack">'+Object.keys(TS).filter(s=>c[s]).map(s=>'<i class="s-'+s+'" style="flex:'+c[s]+'" title="'+TS[s]+': '+c[s]+'"></i>').join("")+'</div>'+
      Object.keys(TS).filter(s=>c[s]).map(s=>'<div class="row small" style="margin:6px 0"><span class="sdot s-'+s+'"></span>'+TS[s]+'<span class="grow"></span><b>'+c[s]+'</b><span class="dim">'+Math.round(100*c[s]/total)+'%</span></div>').join("")+'</div></div>'+
      '<p class="muted small">Учтено времени всего: '+mins(dash.spentMinutes)+'. Повторно открытые задачи не считаются завершёнными.</p>';
  }else{
    if(TR.view==="today"){const h=mk("div","row",'<input type="date" id="trDate" class="osel" value="'+esc(today)+'"><span class="muted small">Запланировано на день, просроченные и все P0 · осталось по оценкам '+mins(dash.plannedMinutes)+'</span>');root.append(h);$("#trDate").onchange=e=>{TR.date=e.target.value;rerender();};}
    const groups=TR.view==="today"?[["",list]]:[...new Set(list.map(t=>t.project))].sort().map(p=>[p,list.filter(t=>t.project===p)]);
    for(const [p,items] of groups){const g=mk("div","tgroup");if(TR.view!=="today")g.append(mk("div","sgroup",esc(p||"Без проекта")+' <span class="dim">'+items.length+'</span>'));items.forEach(t=>g.append(row(t)));root.append(g);}
  }
  if(TR.view!=="today"&&TR.view!=="stats"&&(TR.page||list.length===200)){const pg=mk("div","row",'<span class="grow"></span><button class="btn sm" id="trPrev" '+(TR.page?"":"disabled")+'>'+icon("chevron_left")+'</button><span class="small muted">'+(TR.page*200+1)+"–"+(TR.page*200+list.length)+'</span><button class="btn sm" id="trNext" '+(list.length===200?"":"disabled")+'>'+icon("chevron_right")+'</button>');root.append(pg);$("#trPrev").onclick=()=>{TR.page--;rerender();};$("#trNext").onclick=()=>{TR.page++;rerender();};}
  if(!list.length&&TR.view!=="stats")root.append(mk("div","",emptyBox("inbox","Задач нет",TR.view==="today"?"На этот день ничего не запланировано.":"Создайте задачу кнопкой «Задача» или прямо в колонке.")));
}

function openTask(t,list,done){
  const isNew=!t.id;let checks=(t.checklist||[]).map(x=>({...x}));
  const parents=list.filter(x=>x.id!==t.id&&x.scope===(t.scope||TR.scope));
  const subs=list.filter(x=>x.parent&&x.parent===t.id);
  dialog('<div class="tdlg"><div class="row"><span class="schip s-'+(t.state||"open")+'">'+TS[t.state||"open"]+'</span><span class="grow"></span>'+(t.chat?'<a class="btn sm ghost" href="#s/'+enc(t.chat)+'">'+icon("forum")+'Чат</a>':"")+'<button class="ib" id="tdX">'+icon("close")+'</button></div>'+
    '<input id="tdTitle" class="tdtitle" placeholder="Название задачи" value="'+esc(t.title||"")+'">'+
    '<div class="tdgrid"><div><textarea id="tdDetails" class="tddesc" placeholder="Описание">'+esc(t.details||"")+'</textarea>'+
    '<div class="sgroup" style="padding-left:0">Чек-лист</div><div id="tdChecks"></div><div class="row"><input id="tdCheckNew" class="osel grow" placeholder="Новый пункт и Enter"></div>'+
    (subs.length?'<div class="sgroup" style="padding-left:0">Подзадачи</div>'+subs.map(s=>'<div class="trow small" data-sub="'+esc(s.id)+'"><span class="sdot s-'+s.state+'"></span><span class="grow ell">'+esc(s.title)+'</span></div>').join(""):"")+
    (t.history?.length?'<details class="tdhist"><summary class="muted small">История и источник</summary>'+(t.source?'<div class="small">Источник: '+esc(t.source)+'</div>':"")+[...t.history].reverse().map(h=>'<div class="small dim">'+when(h.at)+' · '+esc(h.actor)+' · '+esc(h.action)+(h.fields.length?' · '+esc(h.fields.join(", ")):"")+'</div>').join("")+'</details>':"")+
    '</div><div class="tdprops">'+
    '<label>Статус<select id="tdState">'+opts(Object.keys(TS).filter(s=>!["proposed","rejected"].includes(s)||s===t.state).map(s=>[s,TS[s]]),t.state||"open")+'</select></label>'+
    '<label>Приоритет'+seg("tdPri",["P0","P1","P2","P3"].map(x=>[x,x]),t.priority||"P2")+'</label>'+
    '<label>Проект<input id="tdProject" value="'+esc(t.project||"")+'" list="tdProjects"></label><datalist id="tdProjects">'+[...new Set(list.map(x=>x.project).filter(Boolean))].map(p=>'<option value="'+esc(p)+'">').join("")+'</datalist>'+
    '<label>Дедлайн<input type="date" id="tdDue" value="'+esc(t.due||"")+'"></label><label>Запланировано<input type="date" id="tdPlan" value="'+esc(t.plannedDate||"")+'"></label>'+
    '<label>Напоминание<input type="datetime-local" id="tdRem" value="'+esc(localDT(t.reminderAt))+'"></label>'+
    '<div class="row"><label class="grow">Оценка, мин<input type="number" min="0" id="tdEst" value="'+(t.estimateMinutes||0)+'"></label><label class="grow">Учтено, мин<input type="number" min="0" id="tdSpent" value="'+(t.spentMinutes||0)+'"></label></div>'+
    '<label>Родительская задача<select id="tdParent">'+opts([["","Нет"],...parents.map(x=>[x.id,x.title]),...(t.parent&&!parents.some(x=>x.id===t.parent)?[[t.parent,t.parent]]:[])],t.parent||"")+'</select></label>'+
    (!isNew&&t.scope==="user"&&!CLOSED.includes(t.state)&&t.state!=="proposed"?'<button class="btn sm" id="tdTimer">'+icon(t.timerStarted?"stop_circle":"play_circle")+(t.timerStarted?"Остановить таймер":"Запустить таймер")+'</button>':"")+
    '</div></div><div class="row tdfoot">'+(isNew?"":'<button class="btn sm danger ghost" id="tdDel">'+icon("delete")+'Удалить</button><button class="btn sm ghost" id="tdSub">'+icon("add")+'Подзадача</button>')+'<span class="grow"></span>'+
    (t.state==="proposed"?'<button class="btn sm" data-acc="0">Отклонить</button><button class="btn sm" data-acc="1">Принять</button>':"")+'<button class="btn primary sm" id="tdSave">Сохранить</button></div></div>');
  $(".dlg").classList.add("dlgwide");
  let pri=t.priority||"P2";onSeg("tdPri",v=>{pri=v;$$("#tdPri button").forEach(b=>b.classList.toggle("on",b.dataset.v===v));});
  const drawChecks=()=>{$("#tdChecks").innerHTML=checks.map((x,i)=>'<div class="ckrow2"><input type="checkbox" data-i="'+i+'" '+(x.done?"checked":"")+'><input class="grow" data-t="'+i+'" value="'+esc(x.title)+'"><button class="ib" data-rm="'+i+'">'+icon("close")+'</button></div>').join("");
    $$("#tdChecks [data-i]").forEach(b=>b.onchange=()=>checks[+b.dataset.i].done=b.checked);$$("#tdChecks [data-t]").forEach(b=>b.oninput=()=>checks[+b.dataset.t].title=b.value);
    $$("#tdChecks [data-rm]").forEach(b=>b.onclick=()=>{checks.splice(+b.dataset.rm,1);drawChecks();});};
  drawChecks();
  $("#tdCheckNew").onkeydown=e=>{if(e.key==="Enter"&&e.target.value.trim()){checks.push({title:e.target.value.trim(),done:false});e.target.value="";drawChecks();}};
  $("#tdX").onclick=closeDialog;
  $$("[data-sub]").forEach(b=>b.onclick=()=>openTask(list.find(x=>x.id===b.dataset.sub),list,done));
  const finish=()=>{closeDialog();done();};
  $("#tdSave").onclick=safe(async()=>{const rem=$("#tdRem").value;
    const body={title:$("#tdTitle").value,details:$("#tdDetails").value,state:$("#tdState").value,priority:pri,project:$("#tdProject").value,due:$("#tdDue").value,plannedDate:$("#tdPlan").value,
      reminderAt:rem?new Date(rem).getTime():0,estimateMinutes:+$("#tdEst").value||0,spentMinutes:+$("#tdSpent").value||0,parent:$("#tdParent").value,checklist:checks.filter(x=>x.title.trim())};
    if(isNew)body.scope=t.scope||TR.scope;else body.revision=t.revision;
    await api("/api/ops/tasks/"+(isNew?"new":enc(t.id)),{method:"PUT",body});finish();});
  $$(".tdfoot [data-acc]").forEach(b=>b.onclick=safe(async()=>{await api("/api/ops/tasks/"+enc(t.id)+"/decision",{method:"POST",body:{accept:b.dataset.acc==="1",revision:t.revision}});finish();}));
  if($("#tdTimer"))$("#tdTimer").onclick=safe(async()=>{await api("/api/ops/tasks/"+enc(t.id)+"/timer",{method:"POST",body:{start:!t.timerStarted,revision:t.revision}});finish();});
  if($("#tdDel"))$("#tdDel").onclick=safe(async()=>{if(confirm("Удалить задачу?")){await api("/api/ops/tasks/"+enc(t.id),{method:"DELETE"});finish();}});
  if($("#tdSub"))$("#tdSub").onclick=()=>openTask({state:"open",parent:t.id,project:t.project,priority:t.priority,scope:t.scope},list,done);
}

// ---------------- Workflow canvas ----------------
const NW=210,NH=74,TRIG="__trigger";
const KIND={record:["Задача","add_task","var(--accent)"],approval:["Подтверждение","verified_user","var(--warn)"],dispatch:["Запуск агента","smart_toy","var(--accent2)"]};
const NST={pending:["Ожидает","var(--dim)"],queued:["В очереди","var(--dim)"],waiting:["Ждёт решения","var(--warn)"],dispatching:["Запуск","var(--accent)"],running:["Выполняется","var(--accent)"],done:["Готово","var(--ok)"],failed:["Ошибка","var(--err)"],unverified:["Не проверено","var(--err)"],cancelled:["Отменено","var(--dim)"]};
function layout(steps,saved){
  const depth={},by=Object.fromEntries(steps.map(s=>[s.id,s]));
  const d=id=>depth[id]??(depth[id]=0,depth[id]=1+Math.max(0,...(by[id]?.after||[]).filter(x=>by[x]).map(d)));
  steps.forEach(s=>d(s.id));
  const pos={[TRIG]:{x:30,y:40}},lanes={};
  steps.forEach(s=>{const k=depth[s.id];lanes[k]=(lanes[k]||0)+1;pos[s.id]={x:30+k*(NW+70),y:40+(lanes[k]-1)*(NH+40)};});
  for(const [k,v] of Object.entries(saved||{}))if(pos[k])pos[k]=v;
  return pos;
}
const reach=(steps,from,to)=>{const by=Object.fromEntries(steps.map(s=>[s.id,s]));const seen=new Set,st=[from];while(st.length){const x=st.pop();if(x===to)return true;if(seen.has(x))continue;seen.add(x);st.push(...(by[x]?.after||[]));}return false;};
// Draws trigger + steps; opts: {edit, status, sel, onSelect, onChange, posKey, trigger}
function graph(host,steps,o){
  const key=o.posKey&&"wfpos:"+o.posKey;let saved={};try{saved=JSON.parse(localStorage[key]||"{}");}catch{}
  const pos=layout(steps,saved);
  const W=Math.max(900,...Object.values(pos).map(p=>p.x+NW+60)),H=Math.max(420,...Object.values(pos).map(p=>p.y+NH+60));
  host.innerHTML='<div class="wfworld" style="width:'+W+'px;height:'+H+'px"><svg class="wfsvg" width="'+W+'" height="'+H+'"><defs><marker id="wfa" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10z" fill="var(--line2)"/></marker></defs><g class="edges"></g><path class="wftmp" d=""/></svg></div>';
  const world=host.firstChild,svg=world.firstChild,eg=svg.querySelector(".edges"),tmp=svg.querySelector(".wftmp");
  const node=(id,html,cls,color)=>{const n=mk("div","wfnode "+cls+(o.sel===id?" sel":""),html);n.dataset.id=id;n.style.cssText="left:"+pos[id].x+"px;top:"+pos[id].y+"px;--k:"+color;world.append(n);return n;};
  const tr=o.trigger||{};
  node(TRIG,'<div class="wfh">'+icon("bolt")+'Событие</div><div class="wft ell">'+esc(tr.event||"—")+'</div><div class="wfs ell">'+esc(tr.condition?.field?tr.condition.field+" = "+JSON.stringify(tr.condition.equals):(tr.source&&tr.source!=="admin"?"внешний источник":"любое"))+'</div>'+(o.edit?'<span class="port out"></span>':""),"trig","var(--ok)");
  for(const s of steps){const [lbl,ic,col]=KIND[s.type]||[s.type,"circle","var(--dim)"],st=o.status?.[s.id];
    const sub=s.type==="dispatch"?(o.schedName?.(s.task)||"расписание не выбрано")+(s.requireVerified?" · PASSED":""):(s.type==="record"?s.priority+" · ":"")+s.id;
    const n=node(s.id,'<div class="wfh">'+icon(ic)+esc(lbl)+(st?'<span class="wfst" style="--c:'+(NST[st.status]||NST.pending)[1]+'">'+(NST[st.status]||[st.status])[0]+'</span>':"")+'</div><div class="wft ell">'+esc(s.title||(s.type==="dispatch"?"Агент":"Без названия"))+'</div><div class="wfs ell">'+esc(sub)+'</div>'+(o.edit?'<span class="port in"></span><span class="port out"></span>':""),st?"st-"+st.status:"",col);
    if(st?.status==="running"||st?.status==="waiting")n.classList.add("live");}
  const port=(id,side)=>({x:pos[id].x+(side?NW:0),y:pos[id].y+NH/2});
  const curve=(a,b)=>{const dx=Math.max(40,Math.abs(b.x-a.x)/2);return "M"+a.x+" "+a.y+"C"+(a.x+dx)+" "+a.y+" "+(b.x-dx)+" "+b.y+" "+b.x+" "+b.y;};
  const edges=()=>{eg.innerHTML="";for(const s of steps)for(const f of (s.after.length?s.after:[TRIG])){if(!pos[f])continue;const d=curve(port(f,1),port(s.id,0));
    const done=o.status&&(f===TRIG||o.status[f]?.status==="done");
    eg.insertAdjacentHTML("beforeend",'<path class="wfe'+(done?" on":"")+'" d="'+d+'" marker-end="url(#wfa)"/>'+(o.edit&&f!==TRIG?'<path class="wfhit" data-f="'+esc(f)+'" data-t="'+esc(s.id)+'" d="'+d+'"><title>Удалить связь</title></path>':""));}
    eg.querySelectorAll(".wfhit").forEach(p=>p.onclick=()=>{const s=steps.find(x=>x.id===p.dataset.t);s.after=s.after.filter(x=>x!==p.dataset.f);o.onChange?.();});};
  edges();
  world.querySelectorAll(".wfnode").forEach(n=>{const id=n.dataset.id;
    n.onpointerdown=e=>{if(e.button!==0)return;const r=world.getBoundingClientRect(),out=e.target.classList.contains("out");e.preventDefault();
      const sx=e.clientX,sy=e.clientY,ox=pos[id].x,oy=pos[id].y;let moved=false;
      const mv=ev=>{if(out){const a=port(id,1);tmp.setAttribute("d",curve(a,{x:ev.clientX-r.left,y:ev.clientY-r.top}));return;}
        if(!o.edit&&!o.posKey)return;const dx=ev.clientX-sx,dy=ev.clientY-sy;if(Math.abs(dx)+Math.abs(dy)>3)moved=true;
        pos[id]={x:Math.max(0,ox+dx),y:Math.max(0,oy+dy)};n.style.left=pos[id].x+"px";n.style.top=pos[id].y+"px";edges();};
      const up=ev=>{removeEventListener("pointermove",mv);removeEventListener("pointerup",up);
        if(out){tmp.setAttribute("d","");const t=document.elementFromPoint(ev.clientX,ev.clientY)?.closest(".wfnode")?.dataset.id;const s=steps.find(x=>x.id===t);
          if(s&&t!==id){if(id===TRIG){if(s.after.length)toast("Сначала удалите входящие связи шага");}else if(reach(steps,id,t))toast("Связь создаст цикл");else if(!s.after.includes(id))s.after.push(id);o.onChange?.();}return;}
        if(moved){if(key){saved[id]=pos[id];localStorage[key]=JSON.stringify(saved);}}else o.onSelect?.(id);};
      addEventListener("pointermove",mv);addEventListener("pointerup",up);};});
}

// ---------------- Engines ----------------
const MODS={tasks:["Задачи","task_alt","Личный канбан, планер и поручения агентов"],events:["События","bolt","Приём внешних событий по токену источника"],workflows:["Workflow","account_tree","Сценарии из шагов, запускаемые событием"],
  artifacts:["Артефакты","inventory_2","Файлы, которые агент выдаёт как результат"],memory:["Память v2","psychology","Заметки профиля с источником и сроком жизни"],inspector:["Инспектор","manage_search","Какие инструменты видит агент и почему"],
  observability:["Метрики","monitoring","Число и длительность вызовов инструментов"],providers:["Лимиты провайдеров","dns","Параллельность и дневная квота на адрес модели"],data_policy:["Адреса моделей","policy","Запросы к моделям только на разрешённые base URL"],
  permissions:["Разрешения профилей","shield_person","Точный список инструментов на профиль. Отключает токены устройств"],benchmark:["Бенчмарк","speed","Синтетический тест возможностей модели"],backup:["Бэкап","backup","Офлайн-копия данных и экспорт метаданных"],sharding:["Шардирование SQLite","storage","Новые записи в отдельные файлы по размеру"]};
const EN={tab:"overview",run:null};
async function enginesPage(){
  const {available,config}=await pageData("/api/ops/config");
  const conf={modules:{},permissions:{},endpoints:[],providerLimits:{},shardMiB:64,...config};const on=k=>conf.modules[k]===true;
  const tabs=[["overview","Модули","tune"],...(on("workflows")?[["flows","Сценарии","account_tree"],["runs","Запуски","play_circle"]]:[]),...(on("events")?[["events","События","bolt"]]:[]),
    ...["artifacts","memory","inspector","observability","providers","benchmark"].filter(on).map(k=>[k,MODS[k][0],MODS[k][1]])];
  if(!tabs.some(t=>t[0]===EN.tab))EN.tab="overview";
  page("Движки","",'<div class="otabs">'+tabs.map(([k,t,i])=>'<button data-tab="'+k+'" class="'+(k===EN.tab?"on":"")+'">'+icon(i)+esc(t)+'</button>').join("")+'</div><div id="enBody"></div>',on("tasks")?'<button class="btn sm" id="enTasks">'+icon("task_alt")+'Мои задачи</button>':"");
  wide();
  if($("#enTasks"))$("#enTasks").onclick=()=>go("tasks");
  $$(".otabs button").forEach(b=>b.onclick=()=>{EN.tab=b.dataset.tab;enginesPage().catch(e=>toast(e.message));});
  const body=$("#enBody"),reload=()=>enginesPage().catch(e=>toast(e.message));
  const saveConf=async patch=>{await api("/api/ops/config",{method:"PUT",body:{...conf,...patch}});toast("Сохранено");reload();};
  const table=(cols,rows)=>rows.length?'<div class="otbl"><div class="oth">'+cols.map(c=>'<span>'+esc(c)+'</span>').join("")+'</div>'+rows.map(r=>'<div class="otr">'+r.map(c=>'<span>'+c+'</span>').join("")+'</div>').join("")+'</div>':"";
  const T=EN.tab;
  if(T==="overview"){
    body.innerHTML='<div class="mgrid">'+available.map(k=>{const [t,i,d]=MODS[k]||[k,"extension",""];return '<label class="mcard'+(on(k)?" on":"")+'">'+icon(i)+'<div class="grow"><b>'+esc(t)+'</b><div class="muted small">'+esc(d)+'</div></div><span class="sw"><input type="checkbox" data-mod="'+esc(k)+'" '+(on(k)?"checked":"")+'><i></i></span></label>';}).join("")+'</div>'+
      '<details class="card"><summary><b>Расширенные настройки</b> <span class="muted small">разрешения, адреса моделей, лимиты, шарды</span></summary>'+
      '<label class="field"><span>Инструменты по ID профиля (JSON, точные имена)</span><textarea id="ePerm" style="min-height:120px">'+esc(JSON.stringify(conf.permissions,null,2))+'</textarea></label>'+
      '<div class="grid2"><label class="field"><span>Разрешённые base URL (JSON)</span><textarea id="eUrls" style="min-height:100px">'+esc(JSON.stringify(conf.endpoints,null,2))+'</textarea></label>'+
      '<label class="field"><span>Лимиты: {url: {concurrency, dailyCalls}}</span><textarea id="eLimits" style="min-height:100px">'+esc(JSON.stringify(conf.providerLimits,null,2))+'</textarea></label></div>'+
      '<label class="field"><span>Целевой размер шарда, МиБ</span><input type="number" min="1" max="1024" id="eShard" value="'+esc(conf.shardMiB)+'"></label><button class="btn primary sm" id="eSave">Сохранить</button></details><div id="eExtra"></div>';
    $$("[data-mod]").forEach(x=>x.onchange=safe(async()=>{const k=x.dataset.mod;
      if(k==="permissions"&&x.checked&&!confirm("Разрешения профилей ограничат инструменты и отключат токены телефона и ПК. Продолжить?")){x.checked=false;return;}
      const m={...conf.modules,[k]:x.checked};if(k==="workflows"&&x.checked)m.events=true;if(k==="events"&&!x.checked)m.workflows=false;
      try{await saveConf({modules:m});}catch(e){x.checked=!x.checked;throw e;}}));
    $("#eSave").onclick=safe(()=>saveConf({permissions:JSON.parse($("#ePerm").value),endpoints:JSON.parse($("#eUrls").value),providerLimits:JSON.parse($("#eLimits").value),shardMiB:+$("#eShard").value}));
    const extra=$("#eExtra");
    if(on("backup"))extra.insertAdjacentHTML("beforeend",'<div class="card row">'+icon("backup")+'<div class="grow"><b>Экспорт метаданных</b><div class="muted small">Задачи, события, сценарии и записи без секретов и содержимого файлов. Полный бэкап: <code>mevin backup create --offline</code></div></div><a class="btn sm" href="/api/ops/snapshot">Скачать</a></div>');
    if(on("sharding")){const s=await api("/api/ops/shards");extra.insertAdjacentHTML("beforeend",'<div class="card"><b>SQLite</b> <span class="muted small">цель '+s.targetMiB+' МиБ</span>'+(table(["Файл","Записей","Размер"],(s.files||[]).map(f=>[esc(f.name),esc(f.records),Math.round((f.bytes||0)/1024)+" КБ"]))||'<div class="muted small">Шардов пока нет</div>')+'</div>');}
  }else if(T==="flows"){
    const [rows,sched,src]=await Promise.all([api("/api/ops/records/workflow"),api("/api/tasks"),api("/api/ops/sources")]);
    if(EN.edit)return flowEditor(body,EN.edit,sched,src,()=>{EN.edit=null;reload();});
    body.innerHTML='<div class="row" style="margin-bottom:10px"><span class="muted small grow">Сценарий запускается событием и проходит шаги по связям. Шаг начинается, когда готовы все входящие.</span><button class="btn primary sm" id="wfNew">'+icon("add")+'Сценарий</button></div><div class="fgrid" id="wfList"></div>';
    $("#wfNew").onclick=()=>{EN.edit={title:"",event:"mail.received",source:"admin",enabled:false,steps:[]};reload();};
    if(!rows.length)$("#wfList").outerHTML=emptyBox("account_tree","Сценариев нет","Создайте первый: событие → шаги → подтверждение → агент.");
    rows.forEach(w=>{const c=mk("div","fcard",'<div class="row"><b class="grow ell">'+esc(w.title)+'</b><span class="schip '+(w.enabled?"s-done":"s-cancelled")+'">'+(w.enabled?"Включён":"Выключен")+'</span></div><div class="muted small">'+icon("bolt")+esc(w.event)+' · '+w.steps.length+' шаг.</div><div class="fmini"></div>');
      $("#wfList").append(c);graph(c.querySelector(".fmini"),w.steps.map(s=>({...s})),{trigger:w});c.onclick=()=>{EN.edit=JSON.parse(JSON.stringify(w));reload();};});
  }else if(T==="runs"){
    const rows=(await api("/api/ops/records/workflow_run")).sort((a,b)=>b.at-a.at);
    if(!rows.length){body.innerHTML=emptyBox("play_circle","Запусков нет","Запуск появится, когда придёт событие, подходящее под включённый сценарий.");return;}
    const r=rows.find(x=>x.id===EN.run)||rows[0];EN.run=r.id;
    body.innerHTML='<div class="runs"><div class="rlist">'+rows.map(x=>'<div class="ritem'+(x.id===r.id?" on":"")+'" data-run="'+esc(x.id)+'"><span class="sdot" style="background:'+(NST[x.status]||NST.pending)[1]+'"></span><div class="grow"><div class="ell">'+esc(x.definition?.title||x.workflow)+'</div><div class="dim small">'+when(x.at)+' · '+(NST[x.status]||[x.status])[0]+'</div></div></div>').join("")+'</div>'+
      '<div class="rmain"><div class="row"><b class="grow">'+esc(r.definition?.title||"")+'</b><button class="btn sm ghost" id="rRef">'+icon("refresh")+'</button>'+(["done","failed","unverified","cancelled"].includes(r.status)?"":'<button class="btn sm danger" id="rCancel">Отменить дальнейшие шаги</button>')+'</div><div class="wfcanvas" id="rG"></div><div id="rNode"></div></div></div>';
    $$("[data-run]").forEach(b=>b.onclick=()=>{EN.run=b.dataset.run;reload();});$("#rRef").onclick=reload;
    if($("#rCancel"))$("#rCancel").onclick=safe(async()=>{if(confirm("Уже запущенный агент может продолжить работу. Отменить дальнейшие шаги?")){await api("/api/ops/runs/"+enc(r.id)+"/cancel",{method:"POST",body:{}});reload();}});
    const steps=(r.definition?.steps||[]).map(s=>({...s}));
    const showNode=id=>{const s=steps.find(x=>x.id===id),n=r.nodes?.[id];if(!s||!n){$("#rNode").innerHTML="";return;}
      $("#rNode").innerHTML='<div class="card"><div class="row"><b class="grow">'+esc(s.title||KIND[s.type]?.[0]||s.type)+'</b><span class="wfst" style="--c:'+(NST[n.status]||NST.pending)[1]+'">'+(NST[n.status]||[n.status])[0]+'</span></div>'+
        (n.reason?'<div class="small bad">'+esc(n.reason)+'</div>':"")+(n.verification?'<div class="small muted">Проверка: '+esc(n.verification)+'</div>':"")+
        '<div class="row" style="margin-top:8px">'+(n.chat?'<a class="btn sm" href="#s/'+enc(n.chat)+'">'+icon("forum")+'Открыть чат</a>':"")+
        (n.status==="waiting"&&!["done","failed","unverified","cancelled"].includes(r.status)?'<span class="grow"></span><button class="btn sm" data-ok="0">Отклонить</button><button class="btn sm primary" data-ok="1">'+icon("check")+'Подтвердить</button>':"")+'</div></div>';
      $$("#rNode [data-ok]").forEach(b=>b.onclick=safe(async()=>{await api("/api/ops/runs/"+enc(r.id)+"/nodes/"+enc(id)+"/decision",{method:"POST",body:{approve:b.dataset.ok==="1"}});reload();}));};
    const draw=sel=>graph($("#rG"),steps,{trigger:r.definition,status:r.nodes,sel,posKey:r.workflow,onSelect:id=>{draw(id);showNode(id);}});
    const first=Object.keys(r.nodes||{}).find(k=>r.nodes[k].status==="waiting");draw(first);if(first)showNode(first);
  }else if(T==="events"){
    const [src,evs]=await Promise.all([api("/api/ops/sources"),api("/api/ops/records/event")]);
    body.innerHTML='<div class="row"><b class="grow">Источники</b><button class="btn sm" id="evPub">'+icon("send")+'Тестовое событие</button><button class="btn primary sm" id="evNew">'+icon("add")+'Источник</button></div>'+
      (table(["Название","Типы событий","Лимит","Статус",""],src.map(s=>[esc(s.title),'<code>'+esc(s.kinds.join(", "))+'</code>',s.perMinute+"/мин · "+s.perDay+"/день",s.enabled?'<span class="schip s-done">Активен</span>':'<span class="schip s-cancelled">Отозван</span>',s.enabled?'<button class="btn sm ghost" data-rev="'+esc(s.id)+'">Отозвать</button>':""]))||'<p class="muted small">Источник выдаёт отдельный токен для внешней системы: почты, CI, умного дома.</p>')+
      '<b style="display:block;margin-top:18px">Последние события</b>'+(table(["Тип","Источник","ID"],evs.slice(0,50).map(e=>['<code>'+esc(e.kind)+'</code>',esc(src.find(s=>s.id===e.source)?.title||e.source||"admin"),'<span class="dim ell">'+esc(e.id)+'</span>']))||'<p class="muted small">Событий пока не было.</p>');
    $$("[data-rev]").forEach(b=>b.onclick=safe(async()=>{if(confirm("Отозвать токен источника?")){await api("/api/ops/sources/"+enc(b.dataset.rev),{method:"DELETE"});reload();}}));
    $("#evNew").onclick=()=>{dialog('<h3>Новый источник</h3><label class="field"><span>Название</span><input id="sT" placeholder="Почта"></label><label class="field"><span>Типы событий через запятую</span><input id="sK" value="mail.received"></label><div class="grid2"><label class="field"><span>В минуту</span><input id="sM" type="number" value="10"></label><label class="field"><span>В день</span><input id="sD" type="number" value="200"></label></div><div class="row"><span class="grow"></span><button class="btn primary" id="sGo">Создать</button></div>');
      $("#sGo").onclick=safe(async()=>{const r=await api("/api/ops/sources",{method:"POST",body:{title:$("#sT").value,kinds:$("#sK").value.split(",").map(x=>x.trim()).filter(Boolean),perMinute:+$("#sM").value,perDay:+$("#sD").value}});
        const url=location.origin+"/api/ops/ingress/"+r.id;
        dialog('<h3>Токен источника</h3><p class="muted small">Показан один раз. Отправляйте POST на адрес ниже с заголовком <code>Authorization: Bearer …</code> и телом <code>{"id","kind","timestamp","data"}</code>.</p><label class="field"><span>Адрес</span><input readonly value="'+esc(url)+'"></label><label class="field"><span>Токен</span><input readonly id="sTok" value="'+esc(r.token)+'"></label><div class="row"><span class="grow"></span><button class="btn" id="sCopy">'+icon("content_copy")+'Копировать</button><button class="btn primary" id="sOk">Готово</button></div>');
        $("#sCopy").onclick=()=>navigator.clipboard.writeText(r.token).then(()=>toast("Скопировано"));$("#sOk").onclick=()=>{closeDialog();reload();};});};
    $("#evPub").onclick=()=>{dialog('<h3>Тестовое событие</h3><p class="muted small">Публикуется от администратора и запускает подходящие сценарии с источником «Администратор».</p><label class="field"><span>Тип</span><input id="pK" value="mail.received"></label><label class="field"><span>ID</span><input id="pI" value="test-'+Date.now()+'"></label><label class="field"><span>Данные (JSON)</span><textarea id="pD" style="min-height:100px">{}</textarea></label><div class="row"><span class="grow"></span><button class="btn primary" id="pGo">Опубликовать</button></div>');
      $("#pGo").onclick=safe(async()=>{const r=await api("/api/ops/events",{method:"POST",body:{id:$("#pI").value,kind:$("#pK").value,data:JSON.parse($("#pD").value)}});closeDialog();toast(r.runs?.length?"Запущено сценариев: "+r.runs.length:"Событие принято, сценариев не запущено");reload();});};
  }else if(T==="artifacts"){
    const rows=await api("/api/ops/records/artifact");
    body.innerHTML='<div class="row"><span class="muted small grow">Агент регистрирует готовые файлы инструментом artifact_capture. Можно добавить файл из workspace вручную.</span><input id="aP" class="osel" placeholder="report.pdf"><button class="btn sm" id="aAdd">Добавить</button></div>'+
      (table(["Файл","Размер","Профиль","Дата",""],rows.map(a=>[icon("description","dim")+" "+esc(a.name),Math.max(1,Math.round(a.size/1024))+" КБ",esc(a.owner||"admin"),when(a.at),'<a class="btn sm ghost" href="/api/ops/artifacts/'+enc(a.id)+'">'+icon("download")+'</a><button class="btn sm ghost" data-rmrec="'+esc(a.id)+'">'+icon("delete")+'</button>']))||emptyBox("inventory_2","Артефактов нет","Здесь появятся отчёты и файлы, которые выдал агент."));
    $("#aAdd").onclick=safe(async()=>{await api("/api/ops/artifacts",{method:"POST",body:{path:$("#aP").value}});reload();});
    $$("[data-rmrec]").forEach(b=>b.onclick=safe(async()=>{if(confirm("Удалить файл?")){await api("/api/ops/artifacts/"+enc(b.dataset.rmrec),{method:"DELETE"});reload();}}));
  }else if(T==="memory"){
    const rows=await api("/api/ops/records/memory");
    body.innerHTML=rows.length?rows.map(m=>'<div class="card"><div class="row"><span class="schip">'+esc(m.owner)+'</span><span class="schip s-'+(m.confidence==="high"?"done":m.confidence==="low"?"cancelled":"open")+'">'+esc(m.confidence)+'</span><span class="dim small grow ell">'+esc(m.source)+'</span>'+(m.expires?'<span class="dim small">до '+day(m.expires)+'</span>':"")+'<button class="ib" data-rmrec="'+esc(m.id)+'">'+icon("delete")+'</button></div><div style="margin-top:6px;white-space:pre-wrap">'+esc(m.text)+'</div></div>').join(""):emptyBox("psychology","Память пуста","Агент сохраняет сюда заметки инструментом memory_record.");
    $$("[data-rmrec]").forEach(b=>b.onclick=safe(async()=>{await api("/api/ops/memory/"+enc(b.dataset.rmrec),{method:"DELETE"});reload();}));
  }else if(T==="inspector"){
    const rs=Object.entries(await api("/api/ops/inspector"));
    if(!rs.length){body.innerHTML=emptyBox("manage_search","Нет данных","Отправьте сообщение в любом чате: здесь появятся инструменты, которые видел агент.");return;}
    const [cid,r]=rs.find(x=>x[0]===EN.chat)||rs[rs.length-1];
    body.innerHTML='<div class="row"><select id="iC" class="osel grow">'+opts(rs.map(([k,v])=>[k,v.profile+" · "+when(v.at)+" · "+k.slice(0,8)]),cid)+'</select><a class="btn sm" href="#s/'+enc(cid)+'">'+icon("forum")+'Чат</a></div>'+
      table(["Инструмент","Доступ","Почему"],r.tools.sort((a,b)=>b.allowed-a.allowed||a.name.localeCompare(b.name)).map(t=>['<code>'+esc(t.name)+'</code>',t.allowed?'<span class="schip s-done">Доступен</span>':'<span class="schip s-cancelled">'+(t.registered?"Запрещён":"Не подключён")+'</span>','<span class="muted small">'+esc(t.reason)+'</span>']));
    $("#iC").onchange=e=>{EN.chat=e.target.value;reload();};
  }else if(T==="observability"){
    const rows=await api("/api/ops/metrics");
    body.innerHTML=table(["Инструмент","Результат","Вызовов","Среднее"],rows.map(m=>['<code>'+esc(m.tool)+'</code>','<span class="schip s-'+(m.status==="DONE"?"done":"cancelled")+'">'+esc(m.status)+'</span>',m.count,Math.round(m.total_ms/Math.max(1,m.count))+" мс"]))||emptyBox("monitoring","Метрик пока нет","Счётчики появятся после первых вызовов инструментов.");
  }else if(T==="providers"){
    const rows=await api("/api/ops/providers");
    body.innerHTML=rows.length?rows.map(p=>'<div class="card"><div class="row"><code class="grow ell">'+esc(p.endpoint)+'</code><span class="small muted">активно '+p.active+'/'+p.concurrency+'</span></div><div class="tprog" style="margin-top:8px"><i style="width:'+Math.min(100,Math.round(100*p.calls/p.dailyCalls))+'%"></i></div><div class="small dim">'+p.calls+' из '+p.dailyCalls+' запросов сегодня</div></div>').join(""):emptyBox("dns","Лимиты не заданы","Добавьте их в «Модули» → «Расширенные настройки».");
  }else if(T==="benchmark"){
    const rows=(await api("/api/ops/records/benchmark")).sort((a,b)=>b.at-a.at);
    body.innerHTML='<div class="row"><input id="bM" class="osel grow" placeholder="Модель, например qwen3"><select id="bS" class="osel">'+opts([["quick","Быстрый (3 теста)"],["standard","Полный"]],"quick")+'</select><button class="btn primary sm" id="bGo">'+icon("speed")+'Запустить</button></div>'+
      (table(["Модель","Набор","Результат","Дата"],rows.map(b=>{const ok=(b.cases||[]).filter(x=>x.status==="passed").length,n=(b.cases||[]).length;return[esc(b.model),esc(b.suite),'<span class="schip s-'+(n&&ok===n?"done":b.status==="running"?"in_progress":"waiting")+'">'+ok+'/'+n+'</span>',when(b.at)];}))||'<p class="muted small">Тест делает реальные запросы к модели. Сгенерированный код не исполняется.</p>');
    $("#bGo").onclick=safe(async()=>{const b=$("#bGo");b.disabled=true;try{await api("/api/ops/benchmark",{method:"POST",body:{model:$("#bM").value,suite:$("#bS").value}});reload();}finally{b.disabled=false;}});
  }
}

function flowEditor(body,w,sched,src,back){
  let steps=w.steps.map(s=>({...s,after:[...(s.after||[])]})),sel=TRIG;
  const schedName=id=>sched.find(t=>t.id===id)?.title;
  body.innerHTML='<div class="wfbar"><button class="btn sm ghost" id="wfBack">'+icon("arrow_back")+'</button><input id="wfTitle" class="wftitle grow" placeholder="Название сценария" value="'+esc(w.title)+'">'+
    Object.entries(KIND).map(([k,[t,i]])=>'<button class="btn sm" data-add="'+k+'">'+icon(i)+esc(t)+'</button>').join("")+
    '<label class="row small"><span class="sw"><input type="checkbox" id="wfOn" '+(w.enabled?"checked":"")+'><i></i></span>Включён</label>'+(w.id?'<button class="btn sm ghost danger" id="wfDel">'+icon("delete")+'</button>':"")+'<button class="btn primary sm" id="wfSave">Сохранить</button></div>'+
    '<div class="wfed"><div class="wfcanvas" id="wfG"></div><div class="wfins" id="wfI"></div></div><p class="dim small">Тяните узел, чтобы переместить. Тяните из точки справа на другой узел, чтобы связать. Щелчок по связи удаляет её.</p>';
  const draw=()=>{w.steps=steps;graph($("#wfG"),steps,{edit:true,sel,trigger:w,posKey:w.id||"new",schedName,onSelect:id=>{sel=id;draw();},onChange:draw});inspector();};
  const field=(l,h)=>'<label class="field"><span>'+l+'</span>'+h+'</label>';
  const inspector=()=>{const I=$("#wfI");
    if(sel===TRIG){I.innerHTML='<div class="wfih">'+icon("bolt")+'Событие</div>'+field("Тип события",'<input id="iE" value="'+esc(w.event)+'">')+
      field("Источник",'<select id="iS">'+opts([["admin","Администратор"],...src.filter(s=>s.enabled).map(s=>[s.id,s.title])],w.source||"admin")+'</select>')+
      field("Условие: поле данных",'<input id="iF" placeholder="необязательно" value="'+esc(w.condition?.field||"")+'">')+field("Равно (JSON)",'<input id="iV" value="'+esc(JSON.stringify(w.condition?.equals??true))+'">')+'<p class="dim small">Данные события не попадают в промпт агента и в команды.</p>';
      $("#iE").oninput=e=>{w.event=e.target.value;};$("#iS").onchange=e=>{w.source=e.target.value;};
      const cond=()=>{const f=$("#iF").value.trim();if(!f){w.condition=null;return;}try{w.condition={field:f,equals:JSON.parse($("#iV").value)};}catch{w.condition={field:f,equals:$("#iV").value};}};
      $("#iF").oninput=cond;$("#iV").oninput=cond;$("#iE").onchange=$("#iF").onchange=$("#iV").onchange=draw;return;}
    const s=steps.find(x=>x.id===sel);if(!s){sel=TRIG;return inspector();}
    const [lbl,ic]=KIND[s.type];
    I.innerHTML='<div class="wfih">'+icon(ic)+esc(lbl)+'<span class="grow"></span><button class="ib" id="iDel" title="Удалить шаг">'+icon("delete")+'</button></div>'+field("ID шага",'<input id="iId" value="'+esc(s.id)+'">')+
      (s.type==="dispatch"?field("Расписание с промптом агента",'<select id="iT">'+opts([["","Выберите"],...sched.filter(t=>t.enabled).map(t=>[t.id,t.title])],s.task||"")+'</select>')+'<label class="row small"><input type="checkbox" id="iV" '+(s.requireVerified?"checked":"")+'>Считать готовым только при проверке PASSED</label>':
        field(s.type==="record"?"Название задачи":"Что подтвердить",'<input id="iTi" value="'+esc(s.title||"")+'">')+(s.type==="record"?field("Приоритет",seg("iP",["P0","P1","P2","P3"].map(x=>[x,x]),s.priority||"P2")):""))+
      '<div class="sgroup" style="padding-left:0">Начинается после</div><div class="row" style="flex-wrap:wrap">'+(s.after.length?s.after.map(a=>'<span class="schip">'+esc(a)+' <button class="ib xs" data-un="'+esc(a)+'">'+icon("close")+'</button></span>').join(""):'<span class="schip s-done">события</span>')+'</div>';
    $("#iDel").onclick=()=>{steps=steps.filter(x=>x!==s);steps.forEach(x=>x.after=x.after.filter(a=>a!==s.id));sel=TRIG;draw();};
    $("#iId").onchange=e=>{const v=e.target.value.trim();if(!/^[a-zA-Z0-9_-]{1,64}$/.test(v)||steps.some(x=>x!==s&&x.id===v)){toast("ID: латиница, цифры, _ и -, без повторов");e.target.value=s.id;return;}steps.forEach(x=>x.after=x.after.map(a=>a===s.id?v:a));s.id=v;sel=v;draw();};
    if($("#iT"))$("#iT").onchange=e=>{s.task=e.target.value;draw();};if(s.type==="dispatch")$("#iV").onchange=e=>{s.requireVerified=e.target.checked;draw();};
    if($("#iTi")){$("#iTi").oninput=e=>{s.title=e.target.value;};$("#iTi").onchange=draw;}
    onSeg("iP",v=>{s.priority=v;draw();});
    $$("[data-un]").forEach(b=>b.onclick=()=>{s.after=s.after.filter(a=>a!==b.dataset.un);draw();});};
  $$("[data-add]").forEach(b=>b.onclick=()=>{const type=b.dataset.add;let i=steps.length+1;while(steps.some(x=>x.id==="step"+i))i++;
    const prev=steps.find(x=>x.id===sel);const s={id:"step"+i,type,after:prev?[prev.id]:[],...(type==="record"?{title:"",priority:"P2"}:type==="approval"?{title:""}:{task:"",requireVerified:true})};steps.push(s);sel=s.id;draw();});
  $("#wfBack").onclick=back;$("#wfTitle").oninput=e=>{w.title=e.target.value;};$("#wfOn").onchange=e=>{w.enabled=e.target.checked;};
  if($("#wfDel"))$("#wfDel").onclick=safe(async()=>{if(confirm("Удалить сценарий?")){await api("/api/ops/workflows/"+enc(w.id),{method:"DELETE"});back();}});
  $("#wfSave").onclick=safe(async()=>{
    const r=await api("/api/ops/workflows/"+(w.id?enc(w.id):"new"),{method:"PUT",body:{title:$("#wfTitle").value,event:w.event,source:w.source||"admin",condition:w.condition||null,enabled:$("#wfOn").checked,
      steps:steps.map(({id,type,after,title,priority,task,requireVerified})=>type==="dispatch"?{id,type,after,task,requireVerified:!!requireVerified}:type==="record"?{id,type,after,title,priority}:{id,type,after,title})}});
    if(!w.id&&r?.id&&localStorage["wfpos:new"]){localStorage["wfpos:"+r.id]=localStorage["wfpos:new"];delete localStorage["wfpos:new"];}
    toast("Сохранено");back();});
  draw();
}

window.userTasksPage=()=>tasksPage().catch(e=>{if(location.hash.slice(1)==="tasks")page("Мои задачи","",'<div class="errbox">'+esc(e.message)+'</div>');});
window.enginesPage=()=>enginesPage().catch(e=>page("Движки","",'<div class="errbox">'+esc(e.message)+'</div>'));
})();
