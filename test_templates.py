"""Integration tests using synthetic templates, no patient data or render engine."""
import os, tempfile, io, hashlib, zipfile, stat, struct
from pathlib import Path
from PIL import Image
from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
os.environ['STORAGE_ROOT'] = tmp.name
os.environ['STORAGE_ADMIN_PASSWORD'] = 'test-password-123'
from main import app
from template_validation import DOCX_MIME, REPX_MIME, MAIN_TYPE

CT = f'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="{MAIN_TYPE}"/></Types>'
REL = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
def docx(text='Test', extras=(), body=None, types=CT):
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml',types)
        z.writestr('_rels/.rels',REL)
        z.writestr('word/document.xml',body or f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>')
        for n,v in extras: z.writestr(n,v)
    return b.getvalue()
def repx(text='Test'):
    return f'<XtraReportsLayoutSerializer SerializerVersion="24.1.7.0" Ref="1" ControlType="DevExpress.XtraReports.UI.XtraReport"><Bands><Item1 Text="{text}"/></Bands></XtraReportsLayoutSerializer>'.encode()
def sha(b): return hashlib.sha256(b).hexdigest()

checks=0
def expect(r,status,code=None):
    global checks
    assert r.status_code==status,(r.status_code,r.text[:500],status,code)
    if code: assert r.json()['error']['code']==code,r.text
    checks+=1
    return r
def issue(c,csrf,permissions):
    return expect(c.post('/admin/api/keys',headers=csrf,json={'name':'test','permissions':permissions}),201).json()['data']['apiKey']

with TestClient(app) as c, TestClient(app) as cli:
    csrf={'X-CSRF-Token':expect(c.post('/admin/api/login',json={'username':'admin','password':'test-password-123'}),200).json()['data']['csrf']}
    h={'X-API-Key':issue(c,csrf,['file.read','file.upload','file.update','file.delete','file.restore','file.verify','file.list'])}
    limited={'X-API-Key':issue(c,csrf,['file.read'])}
    p='/api/v1/files'
    def upload(name,b,mime='application/octet-stream'):
        return cli.post(p+'/upload',headers=h,files={'file':(name,b,mime)})
    for ext,make,mime in [('docx',docx,DOCX_MIME),('repx',repx,REPX_MIME)]:
        raw,new=make(),make('Changed')
        r=expect(upload('original.'+ext,raw,mime),201).json()['data']
        assert r['contentType']==mime and r['sha256']==sha(raw) and r['previewUrl'] is None
        u=p+'/'+r['fileId']
        expect(cli.head(u,headers=h),200)
        expect(cli.get(u,headers=h),200)
        d=expect(cli.get(u+'/download',headers=h),200); assert d.content==raw and d.headers['content-type'].startswith(mime) and d.headers['content-disposition'].startswith('attachment')
        expect(cli.get(u+'/preview',headers=h),415,'UNSUPPORTED_FILE_TYPE')
        def update(data,version=1):
            return cli.put(u,headers=h,files={'file':('new.'+ext,data,'application/octet-stream')},data={'expectedVersion':version})
        v=expect(update(new),200).json()['data']
        assert v['version']==2 and v['fileId']==r['fileId'] and v['relativePath']==r['relativePath'] and v['sha256']==sha(new)
        expect(update(new),409,'VERSION_CONFLICT')
        expect(update(b'bad',2),422,'INVALID_DOCX_STRUCTURE' if ext=='docx' else 'INVALID_REPX_STRUCTURE')
        assert expect(cli.get(u+'/download',headers=h),200).content==new
        assert expect(cli.get(u+'/versions/1/download',headers=h),200).content==raw
        vs=expect(cli.get(u+'/versions',headers=h),200).json()['data']; assert [x['sha256'] for x in vs]==[sha(raw),sha(new)]
        assert expect(cli.post(u+'/verify',headers=h),200).json()['data']['valid']
        v=expect(cli.post(u+'/versions/1/restore',headers=h,json={'expectedVersion':2}),200).json()['data']; assert v['version']==3 and v['sha256']==sha(raw)
        expect(cli.patch(u+'/metadata',headers=h,json={'originalName':'rename.'+ext,'expectedVersion':3}),200)
        assert expect(cli.get(u+'/download',headers=h),200).content==raw
        expect(cli.post(p+'/upload',headers=limited,files={'file':('a.'+ext,raw,mime)}),403,'PERMISSION_DENIED')
        items=expect(cli.get('/api/v1/admin/files',headers=h,params={'extension':'.'+ext}),200).json()['data']['items']; assert any(x['fileId']==r['fileId'] for x in items)
        expect(cli.delete(u,headers=h),200); expect(cli.head(u,headers=h),404)

    expect(upload('bad.docx',b'bad'),422,'INVALID_DOCX_STRUCTURE')
    expect(upload('bad.docx',docx()[:-12]),422,'INVALID_DOCX_STRUCTURE')
    expect(upload('bad.docx',docx(),'image/png'),422,'INVALID_FILE_CONTENT')
    expect(upload('bad.repx',b'<broken'),422,'INVALID_REPX_STRUCTURE')
    expect(upload('bad.repx',b'<other/>'),422,'INVALID_REPX_STRUCTURE')
    expect(upload('bad.repx',b'<XtraReportsLayoutSerializer/>'),422,'INVALID_REPX_STRUCTURE')
    expect(upload('bad.repx',repx(),'image/png'),422,'INVALID_FILE_CONTENT')
    expect(upload('bad.docm',docx()),415,'UNSUPPORTED_FILE_TYPE')
    expect(upload('unsafe.docx',docx(extras=[('../escape',b'bad')])),422,'UNSAFE_ZIP_CONTENT')
    expect(upload('unsafe.docx',docx(extras=[('word/vbaProject.bin',b'bad')])),422,'UNSAFE_ZIP_CONTENT')
    link=zipfile.ZipInfo('word/link'); link.create_system=3; link.external_attr=(stat.S_IFLNK|0o777)<<16
    expect(upload('unsafe.docx',docx(extras=[(link,b'../target')])),422,'UNSAFE_ZIP_CONTENT')
    expect(upload('unsafe.docx',docx(extras=[('word/Document.xml',b'<x/>')])),422,'UNSAFE_ZIP_CONTENT')
    expect(upload('unsafe.docx',docx(extras=[(f'word/media/{i}.bin',b'x') for i in range(2000)])),413,'ZIP_EXPANSION_LIMIT_EXCEEDED')
    expect(upload('unsafe.docx',docx(extras=[('word/media/large.bin',b'x'*(20*1024*1024+1))])),413,'ZIP_EXPANSION_LIMIT_EXCEEDED')
    corrupt=bytearray(docx())
    # Alter the CRC in a central-directory entry without changing its payload.
    ix=corrupt.index(b'PK\x01\x02')
    crc=struct.unpack_from('<I',corrupt,ix+16)[0]
    struct.pack_into('<I',corrupt,ix+16,crc^1)
    expect(upload('crc.docx',bytes(corrupt)),422,'INVALID_DOCX_STRUCTURE')

    expect(upload('unsafe.docx',docx(types=CT.replace(MAIN_TYPE,'application/vnd.ms-word.document.macroEnabled.main+xml'))),422,'UNSAFE_ZIP_CONTENT')
    expect(upload('bomb.docx',docx(extras=[('word/media/test.bin',b'a'*1000000)])),413,'ZIP_EXPANSION_LIMIT_EXCEEDED')
    expect(upload('unsafe.docx',docx(body='<!DOCTYPE x><x/>')),422,'UNSAFE_XML_CONTENT')
    expect(upload('unsafe.repx',b'<!DOCTYPE x [<!ENTITY ext SYSTEM "file:///nonexistent">]><XtraReportsLayoutSerializer SerializerVersion="24.1">&ext;</XtraReportsLayoutSerializer>'),422,'UNSAFE_XML_CONTENT')
    expect(upload('unsafe.repx',b'<!DOCTYPE x [<!ENTITY a "abc"><!ENTITY b "&a;&a;">]><XtraReportsLayoutSerializer SerializerVersion="24.1">&b;</XtraReportsLayoutSerializer>'),422,'UNSAFE_XML_CONTENT')
    expect(upload('deep.repx',b'<XtraReportsLayoutSerializer SerializerVersion="24.1">'+b'<a>'*65+b'</a>'*65+b'</XtraReportsLayoutSerializer>'),413,'XML_COMPLEXITY_LIMIT_EXCEEDED')
    expect(upload('nodes.repx',b'<XtraReportsLayoutSerializer SerializerVersion="24.1">'+b'<a/>'*100001+b'</XtraReportsLayoutSerializer>'),413,'XML_COMPLEXITY_LIMIT_EXCEEDED')
    expect(upload('large.repx',b'a'*(20*1024*1024+1)),413,'FILE_TOO_LARGE')
    expect(cli.post(p+'/upload-batch',headers=h,files=[('files',('a.docx',docx(),DOCX_MIME)),('files',('b.repx',repx(),REPX_MIME))]),201)
    expect(cli.post(p+'/upload-batch',headers=h,files=[('files',('a.docx',docx(),DOCX_MIME))]*6),400,'BATCH_FILE_LIMIT_EXCEEDED')
    payload=b'a'*(17*1024*1024)
    expect(cli.post(p+'/upload-batch',headers=h,files=[('files',('a.pdf',payload,'application/pdf'))]*3),413,'BATCH_TOO_LARGE')
    for ext,fmt,mime in [('png','PNG','image/png'),('jpg','JPEG','image/jpeg'),('jpeg','JPEG','image/jpeg'),('bmp','BMP','image/bmp'),('webp','WEBP','image/webp')]:
        b=io.BytesIO(); Image.new('RGB',(8,8)).save(b,fmt); data=b.getvalue()
        r=expect(upload('image.'+ext,data,mime),201).json()['data']; assert expect(cli.get(p+'/'+r['fileId']+'/download',headers=h),200).content==data
    data=b'%PDF-1.4\n%%EOF\n'; r=expect(upload('file.pdf',data,'application/pdf'),201).json()['data']; assert expect(cli.get(p+'/'+r['fileId']+'/download',headers=h),200).content==data
print('PASS template integration:',checks,'HTTP checks plus binary/hash assertions')
tmp.cleanup()
