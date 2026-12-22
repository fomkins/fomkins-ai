"""Transactional desktop switch for an existing Fomkins installation (standard library)."""
import argparse
import os
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

HERE=Path(__file__).resolve().parents[1]
APP='Fomkins AI.app'
LEGACY='GPT-OSS Desktop V16.app'
IDENT='dev.fomkins.ai.desktop'
PRIOR='dev.fomkins.ai.preview'
META='Contents/Info.plist'

def runtime(home):
    return home/'Library'/'Application Support'/'FomkinsAI'

def check_parent(folder):
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise ValueError(f'Некорректная папка: {folder}')

def check_bundle(app, identifiers):
    if app.is_symlink() or not app.is_dir():
        raise ValueError('Остановлено: неизвестное приложение или ссылка.')
    with (app/META).open('rb') as f:
        info=plistlib.load(f)
    if info.get('CFBundleIdentifier') not in identifiers:
        raise ValueError('Имя приложения занято другой программой.')
    return info

def read_db(source):
    return sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True,timeout=5)

def choose_history(candidates):
    sizes=[]
    for base in candidates:
        source=base/'memory'/'history.sqlite3'
        if not source.exists():continue
        if source.is_symlink() or source.parent.is_symlink():
            raise ValueError('История должна быть обычным файлом.')
        with closing(read_db(source)) as db:
            tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            count=sum(db.execute('SELECT count(*) FROM '+t).fetchone()[0]
                      for t in ('chat_turns','desktop_v16_turns','desktop_v16_memory') if t in tables)
        wal=source.with_name(source.name+'-wal')
        stamp=max(source.stat().st_mtime_ns,wal.stat().st_mtime_ns if wal.exists() else 0)
        sizes.append((bool(count),stamp,str(source)))
    return Path(max(sizes)[2]) if sizes else None

def copy_history(source,dest):
    if source is None:return
    if dest.exists() or dest.is_symlink():raise ValueError('База уже существует.')
    with closing(read_db(source)) as src, closing(sqlite3.connect(dest)) as db:
        src.backup(db)
        if db.execute('PRAGMA quick_check').fetchone()!=('ok',):
            raise ValueError('Не прошла проверка копии истории.')
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='desktop_v16_turns'").fetchone():
            db.execute("""UPDATE desktop_v16_turns SET status='interrupted',pending_plan=NULL,
                       answer='Прервано при переносе. Действие не повторялось.'
                       WHERE status IN ('queued','running','confirmation')""")
            db.commit()
    dest.chmod(0o600)

def choose_runtime(home):
    candidates=[home/'FomkinsAI',home/'GPT-OSS']
    for base in candidates:check_parent(base)
    for base in candidates:
        py=base/'.venv/bin/python'
        model=base/'model'
        if not py.is_file() or not (model/'config.json').is_file() or not any(model.glob('*.safetensors')):
            continue
        test=subprocess.run([str(py),'-I','-c',
            'import mlx.core,mlx_lm; from mlx_lm.sample_utils import make_sampler, make_logits_processors'],
            capture_output=True,timeout=60)
        if not test.returncode:
            return base,choose_history(candidates)
    raise ValueError('Не найдено рабочее окружение GPT-OSS или FomkinsAI с MLX и моделью. Предыдущие данные сохранены.')

