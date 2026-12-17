import csv,hashlib,io,json,sys,tempfile,threading,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/"backend"),str(ROOT/"vendor")]
from guard.documents import process_document,scan_folder,load_folder_result,inventory,DocumentError,context_rule,OUTPUT_MARKER
from guard.rules import defaults
from guard.storage import atomic_json
from docx import Document
import openpyxl

def zip_text(path):
    with zipfile.ZipFile(path) as z:return "\n".join(z.read(n).decode("utf-8","replace") for n in z.namelist() if n.endswith((".xml",".rels")))

def write_docx(path):
    d=Document();d.core_properties.author="홍길동"
    p=d.add_paragraph();p.add_run("성함은 홍");p.add_run("길동입니다. 제품 사용법을 안내합니다.")
    d.sections[0].header.paragraphs[0].text="문의: sample@example.test"
    d.sections[0].footer.paragraphs[0].text="연락처 010-2345-6789"
    t=d.add_table(rows=2,cols=2);t.cell(0,0).text="성명";t.cell(0,1).text="연락처";t.cell(1,0).text="김민수";t.cell(1,1).text="010-8765-4321"
    d.part.relate_to("https://private.example.test/홍길동", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",is_external=True)
    d.save(path)

def write_xlsx(path,formula=False):
    b=openpyxl.Workbook();s=b.active;s.title="홍길동의 개인정보";b.properties.creator="홍길동"
    s.append(["성명","전화번호","내용","수량"]);s.append(["홍길동",1023456789,"제품 설치 문의",3])
    s["C2"].comment=openpyxl.comments.Comment("숨겨진 개인정보 홍길동","홍길동")
    s["C2"].hyperlink="https://private.example.test/홍길동"
    s["D2"].number_format='0"홍길동"'
    other=b.create_sheet("숨김 고객");other.sheet_state="hidden";other.append(["이름","내용"]);other.append(["김민수","정상"])
    if formula:s["D2"]="=1+2"
    b.save(path);b.close()

class FolderDocumentTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.rules=defaults()
    def tearDown(self):self.temp.cleanup()

    def test_deep_output_folder_does_not_double_temporary_filename(self):
        folder=self.root/'deep'
        while len(str(folder))<185:folder=folder/'level1234'
        folder.mkdir(parents=True)
        for suffix,text in [('.txt','연락처 010-2345-6789'),('.csv','상담내용\n연락처 010-2345-6789\n')]:
            src=self.root/('source'+suffix);src.write_text(text,'utf-8')
            target=folder/('수정본'+suffix)
            result=process_document(src,target,self.rules)
            self.assertTrue(result['output']);self.assertNotIn('2345-6789',target.read_text('utf-8-sig'))
        self.assertFalse(list(folder.glob('.*')))

    def test_docx_split_runs_tables_header_footer_metadata(self):
        src=self.root/"source.docx";dst=self.root/"result.docx";write_docx(src);original=src.read_bytes()
        result=process_document(src,dst,self.rules);output=zip_text(dst)
        for secret in ("홍길동","김민수","2345","8765","example.test"):
            self.assertNotIn(secret,output)
        self.assertIn("제품 사용법",output);self.assertGreater(result["findings"],3)
        self.assertEqual(src.read_bytes(),original)

    def test_docx_images_not_copied_and_reported(self):
        src=self.root/"source.docx";dst=self.root/"result.docx";write_docx(src)
        with zipfile.ZipFile(src,"a") as z:z.writestr("word/media/image1.png",b"fictional private pixels")
        result=process_document(src,dst,self.rules)
        self.assertTrue(any("그림·첨부 1개 제외" in s for s in result["notes"]))
        with zipfile.ZipFile(dst) as z:self.assertFalse(any(n.startswith("word/media/") for n in z.namelist()))

    def test_docx_label_value_form(self):
        d=Document();t=d.add_table(rows=2,cols=2);t.cell(0,0).text="성명";t.cell(0,1).text="홍길동";t.cell(1,0).text="연락처";t.cell(1,1).text="1023456789"
        src=self.root/"form.docx";dst=self.root/"out.docx";d.save(src);process_document(src,dst,self.rules)
        self.assertNotIn("홍길동",zip_text(dst));self.assertNotIn("1023456789",zip_text(dst))

    def test_excel_all_sheets_headers_and_hidden_properties(self):
        src=self.root/"source.xlsx";dst=self.root/"result.xlsx";write_xlsx(src);original=src.read_bytes()
        result=process_document(src,dst,self.rules);text=zip_text(dst)
        for secret in ("홍길동","김민수","1023456789","private.example"):
            self.assertNotIn(secret,text)
        b=openpyxl.load_workbook(dst);self.assertEqual(b.sheetnames,["시트1","시트2","마스킹 안내"]);self.assertEqual(b["시트1"]["D2"].value,3);self.assertEqual(b["시트2"].sheet_state,"hidden");b.close()
        self.assertEqual(src.read_bytes(),original);self.assertGreater(result["findings"],2)

    def test_formula_without_cache_fails_without_output(self):
        src=self.root/"source.xlsx";dst=self.root/"result.xlsx";write_xlsx(src,True)
        with self.assertRaises(DocumentError):process_document(src,dst,self.rules)
        self.assertFalse(dst.exists());self.assertFalse(list(self.root.glob(".stage-*")))

    def test_cached_formula_becomes_value(self):
        src=self.root/"formula.xlsx";dst=self.root/"result.xlsx"
        b=openpyxl.Workbook();b.active["A1"]="합계";b.active["A2"]="=1+2";b.save(src)
        with zipfile.ZipFile(src) as z:parts={n:z.read(n) for n in z.namelist()}
        parts["xl/worksheets/sheet1.xml"]=parts["xl/worksheets/sheet1.xml"].replace(b"<f>1+2</f><v></v>",b"<f>1+2</f><v>3</v>")
        with zipfile.ZipFile(src,"w",zipfile.ZIP_DEFLATED) as z:
            for n,v in parts.items():z.writestr(n,v)
        result=process_document(src,dst,self.rules)
        out=openpyxl.load_workbook(dst);self.assertEqual(out.active["A2"].value,3);self.assertNotEqual(out.active["A2"].data_type,"f");out.close()
        self.assertTrue(any("수식 1개" in n for n in result["notes"]))

    def test_csv_all_columns_context_and_formula_safety(self):
        src=self.root/"source.csv";dst=self.root/"result.csv"
        with src.open("w",encoding="utf-8-sig",newline="") as f:
            w=csv.writer(f);w.writerow(["이름","기타","전화번호"]);w.writerow(["홍길동","=1+2","010-2345-6789"])
        process_document(src,dst,self.rules)
        text=dst.read_text("utf-8-sig");self.assertNotIn("홍길동",text);self.assertNotIn("2345",text)
        rows=list(csv.reader(io.StringIO(text)));self.assertEqual(rows[1][1],"'=1+2")

    def test_context_respects_off_and_header_setting(self):
        rules=defaults()
        for r in rules:
            if r["id"]=="name-prefix":r["enabled"]=False
        self.assertIsNone(context_rule("성명",rules))
        src=self.root/"plain.csv";dst=self.root/"result.csv";src.write_text("성명\n홍길동\n","utf-8")
        process_document(src,dst,self.rules,first_row_header=False)
        self.assertIn("홍길동",dst.read_text("utf-8-sig"))

    def test_folder_report_mapping_and_originals(self):
        source=self.root/"personal";source.mkdir();nested=source/"nested";nested.mkdir()
        (source/"홍길동.txt").write_text("성함은 홍길동입니다. 제품을 문의합니다.","utf-8")
        write_docx(nested/"customer.docx");write_xlsx(source/"data.xlsx")
        (source/"other.csv").write_text("이름,내용\n김민수,문의\n","utf-8")
        hashes={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in source.rglob("*") if p.is_file()}
        result=scan_folder(source,source/"STT_검사결과",self.rules)
        self.assertEqual(result["report"]["completed"],4);self.assertEqual(result["report"]["failed"],0)
        folder=Path(result["folder"])
        for name in ("검사결과.csv","검사결과.json","검사결과.txt","원본대조표.protected.json"):
            self.assertNotIn("홍길동",(folder/name).read_text("utf-8-sig"))
        loaded=load_folder_result(folder);self.assertEqual(loaded["mapping"],result["mapping"])
        for record in result["report"]["results"]:
            detail=(folder/record["detail_file"]).read_text("utf-8-sig")
            self.assertIn("처리위치",detail);self.assertNotIn("홍길동",detail)
            self.assertGreater(len(list(csv.reader(io.StringIO(detail)))),1)
        for p,digest in hashes.items():self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),digest)
        files,excluded=inventory(source,source/"STT_검사결과",True,{".txt",".csv",".docx",".xlsx"})
        self.assertEqual(len(files),4);self.assertGreater(excluded["기존 결과 폴더"],0)

    def test_failure_and_cancel_are_separate(self):
        source=self.root/"personal";source.mkdir();(source/"broken.docx").write_bytes(b"broken")
        (source/"normal.txt").write_text("제품 문의","utf-8")
        result=scan_folder(source,self.root/"out",self.rules)
        self.assertEqual(result["report"]["failed"],1);self.assertEqual(result["report"]["completed"],1)
        cancel=threading.Event();cancel.set();result=scan_folder(source,self.root/"cancelled",self.rules,cancel=cancel)
        self.assertEqual(result["report"]["cancelled"],2);self.assertEqual(result["report"]["completed"],0)

    def test_partial_cancel_reports_completed_files(self):
        source=self.root/"personal";source.mkdir()
        for n in range(3):(source/f"{n}.txt").write_text("제품 문의","utf-8")
        cancel=threading.Event()
        def progress(i,n):cancel.set()
        result=scan_folder(source,self.root/"out",self.rules,progress=progress,cancel=cancel)
        self.assertEqual(result["report"]["completed"],1);self.assertEqual(result["report"]["cancelled"],2)

    def test_xml_entity_and_overwrite_rejected(self):
        src=self.root/"attack.docx";dst=self.root/"result.docx"
        with zipfile.ZipFile(src,"w") as z:z.writestr("word/document.xml",b'<!DOCTYPE x [<!ENTITY x "private">]><x>&x;</x>')
        self.assertRaises(DocumentError,process_document,src,dst,self.rules);self.assertFalse(dst.exists())
        src=self.root/"original.txt";src.write_text("제품 문의","utf-8");self.assertRaises(DocumentError,process_document,src,src,self.rules)

    def test_recursive_and_file_type_scope(self):
        source=self.root/"personal";source.mkdir();(source/"sub").mkdir();(source/"a.txt").write_text("a");(source/"sub"/"b.txt").write_text("b");(source/"a.pdf").write_text("x")
        files,excluded=inventory(source,self.root/"out",False,{".txt"});self.assertEqual(len(files),1);self.assertEqual(excluded["미지원·선택 제외"],1)

    def test_detail_write_failure_leaves_no_corrected_file(self):
        from guard import documents
        source=self.root/"personal";source.mkdir();(source/"a.txt").write_text("제품 문의","utf-8")
        original=documents.atomic_text
        def fail_detail(path,*args,**kwargs):
            if Path(path).name.endswith("_처리내역.csv"):raise OSError("synthetic disk failure")
            return original(path,*args,**kwargs)
        with patch.object(documents,"atomic_text",fail_detail):result=scan_folder(source,self.root/"out",self.rules)
        self.assertEqual(result["report"]["failed"],1);self.assertEqual(result["report"]["completed"],0)
        self.assertFalse(list(Path(result["folder"]).glob("*_수정본.*")))

    def test_empty_selection_and_result_folder_rejected(self):
        source=self.root/"personal";source.mkdir();(source/"a.txt").write_text("제품 문의","utf-8")
        self.assertRaises(DocumentError,scan_folder,source,self.root/"out",self.rules,extensions=set())
        atomic_json(source/OUTPUT_MARKER,{"app_id":"STTPrivacyGuard"})
        self.assertRaises(DocumentError,scan_folder,source,self.root/"out",self.rules)

    def test_utf16_entity_document_rejected(self):
        src=self.root/"utf16.docx";dst=self.root/"result.docx"
        xml='<?xml version="1.0" encoding="utf-16"?><!DOCTYPE x [<!ENTITY x "private">]><x>&x;</x>'
        with zipfile.ZipFile(src,"w") as z:z.writestr("word/document.xml",xml.encode("utf-16"))
        self.assertRaises(DocumentError,process_document,src,dst,self.rules);self.assertFalse(dst.exists())

if __name__=="__main__":unittest.main(verbosity=2)
