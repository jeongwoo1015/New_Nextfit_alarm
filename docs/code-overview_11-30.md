# Re:Spec(Nextfit) 전체 코드 정리 + 11/30 결정 반영 현황

- 기준: 2026-11-30, `feat/backend-service` (15e692f + feat/ai 11/30 병합 ce33a0d + **AI 기준 맞춤(아래 7-1)**) + 아직 병합 안 한 `origin/feat/frontend`(df87535)
- 함께 정리한 문서: 「대화 길이 밴딧 · 바로 끊으면 다시 걸기 — 파트별 할 일」(11/30, PDF 4쪽) → 8~10장
- 완성본 목표: 8장(PDF 내용)이 1~7장(지금 코드)에 모두 반영된 상태. 남은 차이는 9~11장에 정리

---

## 1. 프로젝트 개요

AI 모닝콜·모닝루틴 앱. 밤에 굿나잇콜로 하루를 정리하고, 아침에 넥스티(AI 캐릭터)가 전화로 깨운 뒤 브리핑 → 루틴 또는 콘텐츠 → 포춘까지 진행한다.

```
앱(Android, Kotlin Compose) ──HTTP──▶ FastAPI 서버 ──▶ Supabase(DB·Storage·Auth)
   │                                     │
   └──WebSocket(1회용 토큰)──▶ Gemini Live ◀── 서버가 지시문 고정 토큰 발급(Gemini 키는 서버에만)
```

| 브랜치 | 담당 | 폴더 |
|---|---|---|
| `feat/frontend` | 이채원 | `frontend/RespecLive` |
| `feat/ai` | 이예준 | `ai/` |
| `feat/backend-db` | 서찬미 | `supabase/*.sql`, `backend/repositories/supabase.py`, `backend/jobs/maintenance.py`, `docs/*.docx` |
| `feat/backend-service` | 임정우 | `backend/` 나머지(base.py·models·services·api·memory 저장소·clients) |

파트 브랜치끼리 병합은 허용, 다른 파트 파일은 고치지 않는다. 발표 12/4.

---

## 2. 폴더·파일 구조

### 2-1. backend (FastAPI)

| 폴더 | 역할 | 주요 파일 |
|---|---|---|
| `app/` | 앱 생성·라우터 등록 | `main.py`(`create_app(repos, ai, clock, weather)` — 테스트에서 바꿔 끼움) |
| `core/` | 설정·인증·오류·KST | `config.py`(`PERSONALIZATION_MODE` 기본 rule), `auth.py`(Supabase JWT → user_id, `ensure_owner`), `errors.py`(`{"error":{code,message,details}}`), `timeutil.py` |
| `domain/` | DB 없이 동작하는 규칙 | `models.py`(데이터 클래스), `codes.py`(상수·값 목록), `alarm_rules`, `routine_rules`, `session_rules`, `step_rules`, `user_rules`, `wake_rules`, `bedtime_rules`, **`redial_rules`(11/30 신규)** |
| `services/` | 흐름·검사·저장 순서 | `user_service`, `alarm_service`, `routine_service`, `night_service`, `morning_service`, `wake_service`, **`redial_service`(11/30 신규)**, `history_service`, `music_service`, `wordchain_service` |
| `api/` | 엔드포인트·스키마 | `users`, `alarms`, `routines`, `night`, `morning`, `history`, `music`, `wordchain`, `schemas.py` |
| `repositories/` | DB 접근 | `base.py`(인터페이스 7묶음), `memory.py`(테스트용), `supabase.py`(backend-db), `seed.py`, `registry.py` |
| `clients/` | 외부 연결 | `ai_gateway.py`(유일하게 `ai.*`를 import, AI 없으면 503), `ai_stats.py`(리포트 통계), `fake_ai.py`(테스트), `weather.py`(OpenWeather, 30분 캐시) |
| `jobs/` | 배치 | `maintenance.py`(30일 원문 정리·FAILED 재추출·탈퇴), `seed_music.py` |
| `tests/` | pytest 33개 파일 | 네트워크·DB 없이 메모리 저장소 + `fake_ai`, `test_ai_real.py`는 실제 `ai` 함수 |

저장소 인터페이스(`repositories/base.py`) 7묶음: ① `UserRepository` ② `PresetRepository` ③ `AlarmRepository` ④ `NightRepository` ⑤ `SessionRepository` ⑥ `PersonalizationRepository` ⑦ `StorageClient`. 다른 사용자 행이면 None → 서버 404(존재 여부도 숨김).

### 2-2. ai (Gemini)

