const fs=require('fs'),vm=require('vm'),assert=require('assert');
class E{
 constructor(tag){this.tagName=tag.toUpperCase();this.children=[];this.className='';this._text='';this.value='';this.hidden=false;this.disabled=false;this.style={};this.scrollHeight=100;this.scrollTop=0;this.clientHeight=100;}
 append(...nodes){for(const x of nodes)this.children.push(x);}
 replaceChildren(...nodes){this.children=[];this._text='';this.append(...nodes);}
 set textContent(t){this._text=String(t);this.children=[];}
 get textContent(){return this._text+this.children.map(x=>typeof x==='string'?x:x.textContent).join('');}
 focus(){}
}
const ids={};const html=fs.readFileSync(require('path').join(__dirname,'../ui/index.html'),'utf8');
for(const m of html.matchAll(/id="([^"]+)"/g))ids[m[1]]=new E('div');
const document={getElementById:id=>ids[id],createElement:tag=>new E(tag),createTextNode:s=>{const e=new E('#text');e.textContent=s;return e},querySelectorAll:()=>[]};
let notes=[],recall=true;let state=[{id:1,request_id:'legacy:1',question:'Обучение Python',answer:'## План\n\n| Тема | Практика |\n| --- | --- |\n| Python | Вывод |\n\n```python\nprint(1)\n```',status:'complete'}],seq=1,requests=[];
const snap=()=>({session:1,sessions:[{id:1,title:'Обучение Python',pinned:false}],turns:JSON.parse(JSON.stringify(state)),has_older:false});
const context=vm.createContext({document,console,Date,Math,setTimeout,clearTimeout,requestAnimationFrame:fn=>fn(),crypto:require('crypto').webcrypto});
context.window=context;
context.webkit={messageHandlers:{desktop:{postMessage({id,payload:p}){
 requests.push(p.action);
 if(p.action==='memory_list'){setTimeout(()=>context.receiveDesktop(id,{memory:notes,recall}),1);}
 else if(p.action==='memory_add'){notes.push({id:1,note:p.note,scope:p.scope});setTimeout(()=>context.receiveDesktop(id,{memory:notes,recall}),1);}
 else if(p.action==='memory_delete'){notes=notes.filter(x=>x.id!==p.id);setTimeout(()=>context.receiveDesktop(id,{memory:notes,recall}),1);}
 else if(p.action==='memory_settings'){recall=p.enabled;setTimeout(()=>context.receiveDesktop(id,{memory:notes,recall}),1);}
 else if(p.action==='history_search'){setTimeout(()=>context.receiveDesktop(id,{matches:[{session:1,request_id:'legacy:1',title:'Обучение Python',snippet:'Python',created:'2026-12-17'}]}),1);}
 else if(p.action==='history_focus'){setTimeout(()=>context.receiveDesktop(id,{...snap(),focused_request_id:p.request_id}),1);}
 else if(p.action==='enqueue'){state.push({id:++seq,request_id:p.request_id,question:p.text,answer:'',status:'queued'});setTimeout(()=>context.receiveDesktop(id,snap()),10);}
 else if(p.action==='run'){
 const t=state.find(t=>t.request_id===p.request_id);t.status='running';
 setTimeout(()=>{
  if(t.question.startsWith('Выполни задачу:')){t.status='confirmation';t.answer='План подготовлен';t.agent={status:'waiting',steps:[{label:'Найти проект',state:'pending'},{label:'Проверить синтаксис',state:'pending'}],cancel_requested:false};}
  else {t.status='complete';t.answer='Готово: '+t.question;t.elapsed_ms=1234;t.model_metrics={model_load_ms:100,context_ms:22,generation_ms:900,context_tokens:60,generation_tps:12.5};}
  context.receiveDesktop(id,snap())
 },100);}
 else if(p.action==='resolve'){const t=state.find(t=>t.request_id===p.request_id);t.status='running';t.agent.status='running';t.agent.steps[0].state='running';
 setTimeout(()=>{t.status='complete';t.agent.status=t.agent.cancel_requested?'cancelled':'complete';t.agent.steps[0].state='verified';t.agent.steps[1].state=t.agent.cancel_requested?'skipped':'checked';context.receiveDesktop(id,snap());},1800);}
 else if(p.action==='agent_activity'){const t=state.find(t=>t.request_id===p.request_id);setTimeout(()=>context.receiveDesktop(id,{agent:t.agent}),1);}
 else if(p.action==='agent_cancel'){const t=state.find(t=>t.request_id===p.request_id);t.agent.cancel_requested=true;setTimeout(()=>context.receiveDesktop(id,{agent:t.agent}),1);}
 else setTimeout(()=>context.receiveDesktop(id,snap()),1);
}}}};
vm.runInContext(fs.readFileSync(require('path').join(__dirname,'../ui/app.js'),'utf8'),context);
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function all(e,p,arr=[]){if(p(e))arr.push(e);for(const n of e.children)all(n,p,arr);return arr;}
(async()=>{
 await sleep(20);
 assert(all(ids.turns,n=>n.tagName==='TABLE').length===1,'table renderer');
 assert(all(ids.turns,n=>n.tagName==='PRE').length===1,'code renderer');
 ids.input.value='Открой YouTube'; await context.submit();
 ids.input.value='А теперь найди в нём ролик про гонки'; await context.submit();
 await sleep(270);
 assert.deepStrictEqual(requests,['load','enqueue','run','enqueue','run']);
 const questions=all(ids.turns,n=>n.className==='question').map(e=>e.textContent);
 assert.deepStrictEqual(questions,['Обучение Python','Открой YouTube','А теперь найди в нём ролик про гонки']);
 assert(ids.turns.textContent.includes('Готово: А теперь найди в нём ролик про гонки'));
 assert(all(ids.turns,n=>n.tagName==='DETAILS'&&n.className==='turnTiming').length===2);
 assert(ids.turns.textContent.includes('12.5 ток/с'));assert(ids.turns.textContent.includes('Загрузка модели: 0.10 с'));
 const unsafe=context.markdown('<script>alert(1)</script>');
 assert(!all(unsafe,n=>n.tagName==='SCRIPT').length);
 assert(unsafe.textContent.includes('<script>'));
 await context.openMemory();
 assert(ids.dialogTitle.textContent.includes('Локальная память'));
 const field=all(ids.dialogBody,n=>n.tagName==='TEXTAREA')[0];field.value='Учусь Python';
 const save=all(ids.dialogBody,n=>n.tagName==='BUTTON'&&n.textContent==='Сохранить')[0];
 await save.onclick();assert(ids.dialogBody.textContent.includes('Учусь Python'));
 const checkbox=all(ids.dialogBody,n=>n.tagName==='INPUT')[0];checkbox.checked=false;await checkbox.onchange();
 assert.strictEqual(recall,false);
 const del=all(ids.dialogBody,n=>n.tagName==='BUTTON'&&n.textContent==='Удалить')[0];del.onclick();
 const approve=all(ids.dialogActions,n=>n.tagName==='BUTTON'&&n.textContent==='Удалить')[0];await approve.onclick();
 assert.strictEqual(notes.length,0);
 context.closeModal();context.openSearch();
 const search=all(ids.dialogBody,n=>n.tagName==='INPUT')[0];search.value='Python';
 await all(ids.dialogBody,n=>n.tagName==='BUTTON'&&n.textContent==='Найти')[0].onclick();
 const hit=all(ids.dialogBody,n=>n.className==='searchHit')[0];assert(hit.textContent.includes('Обучение Python'));await hit.onclick();
 assert.strictEqual(ids.latest.hidden,false);
 context.closeModal();ids.input.value='Найди проект и проверь синтаксис';
 ids.agentButton.onclick();assert(ids.input.value.startsWith('Выполни задачу: '));
 await context.submit();await sleep(130);
 assert(ids.turns.textContent.includes('Ожидает подтверждения'));
 assert(ids.turns.textContent.includes('Проверить синтаксис'));
 const confirm=all(ids.turns,n=>n.tagName==='BUTTON'&&n.textContent==='Подтвердить')[0];
 const resolving=confirm.onclick();await sleep(1050);
 const stop=all(ids.turns,n=>n.tagName==='BUTTON'&&n.textContent==='Остановить после шага')[0];assert(stop);
 await stop.onclick();assert(ids.turns.textContent.includes('Остановка запрошена'));
 await resolving;assert(ids.turns.textContent.includes('Остановлено'));assert(ids.turns.textContent.includes('Пропущено'));
 assert(all(ids.turns,n=>n.tagName==='DETAILS'&&n.className.includes('agentDone')).length===1,'finished agent details collapsed');
 assert(all(ids.turns,n=>n.tagName==='IMG'&&n.src==='Fomkins.png').length>0,'assistant logo');
 ids.recordMode.onclick();assert.strictEqual(ids.shell.className,'shell recording');assert.strictEqual(ids.currentTitle.textContent,'Текущий диалог');
 ids.recordMode.onclick();assert.strictEqual(ids.shell.className,'shell');
 state=[];context.apply(snap(),true);
 const starters=all(ids.turns,n=>n.className==='starter');assert.strictEqual(starters.length,4);
 const count=requests.length;starters[0].onclick();assert(ids.input.value.includes('Fomkins Demo'));assert.strictEqual(requests.length,count);
 assert(all(ids.turns,n=>n.className==='welcomeMark'&&n.src==='Fomkins.png').length===1);
 assert(html.includes('CFBundle')===false);
 console.log('UI DOM harness: queue, Markdown, safe text, memory add/delete/toggle and history search/focus and agent confirmation/progress/cancel, logo, history hiding, example buttons OK');
})().catch(e=>{console.error(e);process.exit(1)});
