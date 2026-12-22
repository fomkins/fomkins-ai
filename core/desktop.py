"""Desktop V16: durable message journal, serial task queue, and bounded action chains."""
import argparse
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import router as core
import memory as memory
import agent as agent

v82=core.v82
base=core.base
PAGE_SIZE=100
VALID_ID=re.compile(r'^[A-Za-z0-9_-]{8,80}$')


def diagnostic_ask(db,session,question):
    # Same weights, generation settings, context budget and guards as installed V8.2.
    question=question.strip()
    if not question or len(question)>16000 or '<|' in question:
        raise ValueError('Некорректный запрос модели.')
    augmented,used=memory.augment(db,session,question)
    with tempfile.TemporaryDirectory(prefix='gpt-v16-chat-') as tmp:
        req,out=Path(tmp)/'request.json',Path(tmp)/'result.json'
        payload={'question':augmented,'pairs':v82.recent(db,session)}
        if used:payload['fallback_question']=question
        req.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf-8')
        # A context fallback happens inside this same worker, never reloading MLX.
        p=subprocess.run([sys.executable,str(Path(__file__).with_name('inference.py')),str(req),str(out)],
                         cwd=v82.ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=600)
        if p.returncode:
            raw=(p.stderr or b'').decode('utf-8','replace')
            detail=next((x.partition('[CHAT ERROR]')[2].strip() for x in reversed(raw.splitlines()) if '[CHAT ERROR]' in x),'')
            raise ValueError(f'Локальная модель завершилась с кодом {p.returncode}: '+(detail[:500] or 'не получен окончательный ответ; проверь установку модели.'))
        obj=json.loads(out.read_text(encoding='utf-8'))
    answer=obj.get('answer')
    if not isinstance(answer,str) or not answer.strip():
        raise ValueError('Модель не вернула текст ответа.')
    metrics=obj.get('metrics')
    if isinstance(metrics,dict):
        clean_metrics={k:metrics[k] for k in ('model_load_ms','context_ms','generation_ms','context_tokens','retained_pairs') if type(metrics.get(k)) is int and metrics[k]>=0}
        if type(metrics.get('memory_fallback')) is bool:clean_metrics['memory_fallback']=metrics['memory_fallback']
        if type(metrics.get('generation_tps')) in (int,float) and 0<metrics['generation_tps']<100000:clean_metrics['generation_tps']=metrics['generation_tps']
        active=db.execute("SELECT request_id FROM desktop_v16_turns WHERE session_id=? AND status='running'",(session,)).fetchone()
        if active and clean_metrics:
            with db:db.execute('INSERT INTO desktop_v172_model_metrics(request_id,metrics) VALUES (?,?) ON CONFLICT(request_id) DO UPDATE SET metrics=excluded.metrics',(active[0],json.dumps(clean_metrics)))
    print(answer,flush=True)
    if obj.get('truncated'):
        print('\n[Ответ неполный: достигнут лимит генерации. В контекст модели не добавлен.]',flush=True)
        return 1
    with db:
        db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(session,question,answer))
    return 0


def setup(db):
    core.setup(db)
    db.executescript('''
    CREATE TABLE IF NOT EXISTS desktop_v16_turns (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      session_id INTEGER NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
      request_id TEXT NOT NULL UNIQUE,
      question TEXT NOT NULL,
      answer TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL,
      pending_plan TEXT,
      created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS desktop_v16_session ON desktop_v16_turns(session_id,id);
    CREATE TABLE IF NOT EXISTS desktop_v16_sync (
      session_id INTEGER PRIMARY KEY REFERENCES chat_sessions(id) ON DELETE CASCADE,
      last_turn INTEGER NOT NULL DEFAULT 0
    );
    ''')
    db.commit()
    memory.setup(db)
    agent.setup(db)
    # Separate table avoids rewriting existing history schema and preserves rollback compatibility.
    db.execute('''CREATE TABLE IF NOT EXISTS desktop_v172_timings(
        request_id TEXT PRIMARY KEY REFERENCES desktop_v16_turns(request_id) ON DELETE CASCADE,
        elapsed_ms INTEGER NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS desktop_v172_model_metrics(
        request_id TEXT PRIMARY KEY REFERENCES desktop_v16_turns(request_id) ON DELETE CASCADE,
        metrics TEXT NOT NULL
    )''')
    db.commit()


def session_for(db,req):
    return core.require_session(db,req.get('session') or v82.latest_session(db))


def watermark(db,session):
    ident=db.execute('SELECT COALESCE(MAX(id),0) FROM chat_turns WHERE session_id=?',(session,)).fetchone()[0]
    db.execute('INSERT INTO desktop_v16_sync(session_id,last_turn) VALUES (?,?) ON CONFLICT(session_id) DO UPDATE SET last_turn=MAX(last_turn,excluded.last_turn)',(session,ident))


def import_history(db,session):
    # An active V16 action may write legacy chat_turns before finishing its journal row.
    # Do not import them a second time from a concurrent enqueue.
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM desktop_v16_turns WHERE session_id=? AND status='running'",(session,)).fetchone():
            return
        row=db.execute('SELECT last_turn FROM desktop_v16_sync WHERE session_id=?',(session,)).fetchone()
        last=row[0] if row else 0
        for ident,q,a in db.execute('SELECT id,question,answer FROM chat_turns WHERE session_id=? AND id>? ORDER BY id',(session,last)).fetchall():
            db.execute("INSERT OR IGNORE INTO desktop_v16_turns(session_id,request_id,question,answer,status) VALUES (?,?,?,?,'complete')",(session,'legacy:'+str(ident),q,a))
        watermark(db,session)


def rows(db,session,before=None):
    if before is not None and (type(before) is not int or before<1):
        raise ValueError('Некорректная страница истории.')
    items=db.execute('SELECT t.id,t.request_id,t.question,t.answer,t.status,t.created,a.status,a.events,a.cancel_requested,m.elapsed_ms,g.metrics FROM desktop_v16_turns t LEFT JOIN desktop_v162_agent a ON a.request_id=t.request_id AND a.session_id=t.session_id LEFT JOIN desktop_v172_timings m ON m.request_id=t.request_id LEFT JOIN desktop_v172_model_metrics g ON g.request_id=t.request_id WHERE t.session_id=? AND (? IS NULL OR t.id<?) ORDER BY t.id DESC LIMIT ?',
                     (session,before,before,PAGE_SIZE+1)).fetchall()
    more=len(items)>PAGE_SIZE
    turns=[]
    for i,r,q,a,s,t,astatus,events,cancel,ms,metrics in reversed(items[:PAGE_SIZE]):
        item=dict(id=i,request_id=r,question=q,answer=a,status=s,created=t)
        if astatus is not None:item['agent']=dict(status=astatus,steps=json.loads(events),cancel_requested=bool(cancel))
        if ms is not None:item['elapsed_ms']=ms
        if metrics is not None:item['model_metrics']=json.loads(metrics)
        turns.append(item)
    return dict(turns=turns,has_older=more)


def session_list(db):
    result=db.execute("""SELECT s.id,COALESCE(m.title,
        (SELECT question FROM desktop_v16_turns WHERE session_id=s.id ORDER BY id LIMIT 1),
        (SELECT question FROM chat_turns WHERE session_id=s.id ORDER BY id LIMIT 1),'Новый чат'),
        COALESCE(m.pinned,0) FROM chat_sessions s
        LEFT JOIN desktop_chat_meta m ON m.session_id=s.id
        ORDER BY COALESCE(m.pinned,0) DESC,s.id DESC""").fetchall()
    return [dict(id=i,title=' '.join(t.split())[:80] or 'Новый чат',pinned=bool(p)) for i,t,p in result]


