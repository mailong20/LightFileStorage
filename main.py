import os, secrets, uuid, json, hashlib, shutil, threading, logging
from pathlib import Path
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, UploadFile, File, Form
from fastapi.responses import JSONResponse, StreamingResponse, Response
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from PIL import Image
from template_validation import validate_template, ValidationError, DOCX_MIME, REPX_MIME

ROOT=Path(os.getenv('STORAGE_ROOT','data')).resolve()
from security import Security
MB=1024*1024
MAX_FILE=20*MB; MAX_BATCH=50*MB; CHUNK=256*1024
logging.basicConfig(level=logging.INFO)
lock=threading.Lock(); uploads=set(); downloads=0
class Error(Exception):
 def __init__(self,status,code,message): self.status=status; self.code=code; self.message=message

def fail(status,code,message): raise Error(status,code,message)
def envelope(data): return {'success':True,'data':data}
def error(status,code,message): return JSONResponse({'success':False,'error':{'code':code,'message':message}},status_code=status,headers={'Retry-After':'2'} if status==429 else {})
security=Security(ROOT,fail,envelope)
@asynccontextmanager
async def lifespan(app):
 security.init()
 ROOT.mkdir(parents=True,exist_ok=True)
 yield
app=FastAPI(title='LightFileStorage Core API',version='0.5.0',lifespan=lifespan)
@app.exception_handler(Error)
async def handle(request,e): return error(e.status,e.code,e.message)
@app.exception_handler(RequestValidationError)
async def validation(request,e): return error(400,'INVALID_REQUEST','Invalid request fields')
@app.exception_handler(HTTPException)
async def http_error(request,e): return error(e.status_code,'INVALID_REQUEST' if e.status_code==400 else 'BATCH_TOO_LARGE' if e.status_code==413 else 'HTTP_ERROR',str(e.detail))
@app.exception_handler(Exception)
async def unexpected(request,e):
 logging.exception('Request failed'); return error(500,'INTERNAL_ERROR','Internal storage error')

# ASGI guard runs before multipart parsing; counts actual incoming bytes.
class Guard:
 def __init__(self,app): self.app=app
 async def __call__(self,scope,receive,send):
  global downloads
  if scope['type']!='http': return await self.app(scope,receive,send)
  path=scope['path']; headers=dict(scope['headers']); method=scope['method']
  if (path.startswith('/api/v1/') and path!='/api/v1/health') or (path.startswith('/admin/api/') and path!='/admin/api/login'):
   try: security.authorize(path,method,headers,(scope.get('client') or ('unknown',0))[0])
   except Error as e: return await error(e.status,e.code,e.message)(scope,receive,send)
  up=(method=='POST' and (path in ('/api/v1/files/upload','/api/v1/files/upload-batch') or path.endswith('/restore'))) or (method=='PUT' and path.startswith('/api/v1/files/'))
  down=method=='GET' and path.endswith(('/download','/preview'))
  client=(scope.get('client') or ('unknown',0))[0]; rejection=None
  with lock:
   if up:
    if client in uploads: rejection='CLIENT_UPLOAD_LIMIT_REACHED'
    elif len(uploads)>=2: rejection='UPLOAD_LIMIT_REACHED'
    else: uploads.add(client)
   elif down:
    if downloads>=5: rejection='DOWNLOAD_LIMIT_REACHED'
    else: downloads+=1
  if rejection: return await error(429,rejection,'Retry later')(scope,receive,send)
  total=0
  async def bounded():
   nonlocal total
   msg=await receive(); total+=len(msg.get('body',b''))
   if up and total>MAX_BATCH+MB: raise HTTPException(413,'Request body too large')
   return msg
  try:
   if up and int(headers.get(b'content-length',b'0'))>MAX_BATCH+MB: return await error(413,'BATCH_TOO_LARGE','Request body too large')(scope,receive,send)
   await self.app(scope,bounded,send)
  finally:
   with lock:
    if up: uploads.discard(client)
    elif down: downloads-=1
app.add_middleware(Guard)
P='/api/v1'
@app.get(P+'/health')
def health(): return envelope({'status':'ok','version':'0.5.0'})
TYPES={'.png':('image/png','images'),'.jpg':('image/jpeg','images'),'.jpeg':('image/jpeg','images'),'.bmp':('image/bmp','images'),'.webp':('image/webp','images'),'.pdf':('application/pdf','documents'),'.docx':(DOCX_MIME,'documents'),'.repx':(REPX_MIME,'documents')}

