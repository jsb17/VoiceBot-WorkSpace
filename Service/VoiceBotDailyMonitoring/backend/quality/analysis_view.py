"""Deterministic usecase charts and daily series from saved judgments."""
from collections import Counter
import json,math
from .workbook import DETAIL_LABELS
from .plain_reasons import concise_bad

def numeric(value):return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value)

def selected_analysis(repo,run):
    rows=repo.query('SELECT call_id,payload FROM judgments WHERE run_id=? ORDER BY rowid',(run['id'],))
    cases={};issues={};mapped=set();call_priorities=[]
    for row in rows:
        p=json.loads(row['payload']);codes=set(p.get('usecases') or [])
        if codes:mapped.add(row['call_id'])
        for code in codes:
            item=cases.setdefault(code,dict(code=code,total=0,good=0,bad=0,other=0,score_sum=0,score_count=0,example_ids=[]))
            item['total']+=1
            if row['call_id'] not in item['example_ids']:item['example_ids'].append(row['call_id'])
            label=p.get('label');valid=p.get('status')=='complete' and label in ('GOOD','BAD')
            item['good' if valid and label=='GOOD' else 'bad' if valid and label=='BAD' else 'other']+=1
            if valid and numeric(p.get('score')):item['score_sum']+=p['score'];item['score_count']+=1
        if p.get('status')!='complete' or p.get('label')!='BAD':continue
        score=p.get('score') if numeric(p.get('score')) else None
        if score is None:continue
        detail=p.get('analysis',{}).get('issue_details',[])
        problems=[]
        for i,issue in enumerate(p.get('issues',[])):
            info=next((d for d in detail if d.get('issue_index')==i),{})
            problem=dict(problem=issue.get('detail',''),expected=issue.get('expected',''),improvement=info.get('improvement',''),quote=issue.get('as_is',''))
            if problem not in problems:problems.append(problem)
        call_priorities.append(dict(call_id=row['call_id'],score=score,usecases=sorted(codes),reason=concise_bad(p),problems=problems))
        for i,issue in enumerate(p.get('issues',[])):
            info=next((d for d in detail if d.get('issue_index')==i),{})
            candidate=info.get('usecase')
            code=candidate if candidate in codes else ' → '.join(sorted(codes)) or '미매핑'
            key=(code,issue.get('category','other'),issue.get('detail',''),issue.get('expected',''))
            item=issues.setdefault(key,dict(code=code,category=issue.get('category','other'),problem=issue.get('detail',''),expected=issue.get('expected',''),calls={},examples=[]))
            item['calls'][row['call_id']]=score
            if len(item['examples'])<3 and not any(e['call_id']==row['call_id'] for e in item['examples']):item['examples'].append(dict(call_id=row['call_id'],score=score,quote=issue.get('as_is',''),source_cell=issue.get('source_cell',''),reason=concise_bad({**p,'issues':[issue]})))
    usecases=[]
    for item in cases.values():
        score_sum=item.pop('score_sum');item['average_score']=round(score_sum/item['score_count'],2) if item['score_count'] else None
        item.pop('score_count');usecases.append(item)
    usecases.sort(key=lambda r:(-r['total'],r['code']))
    priorities=[]
    for item in issues.values():
        scores=list(item.pop('calls').values());item.update(count=len(scores),minimum_score=min(scores),average_score=round(sum(scores)/len(scores),2));priorities.append(item)
    priorities.sort(key=lambda r:(r['average_score'],r['minimum_score'],-r['count'],r['code']))
    call_priorities.sort(key=lambda r:(r['score'],r['call_id']))
    return dict(call_priorities=call_priorities,usecases=usecases,low_score_issues=priorities[:10],unmapped=max(0,(run.get('source_total') or run.get('total') or len(rows))-len(mapped)),mapping_note='한 대화에 여러 유즈케이스가 있으면 각 항목에 1건씩 포함합니다. 매핑이 없는 대화는 순위에서 제외합니다.')

