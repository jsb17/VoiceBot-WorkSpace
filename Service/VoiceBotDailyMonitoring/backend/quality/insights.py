"""Deterministic dashboard aggregation. Never asks an LLM to invent totals."""
from collections import defaultdict,Counter
import json
import re
from .insight_schema import ANALYSIS_SCHEMA

SEVERITY={'low':0,'medium':1,'high':2,'critical':3}
def rate(bad,total):return round(bad/total*100,2) if total else None
def clean(value):return re.sub(r'\s+','',str(value)).casefold()

def build_insights(repo,run):
    rows=repo.query('SELECT call_id,sheet,label,status,payload FROM judgments WHERE run_id=? ORDER BY rowid',(run['id'],))
    records=[{**r,'payload':json.loads(r['payload'])} for r in rows]
    valid=[r for r in records if r['status']=='complete' and r['label'] in ('GOOD','BAD')]
    detailed=[r for r in valid if r['payload'].get('analysis_schema')==ANALYSIS_SCHEMA and r['payload'].get('analysis')]
    cases={};products={};symptoms={};patterns={};stages={};subtypes={};friction={};executions=[];examples={};outcomes=Counter();first_positions=Counter()
    def bucket(table,key):return table.setdefault(key,{'name':key,'total':0,'bad':0,'score_sum':0,'low_confidence':0,'direct_issue_calls':set(),'example_ids':[]})
    def count(entry,record):
        p=record['payload'];entry['total']+=1;entry['bad']+=record['label']=='BAD';entry['score_sum']+=p.get('score',0);entry['low_confidence']+=p.get('confidence',0)<80
        if record['label']=='BAD' and len(entry['example_ids'])<3:entry['example_ids'].append(record['call_id'])
    for record in valid:
        for code in set(record['payload'].get('usecases',[])):count(bucket(cases,code),record)
    for record in detailed:
        p=record['payload'];a=p['analysis'];ident=record['call_id'];outcomes[a['outcome']['status']]+=1
        examples[ident]={'call_id':ident,'sheet':record['sheet'],'label':record['label'],'confidence':p.get('confidence'),'score':p.get('score'),'usecases':p.get('usecases',[]),'analysis':a,'issues':p.get('issues',[]),'corrections':p.get('corrections',[]),'to_be':p.get('to_be',[]),'evidence':p.get('evidence',[]),'source_turns':p.get('source_turns',{})}
        for key,table in [('product',products),('symptom',symptoms)]:
            name=a[key]['value'].strip()
            if name:count(bucket(table,name),record)
        case_issues=set();stage_issues=set();source_positions=[]
        for detail in a['issue_details']:
            issue=p['issues'][detail['issue_index']];code=detail['usecase'];case_issues.add(code);stage_issues.add(detail['stage'])
            sub=subtypes.setdefault(detail['subtype'],{'name':detail['subtype'],'calls':set(),'issue_count':0});sub['calls'].add(ident);sub['issue_count']+=1
            field_fix=sorted(clean(c['new']) for c in p.get('corrections',[]) if c['cell']==issue['source_cell'])
            key=(code,detail['subtype'],detail['stage'],tuple(sorted(issue['reference_ids'])),tuple(field_fix) or (clean(issue['expected']),))
            group=patterns.setdefault(key,{'usecase':code,'subtype':detail['subtype'],'stage':detail['stage'],'severity':detail['severity'],'root_cause':detail['root_cause'],'improvement':detail['improvement'],'expected':issue['expected'],'call_ids':set(),'confidence_sum':0,'low_confidence':0,'example_ids':[]})
            if SEVERITY[detail['severity']]>SEVERITY[group['severity']]:group['severity']=detail['severity']
            if ident not in group['call_ids']:
                group['call_ids'].add(ident);group['confidence_sum']+=p['confidence'];group['low_confidence']+=p['confidence']<80
                if len(group['example_ids'])<3:group['example_ids'].append(ident)
            source=p.get('source_turns',{}).get(issue['source_cell'])
            if source:source_positions.append(source)
            if issue['category'] in ('routing','action'):
                executions.append({'call_id':ident,'kind':detail['subtype'],'usecase':code,'severity':detail['severity'],'source_cell':issue['source_cell'],'observed':issue['as_is'],'expected':issue['expected'],'improvement':detail['improvement']})
        for code in case_issues:
            if code in cases:cases[code]['direct_issue_calls'].add(ident)
        for stage in stage_issues:
            entry=stages.setdefault(stage,{'name':stage,'calls':set(),'example_ids':[]});entry['calls'].add(ident)
            if len(entry['example_ids'])<3:entry['example_ids'].append(ident)
        if source_positions:
            first=min(source_positions,key=lambda x:x['row']);turn=first.get('turn');first_positions[str(turn)+'턴' if turn is not None else '턴 미확인']+=1
        for item in a['friction']:
            key=(item['kind'],item['stage']);entry=friction.setdefault(key,{'kind':item['kind'],'stage':item['stage'],'call_ids':set(),'example_ids':[]});entry['call_ids'].add(ident)
            if len(entry['example_ids'])<3:entry['example_ids'].append(ident)
    def finish(table):
        return sorted([{**{k:v for k,v in e.items() if k not in ('score_sum','direct_issue_calls')},'bad_rate':rate(e['bad'],e['total']),'average_score':round(e['score_sum']/e['total'],2),'direct_issue_calls':len(e['direct_issue_calls']),'small_sample':e['total']<20} for e in table.values()],key=lambda e:(-e['bad'],-e['bad_rate'],-e['total'],e['name']))
    priorities=[]
    for group in patterns.values():
        count_=len(group['call_ids']);priorities.append({**{k:v for k,v in group.items() if k not in ('call_ids','confidence_sum')},'affected_calls':count_,'related_calls':cases[group['usecase']]['total'],'affected_rate':rate(count_,cases[group['usecase']]['total']),'average_confidence':round(group['confidence_sum']/count_,2)})
    priorities.sort(key=lambda g:(-SEVERITY[g['severity']],-g['affected_calls'],-g['average_confidence']))
    low=[{'call_id':r['call_id'],'label':r['label'],'confidence':r['payload'].get('confidence'),'score':r['payload'].get('score'),'reason':r['payload'].get('reason','')} for r in valid if r['payload'].get('confidence',100)<80]
    metrics=[r['payload'].get('conversation_metrics',{}) for r in detailed];timed=sum(m.get('timed_utterances',0) for m in metrics);utterances=sum(m.get('utterances',0) for m in metrics)
    needed=list(dict.fromkeys([i for p in priorities[:5] for i in p['example_ids']]+[r['call_id'] for r in low[:100]]+[e['call_id'] for e in executions[:100]]+list(examples)))
    result={'coverage':{'evaluated':len(valid),'detailed':len(detailed),'legacy':len(valid)-len(detailed),'low_confidence':len(low)},'priorities':priorities[:5],'pattern_count':len(priorities),
            'usecases':finish(cases),'products':finish(products),'symptoms':finish(symptoms),'unknown_product_calls':sum(not r['payload']['analysis']['product']['value'].strip() for r in detailed),'unknown_symptom_calls':sum(not r['payload']['analysis']['symptom']['value'].strip() for r in detailed),
            'stages':sorted([{'name':v['name'],'count':len(v['calls']),'example_ids':v['example_ids']} for v in stages.values()],key=lambda e:-e['count']),
            'subtypes':sorted([{'name':e['name'],'calls':len(e['calls']),'issues':e['issue_count']} for e in subtypes.values()],key=lambda e:-e['calls']),
            'first_problem_turns':[{'label':k,'count':v} for k,v in sorted(first_positions.items())],
            'friction':sorted([{**{k:v for k,v in e.items() if k!='call_ids'},'count':len(e['call_ids'])} for e in friction.values()],key=lambda e:-e['count']),
            'executions':sorted(executions,key=lambda e:-SEVERITY[e['severity']])[:100], 'outcomes':[{'status':k,'count':v} for k,v in outcomes.items()],
            'low_confidence':sorted(low,key=lambda e:e['confidence'])[:100],'examples':{ident:examples[ident] for ident in needed[:300] if ident in examples},
            'timing':{'timed_utterances':timed,'utterances':utterances,'coverage_rate':rate(timed,utterances),'latency_status':'unverified','reason':'기록상 고객 종료→봇 시작 간격은 대시보드에서 제공합니다. 해당 값은 모델 생성 시간만을 분리한 지표가 아닙니다.'},
            'notes':['유즈케이스 비율의 분모는 해당 코드를 포함한 검수 완료 콜입니다. 한 콜이 여러 코드에 포함될 수 있습니다.','패턴은 유즈케이스·오류 유형·단계·기준·기대값이 같은 지적을 묶습니다. 대표 사례에서 조건 차이를 확인하세요.','우선순위는 심각도 → 영향 콜 수로 정렬합니다. 신뢰도 80 미만은 별도 재확인 대상입니다.','20건 미만은 표본주의 표시입니다. 통계적 유의성을 검정한 것은 아닙니다.']}
    result['versions']=version_comparison(repo,run)
    return result