def locate(id):
 try:
  day,token=id.split('_'); datetime.strptime(day,'%Y%m%d'); token=str(uuid.UUID(token)); assert id==day+'_'+token
 except (ValueError,AssertionError): fail(400,'INVALID_FILE_ID','Invalid file ID')
 folder=ROOT/day[:4]/day[4:6]/day[6:]/token
 meta=folder/'metadata.json'
 if not meta.is_file(): fail(404,'FILE_NOT_FOUND','File not found')
 m=json.loads(meta.read_text(encoding='utf-8')); m.setdefault('version',1); return folder,m

def active(id):
 folder,m=locate(id)
 if m.get('deleted'): fail(404,'FILE_NOT_FOUND','File not found')
 return folder,m

def save(files,root=None):
 root=ROOT if root is None else root
 if len(files)>5: fail(400,'BATCH_FILE_LIMIT_EXCEEDED','Maximum 5 files')
 staged=[]; committed=[]; total=0
 try:
  for f in files:
   ext=Path(f.filename or '').suffix.lower()
   if ext not in TYPES: fail(415,'UNSUPPORTED_FILE_TYPE','Unsupported extension')
   mime,category=TYPES[ext]; now=datetime.now(timezone.utc); token=str(uuid.uuid4()); day=now.strftime('%Y%m%d'); id=day+'_'+token
   parent=root/now.strftime('%Y/%m/%d'); parent.mkdir(parents=True,exist_ok=True)
   temp=parent/('.tmp-'+token); temp.mkdir(); staged.append(temp)
   dest=temp/('content'+ext); h=hashlib.sha256(); size=0
   with dest.open('xb') as out:
    while chunk:=f.file.read(CHUNK):
     size+=len(chunk); total+=len(chunk)
     if size>MAX_FILE: fail(413,'FILE_TOO_LARGE','Maximum 20 MiB per file')
     if total>MAX_BATCH: fail(413,'BATCH_TOO_LARGE','Maximum 50 MiB per batch')
     if shutil.disk_usage(ROOT).free<2*1024*MB: fail(507,'INSUFFICIENT_STORAGE','Disk reserve reached')
     h.update(chunk); out.write(chunk)
    out.flush(); os.fsync(out.fileno())
   if not size: fail(422,'INVALID_FILE_CONTENT','Empty file')
   try:
    if ext in ('.docx','.repx'):
     validate_template(dest,ext,f.content_type)
    elif category=='images':
     with Image.open(dest) as im:
      if im.width*im.height>25_000_000 or Image.MIME.get(im.format)!=mime: raise ValueError()
      im.verify()
     with Image.open(dest) as im: im.load()
    else:
     with dest.open('rb') as r:
      if r.read(5)!=b'%PDF-': raise ValueError()
   except ValidationError as e: fail(e.status,e.code,e.message)
   except Exception: fail(422,'INVALID_FILE_CONTENT','Invalid file signature or image')
   m={'fileId':id,'relativePath':f'{now:%Y/%m/%d}/{token}/content{ext}','originalName':Path((f.filename or '').replace('\\','/')).name,'contentType':mime,'size':size,'sha256':h.hexdigest(),'createdAt':now.isoformat(),'category':category,'downloadUrl':f'{P}/files/{id}/download','previewUrl':f'{P}/files/{id}/preview' if category=='images' else None,'deleted':False,'version':1}
   (temp/'metadata.json').write_text(json.dumps(m),encoding='utf-8')
   committed.append((temp,parent/token,m))
  for temp,target,m in committed: temp.rename(target); logging.info('upload %s',m['fileId'])
  return [m for _,_,m in committed]
 except Exception:
  for temp,target,m in committed:
   if not temp.exists(): shutil.rmtree(target,ignore_errors=True)
  raise
 finally:
  for temp in staged: shutil.rmtree(temp,ignore_errors=True)
