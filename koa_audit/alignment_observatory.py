"""A9 private candidate observatory. Standalone importer; no network or public outputs."""
from __future__ import annotations
import argparse, base64, hashlib, html, json, os, re, stat, tempfile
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
CSS += '.scroll thead th,.matrix tr:first-child th{position:sticky;top:0;z-index:2}.matrix tr th:first-child{position:sticky;left:0;z-index:1;white-space:nowrap}.matrix tr:first-child th:first-child{z-index:3} .tools{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin:12px 0} input,select,button{font:inherit;padding:5px} [hidden]{display:none!important} .tiles{display:flex;gap:12px;flex-wrap:wrap}.tiles span{background:white;border:1px solid #d2dcdc;padding:10px} .relations{max-height:420px;overflow:auto} .mono{font-family:monospace} .history{max-height:480px;overflow:auto} .matrix .dim{opacity:.28} .graph{display:grid;grid-template-columns:1fr minmax(110px,0.7fr) 1fr;gap:12px;align-items:center;background:white;padding:12px;border:1px solid #d2dcdc} .graph div{min-width:0;overflow-wrap:anywhere} .graph p{padding:6px;margin:4px;background:#f0f4f4} .graph h3{font-size:14px;margin:0 0 6px} .graph-center{text-align:center;font-weight:bold} .graph-center p{background:#e0eaea}'
SCRIPT = r"""(()=>{
const q=document.getElementById('query'), state=document.getElementById('state'), focus=document.getElementById('focus'), pause=document.getElementById('pause');
if(!q)return;
const items=[...document.querySelectorAll('[data-repo]')], rels=[...document.querySelectorAll('[data-consumer]')];
const apply=()=>{const v=q.value.trim().toLowerCase(), s=state.value, f=focus.value; let n=0;
for(const r of items){const ok=(!v||r.textContent.toLowerCase().includes(v))&&(!s||r.dataset.status===s)&&(!f||r.dataset.repo===f);r.hidden=!ok;if(ok)n++;}
for(const r of rels){r.hidden=!!((v&&!r.textContent.toLowerCase().includes(v))||(s&&r.dataset.status!==s)||(f&&r.dataset.consumer!==f&&r.dataset.provider!==f));}
document.getElementById('visible').textContent=n+' dépôt(s) affiché(s)';
const selected=new Set(items.filter(r=>!r.hidden).map(r=>r.dataset.repo));
const neighborhood=new Set(selected);if(f||v||s)for(const r of rels){if(selected.has(r.dataset.consumer)||selected.has(r.dataset.provider)){neighborhood.add(r.dataset.consumer);neighborhood.add(r.dataset.provider);}}
for(const r of document.querySelectorAll('[data-matrix-row]'))r.hidden=!neighborhood.has(r.dataset.matrixRow);
for(const c of document.querySelectorAll('[data-matrix-col]'))c.hidden=!neighborhood.has(c.dataset.matrixCol);
for(const c of document.querySelectorAll('[data-edge-states]'))c.classList.toggle('dim',!!s&&!c.dataset.edgeStates.split(' ').includes(s));
const inc=document.getElementById('incoming'),out=document.getElementById('outgoing'),center=document.getElementById('graph-focus');inc.replaceChildren();out.replaceChildren();center.textContent=f||'Choisir un dépôt dans le focus';
const add=(parent,label)=>{const p=document.createElement('p');p.textContent=label;parent.append(p);};
if(f){for(const r of rels){if(r.hidden)continue;const label=r.cells[2].textContent+' · '+r.cells[3].textContent;if(r.dataset.provider===f)add(inc,r.dataset.consumer+' → ('+label+')');if(r.dataset.consumer===f)add(out,'→ '+r.dataset.provider+' ('+label+')');}if(!inc.children.length)add(inc,'Aucun arc affiché');if(!out.children.length)add(out,'Aucun arc affiché');}
};
for(const el of [q,state,focus])el.addEventListener('input',apply);apply();
const before=document.getElementById('before'),after=document.getElementById('after'),out=document.getElementById('compare-result');
const compare=()=>{out.replaceChildren();const a=document.getElementById(before.value),b=document.getElementById(after.value);if(!a||!b)return;
const map=t=>new Map([...t.querySelectorAll('tbody tr')].map(r=>[r.cells[0].textContent,[...r.cells].slice(1).map(c=>c.textContent)]));const x=map(a),y=map(b);let n=0;
for(const k of [...new Set([...x.keys(),...y.keys()])].sort()){const u=x.get(k),v=y.get(k);if(JSON.stringify(u)===JSON.stringify(v))continue;const tr=document.createElement('tr');for(const val of [k,u?u.join(' · '):'Absent',v?v.join(' · '):'Absent']){const td=document.createElement('td');td.textContent=val;tr.append(td);}out.append(tr);n++;}
document.getElementById('compare-count').textContent=n+' différence(s) dans les valeurs affichées (version, révision, statut, indicateurs).';};
before.addEventListener('change',compare);after.addEventListener('change',compare);compare();
setInterval(()=>{if(!pause.checked&&!q.value&&!state.value&&!focus.value&&before.selectedIndex===Math.min(1,before.options.length-1)&&after.selectedIndex===0&&!document.querySelector('details[open]'))location.reload();},30000);
})();"""
SCRIPT_HASH=base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()
def esc(v): return html.escape(str(v),quote=True)
def page(title,body,interactive=False):
    refresh='' if interactive else '<meta http-equiv="refresh" content="30">'
    csp="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; script-src 'sha256-"+SCRIPT_HASH+"'"
    return ('<!doctype html><html lang="fr"><meta charset="utf-8">'+refresh+'<meta http-equiv="Content-Security-Policy" content="'+esc(csp)+'"><title>'+esc(title)+'</title><style>'+CSS+'</style><h1>'+esc(title)+'</h1><p>Privé, local · Couverture partielle · Aucune qualification · Actualisation toutes les 30 s (hors consultation filtrée)</p>'+body+('<script>'+SCRIPT+'</script>' if interactive else '')+'</html>').encode('utf-8')
