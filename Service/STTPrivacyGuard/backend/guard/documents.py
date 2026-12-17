"""Folder inspection and clean, editable document copies. Source files are read-only.

Output packages are built from approved text/value structures, never by copying the
source archive. This prevents comments, properties, old revisions, links and embedded
files from silently retaining original personal information.
"""
from __future__ import annotations
import base64
import csv
import html
import io
import json
import os
import stat
import time
import uuid
import zipfile
from datetime import datetime, date
from pathlib import Path
from dataclasses import dataclass, field
from . import VERSION
from .engine import scan, fingerprint, ScanError
from .redaction import replacement, mask_field
from .files import MAX_FILE, spreadsheet_safe, atomic_text
from .storage import now, atomic_json, protect, KST
from .masking import STYLES, type_for, spans_for, pieces, excel_value, detail_text, legend_text

SUPPORTED = {".docx", ".xlsx", ".txt", ".csv"}
MAX_FILES = 500
MAX_CELLS = 50_000
MAX_CHARS = 5_000_000
OUTPUT_MARKER = ".stt-guard-results.json"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
CONTEXT_LABELS = {
    "name-prefix": {"이름", "성명", "성함", "고객명", "상담사명", "담당자명", "예금주", "명의자", "성명영문", "영문명", "name", "fullname"},
    "phone": {"연락처", "전화번호", "휴대폰", "휴대폰번호", "휴대전화", "휴대전화번호", "핸드폰번호", "이동전화", "phone", "mobile"},
    "email": {"이메일", "이메일주소", "메일주소", "email", "emailaddress"},
    "kr-rrn": {"주민등록번호", "주민번호", "외국인등록번호"},
    "passport": {"여권번호"}, "driver": {"운전면허번호", "면허번호"},
    "bank": {"계좌", "계좌번호", "입금계좌", "통장번호"},
    "card": {"카드번호", "신용카드번호", "체크카드번호"},
    "address-context": {"주소", "상세주소", "고객주소", "배송지", "배송주소", "거주지", "address"},
    "birth": {"생년월일", "생일", "출생일", "birthday", "dateofbirth"},
    "customer-id": {"고객번호", "회원번호", "회원id", "고객id", "주문번호", "접수번호", "상담번호"},
    "secret": {"비밀번호", "인증번호", "otp", "password"},
}

class DocumentError(ValueError):
    """Safe, fixed UI error messages without private file paths or cell contents."""

def label_key(value):
    return "".join(c for c in str(value).casefold() if c.isalnum())

def context_rule(label, rules):
    key = label_key(label)
    return next((r for r in rules if r.get("enabled") and key in CONTEXT_LABELS.get(r["id"], set())), None)

def decode_text(raw):
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for encoding in ("utf-8-sig", "cp949"):
        try:return raw.decode(encoding)
        except UnicodeError:pass
    raise DocumentError("문자 인코딩을 읽을 수 없습니다. UTF-8 또는 CP949 텍스트로 저장하세요.")

