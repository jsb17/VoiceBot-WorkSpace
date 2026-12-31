from __future__ import annotations
import hashlib
import json
import time
import unicodedata
from bisect import bisect_left
from dataclasses import dataclass, asdict
import regex
from .redaction import MASK, replacement, content_spans
from .masking import type_for

MAX_TEXT = 100_000
MAX_RULES = 300
TIMEOUT = 0.10
WALL_TIMEOUT = 0.50
ENGINE_REVISION = '2026-11-11.3'
MAX_CANDIDATES = 20_000

# Only the shipped heuristic uses these exclusions. Explicit administrator rules
# are never bypassed. Keep this list finite: a suffix is not proof of a name.
NON_NAMES = frozenset('하시는 하신 하는 하실 하세요 고객 고객분 기사 기사분 선생 선생님 상담사 상담원 담당자 담당 기사님 고객님 지금 기능 설정 제품 사용 전원 표시 확인 부분 방식 방법 경우 상태 시간 위함 의미 말씀 이름 성함 성명 연락 주소 배송 문의 안내 접수 신청 설명 이용 연결 설치 변경 등록 선택 문제 정보 고객센터'.split())
NAME_REQUESTS = frozenset('말씀 말씀해 말씀해주 말씀해주세요 확인 확인해 확인하고 알려 알려주 알려주세요 어떻게 뭔가요 무엇 누구 고객 고객님 성함 이름 등록 변경 수정 부탁 부탁드려'.split())

def is_generic_name(rule, candidate):
    if not rule.get('builtin') or rule.get('kind') != 'regex':return False
    from .rules import BASE_RULES
    original = next((r for r in BASE_RULES if r['id']==rule['id']), None)
    if not original or original['pattern']!=rule['pattern']:return False
    return (rule['id']=='name-suffix' and candidate in NON_NAMES) or (rule['id']=='name-prefix' and candidate in NAME_REQUESTS)

class ScanError(ValueError):
    pass

def canonical(value):
    return unicodedata.normalize("NFKC", value).strip().casefold()

def validate_rule(rule):
    if not str(rule.get("name", "")).strip() or len(rule["name"]) > 70:
        raise ValueError("기준명은 1~70자입니다.")
    if rule.get("kind") not in ("literal", "regex"):
        raise ValueError("검사 방식이 올바르지 않습니다.")
    pat = rule.get("pattern", "")
    if not isinstance(pat, str) or not pat.strip() or len(pat) > 1000:
        raise ValueError("검사식은 1~1,000자입니다.")
    rep = replacement(rule.get("replacement", ""))
    # User-authored replacements cannot re-insert matched secrets or personal names.
    if rep not in (MASK, ""):
        raise ValueError("정해진 치환 표현 또는 완전 삭제를 선택하세요.")
    rule["replacement"] = rep
    if rule["kind"] == "regex":
        try:
            compiled = regex.compile(pat, regex.IGNORECASE | regex.VERSION1)
            for sample in ("", "a", "가", " ", "abc 123", "a" * 4000 + "!"):
                for match in compiled.finditer(sample, timeout=TIMEOUT):
                    if match.start() == match.end():
                        raise ValueError("빈 문자열을 탐지하는 검사식은 사용할 수 없습니다.")
        except (regex.error, TimeoutError) as exc:
            raise ValueError("검사식이 잘못되었거나 실행 시간이 너무 깁니다.") from exc
    return rule

