"""GPT-OSS Custom V8.2 — local chat, bounded context and existing project tools."""
from pathlib import Path
import argparse
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import journal as v81
import compatibility as v8

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / 'memory' / 'history.sqlite3'
FINAL = '<|channel|>final<|message|>'
TOKEN_BUDGET = 3072
OUTPUT_BUDGET = 3072
RECENT_TURNS = 8
PROJECT_REQUEST = re.compile(r'^\s*(?:пожалуйста[, ]+)?(?:создай|сделай|разработай|сгенерируй|напиши)\s+(?:мне\s+)?', re.I)
PROJECT_OBJECT = re.compile(r'\b(?:сайт\w*|лендинг\w*|веб\w*|проект\w*|программ\w*|приложени\w*|утилит\w*|калькулятор\w*)\b', re.I)
HELP = '''Обычный текст — диалог с GPT. В приложении есть явные шаблоны проектов; произвольный код не запускается.
/chat ТЕКСТ — только ответ, без запуска инструментов
/new — новый диалог (старые сохранены)
/chats — список диалогов
/resume ID — вернуться к диалогу
/chat-history — последние сообщения текущего диалога
/chat-clear — очистить текущий диалог с подтверждением
/history — история проектных заданий
/projects — список проектов
/projects — список проектов (создание шаблона через Fomkins AI)
/help — помощь, /exit — выход
Чат полностью локальный, без веб-поиска. История не зашифрована.
'''


def connect(path):
    db = v81.connect(path)
    db.execute('PRAGMA foreign_keys=ON')
    db.executescript('''
    CREATE TABLE IF NOT EXISTS chat_sessions (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS chat_turns (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      session_id INTEGER NOT NULL REFERENCES chat_sessions(id),
      question TEXT NOT NULL, answer TEXT NOT NULL,
      created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    ''')
    db.commit()
    return db


def new_session(db):
    cur = db.execute('INSERT INTO chat_sessions DEFAULT VALUES')
    db.commit()
    return cur.lastrowid


def latest_session(db):
    row = db.execute('SELECT id FROM chat_sessions ORDER BY id DESC LIMIT 1').fetchone()
    return row[0] if row else new_session(db)


def recent(db, session):
    rows = db.execute('SELECT question,answer FROM chat_turns WHERE session_id=? ORDER BY id DESC LIMIT ?',
                      (session, RECENT_TURNS)).fetchall()
    return list(reversed(rows))


def classify(text):
    # The public desktop agent handles explicit, validated templates itself.
    # All other coding requests are text chat; no legacy Docker jobs are launched.
    return 'chat'


def make_context(tokenizer, pairs, question, budget=TOKEN_BUDGET):
    def build(turns):
        messages = []
        for q, a in turns:
            messages.extend([{'role': 'user', 'content': q}, {'role': 'assistant', 'content': a}])
        messages.append({'role': 'user', 'content': question})
        return tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=True)
    kept = list(pairs)
    tokens = build(kept)
    if len(tokens) <= budget:
        return tokens, len(kept)
    # Find the longest recent suffix fitting the same budget with fewer re-tokenizations.
    low, high, best = 0, len(kept)-1, None
    while low <= high:
        n = (low+high)//2
        prompt = build(kept[-n:] if n else [])
        if len(prompt) <= budget:
            best = (prompt, n)
            low = n+1
        else:
            high = n-1
    if best is None:
        raise ValueError(f'Запрос длиннее бюджета контекста ({budget} токенов). Раздели его на части.')
    return best


def final_answer(raw):
    if FINAL not in raw:
        raise ValueError('Модель не сформировала окончательный ответ.')
    text = raw.split(FINAL, 1)[1]
    # Do not expose internal channel or protocol markers.
    text = text.split('<|', 1)[0].strip()
    if not text:
        raise ValueError('Окончательный ответ пуст.')
    return text