def switch(home,bundle,root):
    app=home/'Applications'/APP
    link=home/'Desktop'/APP
    old_link=home/'Applications'/LEGACY
    check_bundle(bundle,{IDENT})
    if app.exists() or app.is_symlink():check_bundle(app,{PRIOR})
    if link.is_symlink():
        if os.readlink(link) not in {str(old_link),str(app)}:
            raise ValueError('Ярлык ведёт к другому приложению. Перемести его вручную.')
    elif link.exists():
        raise ValueError('На рабочем столе уже есть объект Fomkins AI.app. Перемести его вручную.')
    backup=root/'previous'
    backup.mkdir(mode=0o700)
    original=os.readlink(link) if link.is_symlink() else None
    moved=installed=False
    try:
        if app.exists():
            app.rename(backup/APP)
            moved=True
        bundle.rename(app)
        installed=True
        # The temporary link and the final link are on the same filesystem.
        with tempfile.TemporaryDirectory(dir=link.parent,prefix='.fomkins-') as name:
            temp=Path(name)/'new'
            temp.symlink_to(app,target_is_directory=True)
            if original is not None:
                if not link.is_symlink() or os.readlink(link)!=original:raise ValueError('Ярлык изменился.')
                os.replace(temp,link)
            else:link.symlink_to(app,target_is_directory=True)
    except BaseException:
        if installed:app.rename(bundle)
        if moved:(backup/APP).rename(app)
        raise
    return app

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('bundle',type=Path)
    parser.add_argument('--fresh',action='store_true')
    args=parser.parse_args()
    home=Path.home()
    root=runtime(home)
    if sys.platform!='darwin':raise ValueError('Нужен Mac.')
    for d in (home/'Applications',home/'Desktop',home/'Library',root.parent,root):check_parent(d)
    if not (home/'Desktop').is_dir():raise ValueError('Не найден рабочий стол.')
    if root.exists():
        raise ValueError('Папка Fomkins AI 18 уже существует. Повторная установка поверх данных отключена.')
    if args.fresh:
        source=None
    else:
        base,source=choose_runtime(home)
        print('Модель и Python из',base)
        print('Источник копии истории:',source or 'нет истории')
    root.mkdir(mode=0o700,parents=True)
    try:
        for folder in ('memory','projects'):(root/folder).mkdir(mode=0o700)
        shutil.copytree(HERE/'core',root/'core',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        py=root/'.venv/bin/python'
        if args.fresh:
            import venv
            venv.create(str(root/'.venv'),with_pip=True)
            subprocess.run([str(py),'-m','pip','install','--only-binary=:all:','-r',str(HERE/'requirements-macos.txt')],check=True)
            subprocess.run([str(py),'-m','pip','check'],check=True)
            subprocess.run([str(py),str(HERE/'scripts/model_setup.py'),str(root/'model'),'--download'],check=True)
        else:
            for name in ('model','.venv'):
                (root/name).symlink_to((base/name).resolve(strict=True),target_is_directory=True)
        subprocess.run([str(py),'-I','-c','from mlx_lm import load,stream_generate; from mlx_lm.sample_utils import make_sampler, make_logits_processors'],check=True)
        copy_history(source,root/'memory/history.sqlite3')
        print('Запускаю автономные тесты и проверяю чтение истории…',flush=True)
        checks=subprocess.run([str(py),'-B',str(HERE/'scripts/test.py')],capture_output=True,text=True)
        if checks.returncode:
            print(checks.stderr[-2200:],file=sys.stderr)
            raise ValueError('Тесты не прошли. Приложение не заменено.')
        print('Автономные тесты пройдены.')
        import json
        output=subprocess.run([str(py),'-B',str(root/'core/desktop.py')],input='{"action":"load","recover":true}',
                              capture_output=True,text=True,timeout=40,check=True)
        data=json.loads(output.stdout)
        if 'error' in data or 'session' not in data:
            raise ValueError('Проверка загрузки чатов не пройдена: '+str(data.get('error','нет сессии'))[:200])
        app=switch(home,args.bundle,root)
    except BaseException:
        if not (root/'previous'/APP).exists():
            # Only the new runtime created above. Keep failed fresh downloads for recovery.
            if args.fresh:
                print('Незавершённая установка оставлена в',root,file=sys.stderr)
            else:shutil.rmtree(root)
        raise
    print('Готово. Новый ярлык:',home/'Desktop'/APP)
    print('Данные прежней версии сохранены. Не удаляй базовую установку с моделью.')
    subprocess.run(['/usr/bin/open',str(app)],check=True)

if __name__=='__main__':
    os.umask(0o077)
    try:main()
    except Exception as exc:sys.exit('Установка остановлена: '+str(exc))
