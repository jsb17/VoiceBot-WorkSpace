"""User-facing explanations grounded in original cells; no additional model calls."""
import re

PROMPT_MARKER='[쉬운 검수 근거 · 2026-12-30]'
PLAIN_INSTRUCTIONS='''[쉬운 검수 근거 · 2026-12-30]
reason은 현업 담당자가 바로 이해하도록 쉬운 한국어 2~4문장으로 작성한다. 장황한 점수 나열·검증 규칙·JSON 필드명은 쓰지 않는다.
BAD이면 ① 고객의 실제 요청/답변을 짧게 그대로 인용 ② 봇이 실제로 한 말·상태·액션과 구체적인 차이 ③ 기준상 필요한 다음 동작을 줄바꿈해 설명한다. 고객 발화를 찾을 수 없으면 만들지 말고 확인 가능한 봇 발화/상태/액션만 인용한다.
각 issues.detail은 무엇이 잘못됐는지 한 문장, expected는 올바른 동작 한 문장으로 적는다. 원문 인용은 issues.source_cell의 실제 연속 원문만 as_is에 복사한다.
실제 지적과 analysis.issue_details의 유형을 일치시킨다. missing_action/wrong_action은 action, wrong_queue/wrong_dnis는 routing 지적에만 사용한다. 유형을 맞추려고 새로운 오류를 만들어내지 않는다.
정의서에서 인용문을 찾을 수 없거나 실제 대화의 근거가 없으면 BAD로 단정하지 않는다. 제공되지 않은 말·액션·시각을 생성하지 않는다.
'''

def sources(call):
    return {**{t.get('cell','C'+str(t['row'])):t.get('text','') for t in call.get('turns',[])},
            **{s['cell']:s.get('value','') for s in call.get('states',[])}}

def concise_bad(payload,call=None):
    if payload.get('label')!='BAD':return payload.get('reason','')
    original=sources(call) if call else {k:v.get('text',v.get('value','')) for k,v in payload.get('source_turns',{}).items()}
    parts=[]
    for issue in payload.get('issues',[])[:2]:
        cell=issue.get('source_cell','');quote=issue.get('as_is','');actual=original.get(cell,'')
        if call and quote and quote not in actual:quote=actual
        if not quote:quote=actual
        lines=[]
        if call:
            row=int(''.join(c for c in cell if c.isdigit()) or 0)
            customer=next((t for t in reversed(call.get('turns',[])) if t.get('speaker')=='고객' and t.get('row',0)<=row and t.get('text','').strip()),None)
            if customer and customer['text']!=quote:lines.append('고객: “'+customer['text']+'”')
        if quote:lines.append('실제 원문: “'+quote+'”')
        if issue.get('detail'):lines.append('문제: '+issue['detail'])
        if issue.get('expected'):lines.append('필요한 동작: '+issue['expected'])
        if lines:parts.append('\n'.join(lines))
    return '\n\n'.join(parts) or payload.get('reason','')

def failure_reason(reason,call=None,parsed=None):
    raw=str(reason)
    if any(x in raw for x in ('액션 오류 유형','action 지적','routing 지적','issue_details')):
        message='AI가 적은 오류 유형과 실제 지적 내용이 서로 달라 판정을 확정하지 못했습니다.'
    elif any(x in raw for x in ('quote','인용','기준 원문','evidence')):
        message='AI가 인용한 문장을 검수 기준 파일에서 그대로 확인하지 못해 판정을 보류했습니다.'
    elif any(x in raw for x in ('as_is','source_cell','상태 셀','원문','정정 전')):
        message='AI가 지적한 위치나 문구가 실제 대화·상태값과 맞지 않아 판정을 보류했습니다.'
    elif any(x in raw for x in ('판정 검증 실패','ValidationError','Field required','JSON','출력 형식')):
        message='AI 응답의 필수 내용이 빠졌거나 서로 맞지 않아 판정을 확인하지 못했습니다.'
    else:return raw
    quote=''
    if call:
        original=sources(call)
        if parsed:
            for issue in getattr(parsed,'issues',[]):
                actual=original.get(issue.source_cell,'')
                if issue.as_is and issue.as_is in actual:quote=issue.as_is;break
        if not quote:quote=next((t['text'] for t in call.get('turns',[]) if t.get('speaker')=='고객' and t.get('text','').strip()),'')
    if quote:
        # A short exact prefix is marked as a check target, never as a proven error.
        message+='\n확인할 원문: “'+quote[:180]+'”'
    return message+'\n통화가 BAD라는 의미는 아닙니다. 다시 검수하거나 원문을 확인해 주세요.'
