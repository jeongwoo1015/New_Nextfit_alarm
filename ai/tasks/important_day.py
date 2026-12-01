"""기상 볼륨의 "중요한 날" 판단(11/28 서버 요청, 11/29 결정). 서버가 굿나잇콜 토큰을 만들 때 부른다.

중요한 날 = 첫 알람 뒤 이른 시간에, 늦잠 자면 놓치는 한 번뿐인 중요한 일정이 있는 날.
  1) 시간(코드): 첫 알람 시각부터 WINDOW_MIN분까지 시작하는 일정만 본다. 종일 일정·시각 없는 일정·알람 전에 시작하는 일정은 뺀다.
  2) 반복(코드): 반복 일정(recurring=True, 앱이 폰 캘린더에서 읽어 넘김)은 뺀다. 매일 가는 수업·출근은 중요한 날로 치지 않는다.
     제목만 보고 반복 일정을 짐작하면 틀리기 쉬워서 AI에게 맡기지 않는다(11/29 결정).
  3) 내용(AI): 남은 일정이 있을 때만 텍스트 모델에 제목을 보여 주고 면접·시험·발표·비행기처럼 놓치면 안 되는 일정인지 묻는다.
남은 일정이 없으면 AI를 부르지 않고 바로 False(대부분의 날). 밤 대화에서 사용자가 말한 내일 특이사항(night_notes)도 함께 볼 수 있다
(대화가 끝난 뒤 다시 확정할 때. 서버 요청 3).

중요한 날이 되면 바뀌는 것: 기상 볼륨 Bandit이 그날 새 단계를 시험하지 않고 가장 확실한 단계로 시작한다(wake_volume.decide_start_level).
실패하거나 시간이 넘으면 status=FAILED, important=None을 돌려준다. 서버는 이때 기존 시간 규칙으로 대신 판단한다.
토큰 발급 중에 부르므로 서버는 짧은 시간 상한으로 만든 llm을 넘긴다: GeminiText(timeout=FAST_TIMEOUT, deadline=FAST_DEADLINE).
"""
import re
from dataclasses import dataclass

from .llm import LLMError

WINDOW_MIN = 180          # 첫 알람 뒤 이 시간(분)까지 시작하는 일정만 기상과 관련 있다고 본다(끝 시각 포함: 7시 알람이면 10시 일정까지)
FAST_TIMEOUT = 4.0        # 서버가 만들 llm의 요청 한 번 시간 상한(초)
FAST_DEADLINE = 5.0       # 모델을 바꿔 다시 시도하는 것까지 포함한 전체 시간 상한(초)
MAX_REASON = 60

SYSTEM = """당신은 알람 앱이 내일 아침 알람을 조심스럽게 울려야 하는 날인지 판단합니다.
아래 [후보]는 내일 첫 알람 뒤 몇 시간 안에 있는 일정과, 사용자가 전날 밤 말한 내일 특이사항입니다. 매일 반복되는 일정은 이미 뺐습니다.
늦잠을 자서 놓치면 되돌리기 어려운 일정이 하나라도 있으면 중요한 날입니다.
- 중요한 날로 보는 일정: 면접, 시험, 발표, 비행기·기차·고속버스 출발, 병원 진료·검사·수술 예약, 공식 행사·식, 중요한 회의나 미팅, 정해진 시각까지의 제출·마감
- 중요한 날로 보지 않는 일정: 수업, 출근, 운동, 식사·카페 약속, 스터디, 개인 할 일, 알림 메모, 집안일
- 애매하면(제목만으로 무엇인지 알 수 없으면) 중요하지 않은 것으로 본다.
- 특이사항(밤 대화)은 시각이 적혀 있으면 time에 24시간 "HH:MM"으로 적고, 시각이 없으면 ""로 둔다. 저녁이나 오후처럼 아침과 먼 때라고 분명히 말한 일은 중요한 날로 보지 않는다.
JSON 객체 하나로만 출력하세요: {"important": true 또는 false, "index": 고른 후보 번호(정수) 또는 null, "time": "HH:MM" 또는 "", "reason": "..."}
- important=true면 index에 가장 중요한 후보 하나의 번호를 쓰고, reason에 왜 놓치면 안 되는지 짧은 한 문장(40자 이내)을 쓴다.
- important=false면 index는 null, time은 "", reason에 짧은 한 문장(예: "놓치면 안 되는 일정이 없음")."""


@dataclass
class ImportantDayResult:
    important: bool | None        # True / False. FAILED면 None(서버가 시간 규칙으로 대신 판단)
    reason: str = ""              # 로그·리포트용 한 줄
    event: str = ""               # 중요한 날이면 그 일정("09:00 면접"). 굿나잇콜 안내에 넘길 값(SettingsView.wake_raise_reason)
    status: str = "DONE"          # DONE / FAILED
    used_ai: bool = False         # AI를 불렀는지(후보가 없으면 부르지 않는다)

    def to_dict(self) -> dict:
        return {"important": self.important, "reason": self.reason, "event": self.event, "status": self.status, "used_ai": self.used_ai}


