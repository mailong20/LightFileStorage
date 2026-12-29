import os,tempfile,io
os.environ['STORAGE_ROOT']=tempfile.mkdtemp(); os.environ['STORAGE_ADMIN_PASSWORD']='test-password-123'
from main import app
from fastapi.testclient import TestClient
from PIL import Image
with TestClient(app) as c:
 login=c.post('/admin/api/login',json={'username':'admin','password':'test-password-123'}); assert login.status_code==200,login.text
 csrf={'X-CSRF-Token':login.json()['data']['csrf']}
 r=c.post('/admin/api/keys',headers=csrf,json={'name':'test','permissions':['file.read','file.upload','file.update','file.delete','file.restore','file.verify']}); assert r.status_code==201,r.text
 k=r.json()['data']; h={'X-API-Key':k['apiKey']}; c.cookies.clear(); p='/api/v1/files'; b=io.BytesIO(); Image.new('RGB',(10,10)).save(b,'PNG'); raw=b.getvalue()
 assert c.get(p+'/bad').status_code==401
 r=c.post(p+'/upload',headers=h,files={'file':('a.png',raw,'image/png')}); assert r.status_code==201,r.text
 id=r.json()['data']['fileId']; u=p+'/'+id
 assert c.get(u+'/download',headers=h).content==raw
 assert c.get(u+'/preview',headers=h).content==raw
 assert c.head(u,headers=h).status_code==200
 assert c.post(u+'/verify',headers=h).json()['data']['valid']
 assert c.post(p+'/upload',headers=h,files={'file':('a.png',b'bad')}).status_code==422
 assert c.post(p+'/upload-batch',headers=h,files=[('files',('a.png',raw))]*6).status_code==400
 b=io.BytesIO(); Image.new('RGB',(10,10),'red').save(b,'PNG'); new=b.getvalue()
 r=c.put(u,headers=h,files={'file':('b.png',new)},data={'expectedVersion':1}); assert r.status_code==200,r.text
 assert r.json()['data']['version']==2
 assert c.get(u+'/download',headers=h).content==new
 assert c.get(u+'/versions/1/download',headers=h).content==raw
 assert c.put(u,headers=h,files={'file':('b.png',new)},data={'expectedVersion':1}).status_code==409
 assert c.put(u,headers=h,files={'file':('b.png',b'bad')},data={'expectedVersion':2}).status_code==422
 assert c.get(u+'/download',headers=h).content==new
 assert c.patch(u+'/metadata',headers=h,json={'originalName':'renamed.png','expectedVersion':2}).json()['data']['version']==3
 assert c.post(u+'/versions/1/restore',headers=h,json={'expectedVersion':3}).json()['data']['version']==4
 assert c.get(u+'/download',headers=h).content==raw
 assert len(c.get(u+'/versions',headers=h).json()['data'])==4
 assert c.post(u+'/verify',headers=h).json()['data']['valid']
 print('PASS: version checks')
 assert c.delete(u,headers=h).status_code==200
 assert c.get(u,headers=h).status_code==404
 print('PASS: core smoke checks')
