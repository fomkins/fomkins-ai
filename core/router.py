"""V15 beta: native chat management and fast browser/local actions."""
import argparse
import json
import re
import sys
import unittest
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit
import documents as old
import search_tools as search
v82 = old.v82
base = old.base
safari = old.v13


def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS desktop_chat_meta (
      session_id INTEGER PRIMARY KEY REFERENCES chat_sessions(id) ON DELETE CASCADE,
      title TEXT, pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0,1)))''')
    db.execute('''CREATE TABLE IF NOT EXISTS desktop_navigation_context (
      session_id INTEGER PRIMARY KEY REFERENCES chat_sessions(id) ON DELETE CASCADE,
      youtube_url TEXT NOT NULL DEFAULT '')''')
    search.setup(db)
    # Recent history and chat titles use the same covering lookup instead of scanning unrelated chats.
    db.execute('CREATE INDEX IF NOT EXISTS desktop_v172_chat_recent ON chat_turns(session_id,id)')
    db.commit()


def sessions(db):
    rows = db.execute('''SELECT s.id, COALESCE(m.title, (SELECT question FROM chat_turns
      WHERE session_id=s.id ORDER BY id LIMIT 1), 'Новый чат'), COALESCE(m.pinned,0)
      FROM chat_sessions s LEFT JOIN desktop_chat_meta m ON m.session_id=s.id
      ORDER BY COALESCE(m.pinned,0) DESC,s.id DESC''').fetchall()
    return [dict(id=i,title=' '.join(t.split())[:80] or 'Новый чат',pinned=bool(p)) for i,t,p in rows]


def require_session(db, value):
    if type(value) is not int or not db.execute('SELECT 1 FROM chat_sessions WHERE id=?',(value,)).fetchone():
        raise ValueError('Диалог не найден.')
    return value


def manage(db, req, session):
    target = require_session(db, req.get('target'))
    action = req['action']
    if action == 'pin_chat':
        pin = req.get('pinned')
        if type(pin) is not bool: raise ValueError('Неверное состояние закрепления.')
        with db:
            db.execute('INSERT INTO desktop_chat_meta(session_id,pinned) VALUES (?,?) ON CONFLICT(session_id) DO UPDATE SET pinned=excluded.pinned',(target,int(pin)))
    elif action == 'rename_chat':
        title = req.get('title')
        if not isinstance(title,str) or not title.strip() or len(title.strip())>80 or any(ord(c)<32 for c in title): raise ValueError('Название: от 1 до 80 символов.')
        with db:
            db.execute('INSERT INTO desktop_chat_meta(session_id,title) VALUES (?,?) ON CONFLICT(session_id) DO UPDATE SET title=excluded.title',(target,title.strip()))
    elif action == 'delete_chat':
        if req.get('confirmed') is not True: raise ValueError('Требуется подтверждение удаления диалога.')
        with db:
            db.execute('DELETE FROM desktop_chat_meta WHERE session_id=?',(target,))
            db.execute('DELETE FROM desktop_navigation_context WHERE session_id=?',(target,))
            db.execute('DELETE FROM chat_turns WHERE session_id=?',(target,))
            db.execute('DELETE FROM chat_sessions WHERE id=?',(target,))
        if target == session:
            session = v82.latest_session(db)
            return base.response(session,history=v82.recent(db,session),sessions=sessions(db),reset_chat=True)
    return base.response(session,sessions=sessions(db))


# Only explicit ordinary navigation; unknown named sites open search results, not guessed URLs.
WEB = re.compile(r'^\s*(?:пожалуйста[, ]+|привет[, ]+|можешь\s+|можно\s+)?(?:открой|зайди\s+на|перейди\s+на)\s+(?:мне\s+)?(.+?)\s*$',re.I)
VIDEO = re.compile(r'^\s*(?:пожалуйста[, ]+|можешь\s+)?(?:найди|поищи|покажи)\s+(?:мне\s+)?(.+?)\s+(?:на|в)\s+(?:youtube|ютубе?|ютьюбе?)\s*[.!?]?$',re.I)
VIDEO_FIRST = re.compile(r'^\s*(?:пожалуйста[, ]+|можешь\s+)?(?:найди|поищи|покажи)\s+(?:мне\s+)?(?:на|в)\s+(?:youtube|ютубе?|ютьюбе?)\s+(.+?)\s*$',re.I)



# V15_BROWSER_ALIAS_FIX_1
# Exact known destinations only: tolerate ordinary Russian phrasing and common typos.
NAMED_NAVIGATION = re.compile(
    r'^\s*(?:(?:привет|ну|да|ладно|давай|тогда|хорошо|пожалуйста|окей|ок)[,\s]+)*'
    r'(?:открой(?:те)?|можешь\s+открыть|откроешь|перейди|зайди)\s+(?:на\s+)?(.+?)\s*$',
    re.I,
)
NAMED_BROWSER_WORDS = re.compile(
    r'(?<!\w)(?:в\s+)?(?:(?:мо[её]м|обычном)\s+)?'
    r'(?:браузер(?:е)?(?:\s+(?:safari|сафари|сафара))?|safari|сафари|сафара)(?!\w)',
    re.I,
)


# Deliberate user-facing web navigation. Never turn unrecognized names into invented URLs.
WEB_DESTINATIONS={
    'github':('https://github.com/','GitHub'), 'гитхаб':('https://github.com/','GitHub'),
    'гетхаб':('https://github.com/','GitHub'), 'гитхабб':('https://github.com/','GitHub'), 'gitlab':('https://gitlab.com/','GitLab'),
    'гитлаб':('https://gitlab.com/','GitLab'), 'stackoverflow':('https://stackoverflow.com/','Stack Overflow'),
    'стаковерфлоу':('https://stackoverflow.com/','Stack Overflow'), 'google':('https://www.google.com/','Google'),
    'гугл':('https://www.google.com/','Google'), 'яндекс':('https://ya.ru/','Яндекс'),
    'yandex':('https://ya.ru/','Яндекс'), 'википедия':('https://ru.wikipedia.org/','Википедия'),
    'wikipedia':('https://www.wikipedia.org/','Wikipedia'), 'mdn':('https://developer.mozilla.org/','MDN'),
    'apple':('https://www.apple.com/','Apple'), 'эпл':('https://www.apple.com/','Apple'),
    'chatgpt':('https://chatgpt.com/','ChatGPT'), 'чатгпт':('https://chatgpt.com/','ChatGPT'),
    'huggingface':('https://huggingface.co/','Hugging Face'), 'хаггингфейс':('https://huggingface.co/','Hugging Face'),
}
WEB_EXPLICIT=re.compile(r'(?<!\w)(?:в\s+(?:мо[её]м\s+)?(?:браузере|safari|сафари|сафара)|(?:веб-)?сайт|страниц[ауеуы])(?!\w)',re.I)
WEB_DOMAIN=re.compile(r'(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}(?::[0-9]{1,5})?(?:[/?#][^\s]*)?')
WEB_CHAIN=re.compile(r'(?:[,;]\s*|\b(?:и|затем|потом|после этого)\s+)(?:открой|зайди|перейди|найди|поищи|создай|покажи|удали|выбери|запусти|скачай|купи|отправь|установи|нажми|введи|проверь|выключи|переключись)\b',re.I)

def explicit_web_navigation(text):
    m=NAMED_NAVIGATION.fullmatch(text)
    if not m:return None
    target=m[1].strip()
    # Sentence punctuation after a browser name is not part of the destination.
    target=re.sub(r'(?<=\w)[.!?]+$','',target) if re.search(r'(?:safari|сафари|сафара|браузере)[.!?]+$',target,re.I) else target
    if WEB_CHAIN.search(target):return None
    explicit=bool(WEB_EXPLICIT.search(target))
    # Strip browser words only at the edges so names and URLs stay intact.
    target=re.sub(r'^\s*(?:в\s+)?(?:браузер(?:е)?\s+)?(?:safari|сафари|сафара)\s+', '',target,flags=re.I)
    target=re.sub(r'^\s*(?:в\s+)?браузер(?:е)?\s+','',target,flags=re.I)
    target=re.sub(r'\s+в\s+(?:мо[её]м\s+)?(?:браузере(?:\s+(?:safari|сафари|сафара))?|safari|сафари|сафара)\s*$','',target,flags=re.I)
    target=re.sub(r'^(?:мне\s+)?(?:(?:официальный|главный)\s+)?(?:веб-сайт|сайт|страницу)\s+', '',target,flags=re.I)
    target=target.strip(' \t.!?«»"“”')
    if not target or len(target)>400:return None
    if re.match(r'^не\b',target,re.I):return None
    # Block non-web schemes rather than opening them via macOS URL dispatch.
    if re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:',target) and not re.match(r'^https?://',target,re.I):
        if not WEB_DOMAIN.fullmatch(target):return (None,'Можно открыть обычный адрес HTTP(S). Другие схемы не запускаются.')
    if re.fullmatch(r'https?://[^\s]+',target,re.I) or WEB_DOMAIN.fullmatch(target):
        url=target if '://' in target else 'https://'+target
        try:
            u=urlsplit(url)
            if u.scheme not in ('http','https') or not u.hostname or u.username or u.password or '\\' in url or any(ord(c)<32 for c in url):
                return (None,'Нужна обычная ссылка HTTP(S) без учётных данных.')
            _=u.port  # reject invalid ports
        except ValueError:return (None,'Адрес выглядит некорректным.')
        return (url,'Safari получил запрос открыть страницу.')
    if re.match(r'^https?://',target,re.I):return (None,'Нужна корректная ссылка HTTP(S).')
    compact=re.sub(r'[\s-]+','',target.casefold())
    if compact in WEB_DESTINATIONS:
        url,name=WEB_DESTINATIONS[compact]
        return (url,'Safari получил запрос открыть '+name+'.')
    # Preserve the older Python, YouTube, official docs and wiki aliases.
    if known_named_navigation(text):return known_named_navigation(text)
    if explicit and not re.search(r'\b(?:файл|папку|приложение|проект|вкладку|текущую|первый|второй|последний)\b',target,re.I):
        return ('https://www.google.com/search?'+urlencode({'q':target+' официальный сайт'}),'Точный адрес не известен; Safari получил запрос открыть результаты поиска.')
    return None


def known_named_navigation(text):
    m = NAMED_NAVIGATION.fullmatch(text)
    if not m:
        return None
    target = ' '.join(m[1].casefold().split()).strip(' .!?,')
    target = NAMED_BROWSER_WORDS.sub(' ', target)
    target = re.sub(
        r'(?<!\w)(?:веб-сайт|сайт|страниц[ауеуы]|официальный|официальную|главный|главную|мне|пожалуйста)(?!\w)',
        ' ', target,
    )
    target = ' '.join(target.split()).strip(' .!?,')
    if target in ('youtube', 'ютуб', 'ютьюб', 'youtube.com', 'www.youtube.com'):
        return ('https://www.youtube.com/', 'Браузер получил запрос открыть YouTube.')
    if target in ('python', 'пайтон', 'пайтн', 'питон', 'питн', 'python.org', 'www.python.org'):
        return ('https://www.python.org/', 'Браузер получил запрос открыть Python.')
    return None


def browser_request(text, last=None):
    if not isinstance(text,str) or len(text)>800 or any(ord(c)<32 for c in text): return None
    named = known_named_navigation(text)
    if named:
        return named
    m=VIDEO.fullmatch(text) or VIDEO_FIRST.fullmatch(text)
    if m:
        q=m[1].strip(' .!?')
        if not q: return None
        return ('https://www.youtube.com/results?'+urlencode({'search_query':q}), 'Поиск видео открыт в YouTube. Конкретный ролик ещё не выбран.')
    m=WEB.fullmatch(text)
    if not m: return explicit_web_navigation(text)
    raw=m[1].strip(' !')
    if re.fullmatch(r'https?://[^\s]+',raw,re.I):
        u=urlsplit(raw)
        if u.scheme not in ('https','http') or not u.hostname or u.username or u.password or '\\' in raw: raise ValueError('Нужна обычная ссылка HTTP(S) без учётных данных.')
        _=u.port
        return (raw,'Браузер получил запрос открыть страницу.')
    low=' '.join(raw.casefold().split()).strip(' .!?')
    if low in ('youtube','ютуб','ютьюб','сайт youtube','сайт ютуб','youtube в safari','ютуб в сафари','ютуб в браузере'):
        return ('https://www.youtube.com/','Браузер получил запрос открыть YouTube.')
    if low in ('ещё раз','еще раз','снова','повторно') and last:
        u=urlsplit(last)
        if u.scheme in ('http','https') and u.hostname and not u.username and not u.password and not any(c.isspace() for c in last) and '\\' not in last:
            return (last,'Браузер получил запрос повторно открыть страницу.')
    # Preserve known official destinations and their established normalization.
    try: p=safari.route(text,last)
    except ValueError: p=None
    if p and p['kind']=='safari_open': return (p['url'],'Браузер получил запрос открыть страницу.')
    new=explicit_web_navigation(text)
    if new is not None:return new
    return None



# V15_CONTEXT_FIX_2: only explicit web navigation and search, never model-generated commands.
YOUTUBE_ROOT = 'https://www.youtube.com/'
SEARCH_LEAD = re.compile(
    r'^(?:(?:а\s+тепер(?:ь)?|тепер(?:ь)?|дальше|затем|потом|давай|пожалуйста|ну|а)[,\s]+)*'
    r'(?:найди|отыщи|поищи|ищи|подбери|покажи|можешь\s+(?:найти|поискать|показать))\s+'
    r'(?:мне\s+)?(.+)$', re.I)
SITE_REFERENCE = re.compile(r'(?<!\w)(?:там|в\s+н[её]м|на\s+н[её]м|на\s+этом\s+сайте|в\s+этом\s+сервисе)(?!\w)', re.I)
YOUTUBE_REFERENCE = re.compile(r'(?<!\w)(?:в|на)\s+(?:youtube|ютубе?|ютьюбе?)(?!\w)', re.I)
MEDIA = re.compile(r'^(?:(?:ещ[её]|другой|другое|новый|новое|какой-нибудь|интересный|интересное)\s+)*(?:видео(?:ролик(?:и)?)?|ролик(?:и)?|клип(?:ы)?|видеоурок(?:и)?)(?:\s+|$)', re.I)
OTHER_ACTION = re.compile(r'\b(?:и|затем|потом|после\s+этого)\s+(?:открой|зайди|перейди|найди|поищи|покажи|создай|удали|запусти|скачай|купи|отправь|выбери|нажми|установи|сделай|выключи)\b', re.I)
CHAIN_BREAK = re.compile(r'(?:\s*[,;]\s*(?:(?:а\s+)?(?:затем|потом|после\s+этого|теперь)\s+)?|\s+(?:и\s+(?:потом\s+|затем\s+)?|затем\s+|потом\s+|после\s+этого\s+))(?=(?:найди|отыщи|поищи|ищи|подбери|покажи)\b)', re.I)
SELECTION = re.compile(r'^(?:(?:а\s+теперь|теперь|дальше|пожалуйста)[,\s]+)*(?:открой|включи|запусти|выбери|покажи|проиграй)\s+(?:мне\s+)?(?:первый|второй|третий|следующий|этот|тот|любой|лучший)\s+(?:ролик|видео|результат)\b', re.I)


def youtube_url(raw):
    # Store only recognized public YouTube navigation, not arbitrary URLs or account data.
    if not isinstance(raw, str) or len(raw)>2500 or any(c.isspace() or ord(c)<32 for c in raw):
        return None
    try:
        from urllib.parse import parse_qs
        u=urlsplit(raw)
        if u.scheme!='https' or u.netloc.lower() not in ('youtube.com','www.youtube.com') or u.fragment:
            return None
        if u.path in ('','/') and not u.query:
            return YOUTUBE_ROOT
        if u.path=='/results':
            q=parse_qs(u.query,keep_blank_values=True)
            if set(q)=={'search_query'} and len(q['search_query'])==1 and 0<len(q['search_query'][0])<=300:
                return YOUTUBE_ROOT+'results?'+urlencode({'search_query':q['search_query'][0]})
    except (ValueError,TypeError):
        pass
    return None


def context_in_chat(db, session, client_url=None):
    row=db.execute('SELECT youtube_url FROM desktop_navigation_context WHERE session_id=?',(session,)).fetchone()
    return youtube_url(row[0]) if row is not None else youtube_url(client_url)


def remember_navigation(db, session, url):
    # An empty value explicitly invalidates the prior YouTube context after other navigation.
    db.execute('INSERT INTO desktop_navigation_context(session_id,youtube_url) VALUES (?,?) '
               'ON CONFLICT(session_id) DO UPDATE SET youtube_url=excluded.youtube_url',
               (session,youtube_url(url) or ''))
    search.remember(db,session,url)


def search_plan(text, context):
    m=SEARCH_LEAD.fullmatch(text)
    if not m:
        return None
    query=m[1].strip()
    explicit=bool(YOUTUBE_REFERENCE.search(query))
    reference=bool(SITE_REFERENCE.search(query))
    # File searches in other contexts must remain with the existing file handler.
    # Only an explicit video/site reference or a media noun activates this router.
    clean=YOUTUBE_REFERENCE.sub(' ',query)
    clean=SITE_REFERENCE.sub(' ',clean)
    clean=' '.join(clean.split()).strip(' .!?,')
    media=MEDIA.match(clean)
    if not explicit and re.search(r'\b(?:в\s+(?:загрузках|документах|папке)|на\s+(?:рабочем\s+столе|диске|маке)|увидеть\s+файл)\b',query,re.I):
        return None
    if not (explicit or reference or media):
        return None
    if not explicit and not media and re.match(r'^(?:файл|папку|документ|архив)\b',clean,re.I):
        return None
    if not (explicit or context):
        return (None,'Уточни, где искать: например, «Найди на YouTube ролик про гонки».')
    if OTHER_ACTION.search(query):
        return (None,'В запросе несколько действий. Сейчас могу открыть поиск YouTube; остальные действия укажи отдельно.')
    if media:
        clean=clean[media.end():].strip()
        clean=re.sub(r'^(?:про|о|об|на\s+тему)\s+', '', clean, flags=re.I)
    clean=clean.strip(' .!?,')
    if not clean or len(clean)>300 or '<|' in clean:
        return (None,'Уточни тему видео (до 300 символов).')
    return (YOUTUBE_ROOT+'results?'+urlencode({'search_query':clean}),
            'Safari получил запрос открыть результаты поиска YouTube: «'+clean+'». Конкретное видео ещё не выбрано.')


def contextual_browser_request(text, context, service=None):
    if not isinstance(text,str) or not text.strip() or len(text)>800 or any(ord(c)<32 for c in text) or '<|' in text:
        return None
    normalized=' '.join(text.split()).strip(' !?.,')
    if SELECTION.match(normalized) and context:
        return (None,'Я могу открыть результаты поиска, но не вижу список роликов на YouTube. Выбери видео в Safari или пришли его ссылку.')
    # Compile a two-step opening/search request before dispatching anything.
    # The search results already belong to YouTube, so one final navigation suffices.
    parts=CHAIN_BREAK.split(normalized,maxsplit=1)
    if len(parts)==2:
        first=browser_request(parts[0])
        if first and youtube_url(first[0])==YOUTUBE_ROOT:
            second=search_plan(parts[1],YOUTUBE_ROOT)
            if second:
                return second
            return (None,'Уточни тему видео, которое нужно найти на YouTube.')
        if first and first[0] and search.service_for(first[0]):
            second=search.search_plan(parts[1],search.service_for(first[0]))
            if second is not None:return second
    # Explicit YouTube always keeps priority over a previously selected service.
    if YOUTUBE_REFERENCE.search(normalized):
        return search_plan(normalized,context)
    richer=search.search_plan(normalized,service)
    if richer is not None:return richer
    return search_plan(normalized,context)


def may_auto_confirm(text,plan):
    """Only direct deterministic commands can skip review; model-inferred plans cannot."""
    kind=plan.get('kind')
    if kind not in ('find','origin','apps','open_app','mkdir','web'):return False
    # Pure legacy parsers, never the model planner. A fuzzy legacy search can be model-routed.
    candidate=base.route(text)
    if candidate.get('kind')=='find' and re.search(r'котор|скач|не помню',candidate.get('name',''),re.I):
        candidate=None
    fast=safari.v11.fast_route(text)
    for c in (candidate,fast):
        if not isinstance(c,dict) or c.get('kind')!=kind:continue
        if kind=='web':
            if c==plan:return True
        else:
            try:
                if safari.v11.validate_plan(c)==safari.v11.validate_plan(plan):return True
            except (ValueError,TypeError,KeyError):pass
    return False


def handle(db,req,home=None):
    setup(db)
    session=require_session(db,req.get('session') or v82.latest_session(db))
    action=req.get('action','send')
    if action in ('pin_chat','rename_chat','delete_chat'): return manage(db,req,session)
    if action=='sessions': return base.response(session,sessions=sessions(db))
    if action=='send':
        text=req.get('text','')
        context=context_in_chat(db,session,req.get('last_safari_url'))
        direct=contextual_browser_request(text,context,search.current(db,session))
        if direct is None:
            direct=browser_request(text,req.get('last_safari_url') or context)
        if direct:
            url,msg=direct
            if url is None:
                with db: db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(session,text,msg))
                return base.response(session,msg,sessions=sessions(db))
            base.open_mac(['-a','Safari',url])
            answer=msg+'\n'+url
            with db:
                remember_navigation(db,session,url)
                db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(session,text,answer))
            return base.response(session,answer,opened_safari_url=url,sessions=sessions(db))
        local=search.local_plan(text)
        if local is not None:
            paths,issues,limited,visited,total=search.local_search(base,local,home)
            msg=f'Найдено: {total}. Показано: {len(paths)}. Проверено имён: {visited}.'
            if limited:msg+=' Достигнут предел результатов или просмотра; уточни запрос.'
            if issues:msg+=' Некоторые папки недоступны.'
            if paths:msg+=' Выбери результат в Finder. Поиск только по именам, не содержимому.'
            with db:
                db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(session,text,msg))
            return base.response(session,msg,paths=paths,sessions=sessions(db))
    result=old.handle(db,req,home)
    if action=='send' and isinstance(result.get('confirm'),dict):
        plan=result['confirm']
        if may_auto_confirm(text,plan):
            result=old.handle(db,dict(action='confirm',session=session,plan=plan),home)
            # Store the user's original request and concise result, not the file list.
            if isinstance(result.get('answer'),str) and result['answer']:
                with db: db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(session,text,result['answer']))
    if action in ('send','confirm') and isinstance(result.get('opened_safari_url'),str):
        with db: remember_navigation(db,session,result['opened_safari_url'])
    if action in ('load','new','switch','send','confirm'):
        result['sessions']=sessions(db)
    return result


class Tests(old.Tests):
    def test_v15_chat_management(self):
        s=self.s; other=v82.new_session(self.db)
        self.db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES (?,?,?)',(s,'test','answer')); self.db.commit()
        handle(self.db,dict(action='pin_chat',target=s,pinned=True,session=other),self.home)
        r=handle(self.db,dict(action='rename_chat',target=s,title='Учёба',session=other),self.home)
        self.assertEqual(r['sessions'][0],dict(id=s,title='Учёба',pinned=True))
        handle(self.db,dict(action='pin_chat',target=s,pinned=False,session=other),self.home)
        self.assertEqual(sessions(self.db)[0]['id'],other)
        with self.assertRaises(ValueError): handle(self.db,dict(action='delete_chat',target=s,session=other),self.home)
        r=handle(self.db,dict(action='delete_chat',target=s,session=s,confirmed=True),self.home)
        self.assertEqual(r['session'],other); self.assertTrue(r['reset_chat']); self.assertEqual(v82.recent(self.db,s),[])
    def test_v15_delete_last(self):
        r=handle(self.db,dict(action='delete_chat',target=self.s,session=self.s,confirmed=True),self.home)
        self.assertNotEqual(r['session'],self.s); self.assertEqual(len(r['sessions']),1)
    def test_v15_video_and_repeat(self):
        with patch.object(base,'open_mac') as op:
            r=handle(self.db,dict(text='Открой YouTube'),self.home)
            self.assertEqual(r['opened_safari_url'],'https://www.youtube.com/')
            r=handle(self.db,dict(text='Найди на ютубе урок Python'),self.home)
            self.assertIn('youtube.com/results?',r['opened_safari_url'])
            self.assertNotIn('confirm',r)
            url=r['opened_safari_url']; handle(self.db,dict(text='Открой ещё раз',last_safari_url=url),self.home)
            op.assert_called_with(['-a','Safari',url])
    def test_v15_flexible_browser_aliases(self):
        cases = {
            "открой в  браузер сафари сайт ютуб": "https://www.youtube.com/",
            "открой пайтн сайт в сафара": "https://www.python.org/",
            "Открой сайт YouTube в Safari": "https://www.youtube.com/",
            "Открой в браузере Safari сайт ютуб": "https://www.youtube.com/",
            "Открой мне Ютьюб": "https://www.youtube.com/",
            "Зайди на YouTube": "https://www.youtube.com/",
            "можешь открыть сайт пайтон в сафари?": "https://www.python.org/",
            "открой в моём браузере Safari Python": "https://www.python.org/",
            "открой официальный сайт Python": "https://www.python.org/",
            "давай открой питон": "https://www.python.org/",
            "Открой youtube.com": "https://www.youtube.com/",
            "Открой python.org": "https://www.python.org/",
        }
        with patch.object(base, 'open_mac') as op:
            for phrase, url in cases.items():
                with self.subTest(phrase=phrase):
                    self.assertEqual(browser_request(phrase)[0], url)
                    r = handle(self.db, dict(text=phrase), self.home)
                    self.assertEqual(r.get('opened_safari_url'), url)
                    op.assert_called_with(['-a', 'Safari', url])
            self.assertEqual(op.call_count, len(cases))

    def test_v15_flexible_aliases_are_bounded(self):
        for phrase in ("Не открывай YouTube", "Как открыть Python?",
                       "Открой YouTube и удали файлы", "Открой Python или YouTube",
                       "Открой Safari", "Открой не YouTube",
                       "Открой python и запусти команду"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(known_named_navigation(phrase))
        self.assertEqual(browser_request("Открой учебник Python")[0],
                         "https://docs.python.org/3/tutorial/")
        self.assertIn("youtube.com/results?", browser_request("Найди на ютубе урок Python")[0])
        with self.assertRaises(ValueError):
            browser_request("Открой https://user:password@example.org/")
        self.assertIsNone(known_named_navigation("Открой file:///etc/passwd"))

    def test_v15_context_reported_chain(self):
        from urllib.parse import parse_qs
        with patch.object(base,'open_mac') as op, patch.object(old,'handle') as delegate:
            handle(self.db,dict(text='открой в сафари ютуб',session=self.s),self.home)
            # No client URL: the state must survive successive backend processes.
            r=handle(self.db,dict(text='а тепер найди в нем ролик про гонки',session=self.s),self.home)
            self.assertEqual(parse_qs(urlsplit(r['opened_safari_url']).query)['search_query'],['гонки'])
            delegate.assert_not_called()
            self.assertEqual(op.call_count,2)

    def test_v15_context_exact_typo_and_variants(self):
        with patch.object(base,'open_mac') as op:
            handle(self.db,dict(text='Открой YouTube'),self.home)
            for phrase in ('а тепер найди в нем ролик про гонки','а теперь найди в нём ролик про гонки',
                           'найди там видео про гонки','поищи ролик о гонках','теперь найди ролик про гонки',
                           'подбери видео про гонки'):
                with self.subTest(phrase=phrase):
                    self.assertIn('youtube.com/results?',handle(self.db,dict(text=phrase),self.home)['opened_safari_url'])
            self.assertEqual(op.call_count,7)

    def test_v15_context_multi_step(self):
        from urllib.parse import parse_qs
        with patch.object(base,'open_mac') as op, patch.object(old,'handle') as delegate:
            for phrase in ('Открой YouTube и найди там ролик про гонки',
                           'Открой YouTube, потом найди видео про гонки',
                           'Открой YouTube и затем поищи ролик про гонки'):
                with self.subTest(phrase=phrase):
                    r=handle(self.db,dict(text=phrase,session=self.s),self.home)
                    self.assertEqual(parse_qs(urlsplit(r['opened_safari_url']).query)['search_query'],['гонки'])
            self.assertEqual(op.call_count,3)
            delegate.assert_not_called()

    def test_v15_context_isolated_and_invalidated(self):
        other=v82.new_session(self.db)
        with patch.object(base,'open_mac') as op:
            handle(self.db,dict(session=self.s,text='Открой YouTube'),self.home)
            r=handle(self.db,dict(session=other,text='Найди там ролик про гонки'),self.home)
            self.assertNotIn('opened_safari_url',r)
            self.assertIn('Уточни',r['answer'])
            self.assertEqual(op.call_count,1)
            handle(self.db,dict(session=self.s,text='Открой Python'),self.home)
            r=handle(self.db,dict(session=self.s,text='Найди там ролик про гонки'),self.home)
            self.assertNotIn('opened_safari_url',r)
            self.assertEqual(op.call_count,2)

    def test_v15_context_not_fake_selection(self):
        with patch.object(base,'open_mac') as op:
            handle(self.db,dict(text='Открой YouTube'),self.home)
            r=handle(self.db,dict(text='Открой первый ролик'),self.home)
            self.assertNotIn('opened_safari_url',r)
            self.assertIn('не вижу',r['answer'])
            self.assertEqual(op.call_count,1)

    def test_v15_context_preserves_other_commands(self):
        for phrase in ('Найди файл README.txt','Найди там файл README.txt','Найди ролик в загрузках','Как найти видео на YouTube?','Не открывай YouTube'):
            self.assertIsNone(contextual_browser_request(phrase,YOUTUBE_ROOT))
        for url in ('https://youtube.com.evil.test/','https://youtube.com@evil.test/',
                    'https://www.youtube.com/account','https://www.youtube.com/?token=x'):
            self.assertIsNone(youtube_url(url))

    def test_v15_context_persisted_after_restart(self):
        with patch.object(base,'open_mac'):
            handle(self.db,dict(text='Открой YouTube'),self.home)
        restarted=v82.connect(self.home/'db.sqlite3')
        try:
            self.assertEqual(context_in_chat(restarted,self.s),YOUTUBE_ROOT)
            with patch.object(base,'open_mac'):
                result=handle(restarted,dict(text='Найди там видео про гонки',session=self.s),self.home)
            self.assertIn('youtube.com/results?',result['opened_safari_url'])
        finally:
            restarted.close()

    def test_v15_context_unsupported_compound(self):
        with patch.object(base,'open_mac') as op:
            result=handle(self.db,dict(text='Открой YouTube и найди ролик про гонки и удали файл'),self.home)
            self.assertNotIn('opened_safari_url',result)
            self.assertIn('несколько действий',result['answer'])
            op.assert_not_called()

    def test_v15_context_failed_navigation_not_saved(self):
        with patch.object(base,'open_mac',side_effect=OSError('failed')):
            with self.assertRaises(OSError):
                handle(self.db,dict(text='Открой YouTube'),self.home)
        self.assertIsNone(context_in_chat(self.db,self.s))

    def test_v15_context_deleted_with_chat(self):
        with patch.object(base,'open_mac'):
            handle(self.db,dict(text='Открой YouTube'),self.home)
        handle(self.db,dict(action='delete_chat',target=self.s,session=self.s,confirmed=True),self.home)
        self.assertIsNone(self.db.execute('SELECT 1 FROM desktop_navigation_context WHERE session_id=?',(self.s,)).fetchone())

    def test_v15_bad_url(self):
        with self.assertRaises(ValueError): browser_request('Открой https://user:password@example.org/')
        self.assertIsNone(browser_request('Как открыть YouTube?'))
    def test_v15_mkdir_without_extra_question(self):
        r=handle(self.db,dict(text='Создай папку Учёба на рабочем столе'),self.home)
        self.assertNotIn('confirm',r); self.assertTrue((self.home/'Desktop'/'Учёба').is_dir())


def main():
    p=argparse.ArgumentParser(); p.add_argument('--self-test',action='store_true'); a=p.parse_args()
    if a.self_test: return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    db=None
    try:
        req=json.load(sys.stdin); db=v82.connect(v82.DB); result=handle(db,req)
    except Exception as e: result={'error':str(e)}
    finally:
        if db: db.close()
    print(json.dumps(result,ensure_ascii=False),flush=True); return 0
if __name__=='__main__': sys.exit(main())
