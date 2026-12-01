"""바로 끊으면 다시 걸기 모드 관리 (11/30 결정, 규칙은 domain/redial_rules).

- 아침 통화가 끝날 때마다 모드를 다시 본다: 켜기 대기(PENDING_ON) 또는 해제(OFF + 해제 안내 대기).
- 밤 굿나잇콜 토큰에 오늘 할 안내(ON/OFF)를 넣고, 통화를 저장할 때 AI가 실제로 말했는지 보고 확정한다.
  켜기는 안내가 확인된 뒤에만, 해제 안내는 그날 밤 + 다음 날 1번까지 시도한다.
실패해도 알람·대화는 이어진다(로그만 남긴다).
"""
import logging
from datetime import timedelta

from backend.clients.ai_gateway import AIGateway
from backend.core.timeutil import now_kst, to_kst, today_kst
from backend.domain import codes, redial_rules
from backend.domain.models import UserSetting
from backend.repositories.registry import Repositories

log = logging.getLogger(__name__)
LOOKBACK_DAYS = 30        # 최근 받은 세션을 찾을 기간


class RedialService:
    def __init__(self, repos: Repositories, ai: AIGateway, clock=now_kst):
        self.r, self.ai, self.clock = repos, ai, clock

    def update_mode(self, user_id: str) -> str | None:
        """통화가 끝난 뒤: 최근 받은 세션으로 모드를 다시 본다. 바꾼 모드(없으면 None)."""
        try:
            st = self.r.users.get_setting(user_id)
            if not st:
                return None
            today = today_kst(self.clock())
            sessions = self.r.sessions.recent_records(user_id, today - timedelta(days=LOOKBACK_DAYS), today).sessions
            mode = redial_rules.next_mode(st, sessions)
            if mode is None:
                return None
            self.r.users.save_setting(user_id, self._change(st, mode))
            return mode
        except Exception:
            log.exception("다시 걸기 모드 계산 실패 user=%s", user_id)
            return None

    def _change(self, st: UserSetting, mode: str) -> dict:
        if mode == "PENDING_ON":            # 켜는 시각은 안내를 확인한 때
            return {"redial_mode": "PENDING_ON"}
        values = {"redial_mode": "OFF", "redial_mode_changed_at": to_kst(self.clock())}
        if st.redial_enabled and st.redial_mode == "ON":
            values["redial_off_notice_tries"] = 0     # 스스로 좋아져서 끈 것만 안내한다(설정에서 끈 것은 안내 안 함)
        return values

    def tonight_notice(self, st: UserSetting) -> str:
        return redial_rules.notice(st)

    def after_night_talk(self, user_id: str, transcript: list[dict]) -> None:
        """굿나잇콜 저장 때: 안내를 실제로 말했으면 켜기 확정 / 해제 안내 끝. 못 했으면 켜기는 다음 굿나잇콜까지 대기,
        해제 안내는 한 번 더 시도한다."""
        try:
            st = self.r.users.get_setting(user_id)
            kind = redial_rules.notice(st) if st else ""
            if not kind:
                return
            ai_text = " ".join(str(t.get("text") or "") for t in transcript if t.get("role") != "user")
            said = self.ai.redial_notice_announced(ai_text, kind)
            if kind == "ON":
                if said:
                    self.r.users.save_setting(user_id, {"redial_mode": "ON", "redial_mode_changed_at": to_kst(self.clock())})
                return
            tries = (st.redial_off_notice_tries or 0) + 1
            done = said or tries >= codes.REDIAL_OFF_NOTICE_TRIES
            self.r.users.save_setting(user_id, {"redial_off_notice_tries": None if done else tries})
        except Exception:
            log.exception("다시 걸기 안내 확인 실패 user=%s", user_id)
