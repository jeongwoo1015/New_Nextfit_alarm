"""바로 끊으면 다시 걸기 (11/29 제안, 11/30 결정).

- 바로 끊음 = 첫 질문("개운해요, 아직 졸려요?")에 대답하기 전에 사용자가 직접 통화를 끝냄(종료 버튼·뒤로 가기).
  연결 오류·전화 수신으로 끊긴 것, 미루기, 받지 않고 끄기는 아니다.
- 대답 판정은 서버가 브리핑 통화의 transcript로 한다(AI 기준, 11/30 팀 확정): 넥스티의 첫 발화 뒤에 사용자 발화(글자 한 자 이상)가
  있으면 대답함. 코칭·포춘 통화는 세지 않는다.
  transcript가 오지 않으면(앱 오류) 바로 끊음으로 치지 않는다 — 잘못 다시 거는 쪽이 사용자에게 더 불편하다.
- 모드: 최근 받은 세션 5개 중 바로 끊음 2개 이상 → 켜기 대기(굿나잇콜에서 안내해야 켜짐).
  켜진 뒤 받은 세션 3개 연속 기상 확인까지 마침 → 바로 끄고 그날 밤 안내. 켜거나 끈 뒤 받은 세션 3개 동안은 다시 바꾸지 않는다.
  사용자가 설정에서 끄면 항상 꺼짐.
"""
import re
from dataclasses import dataclass
from datetime import datetime, time

from backend.core.timeutil import KST
from backend.domain import codes
from backend.domain.models import MorningSession, UserSetting


@dataclass(frozen=True)
class CallJudgement:
    answered_first: bool     # 첫 질문에 대답했나
    answer_count: int        # 이 통화에서 대답한 횟수


_USER_ROLES = {"user", "human", "사용자"}
_SPOKEN = re.compile(r"[가-힣ㄱ-ㅎㅏ-ㅣA-Za-z0-9]")


def judge_call(transcript: list[dict]) -> CallJudgement:
    """AI 판정(ai.tasks.transcript.answered_first_question·answer_count, B37)과 같은 기준 — AI를 쓸 수 없을 때 쓴다.
    넥스티 첫 발화 뒤의 사용자 발화 중 글자(한글·영문·숫자)가 한 자 이상이면 대답("네"·"응"도 대답).
    넥스티 발화 사이에 이어진 사용자 발화 여러 줄은 한 번으로 센다. 넥스티가 말하기 전의 "여보세요"·잡음은 대답이 아니다."""
    count, ai_spoke, in_answer = 0, False, False
    for t in transcript or []:
        text = str(t.get("text") or "").strip()
        if not text:
            continue
        if str(t.get("role") or "").strip().lower() not in _USER_ROLES:
            ai_spoke, in_answer = True, False
        elif ai_spoke and _SPOKEN.search(text) and not in_answer:
            count, in_answer = count + 1, True
    return CallJudgement(count > 0, count)


def is_quick_hangup(reason: str, judged: CallJudgement | None) -> bool:
    """사용자가 직접 끊은 통화(USER)만 본다. DONE(정상 종료)·ERROR·INTERRUPTED는 바로 끊음 아님.
    judged None = transcript가 오지 않음 → 바로 끊음 아님."""
    return reason == "USER" and judged is not None and not judged.answered_first


def received(s: MorningSession) -> bool:
    """받은 세션: 통화가 연결된 적이 있다(첫 응답·기상 확인·통화 종료 보고 중 하나)."""
    return bool(s.first_response_at or s.wake_checked_at or s.quick_hangup_count or s.last_call_end_reason)


def _rang(s: MorningSession) -> datetime:
    return s.alarm_rang_at or datetime.combine(s.session_date, time(0), tzinfo=KST)


def received_sessions(sessions: list[MorningSession]) -> list[MorningSession]:
    """받은 세션, 오래된 것부터 (낮잠 포함 — 알람 하나가 세션 하나)."""
    return sorted((s for s in sessions if received(s)), key=_rang)


def locked(st: UserSetting, sessions: list[MorningSession]) -> bool:
    """켜거나 끈 뒤 받은 세션이 아직 3개가 안 됐으면 다시 바꾸지 않는다."""
    if st.redial_mode_changed_at is None:
        return False
    after = [s for s in received_sessions(sessions) if _rang(s) > st.redial_mode_changed_at]
    return len(after) < codes.REDIAL_LOCK_SESSIONS


def next_mode(st: UserSetting, sessions: list[MorningSession]) -> str | None:
    """바꿀 모드(OFF / PENDING_ON), 그대로면 None. ON은 굿나잇콜에서 안내했을 때만 켠다(여기서 정하지 않음)."""
    if not st.redial_enabled:
        return "OFF" if st.redial_mode != "OFF" else None
    if st.redial_mode == "PENDING_ON" or locked(st, sessions):
        return None
    got = received_sessions(sessions)
    if st.redial_mode == "OFF":
        hangups = sum(1 for s in got[-codes.REDIAL_WINDOW:] if s.quick_hangup_count)
        return "PENDING_ON" if hangups >= codes.REDIAL_ON_HANGUPS else None
    last = got[-codes.REDIAL_OFF_STREAK:]
    if len(last) == codes.REDIAL_OFF_STREAK and all(s.wake_checked_at for s in last):
        return "OFF"
    return None


def notice(st: UserSetting) -> str:
    """오늘 밤 굿나잇콜에서 할 안내: ON(켜기 전 안내) / OFF(끈 뒤 안내) / ""."""
    if st.redial_enabled and st.redial_mode == "PENDING_ON":
        return "ON"
    if st.redial_off_notice_tries is not None and st.redial_off_notice_tries < codes.REDIAL_OFF_NOTICE_TRIES:
        return "OFF"
    return ""


def notice_said(ai_text: str, kind: str) -> bool:
    """굿나잇콜에서 안내를 실제로 말했나 (AI 판정 함수가 오기 전 서버 기본 규칙): "다시 걸"과 켜짐(5분)·해제(껐/끌) 말이 함께 있다."""
    text = "".join((ai_text or "").split())
    if "다시걸" not in text:
        return False
    return ("5분" in text) if kind == "ON" else any(w in text for w in ("껐", "끌게", "끄", "안걸"))
