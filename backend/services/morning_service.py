"""아침 흐름: 알람 → 세션 시작 → (재기상) → 브리핑 토큰 → 단계 만들기 + 코칭 토큰 → 판정 반영 → 세션 종료.

정의서 11/01: 알람은 루틴 또는 콘텐츠 중 하나라 브리핑 뒤 단계 세션은 하나다. 단계는 브리핑이 끝나고
코칭 토큰을 요청할 때 PENDING으로 만든다(이미 있으면 그대로 = 재연결).
"""
import logging
import threading
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta

from backend.clients.ai_gateway import (AIGateway, BriefingContext, CalendarEvent, CoachingContext, CoachStep, ContentStep,
                                        Fortune, LiveToken, Persona, night_view, persona_of)
from backend.clients.weather import NoWeather, WeatherClient
from backend.core.errors import AppError, Conflict, NotFound, ValidationFailed
from backend.domain import codes, redial_rules
from backend.core.timeutil import KST, now_kst, to_kst, today_kst
from backend.domain.models import MorningSession, Progress, SessionStep, StepPlan
from backend.domain.routine_rules import build_routine
from backend.domain.session_rules import (content_duration_sec, content_steps, judge_wake, planned_total_sec,
                                          resolve_snapshot, routine_steps)
from backend.domain.step_rules import apply_verdict, check_today_duration, mark, pending_steps, progress, today_total
from backend.repositories.registry import Repositories
from backend.services.redial_service import RedialService
from backend.services.wake_service import WakeService

log = logging.getLogger(__name__)

CONTENT_NAMES = {"MEDITATION": "명상", "EXERCISE": "스트레칭", "LANGUAGE": "영어 따라 읽기", "QUIZ": "퀴즈 게임"}   # B14 이름
OPTION_NAMES = {"PERSON": "인물 퀴즈", "GENERAL": "상식 퀴즈", "WORDCHAIN": "끝말잇기", "JAPANESE": "일본어", "CHINESE": "중국어"}


def _all_done(steps: list[SessionStep]) -> bool:
    """오늘 단계를 이미 모두 판정·체크한 날 (단계가 없으면 아직 시작 전)."""
    return bool(steps) and all(x.step_status != "PENDING" for x in steps)


def _area_plans(area: str, steps: list[ContentStep]) -> list[StepPlan]:
    """부위 루틴 → 세션 단계. 재연결 때 쓰도록 응답 유형·안내문과 부위를 step_detail에 담는다."""
    return [replace(p, step_detail={**p.step_detail, "area": area}) for p in content_steps(steps)]


def _today_story(night) -> str:
    """영어 '한마디 대답' 질문에 이어 줄 오늘 이야기 (AI B17 context): 어젯밤 기록의 내일 목표·특이사항."""
    if not night or night.extract_status != "DONE":
        return ""
    parts = [night.tomorrow_goal or "", *(night.tomorrow_notes or [])]
    return " / ".join(p.strip() for p in parts if p and p.strip())


def content_name(content_type: str | None, content_option: str | None) -> str:
    """브리핑에서 말할 오늘 콘텐츠 이름. 세부가 정해져 있으면 세부 이름(끝말잇기 등), 아니면 종류 이름."""
    return OPTION_NAMES.get(content_option or "") or CONTENT_NAMES.get(content_type or "", "")


def fortune_based_on(source: str | None, night) -> str:
    """포춘 소개에 밝힐 재료. 문장을 만들 때와 같은 순서(받아쓴 한마디 → 한 줄 일기)로 정한다.
    AI가 만든 문장(source="ai")만 밝힌다 — 기본 문장(fallback)·담담한 문장(safe)에 "어젯밤 한마디로 만든"은 틀린 말이라서."""
    if source != "ai" or night is None:
        return ""
    if (night.voice_text or "").strip():
        return "ONE_LINER"
    return "DIARY" if (night.diary_text or "").strip() else ""


def bandit_key(user_id: str) -> str:
    """대화 길이 밴딧 학습 상태 키 (11/30): 사용자별 'length:user:{id}'. 옛 코칭 강도 상태 'user:{id}'는 읽지도 쓰지도 않고
    발표 분석용으로 그대로 남긴다(같은 키에 저장하면 덮어써지므로 키를 나눴다). 기상 볼륨은 'wake:user:{id}'(wake_service)."""
    return f"length:user:{user_id}"


STRATEGY_CATCH_UP_DAYS = 7      # 지난 며칠의 보상을 다음 알람 때 매기는지
RECENT_DAYS = 7

# 같은 세션의 포춘을 백그라운드와 토큰 요청이 동시에 만들지 않게 (서버 프로세스 하나 기준, 문장은 세션에 한 번만 저장)
_fortune_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)


@dataclass(frozen=True)
class Location:
    """앱이 브리핑 토큰 요청에 보내는 현재 위치. name은 기기에서 만든 한국어 지역 이름(예: "광진구")."""
    lat: float
    lon: float
    name: str = ""


@dataclass(frozen=True)
class SnoozeResult:
    snooze_count: int          # 이 세션의 미루기 횟수
    snoozes_today: int         # 그날 모든 모닝 세션의 합계
    snoozed_until: datetime    # 다시 울릴 시각 (KST)