| 폴더 | 파일 | 역할 |
|---|---|---|
| `live/` | `config.py` | `build_setup(kind, 입력)`, `start_signal`, `token_request_body` |
| | `inputs.py` | `Persona`, `Weather`, `NightInput`, `BriefingInput`, `FortuneInput`, `CoachingInput`, `Step` |
| | `tools.py` | Live 함수: `end_session`, `start_routine`, `report_step_result`, `adjust_step_time`, `select_stretch_area`, `reschedule_alarm`, `update_setting`, `report_bedtime` |
| | `prompts/` | `night`, `briefing`, `fortune`, `coaching`, `common` |
| `tasks/` | `night_record` | 밤 원문 → RS_NIGHT_RECORD 칸 |
| | `routine_changes` | 밤 원문 → 항목별 시간 변경·범위(TOMORROW/ALWAYS) |
| | `content_steps`, `stretch_sets`, `quiz_bank` | 콘텐츠 3종(스트레칭·퀴즈·영어) 고정 5분 단계 |
| | `fortune` | 한마디 → 오늘의 포춘 문장 |
| | `wordchain` | 끝말잇기 판정 |
| | `important_day` | 내일 일정이 중요한 날인지(B36) |
| | `morning_plan` | 아침 순서표 |
| | `transcript` | 원문 정리 + **(feat/ai) 브리핑 대답 판정 `answered_first_question`, `answer_count`** |
| | `llm.py`, `music.py` | Gemini 텍스트 호출, 음악 9곡 프롬프트 |
| `personalization/` | `records`, `user_model` | 기록 → 통계(리포트와 같은 숫자) |
| | `rules`, `bandit`, `agent`, `logs`, `strategy`, `reward` | 전략 결정·학습(옛 코칭 밴딧 standard/gentle/push) |
| | **`length_bandit`(feat/ai 신규)** | 대화 길이 밴딧 short/standard/long |
| | **`rewake`(feat/ai 신규)** | 다시 걸기 굿나잇콜 안내 문장·실제로 말했는지 판정 |
| | `wake_volume` | 기상 볼륨 밴딧 |
| | `intensity` | 자동 강도 올리기(11/30부터 안 씀, 기록용으로 남김) |
| | `wake_sim`, `coach_sim`, **`length_sim`, `survey_sim`(feat/ai 신규)** | 시뮬레이션(발표용). 결과는 `ai/SIMULATION.md`, 그래프 `ai/sim_charts/*.png` |
| `devclient/` | | 앱 없이 실제 Gemini 시험하는 PC 도구 |
| `CONTRACTS.md` | | 팀 간 계약 문서(B1~B38). B37 대화 길이 밴딧, B38 다시 걸기 |

### 2-3. supabase (DB)

`01_schema.sql`(테이블 17개) → `02_security.sql`(RLS·버킷 4개) → `03_seed_presets.sql`(프리셋 M~Q) → `04_check.sql` → `05_test_data.sql`, 추가 변경 `06`~`17`(`17_game_winner.sql`까지). 정의서 최신판 `docs/Re Spec 최종 DB 테이블 정의서_11-28수정.docx`.

| 테이블 | 내용 |
|---|---|
| `rs_app_config` | 1행 상수: `routine_max_sec` 900, `content_duration_sec` 300, `stretch_duration_sec` 180 |
| `rs_user`, `rs_user_setting` | 사용자·설정(호칭·어조·성격·강도·`auto_intensity`·영어 수준·목소리·음악·테마·기상 볼륨 상한/다음 한 번) |
| `rs_routine_template`, `rs_routine_template_item` | 프리셋 5종(M~Q), 항목별 기본 시간(합 600초) |
| `rs_alarm`, `rs_alarm_routine_item` | 알람(`WAKE` 모닝콜 / `BEDTIME` 굿나잇콜, ROUTINE 또는 CONTENT), 알람별 항목 시간 |
| `rs_morning_session`, `rs_session_step` | 아침 세션(알람·날짜당 1행, `unique(alarm_id, session_date)`)과 단계 |
| `rs_night_record`, `rs_night_routine_item`, `rs_night_raw` | 밤 기록(추출 결과·하루 한정 변경), 내일만 항목 시간, 원문(30일 보관) |
| `rs_diary_photo`, `rs_ai_music` | 일기 사진, AI 음악 |
| `rs_strategy_log`, `rs_bandit_state` | 개인화 전략 로그(`reward numeric 0~1`), 학습 상태(키: 대화 길이 `length:user:{id}`(11/30, CHECK 추가 필요), 옛 코칭 `user:{id}`(보존만), 기상 볼륨 `wake:user:{id}`·`wake:global`) |
| `rs_wake_log` | 기상 볼륨 하루 1행(밤 결정 + 아침 결과) |

날짜 규칙: `record_date` = KST 저장 시각 − 12시간, `apply_date` = +1일(트리거). 서버는 service_role이라 모든 API가 user_id를 직접 비교.

### 2-4. frontend (Android)

`frontend/RespecLive/app/src/main/java/com/example/respeclive/`

| 폴더 | 역할 |
|---|---|
| `alarm/` | 알람 예약(`AlarmScheduler`)·울림(`AlarmReceiver`)·알림·재부팅 재예약·취침 알림 |
| `audio/` | 알람음·진동, 재기상 음악, 수면 음악(포그라운드 서비스), 목소리 녹음·받아쓰기, 통화 오디오 |
| `data/` | 서버 API(`RespecApi`, `ApiClient`), 로그인(`ServerAuth`), 기기 저장값(기상 볼륨·미루기·끝말잇기), 캘린더·위치 |
| `live/` | Gemini Live 연결(`LiveClient`, `LiveSession`), 마이크 입력·음성 출력 |
| `ui/` | 시작·로그인·온보딩, 홈, 알람, 모닝콜(`MorningCallScreen` 수신 → `MorningChatScreen` 대화 → `FortuneScene` → `MorningReportScreen`), 굿나잇콜, 콘텐츠·끝말잇기, 리포트, 일기, 내 정보, 설정, 넥스티 캐릭터 |

하단 탭: 콘텐츠 · 리포트 · 홈 · 일기 · 내 정보.

---

## 3. 전체 흐름

### 3-1. 밤 (굿나잇콜)
1. `POST /night/token` — 오늘·내일 일정, 내일 알람 시각·루틴 항목, **내일 기상 볼륨 결정**(올라가면 안내), **다시 걸기 안내(ON/OFF, 11/30)** 를 지시문에 넣은 1회용 Live 토큰.
2. Live 대화 → `POST /night/transcript` 원문 저장(202) → 볼륨 상승·다시 걸기 안내를 실제로 말했는지 확인해 상태 확정 → 백그라운드 추출(`extract_night_record` → 하루 한정 변경 대상 알람 → `parse_routine_changes` → 내일만/앞으로 계속 저장).
3. '내일의 한마디' 목소리 녹음 `PUT /night/records/{id}/voice` + 받아쓴 글 `PATCH .../voice-text` → 수면 음악.

