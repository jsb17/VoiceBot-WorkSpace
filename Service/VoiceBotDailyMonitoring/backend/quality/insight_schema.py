"""Evidence-bearing fields for operational quality improvement analytics."""
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field

ANALYSIS_SCHEMA='quality-insights-1'
STAGES=('intent','product','symptom','guidance','confirmation','action','handoff','closing','unknown')
class Strict(BaseModel):model_config=ConfigDict(extra='forbid')
class Span(Strict):
    cell:str
    quote:str
class GroundedValue(Strict):
    value:str
    evidence:list[Span]
class Outcome(Strict):
    status:Literal['resolved','handoff_completed','unresolved','abandoned','unknown']
    reason:str
    evidence:list[Span]
class IssueDetail(Strict):
    issue_index:int=Field(ge=0)
    usecase:str
    stage:Literal['intent','product','symptom','guidance','confirmation','action','handoff','closing','unknown']
    subtype:Literal['intent_misclassification','detail_intent_misclassification','wrong_product','wrong_symptom','wrong_state','repeated_question','ignored_answer','missing_confirmation','wrong_guidance','missing_action','wrong_action','wrong_queue','wrong_dnis','premature_end','other']
    severity:Literal['critical','high','medium','low']
    root_cause:str
    improvement:str
class Friction(Strict):
    kind:Literal['answered_question_repeated','customer_repetition','stalled_flow','excessive_confirmation']
    stage:Literal['intent','product','symptom','guidance','confirmation','action','handoff','closing','unknown']
    reason:str
    evidence:list[Span]=Field(min_length=2)
class Analysis(Strict):
    customer_goal:GroundedValue
    product:GroundedValue
    symptom:GroundedValue
    outcome:Outcome
    issue_details:list[IssueDetail]
    friction:list[Friction]

INSTRUCTIONS='''
[품질 개선 분석 출력 — analysis]
모든 평가 가능한 콜에서 analysis를 작성한다. 전체 통계·발생 건수·비율·버전 개선 효과를 단일 콜에서 추측하지 않는다. 그 집계는 코드가 수행한다.
1. customer_goal: 고객의 실제 목적. product/symptom: 잘못된 봇 상태를 정답으로 복사하지 말고 실제 고객 발화와 기준을 함께 보고 정리한다. 정확한 세부 제품·증상을 확정할 수 없으면 value="", evidence=[]로 둔다. 근거 없는 제품군·모델·진단을 만들지 않는다. 각 값에는 실제 원문 셀과 연속 인용문 evidence를 붙인다.
2. outcome: resolved는 실제 해결·완료가 확인된 경우, handoff_completed는 실제 연결 액션이 확인된 경우, unresolved는 실제 미해결 근거가 있는 경우, abandoned는 고객의 중도 이탈이 기록에 명시된 경우만 선택한다. 단순 기록 끝·짧은 통화·연결을 약속한 발화만으로 성공/이탈을 확정하지 않는다. 확인 불가면 unknown으로 둔다. 결과의 reason과 원문 evidence를 작성한다.
3. issue_details는 issues의 각 인덱스마다 정확히 한 개씩 작성한다. usecase는 해당 오류가 발생한 실제 코드, stage는 문제가 처음 생긴 단계, subtype은 고정 오류 유형, root_cause는 기록에서 관찰 가능한 실패 방식, improvement는 바꿔야 할 구체적인 상태·질문·분기·액션이다. 내부 코드·학습 데이터·RAG 검색 실패 같은 기술 원인은 로그가 없으면 단정하지 않는다. issues.source_cell에는 처음 잘못된 원문을 선택한다.
4. severity: critical은 근거로 확인된 안전/개인정보의 중대한 영향, high는 잘못된 실행·이관 또는 필수 업무 처리 실패, medium은 의도·상태·흐름 오류와 반복으로 실제 진행을 방해한 경우, low는 경미한 문제다. 예상 피해액·처리비용을 만들어내지 않는다. 신뢰도가 낮다는 사실을 심각도나 품질 점수와 혼동하지 않는다.
5. friction은 실제 불필요한 반복·정체만 기록한다. answered_question_repeated는 고객이 이미 답했는데 같은 질문을 재차 묻는 사례로, 봇 질문 두 곳과 고객 답변을 모두 인용한다. customer_repetition은 고객이 같은 목적을 다시 설명해야 했다는 실제 두 발화를 인용한다. stalled_flow/excessive_confirmation도 서로 다른 실제 두 셀 이상을 인용한다. 정상적인 재확인, 목적 변경, 고객이 답하지 않아 되묻는 경우는 제외한다. 없는 경우 []다. GOOD에도 경미한 진행 비효율은 기록할 수 있지만 확인된 BAD 위반을 GOOD으로 숨기지 않는다.
6. 근거 작성 전 cell의 실제 text/value를 다시 확인한다. customer_goal/product/symptom의 value는 요약할 수 있지만 evidence.quote는 절대 요약하지 않는다. 짧은 원문 한 셀 전체를 그대로 복사하는 것을 우선한다. evidence의 cell/quote는 실제 turns.cell/text 또는 states.cell/value의 한 셀 연속 원문만 인용한다. 설명·화자명·턴 번호를 quote에 덧붙이지 않는다.
7. 큐/DNIS/액션 문제는 issues.category=routing/action, subtype=wrong_queue/wrong_dnis/wrong_action/missing_action으로 구분하고, 실제 기존 값과 기대 동작을 issues.as_is/expected 및 corrections에 구체적으로 작성한다.
8. AICC 시각은 원본에서 전달된 값일 뿐 실제 음성 시작/종료 의미가 별도 검증되지 않았다. 응답 지연·음성 처리 시간·추정 시각을 생성하거나 이 값만으로 지연 BAD를 판정하지 않는다. CSV 미매핑 자체를 보이스봇 품질 오류로 만들지 않는다.
'''

