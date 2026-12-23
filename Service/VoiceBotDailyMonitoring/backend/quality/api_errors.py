"""Allow-listed diagnostics; never persist raw HTTP bodies, credentials or prompts."""
from datetime import datetime,timezone
from email.utils import parsedate_to_datetime
import re

def retry_seconds(headers):
    for key,scale in (('retry-after-ms',.001),('retry-after',1)):
        value=headers.get(key)
        if value is None:continue
        try:
            seconds=float(value)*scale
            if 0<=seconds<float('inf'):return seconds
        except (TypeError,ValueError):
            if key=='retry-after':
                try:return max(0,(parsedate_to_datetime(value)-datetime.now(timezone.utc)).total_seconds())
                except (TypeError,ValueError,OverflowError):pass
    return None

def diagnostics(error):
    result={'error_type':type(error).__name__};status=getattr(error,'status_code',None)
    if isinstance(status,int):result['http_status']=status
    body=getattr(error,'body',None);body=body if isinstance(body,dict) else {};nested=body.get('error');body=nested if isinstance(nested,dict) else body
    code=str(body.get('code') or getattr(error,'code','') or '')
    if re.fullmatch(r'[A-Za-z0-9_.-]{1,80}',code):result['api_code']=code
    # Classify known limit signals without retaining any provider message text.
    kind=str(body.get('type','')).casefold();message=str(body.get('message','')).casefold()
    if kind in ('tokens','requests'):result['limit_kind']=kind
    elif any(term in message for term in ('token rate','tokens per min','tokens_per_min','token limit')):result['limit_kind']='tokens'
    elif any(term in message for term in ('request rate','requests per min','requests_per_min')):result['limit_kind']='requests'
    response=getattr(error,'response',None);headers=getattr(response,'headers',{})
    delay=retry_seconds(headers)
    if delay is not None:result['retry_after_seconds']=round(delay,3)
    for name in ('x-ratelimit-remaining-tokens','x-ratelimit-remaining-requests','x-ratelimit-limit-tokens','x-ratelimit-limit-requests'):
        value=str(headers.get(name,''))
        if value.isdigit():result[name.replace('-','_')]=int(value)
    ident=str(headers.get('x-request-id') or headers.get('apim-request-id') or '')
    if re.fullmatch(r'[A-Za-z0-9_.:-]{1,120}',ident):result['request_id']=ident
    return result

def is_rate_limit(error):return getattr(error,'status_code',None)==429 or type(error).__name__=='RateLimitError'
def hard_quota(error):return diagnostics(error).get('api_code','').casefold() in ('insufficient_quota','billing_hard_limit_reached','quota_exceeded')
def public_message(error):
    data=diagnostics(error);status=data.get('http_status');kind=data['error_type']
    if status==401 or kind=='AuthenticationError':return 'Azure API 인증 실패(401): 서버의 공용 API 키와 연결 엔드포인트를 확인하세요. 저장된 판정은 재시도 시 재사용할 수 있습니다.'
    if status==403 or kind=='PermissionDeniedError':return 'Azure API 권한 거부(403): 배포 모델 접근 권한과 회사의 API 접근 정책을 확인하세요. 저장된 판정은 유지됩니다.'
    if is_rate_limit(error):
        if hard_quota(error):return 'Azure API 할당량·결제 한도 오류(429): 관리자에게 할당량과 사용 한도를 확인하세요. 자동 재시도하지 않았으며 저장된 판정은 유지됩니다.'
        delay=data.get('retry_after_seconds');suffix=f' 서버가 안내한 대기 시간은 {delay:g}초입니다.' if delay is not None else ''
        return 'Azure API 요청량 제한(429): 대기·재시도 후에도 제한이 지속되어 중단했습니다.'+suffix+' 자동 대기·재시도 한도를 초과했습니다. 회사 배포의 분당 토큰·요청 한도와 공유 사용량을 확인하세요. 중간 결과는 보존됩니다.'
    return 'Azure API 오류: '+kind