def snapshot(db,session,**kw):
    return dict(session=session,sessions=session_list(db),**rows(db,session),**kw)


def request_id(req):
    r=req.get('request_id')
    if not isinstance(r,str) or not VALID_ID.fullmatch(r):
        raise ValueError('Некорректный идентификатор сообщения.')
    return r


def queue(db,session,req):
    q=req.get('text')
    if not isinstance(q,str) or not q.strip() or len(q)>4000 or '<|' in q:
        raise ValueError('Сообщение должно содержать от 1 до 4000 символов.')
    r=request_id(req)
    import_history(db,session)
    with db:
        existing=db.execute('SELECT session_id,question FROM desktop_v16_turns WHERE request_id=?',(r,)).fetchone()
        if existing and existing!=(session,q.strip()): raise ValueError('Идентификатор уже использован.')
        db.execute("INSERT OR IGNORE INTO desktop_v16_turns(session_id,request_id,question,status) VALUES (?,?,?,'queued')",(session,r,q.strip()))
    return snapshot(db,session,queued=r)


# Typed steps for a bounded, prevalidated sequence. No model-generated commands.
CHAIN_SPLIT=re.compile(r'(?:\s*[,;]\s*(?:(?:а\s+)?(?:затем|потом|после\s+этого)\s+)?|\s+(?:и\s+(?:затем\s+|потом\s+)?|затем\s+|потом\s+|после\s+этого\s+))(?=(?:открой|создай|найди|поищи|покажи|удали|выключи|запусти|скопируй|установи|перемести|отправь)\b)',re.I)
FINDER_REFERENCE=re.compile(r'^покажи\s+(?:его|е[её]|найденный\s+файл|этот\s+файл|найденную\s+папку)\s+в\s+(?:finder|файндере)[.!? ]*$',re.I)


def classify_step(part,context,home,previous=None,service=None):
    v11=core.safari.v11
    part=agent.normalize_command(part)
    folder=base.folder_request(part)
    if folder and folder.get('kind')=='mkdir':
        safe=v11.validate_plan(folder)
        base.root_for(safe['area'],home)
        return safe
    if FINDER_REFERENCE.fullmatch(part):
        return {'kind':'reveal_found'} if previous in ('find','origin') else None
    folder=re.fullmatch(r'(?:открой|покажи) (?:папку )?(загрузки|документы|рабочий стол)[.!?]*',part,re.I)
    if folder:return dict(kind='folder_open',area={'загрузки':'downloads','документы':'documents','рабочий стол':'desktop'}[folder[1].casefold()])
    local=base.route(part)
    if local.get('kind')=='find':
        p=v11.validate_plan(local)
        if not p['name'].strip(): return None
        return p
    direct=core.contextual_browser_request(part,context,service) or core.browser_request(part,context)
    if direct and direct[0]:
        return {'kind':'browser','url':direct[0],'message':direct[1]}
    if re.fullmatch(r'(?:открой|запусти) .+',part,re.I):
        alias=part.split(' ',1)[1].rstrip('.!?').casefold()
        if alias in agent.APP_ALIASES:return dict(kind='open_app',name=agent.normalize_app(alias))
    matched=v11.fast_route(part)
    if matched and matched.get('kind') in ('origin','open_app'):
        p=v11.validate_plan(matched)
        if p['kind']=='open_app':
            v11.app_path(p['name'])  # validate installed application before any step
        return p
    return None


def action_chain(db,session,text,home,rid=None):
    parts=CHAIN_SPLIT.split(text)
    if len(parts)<2:return None
    if not re.match(r'^\s*(?:(?:пожалуйста|давай|ну)[,\s]+)*(?:открой|создай|найди|поищи|покажи|запусти)\b',parts[0],re.I):
        return None  # ordinary prose/questions still reach the model
    if len(parts)>6:return dict(session=session,answer='Раздели запрос на группы до шести действий.')
    context=core.context_in_chat(db,session)
    service=core.search.current(db,session)
    # Preserve the optimized single navigation for "open YouTube and search".
    if len(parts)==2 and core.browser_request(parts[0]) and core.contextual_browser_request(text,context,service) is not None:
        return None
    plan=[]
    for part in parts:
        step=classify_step(part.strip(),context,home,plan[-1]['kind'] if plan else None,service)
        if not step:
            return dict(session=session,answer='В этой цепочке есть непроверенный шаг. Ничего не выполнено. Отправь отдельные команды.')
        plan.append(step)
        if step['kind']=='browser':
            context=core.youtube_url(step['url']);service=core.search.service_for(step['url'])
    if not rid:raise ValueError('Нет идентификатора цепочки действий.')
    result=agent.execute(db,session,rid,plan,home,allow_direct=True)
    # Store only the original request and concise result in the legacy context.
    with db:db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(session,text,result['answer']))
    return result


def finish(db,session,r,result,elapsed_ms=None):
    answer=result.get('answer') or result.get('error') or 'Готово.'
    plan=result.get('confirm')
    status='confirmation' if isinstance(plan,dict) else ('error' if result.get('error') else ('partial' if result.get('status')==1 else 'complete'))
    with db:
        db.execute('UPDATE desktop_v16_turns SET answer=?,status=?,pending_plan=? WHERE session_id=? AND request_id=?',
                   (answer,status,json.dumps(plan,ensure_ascii=False) if isinstance(plan,dict) else None,session,r))
        if elapsed_ms is not None and status in ('complete','partial','error'):
            db.execute('INSERT INTO desktop_v172_timings(request_id,elapsed_ms) VALUES (?,?) ON CONFLICT(request_id) DO UPDATE SET elapsed_ms=excluded.elapsed_ms',(r,elapsed_ms))
        if result.pop('_agent_context',False) and status=='complete':
            q=db.execute('SELECT question FROM desktop_v16_turns WHERE request_id=?',(r,)).fetchone()[0]
            db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(session,q,answer))
        watermark(db,session)
    result.pop('history',None); result.pop('sessions',None); result.pop('session',None)
    result.pop('confirm',None)
    return snapshot(db,session,finished=r,**result)


