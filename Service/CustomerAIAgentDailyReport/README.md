# 고객 AI Agent 리포트

고객을 대신해 업체·고객센터에 전화하는 AI Agent의 동향, 타사 콜센터 대응, 보이스봇 개발 시사점을 정리하는 공용 일일 리포트 서비스입니다.

## 통합된 기능

- React 화면과 연보라색 서비스 테마
- 날짜별 리포트와 서비스별 뉴스 탭, 출처·원문 근거 확인
- Azure OpenAI / OpenAI 공용 연결 및 서버 PC의 키 저장소 사용
- 수동 생성, 중복 생성 방지, 생성 중 상태 공유
- 한국시간 예약 생성과 브라우저별 새 리포트 알림
- 공용 프롬프트 편집, 출처·인입 통화 정책 검증 유지
- Word / PDF / Markdown 다운로드
- 재생성 시 이전 본문을 `db/reports/history`에 보존

## 위치와 실행

```text
Service/CustomerAIAgentDailyReport/
├─ frontend/
│  ├─ DailyReport.jsx
│  └─ report.css
├─ backend/
│  ├─ report_api.py
│  └─ customer_ai/          수집·LLM·검증·저장·문서 변환
├─ tests/                  정책·저장·출처·문서·공용 API 테스트
├─ db/                     Git 제외, 이관 시 기존 데이터를 복사
│  ├─ config.json
│  ├─ prompts/report.json
│  └─ reports/
│     └─ history/
└─ requirements.txt
```

워크스페이스 루트에서 다음을 실행합니다.

```shell
python -m pip install -r requirements.txt
python server.py
```

화면은 `/customer-ai-report/report`, `/connection`, `/prompt`, `/guide`입니다. 루트 메인 화면과 붉은 사이드바에서도 진입할 수 있습니다.

## 공용 키와 연결 설정

공용 API 키는 기존 프로그램과 동일한 Windows 자격 증명 저장소의 `CustomerAIAgentDailyReport` / `llm` 항목을 사용합니다. 같은 Windows 사용자로 서버를 실행하면 기존 키를 사용할 수 있습니다. `VOICEBOT_DAILY_REPORT_API_KEY` 환경변수를 지정하면 그 값을 우선 사용합니다. 키를 JSON·프런트엔드·Git에 기록하지 않고 API 응답으로도 전달하지 않습니다.

연결·예약 설정은 서버 PC에서 접속해 변경합니다. 다른 직원들은 같은 리포트를 열람·다운로드하고, 저장된 공용 연결로 수동 생성을 요청할 수 있습니다. API 연결 확인과 리포트 생성에는 사용료가 발생할 수 있습니다. 열람·상태 갱신·다운로드는 LLM을 호출하지 않습니다.

## 예약과 알림

이전 EXE의 Windows 예약 작업·작업표시줄 아이콘은 이 웹 서비스에 포함하지 않습니다. 대신 통합 서버가 실행 중일 때 한국시간 알림 시각의 30분 전부터 리포트를 준비합니다. 최초 이관 시 새 자동 생성은 꺼져 있으며 ‘API 연결·예약 설정’에서 켭니다.

브라우저 알림은 사용 안내 화면에서 각 직원이 직접 허용합니다. 화면을 열어 둔 동안 알림 시각 이후 새 본문을 안내하며, 읽음 상태는 해당 브라우저에 보관합니다. 서버를 끄면 예약 생성이 중단되고 브라우저를 닫으면 해당 브라우저 알림도 중단됩니다. 이전 프로그램의 예약 작업이 남아 있다면 이전 앱에서 알림을 끄고 새 예약을 사용하는 것이 좋습니다.

## 이관 범위

기존 `customer_ai`의 조사·출처 검증·LLM·프롬프트·저장·문서 변환 코드와 관련 테스트만 옮겼습니다. 기존 `data/config.json`, `data/prompts/report.json`, `reports`의 날짜별 본문과 생성 이력은 `db`로 복사합니다. 원본 폴더는 복구용으로 보존합니다.

Streamlit 화면, EXE 런처, Windows 알림 전용 코드, `.venv`, 빌드 캐시, `dist`, `release*`, 아이콘 생성 도구와 PyInstaller 파일은 서비스 코드에 포함하지 않습니다. 새 서비스는 워크스페이스 공통 프런트엔드 빌드 결과를 사용합니다.

## 검증

테스트에는 API 키나 외부 요청이 필요하지 않습니다. 생성·연결 검증 API는 모의 객체로 검사합니다.

```shell
python -m pip install pytest pypdf
python -m pytest Service/CustomerAIAgentDailyReport/tests -q
```
