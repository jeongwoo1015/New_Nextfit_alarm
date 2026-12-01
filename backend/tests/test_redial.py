"""바로 끊으면 다시 걸기 (11/29 제안, 11/30 결정).

바로 끊음 = 첫 질문에 대답하기 전에 사용자가 직접 끊음(transcript로 서버가 판정). 최근 받은 세션 5개 중 2개 이상이면 켜기 대기 →
굿나잇콜에서 안내를 실제로 했을 때 켜짐 → 바로 끊으면 5분 뒤 한 번 다시 걸기(받기 없이 자동 연결, 볼륨 학습 제외) →
받은 세션 3개 연속 기상 확인이면 바로 끄고 그날 밤 안내(못 하면 다음 날 1번 더). 켜거나 끈 뒤 받은 세션 3개 동안은 그대로.
"""
from datetime import date, datetime, time, timedelta

from backend.core.timeutil import KST
from backend.domain import redial_rules
from backend.domain.models import SessionSnapshot

from .conftest import USER_A, auth
from .test_api_morning import FRIDAY_7, morning, start, url  # noqa: F401  (morning은 fixture)

H = auth(USER_A)
ASK = {"role": "assistant", "text": "좋은 아침이에요. 지금 개운해요, 아직 졸려요?"}
ANSWER = {"role": "user", "text": "졸려요"}
OK = {"role": "user", "text": "네 알겠어요"}
ON_NOTICE = [{"role": "assistant", "text": "요즘 전화 받고 바로 끊으셔서, 다음부터는 끊으면 5분 뒤 다시 걸게요."}, OK]
OFF_NOTICE = [{"role": "assistant", "text": "요즘 잘 일어나셔서 다시 걸기는 껐어요."}, OK]
SILENT = [{"role": "assistant", "text": "오늘 하루 어땠어요?"}, OK]


def past(repos, alarm, d: date, **fields):
    """지난 받은 세션 하나 (07:00에 울림)."""
    s = repos.sessions.get_or_create_session(SessionSnapshot(USER_A, alarm["alarm_id"], d, "ROUTINE", alarm.get("template_id"),
                                                             None, None, time(7), time(7)))
    return repos.sessions.update_session(USER_A, s.session_id, {"alarm_rang_at": datetime.combine(d, time(7), KST), **fields})


def hangups(repos, alarm, n: int):
    for i in range(n):
        past(repos, alarm, date(2026, 11, 1 + i), quick_hangup_count=1, last_call_end_reason="USER")


def setting(repos):
    return repos.users.get_setting(USER_A)


def call_end(client, v, reason="USER", transcript=(ASK,), call="BRIEFING"):
    body = {"reason": reason, "call": call} | ({"transcript": list(transcript)} if transcript is not None else {})
    return client.post(url(v, "/call-end"), json=body, headers=H)


def turn_on(client, repos):
    repos.users.save_setting(USER_A, {"redial_mode": "ON", "redial_mode_changed_at": datetime(2026, 10, 1, tzinfo=KST)})


# ---------- 대답 판정 ----------
def test_judge_call_counts_answers_after_first_ai_turn():
    hello = {"role": "user", "text": "여보세요"}
    j = redial_rules.judge_call([hello, ASK, {"role": "user", "text": " 음 "}, ANSWER, ASK, {"role": "user", "text": "..."},
                                 {"role": "user", "text": "네"}])
    assert (j.answered_first, j.answer_count) == (True, 2)       # AI 기준: 넥스티 전 발화는 아님, 한 글자도 대답, 이어진 발화는 한 번
    assert redial_rules.judge_call([hello, ASK, {"role": "user", "text": "…"}]).answered_first is False   # 글자 없는 소리는 대답 아님
    assert redial_rules.judge_call([hello]).answered_first is False             # 넥스티가 말하기 전에 끊음
    assert redial_rules.judge_call([]).answered_first is False


def test_quick_hangup_only_when_user_ends_before_answer(client, morning, repos):
    v = start(client, morning).json()
    r = call_end(client, v, "ERROR").json()                                    # 연결 오류는 아님
    assert r["quick_hangup"] is False and r["session"]["last_call_end_reason"] == "ERROR"
    assert call_end(client, v, "USER", transcript=None).json()["quick_hangup"] is False   # transcript 없으면 세지 않음
    assert call_end(client, v, "USER", [ASK, ANSWER]).json()["quick_hangup"] is False     # 한마디 대답했으면 아님
    r = call_end(client, v).json()
    assert r["quick_hangup"] is True and r["redial_at"] is None                 # 모드가 꺼져 있으면 다시 걸지 않음
    s = r["session"]
    assert (s["quick_hangup_count"], s["answer_count"]) == (1, 1)              # 대답 횟수는 통화마다 더함
    assert call_end(client, v, "HANGUP").status_code == 422