def run_queued(db,session,req,home):
    r=request_id(req)
    with db:
        # Acquire a write lock before inspecting the global worker state.
        db.execute('UPDATE desktop_v16_sync SET last_turn=last_turn WHERE session_id=?',(session,))
        row=db.execute('SELECT question,status FROM desktop_v16_turns WHERE session_id=? AND request_id=?',(session,r)).fetchone()
        if not row or row[1]!='queued': raise ValueError('Сообщение отсутствует или уже обработано.')
        if db.execute("SELECT 1 FROM desktop_v16_turns WHERE status='running'").fetchone():
            raise ValueError('Другое задание ещё выполняется.')
        if db.execute("SELECT 1 FROM desktop_v16_turns WHERE session_id=? AND status='confirmation'",(session,)).fetchone():
            raise ValueError('Сначала подтверди или отмени ожидающее действие.')
        db.execute("UPDATE desktop_v16_turns SET status='running' WHERE request_id=?",(r,))
        db.execute("DELETE FROM desktop_v172_timings WHERE request_id=?",(r,))
        db.execute("DELETE FROM desktop_v172_model_metrics WHERE request_id=?",(r,))
    q=row[0]
    started=time.monotonic()
    try:
        # Ordinary chat and the previous action system still use the same local worker.
        # <| markers, folder validation and prior confirmation rules are unchanged.
        result=memory.command(db,session,q)
        if q.strip().casefold().rstrip('?! .') in ('что ты умеешь','какие у тебя команды','покажи команды','помощь','/help'):
            result=dict(answer="""**Что могу сделать на этом Mac**

- «Открой загрузки и покажи документы»
- «Открой GitHub в Safari», затем «Найди там проекты на Python»
- «Разработай приложение на Python для списка задач на рабочем столе и открой его в VS Code»
- «Создай менеджер задач на Python по шаблону на рабочем столе»
- «Проверь синтаксис проекта», затем «Покажи его в Finder»
- «Запомни, что я изучаю Python»

В режиме «Агент» можно предложить план для сложного запроса. Для чтения документа выбери «Файл». Код новых проектов автоматически не запускается.""")
        if result is None: result=agent.propose(db,session,r,q,home)
        if result is None:
            action_text=agent.normalize_command(q)
            result=action_chain(db,session,action_text,home,r)
        if result is None:
            # Preserve newlines and exact wording of ordinary conversation; only normalize actual browser commands.
            normalized=agent.normalize_command(q)
            routed=(core.contextual_browser_request(normalized,core.context_in_chat(db,session),core.search.current(db,session)) or core.browser_request(normalized) or core.search.local_plan(normalized))
            result=core.handle(db,dict(action='send',session=session,text=normalized if routed is not None else q),home)
    except Exception as exc:
        agent.abort(db,session,r,exc)
        result=dict(session=session,error=str(exc)[:1200])
    return finish(db,session,r,result,round((time.monotonic()-started)*1000))


def confirmation(db,session,req,home):
    r=request_id(req)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM desktop_v16_turns WHERE status='running'").fetchone():
            raise ValueError("Другое задание выполняется.")
        row=db.execute('SELECT answer,pending_plan,status FROM desktop_v16_turns WHERE session_id=? AND request_id=?',(session,r)).fetchone()
        if not row or row[2]!='confirmation' or not row[1]: raise ValueError('Нет ожидающего подтверждения.')
        if req.get('accepted') is not True:
            db.execute("UPDATE desktop_v16_turns SET answer=?,status='complete',pending_plan=NULL WHERE request_id=?",(row[0]+'\n\nДействие отменено.',r))
            agent.cancel_waiting(db,session,r)
            return snapshot(db,session)
        plan=json.loads(row[1])
        db.execute("UPDATE desktop_v16_turns SET status='running',pending_plan=NULL WHERE request_id=?",(r,))
    try:
        if plan.get('kind')=='agent_plan':
            result=agent.confirm(db,session,r,plan,home)
        else:result=core.handle(db,dict(action='confirm',session=session,plan=plan),home)
    except Exception as exc:
        agent.abort(db,session,r,exc)
        result=dict(session=session,error=str(exc)[:1200])
    if plan.get('kind')=='safari_read':
        # The existing privacy boundary forbids persisting the document/page analysis.
        transient=result.get('answer','')
        saved=finish(db,session,r,dict(session=session,answer='Анализ страницы выполнен локально. Его содержание не сохранено в истории.') if transient else result)
        if transient: saved['transient_answer']=transient
        return saved
    msg=result.get('answer') or result.get('error','')
    result['answer']=msg if plan.get('kind')=='agent_plan' else row[0]+'\n\n'+msg
    if plan.get('kind')=='agent_plan':result['_agent_context']=True
    return finish(db,session,r,result)


