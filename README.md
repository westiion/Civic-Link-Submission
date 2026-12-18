# Civic-Link 무인민원발급기 · 최종 제출본

**[Windows 64비트 통합 ZIP 다운로드](https://github.com/westiion/Civic-Link-Submission/releases/download/v1.0.0/Civic-Link-Windows-x64.zip) · [릴리스 및 SHA-256](https://github.com/westiion/Civic-Link-Submission/releases/tag/v1.0.0)**

Windows 실행본에는 이 저장소의 소스, Python, 검색 모델, DB, 그래프, 인덱스가 모두 포함됩니다. GitHub의 Code → Download ZIP 또는 자동 생성된 Source code에는 소스만 포함됩니다. 비공개 저장소이므로 접근 권한이 있는 계정으로 로그인하세요.

## 실행 및 검증

1. 위 통합 ZIP을 다운로드해서 경로가 짧은 폴더에 전체 압축 해제합니다. 별도 Python 설치나 팀 배포본 다운로드가 필요 없습니다.
2. **Check-Local.bat**을 실행합니다. PASS가 나오면 로컬 TLS 구성, 하이브리드 검색, 리랭커, 그래프 조회 점검을 통과한 것입니다. 이 검사는 외부 AI를 호출하지 않습니다.
3. **Civic-Link-Local.bat**을 실행합니다. 자동으로 열린 브라우저에서 이용하며, 터미널은 열어 둡니다. 기본 주소는 http://127.0.0.1:8126/kiosk-local/ 입니다. 포트가 사용 중이면 터미널에 표시된 주소를 사용하세요. 종료하려면 Ctrl+C를 누릅니다.
4. 실제 AI 대화에는 인터넷, 팀 서비스 및 별도 제공되는 팀 이용 코드가 필요합니다. 필요한 서류 찾기 화면에서 직접 입력합니다. 개인정보가 포함된 질문은 사용하지 마세요.

화면만 확인할 때는 소스의 kiosk/index.html을 직접 엽니다. 예시 응답으로 이용할 수 있습니다. 본인 확인, 결제, 인쇄 및 전자증명서 송신은 실제 장비 및 행정망에 연결되지 않습니다.

원본은 Civic-Link-Kiosk 커밋 0ad7463입니다. 제출본은 실행 환경을 포함하도록 실행 스크립트와 안내 문서를 조정했습니다. 키오스크와 Agent 소스는 원본 그대로입니다. 소스 체크아웃에서 실행하려면 통합 ZIP의 server 폴더에서 runtime, data, outputs, licenses 폴더를 체크아웃의 server 아래에 복사하세요.

## 수정할 곳

| 파일 | 역할 |
| --- | --- |
| kiosk/index.html, style.css, app.js | 키오스크 배치, 서비스 화면, 발급 절차, 질문과 답변 표시 |
| kiosk/welfare-graph.js | 복지 안내용 정적 데이터 |
| kiosk/agent.js | 팀 이용 코드 입력, 대화 상태, 서버 통신과 결과 표시 연결 |
| scripts/run_kiosk.py | 실행 파일 준비, 화면 복사, 로컬에서만 agent.js 삽입, 서버 시작 |
| server/scripts, server/src | 팀 배포본의 서버 원본. 설치 과정에서 이 폴더를 덮어쓰지 않습니다. |

화면 수정 후 BAT를 다시 실행하고 새로고침하세요. server/web/dist는 매번 생성되므로 직접 수정하지 마세요. 브랜치를 만들어 변경한 뒤 PR로 검토하면 됩니다. 이 저장소의 변경은 공개 GitHub Pages에 자동 반영되지 않습니다.

## 다른 프런트엔드에 연결할 때

같은 출처에서 서버 API를 호출하는 예제는 kiosk/agent.js에 있습니다. 화면을 교체하는 경우 아래 흐름과 server/src/civic_link/webapp.py의 요청 형식을 참고하세요.

1. GET /api/status 로 이용 상태를 확인합니다. 필요한 경우 POST /api/access 에 code와 remember=false를 보냅니다.
2. POST /api/chat 에 question, history, 필요 시 topics와 직전 sessionId를 보냅니다. application/x-ndjson 응답은 줄 단위로 progress, result, error를 처리합니다.
3. waiting_for_user이면 options 또는 직접 입력으로 이어서 질문합니다. responded이면 answer, sources, laws를 표시합니다. 세션을 끝낼 때 POST /api/forget 으로 sessionId를 전달합니다.

이 서버는 개인 PC의 루프백 실행을 전제로 합니다. 외부 웹 배포 시 인증, 접근 범위, 비용 제한, 대화 보관 정책을 별도로 검토하세요.

## 저장소 관리

배포 ZIP, server/web 전체, 런타임, DB, 모델, 빌드 결과와 로컬 설정은 Git에서 제외합니다. 인증 코드나 키를 소스, 커밋 메시지, 이슈, 캡처에 넣지 마세요. 파일을 추가할 때는 .gitignore 허용 범위와 git diff --cached를 확인하세요.
