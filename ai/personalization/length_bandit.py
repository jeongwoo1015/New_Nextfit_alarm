"""대화 길이 밴딧(11/30 팀 확정 "대화 길이 밴딧 · 바로 끊으면 다시 걸기"). 받은 뒤 깨어 있게 하는 개인화다(받기 전은 볼륨 밴딧).

고르는 것: 브리핑 통화의 대화 길이 short / standard / long (질문 수 2 / 3 / 5). 말 강도·말투는 바꾸지 않는다(사용자 설정값).
  - 사용자별 Thompson Sampling, 상황은 한 칸("all"). 피곤한 날·KIND 사용자 제한(옛 SAFE_ARMS)은 말투 기준이라 두지 않는다.
  - 보상 1 / 0.5 / 0(reward.length_reward). Beta 갱신은 α += r, β += 1 − r(ContextualBandit.update가 점수 합을 성공으로 센다).
  - 중요한 날은 탐색하지 않고 평균이 가장 높은 길이를 쓴다(선택 확률 1).
  - 상태는 옛 코칭 밴딧과 섞이지 않는다. kind가 "length"가 아닌 상태(옛 코칭 밴딧 standard/gentle/push)를 받으면 읽지 않고 새로 시작한다.
기존 ContextualBandit(코칭 강도 standard/gentle/push)은 지우지 않았다. 서버가 바꾸기 전까지 그대로 동작한다.

서버 사용(Agent를 그대로 쓴다):
    bandit = LengthBandit.from_dict(state)                                  # 없거나 옛 상태면 새로 시작
    d = agent.decide(user_id, sessions, today, mode="bandit", bandit=bandit, important_day=important)
    d.strategy.conversation_length                                         # short / standard / long → 세션에 저장
    d.briefing_block                                                       # 브리핑 토큰에 그대로(길이 표시가 들어 있다)
    out = reward.length_outcome(length, fortune_done, rewake_count, snooze_count, hung_up, answers)
    if out.reward is not None: agent.learn(bandit, log, out.reward); 저장 bandit.to_dict()
"""
import random

from .bandit import BanditDecision, ContextualBandit
from .strategy import Strategy

LENGTH_ARMS: dict[str, Strategy] = {          # 순서가 중요하다: 동점(처음)이면 앞쪽(standard = 지금 방식)이 이긴다
    "standard": Strategy(conversation_length="standard", strategy_id="standard"),
    "short": Strategy(conversation_length="short", strategy_id="short"),
    "long": Strategy(conversation_length="long", strategy_id="long"),
}
KIND = "length"
CONTEXT = "all"


class LengthBandit(ContextualBandit):
    kind = KIND
    def __init__(self, prior_mean: float = 0.5, prior_weight: float = 2.0, mc_samples: int = 300, **_ignored):
        super().__init__(arms=LENGTH_ARMS, prior_mean=prior_mean, prior_weight=prior_weight, features=(), policy="thompson",
                         mc_samples=mc_samples)

    def context(self, stats=None, condition=None, weekday=None) -> str:
        return CONTEXT

    def choose(self, stats=None, condition=None, speech_style=None, weekday=None, rng=None, important_day: bool = False) -> BanditDecision:
        """condition·speech_style은 받기만 하고 쓰지 않는다(말투 기준 제한 없음). 중요한 날은 평균이 가장 높은 길이."""
        if not important_day:
            return self.select(CONTEXT, None, rng or random)
        pool = list(self.arms)
        values = {a: self.value(CONTEXT, a) for a in pool}
        best = max(pool, key=lambda a: (values[a], -pool.index(a)))
        return BanditDecision(arm=best, propensity=1.0, explored=False, allowed=tuple(pool), values=values,
                              probs={a: float(a == best) for a in pool}, context=CONTEXT)

    def to_dict(self) -> dict:
        return {**super().to_dict(), "kind": KIND}

    @classmethod
    def from_dict(cls, data) -> "LengthBandit":
        if not isinstance(data, dict) or data.get("kind") != KIND:
            return cls()                        # 옛 코칭 밴딧 상태·깨진 값은 읽지 않는다(11/30 결정: 새 상태로 처음부터)
        b = cls(prior_mean=data.get("prior_mean", 0.5), prior_weight=data.get("prior_weight", 2.0))
        base = ContextualBandit.from_dict({**data, "features": [], "policy": "thompson"})
        b.counts = {k: v for k, v in base.counts.items() if k.split("::")[-1] in LENGTH_ARMS}
        b.sums = {k: v for k, v in base.sums.items() if k.split("::")[-1] in LENGTH_ARMS}
        return b