def table(headers,rows): return '<table><thead><tr>'+''.join('<th>'+esc(h)+'</th>' for h in headers)+'</tr></thead><tbody>'+''.join(rows)+'</tbody></table>'
def tr(vals): return '<tr>'+''.join('<td>'+esc(v)+'</td>' for v in vals)+'</tr>'
def render_scope(scope):
    rs=records(scope)
    if not rs: return
    latest=rs[0]; d=latest['data']; rows=d['repositories']; ids=[r['repo_id'] for r in rows]; counts=Counter(r['status'] for r in rows)
    ref=next((r['data'] for r in rs if r['data']['run_id']==d['reference_run_id']),None); old={r['repo_id']:r['versions'] for r in ref['repositories']} if ref else {}
    body='<p><a href="../index.html">Toutes les racines</a></p><p>Observation : '+esc(d['as_of'])+' · Import : '+esc(latest['imported_at'])+' · Référence : '+esc(d['reference_run_id'] or 'aucune')+'</p><p>'+esc(len(rows))+' dépôts · '+esc(' · '.join(LABEL[k]+' : '+str(counts[k]) for k in STATES))+'</p>'
    body+='<div class="tiles">'+''.join('<span>'+esc(label)+': <strong>'+str(value)+'</strong></span>' for label,value in [('Versions recensées',sum(bool(r['versions']) for r in rows)),('Sans version recensée',sum(not r['versions'] for r in rows)),('Modifiés',sum(r['changed'] for r in rows)),('Impacts potentiels',sum(r['impact'] for r in rows)),('Paires de dépendances',len({(e['consumer'],e['provider']) for e in d['edges']}))])+'</div>'
    body+='<div class="tools"><label>Recherche <input id="query" type="search"></label><label>Statut <select id="state"><option value="">Tous</option>'+''.join('<option value="'+k+'">'+esc(LABEL[k])+'</option>' for k in STATES)+'</select></label><label>Focus dépôt <select id="focus"><option value="">Tous</option>'+''.join('<option value="'+esc(r)+'">'+esc(r)+'</option>' for r in ids)+'</select></label><label><input id="pause" type="checkbox"> Suspendre actualisation</label><span id="visible"></span></div><p>La matrice filtre les dépôts correspondants et leurs voisins; les statuts non sélectionnés sont atténués. Les tirets restent des relations non recensées.</p>'
    body+='<h2>Versions et alignement</h2><div class="scroll">'+table(['Dépôt','Périmètre','Versions de référence','Versions locales déclarées','Révision locale','Suivi Git en cache','État local','Alignement','Évolution / impact'],['<tr data-repo="'+esc(r['repo_id'])+'" data-status="'+r['status']+'"><td>'+esc(r['repo_id'])+'</td><td>'+esc(r['scope'])+'</td><td>'+esc(', '.join(old.get(r['repo_id'],[])) or '—')+'</td><td>'+esc(', '.join(r['versions']) or '—')+'</td><td>'+esc(r['revision'] or '—')+'</td><td>'+esc(r['tracking_revision'] or '—')+'</td><td>'+esc(r['dirty']+' / '+r['coverage'])+'</td><td class="'+r['status']+'">'+esc(LABEL[r['status']])+'</td><td class="flag">'+esc(' · '.join(k for k,v in [('Modifié',r['changed']),('Impact potentiel',r['impact']),('Écart candidat',r['candidate'])] if v) or '—')+'</td></tr>' for r in rows])+'</div>'
    cells={}
    for e in d['edges']: cells.setdefault((e['consumer'],e['provider']),[]).append(e)
    body+='<h2>Matrice (ligne consommateur → colonne fournisseur)</h2><p>— : aucune dépendance recensée, pas une preuve d’absence. Les chiffres indiquent les relations observées.</p>'
    if len(ids)<=150:
        body+='<div class="scroll"><table class="matrix"><tr><th>Cons. / Four.</th>'+''.join('<th data-matrix-col="'+esc(r)+'" title="'+esc(r)+'">'+str(i+1)+'</th>' for i,r in enumerate(ids))+'</tr>'
        for i,c in enumerate(ids):
            body+='<tr data-matrix-row="'+esc(c)+'"><th>'+str(i+1)+' '+esc(c)+'</th>'
            for p in ids:
                es=cells.get((c,p),[]); worst=max((e['status'] for e in es),key=STATES.index,default=''); body+='<td data-matrix-col="'+esc(p)+'" data-edge-states="'+esc(' '.join(e['status'] for e in es))+'" class="'+worst+'" title="'+esc(' · '.join(LABEL[e['status']]+': '+str(e['count']) for e in es))+'">'+(str(sum(e['count'] for e in es)) if es else '—')+'</td>'
            body+='</tr>'
        body+='</table></div>'
    else: body+='<p>Matrice limitée à 150 dépôts; utiliser la liste des relations.</p>'
    body+='<h2>Graphe local — focus</h2><div class="graph"><div><h3>Consommateurs (entrants)</h3><div id="incoming"></div></div><div class="graph-center"><p id="graph-focus">Choisir un dépôt</p></div><div><h3>Fournisseurs (sortants)</h3><div id="outgoing"></div></div></div><h2>Relations détaillées</h2><p>Arcs du graphe : consommateur → fournisseur. Déclarations agrégées, pas des preuves. Utiliser le focus pour les relations entrantes et sortantes.</p><div class="relations">'+table(['Consommateur','Fournisseur','Statut','Nombre'],['<tr data-consumer="'+esc(e['consumer'])+'" data-provider="'+esc(e['provider'])+'" data-status="'+e['status']+'"><td>'+esc(e['consumer'])+'</td><td>'+esc(e['provider'])+'</td><td class="'+e['status']+'">'+esc(LABEL[e['status']])+'</td><td>'+str(e['count'])+'</td></tr>' for e in d['edges']])+'</div>'
    if not d['edges']: body+='<p>Aucune relation recensée dans cette observation.</p>'
    recent=rs[:20]
    body+='<h2>Comparer deux observations</h2><div class="tools">'
    for key,label,index in [('before','Avant',min(1,len(recent)-1)),('after','Après',0)]:
        body+='<label>'+label+' <select id="'+key+'">'+''.join('<option value="hist-'+str(i)+'"'+(' selected' if i==index else '')+'>'+esc(r['data']['as_of'])+'</option>' for i,r in enumerate(recent))+'</select></label>'
    body+='</div><p id="compare-count"></p><table><thead><tr><th>Dépôt</th><th>Avant</th><th>Après</th></tr></thead><tbody id="compare-result"></tbody></table><h2>Historique (20 dernières observations)</h2>'
    for i,r in enumerate(recent):
        x=r['data']; body+='<details><summary>'+esc(x['run_id']+' · '+x['as_of'])+'</summary><div class="history" id="hist-'+str(i)+'">'+table(['Dépôt','Versions','Révision','Statut','Modifié','Impact'],[tr([v['repo_id'],', '.join(v['versions']) or '—',v['revision'] or '—',LABEL[v['status']],v['changed'],v['impact']]) for v in x['repositories']])+'</div></details>'
    atomic(base()/'views'/(scope+'.html'),page('kOA — Observatoire des versions',body,interactive=True))

