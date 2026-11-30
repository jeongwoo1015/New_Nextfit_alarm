"""설문 기반 시뮬레이션(11/30, 「알파브라더스 설문 → 시뮬 활용방안」). 볼륨 밴딧과 대화 길이 밴딧을 설문 50명의 네 유형과 비율로 다시 평가한다.

설문 "아침에 일어날 때 겪는 어려움"(복수 선택, 50명)을 두 축으로 나눈다.
  - 소리 축: "알람 소리를 듣지 못하는 경우가 있다"
  - 다시 잠듦 축: "끄고 다시 잠든다" 또는 "여러 번 미뤄야 일어난다"
  유형(비율): easy 둘 다 없음 18% / easy_resleep 다시 잠듦만 46% / deep 소리만 못 들음 16% / deep_resleep 둘 다 20%
설문으로 정할 수 없는 값(볼륨 단계별 반응 확률, 미루기 빈도, 대화 길이별 반응)은 가정값이고, 민감도 표로 결론이 바뀌지 않는지 본다.

볼륨: 받기 전. 소리 축이 단계별 반응을 정하고(easy → wake_sim의 easy, deep → deep), 다시 잠듦 축은 받은 뒤 미루기만 더한다.
  지금 규칙(11/26: 반응한 단계 = 성공, 미루기는 볼륨 학습과 무관)과 옛 규칙(미룬 날 = 볼륨 실패)을 비교한다.
대화 길이: 받은 뒤. 다시 잠듦 축이 있는 사람만 길이에 따라 결과가 달라지고(선호 길이는 가정, 민감도로 확인), 없는 사람은 길이와 무관하다.

주의: 가상 사용자의 반응은 가정값이다. 알고리즘이 설문 구성의 사용자들에게서 맞는 값을 찾아가는지를 보는 것이지 효과의 근거가 아니다.
사용법: python -m ai.personalization.survey_sim
"""
import random
from datetime import date, timedelta

from .agent import decide, learn
from .length_bandit import LengthBandit
from .reward import length_outcome
from .strategy import PLANNED_QUESTIONS
from .wake_sim import LADDERS, NEED_LEVELS, correct_start
from .wake_volume import CANDIDATES, LEVELS, THRESHOLD, WakeLadder, decide_start_level, learn_wake

SURVEY = {"easy": 9, "easy_resleep": 23, "deep": 8, "deep_resleep": 10}       # 50명 응답 인원
TYPES = tuple(SURVEY)
WEIGHT = {t: n / sum(SURVEY.values()) for t, n in SURVEY.items()}             # 18 : 46 : 16 : 20
RESLEEP = {"easy": False, "easy_resleep": True, "deep": False, "deep_resleep": True}
SOUND = {"easy": "easy", "easy_resleep": "easy", "deep": "deep", "deep_resleep": "deep"}
RESLEEP_SPLIT_SURVEY = {"long": 9, "short": 3, "standard": 18}                # 다시 잠듦 축 안: 끄고 다시 잠듦만 9 / 여러 번 미룸만 3 / 둘 다 18
START = date(2026, 11, 1)
DAYS = 28                    # 발표 기간에 맞춘 4주
EVAL_FROM = 14               # 뒤 2주를 평가한다


