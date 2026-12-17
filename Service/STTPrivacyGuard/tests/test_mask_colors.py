import csv,io,json,sys,tempfile,unittest,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'backend'),str(ROOT/'vendor')]
from guard.engine import scan
from guard.rules import defaults
from guard.documents import process_document,scan_folder
from guard.masking import STYLES,spans_for,excel_value,color_text
from guard.files import export_results

TEXT='😀 [고객] 성함은 홍길동입니다. 연락처는 010-2345-6789입니다.\n[상담사] 전원 버튼을 눌러 주세요.'

class MaskColorTests(unittest.TestCase):
    def test_overlap_uses_winning_rule_and_correct_output_positions(self):
        r=scan(TEXT,defaults());spans=spans_for(r.findings)
        self.assertEqual(['name','contact'],[s['type'] for s in spans])
        self.assertTrue(all(r.output[s['start']:s['end']]=='***' for s in spans))
        self.assertEqual(2,r.output.count('***'));self.assertIn('[상담사] 전원 버튼',r.output)
        self.assertIn('긴 숫자·한글 숫자 보완',spans[1]['rules'])

    def test_existing_marker_is_not_assigned_a_guessed_type(self):
        self.assertEqual([],spans_for(scan('[고객] *** [상담사] 확인했습니다.',defaults()).findings))

    def test_deletion_preserves_type_without_inserting_display_text(self):
        rules=defaults()
        for r in rules:r['replacement']=''
        r=scan('성함: 홍길동.',rules)
        self.assertNotIn('홍길동',r.output);self.assertEqual([],spans_for(r.findings))
        self.assertEqual('name',r.findings[0]['mask_type'])

    def test_excel_and_word_keep_per_mask_colors_and_no_source_values(self):
        import openpyxl
        from docx import Document
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);b=openpyxl.Workbook();b.active.append(['상담내용']);b.active.append([TEXT]);b.save(root/'a.xlsx');b.close()
            doc=Document();doc.add_paragraph(TEXT);doc.save(root/'a.docx')
            for suffix in ('.xlsx','.docx'):
                process_document(root/('a'+suffix),root/('out'+suffix),defaults())
                with zipfile.ZipFile(root/('out'+suffix)) as z:
                    xml=''.join(z.read(n).decode('utf-8') for n in z.namelist() if n.endswith('.xml'))
                    for secret in ('홍길동','2345-6789'):self.assertNotIn(secret,xml)
                    self.assertIn(STYLES['name']['color'],xml);self.assertIn(STYLES['contact']['color'],xml)
            b=openpyxl.load_workbook(root/'out.xlsx',rich_text=True)
            cell=b.active['A2'];self.assertEqual(str(cell.value),scan(TEXT,defaults()).output)
            self.assertIn('이름',cell.comment.text);self.assertIn('연락처',cell.comment.text)
            colors=[x.font.color.rgb[-6:] for x in cell.value if not isinstance(x,str)]
            self.assertEqual([STYLES['name']['color'],STYLES['contact']['color']],colors)
            self.assertIn('마스킹 안내',b.sheetnames);b.close()

    def test_plain_exports_include_type_and_location_without_html_companion(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);r=scan(TEXT,defaults()).safe_dict()
            for suffix in ('.txt','.csv','.json'):export_results(root/('result'+suffix),[r])
            text=(root/'result.txt').read_text('utf-8-sig');self.assertIn('이름',text);self.assertIn('연락처',text);self.assertNotIn('홍길동',text)
            rows=list(csv.DictReader(io.StringIO((root/'result.csv').read_text('utf-8-sig'))))
            self.assertIn('연락처',rows[0]['처리유형']);self.assertIn('결과 문자',rows[0]['수정본 문자 위치·유형'])
            source=root/'source';source.mkdir();(source/'a.txt').write_text(TEXT,'utf-8')
            result=scan_folder(source,root/'outputs',defaults());folder=Path(result['folder'])
            self.assertTrue((folder/'검사결과.txt').exists());self.assertTrue((folder/'마스킹_색상안내.txt').exists())
            self.assertFalse(list(root.rglob('*.html')))

    def test_tk_colors_exact_mask_after_astral_character(self):
        import tkinter as tk
        root=tk.Tk();root.withdraw()
        try:
            box=tk.Text(root);r=scan(TEXT,defaults());box.insert('1.0',r.output);color_text(box,r.output,spans_for(r.findings))
            for typ in ('name','contact'):
                span=box.tag_ranges('mask-'+typ);self.assertEqual(2,len(span));self.assertEqual('***',box.get(*span))
        finally:root.destroy()

if __name__=='__main__':unittest.main(verbosity=2)
