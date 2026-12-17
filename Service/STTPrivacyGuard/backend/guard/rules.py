"""Local implementations inspired by public taxonomies, not vendor detectors."""
from copy import deepcopy

SOURCES = [
    {"id": "google", "name": "Google Cloud Sensitive Data Protection", "date": "2026-11-03 확인",
     "url": "https://docs.cloud.google.com/sensitive-data-protection/docs/infotypes-reference",
     "note": "공개 infoType 분류 참고. Google API·Google 탐지 엔진을 사용하거나 동등 성능을 인증받은 제품이 아닙니다."},
    {"id": "pipc", "name": "개인정보보호위원회 가명정보 처리 가이드라인", "date": "2026.3. / 2026-11-03 확인",
     "url": "https://www.privacy.go.kr/front/bbs/bbsView.do?bbsNo=BBSMSTR_000000000049&bbscttNo=20877",
     "note": "개인 식별 및 재식별 위험 검토를 위한 참고 자료. 치환만으로 익명정보 또는 적법성을 판정하지 않습니다."},
    {"id": "local", "name": "상담 STT 보완 기준", "date": "2026-11-03 작성",
     "url": "", "note": "한국어 상담의 문맥·숫자 읽기·고객 식별자를 보완하는 제품 자체 기준입니다."}
]

def rule(i, name, category, pattern, replacement, source, reference, example, note, priority=60, review=False):
    return dict(id=i, name=name, category=category, kind="regex", pattern=pattern,
                replacement="***" if replacement else "", source=source, reference=reference, example=example,
                note=note, priority=priority, review=review, enabled=True, builtin=True)

