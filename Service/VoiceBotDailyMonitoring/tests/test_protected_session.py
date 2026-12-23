import os
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.protected_session import save,load

@unittest.skipUnless(os.name=='nt','Windows DPAPI functional test')
class ProtectedSessionTests(unittest.TestCase):
    def test_current_windows_user_roundtrip_without_plaintext_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'test.dpapi';state={'origin':'https://aicccloud.lguplus.co.kr','session':{'synthetic':'roundtrip-test-only-no-real-credential'}}
            save(path,state);self.assertEqual(load(path),state);self.assertNotIn(b'roundtrip-test-only-no-real-credential',path.read_bytes())
    def test_missing_state_is_normal(self):
        with tempfile.TemporaryDirectory() as folder:self.assertIsNone(load(Path(folder)/'missing.dpapi'))

if __name__=='__main__':unittest.main()