### 3-2. 아침 (모닝콜)
1. 알람 울림 → `POST /morning/sessions {alarm_id, redial?}` — 세션 만들기(스냅샷) 또는 재연결. 그날 강도 = 설정값. 백그라운드: 포춘 문장 준비, 지난 세션 보상 따라잡기.
2. 받기 전: 기상 볼륨으로 울림, 8초 무응답이면 재기상 음악(`/rewake`). 첫 반응 단계 보고 `/wake-volume`.
3. 미루기 `/snooze` — 버튼(5분)·말(`reschedule_alarm`), 알람마다 3번. 3번 다 미룬 알람이 다시 울리면 자동 연결(`auto_connected`).
4. 브리핑 `/briefing-token` — 세션의 대화 길이(처음이면 이때 결정·로그), 날씨, 일정, 어젯밤 기록. 확인 멘트 마침 `/wake-check`, 잠든 시각 `/bedtime`.
5. **통화가 끝날 때마다 `/call-end`(11/30)** — 바로 끊음 판정, 다시 걸기 예약.
6. 포춘 `/fortune-token` → 루틴·콘텐츠 `/coaching-token` → 판정 `/steps/{n}/verdict` 등.
7. 포춘까지 끝까지 마치면 `/complete`(리포트 기상 성공), 종료 `/end`(보상·학습).

---

## 4. API 목록 (backend/README.md 기준)

| 경로 | 내용 |
|---|---|
| `GET /users/me`, `POST /onboarding`, `PATCH`·`DELETE /users/me` | 사용자, 온보딩(07:00 알람 생성), 탈퇴 |
| `GET`·`PATCH /settings`, `POST /settings/ai-change` | 설정(11/30 `redial_enabled` 추가, `auto_intensity`는 받기만), 대화로 설정 바꾸기 |
| `GET`·`POST /alarms`, `GET`·`PATCH`·`DELETE /alarms/{id}`, `GET`·`PUT /alarms/{id}/routine-items` | 알람, 항목 시간(30초 단위, 합계 ≤ 900초) |
| `GET /presets`, `GET /presets/{id}`, `GET /config/limits` | 프리셋, 상한 |
| `POST /night/token`, `POST /night/transcript`, `GET /night/records…`, `PUT …/voice`, `PATCH …/voice-text` | 굿나잇콜 |
| `POST /morning/sessions` | 세션 시작(`redial: true` = 다시 걸기로 울림, 그 밖의 시작은 오늘 예약된 다시 걸기 취소) |
| **`POST /morning/sessions/{id}/call-end`** | 11/30. `{reason: USER/ERROR/INTERRUPTED, transcript}` → `{session, quick_hangup, redial_at}` |
| **`POST /morning/sessions/{id}/redial/cancel`** | 11/30. 다시 걸 시각 전 직접 시작 등으로 취소(1회 쓴 것) |
| `…/rewake`, `…/response`, `…/snooze`, `…/wake-check`, `…/wake-volume`, `…/complete`, `…/bedtime`, `…/end` | 아침 기록 |
| `…/briefing-token`, `…/fortune-token`, `…/coaching-token` | Live 토큰 |
| `…/steps/{n}/verdict`, `PATCH …/steps/{n}`, `…/steps/{n}/duration`, `…/steps/{n}/score`, `…/stretch-area` | 단계 판정·체크·시간·게임 기록·스트레칭 부위 |
| `GET /morning/sessions/{id}`, `GET /morning/sessions/today` | 세션 보기 |
| `GET /wake-volume/next` | 다음 첫 모닝콜 시작 볼륨 |
| `POST /wordchain/turn` | 끝말잇기 판정(4초 예산) |
| `GET /reports`, `GET /contents/steps`, `GET /diary/calendar`, `GET /diary/{date}`, `PUT`·`DELETE /diary/{date}/photo` | 리포트·콘텐츠 기록·일기 |
| `GET /music/rewake`, `GET /music/sleep` | 음악 서명 URL |

---

## 5. 개인화 3종 (11/30 이후 구조)

| 구분 | 언제 | 무엇을 고름 | 학습 |
|---|---|---|---|
| 기상 볼륨 밴딧(`wake_volume`, 그대로) | 받기 전 | 시작 볼륨 1~5 | 그날 첫 모닝콜의 첫 자발적 반응 단계만(11/26). 미루기·재기상·확인 답변 제외. 상태 `wake:user:{id}`·`wake:global`, 칸 `all` 하나. **자동 연결(3번 미룬 뒤, 다시 건 통화)은 제외** |
| 대화 길이 밴딧(11/30 신규) | 받은 뒤 | short / standard / long (질문 2/3/5) | 세션(알람) 단위, 보상 1/0.5/0, ±1 준수 확인 |
| 말 강도 | — | 고르지 않음 | 사용자 설정값 고정(자동 올리기·당일 기준 안 폐기) |

`PERSONALIZATION_MODE`: off / rule / bandit / ab. 11/25 결정 = **bandit**(Render 환경 변수로 넣어야 함, 코드 기본값은 rule).

## 6. 기상 성공·미루기·리포트 규칙