def worker(request_path, result_path):
    from mlx_lm import load, stream_generate
    from mlx_lm.sample_utils import make_sampler, make_logits_processors
    from quality import loop_detected

    req = json.loads(request_path.read_text(encoding='utf-8'))
    model, tokenizer = load(str(ROOT / 'model'))
    tokens, used = make_context(tokenizer, req['pairs'], req['question'])
    print(f'[CHAT] Контекст: {len(tokens)} токенов, предыдущих пар: {used}', flush=True)
    stream = stream_generate(
        model, tokenizer, prompt=tokens, max_tokens=OUTPUT_BUDGET,
        prefill_step_size=256, sampler=make_sampler(temp=0.2),
        logits_processors=make_logits_processors(repetition_penalty=1.08, repetition_context_size=128),
    )
    chunks = []
    last = None
    guarded = False
    try:
        for last in stream:
            chunks.append(last.text)
            if '\n' in last.text and loop_detected(''.join(chunks)):
                guarded = True
                break
    finally:
        stream.close()
    if guarded:
        raise ValueError('Обнаружено зацикливание; ответ не сохранён. Можно повторить запрос.')
    answer = final_answer(''.join(chunks))
    truncated = getattr(last, 'finish_reason', None) == 'length'
    result_path.write_text(json.dumps({'answer': answer, 'truncated': truncated}, ensure_ascii=False), encoding='utf-8')


def ask(db, session, question):
    question = question.strip()
    if not question or len(question) > 16000:
        raise ValueError('Введи непустой запрос до 16000 символов.')
    if '<|' in question:
        raise ValueError('Служебные маркеры модели не поддерживаются в сообщениях.')
    with tempfile.TemporaryDirectory(prefix='gpt-chat-') as tmp:
        req, out = Path(tmp) / 'request.json', Path(tmp) / 'result.json'
        req.write_text(json.dumps({'question': question, 'pairs': recent(db, session)}, ensure_ascii=False), encoding='utf-8')
        print('[CHAT] Загружаем локальную модель. Docker для чата не нужен.', flush=True)
        subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', str(req), str(out)],
                       cwd=ROOT, check=True, timeout=600)
        result = json.loads(out.read_text(encoding='utf-8'))
    print('\nGPT: ' + result['answer'])
    if result['truncated']:
        print('[Ответ достиг лимита генерации и может быть неполным. В историю не добавлен.]')
        return 1
    db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES(?,?,?)', (session, question, result['answer']))
    db.commit()
    return 0


