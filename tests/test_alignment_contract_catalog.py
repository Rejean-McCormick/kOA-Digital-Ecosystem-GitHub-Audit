import json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from copy import deepcopy
from koa_audit import alignment_observatory as a

def fixture():
    h='a'*64; f={'repo':'demo/ik','path':'contracts/schema.json','expected_sha256':h,'actual_sha256':h,'status':'BYTES_MATCH_BASELINE'}
    return {'format':'koa.contract-observation.v1','classification':'PRIVATE','coverage':'PARTIAL','qualification':'NOT_EVALUATED','scope':'b'*64,'run_id':'20261201T120000Z-abcdef123456','as_of':'2026-12-01T12:00:00+00:00','linked_inventory_run':None,'catalog_sha256':'c'*64,'contracts':[{'id':'ik.schema:fixture','owner':'demo/ik','family':'INTERNAL_INTERACTION','version':'1.0','state':'OBSERVED','declared_sources':[],'declared_targets':[],'files':[f],'copies':[{**f,'repo':'demo/daat','of_path':f['path'],'pin_manifest':'contracts/SHA256SUMS.json','pin_sha256':h,'copy_status':'COPY_MATCHES_OWNER'}]}],'references':[],'historical_flows':[]}
class ContractTest(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.env=patch.dict(os.environ,{'LOCALAPPDATA':self.tmp.name});self.env.start();self.addCleanup(self.env.stop);self.p=Path(self.tmp.name)/'in.json';self.d=fixture()
    def put(self,d): self.p.write_text(json.dumps(d));return a.import_contracts(self.p)
    def test_roundtrip_and_history(self):
        self.assertEqual(self.put(self.d)['state'],'IMPORTED');self.assertEqual(self.put(self.d)['state'],'ALREADY_IMPORTED');self.assertEqual(len(a.contract_records(self.d['scope'])),1);self.assertIn('Catalogue contractuel C0',a.dashboard().read_text());page=(a.base()/'contract-views'/(self.d['scope']+'.html')).read_text();self.assertIn('COPY_MATCHES_OWNER',page);self.assertIn('Aucune qualification',page)
    def test_conflict_and_tampering(self):
        self.put(self.d);d=deepcopy(self.d);d['as_of']='2026-12-01T12:00:01+00:00';self.assertRaises(ValueError,self.put,d);p=next((a.base()/'contract-records'/d['scope']).glob('*.json'));r=json.loads(p.read_text());r['data']['as_of']=d['as_of'];p.write_text(json.dumps(r));self.assertRaises(ValueError,a.contract_records,d['scope'])
    def test_reject_extra_and_false_claim(self):
        for edit in (lambda d:d.update(qualification='QUALIFIED'),lambda d:d.update(secret='x'),lambda d:d['contracts'][0]['copies'][0].update(actual_sha256='b'*64),lambda d:d['contracts'][0]['files'][0].update(path='../../secret'),lambda d:d['contracts'][0]['copies'][0].update(copy_status='ALIGNED')):
            d=deepcopy(self.d);edit(d);self.assertRaises(ValueError,self.put,d)
    def test_historical_flows_remain_separate(self):
        self.d['historical_flows']=[{'boundary_key':'b'*20,'source':None,'target':'demo/ik','review':'APPROVED','required':True,'source_sha256':'d'*64}];self.put(self.d);page=(a.base()/'contract-views'/(self.d['scope']+'.html')).read_text();self.assertIn('Non résolue',page);self.assertIn('distincts des dépendances',page)
