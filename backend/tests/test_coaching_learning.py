"""대화 길이 학습 (11/30: 코칭 강도 밴딧 → 대화 길이 밴딧 짧게/기본/길게, 학습 단위 = 세션, 보상 1 / 0.5 / 0).

브리핑 때 정한 전략 로그(세션마다 1개)에 세션이 끝나면 보상을 매기고, Bandit이 고른 세션이면 사용자별 학습 상태('length:user:{id}', 11/30 옛 코칭 키 'user:{id}'와 분리)를
갱신한다. 보상: 포춘까지 마침 + 재기상·미루기(버튼·말 합, AI 기준)·바로 끊음 없음 1 / 마쳤지만 그중 하나 이상 0.5 / 끝까지 못 마침 0
(계산은 AI, 테스트는 가짜 AI의 같은 규칙). 미루기·다시 걸기로 다시 울릴 예정이면 그 뒤에 매긴다.
끝내지 못한 지난 세션은 다음 알람의 세션 시작 뒤 백그라운드에서 매긴다. 한 번 매긴 세션은 다시 하지 않는다.
"""
from dataclasses import replace
from datetime import datetime

from backend.core.timeutil import KST

from .conftest import USER_A, USER_B, auth
from .test_api_morning import FRIDAY_7, morning, start, url  # noqa: F401  (morning은 fixture)
from .test_api_users import onboard

H = auth(USER_A)
KEY_A, KEY_B = f"length:user:{USER_A}", f"length:user:{USER_B}"


def run_coaching(client, v, verdicts, user=USER_A):
    h = auth(user)
    client.post(url(v, "/briefing-token"), json={}, headers=h)                    # 전략 로그 저장
    client.post(url(v, "/coaching-token"), headers=h)                             # 단계 만들기
    for n, verdict in enumerate(verdicts, 1):
        client.post(url(v, f"/steps/{n}/verdict"), json={"verdict": verdict}, headers=h)


def strategy_log(repos, v, user=USER_A):
    return repos.personalization.get_session_strategy_log(user, v["session"]["session_id"])


def bandit_session(client, repos, alarm, completed=True, user=USER_A):
    """Bandit이 고른 세션으로 모닝콜을 하고 끝낸다 (가짜 AI는 rule로 기록하므로 로그만 bandit으로 바꾼다)."""
    v = start(client, alarm, user).json()
    run_coaching(client, v, ["done"], user)
    lg = strategy_log(repos, v, user)
    repos.personalization.logs[lg.log_id] = replace(lg, source="bandit")
    if completed:
        client.post(url(v, "/complete"), headers=auth(user))
    client.post(url(v, "/end"), headers=auth(user))
    return v


def first_alarm(client, user):
    return client.get("/alarms", headers=auth(user)).json()[0]


def test_reward_one_when_finished_cleanly_rule_session_does_not_train(client, morning, ai, repos):
    v = start(client, morning).json()
    run_coaching(client, v, ["done", "done", "not_done"])
    client.post(url(v, "/complete"), headers=H)
    client.post(url(v, "/end"), headers=H)
    assert strategy_log(repos, v).reward == 1.0                                    # 단계 수행 비율과 상관없이 끝까지 마침
    assert repos.personalization.get_bandit_state(KEY_A) is None                   # Rule이 고른 세션은 학습 안 함
    client.post(url(v, "/end"), headers=H)
    assert [c[0] for c in ai.calls].count("strategy_learn") == 1                   # 다시 끝내도 한 번만


def test_reward_half_when_rewake_or_voice_snooze(client, morning, repos, clock):
    v = start(client, morning).json()
    client.post(url(v, "/rewake"), headers=H)
    run_coaching(client, v, ["done"])
    client.post(url(v, "/complete"), headers=H)
    client.post(url(v, "/end"), headers=H)
    assert strategy_log(repos, v).reward == 0.5


def test_button_snooze_also_halves_reward(client, morning, repos, clock):
    """AI 기준(B37): 0.5 조건의 미루기는 버튼·말을 합친 횟수."""
    v = start(client, morning).json()
    client.post(url(v, "/snooze"), headers=H)                                      # 버튼 미루기
    clock.now = datetime(2026, 11, 6, 7, 6, tzinfo=KST)                          # 다시 울림
    start(client, morning)
    run_coaching(client, v, ["done"])
    client.post(url(v, "/complete"), headers=H)
    client.post(url(v, "/end"), headers=H)
    assert strategy_log(repos, v).reward == 0.5


def test_reward_zero_when_not_finished(client, morning, repos):
    v = start(client, morning).json()
    client.post(url(v, "/briefing-token"), json={}, headers=H)                    # 단계를 만들기 전에 끝남
    client.post(url(v, "/end"), headers=H)
    assert strategy_log(repos, v).reward == 0.0


def test_reward_waits_while_snoozed(client, morning, repos, clock):
    """미뤄서 다시 울릴 예정이면 같은 세션이 이어지므로 보상은 그 뒤에 (한 알람 = 한 세션)."""
    v = start(client, morning).json()
    client.post(url(v, "/briefing-token"), json={}, headers=H)
    client.post(url(v, "/snooze"), json={"minutes_later": 10}, headers=H)
    client.post(url(v, "/end"), headers=H)
    assert strategy_log(repos, v).reward is None
    clock.now = datetime(2026, 11, 6, 7, 11, tzinfo=KST)                         # 다시 울림
    start(client, morning)
    client.post(url(v, "/complete"), headers=H)
    client.post(url(v, "/end"), headers=H)
    assert strategy_log(repos, v).reward == 0.5                                    # 미루기가 있었음


