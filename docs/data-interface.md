# Re:Spec Common Data Interface

Frontend / AI / Backend 간 데이터 형식이 어디에 정리돼 있는지 모은 문서입니다. 내용은 각 문서가 기준입니다.

| 구간 | 기준 문서 | 내용 |
|---|---|---|
| 앱 ↔ 서버 (HTTP) | [backend/README.md](../backend/README.md) "API" 표, 서버 실행 뒤 `/docs`(OpenAPI) | 엔드포인트별 요청·응답, 오류 형식 `{"error": {"code", "message", "details?"}}` |
| 서버 ↔ AI (Python 함수) | [ai/CONTRACTS.md](../ai/CONTRACTS.md) (B1~B38) | Live 입력(`NightInput`·`BriefingInput`·`FortuneInput`·`CoachingInput`), 추출 결과, 개인화 결정·보상 |
| 앱 ↔ Gemini Live | [ai/CONTRACTS.md](../ai/CONTRACTS.md) Live 함수 | `end_session`, `start_routine`, `report_step_result`, `adjust_step_time`, `select_stretch_area`, `reschedule_alarm`, `update_setting`, `report_bedtime` — 앱이 받아서 서버 API로 전달 |
| 서버 ↔ DB | [Re Spec 최종 DB 테이블 정의서_12-01수정.docx](Re%20Spec%20최종%20DB%20테이블%20정의서_12-01수정.docx), [supabase/README.md](../supabase/README.md) | 테이블 17개, 값 목록(CHECK), 날짜 규칙 |
| 서버 저장소 함수 | `backend/repositories/base.py` | 7묶음 인터페이스(메모리·Supabase 구현 공통) |

## 자주 쓰는 공통 규칙

- 시간대는 모두 KST. 밤 기록 `record_date` = 저장 시각 − 12시간, `apply_date` = 다음 날.
- 대화 원문(transcript)은 `[{"role": "user" | "assistant", "text": ...}]`.
- 통화 종료 이유 `USER` / `ERROR` / `INTERRUPTED` / `DONE`, 통화 종류 `BRIEFING` / `FORTUNE` / `COACHING`.
- 루틴 시간은 30초 단위, 알람 합계 900초 이하. 콘텐츠는 5분 고정(스트레칭 3분).