def enrich_analysis(review,call):
    analysis=review.analysis
    sources={t.get('cell','C'+str(t['row'])):t['text'] for t in call['turns']}
    sources.update({s['cell']:s['value'] for s in call['states']})
    speakers={t.get('cell','C'+str(t['row'])):t['speaker'] for t in call['turns']}
    normalize=lambda value:''.join(str(value).split()).casefold()
    def check(spans,path):
        for index,span in enumerate(spans):
            if span.cell not in sources or not span.quote.strip() or normalize(span.quote) not in normalize(sources[span.cell]):raise ValueError(f'{path}[{index}]: cell에 대응하는 단일 원문 text/value의 연속 인용문만 복사하세요. 설명·요약·상태 필드명을 quote에 넣지 마세요.')
    for name in ('customer_goal','product','symptom'):
        item=getattr(analysis,name);check(item.evidence,'analysis.'+name+'.evidence')
        if bool(item.value.strip())!=bool(item.evidence):raise ValueError('analysis의 목적·제품·증상 값에는 원문 근거가 필요합니다. 미확정 값은 빈 문자열로 두세요.')
    check(analysis.outcome.evidence,'analysis.outcome.evidence')
    if analysis.outcome.status!='unknown' and not analysis.outcome.evidence:raise ValueError('확정한 상담 결과에는 원문 근거가 필요합니다.')
    if not analysis.outcome.reason.strip():raise ValueError('상담 결과의 확인 근거 또는 제한을 작성하세요.')
    indexes=[x.issue_index for x in analysis.issue_details]
    if sorted(indexes)!=list(range(len(review.issues))):raise ValueError('analysis.issue_details는 issues의 각 인덱스에 한 번씩 대응해야 합니다.')
    for detail in analysis.issue_details:
        if detail.usecase not in review.usecases:raise ValueError('오류 분석 유즈케이스가 콜 매핑과 다릅니다.')
        if not detail.root_cause.strip() or not detail.improvement.strip():raise ValueError('오류 원인과 구체적인 개선 방향이 필요합니다.')
        issue=review.issues[detail.issue_index]
        if detail.subtype in ('wrong_queue','wrong_dnis') and issue.category!='routing':raise ValueError('큐/DNIS 오류 유형은 routing 지적에 대응해야 합니다.')
        if detail.subtype in ('missing_action','wrong_action') and issue.category!='action':raise ValueError('액션 오류 유형은 action 지적에 대응해야 합니다.')
    for index,friction in enumerate(analysis.friction):
        if not friction.reason.strip():raise ValueError('반복·정체 사유를 작성하세요.')
        check(friction.evidence,f'analysis.friction[{index}].evidence');cells={s.cell for s in friction.evidence}
        if len(cells)<2:raise ValueError('반복·정체는 서로 다른 실제 셀 두 곳 이상이 필요합니다.')
        if friction.kind=='answered_question_repeated' and (sum(speakers.get(c)=='봇' for c in cells)<2 or not any(speakers.get(c)=='고객' for c in cells)):raise ValueError('답변 후 재질문에는 봇 질문 두 곳과 고객 답변 근거가 필요합니다.')
        if friction.kind=='customer_repetition' and sum(speakers.get(c)=='고객' for c in cells)<2:raise ValueError('고객 재설명에는 실제 고객 발화 두 곳이 필요합니다.')
    turns=[t for t in call['turns'] if t['speaker'] in ('고객','봇') and t['text'].strip()]
    return {'analysis_schema':ANALYSIS_SCHEMA,'analysis':analysis.model_dump(),'conversation_metrics':{'utterances':len(turns),'customer_utterances':sum(t['speaker']=='고객' for t in turns),'bot_utterances':sum(t['speaker']=='봇' for t in turns),'timed_utterances':sum(bool(t.get('시작 일시') and t.get('종료 일시')) for t in turns),'timing_semantics_verified':False,'response_latency_ms':None},'source_turns':{cell:{'row':int(''.join(filter(str.isdigit,cell))),'turn':next((t['turn'] for t in call['turns'] if t.get('cell','C'+str(t['row']))==cell),next((s['turn'] for s in call['states'] if s['cell']==cell),None))} for cell in {issue.source_cell for issue in review.issues}}}
