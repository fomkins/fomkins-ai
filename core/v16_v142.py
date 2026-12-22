"""V14: conversational file selection and bounded, reversible cleanup."""
import argparse
import json
import re
import stat
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import v16_v142_safari as v13
v82 = v13.v82
base = v13.v11.base

TYPES = {'.zip', '.dmg', '.pkg', '.tar', '.gz', '.7z', '.rar'}
MIN_AGE = 7 * 86400
MIN_SIZE = 10 * 1024 * 1024


def candidate(path, home=None):
    p = base.validate_reveal(path, home)
    root = base.root_for('downloads', home)
    if p.parent != root or p.suffix.lower() not in TYPES or any(ord(c)<32 for c in p.name):
        raise ValueError('Можно выбрать только архив или установщик непосредственно в Загрузках.')
    s = p.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_size < MIN_SIZE or time.time()-s.st_mtime < MIN_AGE:
        raise ValueError('Файл не подходит: нужен обычный файл от 10 МБ, не изменявшийся минимум 7 дней.')
    return p, [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns]


def candidates(home=None):
    root = base.root_for('downloads', home)
    rows = []
    for i, p in enumerate(root.iterdir()):
        if i >= 15000: break
        try:
            if p.name.startswith('.') or p.suffix.lower() not in TYPES: continue
            p, identity = candidate(str(p), home)
            rows.append((identity[2], str(p)))
        except (ValueError, OSError): continue
    return sorted(rows, reverse=True)[:30]


TRASH_SCRIPT = '''on run argv
    set chosenFile to POSIX file (item 1 of argv) as alias
    tell application "Finder" to delete chosenFile
end run'''


def move_to_trash(path):
    if sys.platform != 'darwin': raise ValueError('Перемещение в корзину доступно только на macOS.')
    subprocess.run(['/usr/bin/osascript', '-e', TRASH_SCRIPT, str(path)], check=True, timeout=30, capture_output=True)
    if path.exists() or path.is_symlink(): raise ValueError('Finder не подтвердил перемещение файла.')


CLEAN = re.compile(r'(?:очист|почист|мусор|освобод|прибра|лишн|ненужн|забит|заканчива|мало\s+мест)', re.I)
CONTEXT = re.compile(r'(?:мак|mac|комп|диск|загруз|мест|архив|установщик|мусор|файл)', re.I)
EXPLAIN = re.compile(r'^\s*(?:как\b|почему\b|объясни\b|напиши\b|что\s+такое)', re.I)

def cleanup_request(text):
    return isinstance(text,str) and len(text)<=800 and not EXPLAIN.search(text) and bool(CLEAN.search(text) and CONTEXT.search(text))


def handle(db, req, home=None):
    session=req.get('session') or v82.latest_session(db)
    if type(session) is not int or not db.execute('SELECT 1 FROM chat_sessions WHERE id=?',(session,)).fetchone(): raise ValueError('Диалог не найден.')
    action=req.get('action','send')
    if action=='send' and cleanup_request(req.get('text','')):
        rows=candidates(home)
        msg='Кандидаты на очистку: архивы и установщики прямо в Загрузках, от 10 МБ и старше 7 дней по дате изменения. Это не обязательно мусор.\n'
        msg+=f'Найдено: {len(rows)}; суммарный размер показанных файлов: {sum(s for s,_ in rows)/1048576:.1f} МБ.\n'
        for i,(size,path) in enumerate(rows,1): msg+=f'{i}. {Path(path).name} — {size/1048576:.1f} МБ\n'
        msg+='Ничего не удалено. Напиши «покажи 1» или «в корзину 1», чтобы выбрать один файл.' if rows else 'Подходящих файлов не найдено. Ничего не изменено.'
        return base.response(session,msg,paths=[p for _,p in rows],cleanup=True)
    if action=='trash_request':
        p, identity=candidate(req.get('path',''),home)
        return base.response(session, f'Переместить в корзину только этот файл?\n{p}\nРазмер: {identity[2]/1048576:.1f} МБ. Корзина не будет очищена.',confirm={'kind':'trash_candidate','path':str(p),'identity':identity})
    if action=='confirm' and isinstance(req.get('plan'),dict) and req['plan'].get('kind')=='trash_candidate':
        plan=req['plan']
        if set(plan)!={'kind','path','identity'}: raise ValueError('Некорректный план.')
        p, identity=candidate(plan['path'],home)
        if identity != plan['identity']: raise ValueError('Файл изменился после подтверждения. Повтори поиск.')
        move_to_trash(p)
        return base.response(session,'Перемещён в корзину: '+p.name+'\nКорзина не очищена. Повтори поиск для обновления списка.',paths=[])
    result=v13.handle(db,req,home)
    if isinstance(result.get("answer"),str):
        result["answer"]=result["answer"].replace("Выбери нужный результат и нажми «Копировать на стол».", "Выбери нужный результат по номеру в чате.")
    return result