def dashboard():
    b=base(); folder=safe(b/'records'); links=[]
    if folder.exists():
        for p in sorted(folder.iterdir()):
            if not match(HEX,p.name): continue
            rs=records(p.name)
            if rs:
                render_scope(p.name); links.append('<li><a href="views/'+p.name+'.html">Racine '+p.name[:12]+'</a> · '+esc(len(rs))+' observations · '+esc(rs[0]['data']['as_of'])+'</li>')
    contract_folder=safe(b/'contract-records')
    if contract_folder.exists():
        for p in sorted(contract_folder.iterdir()):
            if match(HEX,p.name) and contract_render(p.name):links.append('<li><a href="contract-views/'+p.name+'.html">Catalogue contractuel C0 (A11) — '+p.name[:12]+'</a></li>')
    target=b/'index.html'; atomic(target,page('kOA — Observatoire privé','<ul>'+''.join(links)+'</ul>' if links else '<p>Aucune observation importée. Activer le pont A9 dans kOADiag puis observer.</p>')); return target

def import_projection(path):
    d=validate(read(path)); target=base()/'records'/d['scope']/(d['run_id']+'.json'); h=digest(d); record={'imported_at':datetime.now(timezone.utc).isoformat(),'sha256':h,'data':d}
    try: atomic(target,canonical(record),True); state='IMPORTED'
    except FileExistsError:
        if load_record(target)['sha256']!=h: raise ValueError('RUN_ID_CONFLICT')
        state='ALREADY_IMPORTED'
    dashboard(); return {'state':state,'run_id':d['run_id'],'sha256':h}

