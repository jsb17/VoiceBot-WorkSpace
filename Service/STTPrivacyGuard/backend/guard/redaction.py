"""One output marker; STT speaker labels are structural boundaries."""
import re

MASK = '***'
LEGACY_MARKERS = frozenset('[%s 삭제]' % name for name in (
    '개인정보','이름','연락처','주소','업무식별번호','고유식별정보','이메일','여권번호',
    '면허번호','금융번호','계좌번호','생년월일','인증정보','민감정보 관련 문장','IP주소','숫자정보'))
SPEAKER = re.compile(r'\[(?:고객|상담사)\]')
KNOWN_MASKS = frozenset({'[주소]', '[고객명]', '[가족명]', '[전화번호]', '[이름]', '[연락처]', '[성명]', '[이메일]'} | set(LEGACY_MARKERS))
BOUNDARY = re.compile(r'\[(?:고객|상담사)\]|\*{3}|' + '|'.join(re.escape(s) for s in sorted(KNOWN_MASKS)))

def replacement(value):
    return MASK if value in LEGACY_MARKERS else value

def content_spans(text, ignore_masks=False):
    cursor = 0
    for match in (BOUNDARY if ignore_masks else SPEAKER).finditer(text):
        if cursor < match.start(): yield cursor, match.start()
        cursor = match.end()
    if cursor < len(text): yield cursor, len(text)

def mask_field(text, marker):
    """Apply a field-label rule without deleting speaker labels inside the field."""
    marker = replacement(marker)
    if not SPEAKER.search(text): return marker
    output=[]; cursor=0
    for start,end in content_spans(text):
        output.append(text[cursor:start])
        value=text[start:end]
        output.append((value[:len(value)-len(value.lstrip())]+marker+value[len(value.rstrip()):]) if value.strip() else value)
        cursor=end
    output.append(text[cursor:])
    return ''.join(output)