class Tests(v13.Tests):
    def old_file(self, name='old.zip'):
        import os
        p=self.home/'Downloads'/name
        with p.open('wb') as f: f.truncate(MIN_SIZE)
        t=time.time()-8*86400; os.utime(p,(t,t))
        return p
    def test_v14_cleanup_readonly(self):
        p=self.old_file(); self.old_file('notes.pdf')
        with patch(__name__+'.move_to_trash') as fn:
            r=handle(self.db,{'text':'Помоги очистить мак от мусора'},self.home)
            self.assertEqual(r['paths'],[str(p)]); self.assertTrue(r['cleanup']); fn.assert_not_called()
    def test_v14_confirm(self):
        p=self.old_file()
        with patch(__name__+'.move_to_trash') as fn:
            r=handle(self.db,{'action':'trash_request','path':str(p)},self.home); fn.assert_not_called()
            handle(self.db,{'action':'confirm','plan':r['confirm']},self.home); fn.assert_called_once_with(p)
    def test_v14_changed(self):
        p=self.old_file(); r=handle(self.db,{'action':'trash_request','path':str(p)},self.home)
        with p.open('ab') as f: f.write(b'x')
        with patch(__name__+'.move_to_trash') as fn:
            with self.assertRaises(ValueError): handle(self.db,{'action':'confirm','plan':r['confirm']},self.home)
            fn.assert_not_called()
    def test_v14_reject_other_types(self):
        p=self.old_file('notes.pdf')
        with self.assertRaises(ValueError): candidate(str(p),self.home)
    def test_v14_reject_link(self):
        p=self.old_file(); link=p.with_name('link.zip'); link.symlink_to(p)
        with self.assertRaises(ValueError): candidate(str(link),self.home)
    def test_v14_reject_nested(self):
        p=self.old_file(); sub=p.parent/'sub'; sub.mkdir(); target=sub/p.name; p.rename(target)
        with self.assertRaises(ValueError): candidate(str(target),self.home)
    def test_v14_explain(self): self.assertFalse(cleanup_request('Как очистить Mac?'))
    def test_v14_reject_fresh(self):
        p=self.home/'Downloads'/'fresh.zip'
        with p.open('wb') as f: f.truncate(MIN_SIZE)
        with self.assertRaises(ValueError): candidate(str(p),self.home)


    def test_v141_screenshot_phrases(self):
        for q in ['привет открой страницу пайтон в сафари','открой в браузере сафари сайт пайтон','да открой мне пайтон прям у меня в сафари','Открой сайт Python ещё раз','Открой мне сайт Python в моём браузере Safari']:
            with self.subTest(q=q):
                self.assertEqual(v13.route(q),{'kind':'safari_open','url':'https://www.python.org/'})
    def test_v141_repeat_calls(self):
        with patch.object(v13,'open_page') as op:
            for q in ['привет открой страницу пайтон в сафари','открой в браузере сафари сайт пайтон']:
                r=handle(self.db,{'text':q,'session':self.s},self.home)
                self.assertEqual(r['confirm']['kind'],'safari_open')
                result=handle(self.db,{'action':'confirm','session':self.s,'plan':r['confirm']},self.home)
                self.assertEqual(result['opened_safari_url'],'https://www.python.org/')
            self.assertEqual(op.call_count,2)
    def test_v141_repeat_context(self):
        u='https://www.python.org/'
        r=handle(self.db,{'text':'Открой ещё раз','last_safari_url':u},self.home)
        self.assertEqual(r['confirm'],{'kind':'safari_open','url':u})
        self.assertNotIn('confirm',handle(self.db,{'text':'Открой ещё раз'},self.home))
        with self.assertRaises(ValueError):
            handle(self.db,{'text':'Открой ещё раз','last_safari_url':'file:///etc/passwd'},self.home)
    def test_v141_unknown_browser_not_app(self):
        with patch.object(v13.v12,'handle') as delegate,patch.object(v13,'open_page') as op:
            r=handle(self.db,{'text':'Открой в Safari сайт неизвестный'},self.home)
            self.assertNotIn('confirm',r); delegate.assert_not_called(); op.assert_not_called()
    def test_v141_no_unrequested_action(self):
        for q in ['Не открывай сайт Python','Как открыть сайт Python?','Открой Safari','Открой Telegram']:
            self.assertIsNone(v13.route(q),q)
        self.assertNotEqual(v13.route('Открой сайт Python и удали файлы').get('kind'),'safari_open')

    def test_v142_exact_reported_phrase(self):
        q='Открой в моем браузере Safari официальную страницу Apple'
        with patch.object(v13,'open_page') as op,patch.object(v13,'model_destination') as model:
            r=handle(self.db,{'text':q,'session':self.s},self.home)
            self.assertEqual(r['confirm'],{'kind':'safari_open','url':'https://www.apple.com/'})
            model.assert_not_called(); op.assert_not_called()
            r=handle(self.db,{'action':'confirm','session':self.s,'plan':r['confirm']},self.home)
            op.assert_called_once_with('https://www.apple.com/')
            self.assertEqual(r['opened_safari_url'],'https://www.apple.com/')
    def test_v142_variants(self):
        for q in ['Открой главную страницу компании Apple','Привет, открой мне официальный сайт Эпл в Сафари','Открой Apple в Safari']:
            with self.subTest(q=q): self.assertEqual(v13.route(q)['url'],'https://www.apple.com/')
        self.assertEqual(v13.route('Открой документацию Apple')['url'],'https://developer.apple.com/documentation/')
    def test_v142_repeated_apple(self):
        with patch.object(v13,'open_page') as op:
            last=None
            for q in ['Открой в моем браузере Safari официальную страницу Apple','Открой ещё раз','Открой документацию Apple']:
                r=handle(self.db,{'text':q,'session':self.s,'last_safari_url':last},self.home)
                r=handle(self.db,{'action':'confirm','session':self.s,'plan':r['confirm']},self.home)
                last=r['opened_safari_url']
            self.assertEqual([x.args[0] for x in op.call_args_list],['https://www.apple.com/','https://www.apple.com/','https://developer.apple.com/documentation/'])
    def test_v142_semantic_fallback(self):
        q='Выведи в браузере веб-ресурс службы поддержки Apple'
        with patch.object(v13,'model_destination',return_value={'kind':'safari_open','url':'https://support.apple.com/'}) as model,patch.object(v13,'open_page') as op:
            r=handle(self.db,{'text':q,'session':self.s},self.home)
            self.assertEqual(r['confirm']['url'],'https://support.apple.com/'); model.assert_called_once(); op.assert_not_called()
    def test_v142_invalid_model_choices(self):
        for raw in ['{"destination":"python_home"}','{"destination":"https://evil.test"}','{"destination":"apple_home","script":"x"}','[]','not JSON']:
            with self.subTest(raw=raw),self.assertRaises(ValueError): v13.parse_choice(raw,['apple_home'])
        self.assertEqual(v13.parse_choice('{"destination":"apple_home"}',['apple_home'])['url'],'https://www.apple.com/')
    def test_v142_fallback_failure(self):
        with patch.object(v13,'model_destination',side_effect=ValueError('bad result')),patch.object(v13,'open_page') as op:
            r=handle(self.db,{'text':'Выведи в браузере веб-ресурс Apple'},self.home)
            self.assertTrue(r['browser_clarify']); self.assertNotIn('confirm',r); op.assert_not_called()
    def test_v142_read_scope_unchanged(self):
        self.assertEqual(v13.open_url('https://www.apple.com/'),'https://www.apple.com/')
        for url in ['https://www.apple.com/','https://www.apple.com/shop/account','https://www.apple.com/?token=x']:
            with self.assertRaises(ValueError): v13.public_url(url)
        with self.assertRaises(ValueError): v13.open_url('https://www.apple.com/shop/account')
    def test_v142_model_not_for_negation_or_compound(self):
        for q in ['Не открывай сайт Apple','Как открыть сайт Apple?','Открой сайт Apple и удали файлы','Открой сайт Apple и Python','Открой Safari','Открой сайт https://evil.test/']:
            self.assertEqual(v13.candidate_ids(q),[],q)
    def test_v142_actual_open_arguments(self):
        with patch.object(v13.sys,'platform','darwin'),patch.object(v13.subprocess,'run') as run:
            v13.open_page('https://www.apple.com/')
            run.assert_called_once_with(['/usr/bin/open','-a','Safari','https://www.apple.com/'],check=True,timeout=15)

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