def fingerprint(rules):
    return hashlib.sha256(json.dumps({'engine':ENGINE_REVISION,'rules':rules}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]

def criterion_name_key(value):
    return ''.join(c for c in canonical(value)
                   if not c.isspace() and unicodedata.category(c) != 'Cf')

def criterion_name_terms(value):
    # A combined label explicitly lists separate criteria, e.g. 비밀번호·인증번호.
    # Match whole terms, not arbitrary substrings such as 비밀번호 안내 문구.
    normalized_name = unicodedata.normalize('NFKC', value)
    parts = [normalized_name] + regex.split(r'[·ㆍ/|,，、;()\[\]{}]+', normalized_name)
    return {key for part in parts if (key := criterion_name_key(part))}

def duplicate_checks(candidate, existing, exclude_id=None):
    validate_rule(candidate)
    findings = []
    for old in existing:
        if old["id"] == exclude_id:
            continue
        old_terms = criterion_name_terms(old['name'])
        new_terms = criterion_name_terms(candidate['name'])
        same_name = bool(old_terms & new_terms)
        keyword_name_overlap = (
            candidate['kind'] == 'literal' and criterion_name_key(candidate['pattern']) in old_terms
        ) or (
            old['kind'] == 'literal' and criterion_name_key(old['pattern']) in new_terms
        )
        same_pattern = old["kind"] == candidate["kind"] and (
            canonical(old["pattern"]) == canonical(candidate["pattern"]) if old["kind"] == "literal" else old["pattern"].strip() == candidate["pattern"].strip())
        if same_name or same_pattern or keyword_name_overlap:
            findings.append({"level": "차단", "id": old["id"], "name": old["name"],
                             "reason": "같은 기준명 또는 포함된 기준 항목명" if same_name else "동일 검사식" if same_pattern else "기존 기준 항목과 같은 키워드", "conflict": old["replacement"] != candidate["replacement"]})
            continue
        samples = [s for s in (candidate.get("example", ""), old.get("example", "")) if s]
        try:
            for sample in samples:
                a = matches_for(sample, candidate)
                b = matches_for(sample, old)
                if any(x[0] < y[1] and y[0] < x[1] for x in a for y in b):
                    findings.append({"level": "검토", "id": old["id"], "name": old["name"], "reason": "예시 탐지 구간 겹침", "conflict": old["replacement"] != candidate["replacement"]})
                    break
        except ScanError:
            findings.append({"level": "차단", "id": old["id"], "name": old["name"], "reason": "비교 중 검사 실패", "conflict": False})
    return findings

def normalized(text):
    chars, mapping = [], []
    for i, c in enumerate(text):
        if unicodedata.category(c) == "Cf" or (unicodedata.category(c) == "Cc" and c not in "\n\t\r"):
            continue
        for normalized_char in unicodedata.normalize("NFKC", c):
            chars.append(normalized_char)
            mapping.append(i)
    base = "".join(chars)
    digit = dict(zip("영공일이삼사오육칠팔구", "00123456789"))
    # Only long numeral phrases; preserve original offsets for safe replacement.
    for match in regex.finditer(r"(?<![가-힣\d])(?:[영공일이삼사오육칠팔구\d][\s\-·,]*){7,25}", base, timeout=TIMEOUT):
        for pos in range(match.start(), match.end()):
            if chars[pos] in digit:
                chars[pos] = digit[chars[pos]]
            elif chars[pos] in ",·":
                chars[pos] = " "
    return "".join(chars), mapping

def matches_for(text, rule):
    pat = regex.escape(unicodedata.normalize("NFKC", rule["pattern"]).strip()) if rule["kind"] == "literal" else rule["pattern"]
    try:
        compiled = regex.compile(pat, regex.IGNORECASE | regex.VERSION1)
        matches = []
        # Charge this worker's CPU time, not OS scheduling delays while other
        # programs are busy. A separate regex wall limit still bounds a single
        # pathological search that never yields a match.
        deadline = time.thread_time() + TIMEOUT
        for offset, stop in content_spans(text, ignore_masks=True):
            segment = text[offset:stop]
            sentence_boundaries = [-1] + [i for i,c in enumerate(segment) if c in "\n.!?"] + [len(segment)] if rule.get("scope") == "sentence" else None
            remaining = deadline-time.thread_time()
            if remaining <= 0: raise TimeoutError()
            for m in compiled.finditer(segment, timeout=WALL_TIMEOUT):
                if time.thread_time()>deadline:raise TimeoutError()
                group = "pii" if "pii" in compiled.groupindex else 0
                start, end = m.span(group)
                if start < 0 or start == end:
                    raise ScanError("검사식이 빈 탐지 구간을 반환했습니다. 관리자에서 수정하세요.")
                if is_generic_name(rule, segment[start:end]):continue
                if sentence_boundaries is not None:
                    index = bisect_left(sentence_boundaries, start)
                    start = sentence_boundaries[index-1]+1
                    end = sentence_boundaries[bisect_left(sentence_boundaries, end)]
                matches.append((offset+start, offset+end))
                if len(matches) > 5000:
                    raise ScanError("탐지 건수가 너무 많습니다. 내용을 나누어 검사하세요.")
            if time.thread_time()>deadline:raise TimeoutError()
        return matches
    except (regex.error, TimeoutError) as exc:
        raise ScanError("검사 기준 실행 실패: " + rule["name"] + " (시간 제한 또는 잘못된 검사식)") from exc

@dataclass
class ScanResult:
    output: str
    findings: list
    status: str
    review: list
    rules_version: str
    active_rules: int
    inactive_rules: int
    elapsed_ms: int

    def safe_dict(self):
        return asdict(self)

def scan(text, rules, cancel=None):
    if not isinstance(text, str) or not text.strip():
        raise ScanError("검사할 상담 내용을 입력하세요.")
    if len(text) > MAX_TEXT:
        raise ScanError("한 건은 100,000자 이하로 나누어 검사하세요.")
    active = [r for r in rules if r.get("enabled")]
    if not active or len(rules) > MAX_RULES:
        raise ScanError("사용 중인 검사 기준 수를 확인하세요. 1~300개 기준을 지원합니다.")
    started = time.monotonic()
    candidates = []
    result_text = text
    origin = list(range(len(text)))
    findings = []
    # Inspect the actual result, keeping the fixed markers as opaque boundaries.
    # Newly exposed risks (including digit joins after deletion) are masked too.
    for attempt in range(5):
        base, mapping = normalized(result_text)
        fresh=[]
        for r in active:
            if cancel is not None and cancel.is_set():raise InterruptedError()
            for start, end in matches_for(base, r):
                offsets=[p for p in origin[mapping[start]:mapping[end-1]+1] if p is not None]
                if not offsets:raise ScanError('재검사 탐지 위치를 확인할 수 없어 내보내기를 차단했습니다.')
                fresh.append({"start":min(offsets),"end":max(offsets)+1,"rule_id":r['id'],"name":r['name'],"category":r['category'],"replacement":replacement(r['replacement']),"priority":r['priority'],"review":r.get('review',False)})
                if len(candidates)+len(fresh)>MAX_CANDIDATES:raise ScanError('한 건의 탐지 구간이 너무 많습니다. 내용을 나누어 검사하세요.')
        if not fresh:break
        if attempt==4:raise ScanError('반복 재검사에서 위험이 계속 탐지되어 내보내기를 차단했습니다. 기준을 확인하세요.')
        candidates.extend(fresh)
        next_text,findings,origin = render_masks(text,candidates)
        if next_text==result_text:raise ScanError('재검사 위험을 처리할 수 없어 내보내기를 차단했습니다.')
        result_text=next_text
    reviews = ["문맥·다른 정보와의 결합에 따른 재식별 가능성은 사람이 최종 확인해야 합니다."]
    if any(x["review"] for x in candidates):
        reviews.append("이름·주소·민감 문장·숫자 후보가 포함되어 의미 보존과 과잉 삭제를 확인하세요.")
    inactive = len(rules)-len(active)
    if inactive:
        reviews.append(f"관리자가 OFF로 설정한 {inactive}개 기준은 검사에서 제외되었습니다.")
    if regex.search(r"(?:골뱅이|닷컴|뒷자리|앞자리|생년|성함|주소|전화번호)", result_text):
        reviews.append("구술·부분 식별정보 표현이 남아 있습니다. 분리된 발화와 전후 문맥을 확인하세요.")
    return ScanResult(result_text, findings, "처리 완료 · 검토 필요" if findings else "미탐지 · 검토 필요", reviews,
                      fingerprint(rules), len(active), inactive, int((time.monotonic()-started)*1000))

def render_masks(text,candidates):
    candidates=sorted(candidates,key=lambda x:(x['start'],x['end']))
    groups = []
    for f in candidates:
        if groups and f["start"] < groups[-1]["end"]:
            group = groups[-1]
            group["end"] = max(group["end"], f["end"])
            group["items"].append(f)
        else:
            groups.append({"start": f["start"], "end": f["end"], "items": [f]})
    output, pos, findings, origin = [], 0, [], []
    for group in groups:
        winner = max(group["items"], key=lambda x: (x["priority"], x["end"]-x["start"]))
        output.extend([text[pos:group["start"]], winner["replacement"]])
        origin.extend(range(pos,group['start']))
        origin.extend([None]*len(winner['replacement']))
        pos = group["end"]
        findings.append({"start": group["start"], "end": group["end"],
                         "primary_category": winner["category"], "mask_type": type_for(winner["category"]),
                         "categories": sorted({x["category"] for x in group["items"]}),
                         "rules": sorted({x["name"] for x in group["items"]}),
                         "rule_ids": sorted({x["rule_id"] for x in group["items"]}),
                         "replacement": winner["replacement"]})
    output.append(text[pos:])
    origin.extend(range(pos,len(text)))
    return ''.join(output),findings,origin
