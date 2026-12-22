"""Install only the selected, pinned MLX model, or reuse an explicitly chosen local model."""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

MODEL_ID='mlx-community/gpt-oss-20b-MXFP4-Q4'
REVISION='f356f2747216d7e98fee755df25987459fc19089'
GB=10**9
WEIGHT=re.compile(r'model(?:-\d{5}-of-\d{5})?\.safetensors')

def validate_model(path):
    p=Path(path).expanduser().resolve(strict=True)
    if not p.is_dir():raise ValueError('Model path must be a directory.')
    for f in ('config.json','tokenizer_config.json','tokenizer.json'):
        if not (p/f).is_file():raise ValueError('Missing model file: '+f)
    cfg=json.loads((p/'config.json').read_text(encoding='utf-8'))
    if cfg.get('model_type')!='gpt_oss':
        raise ValueError('This preview supports MLX GPT-OSS models only; choose GPT-OSS 20B.')
    if cfg.get('num_hidden_layers')!=24:
        raise ValueError('Expected GPT-OSS 20B (24 layers). Other models are not tested in this preview.')
    if not (cfg.get('quantization') or cfg.get('quantization_config')):
        raise ValueError('Expected an MLX-quantized GPT-OSS model, not the original unconverted checkpoint.')
    if cfg.get('auto_map'):raise ValueError('Custom model code is not supported.')
    index=p/'model.safetensors.index.json'
    if index.is_file():
        weight_map=json.loads(index.read_text(encoding='utf-8')).get('weight_map')
        if not isinstance(weight_map,dict) or not weight_map:raise ValueError('Invalid weights index.')
        names=set(weight_map.values())
    else:names={'model.safetensors'}
    for n in names:
        if not isinstance(n,str) or not WEIGHT.fullmatch(n):raise ValueError('Unexpected weight shard filename.')
        if not (p/n).is_file() or (p/n).stat().st_size==0:raise ValueError('Missing weight shard: '+n)
    return p

def reuse(destination,source):
    src=validate_model(source)
    dest=Path(destination)
    if dest.exists() or dest.is_symlink():
        if dest.is_symlink() and dest.resolve()==src:return src
        raise ValueError('Model destination already exists. Existing files are never replaced.')
    dest.symlink_to(src,target_is_directory=True)
    return src

def download(destination):
    from huggingface_hub import snapshot_download
    dest=Path(destination)
    if dest.is_symlink():raise ValueError('Refusing to download into a symlink.')
    dest.mkdir(exist_ok=True,mode=0o700)
    try:return validate_model(dest)
    except (OSError,ValueError,TypeError):pass
    if shutil.disk_usage(dest).free < 15*GB:raise ValueError('Need at least 15 GB free for the model download; preferably 20+ GB.')
    # Explicit model and immutable revision; no repository Python or pickle assets.
    snapshot_download(repo_id=MODEL_ID,revision=REVISION,local_dir=str(dest),
        token=False,allow_patterns=['*.json','*.safetensors','*.jinja','README.md','LICENSE','NOTICE'])
    return validate_model(dest)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination',type=Path)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--reuse',type=Path)
    group.add_argument('--download',action='store_true')
    args=parser.parse_args()
    try:
        if args.reuse:reuse(args.destination,args.reuse)
        else:download(args.destination)
        print('Model files found; inference has not been tested yet.')
        return 0
    except Exception as exc:
        print('Model setup error: '+str(exc),file=sys.stderr)
        return 1
if __name__=='__main__':sys.exit(main())
