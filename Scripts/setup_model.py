"""Build the verified pack in a project-local environment."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from ple8_profile import validate_profile
from range_fetch import download

def check(path, expected):
    print('Checking', path, flush=True)
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise ValueError(f'Wrong SHA256: {path}')

def run(*args):
    subprocess.run([sys.executable, '-u', *args], check=True)

validate_profile(Path('Data/expert_profiles/NVX_Window.prof'))
subprocess.run(
    [sys.executable, 'engine/serve/server.py', '--help'], stdout=subprocess.DEVNULL, check=True)
subprocess.run(['engine/bin/basalt.exe', '--help'], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True)
print('Runtime OK')
if '--runtime-only=True' in sys.argv:
    sys.exit(0)
out = Path('Models/Basalt/ple8/Qwen4-35B-A3B-NVFP4-PLE-Q8_0.basalt')
if not out.exists():
    m = json.loads(Path('Configs/basalt_manifest.json').read_text())['packs']['nvfp4']
    base = Path('Models/Basalt/fde27ca9') / m['filename']
    base.parent.mkdir(parents=True, exist_ok=True)
    part = base.with_suffix('.basalt.part')
    table = out.parent/'Qwen4-35B-A3B-engram-Q8_0.gguf_file'
    need = 44624659726 + (0 if base.exists() else m['bytes']) + (0 if table.exists() else 21760487616)
    for f in (part, table.with_suffix('.part')):
        if f.exists():
            need -= f.stat().st_size
    if shutil.disk_usage('.').free < need + 2**31:
        raise OSError('Not enough space for model files and merge')
    if out.with_suffix('.partial').exists():
        raise FileExistsError('Previous build interrupted. Move the .partial file aside before retrying.')
    if not base.exists():
        url = 'https://huggingface.co/{repo}/resolve/{revision}/{filename}'.format(**m)
        download(url, part, m['bytes'])
        check(part, m['sha256'])
        part.rename(base)
    else:
        check(base, m['sha256'])
    run('Scripts/Fetch-PLE8.py')
    run('Scripts/Build-PLE8.py')
if out.stat().st_size != 44624659726:
    raise ValueError('Unexpected merged model size')
print('Model ready:', out)


run('Scripts/PLE8-run.py', '--check')
check(out, 'c0cd8c6bf9d9c6a7c5b6080036ec55d03543ddda7f36f641a45398cf4886e5fd')
