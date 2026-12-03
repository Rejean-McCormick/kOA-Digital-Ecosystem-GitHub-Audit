import json,os,tempfile,unittest
from pathlib import Path
from copy import deepcopy
from unittest.mock import patch
from koa_audit import alignment_observatory as a

class DiscoveryAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.env=patch.dict(os.environ,{'LOCALAPPDATA':self.tmp.name});self.env.start();self.addCleanup(self.env.stop);self.path=Path(self.tmp.name)/'incoming.json'
        self.d={'format':'koa.contract-discovery.v1','classification':'PRIVATE','coverage':'PARTIAL','qualification':'NOT_EVALUATED','scope':'a'*64,'run_id':'20261202T120000Z-abcdef123456','as_of':'2026-12-02T12:00:00+00:00','linked_inventory_run':None,'catalog_sha256':'b'*64,'policy_sha256':None,'repositories':[{'repo':'demo/provider','candidates':1,'gaps':[]}],'candidates':[{'repo':'demo/provider','path':'contracts/a.schema.json','kind':'JSON_SCHEMA','sha256':'c'*64,'version':None}],'offers':[],'matrix':[{'contract':'demo:contract','family':'DOMAIN_SEMANTIC','version':'1','state':'OBSERVED','role':'OWNER','repo':'demo/provider','label':'demo/provider','endpoint_kind':'REGISTERED_REPO','status':'STATIC_MATCH_ONLY'}],'historical_review':[]}
    def send(self,d):self.path.write_text(json.dumps(d),encoding='utf8');return a.import_discovery(self.path)
    def test_roundtrip(self):
        self.assertEqual(self.send(self.d)['state'],'IMPORTED');self.assertEqual(self.send(self.d)['state'],'ALREADY_IMPORTED');p=a.base()/'discovery-views'/('a'*64+'.html');s=p.read_text(encoding='utf8');self.assertIn('Concordance statique uniquement',s);self.assertIn('demo/provider',s);self.assertIn('Découverte contractuelle C0 (A12)',(a.base()/'index.html').read_text(encoding='utf8'));self.assertEqual(len(a.discovery_records('a'*64)),1)
    def test_conflict(self):
        self.send(self.d);x=deepcopy(self.d);x['candidates'][0]['sha256']='d'*64;self.assertRaises(ValueError,self.send,x)
    def test_forgery_and_private_fields(self):
        for key,value in [('qualification','QUALIFIED'),('secret','no'),('coverage','COMPLETE')]:
            x=deepcopy(self.d);x[key]=value;self.assertRaises(ValueError,self.send,x)
        for key,value in [('path','../../secret'),('repo','demo/unknown'),('sha256','bogus')]:
            x=deepcopy(self.d);x['candidates'][0][key]=value;self.assertRaises(ValueError,self.send,x)
        x=deepcopy(self.d);x['matrix'][0]['status']='GREEN';self.assertRaises(ValueError,self.send,x)
    def test_count_and_duplicate(self):
        x=deepcopy(self.d);x['repositories'][0]['candidates']=0;self.assertRaises(ValueError,self.send,x);x=deepcopy(self.d);x['candidates'].append(x['candidates'][0]);x['repositories'][0]['candidates']=2;self.assertRaises(ValueError,self.send,x)
