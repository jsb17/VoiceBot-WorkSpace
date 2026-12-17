import json,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"backend"),str(ROOT/"vendor")]
from guard.storage import Store


class DocumentPreferencesTests(unittest.TestCase):
    def test_roundtrip_and_protected_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(Path(folder)/"data")
            chosen={"source":str(Path(folder)/"홍길동 문서"),"output":str(Path(folder)/"수정본"),
                    "extensions":[".docx",".txt"],"recursive":False,"first_row_header":False}
            store.save_document_settings(chosen)
            self.assertEqual(Store(store.root).document_settings(),chosen)
            raw=(store.root/"document-settings.protected.json").read_text("utf-8")
            self.assertNotIn("홍길동",raw)
            self.assertNotIn(chosen["source"],raw)

    def test_separate_installations_have_separate_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            one=Store(Path(folder)/"one");two=Store(Path(folder)/"two")
            one.save_document_settings({"source":str(Path(folder)/"documents"),"extensions":[".csv"]})
            self.assertEqual(two.document_settings()["source"],"")
            self.assertEqual(len(two.document_settings()["extensions"]),4)
            self.assertFalse(two.config["auto_update"])

    def test_invalid_settings_do_not_replace_existing(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(folder);original=store.save_document_settings({})
            for invalid in ({"extensions":[]},{"source":"relative/path"},{"recursive":"false"},{"extensions":[".exe"]}):
                with self.assertRaises(ValueError):store.save_document_settings(invalid)
                self.assertEqual(store.document_settings(),original)


if __name__=="__main__":unittest.main()