@dataclass
class Statistics:
    rules: list
    cancel: object = None
    units: int = 0
    chars: int = 0
    findings: int = 0
    changed: int = 0
    applied: set = field(default_factory=set)
    notes: list = field(default_factory=list)
    verify_values: list = field(default_factory=list)
    locations: list = field(default_factory=list)
    last_spans: list = field(default_factory=list)
    max_chars: int = MAX_CHARS
    retain_verify_values: bool = True
    detail_progress: object = None
    last_progress: float = 0

    def notify(self,message,force=False):
        self.check_cancel()
        stamp=time.monotonic()
        if self.detail_progress and (force or stamp-self.last_progress>=0.25):
            self.detail_progress(message);self.last_progress=stamp

    def check_cancel(self):
        if self.cancel is not None and self.cancel.is_set():raise InterruptedError()

    def clean(self, value, label=None, location=None):
        self.check_cancel()
        value = str(value)
        self.chars += len(value)
        if self.chars > self.max_chars:raise DocumentError(f"문서 전체 텍스트가 {self.max_chars:,}자를 초과합니다.")
        self.units += 1
        self.last_spans=[]
        if not value.strip():return value
        try:r = scan(value, self.rules, self.cancel)
        except ScanError as exc:raise DocumentError(f"{location or '텍스트'} · {exc}") from exc
        forced = context_rule(label, self.rules) if label else None
        if forced and value.strip() not in {replacement(x["replacement"]) for x in self.rules if x["replacement"]}:
            result = mask_field(value, forced["replacement"])
            self.findings += max(1, len(r.findings))
            self.applied.add(forced["name"]+" (항목명 문맥)")
            import re
            self.last_spans=[{'start':m.start(),'end':m.end(),'type':type_for(forced['category']),
                             'rules':[forced['name']+' (항목명 문맥)'],'categories':[forced['category']]}
                             for m in re.finditer(r'\*{3}',result)]
        else:
            result = r.output
            self.findings += len(r.findings)
            self.last_spans=spans_for(r.findings)
        self.applied.update(name for f in r.findings for name in f["rules"])
        if result != value:
            self.changed += 1
            names={name for f in r.findings for name in f["rules"]}
            if forced:names.add(forced["name"]+" (항목명 문맥)")
            self.locations.append({"location":location or f"텍스트 {self.units}","count":max(1,len(r.findings)),"rules":sorted(names),
                                   "mask_types":sorted({STYLES[s['type']]['label'] for s in self.last_spans}|{STYLES[f['mask_type']]['label'] for f in r.findings}|({STYLES[type_for(forced['category'])]['label']} if forced else set())),"mask_spans":list(self.last_spans)})
        if self.retain_verify_values:self.verify_values.append(result)
        return result

    def verify(self):
        for value in self.verify_values:
            self.check_cancel()
            if value.strip() and scan(value, self.rules).output != value:
                raise DocumentError("수정본 재검사에서 남은 위험이 탐지되어 파일 생성을 차단했습니다.")

def checked_zip(raw):
    archive = zipfile.ZipFile(io.BytesIO(raw))
    infos = archive.infolist()
    if len(infos)>3000 or len({x.filename for x in infos})!=len(infos) or sum(x.file_size for x in infos)>80*1024*1024:
        archive.close();raise DocumentError("문서 내부 구성이나 압축 해제 크기를 확인할 수 없습니다.")
    for info in infos:
        if info.filename.endswith((".xml",".rels")):
            try:read_xml(archive.read(info.filename))
            except Exception:archive.close();raise
    return archive

def read_xml(raw):
    from lxml import etree
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise DocumentError("외부 엔터티가 있는 문서는 처리할 수 없습니다.")
    root=etree.fromstring(raw, etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True, huge_tree=False))
    if root.getroottree().docinfo.doctype:raise DocumentError("외부 엔터티가 있는 문서는 처리할 수 없습니다.")
    return root

def paragraph_text(paragraph):
    parts=[]
    for item in paragraph.iter():
        if any(x.tag==W+"del" for x in item.iterancestors()):continue
        nearest=next(item.iterancestors(W+"p"), None)
        if nearest is not paragraph:continue
        if item.tag==W+"t":parts.append(item.text or "")
        elif item.tag==W+"tab":parts.append("\t")
        elif item.tag in (W+"br", W+"cr"):parts.append("\n")
    return "".join(parts)

def word_blocks(root):
    """Top-level paragraphs/tables plus text boxes, without duplication."""
    blocks=[]
    for child in root:
        if child.tag==W+"p":
            blocks.append(("paragraph",paragraph_text(child)))
            for nested in child.iter(W+"p"):
                if nested is not child:blocks.append(("paragraph",paragraph_text(nested)))
        elif child.tag==W+"tbl":
            rows=[]
            for row in child.findall(W+"tr"):
                cells=[]
                for cell in row.findall(W+"tc"):
                    cells.append("\n".join(paragraph_text(p) for p in cell.iter(W+"p")))
                rows.append(cells)
            if rows:blocks.append(("table",rows))
        elif child.tag not in (W+"sectPr", W+"del"):
            blocks.extend(word_blocks(child))
    return blocks

def format_word_run(run, bold=False, size=11):
    from docx.shared import Pt
    from docx.oxml.ns import qn
    run.font.name="Arial Narrow";run.font.size=Pt(size);run.bold=bold
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"),"LG스마트체 Regular")