BASE_RULES = [
 rule("kr-rrn", "주민·외국인 등록번호", "고유식별정보", r"(?<!\d)\d{6}[\s-]?[1-8]\d{6}(?!\d)", "[고유식별정보 삭제]", "google", "KOREA_RRN", "주민번호 900101-1234567", "전체 번호 형태를 탐지합니다. 체크섬 오류여도 보수적으로 처리합니다.", 100),
 rule("phone", "전화·휴대전화", "연락처", r"(?<!\d)(?:\+82[\s.-]?(?:0)?|0)(?:1[016789]|2|[3-6]\d|70)[\s().-]*\d{3,4}[\s.-]*\d{4}(?!\d)", "[연락처 삭제]", "google", "PHONE_NUMBER", "연락처 010-2345-6789", "국내 전화 및 +82 형태. 한글 숫자 읽기는 공통 정규화에서 보완합니다.", 90),
 rule("email", "이메일", "연락처", r"[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+", "[이메일 삭제]", "google", "EMAIL_ADDRESS", "sample@example.test", "이메일 주소 형식. '골뱅이·닷' 등 구술 표현은 별도 문맥 검토가 필요합니다.", 90),
 rule("passport", "대한민국 여권번호", "고유식별정보", r"(?<![A-Z0-9])(?:[MSROD]\d{8}|[MSROD]\d{3}[A-Z]\d{4})(?![A-Z0-9])", "[여권번호 삭제]", "google", "KOREA_PASSPORT", "M12345678", "구형·차세대 여권번호 형태. 국가별 모든 여권을 지원하지 않습니다.", 95),
 rule("driver", "운전면허번호", "고유식별정보", r"(?<!\d)\d{2}[\s-]\d{2}[\s-]\d{6}[\s-]\d{2}(?!\d)", "[면허번호 삭제]", "google", "KOREA_DRIVERS_LICENSE_NUMBER", "11-22-123456-78", "구분자가 있는 국내 번호 형태.", 95),
 rule("card", "카드번호 후보", "금융정보", r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)", "[금융번호 삭제]", "google", "CREDIT_CARD_NUMBER", "4111 1111 1111 1111", "13~19자리 숫자 후보를 보수적으로 처리합니다. 카드 유효성을 확인하는 기능은 아닙니다.", 75, True),
 rule("bank", "계좌번호 문맥", "금융정보", r"(?:계좌(?:번호)?|입금\s*계좌|통장\s*번호)\s*(?:는|은|가|이|:|：)?\s*(?P<pii>\d[\d\s-]{5,30}\d)", "[계좌번호 삭제]", "google", "FINANCIAL_ACCOUNT_NUMBER", "계좌번호 123-456-789012", "계좌 표지 뒤의 번호를 처리합니다. 은행명 없이 말한 짧은 번호는 놓칠 수 있습니다.", 90),
 rule("name-prefix", "성명 표지 뒤 이름", "이름", r"(?:성함|성명|이름|명의자|예금주|고객명)\s*(?:은|는|이|가|:|：)?\s*(?P<pii>[가-힣]{2,5}|[A-Z][A-Z'-]*(?:[ \t]+[A-Z][A-Z'-]*){0,5})(?=\s|[,.!?]|입니다|이고|고요|이요|이에요|예요|$)", "[이름 삭제]", "google", "PERSON_NAME", "성함은 홍길동입니다.", "이름 표지 문맥 중심. 실제 이름 전체를 판별하는 AI 모델이 아닙니다.", 85, True),
 rule("name-suffix", "호칭·자기소개 이름", "이름", r"(?<![가-힣])(?P<pii>[김이박최정강조윤장임한오서신권황안송전홍유고문양손배백허남심노하곽성차주우구민진류나지엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예봉사부황보남궁선우독고][가-힣]{1,3})(?=\s*(?:고객님|고객분|선생님|님|씨)|입니다[.!\s]|이라고\s*(?:합니다|해요))", "[이름 삭제]", "local", "한국어 호칭·자기소개", "홍길동 고객님", "흔한 한국 성씨 기반 후보. 성씨·외국 이름·별칭 누락 및 일반 단어 오탐 가능.", 80, True),
 rule("address-context", "주소 표지 뒤 상세주소", "주소", r"(?:주소(?:지)?|배송지|거주지)\s*(?:는|은|:|：)?\s*(?P<pii>[^\n.!?]{4,120})", "[주소 삭제]", "google", "STREET_ADDRESS", "주소는 서울시 강남구 테헤란로 123 101동 1203호입니다.", "주소 안내 문장을 넓게 처리합니다. 일반 배송 문의도 검토 대상으로 잡힐 수 있습니다.", 80, True),
 rule("address-shape", "도로명·지번 상세주소", "주소", r"(?<![가-힣])(?:[가-힣]{2,12}(?:특별시|광역시|특별자치시|특별자치도|시|도)\s+)?(?:[가-힣]{1,10}(?:시|군|구)\s+)?[가-힣0-9·]{2,20}(?:로|길|동|읍|면)\s*\d[가-힣0-9\s,-]{0,55}", "[주소 삭제]", "google", "STREET_ADDRESS", "서울시 강남구 테헤란로 123", "숫자가 이어지는 주소 형태. 단독 건물명·지역 조합에 의한 식별은 수동 검토가 필요합니다.", 70, True),
 rule("birth", "생년월일 문맥", "생년월일", r"(?:생년월일|생일|출생일)\s*(?:은|는|:|：)?\s*(?P<pii>\d{2,4}(?:\s*[년./-]\s*\d{1,2}\s*[월./-]\s*\d{1,2}\s*일?|\d{2,4}))", "[생년월일 삭제]", "google", "DATE_OF_BIRTH", "생년월일은 1990년 1월 1일", "생년월일 표지 뒤 날짜. 모든 날짜를 무조건 개인정보로 판단하지 않습니다.", 90),
 rule("customer-id", "고객·주문·회원 식별번호", "업무식별정보", r"(?:고객\s*번호|주문\s*번호|회원\s*(?:번호|아이디|ID)|상담\s*번호|접수\s*번호)\s*(?:은|는|:|：)?\s*(?P<pii>[A-Z0-9_-]{4,50})", "[업무식별번호 삭제]", "local", "상담 업무 식별자", "주문번호 AB123456", "개인과 연결될 수 있는 업무 식별자. 회사별 형식은 관리자 기준으로 보완합니다.", 85),
 rule("secret", "비밀번호·인증번호", "인증정보", r"(?:비밀번호|인증\s*번호|일회용\s*번호|OTP|비밀\s*번호)\s*(?:은|는|:|：)?\s*(?P<pii>[^\s,.!?]{3,80})", "[인증정보 삭제]", "local", "인증 비밀정보", "인증번호는 123456", "인증정보 표지 뒤 값을 처리합니다.", 98),
 rule("sensitive", "건강·신념 등 민감 문장", "민감정보 후보", r"진단받|진단\s*받|치료\s*중|장애\s*등급|질병|병력|우울증|당뇨|암\s*환자|종교는|정당\s*가입|성생활|성적\s*지향", "[민감정보 관련 문장 삭제]", "pipc", "민감정보·재식별 위험 검토", "저는 당뇨 치료 중입니다.", "한정된 키워드가 있는 문장을 처리합니다. 모든 민감정보·진료정보를 탐지하지는 못합니다.", 110, True),
 rule("ipv4", "IP 주소 후보", "온라인식별정보", r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", "[IP주소 삭제]", "google", "IP_ADDRESS", "192.0.2.10", "IPv4 형태 후보. 숫자 범위 및 개인 관련성을 별도로 검토해야 합니다.", 70, True),
 rule("long-number", "긴 숫자·한글 숫자 보완", "숫자식별정보 후보", r"(?<!\d)\d(?:[\s-]*\d){6,24}(?!\d)", "[숫자정보 삭제]", "local", "STT 숫자 읽기 보완", "공일공 이삼사오 육칠팔구", "7~25자리 숫자를 보수적으로 처리합니다. 금액·일련번호도 잡힐 수 있습니다.", 40, True),
]
BASE_RULES.append(rule('address-unit','동·호수 상세주소 후보','주소',r'(?<![가-힣\d])\d{1,4}\s*동\s*[,\-]?\s*\d{1,5}\s*호','***','local','STT 상세주소 보완','101동 1203호','주소 표지가 이미 가려진 뒤 남아 있는 동·호수 조합을 처리합니다. 예시 주소도 잡힐 수 있어 문맥을 확인하세요.',75,True))
next(r for r in BASE_RULES if r["id"] == "sensitive")["scope"] = "sentence"
next(r for r in BASE_RULES if r['id']=='name-suffix')['note']+=' 상담 역할·일반 안내 표현은 한정된 제외 목록으로 보완하며 관리자 직접 기준에는 적용하지 않습니다.'
for _rule in BASE_RULES:
    if _rule["id"] in {"name-prefix","phone","email","kr-rrn","passport","driver","bank","card","address-context","birth","customer-id","secret"}:
        _rule["note"] += " 폴더 문서 검사에서는 알려진 표·열의 항목명 문맥도 적용합니다."

def defaults():
    return deepcopy(BASE_RULES)
