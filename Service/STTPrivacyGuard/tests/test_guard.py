import base64
import csv
import io
import json
import hashlib
import sys
import tempfile
import threading
import unittest
import zipfile
from copy import deepcopy
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"backend"),str(ROOT/"vendor")]
from guard.engine import scan,validate_rule,duplicate_checks,ScanError,fingerprint
from guard.rules import defaults
from guard.files import read_records,batch_scan,export_results,save_template,SAMPLE
from guard.storage import Store,protect,atomic_json
from guard.updates import verify_manifest,verify_package,install_package,version_tuple,canonical_payload,validate_source
from guard import APP_ID
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

def custom(name="사내 ID",pattern=r"CUST-\d{5}",kind="regex"):
    return dict(id="test",name=name,category="관리자",kind=kind,pattern=pattern,replacement="[개인정보 삭제]",source="admin",reference="",example="CUST-12345",note="가상 예시",priority=120,review=True,enabled=True,builtin=False)

class DetectionTests(unittest.TestCase):
    def test_common_personal_data_removed(self):
        cases=[
            ("성함은 홍길동입니다.","홍길동"),
            ("이름: Jane Doe.","Jane Doe"),
            ("김민수 고객님, 안내드립니다.","김민수"),
            ("전화번호는 010-2345-6789입니다.","2345"),
            ("전화 +82 10 2345 6789", "2345"),
            ("전화 ０１０－２３４５－６７８９", "２３４５"),
            ("010\u200b-2345-6789","2345"),
            ("공일공 이삼사오 육칠팔구로 연락 주세요.","이삼사오"),
            ("공, 일, 공, 이, 삼, 사, 오, 육, 칠, 팔, 구", "칠, 팔"),
            ("개인 이메일 sample@example.test 입니다.","example.test"),
            ("주민번호 900101-1234567", "900101"),
            ("여권번호 M12345678", "M12345678"),
            ("운전면허 11-22-123456-78", "123456"),
            ("카드는 4111 1111 1111 1111입니다.", "4111"),
            ("계좌번호 123-456-789012", "789012"),
            ("주소는 서울시 강남구 테헤란로 123 101동 1203호입니다.", "1203"),
            ("서울시 강남구 테헤란로 123에 살아요.", "테헤란로"),
            ("생년월일은 1990년 1월 1일입니다.", "1990"),
            ("주문번호 AB123456", "AB123456"),
            ("인증번호는 123456입니다.", "123456"),
            ("저는 당뇨 치료 중입니다.", "당뇨"),
            ("주소 192.0.2.10", "192.0.2.10"),
        ]
        for text,secret in cases:
            with self.subTest(text=text):
                r=scan(text,defaults())
                self.assertNotIn(secret,r.output)
                self.assertGreater(len(r.findings),0)
                self.assertNotIn(secret,json.dumps(r.findings,ensure_ascii=False))

    def test_ordinary_content_preserved(self):
        for text in ["제품 전원이 켜지지 않습니다. 전원 버튼을 눌러 주세요.","내일 오후 3시에 방문하겠습니다.","설치 비용은 30,000원입니다.","세탁기 모델은 ABC123입니다."]:
            with self.subTest(text=text):self.assertEqual(scan(text,defaults()).output,text)

    def test_overlapping_ranges_redacted_once(self):
        r=scan("010-2345-6789",defaults())
        self.assertEqual(len(r.findings),1)
        self.assertIn("phone",r.findings[0]["rule_ids"])
        self.assertIn("long-number",r.findings[0]["rule_ids"])

    def test_partial_overlaps_union_no_leak(self):
        a=custom("a","ABCDEF","literal");b=custom("b","DEFGHI","literal");b["id"]="b"
        r=scan("ABCDEFGHI",[a,b]);self.assertNotIn("GHI",r.output);self.assertEqual(len(r.findings),1)

    def test_no_detection_does_not_certify_safe(self):
        r=scan("일반 상담",defaults());self.assertEqual(r.status,"미탐지 · 검토 필요")

    def test_large_ordinary_transcript_does_not_timeout(self):
        text=("일반 상담 내용입니다. 제품 사용법을 안내합니다.\n"*3500)[:100000]
        self.assertEqual(scan(text,defaults()).output,text)

    def test_disabled_rules_disclosed(self):
        rules=defaults();rules[0]["enabled"]=False
        r=scan("문의",rules);self.assertEqual(r.inactive_rules,1);self.assertTrue(any("OFF" in s for s in r.review))

    def test_invalid_and_timeout_rules_fail_closed(self):
        with self.assertRaises(ValueError):validate_rule(custom(pattern="["))
        with self.assertRaises(ValueError):validate_rule(custom(pattern="a*"))
        with self.assertRaises(ScanError):scan("a"*50000+"!",[custom(pattern="(a+)+$")])
        with self.assertRaises(ScanError):scan("x"*100001,defaults())
        with self.assertRaises(ScanError):scan(" ",defaults())

    def test_reinsertion_not_allowed(self):
        r=custom();r["replacement"]="홍길동";self.assertRaises(ValueError,validate_rule,r)

    def test_duplicates_and_conflicts(self):
        r=custom();same=deepcopy(r);same["name"]="다른 제목"
        self.assertEqual(duplicate_checks(same,[r])[0]["level"],"차단")
        same=custom("사내ID",r"OTHER-\d+")
        self.assertEqual(duplicate_checks(same,[r])[0]["level"],"차단")
        r=custom("고객 연락", "010-2345-6789","literal");r["example"]="010-2345-6789"
        issues=duplicate_checks(r,defaults());self.assertTrue(any(i["level"]=="검토" for i in issues))

class DataTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()

    def test_template_and_output_no_original(self):
        path=self.root/"template.csv";save_template(path)
        rows,notes=read_records(path);self.assertEqual(len(rows),2)
        results=batch_scan(rows,defaults());self.assertEqual(len(results),2)
        for ext in ("csv","json","txt"):
            target=self.root/("out."+ext);export_results(target,results,notes)
            raw=target.read_text("utf-8-sig")
            for secret in ("홍길동","010-2345-6789","테헤란로","이삼사오"):
                self.assertNotIn(secret,raw)

    def test_failed_empty_rows_and_cancel(self):
        r=batch_scan([(2,""),(3,"a"*100001),(4,"일반 상담")],defaults())
        self.assertEqual(r[0]["status"],"입력 없음")
        self.assertIn("실패",r[1]["status"]);self.assertEqual(r[1]["output"],"")
        cancel=threading.Event();cancel.set();self.assertRaises(InterruptedError,batch_scan,[(1,"hello")],defaults(),None,cancel)

    def test_csv_formula_and_extra_metadata(self):
        path=self.root/"input.csv";path.write_text('관리번호,상담내용\n홍길동,=HYPERLINK("x")\n',encoding="utf-8-sig")
        rows,_=read_records(path);r=batch_scan(rows,defaults());out=self.root/"out.csv";export_results(out,r)
        value=list(csv.reader(io.StringIO(out.read_text("utf-8-sig"))))[1][-1]
        self.assertTrue(value.startswith("'="));self.assertNotIn("홍길동",out.read_text("utf-8-sig"))

    def test_malformed_input(self):
        p=self.root/"bad.csv";p.write_text("관리번호,상담내용\n1,test,extra\n","utf-8")
        self.assertRaises(ValueError,read_records,p)
        p.write_text("관리번호,stt_text,상담내용\n1,a,b\n","utf-8");self.assertRaises(ValueError,read_records,p)

    def test_store_auth_and_protected_rules(self):
        store=Store(self.root/"data")
        self.assertRaises(PermissionError,store.save_rule,None,custom(),"test")
        token=store.create_admin("Fictional-Password-2026")
        candidate=custom();newid=store.save_rule(token,candidate,"테스트 기준")
        self.assertTrue(newid.startswith("custom-"))
        self.assertRaises(ValueError,store.save_rule,token,candidate,"중복")
        store.toggle_rule(token,newid,"일시 중지")
        self.assertFalse(next(r for r in store.snapshot() if r["id"]==newid)["enabled"])
        self.assertNotIn("CUST",store.rules_path.read_text("utf-8"))
        reloaded=Store(store.root);self.assertEqual(len(reloaded.snapshot()),len(defaults())+1)
        store.logout(token);self.assertRaises(PermissionError,store.toggle_rule,token,newid,"허가 없음")
        self.assertNotIn("Fictional",store.config_path.read_text("utf-8"))

    def test_update_settings_on_off(self):
        store=Store(self.root/"data");token=store.create_admin("Fictional-Password-2026")
        self.assertRaises(ValueError,store.save_updates,token,True,"",["09:00","14:00"])
        store.save_updates(token,True,str(self.root),["09:00","14:00"]);self.assertTrue(Store(store.root).config["auto_update"])
        store.save_updates(token,False,str(self.root),["08:00","15:00"]);self.assertFalse(Store(store.root).config["auto_update"])
        self.assertRaises(ValueError,store.save_updates,token,True,str(self.root),["09:00","09:00"])

    def test_baseline_update_preserves_admin_rules_and_switches(self):
        store=Store(self.root/"data");token=store.create_admin("Fictional-Password-2026")
        store.save_rule(token,custom(),"관리자 기준 보존")
        store.toggle_rule(token,"phone","OFF 유지")
        store.rules[0]["note"]="이전 버전의 기준 설명";store._save_rules()
        loaded=Store(store.root)
        self.assertEqual(loaded.rules[0]["note"],defaults()[0]["note"])
        self.assertFalse(next(r for r in loaded.rules if r["id"]=="phone")["enabled"])
        self.assertTrue(any(r["name"]=="사내 ID" for r in loaded.rules))

