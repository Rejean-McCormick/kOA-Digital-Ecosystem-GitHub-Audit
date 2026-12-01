import json, tempfile, os, unittest
from pathlib import Path
from unittest.mock import patch
from copy import deepcopy
from koa_audit import alignment_observatory as obs

def fixture():
    def row(r): return {'repo_id':r,'scope':'C0','versions':['1.0.0'],'revision':'a'*40,'tracking_revision':None,'dirty':'CLEAN','coverage':'PARTIAL','status':'UNKNOWN','changed':False,'impact':False,'candidate':False}
    return {'format':'koa.alignment.private-observatory.v2','scope':'a'*64,'run_id':'20261130T200000Z-abcdef123456','as_of':'2026-11-30T20:00:00+00:00','reference_run_id':None,'inventory_sha256':'b'*64,'report_sha256':'c'*64,'classification':'PRIVATE','qualification':'NOT_EVALUATED','coverage':'PARTIAL','repositories':[row('demo/a'),row('demo/b')],'edges':[{'consumer':'demo/b','provider':'demo/a','status':'UNKNOWN','count':1}]}
class ObservatoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.env=patch.dict(os.environ,{'LOCALAPPDATA':self.tmp.name}); self.env.start(); self.addCleanup(self.env.stop); self.input=Path(self.tmp.name)/'input.json'; self.data=fixture()
    def put(self,d=None): self.input.write_text(json.dumps(d or self.data)); return obs.import_projection(self.input)
    def test_roundtrip(self):
        self.assertEqual(self.put()['state'],'IMPORTED'); self.assertEqual(self.put()['state'],'ALREADY_IMPORTED'); self.assertEqual(len(obs.records(self.data['scope'])),1); page=(obs.base()/'views'/(self.data['scope']+'.html')).read_text(); self.assertIn('demo/b',page); self.assertIn('1.0.0',page); self.assertIn('Matrice',page); self.assertIn('Aucune qualification',page); self.assertIn('default-src',page); self.assertTrue((obs.base()/'index.html').exists())
    def test_conflict(self):
        self.put(); self.data['repositories'][0]['versions']=['2.0.0']; self.assertRaisesRegex(ValueError,'CONFLICT',self.put)
    def test_reject_private_fields_green_invalid_edge(self):
        for change in (lambda d:d.update(path='secret'),lambda d:d['repositories'][0].update(status='ALIGNED'),lambda d:d['repositories'][0].update(versions=['https://secret.invalid']),lambda d:d['edges'][0].update(provider='demo/missing'),lambda d:d['edges'][0].update(count=True)):
            d=deepcopy(self.data); change(d); self.assertRaises(ValueError,self.put,d)
    def test_tamper(self):
        self.put(); f=next((obs.base()/'records'/self.data['scope']).glob('*.json')); r=json.loads(f.read_text()); r['data']['repositories'][0]['versions']=['2.0.0']; f.write_text(json.dumps(r)); self.assertRaises(ValueError,obs.records,self.data['scope'])
    def test_scope_and_history(self):
        self.put(); d=deepcopy(self.data); d['scope']='d'*64; self.put(d); self.assertEqual(len(obs.records(d['scope'])),1); self.assertEqual(len(obs.records(self.data['scope'])),1); d['run_id']='20261130T210000Z-abcdef123456'; d['as_of']='2026-11-30T21:00:00+00:00'; self.put(d); self.assertEqual(len(obs.records(d['scope'])),2); self.assertIn(d['run_id'],(obs.base()/'views'/(d['scope']+'.html')).read_text())
    def test_empty_dashboard(self): self.assertIn('Aucune observation',obs.dashboard().read_text())
