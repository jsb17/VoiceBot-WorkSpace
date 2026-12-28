"""Source-grounded audience observations. Never converts MAU/downloads into users."""
from datetime import date,timedelta
from decimal import Decimal
from typing import Literal
import json,re
from pydantic import BaseModel,Field

class AudienceMetric(BaseModel):
    agent: str = Field(min_length=1,max_length=80)
    metric: Literal['subscribers','installations','downloads','dau','wau','mau']
    value: int = Field(strict=True,ge=0,le=1_000_000_000_000)
    unit: Literal['명','건','회','대'] = '명'
    platform: Literal['앱','웹','앱+웹','범위 미공개'] = '범위 미공개'
    period_start: date | None = None
    observed_on: date
    date_basis: Literal['observation','publication'] = 'observation'
    scope: Literal['국내','글로벌','범위 미공개'] = '범위 미공개'
    qualifier: Literal['reported','approx','lower_bound'] = 'reported'
    source_id: str
    evidence: str = Field(min_length=8,max_length=1000)

def normalized(value):return re.sub(r'\s+','',str(value)).casefold()
COUNT=r'(\d[\d,]*(?:\.\d+)?\s*(?:억|만|천)?(?:\s*\d[\d,]*(?:\.\d+)?\s*(?:만|천)?)*)\s*(명|건|회|대|people|users?|subscribers?)'
WORDS={'subscribers':r'(?:가입자(?:\s*수)?|가입\s*회원|누적\s*가입|등록\s*이용자|registered\s+users|subscribers)',
       'installations':r'(?:앱\s*설치자(?:\s*수)?|설치\s*(?:사용자|이용자|기기|대수|수)|누적\s*설치|installs?|installations?)',
       'downloads':r'(?:누적\s*다운로드|다운로드(?:\s*수)?|downloads?)',
       'wau':r'(?:WAU|주간\s*(?:활성\s*)?(?:이용자|사용자)(?:\s*수)?|주\s*활성\s*이용자|weekly\s*active\s*users?)',
       'mau':r'(?:MAU|월간\s*(?:활성\s*)?(?:이용자|사용자)(?:\s*수)?|월\s*활성\s*이용자|monthly\s*active\s*users?)',
       'dau':r'(?:DAU|일간\s*사용자|일일\s*사용자|daily\s*active\s*users?|일간\s*(?:활성\s*)?(?:이용자|사용자)(?:\s*수)?|일일\s*활성\s*(?:이용자|사용자)|하루\s*(?:활성\s*)?(?:이용자|사용자))'}
def quoted_counts(quote,kind):
    values=[]
    # Dates between the metric label and the count are not competing audience values.
    quote_dates=re.sub(r'(?:지난달|전월|이달|이번\s*달|지난)\s*\d{1,2}\s*일',lambda m:' '*len(m.group(0)),quote)
    scan=re.sub(r'(?:20\d{2}\s*[-./년]\s*)?\d{1,2}\s*[-./월]\s*\d{1,2}\s*일?',lambda m:' '*len(m.group(0)),quote_dates)
    # An audience label must be adjacent to its own count, with no other number between.
    for pattern in (WORDS[kind]+r'[^\d.]{0,45}'+COUNT,COUNT+r'\s*의\s*'+WORDS[kind]):
        for match in re.finditer(pattern,scan,re.I):
            amount=sum((Decimal(number.replace(',',''))*{'억':100_000_000,'만':10_000,'천':1000,'':1}[scale] for number,scale in re.findall(r'(\d[\d,]*(?:\.\d+)?)\s*(억|만|천)?',match.group(1))),Decimal(0))
            if amount!=amount.to_integral_value():continue
            text=quote[max(0,match.start()-5):match.end()+8]
            qualifier='lower_bound' if re.search(r'이상|돌파|넘었|넘어|초과|at\s+least',text,re.I) else 'approx' if re.search(r'약|여\s*명|대략|about|approximately',text,re.I) else 'reported'
            unit=match.group(2) if match.group(2) in ('명','건','회','대') else '명'
            values.append((int(amount),qualifier,unit))
    return values

def observation_dates(quote,published):
    dates=set()
    for m in re.finditer(r'(20\d{2})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*일?',quote):
        try:dates.add(date(*map(int,m.groups())))
        except ValueError:pass
    if published:
        for m in re.finditer(r'(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일',quote):
            try:dates.add(date(published.year,*map(int,m.groups())))
            except ValueError:pass
        for m in re.finditer(r'(지난달|전월|이달|이번\s*달|지난)\s*(\d{1,2})\s*일',quote):
            year,month=published.year,published.month
            if m.group(1) in ('지난달','전월') or m.group(1)=='지난' and int(m.group(2))>published.day:
                month-=1
                if month==0:year-=1;month=12
            try:dates.add(date(year,month,int(m.group(2))))
            except ValueError:pass
        if re.search(r'이날|당일|오늘',quote):dates.add(published)
        if re.search(r'전날|어제',quote):dates.add(published-timedelta(days=1))
    return dates

