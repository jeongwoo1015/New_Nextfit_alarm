"""대화 길이 밴딧 가상 사용자 시뮬레이션(11/30, 발표용 학습 효과). 옛 coach_sim.py(코칭 강도 밴딧)를 대신한다(그 파일은 기록용으로 남긴다).

서버와 같은 흐름을 그대로 쓴다: agent.decide(mode="bandit", bandit=LengthBandit) → 하루 결과 → reward.length_outcome → agent.learn.
  - 가상 사용자마다 길이별 반응이 다르다: (포춘까지 마칠 확률, 마친 날 재기상·미루기·바로 끊음 없이 깔끔할 확률).
    보상은 1(깔끔하게 마침) / 0.5(마쳤지만 셋 중 하나) / 0(못 마침).
  - AI가 고른 길이대로 대화하지 못한 날(질문 수 ±1 밖, COMPLY_RATE 밖)은 학습에서 뺀다.
  - 중요한 날(IMPORTANT_RATE)은 탐색 없이 평균이 가장 높은 길이를 쓴다.
비교 정책: standard(지금처럼 기본 고정) / random(매일 무작위) / bandit(대화 길이 밴딧) / oracle(정답을 아는 경우, 상한).

주의: 가상 사용자의 반응 확률은 우리가 정한 가정값이다. 알고리즘이 사용자마다 맞는 길이를 찾아가는지를 보는 것이지 효과의 근거가 아니다.
사용법: python -m ai.personalization.length_sim
"""
import random
from datetime import date, timedelta

from .agent import decide, learn
from .length_bandit import LENGTH_ARMS, LengthBandit
from .reward import length_outcome
from .strategy import PLANNED_QUESTIONS

ARM_NAMES = tuple(LENGTH_ARMS)                   # standard, short, long
# 길이별 (포춘까지 마칠 확률, 마친 날 깔끔할 확률)
RESPONSE = {
    "short_lover":   {"standard": (0.80, 0.60), "short": (0.90, 0.80), "long": (0.65, 0.45)},   # 짧게 끝내야 덜 귀찮아 끝까지 한다
    "long_lover":    {"standard": (0.75, 0.55), "short": (0.60, 0.40), "long": (0.90, 0.80)},   # 대화를 더 해야 잠이 깬다
    "standard_best": {"standard": (0.90, 0.80), "short": (0.75, 0.60), "long": (0.75, 0.60)},   # 지금 방식이 가장 잘 맞는다
    "flat":          {"standard": (0.80, 0.60), "short": (0.80, 0.60), "long": (0.80, 0.60)},   # 길이와 상관없음(대조군)
}
USER_TYPES = tuple(RESPONSE)
POLICIES = ("standard", "random", "bandit", "oracle")
COMPLY_RATE = 0.9        # AI가 고른 길이대로 대화하는 비율(실제 모델 시험에서 다시 맞출 값)
IMPORTANT_RATE = 0.1     # 중요한 날 비율
START = date(2026, 11, 1)


def expected_reward(user_type: str, arm: str) -> float:
    done, clean = RESPONSE[user_type][arm]
    return done * (clean * 1.0 + (1 - clean) * 0.5)


def best_arm(user_type: str) -> str:
    return max(ARM_NAMES, key=lambda a: (expected_reward(user_type, a), -ARM_NAMES.index(a)))


def _day(user_type: str, arm: str, rng) -> tuple[bool, bool, int]:
    """그날 결과: (포춘까지 마침, 깔끔함, 브리핑 대답 횟수)."""
    done_p, clean_p = RESPONSE[user_type][arm]
    done = rng.random() < done_p
    clean = done and rng.random() < clean_p
    planned = PLANNED_QUESTIONS[arm]
    answers = planned if rng.random() < COMPLY_RATE else planned + rng.choice((-3, 3))
    return done, clean, max(0, answers)


def run_policy(policy: str, user_type: str, days: int = 28, seed: int = 0) -> dict:
    rng = random.Random(f"{policy}|{user_type}|{seed}")
    bandit = LengthBandit(mc_samples=0)
    picks, rewards, learned = [], [], 0
    for d in range(days):
        today = START + timedelta(days=d)
        important = rng.random() < IMPORTANT_RATE
        if policy == "bandit":
            dec = decide("sim", [], today, mode="bandit", bandit=bandit, rng=rng, important_day=important)
            arm = dec.strategy.conversation_length
        elif policy == "random":
            arm = rng.choice(ARM_NAMES)
        elif policy == "oracle":
            arm = best_arm(user_type)
        else:
            arm = "standard"
        done, clean, answers = _day(user_type, arm, rng)
        out = length_outcome(arm, done, rewake_count=0, snooze_count=0 if clean else 1, hung_up=False, answers=answers)
        reward = length_outcome(arm, done, snooze_count=0 if clean else 1).reward
        picks.append(arm)
        rewards.append(reward)
        if policy == "bandit" and out.reward is not None and learn(bandit, dec.log, out.reward):
            learned += 1
    half = days // 2
    best = best_arm(user_type)
    return {"mean_reward": sum(rewards) / days, "late_reward": sum(rewards[half:]) / (days - half),
            "late_correct": sum(p == best for p in picks[half:]) / (days - half), "learned": learned, "picks": picks}


def run_all(types=USER_TYPES, policies=POLICIES, days: int = 28, reps: int = 200) -> dict:
    out = {}
    for t in types:
        for p in policies:
            rs = [run_policy(p, t, days, seed) for seed in range(reps)]
            out[(t, p)] = {k: sum(r[k] for r in rs) / reps for k in ("mean_reward", "late_reward", "late_correct", "learned")}
    return out


def pick_curve(user_type: str, days: int = 28, reps: int = 200) -> list[float]:
    """날마다 맞는 길이를 고른 비율(밴딧). 발표 그래프용."""
    best = best_arm(user_type)
    runs = [run_policy("bandit", user_type, days, seed)["picks"] for seed in range(reps)]
    return [sum(r[d] == best for r in runs) / reps for d in range(days)]


def format_table(result: dict, metric: str = "late_reward", types=USER_TYPES, policies=POLICIES) -> str:
    head = f"{'사용자 유형':16}" + "".join(f"{p:>10}" for p in policies)
    rows = [head] + [f"{t:16}" + "".join(f"{result[(t, p)][metric]:10.2f}" for p in policies) for t in types]
    return "\n".join(rows)


if __name__ == "__main__":
    res = run_all()
    print("뒤 2주 평균 보상 (1 = 깔끔하게 마침)\n" + format_table(res, "late_reward"))
    print("\n뒤 2주 맞는 길이를 고른 비율\n" + format_table(res, "late_correct"))
    for t in USER_TYPES:
        print(t, "정답", best_arm(t), "날마다 맞게 고른 비율(1·7·14·21·28일):",
              " ".join(f"{v:.2f}" for i, v in enumerate(pick_curve(t)) if i in (0, 6, 13, 20, 27)))
