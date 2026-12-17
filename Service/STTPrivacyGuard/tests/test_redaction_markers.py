import base64,csv,json,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'backend'),str(ROOT/'vendor')]
from guard.engine import scan
from guard.rules import defaults
from guard.storage import Store,protect,atomic_json
from guard.documents import process_document
from guard.redaction import mask_field

TEXT='[고객] 성함은 홍길동입니다. 연락처는 010-2345-6789입니다.\n[상담사] 전원 버튼을 눌러 주세요.'

class MarkerTests(unittest.TestCase):
    def check_output(self,out):
        self.assertIn('[고객]',out); self.assertIn('[상담사]',out); self.assertIn('***',out)
        self.assertNotIn('홍길동',out); self.assertNotIn('2345',out); self.assertNotIn('삭제]',out)
    def test_labels_preserved_all_default_replacements_are_asterisks(self):
        self.assertEqual({'***'},{r['replacement'] for r in defaults()})
        result=scan(TEXT,defaults()); self.check_output(result.output)
        self.assertIn('전원 버튼',result.output); self.assertEqual({'***'},{f['replacement'] for f in result.findings})
    def test_sentence_and_address_rules_cannot_eat_next_speaker(self):
        result=scan('[고객] 저는 당뇨 치료 중입니다 [상담사] 전원 버튼을 눌러 주세요.',defaults())
        self.assertIn('[고객]',result.output); self.assertIn('[상담사] 전원 버튼',result.output); self.assertNotIn('당뇨',result.output)
        result=scan('[고객] 주소는 서울시 강남구 테헤란로 123 [상담사] 전원 버튼을 눌러 주세요.',defaults())
        self.assertIn('[상담사] 전원 버튼',result.output); self.assertNotIn('테헤란로',result.output)
    def test_reinspection_keeps_exact_same_output(self):
        for value in (TEXT,'[고객] 주소는 서울시 강남구 테헤란로 123입니다.','[고객] 주소는 ***. [상담사] 확인했습니다.'):
            output=scan(value,defaults()).output; self.assertEqual(output,scan(output,defaults()).output)
    def test_field_name_context_retains_labels(self):
        self.assertEqual('[고객] *** [상담사] ***',mask_field('[고객] 홍길동 [상담사] 김민수','***'))
        self.assertEqual('[고객][상담사]',mask_field('[고객][상담사]','***'))
    def test_legacy_admin_rules_migrate_without_changing_pattern_or_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=Store(tmp); rules=store.snapshot()
            custom={**rules[0],'id':'custom-legacy','name':'가상 사내 식별자','kind':'literal','pattern':'SYNTHETIC-ONLY','builtin':False,'enabled':False,'replacement':'[이름 삭제]'}
            deleted={**custom,'id':'custom-empty','name':'완전 삭제 기준','pattern':'DELETE-ONLY','replacement':''}
            rules.extend([custom,deleted]); rules[0]['enabled']=False
            atomic_json(store.rules_path,{'schema':1,'data':base64.b64encode(protect(json.dumps(rules,ensure_ascii=False).encode())).decode()})
            new=Store(tmp); restored=next(r for r in new.rules if r['id']==custom['id'])
            self.assertEqual('***',restored['replacement']); self.assertEqual(custom['pattern'],restored['pattern']); self.assertFalse(restored['enabled'])
            self.assertFalse(new.rules[0]['enabled']); self.assertEqual('',next(r for r in new.rules if r['id']==deleted['id'])['replacement'])
    def test_four_document_formats_preserve_role_tags(self):
        from docx import Document
        import openpyxl
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'a.txt').write_text(TEXT,'utf-8')
            with (root/'a.csv').open('w',encoding='utf-8',newline='') as f:
                writer=csv.writer(f);writer.writerow(['상담내용']);writer.writerow([TEXT])
            doc=Document();doc.add_paragraph(TEXT);doc.save(root/'a.docx')
            book=openpyxl.Workbook();book.active.append(['상담내용']);book.active.append([TEXT]);book.save(root/'a.xlsx');book.close()
            for suffix in ('.txt','.csv','.docx','.xlsx'):
                target=root/('out'+suffix);process_document(root/('a'+suffix),target,defaults())
                if suffix=='.docx': out='\n'.join(p.text for p in Document(target).paragraphs)
                elif suffix=='.xlsx':
                    book=openpyxl.load_workbook(target);out='\n'.join(str(c.value) for row in book.active for c in row);book.close()
                else: out=target.read_text('utf-8-sig')
                with self.subTest(suffix=suffix): self.check_output(out)

if __name__=='__main__': unittest.main()