# A11 is deliberately a separate dataset and never rewrites v2 observations.
CONTRACT_ID=re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,249}\Z')
CONTRACT_FAMILIES={'INTERNAL_INTERACTION','EXTERNAL_INTEGRATION','UPSTREAM_PIN','GOVERNANCE_REFERENCE','DOMAIN_SEMANTIC','PLATFORM'}
CONTRACT_STATES={'INDEXED','NOT_IN_ACTIVE_INDEX','OBSERVED','LOCAL_DRAFT_OR_PROTOTYPE','DOCUMENTARY_REFERENCE'}

def contract_path(v):
    return match(CONTRACT_ID,v) and ':' not in v and all(p not in ('','.','..') for p in v.split('/'))

def contract_file(f,copy=False):
    keys(f,'repo path expected_sha256 actual_sha256 status'+(' of_path pin_manifest pin_sha256 copy_status' if copy else ''))
    need(match(RID,f['repo']) and contract_path(f['path']) and match(HEX,f['expected_sha256']) and (f['actual_sha256'] is None or match(HEX,f['actual_sha256'])))
    expected='UNAVAILABLE' if f['actual_sha256'] is None else 'BYTES_MATCH_BASELINE' if f['actual_sha256']==f['expected_sha256'] else 'BYTES_CHANGED'
    need(f['status']==expected)
    if copy:
        need(contract_path(f['of_path']) and (f['pin_manifest'] is None or contract_path(f['pin_manifest'])) and (f['pin_sha256'] is None or match(HEX,f['pin_sha256'])))
        need(f['pin_manifest'] is not None or f['pin_sha256'] is None)