@app.post(P+'/files/upload',status_code=201)
def upload(file:UploadFile=File(...)): return envelope(save([file])[0])
@app.post(P+'/files/upload-batch',status_code=201)
def batch(files:list[UploadFile]=File(...)): return envelope(save(files))
@app.get(P+'/files/{id}')
def metadata(id:str): return envelope(public(active(id)[1]))
@app.head(P+'/files/{id}')
def exists(id:str): active(id); return Response(status_code=200)
def stream(id,preview=False,version=None):
 folder,m=active(id)
 if version is not None: m=version_meta(folder,m,version)
 if preview and m['category']!='images': fail(415,'UNSUPPORTED_FILE_TYPE','Preview only supports images')
 path=content_path(folder,m)
 if not path.is_file(): fail(500,'STORAGE_INCONSISTENT','Stored content missing')
 def chunks():
  with path.open('rb') as f:
   while b:=f.read(CHUNK): yield b
 logging.info('download %s',id)
 return StreamingResponse(chunks(),media_type=m['contentType'],headers={'Content-Length':str(m['size']),'Content-Disposition':('inline' if preview else 'attachment')+'; filename="'+path.name+'"','X-Content-Type-Options':'nosniff','Cache-Control':'no-store'})
@app.get(P+'/files/{id}/download')
def download(id:str): return stream(id)
@app.get(P+'/files/{id}/preview')
def preview(id:str): return stream(id,True)
@app.delete(P+'/files/{id}')
def delete(id:str):
 with mutation_lock:
  folder,m=locate(id)
  m['deleted']=True; write_meta(folder/'metadata.json',m)
 logging.info('delete %s',id); return envelope({'fileId':id,'deleted':True})
@app.post(P+'/files/{id}/verify')
def verify(id:str):
 folder,m=active(id); h=hashlib.sha256()
 with content_path(folder,m).open('rb') as f:
  while b:=f.read(CHUNK): h.update(b)
 return envelope({'fileId':id,'valid':h.hexdigest()==m['sha256'],'sha256':h.hexdigest()})


# Immutable revision payloads; metadata.json is the atomic current pointer.
mutation_lock=threading.RLock()
def write_meta(path,m):
 tmp=path.with_name('.tmp-'+uuid.uuid4().hex)
 try:
  with tmp.open('x',encoding='utf-8') as f:
   json.dump(m,f); f.flush(); os.fsync(f.fileno())
  os.replace(tmp,path)
 finally: tmp.unlink(missing_ok=True)
def content_path(folder,m):
 return folder/m.get('_content',Path(m['relativePath']).name)
def public(m): return {k:v for k,v in m.items() if not k.startswith('_')}
def version_meta(folder,m,v):
 if v==m['version']: return m
 path=folder/'versions'/str(v)/'metadata.json'
 if v<1 or v>=m['version'] or not path.is_file(): fail(404,'VERSION_NOT_FOUND','Version not found')
 return json.loads(path.read_text(encoding='utf-8'))
def editable(id,expected):
 folder,m=locate(id)
 if m['deleted']: fail(409,'FILE_DELETED','File deleted')
 if m['version']!=expected: fail(409,'VERSION_CONFLICT','Current version changed')
 return folder,m
def publish(folder,m,new,source,actor,reason):
 if shutil.disk_usage(ROOT).free<2*1024*MB+new['size']: fail(507,'INSUFFICIENT_STORAGE','Disk reserve reached')
 versions=folder/'versions'; versions.mkdir(exist_ok=True)
 old=versions/str(m['version']); old.mkdir(exist_ok=True)
 write_meta(old/'metadata.json',m)
 v=m['version']+1; target=versions/str(v); target.mkdir(exist_ok=True)
 # Unique immutable payload also makes retry after interrupted commit safe.
 dest=target/('content-'+uuid.uuid4().hex+Path(m['relativePath']).suffix)
 try:
  with source.open('rb') as inp,dest.open('xb') as out:
   shutil.copyfileobj(inp,out,CHUNK); out.flush(); os.fsync(out.fileno())
  result=dict(m,version=v,updatedAt=datetime.now(timezone.utc).isoformat(),updatedBy=actor,reason=reason,_content=dest.relative_to(folder).as_posix())
  for k in ('size','sha256','originalName'): result[k]=new[k]
  write_meta(target/'metadata.json',result)
  write_meta(folder/'metadata.json',result)
 except Exception:
  dest.unlink(missing_ok=True); raise
 logging.info('update %s version %s',m['fileId'],v)
 return envelope(public(result))
