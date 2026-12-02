import unittest, tempfile, os, json, hashlib, base64
from pathlib import Path
from unittest.mock import patch
from koa_audit import alignment_observatory as obs
from test_alignment_observatory import fixture

class ObservatoryA10Test(unittest.TestCase):
    def test_legacy_v2_history_and_controls(self):
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'LOCALAPPDATA':t}):
            data=fixture(); f=Path(t)/'input.json'; f.write_text(json.dumps(data)); obs.import_projection(f); data['reference_run_id']=data['run_id']; data['run_id']='20261201T200000Z-abcdef123456'; data['as_of']='2026-12-01T20:00:00+00:00'; data['repositories'][0]['versions']=['2.0.0']; f.write_text(json.dumps(data)); obs.import_projection(f); page=(obs.base()/'views'/(data['scope']+'.html')).read_text(encoding='utf-8'); self.assertIn('id="query"',page); self.assertIn('data-consumer="demo/b"',page); self.assertIn('id="hist-1"',page); self.assertIn('2.0.0',page); self.assertIn('1.0.0',page); self.assertIn('position:sticky',page); self.assertIn(obs.SCRIPT_HASH,page); self.assertEqual(base64.b64encode(hashlib.sha256(obs.SCRIPT.encode()).digest()).decode(),obs.SCRIPT_HASH); self.assertEqual(len(obs.records(data['scope'])),2)
    def test_no_public_write(self):
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'LOCALAPPDATA':t}):
            p=obs.dashboard(); self.assertTrue(p.is_relative_to(Path(t))); self.assertNotIn('http-equiv="refresh" content="30"',obs.page('private','',True).decode())
