"""Candidate A6 private alignment import, separate from ecosystem_diag campaigns.
No authentication, native execution, publication, network or maturity change.
"""
from __future__ import annotations
import argparse, hashlib, json, os, re, stat, sys
from pathlib import Path

RUN=re.compile(r'[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}\Z')
HEX=re.compile(r'[0-9a-f]{64}\Z')
MAX=100_000


def _keys(obj, names):
    if not isinstance(obj,dict) or set(obj)!=set(names.split()): raise ValueError('FIELD_SET_INVALID')


def validate(data):
    _keys(data,'format run_id inventory_sha256 report_sha256 coverage qualification classification counts')
    if data['format']!='koa.alignment.audit-candidate.v1' or not isinstance(data['run_id'],str) or not RUN.fullmatch(data['run_id']) or not all(isinstance(data[k],str) and HEX.fullmatch(data[k]) for k in ('inventory_sha256','report_sha256')) or (data['coverage'],data['qualification'],data['classification'])!=('PARTIAL','NOT_EVALUATED','PRIVATE'): raise ValueError('AUDIT_HEADER_INVALID')
    c=data['counts']; _keys(c,'repositories edges changed potential_impacts statuses'); _keys(c['statuses'],'ALIGNED REVALIDATE MISALIGNED BLOCKED UNKNOWN NOT_APPLICABLE')
    if any(type(v) is not int or not 0<=v<=1_000_000 for v in [c[k] for k in ('repositories','edges','changed','potential_impacts')]+list(c['statuses'].values())) or sum(c['statuses'].values())!=c['edges'] or c['statuses']['ALIGNED'] or max(c['changed'],c['potential_impacts'])>c['repositories']: raise ValueError('AUDIT_COUNTS_INVALID')
    return data


def _safe(path):
    path=Path(path).absolute()
    for p in (path,*path.parents):
        try: s=p.lstat()
        except FileNotFoundError: continue
        if stat.S_ISLNK(s.st_mode) or getattr(s,'st_file_attributes',0)&0x400: raise ValueError('LINK_REFUSED')
    return path


def _read(path):
    path=_safe(path)
    if not stat.S_ISREG(path.stat().st_mode): raise ValueError('NOT_REGULAR_FILE')
    with path.open('rb') as f: raw=f.read(MAX+1)
    if len(raw)>MAX: raise ValueError('SIZE_LIMIT')
    def unique(pairs):
        d={}
        for k,v in pairs:
            if k in d: raise ValueError('DUPLICATE_JSON_KEY')
            d[k]=v
        return d
    return json.loads(raw,object_pairs_hook=unique)


def private_store():
    base=Path(os.environ.get('LOCALAPPDATA') or Path.home()/'.local/share').absolute()
    store=_safe(base/'kOA-GitHub-Audit'/'alignment-candidates'/'records')
    repo=Path(__file__).resolve().parents[1]
    if store.resolve().is_relative_to(repo): raise ValueError('PRIVATE_STORAGE_INSIDE_REPOSITORY')
    return store


def _canonical(data): return (json.dumps(data,sort_keys=True,ensure_ascii=True,indent=2)+'\n').encode('utf-8')


def import_candidate(path):
    data=validate(_read(path)); base=private_store(); base.mkdir(parents=True,exist_ok=True)
    target=_safe(base/(data['run_id']+'.json')); raw=_canonical(data)
    # Atomic publication by exclusive hard link from a complete staged file. On
    # unsupported volumes refuse instead of overwriting or keeping a partial record.
    import tempfile
    fd,name=tempfile.mkstemp(prefix='.candidate-',dir=base); staging=Path(name)
    try:
        with os.fdopen(fd,'wb') as f: f.write(raw); f.flush(); os.fsync(f.fileno())
        try: os.link(staging,target)
        except FileExistsError:
            if _canonical(validate(_read(target)))!=raw: raise ValueError('RUN_ID_CONFLICT')
            return {'state':'ALREADY_IMPORTED','run_id':data['run_id'],'sha256':hashlib.sha256(raw).hexdigest()}
        return {'state':'IMPORTED_CANDIDATE','run_id':data['run_id'],'sha256':hashlib.sha256(raw).hexdigest()}
    finally: staging.unlink(missing_ok=True)


def status():
    base=private_store(); rows=[]
    if base.exists():
        for f in sorted(base.glob('*.json')):
            if not RUN.fullmatch(f.stem): continue
            data=validate(_read(f))
            if data['run_id']!=f.stem: raise ValueError('RUN_ID_CONFLICT')
            rows.append(data)
    return {'format':'koa_audit.alignment-candidates-status.v1','qualification':'NOT_EVALUATED','records':rows}


def main(argv=None):
    p=argparse.ArgumentParser(description='Offline private alignment candidates (not certification)'); sub=p.add_subparsers(dest='command',required=True); a=sub.add_parser('import'); a.add_argument('--input',required=True); sub.add_parser('status'); args=p.parse_args(argv)
    try: print(json.dumps(import_candidate(args.input) if args.command=='import' else status(),ensure_ascii=True,indent=2)); return 0
    except Exception as e: print('ALIGNMENT_IMPORT_ERROR: '+type(e).__name__+' '+(str(e) if isinstance(e,ValueError) and str(e).isupper() else ''),file=sys.stderr); return 2

if __name__=='__main__': sys.exit(main())
