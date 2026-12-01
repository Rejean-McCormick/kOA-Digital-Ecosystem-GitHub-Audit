import json, os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from koa_audit.alignment_import import import_candidate, status, validate

class ImportTest(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.root=Path(t.name); env=patch.dict(os.environ,{'LOCALAPPDATA':str(self.root/'private')}); env.start(); self.addCleanup(env.stop)
        self.data={'format':'koa.alignment.audit-candidate.v1','run_id':'20261130T010203Z-123456789abc','inventory_sha256':'a'*64,'report_sha256':'b'*64,'coverage':'PARTIAL','qualification':'NOT_EVALUATED','classification':'PRIVATE','counts':{'repositories':2,'edges':1,'changed':0,'potential_impacts':0,'statuses':{'ALIGNED':0,'REVALIDATE':1,'MISALIGNED':0,'BLOCKED':0,'UNKNOWN':0,'NOT_APPLICABLE':0}}}; self.path=self.root/'input.json'
    def write(self): self.path.write_text(json.dumps(self.data)); return self.path
    def test_roundtrip_idempotent(self):
        self.assertEqual(import_candidate(self.write())['state'],'IMPORTED_CANDIDATE'); self.assertEqual(import_candidate(self.write())['state'],'ALREADY_IMPORTED'); self.assertEqual(status()['records'],[self.data])
    def test_conflict(self):
        import_candidate(self.write()); self.data['report_sha256']='c'*64
        with self.assertRaisesRegex(ValueError,'CONFLICT'): import_candidate(self.write())
        self.assertEqual(status()['records'][0]['report_sha256'],'b'*64)
    def test_whitelist(self):
        self.data['secret']='x'
        with self.assertRaises(ValueError): import_candidate(self.write())
        self.assertEqual(status()['records'],[])
    def test_green_refused(self):
        self.data['counts']['statuses'].update(ALIGNED=1,REVALIDATE=0)
        with self.assertRaises(ValueError): validate(self.data)
    def test_duplicate_json_refused(self):
        self.path.write_text('{"format":"x","format":"y"}')
        with self.assertRaisesRegex(ValueError,'DUPLICATE'): import_candidate(self.path)
    def test_boolean_counter_refused(self):
        self.data['counts']['changed']=True
        with self.assertRaises(ValueError): validate(self.data)

if __name__=='__main__': unittest.main()