def add_word_text(paragraph,text,spans,bold=False):
    from docx.shared import RGBColor
    for value,item in pieces(text,spans):
        run=paragraph.add_run(value);format_word_run(run,bold or bool(item))
        if item:run.font.color.rgb=RGBColor.from_string(STYLES[item['type']]['color'])

def clean_docx(raw, target, stats):
    from docx import Document
    from docx.shared import RGBColor
    with checked_zip(raw) as archive:
        names=archive.namelist()
        if "word/document.xml" not in names:raise DocumentError("Word 본문을 찾을 수 없습니다.")
        parts=[("word/document.xml","본문")]
        for name in sorted(names):
            base=Path(name).name
            if name.startswith("word/") and name.endswith(".xml") and (base.startswith("header") or base.startswith("footer") or base in ("footnotes.xml","endnotes.xml")):
                parts.append((name,"머리글" if base.startswith("header") else "바닥글" if base.startswith("footer") else "각주·미주"))
        doc=Document()
        doc.core_properties.author="";doc.core_properties.last_modified_by="";doc.core_properties.title="개인정보 처리 수정본"
        doc.core_properties.subject="자동 처리 결과 · 최종 검토 필요";doc.core_properties.comments=""
        heading=doc.add_paragraph();run=heading.add_run("개인정보 처리 수정본");format_word_run(run,True,17);run.font.color.rgb=RGBColor.from_string("A50034")
        p=doc.add_paragraph();format_word_run(p.add_run("텍스트·표 중심으로 재구성했습니다. 음성봇 제공 전 문맥을 확인하세요."))
        legend=doc.add_table(rows=1,cols=2);legend.style='Table Grid'
        legend.cell(0,0).text='마스킹 유형';legend.cell(0,1).text='색상 표시'
        for s in STYLES.values():
            cells=legend.add_row().cells;cells[0].text=s['label']
            r=cells[1].paragraphs[0].add_run('***');format_word_run(r,True);r.font.color.rgb=RGBColor.from_string(s['color'])
        for name,title in parts:
            xml=read_xml(archive.read(name));container=xml.find(W+"body") if name=="word/document.xml" else xml
            if container is None:continue
            if name!="word/document.xml":
                p=doc.add_paragraph();r=p.add_run(title);format_word_run(r,True,13);r.font.color.rgb=RGBColor.from_string("6B0030")
            previous_label=None
            for block_index,(kind,value) in enumerate(word_blocks(container),1):
                if kind=="paragraph":
                    cleaned=stats.clean(value,previous_label,f"{title} 문단 {block_index}")
                    p=doc.add_paragraph();add_word_text(p,cleaned,stats.last_spans)
                    previous_label=value if context_rule(value,stats.rules) else None
                else:
                    if sum(len(row) for row in value)>MAX_CELLS:raise DocumentError("Word 표가 너무 큽니다.")
                    width=max(len(row) for row in value)
                    table=doc.add_table(rows=len(value),cols=width);table.style="Table Grid"
                    # A two-column field/value form is distinguished from a header table.
                    plain_headers={"상담내용","비고","순번","내용","구분","상담일자","통화일자","상품","제품","상태"}
                    first=value[0]
                    is_header=len(first)>1 and all(context_rule(x,stats.rules) or label_key(x) in plain_headers for x in first if x.strip())
                    for ri,row in enumerate(value):
                        for ci,text in enumerate(row):
                            label=first[ci] if is_header and ri>0 and ci<len(first) else (row[ci-1] if ci>0 and context_rule(row[ci-1],stats.rules) else None)
                            cleaned=stats.clean(text,label,f"{title} 표 {block_index} · {ri+1}행 {ci+1}열")
                            cell=table.cell(ri,ci);cell.text="";add_word_text(cell.paragraphs[0],cleaned,stats.last_spans,is_header and ri==0)
                    previous_label=None
        omitted=sum(n.startswith(("word/media/","word/embeddings/")) for n in names)
        if omitted:stats.notes.append(f"그림·첨부 {omitted}개 제외: 텍스트만 검사하고 수정본에는 넣지 않았습니다.")
        stats.notes.append("Word는 본문·표·머리글·바닥글·각주·미주 텍스트를 새 DOCX로 구성합니다. 원래 쪽 배치·개체·주석·변경 이력·문서 속성·필드 명령·연결은 보존하지 않습니다.")
        stats.verify()
        doc.save(target)
        # Read the saved Word parts again to check the file, not just the in-memory model.
        with zipfile.ZipFile(target) as check:
            written=read_xml(check.read("word/document.xml"))
            for p in written.iter(W+"p"):
                text=paragraph_text(p)
                if text.strip() and scan(text,stats.rules).output!=text:
                    raise DocumentError("저장된 Word 수정본 재검사에 실패했습니다.")

