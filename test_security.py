import os,tempfile
os.environ['STORAGE_ROOT']=tempfile.mkdtemp(); os.environ['STORAGE_ADMIN_PASSWORD']='test-password-123'
from main import app
from fastapi.testclient import TestClient
with TestClient(app) as c, TestClient(app) as client:
 p='/admin/api/keys'; assert c.get(p).status_code==401
 r=c.post('/admin/api/login',json={'username':'admin','password':'test-password-123'}); assert r.status_code==200
 h={'X-CSRF-Token':r.json()['data']['csrf']}; b={'name':'clinic','permissions':['file.read']}
 assert c.post(p,json=b).status_code==403
 k=c.post(p,json=b,headers=h).json()['data']; u=p+'/'+k['id']; a={'X-API-Key':k['apiKey']}
 assert 'apiKey' not in c.get(p).json()['data'][0]
 assert client.get(p,headers=a).status_code==401
 assert client.post('/api/v1/files/upload',headers=a).status_code==403
 assert client.get('/api/v1/files/bad',headers=a).status_code==400
 assert c.post(u+'/disable',headers=h).status_code==200
 assert client.get('/api/v1/files/bad',headers=a).json()['error']['code']=='API_KEY_DISABLED'
 assert c.post(u+'/enable',headers=h).status_code==200
 r=c.post(u+'/rotate',headers=h); assert r.status_code==200
 assert client.get('/api/v1/files/bad',headers=a).status_code==401
 a={'X-API-Key':r.json()['data']['apiKey']}
 assert c.patch(u,headers=h,json={**b,'expiresAt':'2000-01-01T00:00:00Z'}).status_code==200
 assert client.get('/api/v1/files/bad',headers=a).json()['error']['code']=='API_KEY_EXPIRED'
 assert c.patch(u,headers=h,json={**b,'ips':['192.0.2.1']}).status_code==200
 assert client.get('/api/v1/files/bad',headers=a).json()['error']['code']=='IP_NOT_ALLOWED'
 assert c.delete(u,headers=h).status_code==200
 assert client.get('/api/v1/files/bad',headers=a).json()['error']['code']=='API_KEY_REVOKED'
 assert c.get(u+'/logs').status_code==200
 assert c.post('/admin/api/logout',headers=h).status_code==200
 assert c.get(p).status_code==401
 print('PASS security lifecycle')
