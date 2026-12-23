from range_fetch import download
import hashlib,time
from pathlib import Path
p=Path('Models/Basalt/ple8')
p.mkdir(exist_ok=True)
url='https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/3260a77d6f04ad2a5b227b1915b6a1d148140fad/engram/Qwen4-35B-A3B-engram-Q8_0.gguf_file'
dest=p/url.split('/')[-1]
part=dest if dest.exists() else dest.with_suffix('.part')
if part!=dest:
 for i in range(12):
  try:download(url,part,21760487616,workers=12);break
  except OSError:
   if i==11:raise
   time.sleep(10)
with part.open('rb') as f:
 if hashlib.file_digest(f,'sha256').hexdigest()!='0d6fdae2bf06db3dc0275cc307f147b2b4f74d0c1406f22713a6ee45ce4e31ec':raise ValueError('hash')
if part!=dest:part.rename(dest)
print('verified')
