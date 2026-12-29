"""Bounded, read-only validation for DOCX and DevExpress REPX templates."""
import stat
import zipfile
import zlib
from xml.parsers import expat

MIB = 1024 * 1024
ZIP_TOTAL = 100 * MIB
ZIP_ENTRY = 20 * MIB
ZIP_COUNT = 2000
ZIP_RATIO = 100
XML_DEPTH = 64
XML_NODES = 100000
CHUNK = 64 * 1024
DOCX_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
REPX_MIME = 'application/xml'
MAIN_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'

class ValidationError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

def reject(code, message, status=422):
    raise ValidationError(status, code, message)

def local(name):
    return name.rsplit('}', 1)[-1]

def xml_parser(invalid, on_start=None, budget=None):
    """Expat event parser: no tree, no entity resolution, bounded nesting/nodes."""
    parser = expat.ParserCreate(namespace_separator='}')
    depth = 0
    root = None
    nodes = 0

    def unsafe(*_):
        reject('UNSAFE_XML_CONTENT', 'DTD and entity declarations are forbidden')

    def start(name, attrs):
        nonlocal depth, nodes, root
        depth += 1
        nodes += 1
        if budget is not None:
            budget[0] += 1
        if depth > XML_DEPTH or nodes > XML_NODES or (budget is not None and budget[0] > XML_NODES):
            reject('XML_COMPLEXITY_LIMIT_EXCEEDED', 'XML depth or node limit exceeded', 413)
        if root is None:
            root = name
        if on_start:
            on_start(name, attrs)

    def end(_):
        nonlocal depth
        depth -= 1

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.StartDoctypeDeclHandler = unsafe
    parser.EntityDeclHandler = unsafe
    parser.ExternalEntityRefHandler = unsafe
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)

    def feed(chunk, final=False):
        try:
            parser.Parse(chunk, final)
        except expat.ExpatError:
            reject(invalid, 'Malformed XML')
        return root

    return feed

