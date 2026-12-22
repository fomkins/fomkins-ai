"""Only explicit requests for a new on-disk project enter this module."""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import chat
import filesystem
import recipes

AREA = {'на рабочем столе':'desktop', 'на десктопе':'desktop',
        'в документах':'documents', 'в загрузках':'downloads'}
OPEN = r'(?:открой|открыть|откроешь|покажи|откройте|открои|откроий)'
EDITOR = r'(?:vs\s*code|visual studio code|вс\s*код(?:е)?|визуал студи[оа]? код(?:е)?|вс код)'
FORBIDDEN = re.compile(r'\b(?:удали|запусти|отправь|установи|скачай|опубликуй|выполни|перезапиши|замени|перенеси|перемести|измени|сотри|выложи|загрузи|скопируй|обнови)\b')
FILE = re.compile(r'(?:main|app/[a-z][a-z0-9_]{0,40})\.py')

def parse(text):
    lower = text.casefold().replace('ё','е')
    if not re.match(r'^(?:создай|разработай|сделай|напиши|сгенерируй|собери|подготовь)\b', lower):
        return None
    if not re.search(r'\b(?:python|питон[ае]?|пайтон[ае]?)\b', lower):
        return None
    if not re.search(r'\b(?:скрипт|приложение|утилиту|программу|менеджер|список задач|калькулятор|игру|приложуху)\b',lower):
        return None
    areas = [k for k in AREA if k in lower]
    if not areas:
        return None  # ordinary chat about code stays in chat
    if re.search(r'\b(?:не|только)\s+(?:код|пример|текст|сохраняй|создавай|пиши|записывай|в чате)|без (?:записи|сохранения)',lower):
        return None
    if len(areas)!=1 or len(text)>1600 or '<|' in text or FORBIDDEN.search(lower) or re.search(
            r'\b(?:не|без)\s+(?:созда|сохран|запис|откр|размещ|папк|файл)|[/\\]|\b(?:sudo|bash|shell|терминал)\b',lower):
        raise ValueError('Укажи одну папку и только действия создания и открытия нового проекта. Ничего не записано.')
    open_editor = bool(re.search(r'\b'+OPEN+r'\b[^.!?]{0,55}\b'+EDITOR+r'\b',lower))
    if re.search(r'\b'+OPEN+r'\b',lower) and not open_editor:
        raise ValueError('В этой команде могу открыть готовую папку в VS Code. Уточни редактор.')
    task = bool(re.search(r'списк(?:ом|а|у|е)? задач|список задач|менеджер задач|todo[- ]?лист|трекер задач',lower))
    quoted = re.search(r'(?:проект(?:а)?|названием|назови|приложение)\s+[«"]([^»"]+)[»"]',text,re.I)
    name = filesystem.safe_name(quoted[1] if quoted else ('Task Manager' if task else 'Python App'))
    if Path(name).suffix or name.endswith('.'):
        raise ValueError('Укажи название новой папки без расширения.')
    explicit_template = 'по шаблону' in lower or 'из шаблона' in lower
    return dict(kind='build', name=name, area=AREA[areas[0]], request=text,
                mode='tasks' if task and explicit_template else 'model', tasks=task,
                editor=open_editor)