@app.put(P+'/files/{id}')
def update(id:str,file:UploadFile=File(...),expectedVersion:int=Form(...),updatedBy:str|None=Form(None),reason:str|None=Form(None)):
 with mutation_lock:
  folder,m=editable(id,expectedVersion)
  ext=Path(file.filename or '').suffix.lower()
  if ext not in TYPES or TYPES[ext][0]!=m['contentType']: fail(415,'FILE_TYPE_MISMATCH','File type must remain unchanged')
  # Reuse validation in an isolated staging root under the target folder.
  staging=folder/('.update-'+uuid.uuid4().hex); staging.mkdir()
  try: new=save([file],staging)[0]
  except Exception:
   shutil.rmtree(staging,ignore_errors=True); raise
  temp=staging/Path(new['relativePath']).parent
  try: return publish(folder,m,new,content_path(temp,new),updatedBy,reason)
  finally: shutil.rmtree(staging,ignore_errors=True)
from pydantic import BaseModel, Field
class RenameRequest(BaseModel):
 originalName:str=Field(min_length=1,max_length=255)
 expectedVersion:int
 updatedBy:str|None=None
@app.patch(P+'/files/{id}/metadata')
def rename(id:str,body:RenameRequest):
 with mutation_lock:
  folder,m=editable(id,body.expectedVersion)
  name=body.originalName
  if '/' in name or chr(92) in name or any(ord(c)<32 for c in name) or name in ('.','..'): fail(400,'INVALID_REQUEST','Invalid display name')
  new=dict(m,originalName=name)
  return publish(folder,m,new,content_path(folder,m),body.updatedBy,'Rename')
@app.get(P+'/files/{id}/versions')
def versions(id:str):
 folder,m=active(id)
 return envelope([public(version_meta(folder,m,v)) for v in range(1,m['version']+1)])
@app.get(P+'/files/{id}/versions/{version}/download')
def download_version(id:str,version:int): return stream(id,version=version)
class RestoreRequest(BaseModel):
 expectedVersion:int
 updatedBy:str|None=None
 reason:str|None=None
@app.post(P+'/files/{id}/versions/{version}/restore')
def restore_version(id:str,version:int,body:RestoreRequest):
 with mutation_lock:
  folder,m=editable(id,body.expectedVersion); old=version_meta(folder,m,version)
  if shutil.disk_usage(ROOT).free<2*1024*MB+old['size']: fail(507,'INSUFFICIENT_STORAGE','Disk reserve reached')
  return publish(folder,m,old,content_path(folder,old),body.updatedBy,body.reason)

from fastapi.openapi.utils import get_openapi
def custom_openapi():
 if app.openapi_schema: return app.openapi_schema
 schema=get_openapi(title=app.title,version=app.version,routes=app.routes)
 schema.setdefault('components',{}).setdefault('securitySchemes',{})['ApiKey']={'type':'apiKey','in':'header','name':'X-API-Key'}
 for path,operations in schema['paths'].items():
  if path!=P+'/health':
   for operation in operations.values(): operation['security']=[{'ApiKey':[]}]
 app.openapi_schema=schema; return schema
app.openapi=custom_openapi

# Local admin uses the same API key guard; no credentials in HTML or URLs.
from fastapi.responses import HTMLResponse
@app.get('/admin',include_in_schema=False)
def admin_page():
 return HTMLResponse(Path(__file__).with_name('admin.html').read_text(encoding='utf-8'),headers={'Cache-Control':'no-store','X-Frame-Options':'DENY','Content-Security-Policy':"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src blob:; base-uri 'none'; frame-ancestors 'none'"})
@app.get(P+'/admin/files')
def admin_files(q:str='',day:str='',category:str='',deleted:bool=False,page:int=1,extension:str=''):
 if page<1: fail(400,'INVALID_REQUEST','Invalid page')
 items=[]; count=0; size=0; trash=0
 for path in ROOT.glob('[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9]/*/metadata.json'):
  try: m=json.loads(path.read_text(encoding='utf-8'))
  except (OSError,ValueError): continue
  if m.get('deleted'): trash+=1
  else: count+=1; size+=m.get('size',0)
  if bool(m.get('deleted'))!=deleted or (day and not m['createdAt'].startswith(day)) or (category and m['category']!=category) or (extension and Path(m['relativePath']).suffix.lower()!=extension.lower()) or (q.casefold() not in (m['originalName']+' '+m['fileId']).casefold()): continue
  items.append(public(m))
 items.sort(key=lambda m:m['createdAt'],reverse=True)
 disk=shutil.disk_usage(ROOT)
 return envelope({'items':items[(page-1)*50:page*50],'total':len(items),'count':count,'size':size,'trash':trash,'diskTotal':disk.total,'diskFree':disk.free})

security.routes(app)