- **리포트·일기 기상 성공(11/26)** = 포춘까지 끝까지 마친 세션(`flow_completed_at`, 앱이 `/complete`). 기상 성공률은 날마다 그날 첫 알람 기준, 평균 기상 시각은 그날 가장 이른 첫 응답(B34).
- **`wake_success`(AI 입력용)** = 확인 멘트를 모두 마침 + 그때까지 미루기·재기상 0회. 어느 통화에서든 미루면 그날 실패.
- **미루기**: 버튼·말 합쳐 알람마다 3번(`SNOOZE_LIMIT`). 3번 다 미룬 알람이 다시 울리면 자동 연결. 볼륨 학습에는 영향 없음.
- **다시 걸기(11/30)**: 미루기 3회와 따로 센다. 다시 건 통화로 포춘까지 마치면 같은 세션의 기상 성공.

## 7. 서버의 11/30 구현 (15e692f, 지금 브랜치)

| 위치 | 내용 |
|---|---|
| `domain/codes.py` | `CONVERSATION_LENGTHS`, `CALL_END_REASONS`, `CALL_KINDS`(BRIEFING/FORTUNE/COACHING), `REDIAL_MODES`(OFF/PENDING_ON/ON), `REDIAL_STATUSES`(SCHEDULED/CONNECTED/CANCELED), `REDIAL_AFTER_MIN=5`, `REDIAL_WINDOW=5`, `REDIAL_ON_HANGUPS=2`, `REDIAL_OFF_STREAK=3`, `REDIAL_LOCK_SESSIONS=3`, `REDIAL_OFF_NOTICE_TRIES=2` |
| `domain/models.py` | `UserSetting`: `redial_enabled`, `redial_mode`, `redial_mode_changed_at`, `redial_off_notice_tries` / `MorningSession`: `answer_count`(브리핑 통화만), `quick_hangup_count`, `last_call_end_reason`, `redial_status`, `redial_at` |
| `domain/redial_rules.py` | `judge_call`(AI를 못 쓸 때의 같은 기준: 넥스티 첫 발화 뒤 글자 한 자 이상, 이어진 발화는 한 번), `is_quick_hangup`(reason USER + 대답 없음, transcript 없으면 아님), `received`(받은 세션), `locked`(변경 뒤 받은 세션 3개 미만), `next_mode`(5개 중 2개 → PENDING_ON / 3연속 기상 확인 → OFF), `notice`(오늘 밤 ON/OFF/""), `notice_said`(서버 기본 안내 판정) |
| `services/redial_service.py` | `update_mode`(통화 끝날 때 모드 재계산, 최근 30일), `tonight_notice`, `after_night_talk`(ON은 말했을 때만 켜고, OFF 안내는 최대 2번) |
| `services/morning_service.py` | `start(redial)`: SCHEDULED → CONNECTED, 다른 세션 예약 취소 / `call_end(call)`: 브리핑 통화만 대답 횟수 합산·바로 끊음 +1·모드 ON이고 이 세션에 아직 없으면 5분 뒤 예약 / `cancel_redial` / `end`: 다시 울릴 예정(SCHEDULED 또는 미루기 시각 전)이면 보상 미룸 / `learn_strategy(session_id)`: 세션 로그 기준, 제외면 `exclude_strategy_log` / `_important_day`: 그날 볼륨 결정의 중요한 날 / `learn_past_strategies`: `list_unrewarded_logs` 7일 / `_strategy`: 세션 로그가 있으면 같은 문장 / `_today_intensity`: 설정값 그대로 / 브리핑 입력 `redial` |
| `services/wake_service.py` | `_auto(s)` = `auto_connected` 또는 `redial_status == CONNECTED` → 볼륨 보고 409·학습 제외 |
| `services/night_service.py` | 밤 토큰에 `redial_notice`, 저장 때 `after_night_talk` |
| `services/user_service.py` | `redial_enabled=false`면 모드 OFF·안내 없음 |
| `clients/ai_gateway.py` | `today_intensity` 제거, `decide_strategy` = `LengthBandit` + `important_day`, `learn_strategy` = `length_outcome`(제외 사유 포함), `judge_call` = AI `answered_first_question`·`answer_count`, `redial_notice_announced` = AI `rewake_announced`, 브리핑 `rewake`·굿나잇콜 `rewake_notice` 전달 |
| `repositories/base.py`·`memory.py` | `get_session_strategy_log`, `list_unrewarded_logs`(보상·제외 사유 없는 것), `exclude_strategy_log` |
| `tests/test_redial.py` 외 | 다시 걸기·세션 단위 학습 테스트 (backend 287 + ai 655 통과) |

### 7-1. AI 기준으로 맞춘 것 (11/30 저녁, 팀 확정)
| 항목 | PDF | 확정(AI 기준) | 서버 반영 |
|---|---|---|---|
| 0.5 보상의 미루기 | 말로 미루기만 | **버튼·말 합친 `snooze_count`** | `length_outcome(snooze_count=session.snooze_count)`, `voice_snooze_count` 칸 삭제(DB 요청에서도 뺌) |
| 대답 기준 | 공백 빼고 2글자 이상 | **글자 한 자 이상("네"·"응"도 대답), 이어진 사용자 발화는 한 번** | AI 함수 사용, 서버 대체 규칙도 같게 |
| 대답 횟수 범위 | (언급 없음) | **브리핑 통화만**(다시 건 통화는 합, 코칭·포춘 제외) | `call-end`에 `call`(필수) 추가, BRIEFING만 판정 |

---

## 8. 11/30 결정 문서 전문 정리 (PDF)

근거: 11/29 제안 두 건(「대화 길이 밴딧 최종 구성」, 「바로 끊으면 다시 걸기 규칙 제안」).

### 8-1. 바뀌는 것 한눈에

