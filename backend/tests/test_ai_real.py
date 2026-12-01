"""RealAIGateway를 실제 `ai` 패키지 함수로 확인한다 (feat/ai 병합 후).

네트워크는 쓰지 않는다: Gemini 텍스트 호출은 FakeLLM, Live 토큰 발급 HTTP는 httpx.MockTransport로 바꿔 끼운다.
서버가 넘기는 입력이 AI 쪽 데이터 클래스·지시문 조립과 맞는지, 결과를 정의서 11/01 형식으로 바꾸는지를 본다.
"""
import json
from dataclasses import replace
from datetime import date, datetime, time

import httpx
import pytest

pytest.importorskip("ai.live.config")

from backend.clients.ai_gateway import (BriefingContext, CalendarEvent, CoachingContext, CoachStep, ItemChange,  # noqa: E402
                                        NightContext, NightView, Persona, RealAIGateway, SettingsView, StrategyLearning,
                                        WakeInputs,
                                        Weather, to_item_changes)
from backend.core.timeutil import KST  # noqa: E402
from backend.domain.models import AlarmRoutineItem, MorningSession, RecentRecords, SessionStep, StrategyLog  # noqa: E402

PERSONA = Persona("정우님", "CASUAL", "FRIENDLY", "MALE")
NIGHT = NightView("발표를 잘 마쳤다", "보고서 끝내기", ("10시 회의",), "TIRED", "지쳤지만 뿌듯함", "잘했어요", "")
TALK = [{"role": "assistant", "text": "오늘 어땠어?"}, {"role": "user", "text": "발표 잘 끝났어. 스트레칭은 빼 줘"}]


