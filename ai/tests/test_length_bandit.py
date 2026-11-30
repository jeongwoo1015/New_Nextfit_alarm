"""11/30 팀 확정: 대화 길이 밴딧 · 바로 끊으면 다시 걸기(AI 몫). 모델 호출은 없다."""
import random
from datetime import date

from ai.live.inputs import BriefingInput, NightInput, Persona
from ai.live.prompts.briefing import briefing_prompt
from ai.live.prompts.night import night_prompt
from ai.personalization.agent import decide, learn
from ai.personalization.bandit import ContextualBandit
from ai.personalization.length_bandit import LENGTH_ARMS, LengthBandit
from ai.personalization.length_sim import best_arm, run_all
from ai.personalization.reward import length_compliant, length_outcome, length_reward
from ai.personalization.rewake import SAY, rewake_announced
from ai.personalization.strategy import Strategy, length_of, strategy_block
from ai.tasks.transcript import answer_count, answered_first_question

TODAY = date(2026, 12, 1)
PLAN = ("BRIEFING", "COACHING", "FORTUNE")


def test_strategy_carries_conversation_length_and_old_dicts_still_read():
    s = Strategy.from_dict({"conversation_length": "short", "strategy_id": "short"})
    assert s.conversation_length == "short" and not s.is_default and s.to_dict()["conversation_length"] == "short"
    assert Strategy.from_dict({"coaching_intensity": "soft", "strategy_id": "gentle"}).conversation_length == "standard"   # 옛 로그
    assert Strategy.from_dict({"conversation_length": "xx"}).conversation_length == "standard"
    assert strategy_block(LENGTH_ARMS["standard"]) == ""                                               # 기본은 지금 그대로
    assert length_of(strategy_block(LENGTH_ARMS["short"], "briefing")) == "short"
    assert length_of(strategy_block(LENGTH_ARMS["long"], "briefing")) == "long"
    assert length_of("", "long") == "long" and length_of("") == "standard"
    assert strategy_block(LENGTH_ARMS["short"], "coaching") == ""                                      # 코칭 통화에는 붙지 않는다


def test_length_bandit_one_cell_no_speech_style_limit_and_fresh_from_old_state():
    b = LengthBandit()
    assert tuple(b.arms) == ("standard", "short", "long") and b.context() == "all"
    picks = {b.choose(None, "TIRED", "KIND", rng=random.Random(i)).arm for i in range(60)}
    assert picks == {"standard", "short", "long"}                       # 피곤한 날·KIND 사용자도 제한 없음
    old = ContextualBandit()
    old.update("ok", "push", 1.0)
    assert LengthBandit.from_dict(old.to_dict()).counts == {}            # 옛 코칭 밴딧 상태는 읽지 않는다
    b.update("all", "short", 0.5)
    c = LengthBandit.from_dict(b.to_dict())
    assert c.counts == {"all::short": 1} and c.sums == {"all::short": 0.5} and c.beta_params("all", "short") == (1.5, 1.5)


def test_important_day_uses_best_mean_without_exploring():
    b = LengthBandit()
    for _ in range(5):
        b.update("all", "long", 1.0)
        b.update("all", "standard", 0.0)
    for i in range(20):
        d = b.choose(rng=random.Random(i), important_day=True)
        assert (d.arm, d.explored, d.propensity) == ("long", False, 1.0)


def test_agent_decides_length_and_learns_with_half_reward():
    b = LengthBandit()
    d = decide("u", [], TODAY, mode="bandit", bandit=b, rng=random.Random(1), important_day=False)
    assert d.log.source == "bandit" and d.log.context_key == "all" and d.strategy.conversation_length in LENGTH_ARMS
    assert d.coaching_block == "" and length_of(d.briefing_block) == d.strategy.conversation_length
    assert learn(b, d.log, 0.5) and b.sums[f"all::{d.log.strategy_id}"] == 0.5
    old = decide("u", [], TODAY, mode="bandit", bandit=ContextualBandit(), rng=random.Random(1), important_day=True)
    assert old.log.source == "bandit"                                   # 옛 코칭 밴딧도 그대로 동작한다(important_day는 무시)


def test_reward_and_compliance_rules():
    assert length_reward(True) == 1.0 and length_reward(False) == 0.0
    assert length_reward(True, rewake_count=1) == length_reward(True, snooze_count=2) == length_reward(True, hung_up=True) == 0.5
    assert [length_compliant("short", n) for n in (0, 1, 3, 4)] == [False, True, True, False]
    assert [length_compliant("standard", n) for n in (1, 2, 4, 5)] == [False, True, True, False]
    assert [length_compliant("long", n) for n in (3, 4, 9)] == [False, True, True]
    assert length_outcome("short", True, answers=2).reward == 1.0
    out = length_outcome("long", True, answers=2)
    assert out.reward is None and out.compliant is False and "±1" in out.excluded            # 마친 날 벗어나면 학습 제외
    assert length_outcome("long", False, answers=0).reward == 0.0                             # 못 마친 날은 제외하지 않고 0
    assert length_outcome("standard", True, answers=None).reward == 1.0                       # 기록이 없으면 확인 없이 학습


