from customer_ai.config import atomic_json
from customer_ai.prompts import load_prompt, prompt_path, MANDATORY_POLICY


def test_previous_custom_prompt_keeps_content_and_adds_new_scope():
    atomic_json(prompt_path(), {"text":"나의 맞춤 지침은 간결한 문장을 선호한다.","version":2})
    text=load_prompt()
    assert text.startswith("나의 맞춤 지침은 간결한 문장을 선호한다.")
    assert MANDATORY_POLICY in text
    assert load_prompt() == text