class FakeLLM:
    """generate_json(system, user) — 받은 지시문을 기록하고 정해 둔 JSON을 돌려준다."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def generate_json(self, system, user):
        self.calls.append((system, user))
        return self.answers.pop(0)


def gateway(llm=None, tokens=None):
    tokens = tokens if tokens is not None else []

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        tokens.append((request.headers.get("x-goog-api-key"), body))
        return httpx.Response(200, json={"name": f"auth_tokens/{len(tokens)}"})
    return RealAIGateway("test-key", http=httpx.Client(transport=httpx.MockTransport(handler)), llm=llm), tokens


def system_text(body):
    return body["bidiGenerateContentSetup"]["systemInstruction"]["parts"][0]["text"]


def tool_names(body):
    return [f["name"] for f in body["bidiGenerateContentSetup"]["tools"][0]["functionDeclarations"]]


def test_night_token_builds_real_setup():
    gw, tokens = gateway()
    t = gw.issue_night_token(NightContext(PERSONA, "23:30", (CalendarEvent("발표", "14:00", "15:00"),), (),
                                          "07:00", ("스트레칭 (축소)", "물 한 잔"), (180, 60)))
    key, body = tokens[0]
    assert key == "test-key" and t.token == "auth_tokens/1" and body["uses"] == 1
    assert t.start_signal and t.model.startswith("models/")
    text = system_text(body)
    assert "정우님" in text and "발표" in text and "스트레칭 (축소)" in text and "3분" in text
    assert body["bidiGenerateContentSetup"]["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Puck"
    assert tool_names(body) == ["update_setting", "end_session"]                # 11/21 대화로 설정 바꾸기(B22)
    gw.issue_night_token(NightContext(PERSONA, "23:30", settings=SettingsView("JAZZ", 4, "USER", 3)))
    text = system_text(tokens[-1][1])
    assert "[현재 설정]" in text and "재즈" in text and "시작 4단계 (사용자가 정한 값)" in text and "상한: 3단계" in text


def test_briefing_token_routine_and_skip():
    gw, tokens = gateway()
    gw.issue_briefing_token(BriefingContext(PERSONA, "07:02", (CalendarEvent("회의", "10:00"),), NIGHT,
                                            program_name="현실 모닝루틴", strategy_block="[오늘의 전략]\n- 테스트"))
    body = tokens[-1][1]
    assert "07:02" in system_text(body) and "보고서 끝내기" in system_text(body) and "[오늘의 전략]" in system_text(body)
    assert tool_names(body) == ["start_routine", "reschedule_alarm", "report_bedtime", "update_setting", "end_session"]   # 루틴이 이어진다, 말로 미루기(B21), 말한 잠든 시각(B33)
    gw.issue_briefing_token(BriefingContext(PERSONA, "07:02", night=NIGHT, program_name="현실 모닝루틴", coaching_skipped=True))
    assert tool_names(tokens[-1][1]) == ["reschedule_alarm", "report_bedtime", "update_setting", "end_session"]   # 코칭 안 하는 날은 start_routine 없음
    gw.issue_briefing_token(BriefingContext(PERSONA, "07:02", night=NIGHT, program_name="현실 모닝루틴", snoozes_today=3))
    assert tool_names(tokens[-1][1]) == ["start_routine", "report_bedtime", "update_setting", "end_session"]   # 하루 3번 미뤘으면 더 못 미룸


def test_briefing_token_weather():
    gw, tokens = gateway()
    gw.issue_briefing_token(BriefingContext(PERSONA, "07:02", program_name="현실 모닝루틴",
                                            weather=Weather("비", 11.0, 14.0, 8.0, 80, "광진구")))
    text = system_text(tokens[-1][1])
    assert "[오늘 날씨]\n- 지역 광진구, 비, 현재 11도, 최고 14도 / 최저 8도, 강수 확률 80%" in text
    gw.issue_briefing_token(BriefingContext(PERSONA, "07:02", program_name="현실 모닝루틴"))
    assert "[오늘 날씨]\n-" not in system_text(tokens[-1][1])                        # 날씨가 없으면 날씨 칸 없음


def test_briefing_token_content_alarm():
    gw, tokens = gateway()
    gw.issue_briefing_token(BriefingContext(PERSONA, "06:31", content_name="퀴즈"))
    assert "퀴즈" in system_text(tokens[-1][1]) and tool_names(tokens[-1][1]) == ["start_routine", "reschedule_alarm", "report_bedtime", "update_setting", "end_session"]


def test_coaching_token_has_no_following_session():
    gw, tokens = gateway()
    steps = (CoachStep(2, "물 한 잔", 60, "QA"), CoachStep(3, "스트레칭 (축소)", 180, "PLAY", "1. 기지개"))
    gw.issue_coaching_token(CoachingContext(PERSONA, "ROUTINE", steps, resumed=True, night=NIGHT))
    body = tokens[-1][1]
    assert "물 한 잔" in system_text(body) and "1. 기지개" in system_text(body)
    assert tool_names(body) == ["report_step_result", "adjust_step_time", "reschedule_alarm", "end_session"]   # 11/01: 이어지는 세션 없음, 11/24 말로 미루기
    gw.issue_coaching_token(CoachingContext(PERSONA, "CONTENT", steps))
    assert tool_names(tokens[-1][1]) == ["report_step_result", "reschedule_alarm", "end_session"]   # 콘텐츠는 고정 시간이라 시간 변경 없음
    gw.issue_coaching_token(CoachingContext(PERSONA, "CONTENT", steps, snoozes_today=3))
    assert tool_names(tokens[-1][1]) == ["report_step_result", "end_session"]   # 하루 3번 미뤘으면 코칭에서도 미루기 함수 없음 (AI B25)


def test_token_http_failure_is_503():
    def handler(request):
        return httpx.Response(500, json={"error": "boom"})
    gw = RealAIGateway("k", http=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(Exception) as e:
        gw.issue_night_token(NightContext(PERSONA, "23:00"))
    assert getattr(e.value, "code", "") == "AI_UNAVAILABLE"


def test_extract_maps_to_1101_columns():
    llm = FakeLLM({"ai_summary": "발표를 마쳤다", "tomorrow_goal": "보고서", "tomorrow_notes": ["10시 회의"],
                   "condition_label": "tired", "condition_text": "지침", "encouragement": "잘했어", "insight": "",
                   "diary_text": "발표 끝", "override_wake_time": "06:40", "override_skip_coaching": True})
    gw, _ = gateway(llm)
    r = gw.extract_night_record(TALK)
    assert r.status == "DONE" and llm.calls
    f = r.fields
    assert (f["condition_label"], f["override_wake_time"], f["override_skip_coaching"]) == ("TIRED", time(6, 40), True)
    assert f["tomorrow_notes"] == ["10시 회의"] and "override_coaching_min" not in f


def test_routine_changes_use_item_ids():
    items = [AlarmRoutineItem("i1", 1, "스트레칭 (축소)", 180, 180, "PLAY"), AlarmRoutineItem("i2", 2, "물 한 잔", 60, 0, "QA"),
             AlarmRoutineItem("i3", 3, "세수", 60, 60, "QA")]
    llm = FakeLLM({"changes": [{"item": 2, "seconds": None}, {"item": 1, "seconds": 0, "scope": "TOMORROW"}]})
    gw, _ = gateway(llm)
    r = gw.parse_routine_changes(TALK, items)
    # 0초 항목 = AI에는 '뺀 상태', 사용 중 항목은 현재 시간을 함께 본다. 빼기가 먼저 온다
    assert "3분" in llm.calls[0][1] and "뺀 상태" in llm.calls[0][1]
    assert r.status == "DONE" and r.changes == [ItemChange("i1", 0, "TOMORROW"), ItemChange("i2", None, "TOMORROW")]


def test_content_steps_fit_fixed_duration():
    answer = {"steps": [{"name": f"퀴즈 {n}번", "seconds": 200, "response_type": "SPEECH",
                         "script": f"문제: 문제 {n}\n정답: 정답 {n}"} for n in range(1, 4)]}
    gw, _ = gateway(FakeLLM(answer))
    steps = gw.compose_content_steps("QUIZ", "HISTORY", 480, date(2026, 11, 6)).steps
    assert sum(s.planned_sec for s in steps) == 480 and steps[0].response_type == "SPEECH" and "정답:" in steps[0].script


def test_content_steps_fall_back_when_llm_fails():
    class Broken:
        def generate_json(self, *_):
            from ai.tasks.llm import LLMError
            raise LLMError("503")
    gw, _ = gateway(Broken())
    plan = gw.compose_content_steps("EXERCISE", "STRETCH", 600, date(2026, 11, 6))
    steps = plan.steps
    assert plan.option == "STRETCH"
    assert steps and sum(s.planned_sec for s in steps) == 600


def test_decide_strategy_with_real_records():
    d0 = date(2026, 11, 6)
    sessions, steps = [], []
    for i in range(1, 6):
        day = date(2026, 11, i)
        sid = f"s{i}"
        sessions.append(MorningSession(sid, "u1", "a1", day, "ROUTINE", "t", None, None, time(7), time(7),
                                       alarm_rang_at=datetime(2026, 11, i, 7, 0, tzinfo=KST),
                                       first_response_at=datetime(2026, 11, i, 7, 3, tzinfo=KST), wake_success=i % 2 == 0))
        steps.append(SessionStep(f"st{i}", "u1", sid, 1, "물 한 잔", "i2", 60, step_status="DONE"))
    gw, _ = gateway()
    d = gw.decide_strategy("u1", RecentRecords(sessions, steps, []), d0, "TIRED", "KIND", "rule", None)
    assert d.log_row["user_id"] == "u1" and d.log_row["mode"] == "rule"
    assert gw.strategy_blocks(d.strategy) == (d.briefing_block, d.coaching_block)   # 재연결 때 같은 문장

    # 11/30 대화 길이 밴딧(AI B37): 상태가 없거나 옛 코칭 상태여도 새로 시작, 상황 칸 하나, 고른 길이는 short/standard/long
    old = {"arms": ["standard", "gentle", "push"], "counts": {"ok::push": 9}, "sums": {"ok::push": 9.0}}
    b = gw.decide_strategy("u1", RecentRecords(sessions, steps, []), d0, "TIRED", "KIND", "bandit", old)
    assert b.log_row["source"] == "bandit" and b.log_row["context_key"] == "all"
    assert b.strategy["conversation_length"] == b.strategy["strategy_id"] in ("short", "standard", "long")
    imp = gw.decide_strategy("u1", RecentRecords(sessions, steps, []), d0, None, None, "bandit", None, important_day=True)
    assert imp.log_row["explored"] is False and imp.strategy["conversation_length"] == "standard"   # 중요한 날: 탐색 없이 평균 최고(처음엔 기본)

    row = {k: v for k, v in imp.log_row.items() if k in StrategyLog.__dataclass_fields__}
    lg = StrategyLog(**{**row, "log_id": "l1", "session_date": d0, "session_id": "s6"})
    done_at = datetime(2026, 11, 6, 7, 20, tzinfo=KST)
    today = MorningSession("s6", "u1", "a1", d0, "ROUTINE", "t", None, None, time(7), time(7), flow_completed_at=done_at, answer_count=3)
    res = gw.learn_strategy(None, lg, today, [])
    assert res.reward == 1.0 and sum(res.state["counts"].values()) == 1             # 포춘까지 깔끔하게 마침
    assert gw.learn_strategy(None, lg, replace(today, snooze_count=1), []).reward == 0.5   # 버튼 미루기도 0.5 (AI 기준)
    assert gw.learn_strategy(None, lg, replace(today, flow_completed_at=None), []).reward == 0.0
    off = gw.learn_strategy(None, lg, replace(today, answer_count=6), [])          # standard(3)인데 대답 6번 → 학습 제외
    assert off.reward is None and off.excluded
    assert gw.learn_strategy(None, replace(lg, source="rule"), today, []) == StrategyLearning(1.0, None)   # Rule 세션은 기록만
    legacy = replace(lg, strategy={"coaching_intensity": "firm", "strategy_id": "push"})
    assert gw.learn_strategy(None, legacy, today, []).excluded                       # 11/30 전 코칭 로그는 넣지 않음


def test_call_judge_and_rewake_notice_use_ai_functions():
    gw, _ = gateway()
    ask = {"role": "assistant", "text": "지금 개운해요, 아직 졸려요?"}
    j = gw.judge_call([{"role": "user", "text": "여보세요"}, ask, {"role": "user", "text": "네"}, {"role": "user", "text": "졸려요"}])
    assert (j.answered_first, j.answer_count) == (True, 1)                         # 한 글자도 대답, 이어진 발화는 한 번
    assert gw.judge_call([{"role": "user", "text": "여보세요"}, ask]).answered_first is False
    assert gw.redial_notice_announced("내일부터는 바로 끊으면 5분 뒤에 한 번 더 전화할게요", "ON") is True
    assert gw.redial_notice_announced("잘 자요", "ON") is False


def test_new_ai_format_with_scope_and_duration():
    class Res:
        changes = [{"template_item_id": "i1", "duration_sec": 60, "scope": "always"},
                   {"template_item_id": "i2", "duration_sec": 0, "scope": "weird"}]
    assert to_item_changes(Res()) == [ItemChange("i1", 60, "ALWAYS"), ItemChange("i2", 0, "TOMORROW")]


def test_wake_volume_uses_ai_module():
    """기상 볼륨: 같은 seed면 같은 결정(밤에 알린 값 유지), 알리지 못하면 직전 단계 유지, 학습 결과는 저장할 수 있는 dict."""
    gw, _ = gateway()
    w = WakeInputs(sleep_minutes=450, previous_level=1)
    a = gw.decide_wake_level("u1", date(2026, 11, 6), None, None, w, "u1|2026-11-06")
    b = gw.decide_wake_level("u1", date(2026, 11, 6), None, None, w, "u1|2026-11-06")
    assert a == b and a.row["context_key"] == "all" and a.row["applied_level"] in (1, 3)      # 11/26 B28: 수면 상황 없음
    assert set(a.row) >= {"recommended_level", "applied_level", "source", "state", "explored", "propensity", "previous_level", "prefs"}
    held = gw.decide_wake_level("u1", date(2026, 11, 6), None, None, WakeInputs(450, previous_level=1, notified=False), "s")
    assert held.row["applied_level"] == 1 and held.raise_pending is False
    user = gw.decide_wake_level("u1", date(2026, 11, 6), None, None, WakeInputs(450, next_level=5), "s")
    assert (user.row["applied_level"], user.row["source"], user.row["state"]) == (5, "user_today", "USER")
    assert gw.wake_raise_announced("내일은 알람 소리를 3단계부터 시작할게요", 3) is True
    assert gw.wake_raise_announced("잘 자요", 3) is False
    state = gw.learn_wake(None, "ok", 1, 3, True)
    assert state["counts"] == {"ok|1": [0, 1], "ok|2": [0, 1], "ok|3": [1, 0]}
    assert gw.learn_wake(state, "ok", 3, 2, True) is None                          # 시작보다 낮게 받을 수 없음
