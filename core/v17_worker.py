"""One MLX load per ordinary chat request; same V8.2 sampling and output budgets."""
import json
import math
import sys
import time
from pathlib import Path
import custom_v82 as v82

def select_context(tokenizer,req):
    """If memory overflowed, re-use the already loaded tokenizer/model for the original question."""
    try:
        tokens,used=v82.make_context(tokenizer,req['pairs'],req['question'])
        return tokens,used,False
    except ValueError as exc:
        fallback=req.get('fallback_question')
        if not isinstance(fallback,str) or not fallback or 'длиннее бюджета контекста' not in str(exc):
            raise
        tokens,used=v82.make_context(tokenizer,req['pairs'],fallback)
        return tokens,used,True

def infer(req,load,stream_generate,make_sampler,make_logits_processors,loop_detected):
    start=time.monotonic()
    model,tokenizer=load(str(v82.ROOT/'model'))
    loaded=time.monotonic()
    tokens,used,fallback=select_context(tokenizer,req)
    prepared=time.monotonic()
    stream=stream_generate(
        model,tokenizer,prompt=tokens,max_tokens=v82.OUTPUT_BUDGET,
        prefill_step_size=256,sampler=make_sampler(temp=0.2),
        logits_processors=make_logits_processors(repetition_penalty=1.08,repetition_context_size=128),
    )
    chunks=[];last=None;guarded=False
    try:
        for last in stream:
            chunks.append(last.text)
            if '\n' in last.text and loop_detected(''.join(chunks)):
                guarded=True
                break
    finally:
        stream.close()
    if guarded:raise ValueError('Обнаружено зацикливание; ответ не сохранён. Можно повторить запрос.')
    answer=v82.final_answer(''.join(chunks))
    # Timing is measured in this process, not guessed. Keep metrics separate from answer.
    tps=getattr(last,'generation_tps',None)
    tps=round(tps,1) if type(tps) in (float,int) and math.isfinite(tps) and tps>0 else None
    return dict(answer=answer,truncated=getattr(last,'finish_reason',None)=='length',
                metrics=dict(model_load_ms=round((loaded-start)*1000),context_ms=round((prepared-loaded)*1000),
                             generation_ms=round((time.monotonic()-prepared)*1000),context_tokens=len(tokens),
                             retained_pairs=used,memory_fallback=fallback,generation_tps=tps))

def main():
    try:
        from mlx_lm import load,stream_generate
        from mlx_lm.sample_utils import make_sampler,make_logits_processors
        from quality import loop_detected
        inp,out=map(Path,sys.argv[1:])
        req=json.loads(inp.read_text(encoding='utf-8'))
        result=infer(req,load,stream_generate,make_sampler,make_logits_processors,loop_detected)
        out.write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')
        return 0
    except Exception as exc:
        print('[CHAT ERROR] '+str(exc),file=sys.stderr,flush=True)
        return 2

if __name__=='__main__':sys.exit(main())
