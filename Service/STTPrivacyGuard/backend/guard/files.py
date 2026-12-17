from __future__ import annotations
import csv
import io
import json
import os
import uuid
from pathlib import Path
from .engine import scan, ScanError
from .storage import now
from . import VERSION
from .masking import STYLES, spans_for, labels_for, detail_text, legend_text

MAX_FILE = 10 * 1024 * 1024
MAX_ROWS = 5000
MAX_TOTAL_TEXT = 5_000_000
HEADERS = ["순번", "원본행", "처리상태", "탐지구간수", "적용기준", "검토사항", "검사기준버전", "처리유형", "수정본 문자 위치·유형", "처리내용"]
SAMPLE = "[상담사] 성함을 확인하겠습니다.\n[고객] 이름은 홍길동입니다. 연락처는 010-2345-6789입니다.\n[고객] 주소는 서울시 강남구 테헤란로 123 101동 1203호입니다.\n[상담사] 제품의 전원이 켜지지 않는 증상이 맞으신가요?\n[고객] 네. 전원 버튼을 눌러도 반응이 없습니다."

def read_text(path):
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for encoding in ("utf-8-sig", "cp949", "utf-16"):
        try:
            return raw.decode(encoding)
        except UnicodeError:
            pass
    raise ValueError("문자 인코딩을 읽을 수 없습니다. UTF-8 CSV 또는 TXT로 저장하세요.")

def read_records(path):
    path = Path(path)
    if path.stat().st_size > MAX_FILE:
        raise ValueError("입력 파일은 10MB 이하로 나누어 주세요.")
    suffix = path.suffix.lower()
    notes = []
    if suffix == ".txt":
        return [(1, read_text(path))], ["TXT 전체를 상담 한 건으로 검사합니다."]
    if suffix == ".csv":
        matrix = list(csv.reader(io.StringIO(read_text(path)), strict=True))
    elif suffix == ".xlsx":
        import openpyxl
        import zipfile
        with zipfile.ZipFile(path) as archive:
            if sum(x.file_size for x in archive.infolist()) > 80 * 1024 * 1024:
                raise ValueError("압축 해제 후 파일 크기가 너무 큽니다.")
        book = openpyxl.load_workbook(path, read_only=True, data_only=False, keep_links=False)
        try:
            if "상담STT" not in book.sheetnames:
                raise ValueError("XLSX에는 '상담STT' 시트와 '상담내용' 열이 필요합니다.")
            sheet = book["상담STT"]
            if sheet.max_row > MAX_ROWS+1 or sheet.max_column > 30:
                raise ValueError("최대 5,000건·30열까지 지원합니다. 불필요한 빈 영역을 제거하세요.")
            matrix = []
            for row in sheet.iter_rows():
                if any(c.data_type == "f" for c in row):
                    raise ValueError("수식 셀은 검사할 수 없습니다. 값으로 붙여넣은 파일을 사용하세요.")
                matrix.append(["" if c.value is None else str(c.value) for c in row])
            if len(book.sheetnames) > 1:
                notes.append("'상담STT' 시트만 검사합니다. 다른 시트는 결과에 포함하지 않습니다.")
        finally:
            book.close()
    else:
        raise ValueError("지원 파일은 CSV, XLSX, TXT입니다. 스캔 문서·음성 파일·XLS는 지원하지 않습니다.")
    if len(matrix) < 2:
        raise ValueError("파일에 헤더와 검사할 상담 내용이 필요합니다.")
    headers = [str(x).strip() for x in matrix[0]]
    cols = [i for i, h in enumerate(headers) if h in ("상담내용", "stt_text")]
    if len(cols) != 1:
        raise ValueError("첫 행에 '상담내용' 또는 'stt_text' 열이 정확히 하나 필요합니다.")
    if len(matrix)-1 > MAX_ROWS:
        raise ValueError("파일당 최대 5,000건입니다.")
    col = cols[0]
    records = []
    for i, row in enumerate(matrix[1:], 2):
        if len(row) != len(headers):
            raise ValueError(f"{i}행의 열 수가 헤더와 다릅니다. CSV의 따옴표·쉼표를 확인하세요.")
        records.append((i, row[col]))
    if sum(len(t) for _, t in records) > MAX_TOTAL_TEXT:
        raise ValueError("파일 전체 상담 내용은 500만 자 이하로 나누어 주세요.")
    if len(headers) > 1:
        notes.append("상담내용 열만 검사합니다. 관리번호를 포함한 다른 열과 원문은 결과 파일에 복사하지 않습니다.")
    return records, notes