def _get(e, key, default=None):
    return e.get(key, default) if isinstance(e, dict) else getattr(e, key, default)


def _minutes(hhmm) -> int | None:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})(?::\d{2})?\s*", str(hhmm or ""))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def in_window(start, first_alarm, window_min: int = WINDOW_MIN) -> bool:
    """첫 알람 시각 ≤ 시작 ≤ 첫 알람 + window_min. 알람 전에 시작하는 일정은 알람이 도울 수 없으니 뺀다."""
    s, a = _minutes(start), _minutes(first_alarm)
    return s is not None and a is not None and a <= s <= a + window_min


def candidate_events(events, first_alarm, window_min: int = WINDOW_MIN) -> list[tuple[str, str]]:
    """코드로 거른 캘린더 후보 [(시작 "HH:MM", 제목)]. 종일·시각 없음·반복·시간 밖 일정은 뺀다. events는 CalendarEvent 또는 dict."""
    out = []
    for e in events or ():
        title = re.sub(r"\s+", " ", str(_get(e, "title", "") or "")).strip()
        start = _get(e, "start", "")
        if not title or _get(e, "all_day", False) or _get(e, "recurring", False) or not in_window(start, first_alarm, window_min):
            continue
        out.append((_hhmm(_minutes(start)), title))
    return sorted(out)


def _user_text(cands, notes, first_alarm) -> str:
    lines = [f"[내일 첫 알람] {_hhmm(_minutes(first_alarm))}", "[후보]"]
    n = 0
    for start, title in cands:
        n += 1
        lines.append(f"{n}. (캘린더) {start} {title}")
    for note in notes:
        n += 1
        lines.append(f"{n}. (밤 대화 특이사항) {note}")
    return "\n".join(lines)


def _clean_notes(night_notes) -> list[str]:
    return [t for t in (re.sub(r"\s+", " ", str(x or "")).strip() for x in (night_notes or ())) if t][:10]


def judge_important_day(events, first_alarm, llm=None, night_notes=(), retries: int = 0,
                        window_min: int = WINDOW_MIN) -> ImportantDayResult:
    """내일이 중요한 날인지. events: 내일 일정(NightContext.events_tomorrow와 같은 모양, recurring 포함), first_alarm: 내일 첫 알람 "HH:MM".
    night_notes: 밤 대화에서 뽑은 내일 특이사항(RS_NIGHT_RECORD.tomorrow_notes). 토큰 발급 때는 비워 두고, 대화가 끝난 뒤 다시 확정할 때 넘긴다.
    llm: generate_json(system, user)을 가진 객체. 후보가 있는데 llm이 없거나 실패하면 FAILED."""
    if _minutes(first_alarm) is None:
        return ImportantDayResult(None, "첫 알람 시각을 알 수 없음", status="FAILED")
    cands, notes = candidate_events(events, first_alarm, window_min), _clean_notes(night_notes)
    if not cands and not notes:
        return ImportantDayResult(False, "알람 뒤 이른 시간에 반복되지 않는 일정이 없음")
    if llm is None:
        return ImportantDayResult(None, "판단할 AI가 없음", status="FAILED")
    user, last = _user_text(cands, notes, first_alarm), ""
    for _ in range(retries + 1):
        try:
            return _parse(llm.generate_json(SYSTEM, user), cands, notes, first_alarm, window_min)
        except (LLMError, ValueError) as e:
            last = str(e)
    return ImportantDayResult(None, f"AI 판단 실패: {last}"[:MAX_REASON], status="FAILED", used_ai=True)


def _parse(data: dict, cands, notes, first_alarm, window_min) -> ImportantDayResult:
    """AI 응답 검사. 고른 번호가 없거나 범위 밖이면 ValueError(→ 재시도 또는 FAILED)."""
    reason = re.sub(r"\s+", " ", str(data.get("reason") or "")).strip()[:MAX_REASON]
    if data.get("important") is not True:
        return ImportantDayResult(False, reason or "놓치면 안 되는 일정이 없음", used_ai=True)
    try:
        idx = int(data.get("index"))
    except (TypeError, ValueError):
        raise ValueError("중요한 날인데 후보 번호가 없어요") from None
    if not 1 <= idx <= len(cands) + len(notes):
        raise ValueError(f"후보 번호가 범위 밖이에요: {idx}")
    if idx <= len(cands):
        start, title = cands[idx - 1]
        event = f"{start} {title}"
    else:
        note, t = notes[idx - len(cands) - 1], _minutes(data.get("time"))
        if t is not None and not in_window(_hhmm(t), first_alarm, window_min):   # 시각이 알람 뒤 이른 시간이 아니면 기상과 상관없다
            return ImportantDayResult(False, f"밤에 말한 일정이 알람 뒤 이른 시간이 아님({_hhmm(t)})", used_ai=True)
        event = note
    return ImportantDayResult(True, reason or f"{event} — 놓치면 안 되는 일정", event[:MAX_REASON], used_ai=True)