| 구분 | 지금 | 바뀐 뒤 |
|---|---|---|
| 받은 뒤 밴딧 | 코칭 밴딧: standard / gentle / push(말투 강도·브리핑 길이·응원), 상황 칸 있음, 보상 = 단계 수행 비율 | 대화 길이 밴딧: 짧게 / 기본 / 길게, Thompson Sampling, 사용자별, 상황 1칸, 보상 1 / 0.5 / 0 |
| 말 강도 | 설정 강도 + 자동 올리기(최근 3번 중 2번 힘들면 +1), 11/26 당일 기준 안 시험 중 | 사용자 설정값 고정. 자동 올리기·당일 기준 안 모두 폐기 |
| 바로 끊음 | 제한 없음 | 최근 받은 세션 5개 중 2개 이상이면 굿나잇콜 안내 후 "다시 걸기 모드" → 바로 끊으면 5분 뒤 1회 자동 연결 |
| 볼륨 밴딧 | 그대로 | 그대로. 다시 건 통화는 학습 제외 |

### 8-2. 용어
- **바로 끊음**: 받기 후 첫 질문("개운해요, 아직 졸려요?")에 대답하기 전에 사용자가 직접 종료(종료 버튼·뒤로 가기). 연결 오류·전화 수신·미루기·받지 않고 끄기는 아님.
- **학습 단위(세션)**: 알람 1개 = 세션 1개(미루기·다시 걸기 포함, 낮잠 포함).
- **대화 길이 보상**: 1 = 포춘까지 마침 + 재기상·말로 미루기·바로 끊음 없음 / 0.5 = 포춘까지 마쳤지만 셋 중 하나 이상 / 0 = 끝까지 못 마침.

### 8-3. AI (이예준)
1. [12/1] 대화 길이 밴딧 구현(`ai/personalization`): 선택지 short / standard / long, 사용자별 Thompson Sampling, 상황 칸 제거(1칸). 보상 0.5가 있으므로 Beta 갱신은 α += r, β += 1 − r.
2. [12/1] 중요한 날: 탐색 없이 평균이 가장 높은 선택지. 기존 SAFE_ARMS(피곤한 날·KIND 사용자 제한)는 말투 기준이라 제거.
3. [12/1] 보상 함수 교체: `coaching_reward`(단계 수행 비율) → 1 / 0.5 / 0. 입력 = 포춘 완료 여부, 재기상 횟수, 말로 미루기 횟수, 바로 끊음 여부.
4. [12/1] 준수 확인 함수: 계획 질문 수 ±1 안이면 정상(짧게 대답 1~3번, 기본 2~4번, 길게 4번 이상), 벗어나면 학습 제외. 포춘까지 마친 세션에만 적용, 못 마친 세션은 제외하지 않고 보상 0.
5. [12/1] transcript 판정 함수 2개(`ai/tasks/transcript.py`, 서버가 호출): ① 첫 질문에 대답했나 = 넥스티 첫 발화 뒤 사용자 발화(공백 빼고 2글자 이상)가 있나 ② 실제 대답 횟수(같은 기준). AI 함수 호출로 판정하지 않음.
6. [12/1] 브리핑 프롬프트 길이별 분기: 짧게 = 컨디션·마무리 질문, 브리핑 2~3문장 / 기본 = + 잠든 시각, 4~6문장(현재 방식) / 길게 = + 일정·기대되는 일, 4~6문장. 콘텐츠 길이는 같음. 말 강도는 설정값 그대로.
7. [12/1] 자동 강도 규칙(`intensity.py`) 사용 중지, 11/26 당일 기준 강도 안 폐기.
8. [12/2] 다시 걸기 첫마디 프롬프트: "방금 끊으셨죠? 일어나셨는지만 확인할게요. 지금 개운해요, 아직 졸려요?"로 기상 확인부터. 길이는 처음 고른 것 유지.
9. [12/2] 굿나잇콜 안내 2종과 "실제로 안내했는지" 판정(볼륨 상승 알림과 같은 방식): 켜짐 = 켜기 전에 미리 안내 / 해제 = 이미 끈 뒤 알림(못 하면 다음 날 1회 재시도).
10. [12/3] 시뮬(`coach_sim`) 대화 길이 밴딧 기준으로 다시 만들기(발표용 학습 효과).
11. [12/1, 12/2 추가] CONTRACTS.md 갱신: 전략 필드(대화 길이), 보상·준수 입력, transcript 판정 함수, 다시 건 통화 표시, 볼륨 학습 제외 규칙.

### 8-4. Backend-Service (임정우)
1. [12/1] 전략 선택·학습을 대화 길이 밴딧으로 교체(`morning_service`). 키 `user:{id}` 유지, 새 상태로 처음부터 시작(기존 코칭 상태는 읽지 않고 행은 보존). 브리핑 토큰 발급 때 고른 길이를 AI에 넘기고, 세션에 길이·탐색 여부 저장.
2. [12/1] 자동 강도 제거: 그날 강도 = 저장된 설정값(`intensity`)만. `auto_intensity`는 무시(칸 삭제는 발표 뒤).
3. [12/1] 바로 끊음 기록 API: 앱이 보낸 종료 이유(사용자 종료 / 오류 / 전화 수신) + transcript를 AI 판정 함수로 판정해 바로 끊음·대답 횟수 저장. transcript가 없으면 바로 끊음 아님.
4. [12/1] 보상 계산·학습: 세션이 끝날 때(포춘 완료 또는 그날 종료) 1 / 0.5 / 0 계산. 포춘까지 마친 세션만 준수 확인(±1), 벗어나면 제외하고 사유를 로그에.
5. [12/2] 다시 걸기 모드 상태: 최근 받은 세션 5개 중 바로 끊음 2개 이상 → 켜기 대기 → 굿나잇콜 안내 확인 뒤 켜짐(못 하면 다음 굿나잇콜까지 대기). 3세션 연속 기상 확인 완료 → 바로 해제 + 해제 안내 대기(그날 밤, 못 하면 다음 날 1회 더). 변경 뒤 3세션 잠금, 설정에서 끄면 항상 꺼짐.
6. [12/2] 다시 걸기 예약: 모드 켜짐 + 바로 끊음이면 응답에 "5분 뒤 자동 연결" 시각을 내려줌. 알람마다 1회, 다시 건 통화에서 또 끊으면 그날 끝. 그 전에 다른 알람이 울리거나 사용자가 직접 모닝콜을 시작하면 취소(1회 쓴 것으로). 같은 세션, 미루기 3회와 따로 셈.
7. [12/2] 볼륨 학습에서 다시 건 통화 제외(3회 미루기 뒤 자동 연결과 같은 처리).
8. [12/2] 리포트: 다시 건 통화로 포춘까지 마치면 같은 세션의 기상 성공.
9. [12/2] 굿나잇콜 입력에 안내 지시(켜짐 / 해제) 넣고, 통화 뒤 안내 여부를 받아 상태 반영.
10. [12/3] 메모리 저장소·테스트 갱신, 통합 테스트 진행, Render 환경 변수 `PERSONALIZATION_MODE=bandit` 유지 확인.