def plain_value(value):
    if isinstance(value,(datetime,date)):return value.isoformat()
    if isinstance(value,float) and value.is_integer():return str(int(value))
    return str(value)

def clean_csv(raw,target,stats,first_row_header):
    matrix=list(csv.reader(io.StringIO(decode_text(raw)),strict=True))
    if not matrix:raise DocumentError("검사할 내용이 없는 파일입니다.")
    if sum(len(row) for row in matrix)>MAX_CELLS:raise DocumentError("CSV는 문서당 50,000셀까지 지원합니다.")
    output=io.StringIO(newline="");writer=csv.writer(output)
    headers=matrix[0]
    for i,row in enumerate(matrix):
        values=[]
        for j,value in enumerate(row):
            label=headers[j] if first_row_header and i>0 and j<len(headers) else None
            values.append(spreadsheet_safe(stats.clean(value,label,f"CSV {i+1}행 {j+1}열")))
        writer.writerow(values)
    stats.notes.append("CSV 전체 열을 검사합니다. 수식으로 실행될 수 있는 문자열에는 안전한 접두 문자를 붙입니다.")
    stats.verify();atomic_text(target,output.getvalue())

def process_document(source,target,rules,first_row_header=True,cancel=None,detail_progress=None):
    source=Path(source);target=Path(target)
    before=source.stat()
    from .xlsx_stream import MAX_FILE as MAX_XLSX,clean_xlsx_path
    suffix=source.suffix.lower()
    if before.st_size>(MAX_XLSX if suffix=='.xlsx' else MAX_FILE):raise DocumentError("Excel 파일 크기가 100MB를 초과합니다." if suffix=='.xlsx' else "파일 크기가 10MB를 초과합니다.")
    if source.resolve()==target.resolve():raise DocumentError("원본과 수정본 경로는 달라야 합니다.")
    raw=None if suffix=='.xlsx' else source.read_bytes()
    stats=Statistics(rules,cancel,detail_progress=detail_progress)
    stage=target.with_name(".stage-"+uuid.uuid4().hex+target.suffix)
    target.parent.mkdir(parents=True,exist_ok=True)
    try:
        suffix=source.suffix.lower()
        if suffix==".txt":
            cleaned=stats.clean(decode_text(raw));stats.verify();atomic_text(stage,cleaned)
        elif suffix==".csv":clean_csv(raw,stage,stats,first_row_header)
        elif suffix==".docx":clean_docx(raw,stage,stats)
        elif suffix==".xlsx":clean_xlsx_path(source,stage,stats,first_row_header)
        else:raise DocumentError("지원하지 않는 문서 형식입니다.")
        if stats.chars==0:raise DocumentError("검사 가능한 텍스트가 없는 문서입니다.")
        stats.check_cancel()
        after=source.stat()
        if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise DocumentError("읽는 중 원본이 변경되었습니다. 다시 검사하세요.")
        if target.exists():raise DocumentError("수정본이 이미 있습니다. 새 결과 폴더에서 실행하세요.")
        os.replace(stage,target)
        return {"status":"수정본 생성 · 검토 필요", "findings":stats.findings, "changed_units":stats.changed, "checked_units":stats.units,
                "rules":sorted(stats.applied),"notes":stats.notes,"output":target.name,"locations":stats.locations}
    finally:
        if stage.exists():stage.unlink()

def is_reparse(path):
    return bool(getattr(os.lstat(path),"st_file_attributes",0)&stat.FILE_ATTRIBUTE_REPARSE_POINT)

