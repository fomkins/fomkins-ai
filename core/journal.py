"""GPT-OSS Custom V8.1: local project history for the existing V8 dispatcher."""
from pathlib import Path
import argparse
import datetime as dt
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import compatibility as v8

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / 'memory' / 'history.sqlite3'
EXTRA_HELP = '''
/history [число] — последние задания (по умолчанию 10)
/show ID — полная запись из истории
/last — последняя запись
/history-clear — удалить историю после подтверждения
История хранится локально; не вводи пароли и секретные ключи.
'''


def connect(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('Символические ссылки для базы не поддерживаются')
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(fd)
    db = sqlite3.connect(path, timeout=10)
    db.execute('''CREATE TABLE IF NOT EXISTS jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created TEXT NOT NULL, task TEXT NOT NULL,
        mode TEXT, status INTEGER NOT NULL,
        seconds REAL NOT NULL, projects TEXT NOT NULL
    )''')
    db.commit()
    return db


def snapshot():
    result = set()
    root = v8.PROJECTS
    for p in root.glob('*'):
        if p.is_dir() and not p.is_symlink():
            result.add(p.relative_to(root).as_posix())
            best = p / 'best'
            if best.is_dir() and not best.is_symlink():
                result.add(best.relative_to(root).as_posix())
    return result


def existing_project(line):
    try:
        cmd, *args = shlex.split(line)
        if cmd in ('/check', '/repair', '/shop-repair') and args:
            return v8.local_project(args[0]).relative_to(v8.PROJECTS.resolve()).as_posix()
    except (ValueError, OSError):
        pass
    return None


def mode_for(line, mode):
    cmd = line.partition(' ')[0]
    if cmd in ('/web', '/python'):
        return cmd[1:]
    if cmd in ('/check', '/shop-repair'):
        return 'web'
    if cmd == '/repair':
        return 'python'
    return mode or v8.route(line)


def record(db, line, mode, repair=True):
    before = snapshot()
    target = existing_project(line)
    started = time.monotonic()
    created = dt.datetime.now().astimezone().isoformat(timespec='seconds')
    status = 2
    try:
        status = v8.dispatch(line, mode, repair)
    except KeyboardInterrupt:
        status = 130
        print('\n[INTERRUPTED]')
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print('[ERROR]', exc, file=sys.stderr)
    finally:
        projects = snapshot() - before
        if target:
            projects.add(target)
        db.execute('INSERT INTO jobs(created,task,mode,status,seconds,projects) VALUES(?,?,?,?,?,?)',
                   (created, line, mode_for(line, mode), status,
                    time.monotonic() - started, json.dumps(sorted(projects), ensure_ascii=False)))
        db.commit()
    return status


def show(row):
    if not row:
        print('История пока пуста или запись не найдена.'); return
    ident, created, task, mode, status, seconds, projects = row
    print(f'#{ident} | {created} | {mode or "не определён"} | exit={status} | {seconds:.1f} с')
    print(task)
    for p in json.loads(projects):
        print('  projects/' + p)


def handle(db, line, mode=None, repair=True):
    line = line.strip()
    if not line:
        return 0
    cmd, _, rest = line.partition(' ')
    if cmd == '/help':
        print(v8.HELP + EXTRA_HELP); return 0
    if cmd == '/history':
        n = int(rest or 10)
        if not 1 <= n <= 100:
            raise ValueError('Количество записей: от 1 до 100')
        rows = db.execute('SELECT * FROM jobs ORDER BY id DESC LIMIT ?', (n,)).fetchall()
        if not rows: print('История пока пуста.')
        for row in rows:
            show(row)
        return 0
    if cmd in ('/show', '/last'):
        if cmd == '/show':
            row = db.execute('SELECT * FROM jobs WHERE id=?', (int(rest),)).fetchone()
        else:
            row = db.execute('SELECT * FROM jobs ORDER BY id DESC LIMIT 1').fetchone()
        show(row); return 0
    if cmd == '/history-clear':
        if input('Удалить все записи истории? Введи DELETE: ') == 'DELETE':
            db.execute('DELETE FROM jobs'); db.commit()
            db.execute('VACUUM')
            print('История очищена. Файлы проектов не изменены.')
        else: print('Отменено.')
        return 0
    if cmd == '/projects':
        return v8.dispatch(line, mode, repair)
    return record(db, line, mode, repair)


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'memory' / 'history.sqlite3'
        self.db = connect(self.path)
        self.addCleanup(self.db.close)
        self.p = self.root / 'projects'; self.p.mkdir()
        self.mock = patch.object(v8, 'PROJECTS', self.p)
        self.mock.start(); self.addCleanup(self.mock.stop)

    def test_persistent(self):
        with patch.object(v8, 'dispatch', return_value=0):
            record(self.db, 'Создай сайт', None)
        db2 = connect(self.path)
        try: self.assertEqual(db2.execute('SELECT task FROM jobs').fetchone()[0], 'Создай сайт')
        finally: db2.close()

    def test_project_capture(self):
        def fake(*args):
            (self.p / 'web71-new').mkdir(); return 0
        with patch.object(v8, 'dispatch', side_effect=fake):
            record(self.db, '/web demo', None)
        self.assertEqual(json.loads(self.db.execute('SELECT projects FROM jobs').fetchone()[0]), ['web71-new'])

    def test_failure(self):
        with patch.object(v8, 'dispatch', side_effect=ValueError('demo')):
            self.assertEqual(record(self.db, '/python demo', None), 2)
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0], 2)

    def test_existing(self):
        (self.p / 'web71-old').mkdir()
        self.assertEqual(existing_project('/check web71-old'), 'web71-old')
        self.assertIsNone(existing_project('/check ../model'))

    def test_symlink(self):
        (self.p / 'linked').symlink_to(self.root, target_is_directory=True)
        self.assertNotIn('linked', snapshot())

    def test_history_does_not_create_job(self):
        self.assertEqual(handle(self.db, '/history'), 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM jobs').fetchone()[0], 0)

    def test_clear_cancel(self):
        with patch.object(v8, 'dispatch', return_value=0): record(self.db, 'test', None)
        with patch('builtins.input', return_value='no'): handle(self.db, '/history-clear')
        self.assertEqual(self.db.execute('SELECT count(*) FROM jobs').fetchone()[0], 1)

    def test_clear_confirm(self):
        with patch.object(v8, 'dispatch', return_value=0): record(self.db, 'test', None)
        with patch('builtins.input', return_value='DELETE'): handle(self.db, '/history-clear')
        self.assertEqual(self.db.execute('SELECT count(*) FROM jobs').fetchone()[0], 0)
        self.assertTrue(self.p.is_dir())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('task', nargs='?')
    parser.add_argument('--mode', choices=['python', 'web'])
    parser.add_argument('--no-repair', action='store_true')
    parser.add_argument('--self-test', action='store_true')
    a = parser.parse_args()
    if a.self_test:
        return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    db = connect(DB)
    def safe(line):
        try: return handle(db, line, a.mode, not a.no_repair)
        except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
            print('[ERROR]', exc, file=sys.stderr); return 2
    try:
        if a.task is not None: return safe(a.task)
        print('GPT-OSS Custom V8.1 | Локальные проекты и история\n' + v8.HELP + EXTRA_HELP)
        while True:
            try:
                line = input('\nGPT> ')
                if line.strip() == '/exit': return 0
                print('[EXIT CODE]', safe(line))
            except (EOFError, KeyboardInterrupt):
                print('\nВыход'); return 0
    finally:
        db.close()


if __name__ == '__main__':
    sys.exit(main())