class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.key=Ed25519PrivateKey.generate()
        self.public=base64.b64encode(self.key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)).decode()

    def tearDown(self):self.temp.cleanup()

    def package(self,filename="STTPrivacyGuard.exe"):
        path=self.root/"test.zip"
        with zipfile.ZipFile(path,"w") as z:z.writestr(filename,b"fictional executable")
        payload={"app_id":APP_ID,"version":"1.0.1","filename":"STTPrivacyGuard-1.0.1.zip","size":path.stat().st_size,"sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"notes":["검증용"]}
        return path,{"payload":payload,"signature":base64.b64encode(self.key.sign(canonical_payload(payload))).decode()}

    def test_signed_package_and_tamper(self):
        path,envelope=self.package();payload=verify_manifest(envelope,self.public);verify_package(path,payload)
        envelope["payload"]["version"]="9.9.9";self.assertRaises(ValueError,verify_manifest,envelope,self.public)
        path.write_bytes(b"tampered");self.assertRaises(ValueError,verify_package,path,payload)

    def test_zip_paths_rejected(self):
        for name in ("../data/settings.json","data/secret.txt","/STTPrivacyGuard.exe","STTPrivacyGuard.exe:evil"):
            path,envelope=self.package(name);self.assertRaises(ValueError,verify_package,path,envelope["payload"])

    def test_install_isolated_preserves_data_and_active(self):
        path,envelope=self.package();install=self.root/"installed";install.mkdir();atomic_json(install/"install.json",{"app_id":APP_ID});atomic_json(install/"active.json",{"version":"1.0.0"})
        (install/"data").mkdir();(install/"data"/"sentinel").write_text("keep","utf-8")
        target,p=install_package(path,envelope,install,"1.0.0",lambda *a:None,self.public)
        self.assertTrue((target/"STTPrivacyGuard.exe").exists())
        self.assertEqual(json.loads((install/"active.json").read_text())["version"],"1.0.0")
        self.assertEqual((install/"data"/"sentinel").read_text(),"keep")
        self.assertRaises(ValueError,install_package,path,envelope,install,"1.0.1",lambda *a:None,self.public)

    def test_failed_launch_does_not_promote(self):
        path,envelope=self.package();install=self.root/"installed";install.mkdir();atomic_json(install/"install.json",{"app_id":APP_ID});atomic_json(install/"active.json",{"version":"1.0.0"})
        def fail(*args):raise ValueError("실행 실패")
        self.assertRaises(ValueError,install_package,path,envelope,install,"1.0.0",fail,self.public)
        self.assertEqual(json.loads((install/"active.json").read_text())["version"],"1.0.0")

    def test_sources_and_versions(self):
        self.assertGreater(version_tuple("1.10.0"),version_tuple("1.2.9"))
        for bad in ("../v","1.0.0-beta","01.2.3"):self.assertRaises(ValueError,version_tuple,bad)
        for bad in ("http://example.test","https://user:pass@example.test","https://example.test?secret=x","relative"):self.assertRaises(ValueError,validate_source,bad)

if __name__=="__main__":unittest.main(verbosity=2)
