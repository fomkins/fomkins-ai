"""Measure the same local GPT-OSS workload on two Macs. No chat history, network or tool access."""
import argparse
import hashlib
import importlib.metadata
import json
import math
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path
from model_setup import validate_model

SCHEMA=1
WORKLOAD='fomkins-mac-v1'
PROMPTS=(
    'Explain Python lists, tuples and dictionaries for a beginner. Include three short code examples, and explain how data is stored. Give a clear detailed answer.',
    'Design a small offline notes application. Explain the architecture, data format, search strategy, error handling and five test cases. Do not execute anything.',
    'Explain why binary search works. Provide pseudocode, an example, a correctness explanation, time complexity, and three edge cases.',
)
SETTINGS=dict(max_tokens=512,prefill_step_size=256,temperature=0.2,repetition_penalty=1.08,repetition_context_size=128,seed=42)

def finite_positive(v):
    return type(v) in (float,int) and math.isfinite(v) and v>0

def safe_sysctl(key):
    try:return subprocess.check_output(['/usr/sbin/sysctl','-n',key],text=True,timeout=3).strip()
    except (OSError,subprocess.SubprocessError):return ''

def version(name):
    try:return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:return 'unknown'

def model_fingerprint(path):
    # Compute after inference so reading model files does not warm disk cache before timing.
    # This is metadata+file sizes, not a byte-for-byte proof of weights.
    sha=hashlib.sha256()
    for name in ('config.json','tokenizer_config.json','tokenizer.json','model.safetensors.index.json'):
        f=path/name
        if not f.is_file():continue
        sha.update(name.encode())
        with f.open('rb') as fd:
            while block:=fd.read(1024*1024):sha.update(block)
    for f in sorted(path.glob('*.safetensors')):
        sha.update(f.name.encode());sha.update(str(f.stat().st_size).encode())
    return sha.hexdigest()

def one_run(model,tokenizer,stream_generate,make_sampler,make_logits_processors,reset_seed,prompt,index):
    # Use tokenized chat template and sampling parameters matching the desktop; budget is
    # reduced ONLY for the benchmark so repeated measurements are bounded.
    tokens=tokenizer.apply_chat_template([{'role':'user','content':prompt}],tokenize=True,add_generation_prompt=True)
    if len(tokens)>3072:raise ValueError('Benchmark prompt exceeds the desktop context budget.')
    reset_seed(SETTINGS['seed']+index)
    start=time.perf_counter();first=None;last=None;count=0
    stream=stream_generate(model,tokenizer,prompt=tokens,max_tokens=SETTINGS['max_tokens'],
        prefill_step_size=SETTINGS['prefill_step_size'],
        sampler=make_sampler(temp=SETTINGS['temperature']),
        logits_processors=make_logits_processors(repetition_penalty=SETTINGS['repetition_penalty'],
                                                 repetition_context_size=SETTINGS['repetition_context_size']))
    try:
        # Never store or print generated text (including reasoning).
        for last in stream:
            count+=1
            if first is None:first=time.perf_counter()
    finally:stream.close()
    end=time.perf_counter()
    if first is None or last is None:raise ValueError('MLX returned no generation steps.')
    reported_tokens=getattr(last,'generation_tokens',None)
    reported_tps=getattr(last,'generation_tps',None)
    output=reported_tokens if type(reported_tokens) is int and reported_tokens>0 else count
    basis='mlx-generation-tps' if finite_positive(reported_tps) else 'stream-steps-per-second'
    tps=float(reported_tps) if finite_positive(reported_tps) else max(0,count-1)/max(1e-6,end-first)
    return dict(case=index+1,input_tokens=len(tokens),output_tokens=output,
        elapsed_seconds=round(end-start,4),first_stream_step_seconds=round(first-start,4),
        generation_rate=round(tps,3),rate_basis=basis,finish_reason=str(getattr(last,'finish_reason','unknown')))

