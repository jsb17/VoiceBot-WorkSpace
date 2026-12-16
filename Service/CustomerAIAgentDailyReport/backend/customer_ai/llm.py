import json
from datetime import timedelta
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
    content = result.choices[0].message.content
    if not content:
        raise ValueError("모델이 빈 응답을 반환했습니다")
    return content


def validate_key(config, key):
    # 모델 목록 조회가 아니라 실제 배포의 추론 요청으로 사용 가능 여부를 확인합니다.
    complete(config, key, [{"role": "user", "content": "Reply only OK."}])




def generate(config, key, sources, notes, day, mode):
    if not sources:
        raise ValueError("본문을 확보하지 못했습니다. 검색·네트워크 상태를 확인하세요. 빈 뉴스를 발행하지 않습니다.")
    agents = sorted({name for source in sources for name in source.agent_names})
    catalog = getattr(sources[0], "_agent_profiles", [])
    # 최근 기사에 문맥을 우선 배정하며 전체 원문은 로컬 리포트에 보관합니다.
    context, budget = [], 100000
    for source in sorted(sources, key=lambda s: s.kind != "news"):
        item = source.model_dump(mode="json")
        size = min(2200 if source.kind == "news" else 500, max(0, budget))
        item["text"] = source.text[:size]
        budget -= size
        context.append(item)
    payload = {"report_date": str(day), "eligible_agents": agents,
               "agent_catalog": [p.model_dump(mode="json") for p in catalog], "sources": context}
    instructions = load_prompt()
    messages = [{"role": "system", "content": instructions},
                {"role": "system", "content": OUTPUT_CONTRACT},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
    for attempt in range(2):
        content = complete(config, key, messages, json_output=True)
        try:
            result = json.loads(content)
            # 생성 모델이 날짜·출처·모드를 변경할 수 없도록 코드에서 고정합니다.
            return Report.model_validate({**result, "date": str(day), "generated_at": now(),
                "window_start": day - timedelta(days=6), "window_end": now(), "sources": sources,
                "collection_notes": notes, "mode": mode,
                "prompt_text": instructions, "prompt_hash": prompt_hash(instructions),
                "discovery_checked": True, "eligible_agents": agents,
                "agent_catalog": catalog, "policy_version": 3})
        except (ValueError, TypeError) as e:
            if attempt:
                raise ValueError("출처·형식 검증 실패: 리포트를 저장하지 않았습니다") from e
            messages += [{"role": "assistant", "content": content},
                         {"role": "user", "content": f"검증 오류를 고쳐 JSON을 다시 생성하라: {str(e)[:1600]}"}]

