"""Run Basalt from the local Stable profile, including live PLE8 variants."""
import ctypes,json,sys,subprocess as sp,shutil,threading,time,urllib.request as u,socket
from ctypes import wintypes as W
import os
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from qwen4_q4.hardware import (
 find_descendant_pids,
)

_ABOVE_NORMAL_PRIORITY_CLASS=0x00008000
_PROCESS_SET_INFORMATION=0x0200
_PROCESS_QUERY_LIMITED_INFORMATION=0x1000
def _promote_above_normal(pid:int)->bool:
 if sys.platform!='win32':return False
 k32=ctypes.windll.kernel32
 k32.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD]
 k32.OpenProcess.restype=W.HANDLE
 k32.GetPriorityClass.argtypes=[W.HANDLE]
 k32.GetPriorityClass.restype=W.DWORD
 k32.SetPriorityClass.argtypes=[W.HANDLE,W.DWORD]
 k32.SetPriorityClass.restype=W.BOOL
 k32.CloseHandle.argtypes=[W.HANDLE]
 h=k32.OpenProcess(_PROCESS_SET_INFORMATION|_PROCESS_QUERY_LIMITED_INFORMATION,False,pid)
 if not h:return False
 try:
  cur=k32.GetPriorityClass(h)
  if cur==_ABOVE_NORMAL_PRIORITY_CLASS:return True
  return bool(k32.SetPriorityClass(h,_ABOVE_NORMAL_PRIORITY_CLASS))
 finally:
  k32.CloseHandle(h)
variant='ple8'
port={'q4':18745,'ple8':18746}[variant]
mode='live'
dir=root/'Logs'/('ple8-'+variant+'-'+mode)
dir.mkdir(parents=True,exist_ok=True)
cfg=json.loads((root/'Configs/ple8-stable-base.json').read_text(encoding='utf-8-sig'))
model=cfg['models'][0]
assert model['alias']=='Qwen4-Agent-Stable-128K'
model['model']=str(root/('Models/Basalt/ple8/Qwen4-35B-A3B-NVFP4-PLE-Q8_0.basalt' if variant=='ple8' else model['model']))
assert Path(model['model']).is_file()
cfg['models']=[model]
cfg['server']['port']=port
profile=dir/'Window.prof'
base_profile=root/model['expert-profile']
if mode!='live' or not profile.exists():shutil.copyfile(base_profile,profile)
model['expert-profile']=str(profile)
if variant=='ple8' and mode=='live':
 import ple8_thinking
 from ple8_profile import select_profile
 learned=root/'Data/expert_profiles/Window-Tuned-live.prof'
 conv_dir=root/'Data/conv_cache'/ple8_thinking.VISION_TUNED
 conv_dir.mkdir(parents=True,exist_ok=True)
 for alias, overrides in (
  (ple8_thinking.NO_MTP, {'spec':0}),
  (ple8_thinking.VISION, {'vision':'dynamic'}),
  (ple8_thinking.VISION_TUNED, {
   'vision':'dynamic',
   'expert-cache':'auto',
   'pool-workers':18,
   'prefill-cpu-share':0.55,
   'expert-profile-save':str(learned),
   'expert-profile-save-every':10,
   'mtp-window':32768,
   'conversation-cache-min-tokens':4096,
   'conversation-cache-prefault-mib':256,
   'conversation-cache-disk-mib':12288,
   'conversation-cache-disk-queue-mib':2048,
   'conversation-cache-dir':str(conv_dir),
   'media-cache':True,
   'checkpoint-pool-mib':512,
  }),
  (ple8_thinking.VISION_CPU, {'vision':'cpu'}),
 ):
  worker_profile=dir/('Window-'+alias.rsplit('-',1)[1]+'.prof')
  if not worker_profile.exists():shutil.copyfile(profile,worker_profile)
  if alias==ple8_thinking.VISION_TUNED:
   worker_profile=select_profile(learned,worker_profile,base_profile)
  worker={
   **model,
   **{k.replace('_','-'):v for k,v in ple8_thinking.SAMPLING.items()},
   'alias':alias,
   'expert-profile':str(worker_profile),
   'reasoning-effort':'high',
   **overrides,
  }
  if worker['vision']!='off':
   # Let Basalt size resident experts against its RAM floor at load time.
   worker.pop('resident-budget-gib',None)
  cfg['models'].append(worker)
config=dir/'router.json'
config.write_text(json.dumps(cfg,indent=2),encoding='utf8')
paths={'binary':root/'engine/bin/basalt.exe','server_py':root/'engine/serve/server.py'}
py=Path(sys.executable)
if '--check' in sys.argv:
 env=dict(os.environ,PATH=str(root/'cuda')+os.pathsep+os.environ['PATH'])
 sp.run([str(py),'-m','serve.config_check',str(config),'--engine-bin',str(paths['binary'])],cwd=root/'engine',env=env,check=True)
 print('Configuration OK')
 sys.exit(0)
with socket.socket() as check:
 check.bind(('127.0.0.1',port))
with socket.socket() as check:
 check.bind(('127.0.0.1',18747))

def request(path,data=None):
 return json.load(u.urlopen(u.Request('http://127.0.0.1:'+str(port)+path,data,{'Content-Type':'application/json'}),timeout=40))
if int(sp.check_output(['nvidia-smi','--query-gpu=memory.free','--format=csv,noheader,nounits']))<6800:raise SystemExit('GPU busy')
with open(dir/'server.log','wb') as f:
 p=sp.Popen([str(py),'-u',str(paths['server_py']),'--engine-bin',str(paths['binary']),'--config',str(config)],cwd=dir,env=dict(os.environ, PYTHONUTF8="1",PYTHONNOUSERSITE="1",PYTHONPATH="",PATH=str(root/'cuda')+os.pathsep+os.environ['PATH']),stdout=f,stderr=f,creationflags=sp.CREATE_NO_WINDOW|sp.ABOVE_NORMAL_PRIORITY_CLASS)
 stop_prio=threading.Event()
 def _watch_basalt_priority():
  promoted=set()
  while not stop_prio.wait(1.0):
   if p.poll()!=None:break
   try:
    for bpid in find_descendant_pids(p.pid,'basalt.exe'):
     if bpid in promoted:continue
     if _promote_above_normal(bpid):promoted.add(bpid)
   except Exception:
    continue
 prio_thread=threading.Thread(target=_watch_basalt_priority,name='basalt-prio-watch',daemon=True)
 prio_thread.start()
 ready=False
 try:
  for _ in range(80):
   if p.poll()!=None:raise RuntimeError('router exited')
   try:
    if request('/health')['status']=='ok':ready=True;break
   except OSError:time.sleep(.5)
  if not ready:raise TimeoutError
  if mode=='live':
   if variant=='ple8':
    import ple8_thinking
    try:
     thinking_server=ple8_thinking.start()
     print(*ple8_thinking.TARGETS, 'http://127.0.0.1:18747/v1', flush=True)
    except OSError as exc:
     raise RuntimeError('Thinking endpoint bind failed') from exc
   print('http://127.0.0.1:'+str(port)+'/v1',flush=True)
   p.wait()
  else:sp.run([sys.executable,'-u','Scripts/PLE8-compare.py',variant,*sys.argv[2:]],cwd=root,check=True)
 except KeyboardInterrupt:
  pass
 finally:
  stop_prio.set()
  prio_thread.join(timeout=2)
  if ready and p.poll()==None:
   try:request('/unload',b'{}')
   except OSError:pass
  if p.poll()==None:p.terminate()
  p.wait()

