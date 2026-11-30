"""보상(Reward) 정의. Bandit이 '결과가 좋았나'를 0~1 숫자로 보는 기준.

기본안(팀 확정 전 가정): (기상 성공 1점 + 단계 수행 비율 1점) ÷ 2.
단계 수행 비율 = DONE 단계 ÷ 전체 단계 (PENDING은 수행하지 않은 것). 코칭을 하지 않은 날(coaching_skipped이거나 단계 없음)은 기상 성공만 본다.
가중치와 재기상 감점은 RewardConfig로 바꾼다.
"""
from dataclasses import dataclass

from .records import SessionRecord
from .strategy import PLANNED_QUESTIONS


@dataclass(frozen=True)
class RewardConfig:
    wake_weight: float = 1.0
    routine_weight: float = 1.0
    rewake_penalty: float = 0.0     # 재기상 1회당 감점 (기본은 사용 안 함)


def coaching_reward(session: SessionRecord) -> float | None:
    """코칭 강도 Bandit의 보상(11/21: 기상 볼륨과 보상을 분리). 말하는 방식(코칭 강도)이 영향을 줄 수 있는 결과인 '단계 수행 비율'만 본다.
    코칭을 안 한 날과 단계가 없는 날은 None(학습하지 않는다). 기상 성공은 알람 소리의 몫이라 여기에 넣지 않는다(wake_volume.WakeLadder)."""
    steps = session.active_steps
    if session.coaching_skipped or not steps:
        return None
    return session.steps_done / len(steps)


def session_reward(session: SessionRecord, config: RewardConfig = RewardConfig()) -> float:
    wake = 1.0 if session.wake_success else 0.0
    steps = session.active_steps
    if steps and (config.wake_weight + config.routine_weight) > 0:
        routine = session.steps_done / len(steps)
        value = (config.wake_weight * wake + config.routine_weight * routine) / (config.wake_weight + config.routine_weight)
    else:
        value = wake
    value -= config.rewake_penalty * session.rewake_count
    return max(0.0, min(1.0, value))


# ---------------- 대화 길이 밴딧(11/30) ----------------
@dataclass(frozen=True)
class LengthOutcome:
    reward: float | None          # 학습에 쓸 점수 1 / 0.5 / 0. 학습에서 뺄 세션이면 None
    excluded: str = ""            # 뺀 이유(로그용). 학습하면 ""
    compliant: bool | None = None  # 고른 길이대로 대화했나(포춘까지 마친 세션만 본다)


def length_reward(fortune_done: bool, rewake_count: int = 0, snooze_count: int = 0, hung_up: bool = False) -> float:
    """1 = 포춘까지 마침 + 재기상·미루기·바로 끊음 없음 / 0.5 = 포춘까지 마쳤지만 셋 중 하나 이상 / 0 = 끝까지 못 마침.
    미루기는 버튼·말을 합친 횟수(11/30 결정). 다시 건 통화로 포춘까지 마치면 같은 세션의 바로 끊음이 남아 0.5다."""
    if not fortune_done:
        return 0.0
    bad = (rewake_count or 0) > 0 or (snooze_count or 0) > 0 or bool(hung_up)
    return 0.5 if bad else 1.0


def length_compliant(length: str, answers: int) -> bool:
    """고른 길이대로 대화했나: 계획 질문 수 ±1. short(2) 대답 1~3번, standard(3) 2~4번, long(5) 4번 이상.
    answers는 브리핑 통화에서 센 사용자 대답 횟수(tasks.transcript.answer_count, 다시 건 통화가 있으면 두 통화 합)."""
    planned = PLANNED_QUESTIONS.get(length, PLANNED_QUESTIONS["standard"])
    n = int(answers or 0)
    return n >= planned - 1 if length == "long" else planned - 1 <= n <= planned + 1


def length_outcome(length: str, fortune_done: bool, rewake_count: int = 0, snooze_count: int = 0, hung_up: bool = False,
                   answers: int | None = None) -> LengthOutcome:
    """세션이 끝날 때(포춘 완료 또는 그날 종료) 서버가 부른다. 포춘까지 마친 세션만 준수 확인을 하고, 벗어나면 학습에서 뺀다.
    못 마친 세션은 빼지 않고 0으로 학습한다. answers가 None(기록 없음)이면 준수 확인을 건너뛰고 학습한다."""
    r = length_reward(fortune_done, rewake_count, snooze_count, hung_up)
    if not fortune_done or answers is None:
        return LengthOutcome(r, "", None)
    if length_compliant(length, answers):
        return LengthOutcome(r, "", True)
    planned = PLANNED_QUESTIONS.get(length, PLANNED_QUESTIONS["standard"])
    return LengthOutcome(None, f"고른 길이({length}, 질문 {planned}개)와 대답 횟수({answers})가 ±1을 벗어남", False)