def cumulative(repo,version='',scope='daily',order='history'):
    runs=repo.query('''WITH ranked AS (
      SELECT *,ROW_NUMBER() OVER(PARTITION BY day,version ORDER BY created_at DESC,rowid DESC) AS n
      FROM runs WHERE status IN ('complete','partial') AND stats IS NOT NULL
      AND COALESCE(review_limit,0)=0 AND analysis_kind IN ('daily','legacy')
    ) SELECT id,day,version,stats,total,source_total,input_path,joined_path,review_limit FROM ranked WHERE n=1''')
    if scope=='manual':
        runs=repo.query("SELECT id,day,end_day,version,created_at,stats,total,source_total,input_path,joined_path,review_limit FROM runs WHERE status IN ('complete','partial') AND stats IS NOT NULL AND COALESCE(review_limit,0)=0 AND analysis_kind='manual' ORDER BY created_at,rowid")
        if order=='day':runs=sorted(runs,key=lambda r:(r['day'],r['created_at']))
    if version:runs=[r for r in runs if r['version']==version]
    days={};case_totals=Counter();label_totals=Counter()
    for run in runs:
        stats=json.loads(run['stats']);key=run['id'] if scope=='manual' else run['day'];day=days.setdefault(key,dict(id=key,day=run['day'],versions=[],total=0,bad=0,labels=Counter(),cases=Counter(),ending=Counter(),result=Counter(),overview_total=0,overview_missing=0))
        if scope=='manual':day.update(analyzed_at=run['created_at'],end_day=run.get('end_day'),axis_label=(run['created_at'][5:16].replace('T',' ') if order=='history' else run['day'][5:]))
        day['versions'].append(run['version']);day['total']+=stats.get('total') or run['source_total'] or run['total'];day['bad']+=stats.get('bad',0)
        from .overview_metrics import for_run
        try:overview=for_run(repo,run)
        except (OSError,ValueError):overview={'total':0,'ending':[],'result':[]}
        day['overview_total']+=overview['total']
        if not overview['total']:day['overview_missing']+=1
        for field in ('ending','result'):
            for item in overview[field]:day[field][item['label']]+=item['count']
        rows=repo.query('''SELECT json_extract(payload,'$.usecases') AS cases,json_extract(payload,'$.issues') AS issues
                          FROM judgments WHERE run_id=? AND status='complete' AND label='BAD' ''',(run['id'],))
        for row in rows:
            for code in set(json.loads(row['cases'] or '[]')):day['cases'][code]+=1;case_totals[code]+=1
            for label in {DETAIL_LABELS.get(i.get('category'),'BAD-기타 요구사항 위반') for i in json.loads(row['issues'] or '[]')}:
                day['labels'][label]+=1;label_totals[label]+=1
    ordered=list(days.values()) if scope=='manual' else sorted(days.values(),key=lambda r:r['day']);top_cases=[k for k,_ in sorted(case_totals.items(),key=lambda x:(-x[1],x[0]))[:5]]
    labels=sorted(label_totals,key=lambda k:(-label_totals[k],k))
    for day in ordered:
        for field in ('ending','result'):
            day[field+'_rates']={k:round(v/day['overview_total']*100,2) for k,v in day[field].items()} if day['overview_total'] else {}
            day[field]=dict(day[field])
        day['bad_rate']=round(day['bad']/day['total']*100,2) if day['total'] else None
        day['label_rates']={k:round(day['labels'][k]/day['bad']*100,2) if day['bad'] else None for k in labels}
        day['case_rates']={k:round(day['cases'][k]/day['bad']*100,2) if day['bad'] else None for k in top_cases}
        day['labels']=dict(day['labels']);day['cases']=dict(day['cases']);day['versions']=sorted(set(day['versions']))
    return dict(ending_labels=sorted({k for d in ordered for k in d['ending']}),result_labels=sorted({k for d in ordered for k in d['result']}),days=ordered,labels=labels,top_cases=top_cases,version=version,scope=scope,order=order,
                denominator='전체 BAD 비율은 전체 콜 수 기준, 상세 라벨·유즈케이스 비율은 해당 날짜 BAD 콜 수 기준입니다. 한 BAD 콜이 여러 항목에 포함될 수 있어 비율 합계는 100%를 넘을 수 있습니다.')
