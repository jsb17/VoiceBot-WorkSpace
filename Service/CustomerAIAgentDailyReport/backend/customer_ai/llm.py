import json
from datetime import timedelta
from pydantic import BaseModel, Field, ValidationError
from .models import Fact, Recommendation
from .generation_log import event
from openai import AzureOpenAI, OpenAI
from .config import now
from .models import Report
from .prompts import load_prompt, prompt_hash, OUTPUT_CONTRACT


def client(config, key):
    common = dict(api_key=key, timeout=120, max_retries=2)
    if config["provider"] == "azure":
        return AzureOpenAI(azure_endpoint=config["endpoint"], api_version=config["api_version"], **common)
    return OpenAI(**common)


def complete(config, key, messages, json_output=False):
    model = config["deployment"] if config["provider"] == "azure" else config["openai_model"]
    kwargs = {"model": model, "messages": messages}
    if config["provider"] == "azure" or model.startswith(("gpt-5", "o3", "o4")):
        kwargs["reasoning_effort"] = "low"
    if json_output:
        kwargs["response_format"] = {"type": "json_object"}
    with client(config, key) as api:
        result = api.chat.completions.create(**kwargs)
    choice = result.choices[0]
    if getattr(choice, 'finish_reason', None) == 'length':
        raise ValueError('모델 출력이 길이 제한으로 잘렸습니다. 프롬프트의 분량을 줄이거나 배포의 출력 한도를 확인하세요.')
    if getattr(choice, 'finish_reason', None) == 'content_filter':
        raise ValueError('API 콘텐츠 필터로 응답이 중단되었습니다. 수집 자료와 생성 지침을 확인하세요.')
    content = choice.message.content
    if not content:
        raise ValueError("모델이 빈 응답을 반환했습니다")
    return content


def validate_key(config, key):
    # 모델 목록 조회가 아니라 실제 배포의 추론 요청으로 사용 가능 여부를 확인합니다.
    complete(config, key, [{"role": "user", "content": "Reply only OK."}])




class GeneratedFact(Fact):
    evidence: str = Field(min_length=8, max_length=160)


class GeneratedRecommendation(Recommendation):
    action: str = Field(max_length=240)
    voicebot_example: str = Field(default='', max_length=120)
    kpi: str = Field(default='', max_length=80)
    basis_ids: list[str] = Field(min_length=1)


class GeneratedReport(BaseModel):
    title: str = Field(min_length=1)
    summary: list[str] = Field(min_length=1)
    updates: list[GeneratedFact]
    responses: list[GeneratedFact]
    recommendations: list[GeneratedRecommendation] = Field(max_length=2)


class GenerationValidationError(ValueError):
    def __init__(self, issues):
        self.issues = issues
        detail = '; '.join(f"{i['field']}: {i['message']}" for i in issues[:4])
        super().__init__('출처·형식 검증 실패: 리포트를 저장하지 않았습니다. ' + detail)


def validation_issues(error):
    if isinstance(error, ValidationError):
        return [{'field': '.'.join(map(str, e['loc'])) or 'report',
                 'message': e['msg'][:240], 'type': e['type']}
                for e in error.errors(include_input=False, include_context=False, include_url=False)[:12]]
    if isinstance(error, json.JSONDecodeError):
        return [{'field': 'JSON', 'message': f'JSON 구문 오류 ({error.lineno}행 {error.colno}열)', 'type': 'json_invalid'}]
    return [{'field': 'report', 'message': 'JSON 객체와 필드 형식을 확인하세요.', 'type': type(error).__name__}]


def generate(config, key, sources, notes, day, mode):
    if not sources:
        raise ValueError('본문을 확보하지 못했습니다. 검색·네트워크 상태를 확인하세요. 빈 뉴스를 발행하지 않습니다.')
    agents = sorted({name for source in sources for name in source.agent_names})
    catalog = getattr(sources[0], '_agent_profiles', [])
    context, budget = [], 100000
    for source in sorted(sources, key=lambda s: s.kind != 'news'):
        if budget <= 0:
            break
        item = source.model_dump(mode='json')
        size = min(2200 if source.kind == 'news' else 500, budget)
        item['text'] = source.text[:size]
        budget -= size
        recent = source.kind == 'news' and source.published is not None and day-timedelta(days=6) <= source.published <= day
        item['updates_allowed_companies'] = source.agent_names if recent else []
        item['allowed_fact_statuses'] = ['출시','출시 예정','업데이트','대응'] if recent else ['배경']
        context.append(item)
    payload = {'report_date': str(day), 'window_start': str(day-timedelta(days=6)),
               'eligible_agents': agents, 'agent_catalog': [p.model_dump(mode='json') for p in catalog], 'sources': context}
    instructions = load_prompt()
    contract = OUTPUT_CONTRACT + '\n최상위 JSON은 아래 스키마를 따른다. 서버가 채우는 sources/date/agent_catalog 등은 출력하지 않는다.\n각 Fact는 해당 출처의 allowed_fact_statuses만 사용한다. updates의 company는 updates_allowed_companies 중 하나를 그대로 복사한다.\nevidence는 제공된 text에서 연속된 8~160자를 번역·의역·말줄임 없이 복사한다. 적절한 근거가 없으면 그 Fact를 제외한다.\n근거가 없는 updates/responses/recommendations는 []로 둔다. recommendations의 basis_ids에는 실제 updates에 사용한 source_id가 최소 하나 있어야 한다.\n출력 전 필수 필드, enum 값, 글자 수, 출처 ID와 원문 일치 여부를 점검한다.\nJSON_SCHEMA:\n' + json.dumps(GeneratedReport.model_json_schema(), ensure_ascii=False)
    messages = [{'role':'system','content':instructions}, {'role':'system','content':contract},
                {'role':'user','content':json.dumps(payload,ensure_ascii=False)}]
    for attempt in range(2):
        event('model_attempt', date=str(day), attempt=attempt+1, source_count=len(context))
        content = complete(config, key, messages, json_output=True)
        try:
            clean = content.strip()
            if clean.startswith('```') and clean.endswith('```'):
                clean = clean.split('\n',1)[1].rsplit('```',1)[0]
            result = GeneratedReport.model_validate(json.loads(clean)).model_dump(mode='json')
            report = Report.model_validate({**result, 'date':str(day), 'generated_at':now(),
                'window_start':day-timedelta(days=6), 'window_end':now(), 'sources':sources,
                'collection_notes':notes, 'mode':mode, 'prompt_text':instructions,
                'prompt_hash':prompt_hash(instructions), 'discovery_checked':True,
                'eligible_agents':agents, 'agent_catalog':catalog, 'policy_version':3})
            event('validation_passed',date=str(day),attempt=attempt+1,updates=len(report.updates),responses=len(report.responses))
            return report
        except (ValueError, TypeError) as error:
            issues = validation_issues(error)
            event('validation_failed',date=str(day),attempt=attempt+1,issues=issues)
            if attempt:
                raise GenerationValidationError(issues) from None
            messages += [{'role':'assistant','content':content},
                         {'role':'user','content':'아래 검증 오류의 필드를 고쳐 전체 JSON을 다시 출력하라. 잘못된 인용을 지어내지 말고 원문의 정확한 구절을 쓰거나 해당 사실을 제외하라. 시사점 근거도 함께 갱신하라. 오류: ' + json.dumps(issues,ensure_ascii=False)}]
