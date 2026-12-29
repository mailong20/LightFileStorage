import os,json,secrets,hashlib,threading,time,ipaddress
from pathlib import Path
from datetime import datetime,timezone
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

PERMS={'file.read','file.upload','file.update','file.delete','file.restore','file.verify','file.list'}
ph=PasswordHasher(time_cost=2,memory_cost=19456,parallelism=1)
lock=threading.RLock(); sessions={}; attempts={}
def now(): return datetime.now(timezone.utc).isoformat()
def digest(s): return hashlib.sha256(s.encode()).hexdigest()
class Security:
 def __init__(self,root,fail,envelope): self.root=root/'security'; self.fail=fail; self.ok=envelope
 def read(self,name): return json.loads((self.root/name).read_text(encoding='utf8'))
 def write(self,name,data):
  p=self.root/name; t=p.with_suffix('.tmp'); fd=os.open(t,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
  with os.fdopen(fd,'w',encoding='utf8') as f: json.dump(data,f,ensure_ascii=False); f.flush(); os.fsync(f.fileno())
  os.replace(t,p)
 def init(self):
  self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
  if not (self.root/'admins.json').exists():
   pw=os.getenv('STORAGE_ADMIN_PASSWORD','');
   if len(pw)<12: raise RuntimeError('Set STORAGE_ADMIN_PASSWORD (12+ characters) on first start')
   self.write('admins.json',{'username':os.getenv('STORAGE_ADMIN_USER','admin'),'hash':ph.hash(pw)})
  if not (self.root/'api_keys.json').exists(): self.write('api_keys.json',{})
 def audit(self,event,id='',ip='',status=''):
  with lock:
   with open(self.root/'audit.jsonl','a',encoding='utf8') as f: f.write(json.dumps(dict(at=now(),event=event,id=id,ip=ip,status=status))+'\n')
 def admin(self,headers,method):
  from http.cookies import SimpleCookie
  c=SimpleCookie(); c.load(headers.get(b'cookie',b'').decode('latin1')); token=c.get('lfs_session'); s=sessions.get(token.value if token else '')
  if not s or s[0]<time.time(): self.fail(401,'ADMIN_LOGIN_REQUIRED','Login required')
  if method not in ('GET','HEAD') and not secrets.compare_digest(headers.get(b'x-csrf-token',b'').decode(),s[1]): self.fail(403,'CSRF_INVALID','Invalid CSRF token')
  return token.value
 def authorize(self,path,method,headers,ip):
  if path.startswith('/admin/api/') or (path.startswith('/api/v1/') and b'cookie' in headers and b'x-api-key' not in headers): self.admin(headers,method); return
  
  key=headers.get(b'x-api-key',b'').decode('latin1'); h=digest(key)
  with lock:
   keys=self.read('api_keys.json'); found=next((v for v in keys.values() if secrets.compare_digest(v['hash'],h)),None)
   if not found: self.fail(401,'INVALID_API_KEY','Invalid API key')
   for state in ('revoked','disabled'):
    if found['state']==state: self.fail(401,'API_KEY_'+state.upper(),'Key '+state)
   if found['expiresAt'] and datetime.fromisoformat(found['expiresAt'])<=datetime.now(timezone.utc): self.fail(401,'API_KEY_EXPIRED','Key expired')
   if found['ips']:
    try: allowed=any(ipaddress.ip_address(ip) in ipaddress.ip_network(n) for n in found['ips'])
    except ValueError: allowed=False
    if not allowed: self.fail(403,'IP_NOT_ALLOWED','IP not allowed')
   perm='file.list' if path=='/api/v1/admin/files' else 'file.restore' if path.endswith('/restore') else 'file.verify' if path.endswith('/verify') else 'file.upload' if path.endswith(('/upload','/upload-batch')) else {'GET':'file.read','HEAD':'file.read','PUT':'file.update','PATCH':'file.update','DELETE':'file.delete'}.get(method)
   if perm not in found['permissions']: self.fail(403,'PERMISSION_DENIED','Permission denied')
   found['lastUsedAt']=now(); found['requests']+=1; self.write('api_keys.json',keys); self.audit('request',found['id'],ip,method)
 def public(self,k): return {a:b for a,b in k.items() if a!='hash'}
 def routes(self,app):
  s=self
  class Login(BaseModel): username:str; password:str
  class Config(BaseModel):
   name:str=Field(min_length=1,max_length=100); permissions:list[str]; expiresAt:datetime|None=None; ips:list[str]=[]
  def config(b):
   if not set(b.permissions)<=PERMS: s.fail(400,'INVALID_REQUEST','Unknown permission')
   try: ips=[str(ipaddress.ip_network(x,strict=False)) for x in b.ips]
   except ValueError: s.fail(400,'INVALID_REQUEST','Invalid IP network')
   if b.expiresAt and b.expiresAt.tzinfo is None: s.fail(400,'INVALID_REQUEST','Timezone required')
   return dict(name=b.name,permissions=b.permissions,expiresAt=b.expiresAt.isoformat() if b.expiresAt else None,ips=ips)
  def issue(k):
   raw='lfs_'+secrets.token_urlsafe(32); k.update(hash=digest(raw),prefix=raw[:12],lastUsedAt=None,requests=0); return raw
  @app.post('/admin/api/login')
  def login(b:Login,request:Request):
   ip=request.client.host; a=s.read('admins.json')
   with lock:
    ts=[t for t in attempts.get(ip,[]) if t>time.time()-60]; attempts[ip]=ts
    if len(ts)>=5: s.fail(429,'LOGIN_LIMIT','Retry later')
    ts.append(time.time())
   try: valid=ph.verify(a['hash'],b.password) and secrets.compare_digest(a['username'],b.username)
   except VerificationError: valid=False
   if not valid: s.fail(401,'INVALID_CREDENTIALS','Invalid credentials')
   token=secrets.token_urlsafe(32); csrf=secrets.token_urlsafe(32); sessions[token]=(time.time()+28800,csrf); s.audit('login',ip=ip)
   r=JSONResponse(s.ok({'csrf':csrf}),headers={'Cache-Control':'no-store'}); r.set_cookie('lfs_session',token,httponly=True,samesite='strict',secure=os.getenv('STORAGE_SECURE_COOKIE')=='1',max_age=28800); return r
  @app.post('/admin/api/logout')
  def logout(request:Request):
   sessions.pop(request.cookies.get('lfs_session'),None); r=JSONResponse(s.ok(True)); r.delete_cookie('lfs_session'); return r
  @app.get('/admin/api/keys')
  def listing(): return s.ok([s.public(k) for k in s.read('api_keys.json').values()])
  @app.post('/admin/api/keys',status_code=201)
  def create(b:Config):
   with lock:
    keys=s.read('api_keys.json'); id=secrets.token_hex(12); k=dict(id=id,state='active',createdAt=now(),**config(b)); raw=issue(k); keys[id]=k; s.write('api_keys.json',keys); s.audit('create',id); return JSONResponse(s.ok(dict(**s.public(k),apiKey=raw)),status_code=201,headers={'Cache-Control':'no-store'})
  def get(keys,id):
   if id not in keys: s.fail(404,'KEY_NOT_FOUND','Key not found')
   return keys[id]
  @app.patch('/admin/api/keys/{id}')
  def edit(id:str,b:Config):
   with lock:
    keys=s.read('api_keys.json'); k=get(keys,id); k.update(config(b)); s.write('api_keys.json',keys); s.audit('edit',id); return s.ok(s.public(k))
  @app.post('/admin/api/keys/{id}/{action}')
  def action(id:str,action:str):
   with lock:
    keys=s.read('api_keys.json'); k=get(keys,id)
    if k['state']=='revoked': s.fail(409,'API_KEY_REVOKED','Key revoked')
    raw=None
    if action=='rotate': raw=issue(k)
    elif action in ('enable','disable'): k['state']='active' if action=='enable' else 'disabled'
    else: s.fail(400,'INVALID_REQUEST','Unknown action')
    s.write('api_keys.json',keys); s.audit(action,id); return JSONResponse(s.ok(dict(s.public(k),**({'apiKey':raw} if raw else {}))),headers={'Cache-Control':'no-store'})
  @app.delete('/admin/api/keys/{id}')
  def revoke(id:str):
   with lock:
    keys=s.read('api_keys.json'); k=get(keys,id); k['state']='revoked'; s.write('api_keys.json',keys); s.audit('revoke',id); return s.ok(s.public(k))
  @app.get('/admin/api/keys/{id}/logs')
  def logs(id:str):
   from collections import deque
   get(s.read('api_keys.json'),id); out=deque(maxlen=100)
   with lock:
    p=s.root/'audit.jsonl'
    if p.exists():
     with p.open(encoding='utf8') as f:
      for line in f:
       x=json.loads(line)
       if x['id']==id: out.append(x)
   return s.ok(list(reversed(out)))