# ---------------- 1. 볼륨 밴딧 ----------------
def _volume_run(user_type: str, rule: str, snooze_rate: float, glob: WakeLadder | None, seed: int, days: int = DAYS) -> dict:
    """rule: fixed1 / fixed3 / now(반응 = 성공) / old(미룬 날 = 실패). 모든 규칙이 같은 받을 운·미루기 운을 겪는다."""
    env, pick, sn = random.Random(seed), random.Random(seed + 1), random.Random(seed + 2)
    probs = LADDERS[SOUND[user_type]]
    ladder = WakeLadder()
    need = correct_start(probs, candidates=NEED_LEVELS)
    starts, over, under, immediate = [], [], [], []
    for _ in range(days):
        luck = [env.random() for _ in LEVELS]
        snoozed = RESLEEP[user_type] and sn.random() < snooze_rate
        if rule == "fixed1":
            k = 1
        elif rule == "fixed3":
            k = 3
        else:
            k = decide_start_level(ladder, glob, rng=pick, mc_samples=0).applied
        got = next((lv for lv in range(k, max(LEVELS) + 1) if luck[lv - 1] < probs[lv - 1]), None)
        if rule == "now":
            learn_wake(ladder, "all", k, got)
        elif rule == "old":
            learn_wake(ladder, "all", k, None if snoozed else got)          # 옛 규칙: 미룬 날은 받았어도 실패
        starts.append(k)
        over.append(k > need)
        under.append(k < need)
        immediate.append(got == k)
    ev = slice(EVAL_FROM, days)
    n = days - EVAL_FROM
    return {"avg_start": sum(starts[ev]) / n, "over": sum(over[ev]) / n, "under": sum(under[ev]) / n,
            "immediate": sum(immediate[ev]) / n, "correct": sum(1 for s in starts[ev] if s == need) / n}


def volume_prior(snooze_rate: float = 0.3, scale: int = 1) -> WakeLadder:
    """전체 사용자 prior를 설문 비율로 만든다(유형마다 인원수만큼 돌린 지금 규칙 학습을 합친다)."""
    ladders = []
    for t, n in SURVEY.items():
        for s in range(n * scale):
            rng_seed = 50_000 + TYPES.index(t) * 1_000 + s      # 실행마다 같은 결과(hash는 실행마다 바뀐다)
            lad = WakeLadder()
            env, pick = random.Random(rng_seed), random.Random(rng_seed + 1)
            probs = LADDERS[SOUND[t]]
            for _ in range(DAYS):
                luck = [env.random() for _ in LEVELS]
                k = decide_start_level(lad, None, rng=pick, mc_samples=0).applied
                got = next((lv for lv in range(k, max(LEVELS) + 1) if luck[lv - 1] < probs[lv - 1]), None)
                learn_wake(lad, "all", k, got)
            ladders.append(lad)
    return WakeLadder.merge(*ladders)


def volume_table(snooze_rate: float = 0.3, reps: int = 100, rules=("fixed1", "fixed3", "now", "old")) -> dict:
    glob = volume_prior(snooze_rate)
    out = {}
    for t in TYPES:
        for r in rules:
            runs = [_volume_run(t, r, snooze_rate, glob if r in ("now", "old") else None, 7_000 + i) for i in range(reps)]
            out[(t, r)] = {m: sum(x[m] for x in runs) / reps for m in ("avg_start", "over", "under", "immediate", "correct")}
    for r in rules:
        out[("전체(설문 비율)", r)] = {m: sum(WEIGHT[t] * out[(t, r)][m] for t in TYPES) for m in ("avg_start", "over", "under", "immediate", "correct")}
    return out


# ---------------- 2. 대화 길이 밴딧 ----------------
NO_EFFECT = (0.88, 0.70)          # 다시 잠듦 축이 없는 사람: 길이와 상관없이 (포춘까지 마칠 확률, 깔끔할 확률)
PREFER = {                        # 다시 잠듦 축이 있는 사람: 선호 길이별 반응(가정값). 맞는 길이 / 한 칸 어긋남 / 두 칸 어긋남
    "match": (0.88, 0.70), "near": (0.75, 0.50), "far": (0.62, 0.40),
}
ORDER = ("short", "standard", "long")


def _length_resp(pref: str | None, arm: str, gap: float = 1.0) -> tuple[float, float]:
    if pref is None:
        return NO_EFFECT
    dist = abs(ORDER.index(pref) - ORDER.index(arm))
    m = PREFER["match"]
    t = PREFER[("match", "near", "far")[dist]]
    return (m[0] - (m[0] - t[0]) * gap, m[1] - (m[1] - t[1]) * gap)