### 8-5. Backend-DB (서찬미) — DB 정의서 개정 + supabase.py 반영
1. [12/1] 아침 세션: 대화 길이(SHORT / STANDARD / LONG), 탐색 여부, 실제 대답 횟수, 바로 끊음 여부(또는 횟수), 통화 종료 이유, 다시 걸기 상태(없음 / 예약 / 연결됨 / 취소)·예약 시각. 스키마는 12/2 분까지 12/1에 한 번에.
2. [12/1] 사용자 설정: 다시 걸기 모드 상태(OFF / 켜기 대기 / ON), 해제 안내 대기·재시도 횟수, 마지막 상태 변경 시점(3세션 잠금용), 사용자가 직접 끔 여부. `auto_intensity` 칸은 발표 전에는 그대로 두고(사용 안 함), 삭제는 발표 뒤.
3. [12/1] `rs_strategy_log`: 전략 값이 대화 길이로 바뀜, 보상 0.5 허용(실수형), 학습 제외 사유 칸.
4. [12/1] `rs_bandit_state`: 대화 길이 밴딧 상태 행 추가. 기존 코칭 밴딧 행은 지우지 않고 보존(발표 분석용).
5. [12/1] `app_config` 상수: 재연결 5분, 최근 5개 중 2개, 해제 3세션 연속, 변경 후 3세션 잠금, 준수 허용 ±1.
6. [12/1] 조회: "최근 받은 세션 5개"(낮잠 포함, 받지 않은 세션 제외) 쿼리.

### 8-6. Frontend (이채원)
1. [12/1] 통화 종료 구분: 종료 버튼·뒤로 가기 = 사용자 종료 / 연결 오류·전화 수신 = 아님. 서버에 종료 이유 전송.
2. [12/1] 바로 끊어도 항상 transcript 전송 — 바로 끊음·대답 횟수 판정이 transcript 기준이라 필수(안 오면 바로 끊음으로 안 셈).
3. [12/1] 설정 화면: "말 강도 자동 올리기" 토글 제거.
4. [12/2] 다시 걸기: 서버가 내려준 시각(5분 뒤)에 알람이 울리고 받기 버튼 없이 바로 모닝콜 연결 — 3회 미루기 뒤 자동 연결 흐름 재사용. 백그라운드·잠금 상태에서도 울리도록 로컬 알람으로 예약.
5. [12/2] 예약 취소: 다시 걸 시각 전에 다른 알람이 울리거나 사용자가 직접 모닝콜을 시작하면 로컬 예약을 취소하고 서버에 알림.
6. [12/2] 설정 화면: "다시 걸기" 끄기 토글 추가.
7. 대화 길이는 Live 대화 안에서만 달라짐 — 화면 변화 없음 확인.

### 8-7. 결정 사항 (11/30)
1. **"첫 질문에 대답함" 판정 = transcript로 서버가 판정.** 넥스티 첫 발화 이후 사용자 발화가 하나라도 있으면(공백 빼고 2글자 이상) 대답함. AI 함수 호출은 쓰지 않음(말하는 중 끊으면 호출이 안 됨). transcript가 안 오면 바로 끊음으로 치지 않음.
2. **준수 확인 = 계획 질문 수 ±1.** 짧게(2) 대답 1~3번, 기본(3) 2~4번, 길게(5) 4번 이상이면 정상, 벗어나면 학습 제외. 포춘까지 마친 세션에만 확인하고, 못 마친 세션은 제외하지 않고 보상 0으로 학습.
3. **모드 해제 = 바로 끄고 그날 밤 굿나잇콜에서 안내.** 끄는 건 사용자에게 유리하므로 사전 안내 불필요. 그날 못 알리면 다음 굿나잇콜에서 한 번 더 시도, 그래도 못 하면 넘어감.
4. **재연결 5분 사이에 다른 알람이 겹치면 = 재연결 취소, 다음 알람 우선.** 다시 걸 시각 전에 다른 알람이 울리거나 사용자가 직접 모닝콜을 시작해도 취소. 그 알람의 "1회"는 쓴 것으로 침.
5. **기존 코칭 밴딧 상태·auto_intensity = 쓰지 않음, 행은 남김.** 대화 길이 밴딧은 새 상태로 처음부터. 예전 상태 행과 strategy_log는 발표 분석용으로 DB에 보존. 강도는 저장된 설정값(intensity)만 사용, auto_intensity 칸 삭제는 발표 뒤.
6. **범위 = 두 가지 모두 발표(12/4) 전에 넣음.** 대화 길이 밴딧·강도 고정·보상, 바로 끊음 기록, 다시 걸기 모드(상태 계산·굿나잇콜 안내·5분 뒤 자동 연결·설정 토글) 전부. 순서: 대화 길이 밴딧·강도 고정·바로 끊음 기록(12/1) → 다시 걸기 모드(12/2) → 통합 테스트(12/3). 실제 데이터가 짧으므로 발표의 학습 효과는 시뮬레이션으로 보여줌.