def inventory(source,output,recursive,extensions):
    source=Path(source).resolve();output=Path(output).resolve()
    if not source.is_dir() or source==Path(source.anchor):raise DocumentError("드라이브 전체 대신 개인 문서 폴더를 선택하세요.")
    if source==output:raise DocumentError("원본과 결과 폴더는 달라야 합니다.")
    if (source/OUTPUT_MARKER).exists():raise DocumentError("검사 결과 폴더 대신 원본 문서 폴더를 선택하세요.")
    if not extensions or not set(extensions)<=SUPPORTED:raise DocumentError("검사할 문서 형식을 선택하세요.")
    files=[];excluded={"미지원·선택 제외":0,"기존 결과 폴더":0,"바로가기·연결":0,"임시 파일":0,"읽기 불가":0};visited=0
    def walk_error(error):excluded["읽기 불가"]+=1
    for folder,dirs,names in os.walk(source,topdown=True,followlinks=False,onerror=walk_error):
        visited+=1
        if visited>10_000:raise DocumentError("하위 폴더가 너무 많습니다. 범위를 나누어 검사하세요.")
        allowed=[]
        for name in dirs:
            p=Path(folder)/name
            try:
                if is_reparse(p):excluded["바로가기·연결"]+=1
                elif p.resolve()==output or (p/OUTPUT_MARKER).exists():excluded["기존 결과 폴더"]+=1
                elif recursive:allowed.append(name)
            except OSError:excluded["읽기 불가"]+=1
        dirs[:]=allowed
        for name in names:
            p=Path(folder)/name
            try:
                if name.startswith("~$"):excluded["임시 파일"]+=1;continue
                if p.suffix.lower() not in extensions:excluded["미지원·선택 제외"]+=1;continue
                if is_reparse(p) or not p.resolve().is_relative_to(source):excluded["바로가기·연결"]+=1;continue
                files.append(p)
                if len(files)>MAX_FILES:raise DocumentError("한 번에 최대 500개 파일입니다. 범위를 나누어 검사하세요.")
            except OSError:excluded["읽기 불가"]+=1
        if not recursive:break
    return sorted(files,key=lambda p:str(p.relative_to(source)).casefold()),excluded

def write_report(folder,report,mapping):
    atomic_json(folder/"검사결과.json",report)
    atomic_text(folder/'마스킹_색상안내.txt',legend_text())
    protected=base64.b64encode(protect(json.dumps(mapping,ensure_ascii=False).encode())).decode()
    atomic_json(folder/"원본대조표.protected.json",{"protection":"Windows DPAPI current user","data":protected})
    text=io.StringIO(newline="");writer=csv.writer(text)
    writer.writerow(["문서번호","파일형식","처리상태","처리구간","수정본","적용기준","검토사항"])
    for r in report["results"]:
        writer.writerow([spreadsheet_safe(v) for v in [r["id"],r["extension"],r["status"],r.get("findings",0),r.get("output","")," / ".join(r.get("rules",[]))," / ".join(r.get("notes",[]))]])
    atomic_text(folder/"검사결과.csv",text.getvalue())
    lines=[f"폴더 개인정보 검사 결과 · v{VERSION}",report['at'],
           f"전체 {report['total']}개 / 수정본 {report['completed']}개 / 실패 {report['failed']}개 / 취소 {report['cancelled']}개",
           "자동 처리 결과입니다. 음성봇 제공 전 문맥·재식별 가능성을 확인하세요.",
           "문서별 처리내역 CSV에서 위치·유형·기준을 확인하세요. 원본 경로는 프로그램의 이전 결과 열기에서 확인합니다.","",legend_text(),""]
    for r in report['results']:
        lines.extend([f"{r['id']} · {r['extension']} · {r['status']} · 처리 {r.get('findings',0)}구간",
                      '수정본: '+(r.get('output') or '없음'),'검토: '+' / '.join(r.get('notes',[])),""])
    lines.append('대상 제외: '+' / '.join(f"{k} {v}개" for k,v in report['excluded'].items()))
    atomic_text(folder/'검사결과.txt','\n'.join(lines))