def _length_run(pref: str | None, policy: str, seed: int, gap: float = 1.0, comply: float = 0.9, days: int = DAYS, eval_from: int = EVAL_FROM) -> dict:
    rng = random.Random(seed)
    bandit = LengthBandit(mc_samples=0)
    rewards, picks = [], []
    oracle = max(ORDER, key=lambda a: _length_resp(pref, a, gap)[0]) if pref else "standard"
    for d in range(days):
        important = rng.random() < 0.1
        if policy == "bandit":
            dec = decide("sim", [], START + timedelta(days=d), mode="bandit", bandit=bandit, rng=rng, important_day=important)
            arm = dec.strategy.conversation_length
        elif policy == "random":
            arm = rng.choice(ORDER)
        elif policy == "oracle":
            arm = oracle
        else:
            arm = "standard"
        done_p, clean_p = _length_resp(pref, arm, gap)
        done = rng.random() < done_p
        clean = done and rng.random() < clean_p
        planned = PLANNED_QUESTIONS[arm]
        answers = planned if rng.random() < comply else planned + rng.choice((-3, 3))
        out = length_outcome(arm, done, snooze_count=0 if clean else 1, answers=answers)
        rewards.append(1.0 if clean else (0.5 if done else 0.0))
        picks.append(arm)
        if policy == "bandit" and out.reward is not None:
            learn(bandit, dec.log, out.reward)
    ev = slice(eval_from, days)
    n = days - eval_from
    return {"late_reward": sum(rewards[ev]) / n, "late_correct": sum(p == oracle for p in picks[ev]) / n, "picks": picks}


