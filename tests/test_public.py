import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT/'scripts'))
sys.path.insert(0,str(ROOT/'core'))
import model_setup
import benchmark
import quality
import custom_v82
import custom_v8
import v16_core as core

class PublicTests(unittest.TestCase):
    def make_model(self,root):
        p=root/'model';p.mkdir()
        (p/'config.json').write_text(json.dumps({'model_type':'gpt_oss','num_hidden_layers':24,'quantization':{'bits':4}}))
        (p/'tokenizer_config.json').write_text('{}')
        (p/'tokenizer.json').write_text('{}')
        (p/'model.safetensors').write_bytes(b'dummy test weight')
        return p

    def test_reuse_non_destructive_and_idempotent(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);m=self.make_model(p);dest=p/'linked'
            self.assertEqual(model_setup.reuse(dest,m),m.resolve())
            self.assertTrue(dest.is_symlink())
            self.assertEqual(model_setup.reuse(dest,m),m.resolve())
            self.assertEqual((m/'model.safetensors').read_bytes(),b'dummy test weight')

    def test_reject_bad_model_type_and_custom_code(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);m=self.make_model(p)
            cfg=m/'config.json'
            cfg.write_text(json.dumps({'model_type':'unknown','num_hidden_layers':24,'quantization':{'bits':4}}))
            with self.assertRaises(ValueError):model_setup.validate_model(m)
            cfg.write_text(json.dumps({'model_type':'gpt_oss','num_hidden_layers':24,'quantization':{'bits':4},'auto_map':{'x':'evil.py'}}))
            with self.assertRaises(ValueError):model_setup.validate_model(m)
            self.assertFalse((p/'linked').exists())

    def test_reject_missing_and_traversal_shards(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);m=self.make_model(p)
            index=m/'model.safetensors.index.json'
            for name in ['../secret.safetensors','model-00001-of-00003.safetensors']:
                index.write_text(json.dumps({'weight_map':{'x':name}}))
                with self.assertRaises(ValueError):model_setup.validate_model(m)

    def test_never_overwrite_existing_model_destination(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);m=self.make_model(p);dest=p/'existing';dest.mkdir()
            (dest/'keep').write_text('keep')
            with self.assertRaises(ValueError):model_setup.reuse(dest,m)
            self.assertEqual((dest/'keep').read_text(),'keep')

    def test_loop_guard_bounded_and_conservative(self):
        line='A long repeated line with more than forty characters in it.'
        self.assertTrue(quality.loop_detected((line+'\n')*4))
        self.assertFalse(quality.loop_detected('hi\n'*100))
        self.assertFalse(quality.loop_detected('\n'.join('Different line '+str(x)*80 for x in range(10))))

    def test_no_legacy_execution(self):
        self.assertEqual(custom_v82.classify('Создай приложение на Python'),'chat')
        with self.assertRaises(ValueError):custom_v8.dispatch('/python program')
        with self.assertRaises(ValueError):custom_v8.dispatch('/repair ../model')

    def test_model_inferred_plan_review(self):
        plan={'kind':'mkdir','area':'desktop','name':'Фото'}
        self.assertFalse(core.may_auto_confirm('Хочу чтобы на макбуке появилась папка для фото',plan))
        self.assertTrue(core.may_auto_confirm('Создай папку Фото на рабочем столе',plan))
        self.assertFalse(core.may_auto_confirm('Создай папку Фото на рабочем столе',{'kind':'mkdir','area':'desktop','name':'Other'}))

    def test_benchmark_uses_fixed_settings_and_no_text(self):
        class Tokenizer:
            def apply_chat_template(self,*a,**kw):return [1,2,3]
        def generate(*args,**kwargs):
            yield SimpleNamespace(text='not for report',generation_tokens=1,generation_tps=12.5,finish_reason='stop')
        gen=Mock(side_effect=generate)
        sampler=Mock(return_value='sampler')
        logits=Mock(return_value='logits')
        seed=Mock()
        r=benchmark.one_run(object(),Tokenizer(),gen,sampler,logits,seed,'test',0)
        self.assertNotIn('text',r)
        self.assertEqual(r['generation_rate'],12.5)
        self.assertEqual(gen.call_args.kwargs['max_tokens'],512)
        sampler.assert_called_once_with(temp=0.2)
        seed.assert_called_once_with(42)

    def test_benchmark_comparison_rejects_mismatched_metadata(self):
        def report(fp,tps):
            return dict(schema=1,workload=benchmark.WORKLOAD,settings=benchmark.SETTINGS,versions={},
                model_metadata_fingerprint=fp,runs=[dict(generation_rate=tps,elapsed_seconds=3,output_tokens=100,rate_basis='mlx-generation-tps')]*3)
        a,b=report('one',20),report('one',10)
        self.assertEqual(benchmark.compare(a,b)['observed_rate_ratio'],2)
        b['model_metadata_fingerprint']='two'
        self.assertIsNone(benchmark.compare(a,b)['observed_rate_ratio'])

if __name__=='__main__':unittest.main()