def version_comparison(repo,selected):
    # SQL selects only small comparison fields, never all historical transcripts.
    if not selected.get('criteria_hash') or not selected.get('prompt_hash'):return {'rows':[],'deltas':[],'reason':'비교 기준 해시가 없는 결과입니다.'}
    rows=repo.query('''WITH ranked AS (
      SELECT id,day,version,criteria_hash,prompt_hash,ROW_NUMBER() OVER(PARTITION BY day,version ORDER BY created_at DESC,rowid DESC) AS n
      FROM runs WHERE status IN ('complete','partial') AND COALESCE(review_limit,0)=0 AND analysis_kind IN (?,?) AND day<=?
    ) SELECT r.version,r.day,j.label,json_extract(j.payload,'$.score') AS score,json_extract(j.payload,'$.usecases') AS usecases
    FROM ranked r JOIN judgments j ON j.run_id=r.id
    WHERE r.n=1 AND r.criteria_hash=? AND r.prompt_hash=? AND j.status='complete' AND j.label IN ('GOOD','BAD')''',(selected.get('analysis_kind','legacy'), 'legacy' if selected.get('analysis_kind')=='daily' else selected.get('analysis_kind','legacy'),selected['day'],selected['criteria_hash'],selected['prompt_hash']))
    by_version={};by_case={}
    for r in rows:
        v=by_version.setdefault(r['version'],{'version':r['version'],'total':0,'bad':0,'score_sum':0,'days':set()});v['total']+=1;v['bad']+=r['label']=='BAD';v['score_sum']+=r['score'] or 0;v['days'].add(r['day'])
        for code in set(json.loads(r['usecases'] or '[]')):
            item=by_case.setdefault((r['version'],code),{'total':0,'bad':0});item['total']+=1;item['bad']+=r['label']=='BAD'
    summaries=[{'version':e['version'],'total':e['total'],'bad':e['bad'],'bad_rate':rate(e['bad'],e['total']),'average_score':round(e['score_sum']/e['total'],2),'days':len(e['days'])} for e in by_version.values()]
    deltas=[];current=selected['version']
    for (other,code),base in by_case.items():
        target=by_case.get((current,code))
        if other==current or not target:continue
        old_rate=rate(base['bad'],base['total']);new_rate=rate(target['bad'],target['total'])
        deltas.append({'usecase':code,'other_version':other,'current_version':current,'other_total':base['total'],'other_bad':base['bad'],'other_rate':old_rate,'current_total':target['total'],'current_bad':target['bad'],'current_rate':new_rate,'delta_pp':round(new_rate-old_rate,2),'small_sample':min(base['total'],target['total'])<20})
    deltas.sort(key=lambda e:-abs(e['delta_pp']))
    return {'rows':summaries,'deltas':deltas[:100],'reason':'선택 상담일까지 날짜·버전별 최신 검수본만 사용하며 기준 문서·프롬프트 해시가 같은 결과만 비교합니다. 표본과 상담 구성 차이를 함께 확인하세요.' if len(summaries)>1 else '같은 기준 문서·프롬프트로 검수한 다른 버전의 결과가 더 필요합니다.'}