def batch_scan(records, rules, progress=None, cancel=None):
    results = []
    for i, (source_row, content) in enumerate(records, 1):
        if cancel and cancel.is_set():
            raise InterruptedError("사용자가 검사를 취소했습니다. 부분 결과는 저장하지 않습니다.")
        if not content.strip():
            result = {"output": "", "findings": [], "status": "입력 없음", "review": ["빈 상담 내용"], "rules_version": "", "active_rules": 0, "inactive_rules": 0}
        else:
            try:
                result = scan(content, rules).safe_dict()
            except ScanError:
                result = {"output": "", "findings": [], "status": "검사 실패 · 출력 차단", "review": ["검사식·시간 제한·입력 길이를 확인하고 다시 검사하세요."], "rules_version": "", "active_rules": 0, "inactive_rules": 0}
        result.update(index=i, source_row=source_row)
        results.append(result)
        if progress:
            progress(i, len(records))
    return results

def spreadsheet_safe(value):
    value = str(value)
    # Also guard whitespace-prefixed Excel formulas.
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r")) else value

def atomic_text(path, content, encoding="utf-8-sig"):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / (".write-" + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding=encoding, newline="") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()

def save_template(path):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["관리번호", "상담내용"])
    writer.writerow(["예시-001", SAMPLE])
    writer.writerow(["예시-002", "[고객] 공일공 이삼사오 육칠팔구로 연락 주세요. 제품 설치 방법을 안내해 주세요."])
    atomic_text(path, stream.getvalue())

def export_results(path, results, notes=None):
    path = Path(path)
    if not results:
        raise ValueError("저장할 검사 결과가 없습니다.")
    if path.suffix.lower() == ".json":
        atomic_text(path, json.dumps({"program_version": VERSION, "exported_at": now(), "notice": "자동 치환 결과입니다. 음성봇 제공 전 문맥과 재식별 위험을 최종 확인하세요.", "notes": notes or [], "masking_legend":STYLES,"results": results}, ensure_ascii=False, indent=2), "utf-8")
    elif path.suffix.lower() == ".txt":
        parts = [f"음성봇 STT 개인정보 검증 v{VERSION}\n자동 치환 결과 · 음성봇 제공 전 최종 검토 필요\n"]
        for r in results:
            parts.append(f"[{r.get('index', 1)} / 원본행 {r.get('source_row', 1)}] {r['status']}\n{r['output']}\n검토: {' / '.join(r['review'])}\n기준: {r['rules_version']}\n처리유형: {' / '.join(labels_for(r['findings']))}\n{detail_text(spans_for(r['findings']))}\n")
        parts.append(legend_text())
        atomic_text(path, "\n".join(parts))
    elif path.suffix.lower() == ".csv":
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(HEADERS)
        for r in results:
            row = [r.get("index", 1), r.get("source_row", 1), r["status"], len(r["findings"]),
                   " / ".join(sorted({name for f in r["findings"] for name in f["rules"]})), " / ".join(r["review"]), r["rules_version"], ' / '.join(labels_for(r['findings'])),detail_text(spans_for(r['findings'])),r["output"]]
            writer.writerow([spreadsheet_safe(x) for x in row])
        atomic_text(path, stream.getvalue())
    else:
        raise ValueError("결과는 CSV, TXT 또는 JSON으로 저장하세요.")