# ---------- 켜기 ----------
def test_two_hangups_in_last_five_wait_for_goodnight_notice(client, morning, repos, ai, clock):
    hangups(repos, morning, 1)
    v = start(client, morning).json()
    call_end(client, v)                                                        # 최근 받은 세션 5개 중 2개
    assert setting(repos).redial_mode == "PENDING_ON"
    clock.now = datetime(2026, 11, 6, 23, 0, tzinfo=KST)
    client.post("/night/token", json={}, headers=H)
    assert ai.calls[-1][1].redial_notice == "ON"
    client.post("/night/transcript", json={"transcript": SILENT}, headers=H)  # 안내 못 함 → 다음 굿나잇콜까지 대기
    assert setting(repos).redial_mode == "PENDING_ON"
    client.post("/night/transcript", json={"transcript": ON_NOTICE}, headers=H)
    st = setting(repos)
    assert st.redial_mode == "ON" and st.redial_mode_changed_at == clock.now


def test_one_hangup_or_old_hangups_do_not_turn_on(client, morning, repos):
    hangups(repos, morning, 2)                                                 # 11/1, 11/2
    for d in (3, 4, 5):
        past(repos, morning, date(2026, 11, d), wake_checked_at=datetime(2026, 11, d, 7, 1, tzinfo=KST))
    v = start(client, morning).json()
    call_end(client, v, transcript=[ASK, ANSWER])                              # 최근 5개: 11/2(끊음)~금요일 → 1개
    assert setting(repos).redial_mode == "OFF"


# ---------- 다시 걸기 ----------
def test_redial_once_five_minutes_later_and_auto_connects(client, morning, repos, ai, clock):
    turn_on(client, repos)
    v = start(client, morning).json()
    r = call_end(client, v).json()
    assert r["redial_at"] == "2026-11-06T07:05:00+09:00" and r["session"]["redial_status"] == "SCHEDULED"
    client.post(url(v, "/end"), headers=H)                                     # 다시 울릴 예정이라 보상은 아직
    assert repos.personalization.get_session_strategy_log(USER_A, v["session"]["session_id"]) is None or \
        repos.personalization.get_session_strategy_log(USER_A, v["session"]["session_id"]).reward is None
    clock.now = FRIDAY_7 + timedelta(minutes=5)
    w = client.post("/morning/sessions", json={"alarm_id": morning["alarm_id"], "redial": True}, headers=H).json()
    assert w["session"]["session_id"] == v["session"]["session_id"] and w["session"]["redial_status"] == "CONNECTED"
    client.post(url(v, "/briefing-token"), json={}, headers=H)
    assert ai.calls[-1][1].redial is True                                      # "방금 끊으셨죠?"로 시작
    vol = client.post(url(v, "/wake-volume"), json={"start_level": 1, "received_level": None}, headers=H)
    assert vol.status_code == 409                                              # 자동 연결은 볼륨 학습 제외
    r = call_end(client, v).json()                                             # 다시 건 통화에서 또 끊음 → 그날 끝
    assert r["quick_hangup"] is True and r["redial_at"] is None and r["session"]["quick_hangup_count"] == 2


def test_other_alarm_or_manual_start_cancels_redial(client, morning, repos, clock):
    turn_on(client, repos)
    v = start(client, morning).json()
    call_end(client, v)
    nap = client.post("/alarms", json={"alarm_time": "07:03", "morning_call_type": "CONTENT", "content_type": "QUIZ",
                                       "content_option": "PERSON"}, headers=H).json()
    clock.now = FRIDAY_7 + timedelta(minutes=3)
    start(client, nap)                                                         # 다른 알람이 먼저 울림
    s = client.get(url(v), headers=H).json()["session"]
    assert s["redial_status"] == "CANCELED"
    assert call_end(client, v).json()["redial_at"] is None                    # 그 알람의 1회는 쓴 것


def test_cancel_endpoint(client, morning, repos):
    turn_on(client, repos)
    v = start(client, morning).json()
    call_end(client, v)
    assert client.post(url(v, "/redial/cancel"), headers=H).json()["redial_status"] == "CANCELED"
    assert client.post(url(v, "/redial/cancel"), headers=H).json()["redial_status"] == "CANCELED"   # 다시 보내도 그대로


def test_redial_off_in_settings_never_redials(client, morning, repos):
    turn_on(client, repos)
    r = client.patch("/settings", json={"redial_enabled": False}, headers=H).json()
    assert (r["redial_enabled"], r["redial_mode"]) == (False, "OFF")
    hangups(repos, morning, 4)
    v = start(client, morning).json()
    assert call_end(client, v).json()["redial_at"] is None
    assert setting(repos).redial_mode == "OFF" and setting(repos).redial_off_notice_tries is None   # 직접 끈 것은 안내 안 함


