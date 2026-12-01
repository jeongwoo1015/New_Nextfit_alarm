# Nextfit_alarm (Re:Spec)
AI 모닝콜 · 모닝루틴 앱

밤에는 굿나잇콜로 하루를 정리하고, 아침에는 AI 캐릭터 넥스티가 전화로 깨운 뒤
브리핑 → 루틴 또는 콘텐츠 → 오늘의 포춘까지 함께 진행합니다. 발표 12/4.

## 사용자 흐름

```text
[밤]  굿나잇콜(Gemini Live) → 밤 기록 추출(내일 목표·컨디션·하루 한정 변경) → '내일의 한마디' 녹음 → 수면 음악
[아침] 알람(기상 볼륨 개인화) → 받기 / 미루기(최대 3번) → 브리핑(날씨·일정·어젯밤 기록)
      → 루틴 코칭 또는 콘텐츠(스트레칭·영어·끝말잇기) → 오늘의 포춘 → 리포트·한 줄 일기
```

- 바로 끊으면 다시 걸기: 첫 질문에 대답하기 전에 자주 끊는 사용자는 안내 뒤 5분 뒤 한 번 자동으로 다시 연결
- 개인화: 기상 볼륨 밴딧(받기 전 시작 볼륨), 대화 길이 밴딧(짧게·기본·길게). 말 강도는 사용자 설정값 고정

## 구조

```text
앱(Android) ──HTTP──▶ FastAPI 서버(Render) ──▶ Supabase(DB·Storage·Auth)
   └──WebSocket(서버가 발급한 1회용 토큰)──▶ Gemini Live
```

| 폴더 | 내용 | 문서 |
|---|---|---|
| `frontend/RespecLive` | Android 앱 (Kotlin, Jetpack Compose) | [frontend/README.md](frontend/README.md) |
| `ai/` | Gemini Live 지시문·함수, 추출·판정 작업, 개인화(밴딧), 시뮬레이션 | [ai/CONTRACTS.md](ai/CONTRACTS.md), [ai/SIMULATION.md](ai/SIMULATION.md) |
| `backend/` | FastAPI 서버 (API·서비스·저장소·AI 어댑터) | [backend/README.md](backend/README.md) |
| `supabase/` | DB 스키마·보안·시드, 변경 SQL `01`~`19` | [supabase/README.md](supabase/README.md) |
| `docs/` | DB 테이블 정의서(12/01판), 전체 코드 정리 | [docs/code-overview_11-30.md](docs/code-overview_11-30.md) |

## 기술 스택

- **Frontend**: Android, Kotlin, Jetpack Compose
- **AI**: Gemini API (Live 음성 대화, 텍스트 추출·판정)
- **Backend**: Python FastAPI, Render 배포
- **DB**: Supabase (PostgreSQL, Storage, Auth)

## 브랜치

```text
main                      ← Render가 이 브랜치를 배포
├── feat/frontend         이채원 (frontend/)
├── feat/ai               이예준 (ai/)
├── feat/backend-db       서찬미 (supabase/, backend/repositories/supabase.py, backend/jobs/maintenance.py)
└── feat/backend-service  임정우 (backend/ 나머지)
```

파트 브랜치끼리 병합은 허용하고, 다른 파트의 파일은 고치지 않습니다. 서버 변경은 `feat/backend-service`를 `main`에 병합해 배포합니다.
