"""Local extraction helpers from the v0.1 prototype, restricted to the tested PDF layout."""
import re, unicodedata
import fitz

PAT=re.compile(r'^\d+-\d+-\d+(?:-\d+)*\s+\S')

def headings(p):
    for b in p.get_text('dict',flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']:
        for l in b.get('lines',[]):
            spans=[s for s in l['spans'] if s['text'].strip()]
            s=''.join(x['text'] for x in l['spans']).strip()
            if spans and PAT.match(s) and all('Bold' in sp['font'] and 11.5<=sp['size']<=12.5 for sp in spans):
                yield (p.number+1, l['bbox'][1], s.split()[0],s)

def norm(s):
    s=unicodedata.normalize('NFKC',s).lower().replace('익스펜션','익스팬션')
    return ''.join(c for c in s if c.isalnum())

def index(doc, db, digest, first_page=58):
    db.executescript('CREATE TABLE IF NOT EXISTS metadata (hash TEXT PRIMARY KEY); CREATE TABLE IF NOT EXISTS pages (page INTEGER PRIMARY KEY, text TEXT); CREATE TABLE IF NOT EXISTS headings (page INTEGER, y REAL, code TEXT, title TEXT);')
    old=db.execute('SELECT hash FROM metadata').fetchone()
    if old and old[0]==digest and db.execute('SELECT COUNT(*) FROM pages').fetchone()[0]==len(doc): return
    with db:
        for t in ['metadata','pages','headings']: db.execute('DELETE FROM '+t)
        db.executemany('INSERT INTO pages VALUES (?,?)',((p.number+1,p.get_text(sort=True)) for p in doc))
        db.executemany('INSERT INTO headings VALUES (?,?,?,?)',(h for p in doc if p.number>=first_page for h in headings(p)))
        db.execute('INSERT INTO metadata VALUES (?)',(digest,))

def search(db, query):
    # A deliberately simple baseline, no semantic AI. Search terms are user-entered.
    words=[norm(x) for x in query.split() if norm(x)]
    rows=db.execute('SELECT page,y,code,title FROM headings').fetchall()
    out=[]
    for page,y,code,title in rows:
        n=norm(title)
        score=sum(len(w)**2 for w in words if w in n)
        if score: out.append((score,page,code,title))
    return sorted(out,key=lambda x:(-x[0],x[1]))[:5]

def section(doc,db,page,code):
    rows=db.execute('SELECT page,y,code,title FROM headings ORDER BY page,y').fetchall()
    i=next(i for i,r in enumerate(rows) if r[0]==page and r[2]==code)
    p0,y0,_,title=rows[i]; p1,y1=rows[i+1][:2] if i+1<len(rows) else (len(doc),doc[-1].rect.height)
    texts=[]; tables=[]
    for n in range(p0,p1+1):
        p=doc[n-1]
        rect=fitz.Rect(0,max(0,y0-1) if n==p0 else 0,p.rect.width,max(0,y1-1) if n==p1 else p.rect.height)
        if rect.height<1: continue
        text=p.get_text(sort=True,clip=rect).strip()
        texts.append({'pdf_page':n,'text':text})
        for t in p.find_tables().tables:
            if t.bbox[1]>=rect.y0-1 and t.bbox[3]<=rect.y1+1:
                tables.append({'pdf_page':n,'bbox':list(t.bbox),'cells':t.extract()})
    return {'code':code,'title':title,'start_page':page,'pages':texts,'tables':tables}