---

## 9. PDF 항목별 반영 현황 (11/30 저녁 기준)

표기: ✅ 완료 / 🟡 일부 / ⬜ 아직 / (브랜치) = 아직 병합 안 한 곳에만 있음. feat/ai는 병합 완료(ce33a0d)

### 9-1. AI
| # | 항목 | 상태 | 비고 |
|---|---|---|---|
| 1 | 대화 길이 밴딧 | ✅ | `length_bandit.LengthBandit`, 상태에 `"kind": "length"`, 옛 상태는 읽지 않음 |
| 2 | 중요한 날 탐색 없음, SAFE_ARMS 제거 | ✅ | `choose(important_day=True)` → 평균 최고, 확률 1 |
| 3 | 보상 1/0.5/0 | ✅ | `reward.length_reward`·`length_outcome`, 미루기 = 버튼+말 합산(7-1 확정) |
| 4 | 준수 확인 ±1 | ✅ | `reward.length_compliant`, 벗어나면 `reward=None` + `excluded` 사유 |
| 5 | transcript 판정 2개 | ✅ | `answered_first_question`, `answer_count` — 1글자 이상·브리핑 통화만·연속 발화 1번(7-1 확정) |
| 6 | 브리핑 길이별 분기 | ✅ | `briefing_rules()` short/standard/long, `BriefingInput.conversation_length` |
| 7 | 자동 강도 사용 중지 | ✅ | 함수는 남김, 서버가 안 부름 |
| 8 | 다시 걸기 첫마디 | ✅ | `BriefingInput.rewake=True` |
| 9 | 굿나잇콜 안내 2종·판정 | ✅ | `NightInput.rewake_notice`, `rewake.rewake_announced` |
| 10 | 시뮬 다시 만들기 | ✅ | `length_sim.py`, `survey_sim.py`, `ai/SIMULATION.md`, 그래프 3장 |
| 11 | CONTRACTS 갱신 | ✅ | B37·B38, 서버 연결 항목 22~24 |

### 9-2. Backend-Service
| # | 항목 | 상태 | 남은 것 |
|---|---|---|---|
| 1 | 대화 길이 밴딧 교체 | 🟡 | `LengthBandit`·`important_day`·세션 단위 로그·재사용 완료. 브리핑 길이는 전략 문장의 표시로 전달(AI가 `conversation_length` 없이도 같은 길이). **세션에 길이·탐색 여부 칸 저장만 남음**(DB 칸 필요) |
| 2 | 자동 강도 제거 | ✅ | — |
| 3 | 바로 끊음 기록 API | ✅ | `POST …/call-end` (`call` 필수, 브리핑만 판정), AI 판정 함수 사용 |
| 4 | 보상 계산·학습 | ✅ | `length_outcome`, 제외 사유 저장(`excluded_reason`, 다시 매기지 않음), 11/30 전 코칭 로그 제외. DB 칸 필요 |
| 5 | 다시 걸기 모드 상태 | ✅ | DB 칸 필요(9-3) |
| 6 | 다시 걸기 예약·취소 | ✅ | — |
| 7 | 볼륨 학습 제외 | ✅ | `_auto(s)` |
| 8 | 리포트 기상 성공 | ✅ | 같은 세션이라 `/complete` 그대로 |
| 9 | 굿나잇콜 안내 지시·반영 | ✅ | `rewake_notice` 전달, `rewake_announced`로 확인. 실제 모델 통화 확인은 남음 |
| 10 | 메모리 저장소·테스트·통합·Render | 🟡 | 메모리·테스트 됨(병합 후 backend 287·ai 655 통과). 통합 테스트, Render 확인 남음 |

### 9-3. Backend-DB
| # | 항목 | 상태 | 서버가 쓰는 칸 이름 |
|---|---|---|---|
| 1 | 세션 칸 | ⬜ | `answer_count`, `quick_hangup_count`, `last_call_end_reason`, `redial_status`, `redial_at` + **(서버에 아직 없음)** `conversation_length`(SHORT/STANDARD/LONG), `length_explored` |
| 2 | 설정 칸 | ⬜ | `redial_enabled`, `redial_mode`, `redial_mode_changed_at`, `redial_off_notice_tries` |
| 3 | `rs_strategy_log` | 🟡 | `reward numeric(6,5) 0~1`이라 0.5는 이미 됨. **`excluded_reason` text 칸 추가 필요**, `strategy_id`(varchar 30)에 short/standard/long |
| 4 | `rs_bandit_state` | ⬜ | **키 CHECK에 `'length:user:' || user_id` 추가(서버 배포 전에)**. 옛 `user:{id}` 행은 그대로 둠 |
| 5 | `app_config` 상수 | ⬜ | 서버는 지금 `codes.py` 상수 사용 |
| 6 | 최근 받은 세션 5개 쿼리 | ⬜ | 서버는 지금 최근 30일 `recent_records`를 가져와 `redial_rules.received_sessions`로 거름 |
| — | 저장소 함수 | ⬜ | `get_session_strategy_log`, `list_unrewarded_logs`(보상·제외 사유 없는 것), `exclude_strategy_log` (`supabase.py`) |