def validate_contracts(d):
    keys(d,'format classification coverage qualification scope run_id as_of linked_inventory_run catalog_sha256 contracts references historical_flows')
    need(d['format']=='koa.contract-observation.v1' and d['classification']=='PRIVATE' and d['coverage']=='PARTIAL' and d['qualification']=='NOT_EVALUATED')
    need(match(HEX,d['scope']) and match(RUN,d['run_id']) and match(HEX,d['catalog_sha256']) and (d['linked_inventory_run'] is None or match(RUN,d['linked_inventory_run'])))
    need(isinstance(d['as_of'],str) and len(d['as_of'])<=40 and datetime.fromisoformat(d['as_of']).tzinfo is not None)
    need(isinstance(d['contracts'],list) and 0<len(d['contracts'])<=2000 and isinstance(d['references'],list) and len(d['references'])<=200)
    ids=set(); physical=set()
    for c in d['contracts']:
        keys(c,'id owner family version state declared_sources declared_targets files copies')
        need(match(CONTRACT_ID,c['id']) and c['id'] not in ids and match(RID,c['owner']) and c['family'] in CONTRACT_FAMILIES and c['state'] in CONTRACT_STATES and (c['version'] is None or match(CONTRACT_ID,c['version'])))
        ids.add(c['id'])
        for k in ('declared_sources','declared_targets'):need(isinstance(c[k],list) and len(c[k])<=100 and all(match(CONTRACT_ID,v) for v in c[k]))
        need(isinstance(c['files'],list) and 0<len(c['files'])<=100 and isinstance(c['copies'],list) and len(c['copies'])<=200)
        own={}
        for f in c['files']:
            contract_file(f);key=(f['repo'],f['path'].casefold());need(f['repo']==c['owner'] and key not in physical);physical.add(key);own[f['path']]=f
        for f in c['copies']:
            contract_file(f,True);key=(f['repo'],f['path'].casefold());need(key not in physical and f['of_path'] in own);physical.add(key);owner=own[f['of_path']];need(f['expected_sha256']==owner['expected_sha256'])
            a,b,p=f['actual_sha256'],owner['actual_sha256'],f['pin_sha256']
            state='UNAVAILABLE' if not a or not b or (f['pin_manifest'] and not p) else 'PIN_DIFFERS' if p and (p!=a or p!=b) else 'COPY_DIFFERS' if a!=b else 'COPY_MATCHES_OWNER'
            need(state==f['copy_status'])
    for f in d['references']:contract_file(f)
    need(isinstance(d['historical_flows'],list) and len(d['historical_flows'])<=10000)
    flow_ids=set()
    for f in d['historical_flows']:
        keys(f,'boundary_key source target review required source_sha256')
        need(match(re.compile(r'[a-f0-9]{20}\Z'),f['boundary_key']) and f['boundary_key'] not in flow_ids and match(HEX,f['source_sha256']))
        flow_ids.add(f['boundary_key'])
        need(all(f[k] is None or match(RID,f[k]) for k in ('source','target')) and f['review'] in ('APPROVED','UNREVIEWED','REJECTED','DEFERRED') and (f['required'] is None or type(f['required']) is bool) and (f['review']=='APPROVED' or f['required'] is None))
    return d

def contract_records(scope):
    need(match(HEX,scope));folder=safe(base()/'contract-records'/scope)
    if not folder.exists():return []
    rows=[]
    for p in folder.glob('*.json'):
        if not match(RUN,p.stem):continue
        r=read(p);keys(r,'imported_at sha256 data');d=validate_contracts(r['data']);need(r['sha256']==digest(d) and p.stem==d['run_id'] and d['scope']==scope);need(datetime.fromisoformat(r['imported_at']).tzinfo is not None);rows.append(r)
    return sorted(rows,key=lambda r:(datetime.fromisoformat(r['data']['as_of']),r['data']['run_id']),reverse=True)

