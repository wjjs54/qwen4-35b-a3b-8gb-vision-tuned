"""Basalt splice_ple layout using a publisher-quantized table; never edit the base pack."""
import sys,hashlib,math,struct,json,random
from pathlib import Path
sys.path.insert(0,'engine/tools')
from gguf_reader import GGUFFile
from model_file import ModelFile,ModelWriter
root=Path('Models/Basalt/ple8')
src=Path('Models/Basalt/fde27ca9/Qwen4-35B-A3B-NVFP4.basalt')
out=root/'Qwen4-35B-A3B-NVFP4-PLE-Q8_0.basalt'
tmp=out.with_suffix('.partial')
ref=ModelFile(str(src))
meta=json.loads(ref.read('meta'))
key='per_layer_token_embd.weight'
tt=meta['tensors']
t=tt[key]
preview='--preview' in sys.argv
ple=next(root.glob('*.part' if preview else '*.gguf_file'))
g=GGUFFile(ple)
x,=g.tensors
assert x.name==key and x.type_name=='Q8_0' and list(x.shape)==t['shape']==[128,160003584] and t['type']=='IQ4_NL'
start=g.data_start+x.offset
size=x.expected_bytes()
off=ref.section('gguf')[0]
code=[-127,-104,-83,-65,-49,-35,-22,-10,1,13,25,38,53,69,89,113]
def vec(block,four):
 scale=struct.unpack_from('<e',block)[0]
 if four:
  return [scale*code[(v>>shift)&15] for shift in (0,4) for v in block[2:]]
 return [scale*v for v in struct.unpack_from('<32b',block,2)]
def cosine(a,b):
 return sum(i*j for i,j in zip(a,b))/math.sqrt(sum(i*i for i in a)*sum(j*j for j in b))
rng=random.Random(942)
checks=[]
with src.open('rb') as a,ple.open('rb') as b:
 for j in range(16):
  v=[];w=[]
  for _ in range(64):
   i=rng.randrange(115000) if preview else rng.randrange(j*10000224,(j+1)*10000224)
   a.seek(off+t['offset']+72*i);b.seek(start+136*i)
   for z in range(4):
    v.extend(vec(a.read(18),True));w.extend(vec(b.read(34),False))
  checks.append(round(cosine(v,w),6))
print('IQ4_NL vs Q8_0 cosine by range',checks,flush=True)
assert min(checks)>.98
if preview:sys.exit()
def digest(p,pos,length):
 h=hashlib.sha256()
 with p.open('rb') as f:
  f.seek(pos)
  while length:
   b=f.read(min(length,8<<20))
   if not b:raise EOFError
   h.update(b);length-=len(b)
 return h.hexdigest()
sha=digest(ple,0,ple.stat().st_size)
assert sha=='0d6fdae2bf06db3dc0275cc307f147b2b4f74d0c1406f22713a6ee45ce4e31ec'
assert not out.exists() and not tmp.exists()
w=ModelWriter(str(tmp),exclusive=True)
order=sorted(tt,key=lambda n:tt[n]['offset'])
parts=[(str(ple),start,size) if n==key else (str(src),off+tt[n]['offset'],tt[n]['bytes']) for n in order]
for name in ref.names():
 if name=='meta':continue
 print(name,flush=True)
 if name=='gguf':
  offsets=w.add_parts('gguf',parts)
  for n,o in zip(order,offsets):tt[n]['offset']=o
 else:
  w.add_file(name,str(src),*ref.section(name))
  assert w.entries[-1][3]==ref.sections[name][2]
t.update(type='Q8_0',type_id=x.type_id,bytes=size)
rec,=[r for r in meta['conversions']['tensors'] if r['name']==key]
rec.update(src_type='Q8_0',dst_type='Q8_0',method='Unsloth Qwen4-35B-A3B engram Q8_0 copied unchanged, SHA256 '+sha)
w.add_bytes('meta',json.dumps(meta,ensure_ascii=False,separators=(',',':')).encode())
w.close()
new=ModelFile(str(tmp))
assert all(new.verify(name) for name in new.names())
for n,(path,pos,length) in zip(order,parts):
 assert digest(Path(path),pos,length)==digest(tmp,new.section('gguf')[0]+tt[n]['offset'],length)
tmp.rename(out)
print(out,out.stat().st_size,'verified')