### 9-4. Frontend
| # | 항목 | 상태 |
|---|---|---|
| 1·2 | 종료 이유 + 통화 종류(`call`) + transcript를 `call-end`로 전송 | ⬜ |
| 3 | 자동 올리기 토글 제거 | ✅ (feat/frontend df87535) |
| 4 | `redial_at`에 로컬 알람, 받기 없이 연결(`redial: true`) | ⬜ |
| 5 | 예약 취소 → `/redial/cancel` | ⬜ |
| 6 | "다시 걸기" 끄기 토글(`PATCH /settings {redial_enabled}`) | ⬜ |
| 7 | 화면 변화 없음 확인 | ⬜ |

---

## 10. 서버 ↔ AI 연결 (11/30 저녁 맞춤 완료)

| 기능 | 서버 `ai_gateway` | AI 함수·칸 |
|---|---|---|
| 대답 판정 | `judge_call` | `tasks.transcript.answered_first_question`, `answer_count` |
| 안내 판정 | `redial_notice_announced` | `personalization.rewake.rewake_announced` |
| 다시 건 통화 | `BriefingContext.redial` | `BriefingInput.rewake` |
| 대화 길이 | 전략 문장(`briefing_block`)으로 전달 | `BriefingInput.conversation_length`는 비워 둠(문장 표시로 같은 길이) |
| 굿나잇콜 안내 | `NightContext.redial_notice` | `NightInput.rewake_notice` |
| 전략 결정 | `decide_strategy(..., important_day)` | `LengthBandit.from_dict` + `agent.decide(important_day=)` |
| 학습 | `learn_strategy` | `reward.length_outcome` + `agent.learn` |

`length_outcome` 입력: `length` = 로그 `strategy.conversation_length`(없으면 11/30 전 로그라 제외), `fortune_done` = `flow_completed_at` 있음, `rewake_count`, `snooze_count`(버튼·말 합), `hung_up` = `quick_hangup_count > 0`, `answers` = 세션 `answer_count`(브리핑 통화 합, None이면 준수 확인 건너뜀).

## 11. PDF와 구현이 다른 점·결정 필요 (완성본 전에 정리)

| # | 내용 | PDF | 지금 구현 | 제안 |
|---|---|---|---|---|
| ① | 0.5 보상의 미루기 | 말로 미루기 | — | **결정: AI 기준(버튼+말 합산)**, 반영 완료 |
| ② | 대답 기준 | 2글자 이상 | — | **결정: AI 기준(1자 이상, 연속 발화 1번)**, 반영 완료 |
| ③ | 대답 횟수 범위 | 언급 없음 | — | **결정: AI 기준(브리핑 통화만)**, `call-end`에 `call` 필수로 반영 완료 — 앱이 보내야 함 |
| ④ | 밴딧 상태 키 | `user:{id}` 유지 + 옛 행 보존 | 같은 키면 옛 행이 덮어써짐 | **결정(11/30): 새 키 `length:user:{id}`**. 서버 반영 완료, DB CHECK 수정 필요(서버보다 먼저 배포). 옛 `user:{id}` 행은 그대로 보존 |
| ⑤ | 세션에 길이·탐색 여부 | 저장 | 서버 모델에 칸 없음(전략 로그에만 있음) | `MorningSession.conversation_length`·`length_explored` 추가, DB 칸 이름 확정 |
| ⑥ | 제외 사유 로그 | `rs_strategy_log`에 칸 | 서버는 `excluded_reason`·`exclude_strategy_log`로 저장(메모리 저장소) | DB 칸·`supabase.py` 함수만 남음 |
| ⑦ | app_config 상수 | DB `app_config` | `codes.py` 상수 | DB 칸이 생기면 `get_app_config`에서 읽고 없으면 `codes` 값 |
| ⑧ | 다시 걸기 모드 상태 중 "켜기 대기" 시점 | — | `PENDING_ON`에는 `redial_mode_changed_at`을 안 찍음(켜진 시점부터 잠금) | 그대로 두되 정의서에 명시 |

---

## 12. 남은 작업 순서 (완성본까지)

**12/1**
- [x] (service) feat/ai 병합 → `ai_gateway` 이름 맞추기
- [x] (service) `decide_strategy`를 `LengthBandit`·`important_day`로
- [ ] (service) 세션에 길이·탐색 여부 저장(DB 칸 확정 뒤)
- [x] (service) `learn_strategy`를 `length_outcome`으로, 제외 사유 저장
- [x] (팀) 11장 ①~③ 결정(AI 기준)
- [x] (팀) 11장 ④ 밴딧 상태 키 = `length:user:{id}`
- [ ] (db) `rs_bandit_state` 키 CHECK 수정 — 서버 배포 전에
- [ ] (db) 세션·설정·전략 로그 칸, 밴딧 키, 저장소 함수 2개, `supabase.py` 반영
- [ ] (app) `call-end` 전송(종료 이유 + 통화 종류 `call` + transcript)

**12/2**
- [ ] (app) `redial_at` 로컬 알람·`redial: true` 자동 연결, `/redial/cancel`, 다시 걸기 토글
- [ ] (service) 굿나잇콜 `rewake_notice` 흐름 실제 모델로 확인

**12/3**
- [ ] (service) 메모리 저장소·테스트 갱신, 통합 테스트(받기 → 바로 끊음 → 5분 뒤 다시 걸기 → 포춘 완료 → 보상 0.5)
- [ ] (service) Render `PERSONALIZATION_MODE=bandit` 확인
- [ ] (ai) 발표용 시뮬 그래프 확정(`ai/SIMULATION.md`)

**발표 뒤**
- `auto_intensity` 칸 삭제, 옛 코칭 밴딧 코드(`ContextualBandit` ARMS·`coaching_reward`·`coach_sim`·`intensity.today_intensity`) 정리