def contract_render(scope):
    history=contract_records(scope)
    if not history:return None
    d=history[0]['data']; cs=d['contracts']; copies=Counter(f['copy_status'] for c in cs for f in c['copies']); files=Counter(f['status'] for c in cs for f in c['files']); families=Counter(c['family'] for c in cs)
    body='<p><a href="../index.html">Retour aux observations</a></p><p>Privé, local · Couverture partielle · Aucune qualification · Références de catalogue, pas de validation métier.</p>'
    body+='<p>Observation contractuelle : '+esc(d['as_of'])+' · Contexte inventaire : '+esc(d['linked_inventory_run'] or '—')+' · '+str(len(cs))+' entrées</p>'
    body+=table(['Famille','Entrées'],[tr([k,v]) for k,v in sorted(families.items())])+table(['Constat sur les octets','Fichiers'],[tr([k,v]) for k,v in sorted(files.items())])+table(['Constat sur les copies','Copies'],[tr([k,v]) for k,v in sorted(copies.items())])
    for family in sorted(families):
        body+='<h2>'+esc(family)+'</h2>'
        for c in (r for r in cs if r['family']==family):
            body+='<details><summary>'+esc(c['id']+' · '+c['state']+' · '+str(len(c['copies']))+' copie(s)')+'</summary><p>Autorité / dépôt de référence : '+esc(c['owner'])+' · Version : '+esc(c['version'] or 'Non déclarée')+'</p>'
            body+='<p>Systèmes déclarés (sens du flux, pas de dépendance déduite) : '+esc(', '.join(c['declared_sources']) or '—')+' → '+esc(', '.join(c['declared_targets']) or '—')+'</p>'
            body+=table(['Référence','État des octets','SHA actuel'],[tr([f['path'],f['status'],f['actual_sha256'] or '—']) for f in c['files']])
            if c['copies']:body+=table(['Copie','Artefact canonique','Constat','SHA actuel'],[tr([f['repo']+':'+f['path'],f['of_path'],f['copy_status'],f['actual_sha256'] or '—']) for f in c['copies']])
            body+='</details>'
    body+='<h2>Références C0 et catalogues propriétaires</h2>'+table(['Dépôt','Référence','État'],[tr([f['repo'],f['path'],f['status']]) for f in d['references']])
    flows=d['historical_flows']; counts=Counter(f['review'] for f in flows)
    body+='<h2>Flux historiques — distincts des dépendances</h2><p>Décisions historiques, non requalifiées. Les identités non résolues restent inconnues.</p>'+table(['Revue historique','Nombre'],[tr([k,v]) for k,v in sorted(counts.items())])
    body+=table(['Source','Destination','Revue historique','Obligatoire','Identifiant'],[tr([f['source'] or 'Non résolue',f['target'] or 'Non résolue',f['review'],f['required'],f['boundary_key']]) for f in flows])
    body+='<h2>Historique contractuel (20 dernières observations)</h2>'+table(['Observation','Contexte inventaire','Fichiers modifiés','Copies à revoir'],[tr([r['data']['as_of'],r['data']['linked_inventory_run'] or '—',sum(f['status']!='BYTES_MATCH_BASELINE' for c in r['data']['contracts'] for f in c['files']),sum(f['copy_status']!='COPY_MATCHES_OWNER' for c in r['data']['contracts'] for f in c['copies'])]) for r in history[:20]])
    target=base()/'contract-views'/(scope+'.html');atomic(target,page('kOA — Catalogue contractuel C0',body));return target

def import_contracts(path):
    d=validate_contracts(read(path));target=base()/'contract-records'/d['scope']/(d['run_id']+'.json');h=digest(d);record={'imported_at':datetime.now(timezone.utc).isoformat(),'sha256':h,'data':d}
    try:atomic(target,canonical(record),True);state='IMPORTED'
    except FileExistsError:
        old=next((r for r in contract_records(d['scope']) if r['data']['run_id']==d['run_id']),None)
        if not old or old['sha256']!=h:raise ValueError('CONTRACT_RUN_ID_CONFLICT')
        state='ALREADY_IMPORTED'
    dashboard();return {'state':state,'run_id':d['run_id'],'sha256':h}


def main():
    p=argparse.ArgumentParser(); s=p.add_subparsers(dest='cmd',required=True); i=s.add_parser('import'); i.add_argument('--input',required=True); s.add_parser('dashboard'); ci=s.add_parser('contracts-import');ci.add_argument('--input',required=True); a=p.parse_args()
    try: print(json.dumps(import_projection(a.input) if a.cmd=='import' else import_contracts(a.input) if a.cmd=='contracts-import' else {'dashboard':str(dashboard())})); return 0
    except Exception as e: print(type(e).__name__+': '+(str(e) if isinstance(e,ValueError) else 'A9_ERROR')); return 2
if __name__=='__main__': raise SystemExit(main())