@dataclass(frozen=True)
class CallEndResult:
    session: MorningSession
    quick_hangup: bool               # 이번 통화가 바로 끊음인가
    redial_at: datetime | None       # 다시 걸 시각 (다시 걸기를 예약했을 때만)


@dataclass(frozen=True)
class SessionView:
    session: MorningSession
    steps: list[SessionStep]
    morning_plan: tuple[str, ...] | None = None              # 세션 시작 응답에만 (AI B15)
    stretch_routines: dict[str, list[StepPlan]] | None = None   # 스트레칭 알람 세션 시작 응답에만, 부위를 고를 수 있을 때 (AI B17)

    @property
    def progress(self) -> Progress:
        return progress(self.steps)


class MorningService:
    def __init__(self, repos: Repositories, ai: AIGateway, clock=now_kst, mode: str = "rule",
                 weather: WeatherClient | None = None):
        self.r, self.ai, self.clock, self.mode = repos, ai, clock, mode
        self.weather = weather or NoWeather()
        self.wake = WakeService(repos, ai, clock)
        self.redial = RedialService(repos, ai, clock)

    # ---------- 세션 ----------
    def start(self, user_id: str, alarm_id: str, redial: bool = False) -> SessionView:
        """알람이 울릴 때. 오늘 이 알람의 세션이 있으면 그대로(재연결), 없으면 그날 값으로 스냅샷을 만든다.
        redial = 바로 끊은 뒤 예약한 다시 걸기로 울림(11/30). 그 밖의 시작은 오늘 예약해 둔 다시 걸기를 취소한다
        (다른 알람이 먼저 울렸거나 사용자가 직접 모닝콜을 시작함 → 그 알람의 1회는 쓴 것으로 본다)."""
        alarm = self.r.alarms.get_alarm(user_id, alarm_id)
        if not alarm:
            raise NotFound("알람을 찾을 수 없어요", "ALARM_NOT_FOUND")
        if alarm.alarm_kind == "BEDTIME":   # DB 트리거도 막지만(일반 검증 오류) 앱이 알아보도록 먼저 409
            raise Conflict("굿나잇콜 알람으로는 모닝콜을 시작할 수 없어요", "NOT_WAKE_ALARM")
        now = to_kst(self.clock())
        today = today_kst(now)
        snapshot = resolve_snapshot(alarm, self.r.nights.get_night_for_morning(user_id, today), today)
        s = self.r.sessions.get_or_create_session(snapshot)
        changes = {}
        if s.alarm_rang_at is None:
            changes["alarm_rang_at"] = now
        if s.applied_intensity is None and (level := self._today_intensity(user_id, s)) is not None:
            changes["applied_intensity"] = level
        if not s.auto_connected and s.snooze_count >= codes.SNOOZE_MAX_PER_ALARM:
            changes["auto_connected"] = True      # 3번 다 미룬 알람이 다시 울림 = 앱이 모닝콜을 자동 연결한다(11/26, 볼륨 학습 제외)
        if redial and s.redial_status == "SCHEDULED":
            changes["redial_status"] = "CONNECTED"
        self._cancel_redials(user_id, today, keep=s.session_id if redial else None)
        if changes:
            s = self.r.sessions.update_session(user_id, s.session_id, changes)
        self.wake.on_session_start(user_id, s)
        v = self.view(user_id, s.session_id)
        night = self.r.nights.get_night_for_morning(user_id, s.session_date)
        return replace(v, morning_plan=self._plan(s, v.steps, night, at_start=True),
                       stretch_routines=self._stretch_routine_view(s, v.steps))

    def _today_intensity(self, user_id: str, s: MorningSession) -> int | None:
        """그날 깨우는 말 강도 = 사용자 설정값 그대로 (11/30: 자동 올리기·당일 기준 안 폐기, auto_intensity는 읽지 않는다)."""
        st = self.r.users.get_setting(user_id)
        return st.intensity if st else None

    def _cancel_redials(self, user_id: str, day, keep: str | None = None) -> None:
        """오늘 예약만 하고 아직 걸지 않은 다시 걸기를 취소한다(keep 세션 제외)."""
        for x in self.r.sessions.recent_records(user_id, day, day).sessions:
            if x.redial_status == "SCHEDULED" and x.session_id != keep:
                self.r.sessions.update_session(user_id, x.session_id, {"redial_status": "CANCELED"})

    def cancel_redial(self, user_id: str, session_id: str) -> MorningSession:
        """앱이 다시 걸기 예약을 취소했을 때(사용자가 그 전에 직접 모닝콜을 시작하는 등). 예약 중일 때만 바꾼다."""
        s = self._session(user_id, session_id)
        if s.redial_status == "SCHEDULED":
            s = self.r.sessions.update_session(user_id, session_id, {"redial_status": "CANCELED"})
        return s

    def call_end(self, user_id: str, session_id: str, reason: str, transcript: list[dict] | None,
                 call: str = "BRIEFING") -> CallEndResult:
        """모닝콜 통화 한 번이 끝날 때마다 (11/30). 브리핑 통화(다시 건 통화 포함)만 대답 횟수를 더하고, 첫 질문에 대답하기 전에
        사용자가 직접 끊었으면 바로 끊음으로 센다(transcript가 없으면 세지 않음, 코칭·포춘 통화는 판정하지 않음 — AI B37).
        다시 걸기가 켜진 사용자면 5분 뒤 한 번 다시 걸도록 예약한다(알람마다 1회, 다시 건 통화에서 또 끊으면 그날은 끝).
        끝나면 다시 걸기 모드를 다시 본다."""
        if reason not in codes.CALL_END_REASONS:
            raise ValidationFailed(f"reason은 {'/'.join(codes.CALL_END_REASONS)} 중 하나예요")
        if call not in codes.CALL_KINDS:
            raise ValidationFailed(f"call은 {'/'.join(codes.CALL_KINDS)} 중 하나예요")
        s = self._session(user_id, session_id)
        judged = None
        if transcript is not None and call == "BRIEFING":
            try:
                judged = self.ai.judge_call(transcript)
            except Exception as e:   # noqa: BLE001 — 판정을 못 하면 바로 끊음으로 세지 않는다
                log.warning("통화 대답 판정 실패 user=%s session=%s: %s", user_id, session_id, e)
        quick = redial_rules.is_quick_hangup(reason, judged)
        changes: dict = {"last_call_end_reason": reason}
        if judged is not None:
            changes["answer_count"] = (s.answer_count or 0) + judged.answer_count
        if quick:
            changes["quick_hangup_count"] = s.quick_hangup_count + 1
        redial_at = None
        st = self.r.users.get_setting(user_id)
        if quick and s.redial_status is None and st and st.redial_enabled and st.redial_mode == "ON":
            redial_at = to_kst(self.clock()).replace(microsecond=0) + timedelta(minutes=codes.REDIAL_AFTER_MIN)
            changes.update(redial_status="SCHEDULED", redial_at=redial_at)
        s = self.r.sessions.update_session(user_id, session_id, changes)
        self.redial.update_mode(user_id)
        return CallEndResult(s, quick, redial_at)

    def _plan(self, s: MorningSession, steps: list[SessionStep], night, at_start: bool = False) -> tuple[str, ...]:
        """모닝콜 순서표. 한마디는 녹음이 있을 때, 코칭은 건너뛰는 날이 아닐 때.
        세션 시작·브리핑에서는 이미 다 마친 날(재진입)도 코칭을 뺀다. 코칭·포춘 토큰은 코칭을 막 마친 뒤일 수 있어 빼지 않는다."""
        coaching = not s.coaching_skipped and not (at_start and _all_done(steps))
        return self.ai.morning_plan(bool(night and night.voice_audio_path), coaching)

    # ---------- 스트레칭 부위 (AI B17) ----------
    def _can_choose_area(self, s: MorningSession, steps: list[SessionStep]) -> bool:
        """부위는 스트레칭 알람에서, 아직 고르지 않았고 판정한 단계가 없을 때만 고른다
        (판정 뒤에 바꾸면 DB 단계 번호가 AI가 아는 새 루틴 번호와 어긋나서, 11/16 팀 결정)."""
        return (s.morning_call_type == "CONTENT" and s.content_type == "EXERCISE" and not s.coaching_skipped
                and s.stretch_area is None and all(x.step_status == "PENDING" for x in steps))

    def _routines(self) -> dict[str, list[ContentStep]]:
        return self.ai.stretch_routines(content_duration_sec(self.r.presets.get_app_config(), "EXERCISE"))

    def _stretch_routine_view(self, s: MorningSession, steps: list[SessionStep]) -> dict[str, list[StepPlan]] | None:
        if not self._can_choose_area(s, steps):
            return None
        return {area: _area_plans(area, cs) for area, cs in self._routines().items()} or None

    def select_stretch_area(self, user_id: str, session_id: str, area: str) -> SessionView:
        """통화 중 AI가 select_stretch_area(area)를 부르면 앱이 전달. 아직 판정하지 않은 단계를 그 부위 루틴으로 바꾼다.
        같은 부위를 다시 보내면 그대로 돌려준다(앱 재시도). 옛 부위 값(11/13~17)은 가까운 새 부위로 바꿔 읽는다."""
        if area not in codes.STRETCH_AREA_INPUTS:
            raise ValidationFailed(f"area는 {'/'.join(codes.STRETCH_AREAS)} 중 하나예요")
        area = codes.normalize_stretch_area(area)
        s = self._session(user_id, session_id)
        if s.stretch_area == area:
            return self.view(user_id, session_id)
        steps = self.ensure_steps(user_id, session_id)
        if not self._can_choose_area(s, steps):
            raise Conflict("지금은 스트레칭 부위를 바꿀 수 없어요", "STRETCH_AREA_LOCKED")
        routines = self._routines()
        if area not in routines:
            raise Conflict("스트레칭 부위 루틴을 불러오지 못했어요", "STRETCH_AREA_UNAVAILABLE")
        plans = _area_plans(area, routines[area])
        self.r.sessions.replace_pending_steps(user_id, session_id, plans)
        self.r.sessions.update_session(user_id, session_id, {"stretch_area": area,
                                                             "planned_total_sec": planned_total_sec(plans)})
        return self.view(user_id, session_id)

    def _session(self, user_id: str, session_id: str) -> MorningSession:
        s = self.r.sessions.get_session(user_id, session_id)
        if not s:
            raise NotFound("모닝 세션을 찾을 수 없어요", "SESSION_NOT_FOUND")
        return s

    def view(self, user_id: str, session_id: str) -> SessionView:
        return SessionView(self._session(user_id, session_id), self.r.sessions.list_steps(user_id, session_id))

    def today(self, user_id: str) -> SessionView:
        """루틴 화면 "오늘의 체크리스트": 오늘 가장 최근에 울린 세션."""
        today = today_kst(self.clock())
        sessions = self.r.sessions.recent_records(user_id, today, today).sessions
        if not sessions:
            raise NotFound("오늘 진행한 모닝 세션이 없어요", "SESSION_NOT_FOUND")
        latest = max(sessions, key=lambda s: s.alarm_rang_at.timestamp() if s.alarm_rang_at else 0)
        return self.view(user_id, latest.session_id)

    def rewake(self, user_id: str, session_id: str) -> int:
        """8초 무응답으로 재기상(AI) 음악을 틀 때마다. 확인 멘트를 마치기 전이면 기상 실패가 된다."""
        self._session(user_id, session_id)
        return self.r.sessions.add_rewake(user_id, session_id)

    def snoozes_today(self, user_id: str, session_date) -> int:
        """그날 모든 모닝 세션의 미루기 합계 (버튼·말 합산, 기상 성공 판정과 브리핑 입력용. 한도는 알람마다 따로 센다)."""
        return sum(x.snooze_count for x in self.r.sessions.recent_records(user_id, session_date, session_date).sessions)

    def snooze(self, user_id: str, session_id: str, minutes_later: int | None = None, at_time: time | None = None) -> SnoozeResult:
        """미루기 (버튼 "5분 뒤 다시 울리기" 또는 말로 미루기 reschedule_alarm). 다시 울리면 같은 세션이 이어진다.
        11/24 결정(AI B25): 미루면 확인 멘트 전후와 상관없이 그날 기상은 실패다. 이미 성공으로 판정한 그날 세션도 되돌린다.
        시간이 없으면 5분 뒤. at_time은 오늘 지금보다 뒤이고 60분 안. 버튼·말 합쳐 알람(세션)마다 3번까지(11/26 회의).
        미루기는 기상 볼륨 학습에 영향이 없다(11/26 AI B28: 볼륨은 첫 반응 단계만)."""
        s = self._session(user_id, session_id)
        now = to_kst(self.clock()).replace(microsecond=0)
        if at_time is not None:
            until = datetime.combine(now.date(), at_time.replace(second=0, microsecond=0), tzinfo=KST)
            if not now < until <= now + timedelta(minutes=codes.SNOOZE_MAX_MIN):
                raise ValidationFailed(f"다시 울릴 시각은 지금보다 뒤이고 {codes.SNOOZE_MAX_MIN}분 안이어야 해요", "SNOOZE_TIME_INVALID")
        else:
            until = now + timedelta(minutes=minutes_later or codes.SNOOZE_DEFAULT_MIN)
        if s.snooze_count >= codes.SNOOZE_MAX_PER_ALARM:
            raise Conflict(f"이 알람은 더 미룰 수 없어요(알람마다 {codes.SNOOZE_MAX_PER_ALARM}번까지).", "SNOOZE_LIMIT")
        count = self.r.sessions.add_snooze(user_id, session_id)
        self.r.sessions.update_session(user_id, session_id, {"snoozed_until": until, "wake_success": False})
        self._fail_wake_today(user_id, s.session_date)
        return SnoozeResult(count, self.snoozes_today(user_id, s.session_date), until)

    def _fail_wake_today(self, user_id: str, session_date) -> None:
        """그날 미룬 적이 있으면 그날 기상은 실패: 이미 성공으로 판정한 같은 날 세션(다른 알람 포함)을 실패로 되돌린다."""
        for x in self.r.sessions.recent_records(user_id, session_date, session_date).sessions:
            if x.wake_success:
                self.r.sessions.update_session(user_id, x.session_id, {"wake_success": False})

    def respond(self, user_id: str, session_id: str) -> MorningSession:
        """알람 후 첫 음성 응답 (처음 한 번만 기록). 기상 성공 시각 = 이 시각."""
        s = self._session(user_id, session_id)
        if s.first_response_at is None:
            s = self.r.sessions.update_session(user_id, session_id, {"first_response_at": to_kst(self.clock())})
        return s

    def wake_check(self, user_id: str, session_id: str) -> SessionView:
        """브리핑 전 확인 멘트를 모두 마쳤을 때 (AI의 wake_check_done을 앱이 전달). 이때 기상 성공을 정한다.
        처음 한 번만 판정하고, 실패해도 브리핑·루틴은 그대로 이어진다."""
        s = self._session(user_id, session_id)
        if s.wake_checked_at is None:
            now = to_kst(self.clock())
            if s.first_response_at is None:      # 확인 멘트에 답했다는 뜻이므로 첫 응답이 빠졌으면 지금으로 채운다
                s = self.r.sessions.update_session(user_id, session_id, {"first_response_at": now})
            s = self.r.sessions.update_session(user_id, session_id, {"wake_checked_at": now,
                                                                   "wake_success": judge_wake(s, self.snoozes_today(user_id, s.session_date))})
            self.wake.finish(user_id, s)         # 기상 볼륨: 확인 응답 여부 기록 (학습은 보고 때 이미 함)
        return self.view(user_id, session_id)

    def end(self, user_id: str, session_id: str) -> SessionView:
        """세션 종료. 확인 멘트를 끝내지 못한 채 끝나면 기상 실패로 남는다(WAKE_SUCCESS 기본값 FALSE).
        미루기·다시 걸기로 이 알람이 다시 울릴 예정이면 대화 길이 보상은 그 뒤에 매긴다(한 알람 = 한 세션, 11/30).
        다시 울린 통화가 끝나 다시 부르면 그때 매긴다(보상은 세션마다 한 번)."""
        s = self._session(user_id, session_id)
        if s.session_end_at is None:
            s = self.r.sessions.update_session(user_id, session_id, {"session_end_at": to_kst(self.clock())})
            self.wake.finish(user_id, s)         # 기상 볼륨: 확인 응답 여부 기록 (학습은 보고 때 이미 함)
        if not self._rings_again(s):
            self.learn_strategy(user_id, session_id)
        return self.view(user_id, session_id)

    def _rings_again(self, s: MorningSession) -> bool:
        now = to_kst(self.clock())
        return s.redial_status == "SCHEDULED" or bool(s.snoozed_until and to_kst(s.snoozed_until) > now)

    def complete(self, user_id: str, session_id: str) -> SessionView:
        """포춘까지 모닝콜의 모든 구성을 끝까지 마쳤을 때(앱이 알림, 11/26 회의). 리포트 기상 성공은 이 시각이 있는 세션이다.
        통화를 중간에 끊어도 SESSION_END_AT은 찍히므로 끝까지 했는지는 이 칸으로 구분한다. 처음 한 번만 기록한다."""
        s = self._session(user_id, session_id)
        if s.flow_completed_at is None:
            self.r.sessions.update_session(user_id, session_id, {"flow_completed_at": to_kst(self.clock())})
        return self.view(user_id, session_id)

    def report_bedtime(self, user_id: str, session_id: str, bed_time: time) -> MorningSession:
        """모닝콜에서 사용자가 말한 어젯밤 잠든 시각(AI report_bedtime, 11/26 회의). 리포트 취침 시각을 이 값으로 덮어쓴다.
        정오 이후 시각은 세션 날의 전날 밤, 정오 전(자정 넘어 잠듦)은 세션 날로 본다. 지금보다 뒤면 받지 않는다.
        다시 말하면 새 값으로 바꾼다."""
        s = self._session(user_id, session_id)
        day = s.session_date - timedelta(days=1) if bed_time.hour >= 12 else s.session_date
        at = datetime.combine(day, bed_time.replace(second=0, microsecond=0), tzinfo=KST)
        if at > to_kst(self.clock()):
            raise ValidationFailed("잠든 시각이 지금보다 뒤예요", "BEDTIME_INVALID")
        return self.r.sessions.update_session(user_id, session_id, {"reported_bedtime": at})

    # ---------- 대화 길이 학습 (11/30 보상 1 / 0.5 / 0, 학습 단위 = 세션) ----------
    def learn_strategy(self, user_id: str, session_id: str) -> bool:
        """세션의 전략 로그에 보상을 매기고 Bandit이 고른 세션이면 학습한다. 보상이 이미 있으면 다시 하지 않는다.
        보상·준수 확인(대답 횟수)은 AI가 세션 기록으로 정한다. 실패해도 아침 흐름은 이어진다."""
        try:
            lg = self.r.personalization.get_session_strategy_log(user_id, session_id)
            if not lg or lg.reward is not None or lg.excluded_reason:
                return False
            s = self.r.sessions.get_session(user_id, session_id)
            if not s:
                return False
            res = self.ai.learn_strategy(self.r.personalization.get_bandit_state(bandit_key(user_id)), lg, s,
                                         self.r.sessions.list_steps(user_id, s.session_id))
            if res.reward is None:
                if res.excluded:      # 학습에서 뺀 세션: 사유를 남기고 다시 매기지 않는다
                    log.info("대화 길이 학습 제외 user=%s session=%s: %s", user_id, session_id, res.excluded)
                    self.r.personalization.exclude_strategy_log(lg.log_id, res.excluded)
                return False
            self.r.personalization.set_reward(lg.log_id, res.reward)
            if res.state is not None:
                self.r.personalization.save_bandit_state(bandit_key(user_id), res.state, user_id)
            return True
        except Exception:
            log.exception("대화 길이 학습 실패 user=%s session=%s", user_id, session_id)
            return False

    def learn_past_strategies(self, user_id: str) -> int:
        """끝내지 못한 지난 세션(앱 종료·통화 중단)의 보상을 다음 알람 때 매긴다 (세션 시작 응답 뒤 백그라운드)."""
        today = today_kst(self.clock())
        try:
            logs = self.r.personalization.list_unrewarded_logs(user_id, today - timedelta(days=STRATEGY_CATCH_UP_DAYS),
                                                                today - timedelta(days=1))
        except Exception:
            log.exception("지난 전략 로그 읽기 실패 user=%s", user_id)
            return 0
        return sum(self.learn_strategy(user_id, lg.session_id) for lg in logs)

    def report_wake_volume(self, user_id: str, session_id: str, start_level: int, received_level: int | None) -> dict:
        """앱 보고: 알람이 울리기 시작한 단계와 첫 반응 단계(받기·미루기·끄기를 누른 단계 1~5, 반응 없이 꺼졌으면 None)."""
        return self.wake.report(user_id, self._session(user_id, session_id), start_level, received_level)

    # ---------- 브리핑 ----------
    def _persona(self, user_id: str, s: MorningSession) -> Persona:
        st = self.r.users.get_setting(user_id)
        if not st:
            raise NotFound("온보딩을 먼저 마쳐 주세요", "SETTING_NOT_FOUND")
        return persona_of(st, s.applied_intensity)

    def briefing_token(self, user_id: str, session_id: str, events_today: list[CalendarEvent],
                       location: Location | None = None) -> LiveToken:
        """location은 앱이 매번 보내는 현재 위치(저장하지 않음). 없거나 날씨를 못 가져오면 날씨 없이 브리핑."""
        s = self._session(user_id, session_id)
        persona = self._persona(user_id, s)
        st = self.r.users.get_setting(user_id)
        night = self.r.nights.get_night_for_morning(user_id, s.session_date)
        steps = self.r.sessions.list_steps(user_id, session_id)
        briefing_block, _ = self._strategy(user_id, s, night)
        program = ""
        if s.morning_call_type == "ROUTINE":
            t = self.r.presets.get_template(s.template_id)
            program = t.template_name if t else ""
        weather = self.weather.today(location.lat, location.lon, location.name) if location else None
        ctx = BriefingContext(persona, to_kst(self.clock()).strftime("%H:%M"), tuple(events_today), night_view(night),
                              program, content_name(s.content_type, s.content_option), s.coaching_skipped, briefing_block,
                              weather, one_liner_follows=bool(night and night.voice_audio_path),
                              plan=self._plan(s, steps, night, at_start=True), already_done=_all_done(steps),
                              settings=self.wake.today_settings(st, s), snoozes_today=s.snooze_count,   # 11/26 한도는 알람마다: 이 알람의 횟수(AI 칸 이름은 그대로)
                              redial=s.redial_status == "CONNECTED")
        return self.ai.issue_briefing_token(ctx)

    def _strategy(self, user_id: str, s: MorningSession, night) -> tuple[str, str]:
        """이 세션의 대화 길이. 세션(알람)에서 처음 정한 전략을 미루기·다시 걸기·재연결에서도 다시 쓴다
        (11/30 학습 단위 = 세션, 로그의 strategy로 같은 문장을 만든다). 개인화가 실패해도 대화는 기본 방식으로 이어진다."""
        saved = self.r.personalization.get_session_strategy_log(user_id, s.session_id)
        if saved:
            return self.ai.strategy_blocks(saved.strategy)
        if self.mode == "off":
            return "", ""
        try:
            records = self.r.sessions.recent_records(user_id, s.session_date - timedelta(days=RECENT_DAYS), s.session_date - timedelta(days=1))
            setting = self.r.users.get_setting(user_id)
            d = self.ai.decide_strategy(user_id, records, s.session_date, night.condition_label if night else None,
                                        setting.personality if setting else None, self.mode,   # AI B17: 성격 값을 넘겨도 된다
                                        self.r.personalization.get_bandit_state(bandit_key(user_id)),
                                        important_day=self._important_day(user_id, s.session_date))
            self.r.personalization.save_strategy_log(user_id, s.session_id, d.log_row)
            return d.briefing_block, d.coaching_block
        except AppError as e:
            log.warning("개인화 전략 결정 실패 user=%s: %s", user_id, e.message)
            return "", ""

    def _important_day(self, user_id: str, day) -> bool:
        """그날 기상 볼륨 결정의 중요한 날(AI B37: 같은 값을 넘긴다). 중요한 날은 대화 길이를 탐색하지 않는다."""
        try:
            row = self.r.personalization.get_wake_log(user_id, day)
            return bool(((row or {}).get("prefs") or {}).get("important_day"))
        except Exception:   # noqa: BLE001 — 모르면 평소처럼(탐색 허용)
            return False

    # ---------- 오늘의 포춘 (CONTRACTS B13, 11/10 결정) ----------
    def prepare_fortune(self, user_id: str, session_id: str) -> MorningSession:
        """세션에 오늘의 포춘 문장이 없으면 만들어 저장한다. 세션 생성 직후 백그라운드에서, 포춘 토큰 때 아직 없으면 그 자리에서.
        재료 = 어젯밤 받아쓴 한마디(VOICE_TEXT), 없으면 한 줄 일기. 둘 다 없거나 AI가 실패해도 AI 쪽이 기본 문장을 준다."""
        with _fortune_locks[session_id]:
            s = self._session(user_id, session_id)
            if s.fortune_text:
                return s
            night = self.r.nights.get_night_for_morning(user_id, s.session_date)
            setting = self.r.users.get_setting(user_id)
            one_liner = (night.voice_text or "") if night else ""
            diary = (night.diary_text or "") if night else ""
            f = self.ai.compose_fortune(one_liner, setting.tone if setting else "FORMAL", s.session_date, diary)
            return self.r.sessions.update_session(user_id, session_id, {"fortune_text": f.text, "fortune_style": f.style,
                                                                        "fortune_source": f.source})

    def prepare_fortune_quietly(self, user_id: str, session_id: str) -> None:
        """백그라운드용: 실패해도 알람 흐름에 영향 없이 로그만 남긴다 (포춘 토큰 때 다시 시도)."""
        try:
            self.prepare_fortune(user_id, session_id)
        except Exception as e:   # noqa: BLE001 — 응답이 이미 나간 백그라운드 작업이라 여기서 멈춘다
            log.warning("포춘 미리 만들기 실패 user=%s session=%s: %s", user_id, session_id, e)

    def fortune_token(self, user_id: str, session_id: str) -> tuple[LiveToken, MorningSession]:
        """포춘 단계에서 호출. 저장된 문장을 AI가 그대로 읽는 Live 토큰 (재연결도 같은 문장)."""
        s = self.prepare_fortune(user_id, session_id)        # 다른 사용자의 세션이면 여기서 404
        persona = self._persona(user_id, s)
        night = self.r.nights.get_night_for_morning(user_id, s.session_date)
        token = self.ai.issue_fortune_token(persona, Fortune(s.fortune_text, s.fortune_style, s.fortune_source),
                                            fortune_based_on(s.fortune_source, night),
                                            self._plan(s, self.r.sessions.list_steps(user_id, session_id), night))
        return token, s

    # ---------- 단계·코칭 ----------
    def ensure_steps(self, user_id: str, session_id: str) -> list[SessionStep]:
        s = self._session(user_id, session_id)
        steps = self.r.sessions.list_steps(user_id, session_id)
        if steps or s.coaching_skipped:
            return steps
        if s.morning_call_type == "ROUTINE":
            plans = routine_steps(self._routine_items(user_id, s))
        else:
            duration = content_duration_sec(self.r.presets.get_app_config(), s.content_type)   # 스트레칭만 3분(11/18)
            setting = self.r.users.get_setting(user_id)
            night = self.r.nights.get_night_for_morning(user_id, s.session_date)
            plan = self.ai.compose_content_steps(s.content_type, s.content_option, duration, s.session_date,
                                                 setting.english_level if setting else "", _today_story(night))
            plans = content_steps(plan.steps)
        steps = self.r.sessions.create_steps(user_id, session_id, plans)
        changes = {"planned_total_sec": planned_total_sec(plans)}
        if s.morning_call_type == "CONTENT" and plan.option and plan.option != s.content_option:
            changes["content_option"] = plan.option   # 오늘 실제로 한 세부 (세부 없는 퀴즈 알람이면 AI가 정한 값). 재연결·앱 표시용
        self.r.sessions.update_session(user_id, session_id, changes)
        return steps

    def _routine_items(self, user_id: str, s: MorningSession):
        """그날 진행할 항목 시간: ① 어젯밤 대화로 이 알람의 내일만 바꾼 값(알람 설정 위에 덮어씀) ② 알람 설정
        ③ 알람이 지워졌거나 그사이 프리셋이 바뀌었으면 세션 프리셋의 기본 시간."""
        alarm = self.r.alarms.get_alarm(user_id, s.alarm_id) if s.alarm_id else None
        if alarm and alarm.template_id == s.template_id:
            night = self.r.nights.get_night_for_morning(user_id, s.session_date)
            if night and night.override_alarm_id == s.alarm_id:
                items = self.r.nights.get_night_routine(user_id, night.night_record_id)
                if items:
                    return items
            items = self.r.alarms.get_alarm_routine(user_id, s.alarm_id)
            if items is not None:
                return items
        return build_routine(self.r.presets.list_template_items(s.template_id), {})

    def coaching_token(self, user_id: str, session_id: str) -> tuple[LiveToken, list[SessionStep]]:
        """브리핑에서 start_routine이 오면(또는 재연결) 호출. 남은 PENDING 단계만 넘긴다."""
        s = self._session(user_id, session_id)
        if s.coaching_skipped:
            raise Conflict("오늘은 코칭을 하지 않기로 한 날이에요", "COACHING_SKIPPED")
        steps = self.ensure_steps(user_id, session_id)
        pending = pending_steps(steps)
        if not pending:
            raise Conflict("모든 단계를 마쳤어요", "ALL_STEPS_CHECKED")
        night = self.r.nights.get_night_for_morning(user_id, s.session_date)
        _, coaching_block = self._strategy(user_id, s, night)
        s = self._session(user_id, session_id)            # 단계를 만들며 정해진 세부(content_option)를 다시 읽는다
        routines = ()
        if self._can_choose_area(s, steps):                # 부위를 아직 안 골랐으면 AI가 먼저 묻는다
            routines = tuple((area, tuple(CoachStep(p.step_order, p.step_name, p.planned_duration_sec, p.response_type,
                                                    p.script or "") for p in _area_plans(area, cs)))
                             for area, cs in self._routines().items())
        ctx = CoachingContext(self._persona(user_id, s), s.morning_call_type, tuple(self._coach_steps(s, pending)),
                              resumed=len(pending) < len(steps), night=night_view(night), strategy_block=coaching_block,
                              content_type=s.content_type or "", content_option=s.content_option or "",
                              plan=self._plan(s, steps, night), stretch_routines=routines,
                              snoozes_today=s.snooze_count)          # 11/26 한도는 알람마다: 이 알람의 횟수
        return self.ai.issue_coaching_token(ctx), steps

    def _coach_steps(self, s: MorningSession, steps: list[SessionStep]) -> list[CoachStep]:
        """루틴 단계의 응답 유형·고정 스크립트는 프리셋 항목에서, 콘텐츠 단계는 step_detail에서."""
        items = {i.template_item_id: i for i in self.r.presets.list_template_items(s.template_id)} if s.template_id else {}
        out = []
        for st in steps:
            if st.template_item_id and st.template_item_id in items:
                it = items[st.template_item_id]
                rtype, script = it.response_type, it.script or ""
            else:
                detail = st.step_detail or {}
                rtype, script = detail.get("response_type") or "QA", detail.get("script") or ""
            out.append(CoachStep(st.step_order, st.step_name, st.planned_duration_sec, rtype, script))
        return out

    def _step(self, user_id: str, session_id: str, step_order: int) -> SessionStep:
        self._session(user_id, session_id)
        step = next((x for x in self.r.sessions.list_steps(user_id, session_id) if x.step_order == step_order), None)
        if not step:
            raise NotFound("단계를 찾을 수 없어요", "STEP_NOT_FOUND")
        return step

    def report_verdict(self, user_id: str, session_id: str, step_order: int, verdict: str) -> SessionView:
        """Live 코칭의 report_step_result(step_order, verdict)를 앱이 전달. 같은 단계에 여러 번 오면 마지막 값."""
        step = apply_verdict(self._step(user_id, session_id, step_order), verdict, to_kst(self.clock()))
        self.r.sessions.save_step(user_id, step)
        return self.view(user_id, session_id)

    def save_game_score(self, user_id: str, session_id: str, step_order: int, score: int,
                        winner: str | None = None) -> tuple[SessionStep, int, int | None]:
        """게임 기록 = 제한 시간 안에 주고받은 횟수(앱이 센다, 11/22 RS_SESSION_STEP.SCORE). 게임(QUIZ) 세션만.
        이어 하기로 다시 보내면 새 값으로 바꾼다. 말한 단어는 저장하지 않는다(기기에만, 팀 결정 11/23).
        돌려주는 최고 기록은 같은 게임(콘텐츠 세부)끼리, 이번 기록 포함.
        winner(11/28 앱 요청): 끝말잇기 승패 USER/NEXTY. 승패가 안 난 판은 보내지 않는다(이전 값 유지).
        이긴 횟수 = 승패가 USER인 끝말잇기 단계 수라 같은 세션을 다시 보내도 한 번만 센다. 끝말잇기가 아니면 None."""
        s = self._session(user_id, session_id)
        if s.content_type != "QUIZ":
            raise ValidationFailed("게임 콘텐츠 세션만 기록을 저장할 수 있어요", "NOT_GAME_SESSION")
        wordchain = s.content_option == "WORDCHAIN"
        if winner is not None and not wordchain:
            raise ValidationFailed("승패는 끝말잇기에서만 저장할 수 있어요", "NOT_WORDCHAIN")
        self._step(user_id, session_id, step_order)
        step = self.r.sessions.set_step_score(user_id, session_id, step_order, score)
        if not step:
            raise NotFound("단계를 찾을 수 없어요", "STEP_NOT_FOUND")
        if winner is not None:
            step = self.r.sessions.set_game_winner(user_id, session_id, step_order, winner) or step
        best = self.r.sessions.best_score(user_id, "QUIZ", s.content_option)
        wins = self.r.sessions.count_user_wins(user_id, "WORDCHAIN") if wordchain else None
        return step, max(best or 0, score), wins

    def mark_step(self, user_id: str, session_id: str, step_order: int, status: str) -> SessionView:
        """체크리스트에서 사용자가 직접 체크·해제."""
        step = mark(self._step(user_id, session_id, step_order), status, to_kst(self.clock()))
        self.r.sessions.save_step(user_id, step)
        return self.view(user_id, session_id)

    def change_step_duration(self, user_id: str, session_id: str, step_order: int, duration_sec: int) -> SessionView:
        """오늘 진행 중 변경(코칭 중 "오늘 스트레칭 좀 적게") — Live 함수를 앱이 전달. 알람 설정·내일 값은 그대로.
        0초 = 오늘만 빼기(SKIPPED). 이미 연결된 Live 지시문은 바뀌지 않으므로 다시 연결할 때부터 새 시간이 들어간다."""
        steps = self.r.sessions.list_steps(user_id, session_id)
        step = self._step(user_id, session_id, step_order)
        check_today_duration(steps, step, duration_sec, self.r.presets.get_app_config().routine_max_sec)
        if duration_sec == 0:
            self.r.sessions.save_step(user_id, mark(step, "SKIPPED", to_kst(self.clock())))
        else:
            self.r.sessions.update_step_duration(user_id, session_id, step_order, duration_sec)
        self.r.sessions.update_session(user_id, session_id, {"planned_total_sec": today_total(
            self.r.sessions.list_steps(user_id, session_id))})
        return self.view(user_id, session_id)
