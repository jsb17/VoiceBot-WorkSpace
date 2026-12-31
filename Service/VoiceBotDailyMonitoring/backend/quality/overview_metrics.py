"""Counts from unchanged Excel overview columns; no LLM inference or estimated turns."""
from collections import Counter
import math,re

FIELDS={'ending':('종료','종료 구분','종료 유형'),'consultation':('상담 유형','상담유형'),'result':('결과','상담 결과'),'turns':('턴 수','턴수')}
def norm(value):return re.sub(r'\s+','',str(value)).lower()
def field(meta,key):
    values={norm(k):v for k,v in meta.items()}
    return next((values[norm(k)] for k in FIELDS[key] if norm(k) in values),'')
def summary(calls):
    groups={key:Counter() for key in ('ending','consultation','result')};turns=[]
    for call in calls:
        meta=call.get('metadata',{})
        for key,counts in groups.items():counts[str(field(meta,key)).strip() or '미기재']+=1
        raw=field(meta,'turns')
        try:value=float(str(raw).replace(',','').strip())
        except (ValueError,TypeError):continue
        if math.isfinite(value) and value>=0 and value.is_integer():turns.append(dict(call_id=call['call_id'],value=int(value)))
    total=len(calls)
    result={key:[dict(label=k,count=v,rate=round(v/total*100,2) if total else None) for k,v in counts.most_common()] for key,counts in groups.items()}
    result.update(total=total,turns=dict(measured=len(turns),missing=total-len(turns),average=round(sum(t['value'] for t in turns)/len(turns),2) if turns else None,
        minimum=min(turns,key=lambda r:r['value']) if turns else None,maximum=max(turns,key=lambda r:r['value']) if turns else None))
    return result

def for_run(repo,run):
    from .documents import read_calls
    path=run.get('joined_path') or run.get('input_path')
    if not path:return summary([])
    calls=read_calls(repo.file(path))['calls']
    if run.get('review_limit'):calls=calls[:run['review_limit']]
    return summary(calls)