def handle(db, session, line):
    line = line.strip()
    if not line:
        return session, 0
    cmd, _, rest = line.partition(' ')
    if cmd == '/help':
        print(HELP + v8.HELP + v81.EXTRA_HELP); return session, 0
    if cmd == '/new':
        session = new_session(db); print(f'Новый диалог #{session}'); return session, 0
    if cmd == '/chats':
        for ident, created, first in db.execute('''SELECT s.id,s.created,
             (SELECT question FROM chat_turns WHERE session_id=s.id ORDER BY id LIMIT 1)
             FROM chat_sessions s ORDER BY s.id DESC LIMIT 50'''):
            print(f'#{ident} | {created} | {(first or "пустой диалог")[:80]}')
        return session, 0
    if cmd == '/resume':
        ident = int(rest)
        if not db.execute('SELECT 1 FROM chat_sessions WHERE id=?', (ident,)).fetchone():
            raise ValueError('Диалог не найден')
        print(f'Диалог #{ident}'); return ident, 0
    if cmd == '/chat-history':
        for q, a in recent(db, session):
            print(f'\nТы: {q}\nGPT: {a}')
        return session, 0
    if cmd == '/chat-clear':
        if input('Очистить текущий диалог? Введи DELETE: ') == 'DELETE':
            db.execute('DELETE FROM chat_turns WHERE session_id=?', (session,)); db.commit()
            print('Диалог очищен; проекты и другие диалоги сохранены.')
        return session, 0
    if cmd == '/chat':
        return session, ask(db, session, rest)
    if line.startswith('/'):
        if cmd not in ('/history','/show','/last','/history-clear','/projects','/web','/python','/check','/repair','/shop-repair'):
            raise ValueError('Неизвестная команда. /help — помощь.')
        return session, v81.handle(db, line)
    mode = classify(line)
    if mode == 'chat':
        return session, ask(db, session, line)
    # Only user-entered task text reaches the existing project dispatcher.
    # Model replies are never interpreted as host commands.
    return session, v81.handle(db, line, mode)


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'memory' / 'history.sqlite3'
        self.db = connect(self.path)
        self.addCleanup(self.db.close)
        self.session = latest_session(self.db)

    def test_chat_route(self):
        self.assertEqual(classify('Объясни функции Python'), 'chat')
        self.assertEqual(classify('Как создать сайт?'), 'chat')
        self.assertEqual(classify('Привет'), 'chat')

    def test_project_route(self):
        self.assertEqual(classify('Создай сайт портфолио'), 'chat')
        self.assertEqual(classify('Напиши программу на Python'), 'chat')
        self.assertEqual(classify('Создай сайт на Python'), 'chat')

    def test_final(self):
        self.assertEqual(final_answer('hidden<|end|>' + FINAL + 'Привет<|end|>'), 'Привет')
        with self.assertRaises(ValueError): final_answer('analysis only')

    def test_context_limit(self):
        class Tok:
            def apply_chat_template(self, messages, **kw):
                return [0] * sum(len(m['content']) for m in messages)
        t, n = make_context(Tok(), [('aaaa','bbbb'),('cc','dd')], 'eee', 8)
        self.assertEqual((len(t), n), (7, 1))
        with self.assertRaises(ValueError): make_context(Tok(), [], 'too long', 2)

    def test_persistence(self):
        self.db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES(?,?,?)', (self.session,'q','a')); self.db.commit()
        with connect(self.path) as db2:
            self.assertEqual(recent(db2, self.session), [('q','a')])
            self.assertEqual(recent(db2, new_session(db2)), [])
        db2.close()

    def test_dispatch_chat(self):
        with patch(__name__ + '.ask', return_value=0) as a, patch.object(v81,'handle') as p:
            self.assertEqual(handle(self.db,self.session,'Как работает Python?'), (self.session,0))
            a.assert_called_once(); p.assert_not_called()

    def test_dispatch_project(self):
        with patch(__name__ + '.ask', return_value=0) as chat, patch.object(v81,'handle') as legacy:
            handle(self.db,self.session,'Создай сайт портфолио')
            chat.assert_called_once();legacy.assert_not_called()

    def test_explicit_chat(self):
        with patch(__name__ + '.ask', return_value=0) as a:
            handle(self.db,self.session,'/chat Создай сайт портфолио')
            a.assert_called_once_with(self.db,self.session,'Создай сайт портфолио')

    def test_resume(self):
        other, _ = handle(self.db,self.session,'/new')
        self.assertNotEqual(other,self.session)
        self.assertEqual(handle(self.db,other,f'/resume {self.session}'),(self.session,0))

    def test_clear_preserves_projects(self):
        self.db.execute('INSERT INTO chat_turns(session_id,question,answer) VALUES(?,?,?)', (self.session,'q','a')); self.db.commit()
        self.db.execute("INSERT INTO jobs(created,task,mode,status,seconds,projects) VALUES('now','site','web',0,1,'[]')")
        self.db.commit()
        with patch('builtins.input',return_value='DELETE'):
            handle(self.db,self.session,'/chat-clear')
        self.assertEqual(recent(self.db,self.session),[])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],1)

    def test_worker_result_saved(self):
        def fake(command, **kwargs):
            Path(command[-1]).write_text(json.dumps({'answer':'Ответ','truncated':False}))
        with patch.object(subprocess,'run',side_effect=fake):
            self.assertEqual(ask(self.db,self.session,'Вопрос'),0)
        self.assertEqual(recent(self.db,self.session),[('Вопрос','Ответ')])

    def test_truncated_result_not_saved(self):
        def fake(command, **kwargs):
            Path(command[-1]).write_text(json.dumps({'answer':'Часть','truncated':True}))
        with patch.object(subprocess,'run',side_effect=fake):
            self.assertEqual(ask(self.db,self.session,'Вопрос'),1)
        self.assertEqual(recent(self.db,self.session),[])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('task', nargs='?')
    parser.add_argument('--self-test', action='store_true')
    parser.add_argument('--worker', nargs=2, metavar=('REQUEST','RESULT'))
    args = parser.parse_args()
    if args.self_test:
        return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    if args.worker:
        try: worker(*map(Path,args.worker)); return 0
        except (ValueError, OSError, RuntimeError) as exc:
            print('[CHAT ERROR]', exc, file=sys.stderr); return 2
    db = connect(DB)
    session = latest_session(db)
    def run(line):
        nonlocal session
        try:
            session, status = handle(db,session,line); return status
        except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
            print('[ERROR]', exc, file=sys.stderr); return 2
    try:
        if args.task is not None: return run(args.task)
        print(f'GPT-OSS Custom V8.2 | Диалог #{session}\n' + HELP)
        while True:
            try:
                line = input('\nGPT> ')
                if line.strip() == '/exit': return 0
                status = run(line)
                if status: print('[EXIT CODE]',status)
            except EOFError: return 0
            except KeyboardInterrupt:
                print('\nПрервано. /exit — выход.')
    finally: db.close()


if __name__ == '__main__':
    sys.exit(main())