def check_docx(path):
    invalid = 'INVALID_DOCX_STRUCTURE'
    required = {'[Content_Types].xml', '_rels/.rels', 'word/document.xml'}
    content_types, relationships, roots, names = {}, [], {}, set()
    total = 0
    budget = [0]

    def types(name, attrs):
        tag = local(name)
        ct = attrs.get('ContentType', '').lower()
        if any(x in ct for x in ('macroenabled', 'vbaproject', 'oleobject', 'activex')):
            reject('UNSAFE_ZIP_CONTENT', 'Active content is forbidden')
        if tag == 'Override':
            part = attrs.get('PartName')
            if part in content_types:
                reject(invalid, 'Duplicate content type override')
            content_types[part] = ct

    def rels(name, attrs):
        if local(name) == 'Relationship':
            t = attrs.get('Type', '').lower()
            if any(t.endswith('/'+x) for x in ('vbaproject','oleobject','package','control','attachedtemplate')):
                reject('UNSAFE_ZIP_CONTENT', 'Active or embedded relationship is forbidden')
            if t.endswith('/officedocument'):
                relationships.append((attrs.get('Target'), attrs.get('TargetMode','Internal')))

    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if len(infos) > ZIP_COUNT or sum(i.file_size for i in infos) > ZIP_TOTAL:
                reject('ZIP_EXPANSION_LIMIT_EXCEEDED', 'ZIP entry count or expansion limit exceeded', 413)
            for i in infos:
                n = i.orig_filename
                parts = n.rstrip('/').split('/')
                key = n.rstrip('/').casefold()
                if (not n or n.startswith('/') or any(c in n for c in ('\\', ':', '\x00'))
                    or any(p in ('', '.', '..') or p.endswith((' ','.')) for p in parts)
                    or key in names or i.flag_bits & 1
                    or stat.S_IFMT(i.external_attr >> 16) not in (0, stat.S_IFREG, stat.S_IFDIR)
                    or i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                    reject('UNSAFE_ZIP_CONTENT', 'Unsafe ZIP entry')
                names.add(key)
                lower = n.lower()
                if ('vbaproject' in lower or 'vbadata' in lower or '/activex/' in lower
                    or '/embeddings/' in lower or lower.endswith(('.exe','.dll','.com','.bat','.cmd','.ps1','.js','.vbs','.msi','.scr','.docm','.xlsm','.pptm'))):
                    reject('UNSAFE_ZIP_CONTENT', 'Macro or embedded active content is forbidden')
                if i.file_size > ZIP_ENTRY or i.file_size > ZIP_RATIO * max(i.compress_size, 1):
                    reject('ZIP_EXPANSION_LIMIT_EXCEEDED', 'ZIP entry expansion limit exceeded', 413)
                if i.is_dir():
                    if i.file_size:
                        reject(invalid, 'Invalid directory entry')
                    continue
                feed = None
                if lower.endswith(('.xml','.rels')):
                    callback = types if n == '[Content_Types].xml' else rels if lower.endswith('.rels') else None
                    feed = xml_parser(invalid, callback, budget)
                actual = 0
                with z.open(i) as source:
                    while chunk := source.read(CHUNK):
                        actual += len(chunk)
                        total += len(chunk)
                        if actual > ZIP_ENTRY or total > ZIP_TOTAL or actual > ZIP_RATIO * max(i.compress_size,1):
                            reject('ZIP_EXPANSION_LIMIT_EXCEEDED', 'ZIP expansion limit exceeded', 413)
                        if feed:
                            feed(chunk)
                if actual != i.file_size:
                    reject(invalid, 'ZIP size mismatch')
                if feed:
                    roots[n] = feed(b'', True)
            if not required <= set(roots):
                reject(invalid, 'Required OOXML parts missing')
            if roots['[Content_Types].xml'] != 'http://schemas.openxmlformats.org/package/2006/content-types}Types':
                reject(invalid, 'Invalid content types root')
            if roots['_rels/.rels'] != 'http://schemas.openxmlformats.org/package/2006/relationships}Relationships':
                reject(invalid, 'Invalid relationships root')
            if content_types.get('/word/document.xml') != MAIN_TYPE:
                reject(invalid, 'Not a DOCX main document')
            if len(relationships) != 1 or relationships[0][0] not in ('word/document.xml','/word/document.xml') or relationships[0][1] != 'Internal':
                reject(invalid, 'Invalid main document relationship')
            if roots['word/document.xml'] not in (
                'http://schemas.openxmlformats.org/wordprocessingml/2006/main}document',
                'http://purl.oclc.org/ooxml/wordprocessingml/main}document'):
                reject(invalid, 'Invalid Word document root')
    except ValidationError:
        raise
    except (zipfile.BadZipFile, EOFError, RuntimeError, NotImplementedError, ValueError, OSError, zlib.error):
        reject(invalid, 'Invalid or corrupt OOXML ZIP')

def check_repx(path):
    invalid = 'INVALID_REPX_STRUCTURE'
    metadata = {}
    def capture(name, attrs):
        if not metadata:
            metadata.update(root=name, serializer=attrs.get('SerializerVersion'), control=attrs.get('ControlType'))
    feed = xml_parser(invalid, capture)
    with path.open('rb') as source:
        while chunk := source.read(CHUNK):
            feed(chunk)
    root = feed(b'', True)
    if not root or local(root) != 'XtraReportsLayoutSerializer' or not (metadata.get('serializer') or metadata.get('control')):
        reject(invalid, 'Expected DevExpress report XML root')

def validate_template(path, ext, supplied_mime):
    mime = (supplied_mime or '').split(';', 1)[0].strip().lower()
    allowed = {'', 'application/octet-stream'}
    allowed |= {DOCX_MIME, 'application/zip', 'application/x-zip-compressed'} if ext == '.docx' else {REPX_MIME, 'text/xml'}
    if mime not in allowed:
        reject('INVALID_FILE_CONTENT', 'MIME does not match file extension')
    (check_docx if ext == '.docx' else check_repx)(path)