def test_bandit_session_updates_user_state_not_global(client, morning, ai, repos):
    bandit_session(client, repos, morning)
    state = repos.personalization.get_bandit_state(KEY_A)
    assert state["learned"] == [["short", 1.0]]
    assert repos.personalization.get_bandit_state("global") is None                # B27: 합산 상태는 쓰지 않는다
    assert repos.personalization.get_bandit_state(f"user:{USER_A}") is None       # 옛 코칭 키는 건드리지 않는다
    assert repos.personalization.get_bandit_state(f"wake:user:{USER_A}") != state  # 기상 볼륨과 섞지 않는다


def test_off_plan_answers_are_not_learned(client, morning, repos):
    """포춘까지 마쳤는데 대답 횟수가 계획 질문 수 ±1을 벗어나면 학습에서 뺀다(짧게 = 2개 → 4번 대답)."""
    v = start(client, morning).json()
    run_coaching(client, v, ["done"])
    lg = strategy_log(repos, v)
    repos.personalization.logs[lg.log_id] = replace(lg, source="bandit")
    said = [{"role": "assistant", "text": "개운해요, 아직 졸려요?"}, {"role": "user", "text": "네 알겠어요"}] * 4   # 대답 4번
    client.post(url(v, "/call-end"), json={"reason": "USER", "call": "BRIEFING", "transcript": said}, headers=H)
    client.post(url(v, "/complete"), headers=H)
    client.post(url(v, "/end"), headers=H)
    lg = strategy_log(repos, v)
    assert lg.reward is None and lg.excluded_reason and repos.personalization.get_bandit_state(KEY_A) is None
    assert repos.personalization.list_unrewarded_logs(USER_A, lg.session_date, lg.session_date) == []   # 제외한 로그는 다시 매기지 않는다


def test_each_session_has_its_own_strategy(client, morning, ai, repos):
    """학습 단위 = 세션: 같은 날 다른 알람(낮잠 포함)은 따로 정하고 따로 학습한다."""
    v = start(client, morning).json()
    client.post(url(v, "/briefing-token"), json={}, headers=H)
    nap = client.post("/alarms", json={"alarm_time": "14:00", "morning_call_type": "CONTENT",
                                       "content_type": "QUIZ", "content_option": "PERSON"}, headers=H).json()
    w = start(client, nap).json()
    client.post(url(w, "/briefing-token"), json={}, headers=H)
    assert [c[0] for c in ai.calls].count("decide") == 2
    assert strategy_log(repos, v).log_id != strategy_log(repos, w).log_id


def test_users_learn_separately(client, morning, ai, repos, clock):
    """B27 확인 1: A와 B가 각자 상태를 저장하고, A의 결과가 B의 선택에 쓰이지 않으며, 새 사용자는 빈 상태에서 시작한다."""
    onboard(client, user=USER_B)
    alarm_b = first_alarm(client, USER_B)
    bandit_session(client, repos, morning)                                         # A만 학습
    state_a = repos.personalization.get_bandit_state(KEY_A)

    v = start(client, alarm_b, USER_B).json()
    client.post(url(v, "/briefing-token"), json={}, headers=auth(USER_B))
    assert ai.decide_states[USER_B] is None                                        # B는 A의 상태를 받지 않고 빈 상태로 시작
    client.post(url(v, "/end"), headers=auth(USER_B))
    assert repos.personalization.get_bandit_state(KEY_B) is None

    clock.now = datetime(2026, 11, 7, 7, 0, tzinfo=KST)                           # 다음 날
    bandit_session(client, repos, alarm_b, completed=False, user=USER_B)          # B도 학습 (끝까지 못 마침)
    assert ai.decide_states[USER_B] is None                                        # 전날 B는 Rule이라 아직 상태 없음
    bandit_session(client, repos, morning)
    assert ai.decide_states[USER_A] == state_a                                     # A는 자기 상태를 받는다
    state_b = repos.personalization.get_bandit_state(KEY_B)
    assert state_b["learned"] == [["short", 0.0]]                                  # B 상태에는 B 결과만
    assert len(repos.personalization.get_bandit_state(KEY_A)["learned"]) == 2
    assert repos.personalization.get_bandit_state("global") is None


def test_unfinished_session_is_learned_at_next_alarm(client, morning, ai, repos, clock):
    v = start(client, morning).json()
    run_coaching(client, v, ["done", "done"])                                      # 끝내지 않고 앱이 꺼짐
    assert strategy_log(repos, v).reward is None
    clock.now = datetime(2026, 11, 7, 7, 0, tzinfo=KST)
    start(client, morning)                                                         # 다음 날 알람 → 백그라운드에서 지난 세션 학습
    assert strategy_log(repos, v).reward == 0.0


def test_learning_failure_does_not_break_end(client, morning, ai, repos):
    v = start(client, morning).json()
    run_coaching(client, v, ["done"])

    def boom(*_):
        raise RuntimeError("AI 오류")
    ai.learn_strategy = boom
    assert client.post(url(v, "/end"), headers=H).status_code == 200
    assert strategy_log(repos, v).reward is None


def test_old_coaching_state_row_is_kept(client, morning, ai, repos):
    """11/30: 대화 길이 밴딧은 새 키에 저장하고, 옛 코칭 밴딧 상태('user:{id}')는 읽지도 덮어쓰지도 않는다(발표 분석용 보존)."""
    old = {"arms": ["standard", "gentle", "push"], "counts": {"ok::push": 3}, "sums": {"ok::push": 2.0}}
    repos.personalization.save_bandit_state(f"user:{USER_A}", old, USER_A)
    bandit_session(client, repos, morning)
    assert ai.decide_states[USER_A] is None                                        # 옛 상태를 넘기지 않음
    assert repos.personalization.get_bandit_state(f"user:{USER_A}") == old
    assert repos.personalization.get_bandit_state(KEY_A)["learned"] == [["short", 1.0]]