# ---------- 해제 ----------
def test_three_checked_sessions_turn_off_then_notice_twice_at_most(client, morning, repos, ai, clock):
    turn_on(client, repos)
    for d in (3, 4, 5):
        past(repos, morning, date(2026, 11, d), wake_checked_at=datetime(2026, 11, d, 7, 1, tzinfo=KST))
    v = start(client, morning).json()
    client.post(url(v, "/wake-check"), headers=H)
    call_end(client, v, transcript=[ASK, ANSWER])                              # 마지막 3개(11/4, 11/5, 금)가 모두 기상 확인
    st = setting(repos)
    assert (st.redial_mode, st.redial_off_notice_tries) == ("OFF", 0)
    clock.now = datetime(2026, 11, 6, 23, 0, tzinfo=KST)
    client.post("/night/token", json={}, headers=H)
    assert ai.calls[-1][1].redial_notice == "OFF"
    client.post("/night/transcript", json={"transcript": SILENT}, headers=H)  # 그날 못 알림 → 다음 날 1번 더
    assert setting(repos).redial_off_notice_tries == 1
    client.post("/night/transcript", json={"transcript": SILENT}, headers=H)  # 두 번째도 못 알림 → 그만
    assert setting(repos).redial_off_notice_tries is None
    client.post("/night/token", json={}, headers=H)
    assert ai.calls[-1][1].redial_notice == ""


def test_off_notice_said_clears(client, morning, repos):
    repos.users.save_setting(USER_A, {"redial_off_notice_tries": 0})
    client.post("/night/transcript", json={"transcript": OFF_NOTICE}, headers=H)
    assert setting(repos).redial_off_notice_tries is None


def test_no_change_for_three_sessions_after_switch(client, morning, repos, clock):
    """켜자마자 기상 확인이 이어져도 켠 뒤 받은 세션 3개가 될 때까지는 끄지 않는다."""
    repos.users.save_setting(USER_A, {"redial_mode": "ON", "redial_mode_changed_at": datetime(2026, 11, 3, 23, 0, tzinfo=KST)})
    for d in (4, 5):
        past(repos, morning, date(2026, 11, d), wake_checked_at=datetime(2026, 11, d, 7, 1, tzinfo=KST))
    past(repos, morning, date(2026, 11, 3), wake_checked_at=datetime(2026, 11, 3, 7, 1, tzinfo=KST))   # 켜기 전
    v = start(client, morning).json()
    client.post(url(v, "/call-end"), json={"reason": "ERROR"}, headers=H)     # 금요일은 받은 세션이지만 확인 전
    assert setting(repos).redial_mode == "ON"                                  # 켠 뒤 받은 세션 3개(11/4, 11/5, 금) → 잠금 끝, 하지만 금요일 확인 전
    client.post(url(v, "/wake-check"), headers=H)
    call_end(client, v, transcript=[ASK, ANSWER])
    assert setting(repos).redial_mode == "OFF"                                 # 이제 3개 연속 확인


def test_only_briefing_call_is_judged(client, morning, repos):
    """AI B37: 바로 끊음·대답 횟수는 브리핑 통화만 센다(코칭·포춘 통화에서 끊은 것은 바로 끊음이 아님)."""
    v = start(client, morning).json()
    r = call_end(client, v, transcript=(ASK,), call="COACHING")
    assert r.status_code == 200 and r.json()["quick_hangup"] is False
    assert r.json()["session"]["answer_count"] is None and r.json()["session"]["last_call_end_reason"] == "USER"
    assert call_end(client, v, transcript=(ASK, ANSWER), call="BRIEFING").json()["session"]["answer_count"] == 1
    assert client.post(url(v, "/call-end"), json={"reason": "USER"}, headers=H).status_code == 422   # call 필수


def test_done_is_normal_end_never_quick_hangup(client, morning, repos):
    """12/1 DONE = 순서대로 다음 통화로 넘어감. 받아쓰기에서 대답이 빠져도 바로 끊음이 아니고 다시 걸기도 예약하지 않는다.
    브리핑이면 대답 횟수는 센다."""
    turn_on(client, repos)
    v = start(client, morning).json()
    r = call_end(client, v, reason="DONE", transcript=(ASK,))                    # 대답이 받아쓰기에서 빠진 정상 종료
    assert r.status_code == 200 and r.json()["quick_hangup"] is False and r.json()["redial_at"] is None
    got = r.json()["session"]
    assert (got["quick_hangup_count"], got["redial_status"], got["last_call_end_reason"]) == (0, None, "DONE")
    assert call_end(client, v, reason="DONE", transcript=(ASK, ANSWER)).json()["session"]["answer_count"] == 1
    assert call_end(client, v, reason="USER", transcript=(ASK,)).json()["quick_hangup"] is True   # 직접 끊으면 그대로 바로 끊음
