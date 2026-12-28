"""Extract independently verified audience observations in bounded source batches."""
import json,re
from .audience import select_metrics
from .prompts import AUDIENCE_CONTRACT
from .generation_log import event

def extract_metrics(config,key,sources,day):
    from .llm import complete
    profiles=getattr(sources[0],'_agent_profiles',[]) if sources else []
    agents={p.name for p in profiles}|{name for s in sources for name in s.agent_names}
    refs={s.id:s for s in sources};documents=[]
    for source in sources:
        matches=list(re.finditer(r'가입자|설치|다운로드|DAU|WAU|MAU|일간|주간|월간|하루|active\s+users',source.text,re.I))
        if not matches or not source.agent_names:continue
        # Preserve enough surrounding text for service name, survey scope and relative dates.
        spans=[]
        for match in matches[:20]:
            left=max(0,match.start()-550);right=min(len(source.text),match.end()+950)
            if spans and left<=spans[-1][1]:spans[-1]=(spans[-1][0],max(right,spans[-1][1]))
            else:spans.append((left,right))
        text='\n[별도 원문 구간]\n'.join(source.text[a:b] for a,b in spans)[:9000]
        documents.append({'id':source.id,'title':source.title,'published':str(source.published or ''),'agents':source.agent_names,'text':text})
    metrics=[]
    # Sequential batches share the existing connection/retry implementation, avoiding API bursts.
    for offset in range(0,len(documents),6):
        try:
            payload={'report_date':str(day),'agents':sorted(agents),'documents':documents[offset:offset+6]}
            content=complete(config,key,[{'role':'system','content':AUDIENCE_CONTRACT+'\n이용 지표만 {"audience_metrics": [...]} JSON으로 반환한다. 제공된 전체 문서의 모든 날짜별 지표를 검토한다.'},
                {'role':'user','content':json.dumps(payload,ensure_ascii=False)}],json_output=True)
            clean=content.strip()
            if clean.startswith('```') and clean.endswith('```'):clean=clean.split('\n',1)[1].rsplit('```',1)[0]
            raw=json.loads(clean)
            valid,rejected=select_metrics(raw.get('audience_metrics',[]),refs,agents,day)
            metrics.extend(m.model_dump(mode='json') for m in valid)
            event('audience_batch_validated',batch=offset//6+1,accepted=len(valid),rejected=rejected)
        except Exception as error:
            # Optional numerical evidence must not discard an otherwise useful daily news report.
            event('audience_batch_failed',batch=offset//6+1,error_type=type(error).__name__)
    valid,_=select_metrics(metrics,refs,agents,day)
    return [m.model_dump(mode='json') for m in valid]
