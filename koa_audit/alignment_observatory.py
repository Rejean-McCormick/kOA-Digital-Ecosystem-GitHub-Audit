"""A9 private candidate observatory. Standalone importer; no network or public outputs."""
from __future__ import annotations
import argparse, hashlib, html, json, os, re, stat, tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

RUN=re.compile(r'[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}\Z')
HEX=re.compile(r'[0-9a-f]{64}\Z')
RID=re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z')
VER=re.compile(r'[A-Za-z0-9][A-Za-z0-9.+_!-]{0,127}\Z')
STATES=('NOT_APPLICABLE','UNKNOWN','REVALIDATE','BLOCKED','MISALIGNED')
MAX=8_000_000

def keys(obj,names):
    if not isinstance(obj,dict) or set(obj)!=set(names.split()): raise ValueError('FIELD_SET_INVALID')
def match(pattern,v): return isinstance(v,str) and bool(pattern.fullmatch(v))
def need(ok):
    if not ok: raise ValueError('PROJECTION_INVALID')
def validate(d):
    keys(d,'format scope run_id as_of reference_run_id inventory_sha256 report_sha256 classification qualification coverage repositories edges')
    need(d['format']=='koa.alignment.private-observatory.v2' and d['classification']=='PRIVATE' and d['qualification']=='NOT_EVALUATED' and d['coverage']=='PARTIAL')
    need(match(HEX,d['scope']) and match(RUN,d['run_id']) and (d['reference_run_id'] is None or match(RUN,d['reference_run_id'])) and all(match(HEX,d[k]) for k in ('inventory_sha256','report_sha256')))
    need(isinstance(d['as_of'],str) and len(d['as_of'])<=40 and datetime.fromisoformat(d['as_of'].replace('Z','+00:00')).tzinfo is not None)
    need(isinstance(d['repositories'],list) and len(d['repositories'])<=1000 and isinstance(d['edges'],list) and len(d['edges'])<=20000)
    ids=set()
    for r in d['repositories']:
        keys(r,'repo_id scope versions revision tracking_revision dirty coverage status changed impact candidate')
        need(match(RID,r['repo_id']) and len(r['repo_id'])<=200 and r['repo_id'] not in ids and r['scope'] in ('C0','COMPANION'))
        ids.add(r['repo_id']); need(r['status'] in STATES and r['dirty'] in ('CLEAN','DIRTY','UNKNOWN') and r['coverage'] in ('COMPLETE','PARTIAL','UNKNOWN','MISSING'))
        need(all(type(r[k]) is bool for k in ('changed','impact','candidate')) and isinstance(r['versions'],list) and len(r['versions'])<=1000)
        need(all(match(VER,v) for v in r['versions']) and r['versions']==sorted(set(r['versions'])))
        need(all(r[k] is None or match(re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z'),r[k]) for k in ('revision','tracking_revision')))
    edges=set()
    for e in d['edges']:
        keys(e,'consumer provider status count')
        need(e['consumer'] in ids and e['provider'] in ids and e['status'] in STATES and type(e['count']) is int and 0<e['count']<=100000)
        token=(e['consumer'],e['provider'],e['status']); need(token not in edges); edges.add(token)
    return d

def safe(path):
    p=Path(path).absolute()
    for q in (p,*p.parents):
        try: s=q.lstat()
        except FileNotFoundError: continue
        if stat.S_ISLNK(s.st_mode) or getattr(s,'st_file_attributes',0)&0x400: raise ValueError('LINK_REFUSED')
    return p

def read(path):
    p=safe(path); need(stat.S_ISREG(p.stat().st_mode))
    with p.open('rb') as f: b=f.read(MAX+1)
    need(len(b)<=MAX)
    def unique(pairs):
        d={}
        for k,v in pairs:
            if k in d: raise ValueError('DUPLICATE_KEY')
            d[k]=v
        return d
    return json.loads(b,object_pairs_hook=unique)

def canonical(d): return (json.dumps(d,sort_keys=True,ensure_ascii=True,indent=2)+'\n').encode()
def digest(d): return hashlib.sha256(canonical(d)).hexdigest()
def base():
    p=safe(Path(os.environ.get('LOCALAPPDATA') or Path.home()/'.local/share')/'kOA-GitHub-Audit'/'alignment-observatory')
    if p.resolve().is_relative_to(Path(__file__).resolve().parents[1]): raise ValueError('PRIVATE_STORAGE_INSIDE_REPOSITORY')
    return p

def atomic(path,raw,exclusive=False):
    path=safe(path); path.parent.mkdir(parents=True,exist_ok=True)
    fd,n=tempfile.mkstemp(prefix='.a9-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f: f.write(raw); f.flush(); os.fsync(f.fileno())
        if exclusive: os.link(n,path)
        else: os.replace(n,path)
    finally: Path(n).unlink(missing_ok=True)

def load_record(p):
    r=read(p); keys(r,'imported_at sha256 data'); d=validate(r['data']); need(r['sha256']==digest(d) and p.stem==d['run_id'] and p.parent.name==d['scope']); need(isinstance(r['imported_at'],str) and datetime.fromisoformat(r['imported_at']).tzinfo is not None); return r

def records(scope):
    need(match(HEX,scope)); folder=safe(base()/'records'/scope)
    if not folder.exists(): return []
    return sorted((load_record(p) for p in folder.glob('*.json') if match(RUN,p.stem)),key=lambda r:(datetime.fromisoformat(r['data']['as_of'].replace('Z','+00:00')),r['data']['run_id']),reverse=True)

LABEL={'UNKNOWN':'Inconnu','REVALIDATE':'À revalider','BLOCKED':'Bloqué','MISALIGNED':'À aligner','NOT_APPLICABLE':'Sans objet'}
CSS='body{font:15px system-ui;margin:24px;color:#173238;background:#f4f7f7}h1,h2{color:#103c3d}table{border-collapse:collapse;background:white;margin:12px 0}td,th{padding:6px 9px;border:1px solid #d2dcdc;text-align:left}th{background:#e0eaea} .UNKNOWN{background:#e5e7eb}.REVALIDATE{background:#fde6ad}.BLOCKED{background:#e8d6fa}.MISALIGNED{background:#f7cccc}.NOT_APPLICABLE{background:#f3f4f6}.scroll{overflow:auto;max-height:640px}.matrix td{text-align:center;min-width:24px}.matrix th{font-size:11px}.flag{color:#175ba0}small{color:#486269}a{color:#145f75} details{margin:12px 0}'
def esc(v): return html.escape(str(v),quote=True)
def page(title,body):
    return ('<!doctype html><html lang="fr"><meta charset="utf-8"><meta http-equiv="refresh" content="30"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'"><title>'+esc(title)+'</title><style>'+CSS+'</style><h1>'+esc(title)+'</h1><p>Privé, local · Couverture partielle · Aucune qualification · Actualisation toutes les 30 s</p>'+body+'</html>').encode('utf-8')
def table(headers,rows): return '<table><thead><tr>'+''.join('<th>'+esc(h)+'</th>' for h in headers)+'</tr></thead><tbody>'+''.join(rows)+'</tbody></table>'
def tr(vals): return '<tr>'+''.join('<td>'+esc(v)+'</td>' for v in vals)+'</tr>'
def render_scope(scope):
    rs=records(scope)
    if not rs: return
    latest=rs[0]; d=latest['data']; rows=d['repositories']; ids=[r['repo_id'] for r in rows]; counts=Counter(r['status'] for r in rows)
    ref=next((r['data'] for r in rs if r['data']['run_id']==d['reference_run_id']),None); old={r['repo_id']:r['versions'] for r in ref['repositories']} if ref else {}
    body='<p><a href="../index.html">Toutes les racines</a></p><p>Observation : '+esc(d['as_of'])+' · Import : '+esc(latest['imported_at'])+' · Référence : '+esc(d['reference_run_id'] or 'aucune')+'</p><p>'+esc(len(rows))+' dépôts · '+esc(' · '.join(LABEL[k]+' : '+str(counts[k]) for k in STATES))+'</p>'
    body+='<h2>Versions et alignement</h2>'+table(['Dépôt','Périmètre','Versions de référence','Versions locales déclarées','Révision locale','Suivi Git en cache','État local','Alignement','Évolution / impact'],['<tr><td>'+esc(r['repo_id'])+'</td><td>'+esc(r['scope'])+'</td><td>'+esc(', '.join(old.get(r['repo_id'],[])) or '—')+'</td><td>'+esc(', '.join(r['versions']) or '—')+'</td><td>'+esc(r['revision'] or '—')+'</td><td>'+esc(r['tracking_revision'] or '—')+'</td><td>'+esc(r['dirty']+' / '+r['coverage'])+'</td><td class="'+r['status']+'">'+esc(LABEL[r['status']])+'</td><td class="flag">'+esc(' · '.join(k for k,v in [('Modifié',r['changed']),('Impact potentiel',r['impact']),('Écart candidat',r['candidate'])] if v) or '—')+'</td></tr>' for r in rows])
    cells={}
    for e in d['edges']: cells.setdefault((e['consumer'],e['provider']),[]).append(e)
    body+='<h2>Matrice (ligne consommateur → colonne fournisseur)</h2><p>— : aucune dépendance recensée, pas une preuve d’absence. Les chiffres indiquent les relations observées.</p>'
    if len(ids)<=150:
        body+='<div class="scroll"><table class="matrix"><tr><th>Cons. / Four.</th>'+''.join('<th title="'+esc(r)+'">'+str(i+1)+'</th>' for i,r in enumerate(ids))+'</tr>'
        for i,c in enumerate(ids):
            body+='<tr><th>'+str(i+1)+' '+esc(c)+'</th>'
            for p in ids:
                es=cells.get((c,p),[]); worst=max((e['status'] for e in es),key=STATES.index,default=''); body+='<td class="'+worst+'" title="'+esc(' · '.join(LABEL[e['status']]+': '+str(e['count']) for e in es))+'">'+(str(sum(e['count'] for e in es)) if es else '—')+'</td>'
            body+='</tr>'
        body+='</table></div>'
    else: body+='<p>Matrice limitée à 150 dépôts; utiliser la liste des relations.</p>'
    body+='<details><summary>Relations détaillées</summary>'+table(['Consommateur','Fournisseur','Statut','Nombre'],[tr([e['consumer'],e['provider'],LABEL[e['status']],e['count']]) for e in d['edges']])+'</details><h2>Historique (20 dernières observations)</h2>'
    for r in rs[:20]:
        x=r['data']; body+='<details><summary>'+esc(x['run_id']+' · '+x['as_of'])+'</summary>'+table(['Dépôt','Versions','Statut','Modifié','Impact'],[tr([v['repo_id'],', '.join(v['versions']) or '—',LABEL[v['status']],v['changed'],v['impact']]) for v in x['repositories']])+'</details>'
    atomic(base()/'views'/(scope+'.html'),page('kOA — Observatoire des versions',body))

def dashboard():
    b=base(); folder=safe(b/'records'); links=[]
    if folder.exists():
        for p in sorted(folder.iterdir()):
            if not match(HEX,p.name): continue
            rs=records(p.name)
            if rs:
                render_scope(p.name); links.append('<li><a href="views/'+p.name+'.html">Racine '+p.name[:12]+'</a> · '+esc(len(rs))+' observations · '+esc(rs[0]['data']['as_of'])+'</li>')
    target=b/'index.html'; atomic(target,page('kOA — Observatoire privé','<ul>'+''.join(links)+'</ul>' if links else '<p>Aucune observation importée. Activer le pont A9 dans kOADiag puis observer.</p>')); return target

def import_projection(path):
    d=validate(read(path)); target=base()/'records'/d['scope']/(d['run_id']+'.json'); h=digest(d); record={'imported_at':datetime.now(timezone.utc).isoformat(),'sha256':h,'data':d}
    try: atomic(target,canonical(record),True); state='IMPORTED'
    except FileExistsError:
        if load_record(target)['sha256']!=h: raise ValueError('RUN_ID_CONFLICT')
        state='ALREADY_IMPORTED'
    dashboard(); return {'state':state,'run_id':d['run_id'],'sha256':h}

def main():
    p=argparse.ArgumentParser(); s=p.add_subparsers(dest='cmd',required=True); i=s.add_parser('import'); i.add_argument('--input',required=True); s.add_parser('dashboard'); a=p.parse_args()
    try: print(json.dumps(import_projection(a.input) if a.cmd=='import' else {'dashboard':str(dashboard())})); return 0
    except Exception as e: print(type(e).__name__+': '+(str(e) if isinstance(e,ValueError) else 'A9_ERROR')); return 2
if __name__=='__main__': raise SystemExit(main())
