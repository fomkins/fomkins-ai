"""Bounded public search and local filename retrieval. No page scraping or model-generated actions."""
from pathlib import Path
import os
import re
import unicodedata
from urllib.parse import urlencode, urlsplit

SERVICES={
    'google':('Google','https://www.google.com/search','q'),
    'github':('GitHub','https://github.com/search','q'),
    'gitlab':('GitLab','https://gitlab.com/search','search'),
    'mdn':('MDN','https://developer.mozilla.org/en-US/search','q'),
    'stackoverflow':('Stack Overflow','https://stackoverflow.com/search','q'),
    'huggingface':('Hugging Face','https://huggingface.co/models','search'),
}
HOSTS={'google.com':'google','www.google.com':'google','github.com':'github','www.github.com':'github',
       'gitlab.com':'gitlab','developer.mozilla.org':'mdn','stackoverflow.com':'stackoverflow',
       'huggingface.co':'huggingface'}
# Only a service ID is remembered, not open tab URLs, private data, or model output.
def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS desktop_v172_search_context (
        session_id INTEGER PRIMARY KEY REFERENCES chat_sessions(id) ON DELETE CASCADE,
        service TEXT NOT NULL
    )''')

def service_for(url):
    try:
        u=urlsplit(url)
        if u.scheme in ('http','https') and not u.username and not u.password:
            return HOSTS.get(u.hostname or '')
    except (ValueError,TypeError):
        pass
    return None

def remember(db,session,url):
    db.execute('INSERT INTO desktop_v172_search_context(session_id,service) VALUES (?,?) '
               'ON CONFLICT(session_id) DO UPDATE SET service=excluded.service',(session,service_for(url) or ''))

def current(db,session):
    row=db.execute('SELECT service FROM desktop_v172_search_context WHERE session_id=?',(session,)).fetchone()
    return row[0] if row and row[0] in SERVICES else None

def flat(text):
    return ' '.join(unicodedata.normalize('NFKC',text).casefold().replace('ё','е').split())

LEAD=re.compile(r'^(?:(?:пожалуйста|давай|ну|слушай|так|а теперь|а тепер|теперь|дальше|затем|потом|а)[,\s]+)*(?:(?:можешь(?:\s+ли)?|можно|не мог бы|не могла бы)\s+)?(?:мне\s+)?',re.I)
SEARCH=re.compile(r'^(найди|найти|отыщи|отыскать|поищи|поискать|ищи|погугли|загугли|погуглить|загуглить|посмотри|посмотреть|подбери|подобрать|проверь|проверить)\s+(?:мне\s+)?(.+)$',re.I)
EXTRA=re.compile(r'(?:[,;]\s*|\b(?:и|затем|потом|после этого)\s+)(?:открой|открыть|зайди|перейди|найди|найти|поищи|покажи|создай|создать|удали|удалить|выбери|запусти|скачай|купи|отправь|установи|нажми|введи|выключи|перемести|скопируй|проверь|проверить)\b',re.I)
LOCATORS=(
 ('github',r'(?:на|в)\s+(?:github(?:\.com)?|гит\s*хабе?|гет\s*хабе?|гит\s*хабу)'),
 ('gitlab',r'(?:на|в)\s+(?:gitlab(?:\.com)?|гит\s*лабе?)'),
 ('mdn',r'(?:на|в)\s+(?:mdn|mozilla docs)'),
 ('stackoverflow',r'(?:на|в)\s+(?:stack\s*overflow|стак\s*оверфлоу)'),
 ('huggingface',r'(?:на|в)\s+(?:hugging\s*face|хаггинг\s*фейсе?)'),
 ('google',r'в\s+(?:интернете|сети|браузере(?:\s+(?:safari|сафари))?|safari|сафари|гугле|google)'),
 ('google',r'(?:через\s+(?:гугл|google|safari|сафари)|онлайн)'),
)
LOCATORS=[(site,re.compile(r'(?<!\w)'+pat+r'(?!\w)',re.I)) for site,pat in LOCATORS]
REFERENCE=re.compile(r'(?<!\w)(?:там|в\s+н[её]м|на\s+н[её]м|на\s+этом\s+сайте|в\s+этом\s+сервисе)(?!\w)',re.I)
LOCAL_SCOPE=re.compile(r'(?<!\w)(?:на\s+(?:мо[её]м\s+)?(?:рабочем\s+столе|десктопе|маке|mac|компьютере|диске)|в\s+(?:моих\s+)?(?:загрузках|документах|папке)|у\s+меня\s+на\s+компьютере)(?!\w)',re.I)
PRIVATE=re.compile(r'(?<!\w)(?:мой\s+пароль|мой\s+токен|мои\s+файлы|мой\s+файл|мой\s+документ|мои\s+документы|секретный\s+ключ)(?!\w)',re.I)

def search_plan(text,previous=None):
    if not isinstance(text,str) or not 1<=len(text)<=800 or '<|' in text or any(ord(c)<32 for c in text):
        return None
    t=LEAD.sub('',text.strip(),count=1)
    m=SEARCH.fullmatch(t)
    if not m:return None
    verb,q=m[1].casefold(),m[2].strip(' .!?')
    sites=[(site,rx) for site,rx in LOCATORS if rx.search(q)]
    distinct=set(site for site,_ in sites)
    if (sites or verb.startswith(('погугл','загугл')) or (previous and REFERENCE.search(q) and not LOCAL_SCOPE.search(q))) and (LOCAL_SCOPE.search(q) or PRIVATE.search(q)):
        return (None,'Этот запрос похож на локальные или личные данные. Для поиска по компьютеру укажи имя файла и папку; в интернет запрос не отправлен.')
    if LOCAL_SCOPE.search(q):return None
    if len(distinct)>1 and 'google' in distinct:distinct.remove('google')
    if len(distinct)>1:
        return (None,'Укажи один сервис поиска: например, GitHub или Google.')
    target=next(iter(distinct),None)
    ref=REFERENCE.search(q)
    if target is None:
        if verb.startswith(('погугл','загугл')):target='google'
        elif ref and previous in SERVICES:target=previous
        else:return None
    if EXTRA.search(q):
        return (None,'В запросе несколько действий. Отправь отдельную поисковую команду.')
    for _,rx in sites:q=rx.sub(' ',q)
    if ref:q=REFERENCE.sub(' ',q)
    q=' '.join(q.split()).strip(' .!?,«»"')
    if not q or len(q)>300:return (None,'Уточни запрос поиска (до 300 символов).')
    if target=='github':
        q=re.sub(r'^(?:репозиторий\s+с|репозитори[йия]|репы|проект(?:ы)?)\s+(?:про\s+|для\s+)?','',q,flags=re.I).strip()
    if not q:return (None,'Укажи, что найти.')
    label,base,key=SERVICES[target]
    params={key:q}
    if target=='github':params['type']='repositories'
    if target=='gitlab':params['scope']='projects'
    url=base+'?'+urlencode(params)
    return url,'Safari получил запрос открыть поиск '+label+': «'+q+'». Результаты не прочитаны и ни один не выбран автоматически.'

# Explicit local, bounded filename search. Never load content or follow symlinks.
AREA_RX=(
 ('desktop',re.compile(r'(?<!\w)(?:на\s+(?:мо[её]м\s+)?(?:рабочем\s+столе|десктопе)|(?:в|на)\s+desktop)(?!\w)',re.I)),
 ('downloads',re.compile(r'(?<!\w)в\s+(?:моих\s+)?(?:загрузках|downloads)(?!\w)',re.I)),
 ('documents',re.compile(r'(?<!\w)в\s+(?:моих\s+)?(?:документах|documents)(?!\w)',re.I)),
)
KINDS={
 'pdf':{'.pdf'},'docx':{'.docx','.doc'},'документы':{'.pdf','.docx','.doc','.txt','.rtf','.pages','.md','.odt'},
 'py':{'.py'},'python':{'.py'},'js':{'.js','.mjs','.cjs'},'html':{'.html','.htm'},'zip':{'.zip'},'архивы':{'.zip','.tar','.gz','.7z','.rar'},
 'фотографии':{'.png','.jpg','.jpeg','.heic','.webp','.gif'},'фото':{'.png','.jpg','.jpeg','.heic','.webp','.gif'},
 'картинки':{'.png','.jpg','.jpeg','.heic','.webp','.gif'},'png':{'.png'},'jpg':{'.jpg','.jpeg'},
 'mp4':{'.mp4'},'видео':{'.mp4','.mov','.mkv','.webm'},'txt':{'.txt'},'json':{'.json'},'xlsx':{'.xlsx','.xls'},
}
TYPE_RX=r'(?:pdf|docx|py|js|html|zip|png|jpg|mp4|txt|json|xlsx)'
OBJECT=re.compile(r'^(?:все\s+)?(?P<obj>файл(?:ы|а)?|папк[уаи]|каталог(?:и)?|документ(?:ы)?|архив(?:ы)?|фотографии|фото|картинки)(?:\s+|$)',re.I)
TYPE_FIRST=re.compile(r'^(?:все\s+)?(?:\.)?(?P<typ>'+TYPE_RX+r')(?:[- ]файл(?:ы|а)?|[- ]документ(?:ы|а)?)?(?:\s+|$)',re.I)
LOCAL_VERB=re.compile(r'^(?:найди|найти|отыщи|отыскать|поищи|поискать|покажи|показать|ищи|где\s+(?:лежит|находится|хранится|есть))\s+(?:мне\s+)?(.+)$',re.I)

def local_plan(text):
    if not isinstance(text,str) or not 1<=len(text)<=800 or '<|' in text:return None
    t=LEAD.sub('',text.strip(),count=1).strip(' .!?')
    m=LOCAL_VERB.fullmatch(t)
    if not m:return None
    raw=m[1].strip()
    if EXTRA.search(raw) or any(rx.search(raw) for _,rx in LOCATORS) or re.search(r'\b(?:на|в)\s+(?:youtube|ютубе?|ютьюбе?|википедии)\b',raw,re.I):
        return None
    areas=[(area,rx) for area,rx in AREA_RX if rx.search(raw)]
    if len(areas)>1:return None
    area=areas[0][0] if areas else 'all'
    for _,rx in areas:raw=rx.sub(' ',raw)
    raw=re.sub(r'(?<!\w)(?:у\s+меня|на\s+(?:мо[её]м\s+)?(?:маке|mac|компьютере))(?!\w)',' ',raw,flags=re.I)
    raw=' '.join(raw.split()).strip(' ,')
    obj=OBJECT.match(raw);first=TYPE_FIRST.match(raw)
    if not obj and not first:return None
    dirs=False;files=False;exts=None
    if obj:
        word=obj['obj'].casefold();raw=raw[obj.end():].strip()
        dirs=word.startswith(('папк','каталог'))
        files=word.startswith(('файл','документ','архив')) or word in KINDS
        if word in KINDS:exts=KINDS[word]
        if word=='архив':exts=KINDS['архивы']
        if word=='документ' and not raw:exts=KINDS['документы']
        typ=re.match(r'^(?:формата\s+|с\s+расширением\s+|типа\s+)?\.?('+TYPE_RX+r')(?:\s+|$)',raw,re.I)
        if typ and (typ.end()==len(raw) or re.match(r'^(?:формата|с расширением|типа|\.)',raw,re.I)):
            exts=KINDS[typ[1].lower()];raw=raw[typ.end():].strip();files=True
    else:
        exts=KINDS[first['typ'].lower()];files=True;raw=raw[first.end():].strip()
    raw=re.sub(r'^(?:с названием|под названием|с именем|по названию|названием|про|на тему|по)\s+','',raw,flags=re.I)
    raw=raw.strip(' «»"!?')
    if raw.endswith('.') and not raw.endswith('..'):raw=raw[:-1]
    if len(raw)>200 or any(c in raw for c in '/\\\x00\n\r') or (not raw and not (exts or dirs)):return None
    if raw and re.search(r'\b(?:и|затем|потом)\s+(?:удали|отправь|скачай|открой|создай)\b',raw,re.I):return None
    return dict(name=raw,area=area,exts=exts,dirs=dirs,files=files)

def name_key(s):
    s=re.sub(r'(?<=[a-zа-яё])(?=[A-ZА-ЯЁ])',' ',s)
    return ' '.join(re.findall(r'[^\W_]+',flat(s),re.UNICODE))

ALIASES={
    'пайтон':'python','пайтону':'python','питон':'python','питону':'python',
    'гитхаб':'github','гетхаб':'github','фомкинс':'fomkins',
}
def equivalent(token):
    return ALIASES.get(token,token)

def score_name(name,query):
    if not query:return 1
    raw=flat(name);q=flat(query)
    if raw==q:return 100
    if flat(Path(name).stem)==q:return 95
    n=name_key(name);k=name_key(query)
    if not k:return 0
    if n==k or name_key(Path(name).stem)==k:return 90
    if q in raw:return 80
    if k in n:return 70
    parts=k.split();tokens=n.split()
    if all(any(t.startswith(p) for t in tokens) for p in parts):return 55
    if all(any(equivalent(t).startswith(equivalent(p)) for t in tokens) for p in parts):return 40
    return 0

def local_search(base,plan,home=None):
    if plan['area'] not in (*base.AREAS,'all'):raise ValueError('Неизвестная область поиска.')
    candidates=[];issues=[];visited=0;limited=False
    def error(e):
        if len(issues)<5:issues.append(str(e))
    for area in base.AREAS if plan['area']=='all' else [plan['area']]:
        try:root=base.root_for(area,home)
        except ValueError as e:error(e);continue
        for folder,dirs,files in os.walk(root,followlinks=False,onerror=error):
            dirs[:]=sorted(d for d in dirs if not d.startswith('.') and d.casefold() not in base.SKIP and Path(d).suffix.casefold() not in base.SKIP and not (Path(folder)/d).is_symlink())
            for n,is_dir in [(d,True) for d in dirs]+[(f,False) for f in sorted(files)]:
                visited+=1
                if visited>30000:limited=True;break
                if n.startswith('.') or Path(n).suffix.casefold() in base.SKIP or n.casefold() in base.SKIP:continue
                if (plan['dirs'] and not is_dir) or (plan['files'] and is_dir):continue
                if plan['exts'] and Path(n).suffix.casefold() not in plan['exts']:continue
                score=score_name(n,plan['name'])
                if not score:continue
                p=Path(folder)/n
                if p.is_symlink() or (not is_dir and not p.is_file()):continue
                candidates.append((-score,str(p).casefold(),str(p)))
            if limited:break
        if limited:break
    candidates.sort()
    paths=[p for _,_,p in candidates[:base.MAX_RESULTS]]
    return paths,issues,limited or len(candidates)>base.MAX_RESULTS,visited,len(candidates)
