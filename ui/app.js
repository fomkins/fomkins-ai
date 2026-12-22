'use strict';
const $=id=>document.getElementById(id);
let session=null, chats=[], turns=[], hasOlder=false, focusedRequest=null, queue=[], active=false, submitting=false, file=null, paths=[], cleanup=false, transientPlan=null, transientEntries=[], initializing=true;
const waiting=new Map();
let agentRID=null,agentPollTimer=null,recording=false;
let serial=0;
function host(payload){
  return new Promise((resolve,reject)=>{
    const id='call-'+Date.now()+'-'+(++serial);
    waiting.set(id,{resolve,reject});
    try { window.webkit.messageHandlers.desktop.postMessage({id,payload}); }
    catch(e){waiting.delete(id);reject(new Error('Связь с локальным ядром недоступна.'));}
  });
}
window.receiveDesktop=(id,result)=>{
  const p=waiting.get(id); if(!p)return; waiting.delete(id);
  if(result && result.error && !Array.isArray(result.turns))p.reject(new Error(result.error));else p.resolve(result||{});
};
function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;}
function button(text,cls,fn){const n=el('button',cls,text);n.type='button';n.onclick=fn;return n;}
function msg(text){$('notice').textContent=text||'';}
function copyText(text){host({action:'clipboard',text}).then(()=>msg('Скопировано.')).catch(e=>msg(e.message));}
function inline(parent,text){
  const rx=/(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\n]+\*|\[[^\]\n]+\]\([^\n)]+\))/g;
  let pos=0;
  for(const m of text.matchAll(rx)){parent.append(document.createTextNode(text.slice(pos,m.index)));let v=m[0],node;
    if(v.startsWith('`'))node=el('code','',v.slice(1,-1));else if(v.startsWith('**')||v.startsWith('__'))node=el('strong','',v.slice(2,-2));
    else if(v.startsWith('*'))node=el('em','',v.slice(1,-1));else{const i=v.indexOf('](');node=el('span','',v.slice(1,i)+' ('+v.slice(i+2,-1)+')');}
    parent.append(node);pos=m.index+v.length;
  }parent.append(document.createTextNode(text.slice(pos)));
}
function cells(line){return line.trim().replace(/^\||\|$/g,'').split('|').map(v=>v.trim());}
function separator(line){return /^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line);}
function markdown(text){
  const root=el('div','markdown');let lines=String(text||'').replace(/\r\n?/g,'\n').split('\n'),i=0;
  while(i<lines.length){
    const l=lines[i],t=l.trim();if(!t){i++;continue;}
    if(t.startsWith('```')){const lang=t.slice(3).trim()||'Код',buf=[];i++;while(i<lines.length&&!lines[i].trim().startsWith('```'))buf.push(lines[i++]);if(i<lines.length)i++;const b=el('div','codeBlock'),head=el('div','codeHead'),pre=el('pre'),code=el('code','',buf.join('\n'));head.append(el('span','',lang),button('Копировать','quiet',()=>copyText(buf.join('\n'))));pre.append(code);b.append(head,pre);root.append(b);continue;}
    if(i+1<lines.length&&l.includes('|')&&separator(lines[i+1])){const heads=cells(l),table=el('table'),thead=el('thead'),tr=el('tr');heads.forEach(v=>{const c=el('th');inline(c,v);tr.append(c);});thead.append(tr);table.append(thead);i+=2;const tb=el('tbody');while(i<lines.length&&lines[i].trim()&&lines[i].includes('|')){const vals=cells(lines[i++]),r=el('tr');heads.forEach((_,j)=>{const c=el('td');inline(c,vals[j]||'');r.append(c);});tb.append(r);}table.append(tb);const wrap=el('div','tableWrap');wrap.append(table);root.append(wrap);continue;}
    const h=t.match(/^(#{1,6})\s+(.+)$/);if(h){let n=el('h'+Math.min(4,h[1].length+1));inline(n,h[2]);root.append(n);i++;continue;}
    if(/^(-{3,}|\*{3,}|_{3,})$/.test(t)){root.append(el('hr'));i++;continue;}
    const list=t.match(/^([-*+]\s+|\d+[.)]\s+)(.+)$/);if(list){const ordered=/^\d/.test(list[1]),n=el(ordered?'ol':'ul');while(i<lines.length){const m=lines[i].trim().match(/^([-*+]\s+|\d+[.)]\s+)(.+)$/);if(!m||/^\d/.test(m[1])!==ordered)break;const li=el('li');inline(li,m[2]);n.append(li);i++;}root.append(n);continue;}
    if(t.startsWith('> ')){const n=el('blockquote');inline(n,t.slice(2));root.append(n);i++;continue;}
    const p=el('p');inline(p,l);i++;while(i<lines.length&&lines[i].trim()&&!/^(#|\s*```|\s*[-*+]\s+|\s*\d+[.)]\s+|\s*>\s|\s*---)/.test(lines[i])&&!(i+1<lines.length&&lines[i].includes('|')&&separator(lines[i+1]))){p.append(el('br'));inline(p,lines[i++]);}root.append(p);
  }return root;
}
function logo(cls){const img=el('img',cls);img.src='Fomkins.png';img.alt='Fomkins';return img;}
function assistant(answer,role='Fomkins AI'){const a=el('div','assistant'),b=el('div','assistantBody');a.append(logo('avatar'),b);const head=el('div','answerHead');head.append(el('div','role',role),button('Копировать','copyAnswer',()=>copyText(answer)));b.append(head,markdown(answer));return a;}
function terminal(s){return ['complete','error','partial','interrupted'].includes(s);}
function mergeTurn(t){const j=turns.findIndex(x=>x.id===t.id);if(j<0)turns.push(t);else{let old=turns[j];if((terminal(old.status)&&!terminal(t.status))||(old.status==='running'&&t.status==='queued')||(old.status==='confirmation'&&t.status==='running'))return;turns[j]=t;}}
function apply(r,reset=false){
  if(r.session!==undefined&&r.session!==session){session=r.session;reset=true;}
  if(reset){turns=[];focusedRequest=null;transientEntries=[];paths=[];cleanup=false;transientPlan=null;file=null;showAttachment();}
  if(r.focused_request_id)focusedRequest=r.focused_request_id;
  if(Array.isArray(r.sessions))chats=r.sessions;
  if(Array.isArray(r.turns)){r.turns.forEach(mergeTurn);turns.sort((a,b)=>a.id-b.id);hasOlder=reset?r.has_older:(hasOlder||r.has_older);}
  if(Array.isArray(r.paths)){paths=r.paths;cleanup=!!r.cleanup;}
  if(r.transient_answer)transientEntries.push({answer:r.transient_answer});
  render();if(r.error)msg(r.error);
}
function bottom(){const s=$('scroll');s.scrollTop=s.scrollHeight;}
function render(keep=false){const sc=$('scroll'),near=sc.scrollHeight-sc.scrollTop-sc.clientHeight<130;renderChats();renderTurns();renderResults();controls();if(!keep&&near)requestAnimationFrame(bottom);}
function renderChats(){
  const n=$('chatList');n.replaceChildren();for(const c of chats){const b=button('', 'chat'+(c.id===session?' active':''),()=>switchChat(c.id));b.disabled=busyNavigation();b.title=c.title;if(c.pinned)b.append(el('span','pin','◆'));b.append(el('span','chatTitle',c.title));n.append(b);}
  const c=chats.find(c=>c.id===session);$('currentTitle').textContent=recording?'Текущий диалог':c?.title||'Новый диалог';
}
const agentStates={waiting:'Ожидает подтверждения',running:'Выполняется',complete:'Завершено',blocked:'Нужен выбор',error:'Ошибка',cancelled:'Остановлено',interrupted:'Прервано'};
const stepStates={pending:'Ожидает',running:'Выполняется',verified:'Проверено',sent:'Запрос отправлен',checked:'Проверка завершена',blocked:'Нужен выбор',error:'Ошибка',skipped:'Пропущено',interrupted:'Прервано'};
function agentPanel(t){
  const a=t.agent,done=['complete','cancelled','error','blocked','interrupted'].includes(a.status),b=el(done?'details':'div','agentPanel'+(done?' agentDone':'')),head=el(done?'summary':'div','agentHeader');
  head.append(el('strong','',done?'Действия · '+(a.steps||[]).length:'План агента'),el('span','agentStatus',agentStates[a.status]||a.status));
  if(a.status==='running'){const stop=button(a.cancel_requested?'Остановка запрошена':'Остановить после шага','agentStop',async()=>{try{const r=await host({action:'agent_cancel',session,request_id:t.request_id});if(r.agent){t.agent=r.agent;render(true);}}catch(e){msg(e.message);}});stop.disabled=!!a.cancel_requested;head.append(stop);}
  const steps=el('div','agentSteps');
  (a.steps||[]).forEach((step,i)=>{const row=el('div','agentStep '+step.state),number=el('span','stepNumber',step.state==='verified'||step.state==='checked'?'✓':step.state==='error'?'!':String(i+1));
    const info=el('div','stepInfo'),title=el('div','stepTitle');title.append(el('span','',step.label||'Шаг'),el('small','',stepStates[step.state]||step.state));info.append(title);
    if(step.detail){const detail=el('div','stepDetail',String(step.detail).slice(0,240));detail.title=step.detail;info.append(detail);}row.append(number,info);steps.append(row);});
  b.append(head,steps);return b;
}
function stopAgentWatch(){agentRID=null;if(agentPollTimer!==null){clearTimeout(agentPollTimer);agentPollTimer=null;}}
function watchAgent(rid){
  stopAgentWatch();agentRID=rid;
  async function poll(){
    if(agentRID!==rid)return;
    try{const r=await host({action:'agent_activity',session,request_id:rid});
      if(agentRID!==rid)return;
      if(r.agent){const t=turns.find(t=>t.request_id===rid);if(t){t.agent=r.agent;render(true);}}
    }catch(_){}
    if(agentRID===rid)agentPollTimer=setTimeout(poll,1500);
  }
  agentPollTimer=setTimeout(poll,900);
}
function renderTurns(){
  const n=$('turns');n.replaceChildren();
  $('older').hidden=!hasOlder;$('latest').hidden=!focusedRequest;
  if(!turns.length&&!transientEntries.length){const e=el('div','empty');e.append(logo('welcomeMark'),el('strong','','Чем помочь?'),el('p','','Локальный ИИ для работы, файлов и программирования.'));
    const prompts=el('div','starterGrid');
    for(const [title,desc,question] of [
      ['Менеджер задач','Шаблон Python · открыть в VS Code','Создай приложение «Fomkins Demo» на Python для списка задач по шаблону на рабочем столе и открой его в VS Code'],
      ['Поиск видео','Открыть YouTube и поиск','Открой YouTube и найди там ролик про Python'],
      ['Сгенерировать код','Новый проект из нескольких файлов','Разработай на Python приложение для управления списком задач. Раздели код на несколько файлов: интерфейс, логика приложения и хранение данных. Создай проект на рабочем столе, размести все файлы по соответствующим папкам и открой готовый проект в VS Code.'],
      ['Локальная память','Сохранить полезный факт','Запомни, что я изучаю Python']
    ]){const b=button('','starter',()=>{$('input').value=question;resizeInput();$('input').focus();});b.disabled=initializing||!session;const descEl=el('small','',desc);b.append(el('strong','',title),descEl);prompts.append(b);}
    e.append(prompts);n.append(e);}
  for(const t of turns){const card=el('section','turn'+(t.request_id===focusedRequest?' focused':'')),u=el('div','user');card.id='message-'+t.id;u.append(el('div','role','Ты'),el('div','question',t.question));card.append(u);
    if(t.answer)card.append(assistant(t.answer));
    if(Number.isFinite(t.elapsed_ms)&&['complete','partial','error'].includes(t.status)){
      const duration='Обработка: '+(t.elapsed_ms/1000).toFixed(t.elapsed_ms<1000?2:1)+' с';
      const m=t.model_metrics;
      if(m){const d=el('details','turnTiming'),summary=el('summary','',duration+(Number.isFinite(m.generation_tps)?' · '+m.generation_tps+' ток/с':''));d.append(summary);
        const facts=[];for(const [key,label] of [['model_load_ms','Загрузка модели'],['context_ms','Подготовка контекста'],['generation_ms','Генерация']])if(Number.isFinite(m[key]))facts.push(label+': '+(m[key]/1000).toFixed(2)+' с');
        if(Number.isFinite(m.context_tokens))facts.push('Контекст: '+m.context_tokens+' токенов');
        if(m.memory_fallback)facts.push('Память не поместилась; использован исходный вопрос без повторной загрузки модели.');
        d.append(el('div','timingDetail',facts.join(' · ')));card.append(d);
      }else card.append(el('div','turnTiming',duration));
    }
    if(t.agent)card.append(agentPanel(t));
    if(['queued','running','interrupted','partial','error'].includes(t.status)){
      const s=el('div','task'+(t.status==='error'?' error':''));const labels={queued:'В очереди',running:'Выполняется локально…',interrupted:'Выполнение прервано',partial:'Ответ неполный',error:'Ошибка выполнения'};s.append(el('span','',labels[t.status]),el('span','spacer'));
      if(t.status==='queued'){s.append(button('Запустить','quiet',()=>schedule(t.request_id)),button('Отменить','quiet',()=>cancelQueued(t.request_id)));}
      if(['error','partial','interrupted'].includes(t.status))s.append(button('Повторить как новый запрос','quiet',()=>{$('input').value=t.question;$('input').focus();resizeInput();}));
      card.append(s);
    }
    if(t.status==='confirmation'){const p=el('div','pending');p.append(el('span','','Требуется твоё подтверждение'),button('Отмена','quiet',()=>resolve(t.request_id,false)),button('Подтвердить','primary',()=>resolve(t.request_id,true)));card.append(p);}
    n.append(card);
  }
  const tr=$('transient');tr.replaceChildren();for(const t of transientEntries){const card=el('section','turn');if(t.question){const u=el('div','user');u.append(el('div','role','Ты · локальный просмотр'),el('div','question',t.question));card.append(u);}if(t.answer)card.append(assistant(t.answer));tr.append(card);}
  if(transientPlan){const p=el('div','pending');p.append(el('span','','Требуется подтверждение действия'),button('Отмена','quiet',()=>{transientPlan=null;render();pump();}),button('Подтвердить','primary',()=>special({action:'confirm',plan:transientPlan},'Подтверждаю')));tr.append(p);}
}
function renderResults(){const n=$('results');n.replaceChildren();n.hidden=!paths.length;if(!paths.length)return;n.append(el('h3','','Результаты · '+paths.length));paths.forEach((path,k)=>{const row=el('div','resultItem'),label=el('div','resultName',String(k+1)+'. '+path.split('/').pop());label.append(el('small','',path));row.append(label,button('Finder','quiet',()=>special({action:'reveal',path})),button(cleanup?'В корзину…':'Копия на стол','quiet',()=>special({action:cleanup?'trash_request':'copy_request',path})));n.append(row);});}
function hasConfirm(){return turns.some(t=>t.status==='confirmation')||!!transientPlan;}
function busyNavigation(){return initializing||active||submitting||queue.length>0;}
function controls(){
  $('newChat').disabled=busyNavigation();$('chatMenu').disabled=busyNavigation()||!session;
  $('chatSearch').disabled=busyNavigation()||!session;$('memoryButton').disabled=initializing||!session;
  $('send').disabled=initializing||submitting||!session||!$('input').value.trim()||!!file&&active;
  $('attach').disabled=active||initializing;$('safari').disabled=initializing||!!file;$('agentButton').disabled=initializing||!session||!!file;
  $('status').textContent=initializing?'Загрузка…':active?'Выполняется локально'+(queue.length?' · в очереди '+queue.length:'…'):hasConfirm()?'Ожидает подтверждения':queue.length?'В очереди '+queue.length:'Готово';
  for(const b of document.querySelectorAll('.pending button,.resultItem button'))b.disabled=active;
}
function resizeInput(){const n=$('input');n.style.height='auto';n.style.height=Math.min(140,Math.max(52,n.scrollHeight))+'px';controls();}
function freshId(){if(typeof crypto!=='undefined'&&typeof crypto.randomUUID==='function')return crypto.randomUUID();return 'req-'+Date.now()+'-'+Math.random().toString(36).slice(2);}
async function submit(){
  const q=$('input').value.trim();if(!q||!session||submitting||initializing)return;
  if(file){if(active)return;const part=Number($('part').value);if(!Number.isInteger(part)||part<1||part>100000){msg('Укажи корректный номер страницы или части.');return;}$('input').value='';resizeInput();await special({action:'document',path:file.path,question:q,part},'['+file.name+'] '+q);return;}
  if(!active&&paths.length){const m=q.match(/^(покажи|открой|скопируй|в корзину)\s+(?:файл\s+|папку\s+)?(?:№\s*)?(\d+)(?:\s+на (?:рабочий )?стол)?$/i);
    if(m){const i=Number(m[2])-1;if(i>=0&&i<paths.length){$('input').value='';resizeInput();const action=/^скопируй/i.test(m[1])?'copy_request':/^в корзину/i.test(m[1])?'trash_request':'reveal';if(action==='trash_request'&&!cleanup){msg('Сначала запроси кандидатов на очистку.');return;}await special({action,path:paths[i]},q);return;}}}
  const sid=session,id=freshId();submitting=true;$('input').value='';resizeInput();msg('');
  try{const r=await host({action:'enqueue',session:sid,request_id:id,text:q});apply(r,!!focusedRequest);queue.push(id);bottom();}
  catch(e){msg(e.message);if(!$('input').value)$('input').value=q;}
  finally{submitting=false;resizeInput();render();pump();}
}
function schedule(id){if(!queue.includes(id))queue.push(id);render();pump();}
async function pump(){
  if(active||initializing||submitting||hasConfirm()||!queue.length)return;
  const id=queue.shift(),t=turns.find(x=>x.request_id===id);
  if(!t||t.status!=='queued'){pump();return;}
  active=true;t.status='running';render();bottom();if(t.agent||/^\s*(?:агент|выполни задачу|выполни по шагам|составь план и выполни)\s*[:—-]|(?:разработай|сгенерируй|напиши|собери|найди|проверь|открой|покажи|создай).*(?:проект|приложение|скрипт|python)|(?:теперь|дальше) (?:открой|проверь|покажи) его|(?: и | затем | потом |, )\s*(?:найди|покажи|создай|открой|запусти|проверь)/i.test(t.question))watchAgent(id);
  try{apply(await host({action:'run',session,request_id:id}));}
  catch(e){msg(e.message);try{const r=await host({action:'load',session});apply(r,true);}catch(_){}}
  finally{stopAgentWatch();active=false;render();pump();}
}
async function resolve(id,accepted){if(active)return;active=true;render();if(accepted&&turns.find(t=>t.request_id===id)?.agent)watchAgent(id);try{apply(await host({action:'resolve',session,request_id:id,accepted}));}catch(e){msg(e.message);}finally{stopAgentWatch();active=false;render();pump();}}
async function cancelQueued(id){queue=queue.filter(x=>x!==id);try{apply(await host({action:'cancel_queued',session,request_id:id}));}catch(e){msg(e.message);}render();pump();}
async function switchChat(id){if(id===session||busyNavigation())return;try{msg('');apply(await host({action:'switch',session,target:id}),true);bottom();}catch(e){msg(e.message);}}
async function newChat(){if(busyNavigation())return;try{msg('');apply(await host({action:'new',session}),true);$('input').focus();}catch(e){msg(e.message);}}
async function special(payload,question=''){
  if(active)return;active=true;const previousPlan=transientPlan;transientPlan=null;render();
  try{const r=await host({...payload,session});if(r.answer||r.error)transientEntries.push({question,answer:r.answer||r.error});if(Array.isArray(r.paths)){paths=r.paths;cleanup=!!r.cleanup;}if(r.confirm)transientPlan=r.confirm;}
  catch(e){transientEntries.push({question,answer:'Ошибка: '+e.message});if(payload.action==='confirm')transientPlan=null;}
  finally{active=false;render();bottom();pump();}
}
function showAttachment(){ $('attachment').hidden=!file;$('filename').textContent=file?.name||'';$('part').value='1';$('input').placeholder=file?'Задай вопрос о документе…':'Напиши сообщение…';controls();}
function modal(title,content,buttons){$('dialogTitle').textContent=title;$('dialogBody').replaceChildren(content);$('dialogActions').replaceChildren(...buttons);$('dialogOverlay').hidden=false;}
function closeModal(){$('dialogOverlay').hidden=true;}
async function manageChat(action,data){closeModal();try{apply(await host({action,session,target:session,...data}),action==='delete_chat');}catch(e){msg(e.message);}}
function menu(){const c=chats.find(c=>c.id===session);if(!c)return;const body=el('p','',c.title);modal('Управление диалогом',body,[button('Закрыть','quiet',closeModal),button(c.pinned?'Открепить':'Закрепить','quiet',()=>manageChat('pin_chat',{pinned:!c.pinned})),button('Переименовать','quiet',()=>{const f=el('input');f.value=c.title;f.maxLength=80;modal('Название диалога',f,[button('Отмена','quiet',closeModal),button('Сохранить','primary',()=>{if(f.value.trim())manageChat('rename_chat',{title:f.value.trim()});})]);f.focus();}),button('Удалить…','danger',()=>modal('Удалить диалог?',el('p','','История этого диалога будет удалена. Модель и файлы останутся.'),[button('Отмена','quiet',closeModal),button('Удалить','danger',()=>manageChat('delete_chat',{confirmed:true}))]))]);}
async function openMemory(){
  try{memoryDialog(await host({action:'memory_list',session}));}catch(e){msg(e.message);}
}
function memoryDialog(r){
  const body=el('div','dialogContent');
  const label=el('label','memoryToggle'),check=el('input');check.type='checkbox';check.checked=!!r.recall;
  label.append(check,el('span','','Использовать сохранённые записи и релевантную старую историю текущего диалога в ответах модели.'));
  const explanation=el('div','dialogNotice','Записи сохраняются только по твоей просьбе или через эту форму. Не сохраняй пароли и ключи.');
  const form=el('div','noteForm'),field=el('textarea');field.placeholder='Что нужно запомнить?';field.maxLength=500;
  const scope=el('select');const global=el('option','','Все диалоги');global.value='global';const local=el('option','','Этот диалог');local.value='chat';scope.append(global,local);
  const error=el('div','dialogNotice');
  const save=button('Сохранить','primary',async()=>{if(!field.value.trim()){error.textContent='Введи запись.';return;}save.disabled=true;try{memoryDialog(await host({action:'memory_add',session,note:field.value,scope:scope.value||'global'}));}catch(e){error.textContent=e.message;save.disabled=false;}});
  form.append(field,scope,save);
  check.onchange=async()=>{check.disabled=true;try{const result=await host({action:'memory_settings',session,enabled:check.checked});memoryDialog(result);}catch(e){error.textContent=e.message;check.checked=!check.checked;check.disabled=false;}};
  const list=el('div','dialogList'),notes=r.memory||[];
  if(!notes.length)list.append(el('div','dialogNotice','Сохранённых записей пока нет.'));
  for(const n of notes){const item=el('div','noteItem'),text=el('div','noteBody');text.append(el('small','',('#'+n.id+' · '+(n.scope==='global'?'Все диалоги':'Этот диалог'))),el('span','',n.note));
    item.append(text,button('Удалить','quiet',()=>{
      modal('Удалить запись из памяти?',el('p','',n.note),[button('Отмена','quiet',openMemory),button('Удалить','danger',async()=>{try{memoryDialog(await host({action:'memory_delete',session,id:n.id,confirmed:true}));}catch(e){closeModal();msg(e.message);}})]);
    }));list.append(item);}
  body.append(label,explanation,form,error,list);
  modal('Локальная память · '+notes.length,body,[button('Закрыть','quiet',closeModal)]);
}
function openSearch(){
  const body=el('div','dialogContent'),form=el('div','searchForm'),field=el('input');field.placeholder='Слово или фраза';field.maxLength=120;
  const list=el('div','dialogList'),notice=el('div','dialogNotice','Поиск по сохранённой переписке, включая старые диалоги.');
  const find=button('Найти','primary',async()=>{if(field.value.trim().length<2){notice.textContent='Введи хотя бы 2 символа.';return;}const q=field.value;find.disabled=true;list.replaceChildren();notice.textContent='Ищу…';
    try{const r=await host({action:'history_search',session,query:q});const matches=r.matches||[];notice.textContent=matches.length?'Найдено: '+matches.length+(matches.length===40?' (первые 40)':''):'Совпадений нет.';
      for(const hit of matches){const b=button('','searchHit',async()=>{try{closeModal();apply(await host({action:'history_focus',session,target:hit.session,request_id:hit.request_id}),true);const turn=turns.find(t=>t.request_id===hit.request_id);if(turn)requestAnimationFrame(()=>document.getElementById('message-'+turn.id)?.scrollIntoView?.({block:'center'}));}catch(e){msg(e.message);}});
        b.append(el('small','',hit.created||''),el('strong','',hit.title||'Диалог'),el('span','',hit.snippet||''));list.append(b);}
    }catch(e){notice.textContent=e.message;}finally{find.disabled=false;}});
  field.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();find.click();}};
  form.append(field,find);body.append(form,notice,list);modal('Поиск по диалогам',body,[button('Закрыть','quiet',closeModal)]);field.focus();
}
$('recordMode').onclick=()=>{recording=!recording;$('shell').className=recording?'shell recording':'shell';$('recordMode').textContent=recording?'Показать историю':'Скрыть историю';$('recordMode').setAttribute?.('aria-pressed',String(recording));render(true);};
$('chatSearch').onclick=openSearch;$('memoryButton').onclick=openMemory;
$('agentButton').onclick=()=>{const f=$('input');if(!/^\s*(?:агент|выполни задачу)\s*:/i.test(f.value))f.value='Выполни задачу: '+f.value;resizeInput();f.focus();};
$('latest').onclick=async()=>{try{apply(await host({action:'load',session}),true);bottom();}catch(e){msg(e.message);}};
$('newChat').onclick=newChat;$('chatMenu').onclick=menu;$('send').onclick=submit;$('input').oninput=resizeInput;$('input').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();submit();}};
$('attach').onclick=async()=>{try{const r=await host({action:'pick_file'});if(r.file){file=r.file;showAttachment();$('input').focus();}}catch(e){msg(e.message);}};
$('detach').onclick=()=>{file=null;showAttachment();};$('safari').onclick=()=>{$('input').value='Прочитай текущую страницу Safari';resizeInput();submit();};
$('older').onclick=async()=>{if(!turns.length)return;const sc=$('scroll'),h=sc.scrollHeight,top=sc.scrollTop;try{const r=await host({action:'history',session,before:turns[0].id});r.turns.forEach(mergeTurn);turns.sort((a,b)=>a.id-b.id);hasOlder=r.has_older;render(true);sc.scrollTop=top+sc.scrollHeight-h;}catch(e){msg(e.message);}};
async function start(){try{const r=await host({action:'load',recover:true});apply(r,true);bottom();}catch(e){msg(e.message);}finally{initializing=false;render();$('input').focus();}}
start();