def unique_object(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise ValueError('Модель вернула повторяющиеся имена файлов.')
        result[k]=v
    return result

def decode(answer, tasks=False):
    if not isinstance(answer,str) or len(answer)>65000:
        raise ValueError('Неверный размер ответа генератора.')
    text=answer.strip()
    if text.startswith('```') and text.endswith('```'):
        text=text.partition('\n')[2][:-3].strip()
    try:
        files=json.loads(text,object_pairs_hook=unique_object)
    except (json.JSONDecodeError,RecursionError) as exc:
        raise ValueError('Не удалось разобрать файлы модели. Попроси более компактный проект.') from exc
    if isinstance(files,dict) and set(files)=={'files'}:
        files=files['files']
    if isinstance(files,dict):
        if files.get('app/__init__.py') in ('','\n'):
            files.pop('app/__init__.py')
        if isinstance(files.get('README.md'),str):
            files.pop('README.md')
    if not isinstance(files,dict) or not 2<=len(files)<=9 or 'main.py' not in files:
        raise ValueError('Нужны main.py и хотя бы один модуль в app/.')
    if tasks and not {'app/interface.py','app/storage.py','app/tasks.py'}<=set(files):
        raise ValueError('Модель пропустила интерфейс, логику или хранилище.')
    for path,source in files.items():
        if not FILE.fullmatch(path) or not isinstance(source,str) or not source.strip() or len(source)>24000:
            raise ValueError('Недопустимый путь или пустой файл в ответе модели.')
        try:
            compile(source.encode('utf-8'),path,'exec',dont_inherit=True)
        except (SyntaxError,ValueError,RecursionError,LookupError) as exc:
            raise ValueError('Ошибка синтаксиса в '+path+'. Ничего не записано.') from exc
    files['app/__init__.py']=''
    files['README.md']='# Python App\n\nСоздано локальной моделью Fomkins AI. Проверьте код перед запуском. Синтаксис проверен, поведение не тестировалось.\n'
    return files

def generate(step):
    if step['mode']=='tasks':
        return dict(recipes.TASKS)
    spec=('Include app/interface.py, app/tasks.py, app/storage.py. Use a simple text UI unless the user explicitly requests a GUI. Implement add, complete, list, remove, and JSON persistence. '
          if step['tasks'] else 'Choose one to five modules in app/. ')
    prompt=('Return ONLY a JSON object mapping paths to complete Python 3 source strings. '
            'Use main.py and app/<lowercase_name>.py. '+spec+
            'Use from app... imports. __init__.py and README are supplied automatically, omit them. '
            'Standard library only. Keep under 100 lines. No setup, commands or markdown. '
            'The host handles writing and opening files. Implement the app requested here: '+step['request'])
    with tempfile.TemporaryDirectory(prefix='fomkins-build-') as tmp:
        req,out=Path(tmp)/'request.json',Path(tmp)/'result.json'
        req.write_text(json.dumps({'question':prompt,'pairs':[]},ensure_ascii=False),encoding='utf-8')
        proc=subprocess.run([sys.executable,str(Path(__file__).with_name('inference.py')),str(req),str(out)],
                            cwd=chat.ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=600)
        if proc.returncode or not out.is_file() or out.stat().st_size>180000:
            raise ValueError('Модель не завершила генерацию. Проверь обычный чат или используй готовый шаблон.')
        data=json.loads(out.read_text(encoding='utf-8'))
    if data.get('truncated'):
        raise ValueError('Генерация прервана лимитом токенов. Уменьши задачу или выбери шаблон.')
    return decode(data.get('answer'),step['tasks'])

def save(step,files,home):
    root=filesystem.root_for(step['area'],home)
    name=filesystem.safe_name(step['name'])
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    # Exclusive directory allocation keeps both existing projects and concurrent builds intact.
    parent=os.open(root,flags)
    try:
        for i in range(1,101):
            folder=name if i==1 else f'{name} {i}'
            try:
                os.mkdir(folder,0o700,dir_fd=parent)
                break
            except FileExistsError:
                continue
        else:
            raise ValueError('Выбери другое название проекта.')
        directory=os.open(folder,flags,dir_fd=parent)
        try:
            os.mkdir('app',0o700,dir_fd=directory)
            sub=os.open('app',flags,dir_fd=directory)
            try:
                for path,content in files.items():
                    if path not in ('README.md','app/__init__.py') and not FILE.fullmatch(path):
                        raise ValueError('Недопустимый путь в проекте.')
                    fd=os.open(path.split('/')[-1],os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,
                               0o600,dir_fd=sub if path.startswith('app/') else directory)
                    with os.fdopen(fd,'w',encoding='utf-8') as f:
                        f.write(content)
            finally:os.close(sub)
        finally:os.close(directory)
    except OSError as exc:
        raise ValueError('Ошибка записи. Проверь права и свободное место. Возможна неполная папка '+folder) from exc
    finally:
        os.close(parent)
    return root/folder