def handle(db,req,home=None):
    setup(db)
    session=session_for(db,req); action=req.get('action','load')
    if action=='load':
        if req.get('recover') is True:
            # Crash recovery does not repeat external operations.
            agent.recover(db)
            with db:
                interrupted=db.execute("SELECT DISTINCT session_id FROM desktop_v16_turns WHERE status='running'").fetchall()
                db.execute("UPDATE desktop_v16_turns SET status='interrupted',answer=CASE WHEN answer='' THEN 'Предыдущее выполнение прервано. Не повторено автоматически.' ELSE answer END,pending_plan=NULL WHERE status='running'")
                # Keep the watermark conservative: do not duplicate completed action turns from an interrupted run.
                for (s,) in interrupted: watermark(db,s)
        import_history(db,session)
        return snapshot(db,session)
    if action=='agent_activity':
        return dict(agent=agent.status(db,session,request_id(req)))
    if action=='agent_cancel':
        return dict(agent=agent.cancel(db,session,request_id(req)))
    if action=='memory_list':
        return dict(memory=memory.list_notes(db,session),recall=memory.enabled(db))
    if action=='memory_add':
        ident,_=memory.add(db,session,req.get('note'),req.get('scope','global'))
        return dict(memory=memory.list_notes(db,session),recall=memory.enabled(db),saved=ident)
    if action=='memory_delete':
        if req.get('confirmed') is not True: raise ValueError('Подтверди удаление записи.')
        if not memory.delete(db,session,req.get('id')): raise ValueError('Запись не найдена.')
        return dict(memory=memory.list_notes(db,session),recall=memory.enabled(db))
    if action=='memory_settings':
        memory.set_enabled(db,req.get('enabled'))
        return dict(memory=memory.list_notes(db,session),recall=memory.enabled(db))
    if action=='history_search':
        return dict(matches=memory.history_search(db,req.get('query')))
    if action=='history_focus':
        target=core.require_session(db,req.get('target')); import_history(db,target)
        rid=req.get('request_id')
        if not isinstance(rid,str) or len(rid)>100: raise ValueError('Не найдено сообщение.')
        anchor=db.execute('SELECT id FROM desktop_v16_turns WHERE session_id=? AND request_id=?',(target,rid)).fetchone()
        if not anchor: raise ValueError('Сообщение не найдено; обнови поиск.')
        data=rows(db,target,anchor[0]+25)
        return dict(session=target,sessions=session_list(db),**data,focused_request_id=rid)
    if action=='history':
        return dict(session=session,**rows(db,session,req.get('before')))
    if action=='enqueue': return queue(db,session,req)
    if action=='run': return run_queued(db,session,req,home)
    if action=='resolve': return confirmation(db,session,req,home)
    if action=='cancel_queued':
        with db:
            db.execute("UPDATE desktop_v16_turns SET status='complete',answer='Задание отменено до запуска.' WHERE session_id=? AND request_id=? AND status='queued'",(session,request_id(req)))
        return snapshot(db,session)
    if action=='switch':
        target=core.require_session(db,req.get('target')); import_history(db,target)
        return snapshot(db,target)
    if action=='new':
        return snapshot(db,v82.new_session(db))
    if action in ('pin_chat','rename_chat','delete_chat'):
        if action=='delete_chat':
            target=core.require_session(db,req.get('target'))
            if req.get('confirmed') is not True: raise ValueError('Подтверди удаление.')
            with db:
                if db.execute("SELECT 1 FROM desktop_v16_turns WHERE session_id=? AND status='running'",(target,)).fetchone():
                    raise ValueError('Нельзя удалить выполняющийся диалог.')
                db.execute('DELETE FROM desktop_v17_project WHERE session_id=?',(target,))
                db.execute('DELETE FROM desktop_v162_agent WHERE session_id=?',(target,))
                db.execute('DELETE FROM desktop_v16_turns WHERE session_id=?',(target,))
                db.execute('DELETE FROM desktop_v16_sync WHERE session_id=?',(target,))
                db.execute('DELETE FROM desktop_v16_memory WHERE scope_session=?',(target,))
        r=core.handle(db,req,home)
        return snapshot(db,r['session'])
    # Attachment questions and explicit file-dialog operations are deliberately transient.
    if action in ('document','reveal','copy_request','trash_request','confirm'):
        r=core.handle(db,req,home)
        return r
    raise ValueError('Неизвестная операция.')


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.home=Path(self.temp.name)
        for area in ('Desktop','Downloads','Documents'): (self.home/area).mkdir()
        self.db=v82.connect(self.home/'history.sqlite3'); self.addCleanup(self.db.close)
        self.s=v82.latest_session(self.db); setup(self.db)
    def call(self,action,**kw):
        return handle(self.db,dict(action=action,session=self.s,**kw),self.home)
    def enqueue(self,q,r='12345678'):
        return self.call('enqueue',text=q,request_id=r)
    def test_history_import_and_pagination(self):
        for i in range(125):
            self.db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(self.s,f'q{i}',f'a{i}'))
        self.db.commit()
        first=self.call('load')
        self.assertEqual(len(first['turns']),100); self.assertTrue(first['has_older'])
        older=self.call('history',before=first['turns'][0]['id'])
        self.assertEqual(len(older['turns']),25)
        self.assertEqual(self.call('load')['turns'],first['turns'])
    def test_two_messages_do_not_merge(self):
        self.enqueue('Открой YouTube','request01'); self.enqueue('А теперь найди в нём ролик про гонки','request02')
        with patch.object(base,'open_mac') as op:
            self.call('run',request_id='request01')
            r=self.call('run',request_id='request02')
        self.assertEqual(len(r['turns']),2)
        self.assertEqual(op.call_count,2); self.assertIn('youtube.com/results?',r['turns'][1]['answer'])
        self.assertIn('А теперь',r['turns'][1]['question'])
        self.assertEqual(len(self.call('load')['turns']),2)
    def test_error_persisted_after_reload(self):
        self.enqueue('Вопрос')
        with patch.object(core,'handle',side_effect=ValueError('Ошибка проверки модели')):
            self.call('run',request_id='12345678')
        rows=self.call('load')['turns']; self.assertEqual(rows[0]['question'],'Вопрос')
        self.assertEqual(rows[0]['status'],'error'); self.assertIn('Ошибка',rows[0]['answer'])
    def test_retry_not_duplicate(self):
        self.enqueue('Открой YouTube'); self.enqueue('Открой YouTube')
        with patch.object(base,'open_mac') as op:
            self.call('run',request_id='12345678')
            with self.assertRaises(ValueError): self.call('run',request_id='12345678')
        self.assertEqual(op.call_count,1)
    def test_chains(self):
        self.enqueue('Создай папку Учёба на рабочем столе и открой YouTube')
        with patch.object(base,'open_mac') as op:
            r=self.call('run',request_id='12345678')
        self.assertTrue((self.home/'Desktop'/'Учёба').is_dir()); self.assertEqual(op.call_count,1)
        self.assertIn('Шаг 2',r['turns'][0]['answer'])
    def test_chain_unknown_no_action(self):
        self.enqueue('Открой YouTube и удали файлы')
        with patch.object(base,'open_mac') as op:
            r=self.call('run',request_id='12345678')
        op.assert_not_called(); self.assertIn('Ничего не выполнено',r['turns'][0]['answer'])
    def test_queue_recovery(self):
        self.enqueue('Открой YouTube')
        self.db.execute("UPDATE desktop_v16_turns SET status='running'"); self.db.commit()
        r=self.call('load',recover=True); self.assertEqual(r['turns'][0]['status'],'interrupted')
    def test_cancel_queue(self):
        self.enqueue('Открой YouTube')
        self.call('cancel_queued',request_id='12345678')
        self.assertEqual(self.call('load')['turns'][0]['status'],'complete')
    def test_confirmation_must_use_saved_plan(self):
        self.enqueue('Вопрос')
        with patch.object(core,'handle',return_value=dict(session=self.s,answer='Подтвердите',confirm={'kind':'mkdir','area':'desktop','name':'A'})):
            self.call('run',request_id='12345678')
        with patch.object(core,'handle',return_value=dict(session=self.s,answer='Готово')) as mock:
            self.call('resolve',request_id='12345678',accepted=True,plan={'kind':'evil'})
            self.assertEqual(mock.call_args.args[1]['plan']['kind'],'mkdir')
    def test_confirmation_cancel_no_call(self):
        self.enqueue('Вопрос')
        with patch.object(core,'handle',return_value=dict(session=self.s,answer='Подтвердите',confirm={'kind':'mkdir','area':'desktop','name':'A'})):
            self.call('run',request_id='12345678')
        with patch.object(core,'handle') as mock:
            self.call('resolve',request_id='12345678',accepted=False)
        mock.assert_not_called()
    def test_delete_own_history(self):
        self.enqueue('Привет')
        r=self.call('delete_chat',target=self.s,confirmed=True)
        self.assertNotEqual(r['session'],self.s); self.assertEqual(r['turns'],[])
    def test_worker_error_message(self):
        with patch.object(subprocess,'run',return_value=subprocess.CompletedProcess([],2,stderr=b'[CHAT ERROR] known issue')):
            with self.assertRaisesRegex(ValueError,'known issue'): diagnostic_ask(self.db,self.s,'Вопрос')
    def test_memory_explicit_and_persistent(self):
        self.enqueue('Запомни, что я изучаю Python')
        r=self.call('run',request_id='12345678')
        self.assertIn('сохранена',r['turns'][0]['answer'])
        db2=v82.connect(self.home/'history.sqlite3')
        try: self.assertEqual(memory.list_notes(db2,self.s)[0]['note'],'я изучаю Python')
        finally: db2.close()
        self.assertEqual(v82.recent(self.db,self.s),[])

    def test_memory_chat_scope_and_delete(self):
        other=v82.new_session(self.db)
        n=self.call('memory_add',note='Тема: векторы',scope='chat')['saved']
        self.assertEqual(handle(self.db,dict(action='memory_list',session=other),self.home)['memory'],[])
        with self.assertRaises(ValueError): self.call('memory_delete',id=n)
        self.call('memory_delete',id=n,confirmed=True)
        self.assertEqual(self.call('memory_list')['memory'],[])

    def test_memory_natural_commands_and_forget(self):
        r=memory.command(self.db,self.s,'Запомни, что я люблю короткие конспекты.')
        self.assertIn('сохранена',r['answer'])
        ident=memory.list_notes(self.db,self.s)[0]['id']
        self.assertIn('короткие конспекты',memory.command(self.db,self.s,'Что ты запомнил?')['answer'])
        self.assertIn('удалена',memory.command(self.db,self.s,'Забудь запись '+str(ident))['answer'])
        self.assertEqual(memory.list_notes(self.db,self.s),[])
        memory.command(self.db,self.s,'Запомни, для этого диалога, что учу циклы')
        self.assertEqual(memory.list_notes(self.db,self.s)[0]['scope'],'chat')

    def test_memory_global_survives_chat_deletion(self):
        self.call('memory_add',scope='global',note='Учусь Python')
        self.call('memory_add',scope='chat',note='Циклы')
        r=self.call('delete_chat',target=self.s,confirmed=True)
        notes=handle(self.db,dict(action='memory_list',session=r['session']),self.home)['memory']
        self.assertEqual([x['note'] for x in notes],['Учусь Python'])

    def test_memory_skips_secret_and_dedup(self):
        with self.assertRaises(ValueError): self.call('memory_add',note='Пароль: hello123')
        a=self.call('memory_add',note='Я изучаю Python')['saved']
        b=self.call('memory_add',note='я  изучаю python')['saved']
        self.assertEqual(a,b);self.assertEqual(len(self.call('memory_list')['memory']),1)

    def test_memory_retrieval_older_history(self):
        self.call('memory_add',note='Пользователь изучает Python')
        self.db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(self.s,'Проект калькулятор Python','Сделали калькулятор с функциями.'))
        for i in range(10):
            self.db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(self.s,'не связанная тема '+str(i),'ответ'))
        self.db.commit()
        prompt,used=memory.augment(self.db,self.s,'Как продолжить проект калькулятор Python?')
        self.assertGreaterEqual(used,2);self.assertIn('Сделали калькулятор',prompt)
        self.assertIn('Пользователь изучает Python',prompt)
        other=v82.new_session(self.db)
        other_prompt,_=memory.augment(self.db,other,'Проект калькулятор Python?')
        self.assertNotIn('Сделали калькулятор',other_prompt)
        self.call('memory_settings',enabled=False)
        self.assertEqual(memory.augment(self.db,self.s,'Что дальше?'),('Что дальше?',0))

    def test_memory_worker_receives_original_saved_turn(self):
        self.call('memory_add',note='Я изучаю Python')
        def fake(cmd,**kw):
            request=json.loads(Path(cmd[-2]).read_text())
            self.assertIn('Я изучаю Python',request['question'])
            Path(cmd[-1]).write_text(json.dumps({'answer':'Ответ','truncated':False}))
            return subprocess.CompletedProcess(cmd,0)
        with patch.object(subprocess,'run',side_effect=fake):
            diagnostic_ask(self.db,self.s,'Что дальше?')
        self.assertEqual(v82.recent(self.db,self.s),[('Что дальше?','Ответ')])

    def test_memory_history_search_and_focus(self):
        self.db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(self.s,'Калькулятор Python','План обучения'))
        self.db.commit()
        r=self.call('history_search',query='КАЛЬКУЛЯТОР')['matches']
        self.assertEqual(len(r),1);self.assertTrue(r[0]['request_id'].startswith('legacy:'))
        x=self.call('history_focus',target=self.s,request_id=r[0]['request_id'])
        self.assertEqual(x['focused_request_id'],r[0]['request_id'])
        self.assertEqual(len(self.call('history_search',query='калькулятор')['matches']),1)

    def test_history_natural_command(self):
        self.db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(self.s,'Проект калькулятор','Ответ'))
        self.db.commit()
        self.enqueue('Найди в прошлых диалогах калькулятор')
        with patch.object(core,'handle') as delegate:
            r=self.call('run',request_id='12345678')
            delegate.assert_not_called()
        self.assertIn('Проект калькулятор',r['turns'][-1]['answer'])
        self.assertNotIn('Найди в прошлых диалогах калькулятор',r['turns'][-1]['answer'])

    def test_chain_file_find_reveal(self):
        f=self.home/'Documents'/'unique.txt';f.write_text('x')
        self.enqueue('Найди файл unique.txt в документах и покажи его в Finder')
        with patch.object(base,'open_mac') as op:
            r=self.call('run',request_id='12345678')
        op.assert_called_once_with(['-R',str(f.resolve())])
        self.assertIn(str(f.resolve()),r['paths']);self.assertIn('Шаг 2',r['turns'][0]['answer'])

    def test_chain_ambiguous_search_no_reveal(self):
        (self.home/'Documents'/'note-a.txt').write_text('x')
        (self.home/'Documents'/'note-b.txt').write_text('x')
        self.enqueue('Найди файл note в документах и покажи его в Finder')
        with patch.object(base,'open_mac') as op:
            r=self.call('run',request_id='12345678')
        op.assert_not_called();self.assertEqual(len(r['paths']),2)
        self.assertIn('выбери один',r['turns'][0]['answer'])

    def test_chain_app_and_folder(self):
        app=self.home/'Calculator.app';app.mkdir()
        self.enqueue('Создай папку Учёба на рабочем столе и открой калькулятор')
        with patch.object(core.safari.v11,'app_path',return_value=app),patch.object(base,'open_mac') as op:
            r=self.call('run',request_id='12345678')
        op.assert_called_once_with([str(app)]);self.assertTrue((self.home/'Desktop'/'Учёба').is_dir())
        self.assertIn('Шаг 2',r['turns'][0]['answer'])

    def make_project(self,name='Учебный проект'):
        p=self.home/'Documents'/name
        p.mkdir();(p/'main.py').write_text('print(1)\n')
        return p

    def test_agent_project_plan_and_confirmation(self):
        p=self.make_project()
        self.enqueue('Составь план и выполни: Найди мой последний проект, открой его в VS Code и проверь, есть ли ошибки')
        app=self.home/'Visual Studio Code.app';app.mkdir()
        with patch.object(agent.v11,'app_path',return_value=app),patch.object(base,'open_mac') as op:
            r=self.call('run',request_id='12345678')
            op.assert_not_called()
            self.assertEqual(r['turns'][0]['status'],'confirmation')
            self.assertEqual(len(r['turns'][0]['agent']['steps']),3)
            r=self.call('resolve',request_id='12345678',accepted=True)
        op.assert_called_once_with(['-a',str(app),str(p.resolve())])
        self.assertIn('проверено 1',r['turns'][0]['answer'])
        self.assertEqual(r['turns'][0]['agent']['status'],'complete')
        self.assertIn('проверено 1',self.db.execute('SELECT answer FROM chat_turns WHERE session_id=?',(self.s,)).fetchone()[0])
        self.assertEqual(len(self.call('load')['turns']),1)

    def test_agent_cancel_waiting(self):
        self.make_project()
        self.enqueue('Составь план и выполни: Найди последний проект')
        self.call('run',request_id='12345678')
        with patch.object(agent,'discover_projects') as discover:
            r=self.call('resolve',request_id='12345678',accepted=False)
            discover.assert_not_called()
        self.assertEqual(r['turns'][0]['agent']['status'],'cancelled')

    def test_agent_model_plan_preview_and_validation(self):
        self.enqueue('Выполни задачу: найди мой проект')
        with patch.object(agent,'model_steps',return_value=[{'kind':'mkdir','area':'desktop','name':'Учёба'}]):
            r=self.call('run',request_id='12345678')
        self.assertEqual(r['turns'][0]['status'],'confirmation')
        self.assertFalse((self.home/'Desktop'/'Учёба').exists())
        self.call('resolve',request_id='12345678',accepted=True,plan={'kind':'evil'})
        self.assertTrue((self.home/'Desktop'/'Учёба').is_dir())
        for bad in ([{'kind':'shell','cmd':'echo hi'}],[{'kind':'project_check'}],
                    [{'kind':'reference','site':'evil'}],[{'kind':'open_app','name':'app','path':'/tmp/x'}]):
            with self.assertRaises(ValueError):agent.validate_steps(bad,self.home)

    def test_agent_static_check_never_executes_python(self):
        p=self.make_project()
        marker=self.home/'ran.txt'
        (p/'main.py').write_text("open("+repr(str(marker))+", 'w').write('x')\n")
        (p/'bad.py').write_text('if )\n')
        (p/'secrets.json').write_text('not json')
        r=agent.static_check(p,self.home)
        self.assertIn('файлов проверено 2',r)
        self.assertIn('bad.py',r);self.assertNotIn('secrets.json',r)
        self.assertFalse(marker.exists())

    def test_agent_project_symlink_and_scope(self):
        p=self.make_project();outside=self.home/'outside'
        outside.mkdir();(outside/'main.py').write_text('invalid )')
        (p/'outside').symlink_to(outside,target_is_directory=True)
        self.assertNotIn('outside',agent.static_check(p,self.home))
        with self.assertRaises(ValueError):agent.safe_project(outside,self.home)

    def test_agent_direct_progress_and_cancel(self):
        self.enqueue('Создай папку A на рабочем столе и открой YouTube')
        with patch.object(base,'open_mac') as op:
            r=self.call('run',request_id='12345678')
        self.assertEqual(r['turns'][0]['agent']['steps'][0]['state'],'verified')
        self.assertEqual(r['turns'][0]['agent']['steps'][1]['state'],'sent')
        self.assertEqual(self.call('agent_activity',request_id='12345678')['agent']['status'],'complete')

    def test_agent_cancel_between_steps(self):
        self.enqueue('Выполни задачу: два действия')
        steps=[{'kind':'reference','site':'python'},{'kind':'mkdir','area':'desktop','name':'B'}]
        with patch.object(agent,'model_steps',return_value=steps):
            self.call('run',request_id='12345678')
        def opened(*args):agent.cancel(self.db,self.s,'12345678')
        with patch.object(base,'open_mac',side_effect=opened):
            r=self.call('resolve',request_id='12345678',accepted=True)
        self.assertFalse((self.home/'Desktop'/'B').exists())
        self.assertEqual(r['turns'][0]['agent']['status'],'cancelled')

    def test_agent_recover_no_replay(self):
        self.enqueue('Выполни задачу: Android')
        steps=[{'kind':'mkdir','area':'desktop','name':'After'}]
        with patch.object(agent,'model_steps',return_value=steps):self.call('run',request_id='12345678')
        self.db.execute("UPDATE desktop_v162_agent SET status='running'")
        self.db.execute("UPDATE desktop_v16_turns SET status='running'");self.db.commit()
        r=self.call('load',recover=True)
        self.assertEqual(r['turns'][0]['status'],'interrupted')
        self.assertEqual(r['turns'][0]['agent']['status'],'interrupted')
        self.assertFalse((self.home/'Desktop'/'After').exists())

    def test_v17_video_plural_search_and_context(self):
        from urllib.parse import parse_qs,urlsplit
        self.enqueue('Открой YouTube и найди там ролики про Python')
        with patch.object(base,'open_mac') as op:
            result=self.call('run',request_id='12345678')
        args=op.call_args[0][0]
        self.assertEqual(args[:2],['-a','Safari'])
        self.assertEqual(parse_qs(urlsplit(args[2]).query),{'search_query':['Python']})
        self.assertIn('Конкретное видео ещё не выбрано',result['turns'][0]['answer'])

    def test_v17_scaffold_confirm_and_followup(self):
        target=self.home/'Desktop'/'Fomkins Demo'
        self.enqueue('Составь план и выполни: Создай Python проект «Fomkins Demo» на рабочем столе и открой его в VS Code и проверь синтаксис')
        app=self.home/'Visual Studio Code.app';app.mkdir()
        with patch.object(agent.v11,'app_path',return_value=app),patch.object(base,'open_mac') as op,patch.object(agent,'model_steps') as model:
            r=self.call('run',request_id='12345678')
            self.assertEqual(len(r['turns'][0]['agent']['steps']),3)
            self.assertFalse(target.exists());op.assert_not_called();model.assert_not_called()
            r=self.call('resolve',request_id='12345678',accepted=True)
            op.assert_called_once_with(['-a',str(app),str(target.resolve())])
        self.assertEqual(set(x.name for x in target.iterdir()),{'main.py','README.md'})
        self.assertIn('проверено 1',r['turns'][0]['answer'])
        self.assertEqual(agent.current_project(self.db,self.s,self.home),target.resolve())
        self.enqueue('А теперь проверь его','request02')
        r=self.call('run',request_id='request02')
        self.assertIn('проверено 1',r['turns'][-1]['answer'])
        self.assertEqual(r['turns'][-1]['agent']['status'],'complete')

    def test_v17_design_web_template(self):
        self.enqueue('Создай веб-проект «Landing» в документах')
        result=self.call('run',request_id='12345678')
        target=self.home/'Documents'/'Landing'
        self.assertEqual(set(x.name for x in target.iterdir()),{'index.html','app.js','style.css','README.md'})
        self.assertIn('не запускался',result['turns'][0]['answer'])
        self.assertIn('style.css',(target/'index.html').read_text())

    def test_v17_project_no_overwrite(self):
        target=self.home/'Desktop'/'Demo';target.mkdir();(target/'main.py').write_text('original')
        self.enqueue('Создай Python проект «Demo» на рабочем столе')
        r=self.call('run',request_id='12345678')
        self.assertEqual((target/'main.py').read_text(),'original')
        self.assertEqual(r['turns'][0]['agent']['status'],'error')
        self.assertFalse((target/'README.md').exists())

    def test_v17_project_context_scoped(self):
        p=self.make_project();agent.remember_project(self.db,self.s,p,self.home)
        new=v82.new_session(self.db)
        self.assertIsNone(agent.current_project(self.db,new,self.home))
        self.assertEqual(agent.current_project(self.db,self.s,self.home),p.resolve())

    def test_v17_persistent_context_same_database(self):
        p=self.make_project()
        agent.remember_project(self.db,self.s,p,self.home)
        with v82.connect(self.home/'history.sqlite3') as reopened:
            setup(reopened)
            self.assertEqual(agent.current_project(reopened,self.s,self.home),p.resolve())

    def test_v17_project_plan_colloquial(self):
        plan=agent.v17_plan('Создай Python проект «Demo» на рабочем столе, открой его в VS Code и проверь, есть ли ошибки')
        self.assertEqual([x['kind'] for x in plan],['project_create','project_open','project_check'])

    def test_v17_context_replacement_and_symlink(self):
        p=self.make_project();agent.remember_project(self.db,self.s,p,self.home)
        other=self.home/'Documents'/'other';p.rename(other)
        p.symlink_to(other,target_is_directory=True)
        self.assertIsNone(agent.current_project(self.db,self.s,self.home))
        p.unlink();p.mkdir()
        self.assertIsNone(agent.current_project(self.db,self.s,self.home))

    def test_v17_followup_unavailable_does_not_open(self):
        self.enqueue('А теперь открой его в VS Code')
        with patch.object(agent.v11,'app_path',return_value=self.home/'VS Code.app'),patch.object(base,'open_mac') as op:
            result=self.call('run',request_id='12345678')
        op.assert_not_called()
        self.assertIn('Нет доступного проекта',result['turns'][0]['answer'])

    def test_v17_invalid_scaffold_and_partial_plan(self):
        for q in ('Создай Python проект «Demo» на рабочем столе и удали файл',
                  'Создай Python проект «Demo» на рабочем столе и запусти код',
                  'Создай Python проект «Demo» на рабочем столе и отправь его',
                  'Создай Python проект «Demo» на рабочем столе и расскажи о нем'):
            self.assertEqual(agent.v17_plan(q),[])
        for name in ('../outside','/tmp/something','.hidden'):
            with self.assertRaises(ValueError):agent.validate_steps([{'kind':'project_create','template':'python','area':'desktop','name':name}],self.home)
        self.assertEqual(agent.project_plan('Найди последний проект и создай папку'),[])

    def test_v17_system_status(self):
        self.enqueue('Покажи характеристики Mac')
        r=self.call('run',request_id='12345678')
        self.assertIn('Свободно на диске',r['turns'][0]['answer'])

    def test_v171_screenshot_project_no_confirmation(self):
        target=self.home/'Desktop'/'Fomkins Demo'
        self.enqueue('Создай Python проект «Fomkins Demo» на рабочем столе, открой его в VS Code и проверь синтаксис».')
        app=self.home/'Visual Studio Code.app';app.mkdir()
        with patch.object(agent.v11,'app_path',return_value=app),patch.object(base,'open_mac') as op,patch.object(agent,'model_steps') as model:
            r=self.call('run',request_id='12345678')
            op.assert_called_once_with(['-a',str(app),str(target.resolve())]);model.assert_not_called()
        self.assertEqual(r['turns'][0]['status'],'complete')
        self.assertEqual(r['turns'][0]['agent']['status'],'complete')
        self.assertTrue((target/'main.py').is_file())
        self.assertIn('проверено 1',r['turns'][0]['answer'])
        self.assertNotIn('План подготовлен',r['turns'][0]['answer'])

    def test_v171_browser_exact_request_and_other_variants(self):
        from urllib.parse import parse_qs,urlsplit
        cases=[
            ('открой гет хаб в сафари','https://github.com/'),
            ('Открой в сафари гит хаб','https://github.com/'),
            ('Откроешь гит хаб в Safari?','https://github.com/'),
            ('открой GitHub','https://github.com/'),
            ('открой https://example.com/a?x=1 в Safari','https://example.com/a?x=1'),
            ('открой github.com в сафари','https://github.com'),
        ]
        for i,(query,url) in enumerate(cases):
            rid='browser%03d'%i
            self.enqueue(query,rid)
            with patch.object(base,'open_mac') as op,patch.object(agent,'model_steps') as model:
                r=self.call('run',request_id=rid)
                op.assert_called_once_with(['-a','Safari',url]);model.assert_not_called()
            self.assertEqual(r['turns'][-1]['status'],'complete')
        query='Можешь открыть сайт Fomkins Dev в Safari?'
        self.enqueue(query,'browser999')
        with patch.object(base,'open_mac') as op,patch.object(agent,'model_steps') as model:
            r=self.call('run',request_id='browser999')
            model.assert_not_called()
        url=op.call_args[0][0][2]
        self.assertEqual(urlsplit(url).hostname,'www.google.com')
        self.assertEqual(parse_qs(urlsplit(url).query)['q'],['Fomkins Dev официальный сайт'])
        self.assertIn('Точный адрес не известен',r['turns'][-1]['answer'])

    def test_v171_web_reject_nonweb_schemes(self):
        for i,q in enumerate(('открой file:///tmp/a в Safari','открой javascript:alert(1) в Safari','открой https://u:p@example.com/ в Safari')):
            rid='invalid%03d'%i;self.enqueue(q,rid)
            with patch.object(base,'open_mac') as op,patch.object(agent,'model_steps') as model:
                self.call('run',request_id=rid);op.assert_not_called();model.assert_not_called()

    def test_v171_app_and_system_without_confirmation(self):
        self.enqueue('Открой VS Code')
        app=self.home/'Visual Studio Code.app';app.mkdir()
        with patch.object(agent.v11,'app_path',return_value=app),patch.object(base,'open_mac') as op,patch.object(agent,'model_steps') as model:
            r=self.call('run',request_id='12345678');op.assert_called_once_with([str(app)]);model.assert_not_called()
        self.assertEqual(r['turns'][0]['status'],'complete')
        self.enqueue('Покажи характеристики Mac','request02')
        with patch.object(agent,'model_steps') as model:
            r=self.call('run',request_id='request02');model.assert_not_called()
        self.assertEqual(r['turns'][-1]['status'],'complete')
        self.assertNotIn('План подготовлен',r['turns'][-1]['answer'])

    def test_v171_normalized_project_variants(self):
        for q in ('Создай Python проект «Demo», открой его в VS Code и проверь синтаксис',
                  'Можешь создать питон проект Demo в документах и открыть его в VS Code и проверить синтаксис',
                  'Создай Python проект Demo на рабочем столе и открой в VS Code и проверь',
                  'Создай Python проект «Demo» на рабочем столе, открой в VS Code и проверь, есть ли ошибки'):
            with self.subTest(q=q):
                plan=agent.v17_plan(q)
                self.assertEqual([x['kind'] for x in plan],['project_create','project_open','project_check'])
                self.assertEqual(plan[0]['name'],'Demo')
        self.assertEqual(agent.v17_plan('создай Python проект Demo и удалить его'),[])
        self.assertEqual(agent.v17_plan('проверь синтаксис проекта'),[{'kind':'project_current'},{'kind':'project_check'}])

    def test_v17_switch_requires_real_foreground(self):
        app=self.home/'Safari.app';app.mkdir()
        self.enqueue('Переключись на Safari')
        with patch.object(agent.v11,'app_path',return_value=app),patch.object(base,'open_mac') as op,patch.object(agent,'mac_helper',return_value={'running':True,'active':False}):
            r=self.call('run',request_id='12345678')
            op.assert_called_once_with([str(app)])
        self.assertEqual(r['turns'][0]['agent']['steps'][0]['state'],'sent')
        self.assertIn('не подтверждён',r['turns'][0]['answer'])

    def test_v172_web_search_and_context(self):
        from urllib.parse import urlsplit,parse_qs
        cases=[
            ('Открой GitHub','github.com',None),
            ('Слушай, можешь поискать там репозиторий с Python CLI','github.com','Python CLI'),
            ('найди проект tkinter на GitHub','github.com','tkinter'),
            ('Посмотри в интернете, что такое Docker','www.google.com','что такое Docker'),
            ('А теперь поищи там Python tutorial','www.google.com','Python tutorial'),
            ('найди на MDN flexbox','developer.mozilla.org','flexbox'),
            ('подбери на stack overflow css grid','stackoverflow.com','css grid'),
        ]
        for i,(query,host,expected) in enumerate(cases):
            rid='search%04d'%i
            self.enqueue(query,rid)
            with patch.object(base,'open_mac') as op,patch.object(agent,'model_steps') as model:
                r=self.call('run',request_id=rid)
                op.assert_called_once();model.assert_not_called()
            args=op.call_args[0][0]
            self.assertEqual(args[:2],['-a','Safari'])
            url=urlsplit(args[2])
            self.assertEqual(url.hostname,host)
            if expected is not None:self.assertEqual(parse_qs(url.query)['q'],[expected])
            self.assertEqual(r['turns'][-1]['status'],'complete')
            self.assertGreaterEqual(r['turns'][-1]['elapsed_ms'],0)
        with v82.connect(self.home/'history.sqlite3') as other:
            setup(other)
            self.assertEqual(core.search.current(other,self.s),'stackoverflow')
            self.assertIsNone(core.search.current(other,v82.new_session(other)))

    def test_v172_compound_github_search(self):
        from urllib.parse import parse_qs,urlsplit
        self.enqueue('Открой гет хаб в сафари и найди там репозиторий с Python CLI')
        with patch.object(base,'open_mac') as op,patch.object(agent,'model_steps') as model:
            r=self.call('run',request_id='12345678')
            op.assert_called_once();model.assert_not_called()
        url=urlsplit(op.call_args[0][0][2])
        self.assertEqual(url.hostname,'github.com')
        self.assertEqual(parse_qs(url.query),{'q':['Python CLI'],'type':['repositories']})
        self.assertIn('Результаты не прочитаны',r['turns'][0]['answer'])

    def test_v172_search_no_private_local_leak_or_unsupported_step(self):
        for i,q in enumerate(('найди мой файл на компьютере в интернете',
                               'погугли мой пароль',
                               'найди в Google Python и удали папку')):
            rid='blocked%03d'%i;self.enqueue(q,rid)
            with patch.object(base,'open_mac') as op,patch.object(agent,'model_steps') as model:
                r=self.call('run',request_id=rid);op.assert_not_called();model.assert_not_called()
            self.assertTrue(r['turns'][-1]['answer'])

    def test_v172_local_file_search_respects_type_and_areas(self):
        downloads=self.home/'Downloads'
        f=downloads/'Python_Notes.pdf';f.touch()
        g=downloads/'notes-python.pdf';g.touch()
        (downloads/'Python Notes.txt').touch()
        (downloads/'Python_notes.pdf.app').mkdir()
        (downloads/'.Python Notes.pdf').touch()
        outside=self.home/'Documents'/'Python Notes.pdf';outside.touch()
        (downloads/'Python Notes link.pdf').symlink_to(outside)
        self.enqueue('Найди в загрузках pdf файлы про питон notes')
        with patch.object(base,'open_mac') as op,patch.object(agent,'model_steps') as model:
            r=self.call('run',request_id='12345678')
            op.assert_not_called();model.assert_not_called()
        self.assertEqual(set(r['paths']),{str(f.resolve()),str(g.resolve())})
        self.assertIn('Поиск только по именам',r['turns'][0]['answer'])

    def test_v172_exact_name_first_and_location_question(self):
        d=self.home/'Desktop'
        exact=d/'Fomkins Demo.txt';exact.touch()
        other=d/'Demo_fomkins_backup.txt';other.touch()
        self.enqueue('где лежит файл Fomkins Demo на рабочем столе')
        r=self.call('run',request_id='12345678')
        self.assertEqual(r['paths'],[str(exact.resolve()),str(other.resolve())])
        self.assertIn('Показано: 2',r['turns'][0]['answer'])

    def test_v172_new_service_context_invalidated_by_unknown_navigation(self):
        self.enqueue('Открой GitHub')
        with patch.object(base,'open_mac') as op:
            self.call('run',request_id='12345678')
            self.assertEqual(core.search.current(self.db,self.s),'github')
            self.enqueue('Открой https://example.com/','request02')
            self.call('run',request_id='request02')
            self.assertIsNone(core.search.current(self.db,self.s))
        self.assertIsNone(core.search.search_plan('найди там tkinter',core.search.current(self.db,self.s)))

    def test_v172_history_ranks_word_order_and_technical_aliases(self):
        for question in ('Python функции','Функции Python','JavaScript массивы'):
            self.db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(self.s,question,'Конспект'))
        self.db.commit()
        hits=self.call('history_search',query='функции питон')['matches']
        self.assertEqual(len(hits),2)
        self.assertIn('Функции Python',hits[0]['snippet'])
        # Index is used for model's recent-message lookup.
        plan=self.db.execute('EXPLAIN QUERY PLAN SELECT question,answer FROM chat_turns WHERE session_id=? ORDER BY id DESC LIMIT 8',(self.s,)).fetchall()
        self.assertTrue(any('desktop_v172_chat_recent' in str(row) for row in plan))

    def test_v172_one_model_load_on_context_fallback(self):
        import inference as worker
        from types import SimpleNamespace
        from unittest.mock import Mock
        class Tok:
            def apply_chat_template(self,messages,**kwargs):
                return [1]*sum(len(m['content']) for m in messages)
        load=Mock(return_value=(object(),Tok()))
        sampler=Mock(return_value='sampler')
        logits=Mock(return_value='logits')
        def gen(*args,**kwargs):
            yield SimpleNamespace(text='internal<|end|>'+v82.FINAL+'Готово',finish_reason='stop',generation_tps=12.5)
        stream=Mock(side_effect=gen)
        req=dict(question='x'*(v82.TOKEN_BUDGET+1),fallback_question='реальный вопрос',pairs=[])
        result=worker.infer(req,load,stream,sampler,logits,lambda x:False)
        load.assert_called_once()
        stream.assert_called_once()
        sampler.assert_called_once_with(temp=0.2)
        logits.assert_called_once_with(repetition_penalty=1.08,repetition_context_size=128)
        self.assertEqual(stream.call_args.kwargs['max_tokens'],v82.OUTPUT_BUDGET)
        self.assertEqual(stream.call_args.kwargs['prefill_step_size'],256)
        self.assertEqual(result['answer'],'Готово')
        self.assertTrue(result['metrics']['memory_fallback'])
        self.assertEqual(result['metrics']['generation_tps'],12.5)

    def test_v172_worker_metrics_are_separate_from_answer(self):
        self.enqueue('Вопрос')
        self.db.execute("UPDATE desktop_v16_turns SET status='running' WHERE request_id='12345678'");self.db.commit()
        def fake(cmd,**kw):
            req=json.loads(Path(cmd[-2]).read_text())
            self.assertEqual(req['question'],'Вопрос')
            Path(cmd[-1]).write_text(json.dumps({'answer':'Ответ','truncated':False,'metrics':{
                 'model_load_ms':100,'generation_ms':200,'generation_tps':17.2,'memory_fallback':False}}))
            return subprocess.CompletedProcess(cmd,0)
        with patch.object(subprocess,'run',side_effect=fake) as run:
            diagnostic_ask(self.db,self.s,'Вопрос')
            run.assert_called_once()
        self.assertEqual(v82.recent(self.db,self.s),[('Вопрос','Ответ')])
        r=rows(self.db,self.s)
        self.assertEqual(r['turns'][0]['model_metrics']['generation_tps'],17.2)

    def test_v172_normalization_not_action_on_statement(self):
        self.assertEqual(agent.normalize_command('Я хочу чтобы ты открыл Safari'),'открой Safari')
        self.assertEqual(agent.normalize_command('открыл Safari'),'открыл Safari')
        self.assertEqual(agent.normalize_command('Слушай, можешь ли мне открыть Safari?'),'открой Safari?')
        self.assertIsNone(core.search.local_plan('Как найти файл Python?'))
        self.assertIsNone(core.search.search_plan('Как искать на GitHub?','github'))

    def test_document_not_saved(self):
        with patch.object(core,'handle',return_value=dict(session=self.s,answer='private')):
            self.call('document',question='secret')
        self.assertEqual(self.call('load')['turns'],[])


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--self-test',action='store_true'); a=parser.parse_args()
    if a.self_test: return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    db=None
    try:
        v82.ask=diagnostic_ask
        req=json.load(sys.stdin); db=v82.connect(v82.DB); result=handle(db,req)
    except Exception as exc: result={'error':str(exc)[:1200]}
    finally:
        if db: db.close()
    print(json.dumps(result,ensure_ascii=False),flush=True); return 0

if __name__=='__main__': sys.exit(main())