def benchmark(path):
    from mlx_lm import load,stream_generate
    from mlx_lm.sample_utils import make_sampler,make_logits_processors
    import mlx.core as mx
    start=time.perf_counter()
    model,tokenizer=load(str(path))
    # Materialize parameters rather than counting a lazy load as fully initialized.
    mx.eval(model.parameters())
    cold=time.perf_counter()-start
    runs=[]
    for i,prompt in enumerate(PROMPTS):
        print(f'Running workload {i+1}/{len(PROMPTS)} ...',file=sys.stderr,flush=True)
        runs.append(one_run(model,tokenizer,stream_generate,make_sampler,make_logits_processors,mx.random.seed,prompt,i))
    peak=None
    getter=getattr(mx,'get_peak_memory',None)
    if getter is None:getter=getattr(getattr(mx,'metal',None),'get_peak_memory',None)
    if callable(getter):
        try:peak=round(getter()/1024**3,3)
        except Exception:pass
    ram=safe_sysctl('hw.memsize')
    return dict(schema=SCHEMA,workload=WORKLOAD,settings=SETTINGS,chip=safe_sysctl('machdep.cpu.brand_string') or 'Apple silicon',
        ram_gib=round(int(ram)/1024**3,2) if ram.isdecimal() else None,macos=platform.mac_ver()[0],
        versions={'python':platform.python_version(),'mlx':version('mlx'),'mlx-lm':version('mlx-lm'),'transformers':version('transformers')},
        model_metadata_fingerprint=model_fingerprint(path),load_seconds=round(cold,4),peak_mlx_memory_gib=peak,runs=runs)

def summarize(report):
    runs=report['runs']
    if not isinstance(runs,list) or len(runs)!=len(PROMPTS):raise ValueError('Incomplete workload.')
    for r in runs:
        if not finite_positive(r.get('generation_rate')) or not finite_positive(r.get('elapsed_seconds')):raise ValueError('Invalid rate or time.')
        if type(r.get('output_tokens')) is not int or r['output_tokens']<1:raise ValueError('Invalid output count.')
    return {'rate':round(statistics.median(r['generation_rate'] for r in runs),2),
            'elapsed':round(statistics.median(r['elapsed_seconds'] for r in runs),2),
            'basis':sorted({r['rate_basis'] for r in runs})}

def compare(a,b):
    for r in (a,b):
        if r.get('schema')!=SCHEMA or r.get('workload')!=WORKLOAD:raise ValueError('Different benchmark schema or workload.')
    sa,sb=summarize(a),summarize(b)
    same_model=a.get('model_metadata_fingerprint')==b.get('model_metadata_fingerprint')
    same_settings=a.get('settings')==b.get('settings')
    same_versions=a.get('versions')==b.get('versions')
    same_basis=sa['basis']==sb['basis']==['mlx-generation-tps']
    # Compare as observed, not a claimed combined model or a benchmark of actual parallel execution.
    valid=same_model and same_settings and same_basis
    ratio=round(max(sa['rate'],sb['rate'])/min(sa['rate'],sb['rate']),2) if valid else None
    return dict(first=sa,second=sb,model_metadata_match=same_model,settings_match=same_settings,versions_match=same_versions,
                comparable_rates=valid,observed_rate_ratio=ratio)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    run=sub.add_parser('run',help='Run the local fixed workload')
    run.add_argument('--model',type=Path,required=True)
    run.add_argument('--out',type=Path,required=True)
    c=sub.add_parser('compare',help='Compare two JSON reports locally')
    c.add_argument('first',type=Path);c.add_argument('second',type=Path)
    args=parser.parse_args()
    try:
        if args.command=='run':
            if platform.system()!='Darwin' or platform.machine()!='arm64':raise ValueError('Run MLX benchmark on native Apple silicon macOS.')
            if args.out.exists() or args.out.is_symlink():raise ValueError('Output exists; choose a fresh report filename.')
            path=validate_model(args.model)
            data=benchmark(path)
            with args.out.open('x',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2)
            print(json.dumps(summarize(data),indent=2))
            print('Report saved. Generated text, paths, usernames, and hostnames are not included.')
        else:
            a=json.loads(args.first.read_text(encoding='utf-8'));b=json.loads(args.second.read_text(encoding='utf-8'))
            r=compare(a,b)
            print('First:',a.get('chip'),r['first'],'load',a.get('load_seconds'),'s')
            print('Second:',b.get('chip'),r['second'],'load',b.get('load_seconds'),'s')
            print(json.dumps({k:v for k,v in r.items() if k not in ('first','second')},indent=2))
            print('Metadata match is not a full weight hash. Different software versions may affect results.')
            print('These are separate local runs, not measured distributed speed or pooled memory.')
        return 0
    except Exception as exc:
        print('Benchmark error: '+str(exc),file=sys.stderr)
        return 1
if __name__=='__main__':sys.exit(main())
