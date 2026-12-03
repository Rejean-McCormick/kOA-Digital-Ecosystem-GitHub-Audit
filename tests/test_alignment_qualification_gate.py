import json, tempfile, os, unittest
from pathlib import Path
from unittest.mock import patch
from copy import deepcopy
from koa_audit import alignment_observatory as obs

class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.env=patch.dict(os.environ,{'LOCALAPPDATA':self.tmp.name});self.env.start();self.addCleanup(self.env.stop);self.input=Path(self.tmp.name)/'input.json'
        self.data={'format':'koa.qualification-readiness-projection.v1','classification':'PRIVATE','qualification':'NOT_EVALUATED','coverage':'PARTIAL','scope':'a'*64,'run_id':'20261203T120000Z-abcdef123456','as_of':'2026-12-03T12:00:00+00:00','repositories':[{'repo':'demo/a','versions':['1.0'],'revision':'a'*40,'dirty':'CLEAN'},{'repo':'demo/b','versions':[],'revision':None,'dirty':'UNKNOWN'}],'flows':[{'source':'demo/a','target':'demo/b','state':'READY_FOR_E2E'}],'dependencies':[{'provider':'demo/a','consumer':'demo/b','state':'UNKNOWN'}],'contract_states':{'STATIC_MATCH_ONLY':1},'potential_impact_count':1}
    def put(self,d=None):self.input.write_text(json.dumps(d or self.data));return obs.import_qualification(self.input)
    def test_roundtrip(self):
        self.assertEqual(self.put()['state'],'IMPORTED');self.assertEqual(self.put()['state'],'ALREADY_IMPORTED');self.assertEqual(len(obs.qualification_records(self.data['scope'])),1);page=(obs.base()/'qualification-views'/(self.data['scope']+'.html')).read_text();self.assertIn('READY_FOR_E2E',page);self.assertIn('NOT_EVALUATED',page);self.assertIn('Qualification readiness (A18)',(obs.base()/'index.html').read_text());self.data['potential_impact_count']=0;self.assertRaisesRegex(ValueError,'CONFLICT',self.put)
    def test_no_green_or_private_payload(self):
        for change in (lambda d:d.update(qualification='QUALIFIED'),lambda d:d['flows'][0].update(state='COMPATIBLE'),lambda d:d['flows'][0].update(context_sha256='b'*64),lambda d:d['repositories'][0].update(path='private'),lambda d:d['flows'][0].update(source='demo/missing'),lambda d:d['flows'][0].update(target=None)):
            d=deepcopy(self.data);change(d);self.assertRaises(ValueError,self.put,d)
    def test_tamper(self):
        self.put();p=next((obs.base()/'qualification-records'/self.data['scope']).glob('*.json'));r=json.loads(p.read_text());r['data']['potential_impact_count']=0;p.write_text(json.dumps(r));self.assertRaises(ValueError,obs.qualification_records,self.data['scope'])
