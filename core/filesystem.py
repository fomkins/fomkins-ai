"""Local desktop bridge: user-selected actions only, no execution of model replies."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

import wikipedia as v9
v82 = v9.v82
AREAS = {'desktop':'Desktop', 'documents':'Documents', 'downloads':'Downloads'}
MAX_RESULTS = 40
SKIP = {'.app', '.bundle', '.pkg', '.photoslibrary', '.framework', '.git', '.venv', 'node_modules'}


def area_for(text):
    s = text.casefold()
    if re.search(r'рабоч\w*\s+стол\w*|\bdesktop\b', s): return 'desktop'
    if re.search(r'загрузк\w*|\bdownloads\b', s): return 'downloads'
    if re.search(r'документ\w*|\bdocuments\b', s): return 'documents'
    return 'all'


# Explicit requests only: no model-produced commands, no filesystem access here.
LOCATION = r'(?:у\s+меня\s+)?(?:на|в)\s+(?:мо[её]м\s+)?(?:рабоч\w*\s+стол\w*|загрузк\w*|документ\w*|desktop|downloads|documents)'
CREATE = r'(?:создай|создать|создал[аи]?|сделай|сделать|сделал[аи]?)'
FOLDER = r'(?:новую\s+)?(?:папку|папочку|каталог)'


def folder_request(text):
    t = text.strip().rstrip('?!').strip()
    t = re.sub(r'^(?:пожалуйста[, ]+|слушай[, ]+|можешь\s+(?:ли\s+)?|не мог\s+бы\s+|можно\s+|я хочу[,]?\s+чтобы\s+ты\s+|давай\s+)+', '', t, flags=re.I)
    m = re.match(r'^'+CREATE+r'\b\s*(?:мне\s+)?(?:пожалуйста[,]?\s+)?(.*)$', t, re.I)
    if not m: return None
    raw = m[1].strip()
    # Location may precede the object, follow it, or follow the name.
    locs = []
    prefix = re.match(LOCATION+r'\s+', raw, re.I)
    if prefix:
        locs.append(area_for(prefix[0])); raw = raw[prefix.end():]
    obj = re.match(FOLDER+r'(?=\s|$)\s*', raw, re.I)
    if not obj: return None
    raw = raw[obj.end():].strip()
    prefix = re.match(LOCATION+r'(?=\s|$)\s*', raw, re.I)
    if prefix:
        locs.append(area_for(prefix[0])); raw = raw[prefix.end():]
    suffix = re.search(r'\s+'+LOCATION+r'\s*$', raw, re.I)
    if suffix:
        locs.append(area_for(suffix[0])); raw = raw[:suffix.start()]
    raw = re.sub(r'^(?:с названием|под названием|с именем|(?:и\s+)?назови(?:\s+е[её])?|которая называется|с именем|названием)\s+', '', raw, flags=re.I).strip()
    raw = re.sub(r'[,]?\s+пожалуйста$', '', raw, flags=re.I).strip()
    # Clarify ambiguous or multi-action requests instead of guessing.
    if len(set(locs)) > 1 or not raw or re.search(r'\b(?:и\s+(?:создай|сделай|перенеси|скопируй|удали|открой|положи|добавь)|а\s+потом|затем)\b', raw, re.I):
        return {'kind':'clarify_folder'}
    if raw[-1:] == '.' and not raw.startswith(('«','"')): raw = raw[:-1].rstrip()
    if raw.startswith('«') and raw.endswith('»') or raw.startswith('"') and raw.endswith('"'): raw = raw[1:-1].strip()
    if not raw: return {'kind':'clarify_folder'}
    return {'kind':'mkdir','area':locs[0] if locs else 'desktop','name':raw}


def route(text):
    folder = folder_request(text)
    if folder is not None: return folder
    t = text.strip().rstrip('?!')
    t = re.sub(r'^пожалуйста[, ]+', '', t, flags=re.I)
    t = re.sub(r'^(?:можешь|можно)\s+(?:мне\s+)?', '', t, flags=re.I)
    m = re.match(r'^(?:скопируй|скопировать|вынеси|выведи)\s+(?:мне\s+)?(?:папку|файл)\s+(.+?)\s+на\s+рабоч\w*\s+стол\w*$',t,re.I)
    if m: return {'kind':'copy_find','name':m[1].strip(' «»\"'),'area':'all'}
    m = re.match(r'^найди\s+(?:мне\s+)?в\s+википедии\s+(.+)$', t, re.I)
    if m: return {'kind':'wiki','query':m[1].strip()}
    m = re.match(r'^(?:найди|найти|отыщи|покажи)\s+(?:мне\s+)?(?:все\s+)?(?:файл\w*|папк\w*|документ\w*)\s*(.*)$', t, re.I)
    if m:
        raw = m[1]
        area = area_for(raw)
        raw = re.sub(r'\s*(?:на|в)\s+(?:мо[её]м\s+)?(?:рабоч\w*\s+стол\w*|загрузк\w*|документ\w*|desktop|downloads|documents)\s*$', '', raw, flags=re.I)
        raw = re.sub(r'^(?:с названием|под названием|с именем)\s+', '', raw, flags=re.I)
        return {'kind':'find','area':area,'name':raw.strip(' «»"')}
    m = re.match(r'^(?:найди|поищи|найти|погугли|загугли)\s+(?:мне\s+)?(?:(?:в интернете|в браузере|в сафари|в safari|в гугле|в google)\s+)?(.+)$', t, re.I)
    if m and (re.search(r'в интернете|в браузере|в сафари|в safari|в гугле|в google', t, re.I) or re.match(r'^(?:погугли|загугли)', t, re.I)):
        q = re.sub(r'\s+в (?:интернете|браузере|сафари|safari|гугле|google)$', '', m[1], flags=re.I)
        return {'kind':'web','query':q.strip()}
    return {'kind':'chat'}


def root_for(area, home=None):
    if area not in AREAS: raise ValueError('Неизвестная папка')
    home = Path.home() if home is None else Path(home)
    root = home / AREAS[area]
    if root.is_symlink() or not root.is_dir(): raise ValueError(f'Нет доступной папки {root}')
    return root.resolve()


def safe_name(name):
    if not isinstance(name,str): raise ValueError('Имя должно быть строкой')
    name=name.strip()
    if not name or len(name)>100 or name.startswith('.') or any(c in name for c in '/\\:\x00\n\r') or any(ord(c)<32 for c in name):
        raise ValueError('Укажи одно обычное имя папки (без пути, точек в начале и спецсимволов).')
    return name.strip()


def find_files(name, area, home=None):
    if not isinstance(name,str) or len(name)>200: raise ValueError('Слишком длинное имя поиска')
    if area not in (*AREAS,'all'): raise ValueError('Неизвестная область')
    hits=[]; issues=[]; visited=0; limited=False
    def onerror(e):
        if len(issues)<5: issues.append(str(e))
    for key in AREAS if area=='all' else [area]:
        try: base=root_for(key,home)
        except ValueError as e: issues.append(str(e)); continue
        for folder, dirs, files in os.walk(base, followlinks=False, onerror=onerror):
            dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d.casefold() not in SKIP and Path(d).suffix.casefold() not in SKIP and not (Path(folder)/d).is_symlink())
            for n in dirs+sorted(files):
                visited+=1
                if visited>30000 or len(hits)>=MAX_RESULTS: limited=True; break
                p=Path(folder)/n
                if n.startswith('.') or p.is_symlink() or Path(n).suffix.casefold() in SKIP: continue
                if name.casefold() in n.casefold(): hits.append(str(p))
            if limited: break
        if limited: break
    return hits,issues,limited


def validate_reveal(path, home=None):
    p=Path(path)
    if not p.is_absolute() or '..' in p.parts: raise ValueError('Недопустимый путь')
    # Accept both the trusted home spelling and its canonical spelling.
    # Do not resolve the entire requested path before checking its components:
    # that would hide symlinks inside the permitted directories.
    trusted_home = Path.home() if home is None else Path(home)
    for key in AREAS:
        try: base=root_for(key,home)
        except ValueError: continue
        raw_base=trusted_home / AREAS[key]
        if p.is_relative_to(base):
            rel=p.relative_to(base)
        elif p.is_relative_to(raw_base):
            rel=p.relative_to(raw_base)
        else: continue
        p=base / rel
        current=base
        for piece in rel.parts:
            current=current/piece
            if piece.startswith('.') or current.is_symlink() or piece.casefold() in SKIP or Path(piece).suffix.casefold() in SKIP: raise ValueError('Этот путь недоступен')
        if p.exists() and p.resolve().is_relative_to(base): return p
    raise ValueError('Файл не найден в разрешённых папках')



def copy_plan(path,home=None):
    p=validate_reveal(path,home); dest=root_for('desktop',home)/safe_name(p.name)
    if dest.exists() or dest.is_symlink(): raise ValueError('На рабочем столе уже есть объект с таким именем.')
    if dest.is_relative_to(p): raise ValueError('Нельзя копировать папку внутрь неё самой.')
    total=0; count=0
    def entries(root):
        if root.is_file(): yield root; return
        if not root.is_dir(): raise ValueError('Поддерживаются только обычные файлы и папки.')
        def fail(e): raise e
        for folder,dirs,files in os.walk(root,followlinks=False,onerror=fail):
            for n in dirs+files:
                x=Path(folder)/n
                if n.startswith('.') or n.casefold() in SKIP or x.suffix.casefold() in SKIP or x.is_symlink():
                    raise ValueError('Внутри папки есть скрытый объект, пакет или ссылка. Выбери отдельную папку или файл.')
                yield x
    for x in entries(p):
        info=x.lstat(); count+=1
        if stat.S_ISREG(info.st_mode): total+=info.st_size
        elif not stat.S_ISDIR(info.st_mode): raise ValueError('Специальные файлы не копируются.')
        if count>1000 or total>100*1024*1024: raise ValueError('Лимит копирования: 1000 объектов и 100 МБ.')
    return p,dest,count,total


def copy_to_desktop(path,home=None):
    p,dest,count,total=copy_plan(path,home)
    if p.is_dir(): shutil.copytree(p,dest,symlinks=True)
    else:
        with p.open('rb') as src, dest.open('xb') as dst: shutil.copyfileobj(src,dst)
    return dest

def open_mac(args):
    if sys.platform!='darwin': raise ValueError('Действие доступно только на macOS')
    subprocess.run(['/usr/bin/open', *args],check=True,timeout=15)


def response(session, answer='', **kw): return dict(session=session,answer=answer,**kw)


def handle(db, req, home=None):
    session=req.get('session') or v82.latest_session(db)
    if type(session) is not int or not db.execute('SELECT 1 FROM chat_sessions WHERE id=?',(session,)).fetchone(): raise ValueError('Диалог не найден')
    action=req.get('action','send')
    if action=='load':
        return response(session,history=v82.recent(db,session))
    if action=='new': return response(v82.new_session(db),'Новый диалог.')
    if action=='reveal':
        p=validate_reveal(req['path'],home); open_mac(['-R',str(p)])
        return response(session,'Показано в Finder: '+p.name)
    if action=='copy_request':
        p,dest,count,total=copy_plan(req['path'],home)
        return response(session,f'Копировать {p} на {dest}? {count} объектов, {total/1024/1024:.2f} МБ. Оригинал останется.',confirm={'kind':'copy','path':str(p)})
    if action=='confirm':
        plan=req.get('plan',{})
        if plan.get('kind')=='copy':
            p=copy_to_desktop(plan['path'],home)
            return response(session,'Копия создана: '+str(p),paths=[str(p)])
        if plan.get('kind')=='mkdir':
            base=root_for(plan['area'],home); name=safe_name(plan['name']); p=base/name
            p.mkdir(exist_ok=False)
            return response(session,'Создана папка: '+str(p),paths=[str(p)])
        if plan.get('kind')=='web':
            query=v9.validate(plan['query'],'ru')
            open_mac(['https://www.google.com/search?'+urlencode({'q':query})])
            return response(session,'Поиск открыт в браузере по умолчанию.')
        if plan.get('kind')=='wiki':
            query=v9.validate(plan['query'],'ru')
            return run_existing(db,session,'/search '+query)
        raise ValueError('Неизвестное действие')
    if action!='send': raise ValueError('Неизвестная операция')
    text=req.get('text','').strip()
    if not text or len(text)>4000: raise ValueError('Введи сообщение до 4000 символов.')
    if text.startswith('/'): raise ValueError('В этом интерфейсе используй обычные слова, не команды терминала.')
    plan=route(text)
    if plan['kind']=='clarify_folder':
        return response(session,'Уточни одно имя папки и место, например: Создай на рабочем столе папку Фотки.')
    if plan['kind']=='mkdir':
        p=root_for(plan['area'],home)/safe_name(plan['name'])
        return response(session,'Создать папку '+str(p)+'?',confirm=plan)
    if plan['kind'] in ('web','wiki'):
        query=v9.validate(plan['query'],'ru')
        target='Google' if plan['kind']=='web' else 'Википедию'
        return response(session,'Отправить в '+target+' запрос «'+query+'»?',confirm=plan)
    if plan['kind'] in ('find','copy_find'):
        hits,issues,limited=find_files(plan['name'],plan['area'],home)
        msg=f'Найдено: {len(hits)}. Поиск по именам файлов и папок.'
        if plan['kind']=='copy_find': msg+=' Выбери нужный результат и нажми «Копировать на стол».'
        if limited: msg+=' Достигнут лимит просмотра; уточни имя.'
        if issues: msg+=' Некоторые папки недоступны: '+ '; '.join(issues)
        return response(session,msg,paths=hits)
    return run_existing(db,session,text)


def run_existing(db,session,text):
    with tempfile.TemporaryFile(mode='w+b') as log:
        sys.stdout.flush(); old=os.dup(1)
        try:
            os.dup2(log.fileno(),1)
            with contextlib.redirect_stderr(sys.stdout):
                session,status=v9.handle(db,session,text)
            sys.stdout.flush()
        finally:
            os.dup2(old,1); os.close(old)
        log.seek(max(0,log.seek(0,2)-18000)); output=log.read().decode('utf-8','replace')
    if v82.classify(text)=='chat':
        row=db.execute('SELECT question,answer FROM chat_turns WHERE session_id=? ORDER BY id DESC LIMIT 1',(session,)).fetchone()
        if status==0 and row and row[0]==text: output=row[1]
    return response(session,output.strip() or f'Завершено. Код {status}.',status=status)


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.home=Path(self.tmp.name).resolve()
        for area in AREAS.values(): (self.home/area).mkdir()
        self.db=v82.connect(self.home/'db.sqlite3'); self.addCleanup(self.db.close); self.s=v82.latest_session(self.db)
    def test_create_requires_confirm(self):
        r=handle(self.db,{'text':'Создай папку Учёба на рабочем столе'},self.home)
        self.assertFalse((self.home/'Desktop'/'Учёба').exists()); self.assertIn('confirm',r)
        handle(self.db,{'action':'confirm','plan':r['confirm']},self.home)
        self.assertTrue((self.home/'Desktop'/'Учёба').is_dir())
    def test_no_overwrite(self):
        p={'kind':'mkdir','area':'desktop','name':'Test'}; handle(self.db,{'action':'confirm','plan':p},self.home)
        with self.assertRaises(FileExistsError): handle(self.db,{'action':'confirm','plan':p},self.home)
    def test_traversal(self):
        for n in ('../secret','/tmp/x','.hidden','x/y'):
            with self.assertRaises(ValueError): safe_name(n)
    def test_find(self):
        (self.home/'Downloads'/'Python.pdf').touch(); (self.home/'Desktop'/'Python.txt').touch()
        r=handle(self.db,{'text':'Найди файл Python в загрузках'},self.home)
        self.assertEqual(r['paths'],[str(self.home/'Downloads'/'Python.pdf')])
    def test_symlink(self):
        (self.home/'Desktop'/'link').symlink_to(self.home/'Downloads',target_is_directory=True)
        self.assertEqual(find_files('link','desktop',self.home)[0],[])
        with self.assertRaises(ValueError): validate_reveal(self.home/'Desktop'/'link',self.home)
    def test_web(self):
        with patch(__name__+'.open_mac') as op:
            r=handle(self.db,{'text':'Найди в интернете Python'},self.home); op.assert_not_called()
            handle(self.db,{'action':'confirm','plan':r['confirm']},self.home); op.assert_called_once_with(['https://www.google.com/search?q=Python'])
    def test_wiki(self):
        with patch(__name__+'.run_existing',return_value={'answer':'OK'}) as fn:
            r=handle(self.db,{'text':'Найди в Википедии Python'},self.home); fn.assert_not_called()
            handle(self.db,{'action':'confirm','plan':r['confirm']},self.home); fn.assert_called_once_with(self.db,self.s,'/search Python')
    def test_folder_prefix(self):
        self.assertEqual(route('Создай папку на рабочем столе с названием Учёба'),{'kind':'mkdir','area':'desktop','name':'Учёба'})
    def test_folder_word_orders(self):
        for text,area,name in [
            ('Создай мне на рабочем столе папку Фотки','desktop','Фотки'),
            ('Можешь создать на рабочем столе папку «Фотки»?','desktop','Фотки'),
            ('Пожалуйста, сделай мне на рабочем столе папочку Фотки.','desktop','Фотки'),
            ('Я хочу, чтобы ты создал папку Фотки на рабочем столе','desktop','Фотки'),
            ('Создай в загрузках папку с названием Фото','downloads','Фото'),
            ('Создай папку в документах с именем Учёба','documents','Учёба'),
            ('Создай папку Фотки','desktop','Фотки'),
            ('Создай у меня на рабочем столе папку которая называется Фотки','desktop','Фотки'),
            ('Можешь ли создать папку на рабочем столе и назови её Фотки?','desktop','Фотки'),
            ('Создай папку Фотки на рабочем столе','desktop','Фотки'),
        ]:
            with self.subTest(text=text): self.assertEqual(route(text),{'kind':'mkdir','area':area,'name':name})
    def test_folder_variants_execute(self):
        with patch(__name__+'.run_existing') as model:
            r=handle(self.db,{'text':'Можешь создать мне на рабочем столе папку Фотки?'},self.home)
            self.assertIn('confirm',r); model.assert_not_called()
            self.assertFalse((self.home/'Desktop'/'Фотки').exists())
            done=handle(self.db,{'action':'confirm','plan':r['confirm']},self.home)
            self.assertTrue((self.home/'Desktop'/'Фотки').is_dir()); self.assertIn('Создана папка',done['answer'])
    def test_folder_ambiguity(self):
        for text in ('Создай папку','Создай папку Фотки и удали старую','Создай в загрузках папку Фотки на рабочем столе'):
            r=handle(self.db,{'text':text},self.home); self.assertNotIn('confirm',r); self.assertIn('Уточни',r['answer'])
    def test_folder_explanation_not_action(self):
        for text in ('Как создать папку Фотки на рабочем столе?', 'Объясни как создать папку', 'Напиши скрипт чтобы создать папку'):
            self.assertEqual(route(text),{'kind':'chat'})
    def test_folder_traversal_variant(self):
        with self.assertRaises(ValueError): handle(self.db,{'text':'Создай на рабочем столе папку ../outside'},self.home)
    def test_chat_route(self): self.assertEqual(route('Напиши программу на Python'),{'kind':'chat'})
    def test_history(self):
        r=handle(self.db,{'action':'load'},self.home); self.assertEqual(r['history'],[])
        self.assertNotEqual(handle(self.db,{'action':'new'},self.home)['session'],self.s)
    def test_reveal(self):
        p=self.home/'Documents'/'notes.txt'; p.touch()
        with patch(__name__+'.open_mac') as op:
            handle(self.db,{'action':'reveal','path':str(p)},self.home); op.assert_called_once_with(['-R',str(p)])
    def test_copy(self):
        p=self.home/'Documents'/'School'; p.mkdir(); (p/'a.txt').write_text('test')
        r=handle(self.db,{'action':'copy_request','path':str(p)},self.home)
        self.assertFalse((self.home/'Desktop'/'School').exists())
        handle(self.db,{'action':'confirm','plan':r['confirm']},self.home)
        self.assertEqual((self.home/'Desktop'/'School'/'a.txt').read_text(),'test'); self.assertTrue(p.exists())
        with self.assertRaises(ValueError): copy_to_desktop(p,self.home)
    def test_copy_link(self):
        p=self.home/'Documents'/'School'; p.mkdir(); (p/'link').symlink_to(self.home/'db.sqlite3')
        with self.assertRaises(ValueError): copy_plan(p,self.home)
    def test_home_alias(self):
        with tempfile.TemporaryDirectory() as temp:
            alias=Path(temp)/'home-alias'; alias.symlink_to(self.home,target_is_directory=True)
            p=self.home/'Documents'/'notes.txt'; p.write_text('test')
            aliased=alias/'Documents'/'notes.txt'
            self.assertEqual(validate_reveal(aliased,alias),p)
            self.assertEqual(validate_reveal(p,alias),p)
            self.assertEqual(find_files('notes','documents',alias)[0],[str(p)])
            with patch(__name__+'.open_mac') as op:
                handle(self.db,{'action':'reveal','path':str(aliased)},alias)
                op.assert_called_once_with(['-R',str(p)])
            self.assertEqual(copy_to_desktop(aliased,alias),self.home/'Desktop'/'notes.txt')
    def test_home_alias_rejects_inner_links(self):
        with tempfile.TemporaryDirectory() as temp:
            alias=Path(temp)/'home-alias'; alias.symlink_to(self.home,target_is_directory=True)
            (self.home/'Documents'/'link').symlink_to(self.home/'Downloads',target_is_directory=True)
            (self.home/'Downloads'/'notes.txt').touch()
            for path in (alias/'Documents'/'link'/'notes.txt',self.home/'Documents'/'link'/'notes.txt'):
                with self.assertRaises(ValueError): validate_reveal(path,alias)
            with self.assertRaises(ValueError): validate_reveal(alias/'db.sqlite3',alias)
            with self.assertRaises(ValueError): validate_reveal(alias/'Documents'/'..'/'db.sqlite3',alias)
    def test_home_alias_rejects_symlink_root(self):
        with tempfile.TemporaryDirectory() as temp:
            alias=Path(temp)/'home-alias'; alias.symlink_to(self.home,target_is_directory=True)
            (self.home/'Documents').rmdir()
            (self.home/'Documents').symlink_to(self.home/'Downloads',target_is_directory=True)
            (self.home/'Downloads'/'notes.txt').touch()
            with self.assertRaises(ValueError): validate_reveal(alias/'Documents'/'notes.txt',alias)
    def test_outside(self):
        with self.assertRaises(ValueError): validate_reveal(self.home/'db.sqlite3',self.home)


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--self-test',action='store_true'); a=parser.parse_args()
    if a.self_test: return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    db=None
    try:
        req=json.load(sys.stdin); db=v82.connect(v82.DB); result=handle(db,req)
    except Exception as e: result={'error':str(e)}
    finally:
        if db: db.close()
    print(json.dumps(result,ensure_ascii=False),flush=True)
    return 0

if __name__=='__main__': sys.exit(main())