def scan_folder(source,output,rules,recursive=True,first_row_header=True,extensions=None,progress=None,cancel=None,detail_progress=None):
    extensions=set(SUPPORTED if extensions is None else extensions)
    files,excluded=inventory(source,output,recursive,extensions)
    if not files:raise DocumentError("선택 범위에 검사할 Word·Excel·TXT·CSV 파일이 없습니다.")
    root=Path(output).resolve();root.mkdir(parents=True,exist_ok=True)
    atomic_json(root/OUTPUT_MARKER,{"app_id":"STTPrivacyGuard","kind":"output-root"})
    folder=root/("검사_"+datetime.now(KST).strftime("%Y%m%d_%H%M%S")+"_"+uuid.uuid4().hex[:6]);folder.mkdir()
    atomic_json(folder/OUTPUT_MARKER,{"app_id":"STTPrivacyGuard","kind":"run","status":"running"})
    results=[];mapping={}
    for index,path in enumerate(files,1):
        ident=f"문서_{index:04}";mapping[ident]=str(path.resolve())
        record={"id":ident,"extension":path.suffix.lower(),"output":"","findings":0,"notes":[],"rules":[]}
        corrected_path=folder/(ident+"_수정본"+path.suffix.lower())
        details_path=folder/(ident+"_처리내역.csv")
        if cancel is not None and cancel.is_set():record["status"]="취소 · 수정본 없음"
        else:
            try:
                if is_reparse(path) or not path.resolve().is_relative_to(Path(source).resolve()):raise DocumentError("실행 중 바로가기·연결 파일로 바뀌어 제외했습니다.")
                detail=(lambda message:detail_progress(f'{ident} · {message}')) if detail_progress else None
                record.update(process_document(path,corrected_path,rules,first_row_header,cancel,detail))
                details=record.pop("locations",[])
                detail_stream=io.StringIO(newline="");detail_writer=csv.writer(detail_stream)
                detail_writer.writerow(["처리위치","처리구간","처리유형","적용기준","수정본 문자 위치·유형"])
                for detail in details:detail_writer.writerow([spreadsheet_safe(detail["location"]),detail["count"],spreadsheet_safe(' / '.join(detail['mask_types'])),spreadsheet_safe(" / ".join(detail["rules"])),spreadsheet_safe(detail_text(detail['mask_spans']))])
                record["detail_file"]=ident+"_처리내역.csv"
                atomic_text(details_path,detail_stream.getvalue())
            except InterruptedError:record["status"]="취소 · 수정본 없음"
            except (DocumentError,ScanError) as exc:record.update(status="검사 실패 · 수정본 없음",notes=[str(exc)])
            except Exception:record.update(status="검사 실패 · 수정본 없음",notes=["문서를 읽거나 저장할 수 없습니다. 암호·손상·접근 권한·지원 형식을 확인하세요."])
        if record["status"]!="수정본 생성 · 검토 필요":
            # Only this run's fixed, generated paths can be removed; never a source.
            for generated in (corrected_path,details_path):
                if generated.resolve().parent!=folder.resolve():raise DocumentError("결과 파일 경로를 확인할 수 없습니다.")
                generated.unlink(missing_ok=True)
            record.update(output="",findings=0,rules=[])
            for key in ("detail_file","locations","changed_units","checked_units"):record.pop(key,None)
        results.append(record)
        if progress:progress(index,len(files))
    report={"program_version":VERSION,"at":now(),"rules_version":fingerprint(rules),"extensions":sorted(extensions),"recursive":recursive,"first_row_header":first_row_header,"total":len(files),"completed":sum(bool(r["output"]) for r in results),"failed":sum("실패" in r["status"] for r in results),"cancelled":sum("취소" in r["status"] for r in results),"excluded":excluded,"results":results}
    write_report(folder,report,mapping)
    atomic_json(folder/OUTPUT_MARKER,{"app_id":"STTPrivacyGuard","kind":"run","status":"cancelled" if report["cancelled"] else "complete"})
    return {"folder":str(folder),"report":report,"mapping":mapping}

def load_folder_result(folder):
    folder=Path(folder).resolve()
    if not (folder/OUTPUT_MARKER).exists():raise DocumentError("이 프로그램이 생성한 검사 결과 폴더를 선택하세요.")
    marker=json.loads((folder/OUTPUT_MARKER).read_text("utf-8"))
    if marker.get("status") not in ("complete","cancelled"):raise DocumentError("아직 보고서가 완성되지 않은 검사 폴더입니다.")
    report=json.loads((folder/"검사결과.json").read_text("utf-8"))
    envelope=json.loads((folder/"원본대조표.protected.json").read_text("utf-8"))
    mapping=json.loads(protect(base64.b64decode(envelope["data"]),True))
    return {"folder":str(folder),"report":report,"mapping":mapping}
