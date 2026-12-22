import json
import os
import plistlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'core')]
import upgrade
import agent
import builder
import chat
import desktop
import recipes

REQUEST='Разработай на Python приложение для управления списком задач. Раздели код на несколько файлов: интерфейс, логика приложения и хранение данных. Создай проект на рабочем столе, размести все файлы по соответствующим папкам и открой готовый проект в VS Code.'
TEMPLATE='Создай приложение «Fomkins Demo» на Python для списка задач по шаблону на рабочем столе и открой его в VS Code'

class DesktopTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name).resolve()
        for name in ['Desktop','Documents','Downloads','Applications']:(self.home/name).mkdir()
        self.db=chat.connect(self.home/'memory'/'history.sqlite3')
        self.addCleanup(self.db.close)
        desktop.setup(self.db)
        self.s=chat.latest_session(self.db)
        self.target=self.home/'Desktop'/'Fomkins Demo'
        self.i=0
        for obj,name,result in [(agent.base,'open_mac',None),(agent.v11,'app_path',Path('/Applications/Visual Studio Code.app')),(agent,'mac_helper',None)]:
            p=patch.object(obj,name,return_value=result)
            setattr(self,name,p.start())
            self.addCleanup(p.stop)

    def send(self,q):
        self.i+=1
        args=dict(request_id=f'request_{self.i}',session=self.s)
        desktop.handle(self.db,dict(action='enqueue',text=q,**args),self.home)
        return desktop.handle(self.db,dict(action='run',**args),self.home)['turns'][-1]

    def test_exact_film_request(self):
        def fake_model(argv,**kw):
            req=json.loads(Path(argv[-2]).read_text())
            self.assertIn('списком задач',req['question'])
            self.assertEqual(req['pairs'],[])
            files={k:v for k,v in recipes.TASKS.items() if k.endswith('.py') and v}
            Path(argv[-1]).write_text(json.dumps({'answer':json.dumps(files)}))
            return Mock(returncode=0)
        with patch.object(builder.subprocess,'run',side_effect=fake_model) as model:
            result=self.send(REQUEST)
            self.assertEqual(model.call_count,1)
        self.assertEqual(result['status'],'complete',result['answer'])
        self.assertIn('Код локальной модели',result['answer'])
        self.assertNotIn('import tkinter',result['answer'])
        project=self.home/'Desktop'/'Task Manager'
        self.assertTrue((project/'app/tasks.py').is_file())
        self.assertEqual(self.open_mac.call_args.args[0][-1],str(project))
        self.assertEqual(agent.current_project(self.db,self.s,self.home),project)
        self.assertEqual(self.send('А теперь покажи его в Finder')['status'],'complete')
        self.assertEqual(self.open_mac.call_args.args[0],['-R',str(project)])

    def test_template_and_no_overwrite(self):
        with patch.object(builder.subprocess,'run') as model:
            first=self.send(TEMPLATE)
            self.assertIn('Готовый шаблон',first['answer'])
            self.assertTrue(self.target.is_dir())
            (self.target/'main.py').write_text('# user edit')
            self.send(TEMPLATE)
            self.assertEqual((self.target/'main.py').read_text(),'# user edit')
            self.assertTrue((self.home/'Desktop/Fomkins Demo 2/main.py').exists())
            model.assert_not_called()

    def test_editor_missing_after_write(self):
        self.app_path.side_effect=ValueError('Нет VS Code')
        result=self.send(TEMPLATE)
        self.assertTrue((self.target/'main.py').exists())
        self.assertIn('Нет VS Code',result['answer'])
        self.assertEqual(result['status'],'error')

    def test_no_interpreting_question_or_no_save(self):
        for text in ['Как создать приложение на Python на рабочем столе?', 'Напиши скрипт Python для сортировки', 'Объясни Python']:
            self.assertIsNone(builder.parse(text))

    def test_no_arbitrary_actions(self):
        for tail in (' и запусти код',' и удали папку',' и отправь его',' и не открывай приложение'):
            with self.assertRaises(ValueError):builder.parse(REQUEST+tail)
        with self.assertRaises(ValueError):agent.validate_steps([builder.parse(REQUEST)],self.home)

    def test_malformed_model_output(self):
        for name in ('../escape.py','app/../../s.py','app/.env','.vscode/tasks.json','app/x.py/evil','App/x.py','app/sub/f.py','/tmp/x.py'):
            with self.assertRaises(ValueError):builder.decode(json.dumps({'main.py':'pass',name:'pass'}))
        for raw in ('{}','{"main.py":"pass","main.py":"pass","app/a.py":"pass"}',
                    '{"main.py":"pass","app/a.py":"break"}','no json'):
            with self.assertRaises(ValueError):builder.decode(raw)
        with self.assertRaises(ValueError):builder.decode('{"main.py":"pass","app/a.py":"pass"}',True)

    def test_generation_failure_no_files(self):
        with patch.object(builder,'generate',side_effect=ValueError('Ошибка схемы')):
            result=self.send(REQUEST)
        self.assertEqual(result['status'],'error')
        self.assertFalse(any((self.home/'Desktop').iterdir()))
        self.open_mac.assert_not_called()

    def test_symlink_collision(self):
        self.target.symlink_to(self.home/'Documents',target_is_directory=True)
        self.send(TEMPLATE)
        self.assertFalse(any((self.home/'Documents').iterdir()))
        self.assertTrue((self.home/'Desktop/Fomkins Demo 2/main.py').exists())

    def test_finder_and_aliases(self):
        self.send('Открои мне загрузки')
        self.open_mac.assert_called_with([str(self.home/'Downloads')])
        self.send('Можешь ли ты открыть визуал студио код')
        self.assertEqual(self.app_path.call_args.args[0],'Visual Studio Code')

    def test_two_folders(self):
        result=self.send('Открой загрузки и покажи документы')
        self.assertEqual(result['status'],'complete',result['answer'])
        self.assertEqual([x.args[0][0] for x in self.open_mac.call_args_list],
                         [str(self.home/'Downloads'),str(self.home/'Documents')])

    def test_recipe_logic_storage(self):
        # Only the bundled, reviewed recipe is exercised. No generated model output is run.
        import importlib.util
        self.send(TEMPLATE)
        def module(name):
            spec=importlib.util.spec_from_file_location(name,self.target/'app'/(name+'.py'))
            obj=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(obj)
            return obj
        tasks=module('tasks')
        store=module('storage')
        items=tasks.add([],'Код')
        store.save(tasks.toggle(items,0))
        self.assertTrue(store.load()[0]['done'])
        self.assertEqual(tasks.remove(store.load(),0),[])
        with self.assertRaises(ValueError):tasks.add([],'')

    def test_english_layout(self):
        self.assertEqual(agent.normalize_command('jnrhjq pfuheprb'), 'открой загрузки')
        self.assertEqual(agent.normalize_command('jnrhjq GitHub'), 'открой GitHub')

    def test_local_help(self):
        with patch.object(agent,'model_steps') as plan:
            self.assertIn('Finder',self.send('Что ты умеешь?')['answer'])
            plan.assert_not_called()

    def test_inferred_action_review(self):
        with patch.object(agent,'model_steps',return_value=[dict(kind='open_app',name='Calculator')]):
            result=self.send('Выведи на экран калькулятор')
        self.assertEqual(result['status'],'confirmation')
        self.open_mac.assert_not_called()

    def test_context_binary_search(self):
        for count in range(9):
            tok=Mock()
            tok.apply_chat_template.side_effect=lambda msgs,**kw:[0]*len(msgs)
            _,kept=chat.make_context(tok,[('q','a')]*8,'hi',2*count+1)
            self.assertEqual(kept,count)
            self.assertLessEqual(tok.apply_chat_template.call_count,5)

    def test_copy_history(self):
        desktop.handle(self.db,dict(action='enqueue',text='проба',request_id='message1',session=self.s),self.home)
        source=upgrade.choose_history([self.home])
        dest=self.home/'new.sqlite3'
        upgrade.copy_history(source,dest)
        with sqlite3.connect(dest) as db:
            self.assertEqual(db.execute('SELECT status FROM desktop_v16_turns').fetchone()[0],'interrupted')
        self.assertEqual(self.db.execute('SELECT status FROM desktop_v16_turns').fetchone()[0],'queued')

    def bundle(self,name,ident):
        p=self.home/name
        (p/'Contents').mkdir(parents=True)
        (p/upgrade.META).write_bytes(plistlib.dumps({'CFBundleIdentifier':ident}))
        return p

    def test_switch_and_keep_old(self):
        self.bundle('Applications/'+upgrade.APP,upgrade.PRIOR)
        bundle=self.bundle('next.app',upgrade.IDENT)
        link=self.home/'Desktop'/upgrade.APP
        link.symlink_to(self.home/'Applications'/upgrade.LEGACY)
        app=upgrade.switch(self.home,bundle,self.home)
        self.assertEqual(link.resolve(),app)
        self.assertTrue((self.home/'previous'/upgrade.APP).exists())

    def test_nonempty_history_preferred(self):
        other=self.home/'new'
        db=chat.connect(other/'memory/history.sqlite3')
        db.close()
        self.send('Что ты умеешь?')
        os.utime(other/'memory/history.sqlite3',None)
        self.assertEqual(upgrade.choose_history([other,self.home]), self.home/'memory/history.sqlite3')

    def test_active_project_selected_for_followup(self):
        self.send(TEMPLATE)
        self.send('А теперь открой эту папку в VS Code')
        self.assertEqual(self.open_mac.call_count,2)
        self.assertEqual(self.open_mac.call_args.args[0][-1],str(self.target))

    def test_link_failure_restore(self):
        prior=self.bundle('Applications/'+upgrade.APP,upgrade.PRIOR)
        bundle=self.bundle('next.app',upgrade.IDENT)
        link=self.home/'Desktop'/upgrade.APP
        link.symlink_to(self.home/'Applications'/upgrade.LEGACY)
        with patch.object(os,'replace',side_effect=PermissionError()):
            with self.assertRaises(PermissionError):upgrade.switch(self.home,bundle,self.home)
        upgrade.check_bundle(prior,{upgrade.PRIOR})
        self.assertTrue(bundle.exists())

    def test_unknown_shortcut_preserved(self):
        shortcut=self.home/'Desktop'/upgrade.APP
        shortcut.write_text('private')
        with self.assertRaises(ValueError):
            upgrade.switch(self.home,self.bundle('next.app',upgrade.IDENT),self.home)
        self.assertEqual(shortcut.read_text(),'private')