def population_length(split: dict, policy: str, reps: int = 60, gap: float = 1.0, comply: float = 0.9, days: int = DAYS) -> dict:
    """설문 비율로 섞은 전체 평균. split: 다시 잠듦 축이 있는 사람들의 선호 길이 비율 {short, standard, long}."""
    tot = sum(split.values())
    groups = [(None, WEIGHT["easy"] + WEIGHT["deep"])] + [(p, (WEIGHT["easy_resleep"] + WEIGHT["deep_resleep"]) * v / tot) for p, v in split.items() if v]
    res = {"late_reward": 0.0, "resleep_reward": 0.0}
    rs_w = sum(w for p, w in groups if p)
    for pref, w in groups:
        runs = [_length_run(pref, policy, 9_000 + i, gap, comply, days, days // 2) for i in range(reps)]   # 뒤 절반을 평가
        r = sum(x["late_reward"] for x in runs) / reps
        res["late_reward"] += w * r
        if pref:
            res["resleep_reward"] += w / rs_w * r
    return res


SPLITS = {"설문 대응(길게 9·기본 18·짧게 3)": RESLEEP_SPLIT_SURVEY, "균등": {"short": 1, "standard": 1, "long": 1},
          "길게 많음": {"short": 1, "standard": 1, "long": 3}, "짧게 많음": {"short": 3, "standard": 1, "long": 1}}
LENGTH_POLICIES = ("standard", "random", "bandit", "oracle")


def length_curve(pref: str, reps: int = 200) -> list[float]:
    runs = [_length_run(pref, "bandit", 20_000 + i)["picks"] for i in range(reps)]
    return [sum(r[d] == pref for r in runs) / reps for d in range(DAYS)]


def volume_curve(user_type: str, rule: str = "now", snooze_rate: float = 0.3, reps: int = 200, glob=None) -> list[float]:
    """날마다 '필요한 가장 낮은 단계'로 시작한 비율."""
    glob = glob or volume_prior(snooze_rate)
    probs = LADDERS[SOUND[user_type]]
    need = correct_start(probs, candidates=NEED_LEVELS)
    hits = [0] * DAYS
    for i in range(reps):
        env, pick, sn = random.Random(30_000 + i), random.Random(30_001 + i), random.Random(30_002 + i)
        lad = WakeLadder()
        for d in range(DAYS):
            luck = [env.random() for _ in LEVELS]
            snoozed = RESLEEP[user_type] and sn.random() < snooze_rate
            k = decide_start_level(lad, glob, rng=pick, mc_samples=0).applied
            got = next((lv for lv in range(k, max(LEVELS) + 1) if luck[lv - 1] < probs[lv - 1]), None)
            learn_wake(lad, "all", k, (None if snoozed else got) if rule == "old" else got)
            hits[d] += k == need
    return [h / reps for h in hits]


if __name__ == "__main__":
    print("설문 유형 비율:", {t: f"{WEIGHT[t]:.0%}" for t in TYPES})
    vt = volume_table()
    print("\n[볼륨] 뒤 2주, 미루기 30% 가정. 평균 시작 단계 / 필요 이상 크게 시작한 비율 / 맞는 단계 비율")
    for t in TYPES + ("전체(설문 비율)",):
        print(f"{t:16}", "  ".join(f"{r}: {vt[(t, r)]['avg_start']:.2f}/{vt[(t, r)]['over']:.2f}/{vt[(t, r)]['correct']:.2f}" for r in ("fixed1", "fixed3", "now", "old")))
    print("\n[볼륨 민감도] 미루기 비율별, 다시 잠드는 사람(easy_resleep)의 필요 이상 크게 시작한 비율: 지금 규칙 vs 옛 규칙")
    for sr in (0.1, 0.2, 0.3, 0.4):
        t = volume_table(sr, reps=60, rules=("now", "old"))
        print(f"미루기 {sr:.0%}: 지금 {t[('easy_resleep', 'now')]['over']:.2f}  옛 {t[('easy_resleep', 'old')]['over']:.2f}  | 전체 맞는 단계 지금 {t[('전체(설문 비율)', 'now')]['correct']:.2f} 옛 {t[('전체(설문 비율)', 'old')]['correct']:.2f}")
    print("\n[대화 길이] 설문 비율 전체 뒤 2주 평균 보상 (다시 잠드는 사람만)")
    for name, split in SPLITS.items():
        row = {p: population_length(split, p) for p in LENGTH_POLICIES}
        print(f"{name:22}", "  ".join(f"{p}: {row[p]['late_reward']:.3f} ({row[p]['resleep_reward']:.3f})" for p in LENGTH_POLICIES))
    print("\n[대화 길이 기간별] 뒤 절반 평균 보상, 기본 고정 → 밴딧 (정답 알 때)")
    for name in ("설문 대응(길게 9·기본 18·짧게 3)", "균등"):
        for days in (28, 56, 84):
            a_, b_, o_ = (population_length(SPLITS[name], p, days=days) for p in ("standard", "bandit", "oracle"))
            print(f"{name[:5]} {days // 7}주: 전체 {a_['late_reward']:.3f} → {b_['late_reward']:.3f} ({o_['late_reward']:.3f})  "
                  f"다시 잠드는 사람 {a_['resleep_reward']:.3f} → {b_['resleep_reward']:.3f}")
    print("\n[대화 길이 민감도] 길이에 따른 차이 크기(gap)·AI 준수율별, 설문 대응 분할, 전체 보상: 기본 고정 → 밴딧")
    for gap in (0.5, 1.0, 1.5):
        for comply in (0.7, 0.9):
            for days in (28, 56):
                a = population_length(RESLEEP_SPLIT_SURVEY, "standard", gap=gap, comply=comply, days=days)["late_reward"]
                b = population_length(RESLEEP_SPLIT_SURVEY, "bandit", gap=gap, comply=comply, days=days)["late_reward"]
                print(f"gap {gap:.1f}, 준수 {comply:.0%}, {days // 7}주: {a:.3f} → {b:.3f} ({b - a:+.3f})")
