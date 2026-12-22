"""Conservative loop detector for local streaming. Does not execute generated text."""
import re

def loop_detected(text):
    # Examine only a bounded suffix. Require four repeated substantial lines,
    # or four repeated multi-line blocks, so a short repeated word isn't enough.
    if not isinstance(text,str) or len(text)<160:return False
    lines=[re.sub(r'\s+',' ',x.strip()) for x in text[-12000:].splitlines() if x.strip()]
    if len(lines)<4:return False
    for width in range(1,min(8,len(lines)//4)+1):
        block=lines[-width:]
        if sum(map(len,block))>=40 and lines[-width*4:]==block*4:return True
    return False