def test_transcript_answers_one_char_counts_and_split_lines_merge():
    t = [{"role": "user", "text": "(시작)"}, {"role": "assistant", "text": "좋은 아침이에요. 개운해요, 졸려요?"},
         {"role": "user", "text": "네"}, {"role": "assistant", "text": "어젯밤 몇 시에 잤어요?"},
         {"role": "user", "text": "열두 시"}, {"role": "user", "text": "반쯤이요"}, {"role": "assistant", "text": "준비됐어요?"},
         {"role": "user", "text": "  ...  "}]
    assert answered_first_question(t) and answer_count(t) == 2
    assert not answered_first_question([{"role": "user", "text": "(시작)"}, {"role": "assistant", "text": "좋은 아침이에요"}])
    assert not answered_first_question([]) and answer_count("[]") == 0
    hung = [{"role": "assistant", "text": "좋은 아침이에요"}]
    again = [{"role": "assistant", "text": "방금 끊으셨죠?"}, {"role": "user", "text": "응"}]
    assert answer_count(hung, again) == 1


def _brief(**kw):
    return briefing_prompt(BriefingInput(persona=Persona("예준", kw.pop("tone", "FORMAL")), plan=PLAN, program_name="기본", **kw))


def test_briefing_prompt_branches_by_length():
    std = _brief()
    assert "2. 잠든 시각 질문" in std and "4-1." not in std and "4~6문장" in std
    short = _brief(conversation_length="short")
    assert "잠든 시각은 묻지 않는다" in short and "2. 잠든 시각 질문" not in short and "2~3문장" in short
    long_ = _brief(conversation_length="long")
    assert "2. 잠든 시각 질문" in long_ and "4-1. 오늘 일정 질문" in long_ and "4-2. 기대되는 일 질문" in long_
    assert "4번 브리핑과 4-1번 질문까지" in long_ and "4~6문장" in long_
    via_block = _brief(strategy_block=strategy_block(LENGTH_ARMS["short"], "briefing"))
    assert "잠든 시각은 묻지 않는다" in via_block                                            # 서버가 블록만 넘겨도 같다
    assert "{" not in short.split("[")[0] and "{" not in long_.split("[")[0]


def test_rewake_call_starts_with_wake_check():
    p = _brief(rewake=True, conversation_length="long")
    assert "방금 끊으셨죠? 일어나셨는지만 확인할게요. 지금 개운해요, 아직 졸려요?" in p and "탓하거나 혼내지 않는다" in p
    assert "4-1." in p                                                                             # 길이는 처음 고른 것 그대로
    assert "방금 끊었지?" in _brief(rewake=True, tone="CASUAL")
    assert "방금 끊으셨죠" not in _brief()


def test_night_rewake_notice_and_judge():
    on = night_prompt(NightInput(persona=Persona("예준"), rewake_notice="ON"))
    assert "[다시 걸기 안내]" in on and "5분 뒤에 한 번 더 전화할게요" in on
    assert "이미 껐다" in night_prompt(NightInput(persona=Persona("예준"), rewake_notice="OFF"))
    assert "[다시 걸기 안내]" not in night_prompt(NightInput(persona=Persona("예준")))
    for notice, tones in SAY.items():
        for line in tones.values():
            assert rewake_announced(line, notice)
    assert not rewake_announced(SAY["OFF"]["FORMAL"], "ON") and not rewake_announced("내일 또 전화할게요", "ON")
    assert not rewake_announced("좋은 밤 되세요", "OFF")


def test_simulation_bandit_learns_the_right_length():
    res = run_all(days=28, reps=60)
    for t in ("short_lover", "long_lover"):
        assert res[(t, "bandit")]["late_reward"] > res[(t, "standard")]["late_reward"] + 0.05
        assert res[(t, "bandit")]["late_correct"] > 0.5
    assert best_arm("short_lover") == "short" and best_arm("long_lover") == "long"


def test_survey_simulation_runs_and_volume_bandit_beats_fixed():
    from ai.personalization import survey_sim as s
    assert round(sum(s.WEIGHT.values()), 6) == 1 and abs(s.WEIGHT["easy_resleep"] - 0.46) < 1e-9
    vt = s.volume_table(reps=20, rules=("fixed1", "fixed3", "now"))
    total = "전체(설문 비율)"
    assert vt[(total, "now")]["correct"] > max(vt[(total, "fixed1")]["correct"], vt[(total, "fixed3")]["correct"])
    a = s.population_length(s.SPLITS["균등"], "standard", reps=20, days=56)["resleep_reward"]
    b = s.population_length(s.SPLITS["균등"], "bandit", reps=20, days=56)["resleep_reward"]
    assert b > a
