"""Offline regression suite for the public repository."""
import os
import subprocess
import sys
from pathlib import Path

root=Path(__file__).resolve().parent.parent
env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1')
for f in ('core/router.py','core/desktop.py','core/chat.py'):
    subprocess.run([sys.executable,str(root/f),'--self-test'],cwd=root,env=env,check=True)
subprocess.run([sys.executable,'-m','unittest','discover','-s',str(root/'tests'),'-v'],cwd=root,env=env,check=True)
print('Offline tests passed. No MLX model, Metal, Safari, or native app was launched.')