def validate_metric(metric,sources,agents,report_day):
    item=metric if isinstance(metric,AudienceMetric) else AudienceMetric.model_validate(metric)
    if item.agent not in agents:raise ValueError('수치 대상 Agent가 확인된 조사 대상이 아닙니다.')
    source=sources.get(item.source_id)
    if source is None:raise ValueError('수치의 출처가 없습니다.')
    source=source.model_dump(mode='json') if hasattr(source,'model_dump') else source
    quote=item.evidence
    if ' '.join(quote.split()) not in ' '.join(source.get('text','').split()):raise ValueError('수치 근거가 출처 원문에 없습니다.')
    if normalized(item.agent) not in normalized(quote):raise ValueError('수치 근거에 정확한 서비스명이 없습니다. 상위 앱과 혼동하지 마세요.')
    if item.metric=='subscribers' and re.search(r'유료|paid|구독자',quote,re.I):raise ValueError('유료 구독자 수는 전체 가입자 수가 아닙니다.')
    if (item.value,item.qualifier,item.unit) not in quoted_counts(quote,item.metric):raise ValueError('이용 지표의 숫자/단위/한정 표현이 원문과 다릅니다.')
    if item.metric=='dau' and re.search(r'일\s*평균|평균\s*(?:DAU|일간)|average\s*daily',quote,re.I):raise ValueError('기간 평균 DAU는 특정 일자의 DAU가 아닙니다.')
    if item.metric in ('subscribers','dau','wau','mau') and item.unit!='명':raise ValueError('이용자 지표는 명 단위여야 합니다.')
    if item.platform!='범위 미공개':
        if item.platform in ('앱','앱+웹') and not re.search(r'앱|안드로이드|iOS|app',quote,re.I):raise ValueError('앱 집계 근거가 없습니다.')
        if item.platform in ('웹','앱+웹') and not re.search(r'웹|web',quote,re.I):raise ValueError('웹 집계 근거가 없습니다.')
    explicit_scope='국내' if re.search(r'국내|한국|South\s*Korea',quote,re.I) else '글로벌' if re.search(r'글로벌|전\s*세계|worldwide|global',quote,re.I) else '범위 미공개'
    if item.scope!=explicit_scope:raise ValueError('공개 수치의 집계 범위가 원문과 다릅니다.')
    published=date.fromisoformat(str(source['published'])) if source.get('published') else None
    if item.observed_on>report_day or published and item.observed_on>published:raise ValueError('미래 일자의 수치는 사용할 수 없습니다.')
    if item.date_basis=='publication':
        if item.metric not in ('subscribers','installations','downloads') or published!=item.observed_on:raise ValueError('활성 이용자 수는 실제 집계일이 필요합니다.')
    elif item.observed_on not in observation_dates(quote,published):raise ValueError('수치의 집계 날짜를 원문에서 확인할 수 없습니다.')
    if item.period_start and (item.period_start>item.observed_on or item.period_start not in observation_dates(quote,published)):raise ValueError('집계 기간 시작일을 원문에서 확인할 수 없습니다.')
    return item

def select_metrics(raw,sources,agents,day):
    valid=[];seen=set();rejected=0
    if not isinstance(raw,list):return [],1
    for item in raw[:500]:
        try:
            metric=validate_metric(item,sources,agents,day);key=metric.model_dump_json()
            if key not in seen:seen.add(key);valid.append(metric)
        except (ValueError,TypeError,KeyError):rejected+=1
    return valid,rejected

def history(repo,day,days=90):
    """Read only current report revisions, never double count archived/regenerated reports."""
    end=date.fromisoformat(day);start=end-timedelta(days=days-1);points=[];seen=set()
    with repo.connect() as db:
        rows=db.execute("SELECT payload FROM reports WHERE day<=? AND json_array_length(json_extract(payload,'$.audience_metrics'))>0 ORDER BY day DESC LIMIT 366",(day,)).fetchall()
    for (raw,) in rows:
        report=json.loads(raw);sources={s['id']:s for s in report.get('sources',[])}
        agents={p['name'] for p in report.get('agent_catalog',[])}|set(report.get('eligible_agents',[]))
        valid,_=select_metrics(report.get('audience_metrics',[]),sources,agents,date.fromisoformat(report['date']))
        for item in valid:
            if not start<=item.observed_on<=end:continue
            source=sources[item.source_id];point={**item.model_dump(mode='json'),'source':{k:source.get(k) for k in ('url','title','published')},'report_date':report['date']}
            key=(item.agent,item.metric,item.scope,item.platform,item.unit,str(item.period_start),str(item.observed_on),item.value,item.qualifier,str(source.get('url')))
            if key not in seen:seen.add(key);points.append(point)
    return {'points':points,'start':str(start),'end':str(end),'days':days}
