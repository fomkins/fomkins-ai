"""Compatibility shim for the journal. Public preview does not execute generated code."""
from pathlib import Path
import re
ROOT=Path(__file__).resolve().parent.parent
PROJECTS=ROOT/'projects'
HELP=" /projects — список проектов. Создание шаблонов доступно в Fomkins AI, старые Docker-демонстрации не входят в публичную сборку.\n"
def route(task):
    return None

def local_project(name):
    raw=Path(name)
    if raw.is_absolute() or '..' in raw.parts or not raw.parts:
        raise ValueError('Укажи относительное имя папки внутри projects')
    if raw.parts[0]=='projects':
        raw=Path(*raw.parts[1:])
    if raw==Path('.'):
        raise ValueError('Укажи имя проекта')
    base=PROJECTS.resolve()
    p=PROJECTS/raw
    if PROJECTS.is_symlink() or not p.is_dir() or not p.resolve().is_relative_to(base):
        raise ValueError('Папка не найдена внутри projects')
    for part in (p,*p.parents):
        if part==PROJECTS.parent:break
        if part.is_symlink():raise ValueError('Символические ссылки не поддерживаются')
    return p.resolve()

def dispatch(line,mode=None,repair=True):
    if line.strip()=='/projects':
        for p in sorted(PROJECTS.glob('*')):
            if p.is_dir() and not p.is_symlink():print(p.name)
        return 0
    if line.strip()=='/help':
        print(HELP);return 0
    raise ValueError('Старое автоматическое создание/выполнение проектного кода не включено в Public Preview. Используй шаблон Python или веб-проекта в приложении.')
