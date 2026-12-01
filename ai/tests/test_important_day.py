"""11/29: 기상 볼륨의 중요한 날 판단(서버 요청). 시간·반복은 코드로 거르고, 남은 일정만 AI가 내용을 본다. 모델 호출은 가짜로 바꾼다."""
from ai.live.inputs import CalendarEvent, NightInput, Persona, SettingsView
from ai.live.prompts.night import night_prompt
from ai.personalization.wake_volume import raise_announced
from ai.tasks.important_day import candidate_events, judge_important_day
from ai.tasks.llm import LLMError


class FakeLLM:
    def __init__(self, *answers):
        self.answers, self.users = list(answers), []

    def generate_json(self, system, user):
        self.users.append(user)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def ev(title, start, recurring=False, all_day=False):
    return CalendarEvent(title, start, "", all_day, recurring)


def test_code_filters_time_recurring_and_all_day():
    events = [ev("1교시 수업", "09:00", recurring=True), ev("점심 약속", "11:30"), ev("면접", "09:30"),
              ev("생일", "", all_day=True), ev("저녁 면접", "19:00"), ev("새벽 운동", "06:00"), ev("발표", "10:00")]
    assert candidate_events(events, "07:00") == [("09:30", "면접"), ("10:00", "발표")]   # 10:00은 알람 뒤 딱 3시간이라 포함          # 11:30은 알람 뒤 3시간 밖, 06:00은 알람 전
    assert candidate_events([{"title": "시험", "start": "08:00", "recurring": False}], "07:30") == [("08:00", "시험")]   # dict도 받는다


def test_no_candidate_means_false_without_calling_ai():
    llm = FakeLLM()
    r = judge_important_day([ev("1교시 수업", "09:00", recurring=True), ev("점심 약속", "11:30")], "07:00", llm)
    assert (r.important, r.status, r.used_ai, llm.users) == (False, "DONE", False, [])


def test_ai_picks_the_important_event():
    llm = FakeLLM({"important": True, "index": 1, "time": "", "reason": "면접은 놓치면 다시 잡기 어려움"})
    r = judge_important_day([ev("면접", "09:30"), ev("1교시 수업", "09:00", recurring=True)], "07:00", llm)
    assert (r.important, r.event, r.used_ai) == (True, "09:30 면접", True)
    assert "1교시" not in llm.users[0] and "09:30 면접" in llm.users[0]


def test_ai_says_not_important():
    r = judge_important_day([ev("카페 약속", "09:00")], "07:00", FakeLLM({"important": False, "index": None, "reason": "식사·카페 약속"}))
    assert (r.important, r.status) == (False, "DONE")


def test_failure_returns_none_so_server_falls_back():
    r = judge_important_day([ev("면접", "09:30")], "07:00", FakeLLM(LLMError("시간 초과")))
    assert (r.important, r.status) == (None, "FAILED")
    bad = judge_important_day([ev("면접", "09:30")], "07:00", FakeLLM({"important": True, "index": 5}, {"important": True, "index": 9}), retries=1)
    assert bad.status == "FAILED"
    assert judge_important_day([ev("면접", "09:30")], "07:00", None).status == "FAILED"
    assert judge_important_day([ev("면접", "09:30")], "", FakeLLM()).status == "FAILED"


def test_night_notes_are_judged_after_the_talk():
    llm = FakeLLM({"important": True, "index": 1, "time": "09:00", "reason": "면접"})
    r = judge_important_day([], "07:00", llm, night_notes=["내일 아침 9시 면접"])
    assert (r.important, r.event) == (True, "내일 아침 9시 면접") and "밤 대화 특이사항" in llm.users[0]
    late = judge_important_day([], "07:00", FakeLLM({"important": True, "index": 1, "time": "19:00"}), night_notes=["저녁 7시 면접"])
    assert late.important is False                                         # 알람 뒤 이른 시간이 아니면 기상과 상관없다


def test_night_notice_says_the_reason_and_keeps_level_numbers():
    s = SettingsView(wake_start_level=3, wake_raise_from=1, wake_raise_reason="09:30 면접")
    p = night_prompt(NightInput(persona=Persona("예준"), settings=s))
    assert "내일 아침 9시 30분 면접 일정이 있어서 알람 소리를 1단계 대신 3단계에서 시작할게요" in p
    assert raise_announced("내일 아침 9시 30분 면접 일정이 있어서 알람 소리를 1단계 대신 3단계에서 시작할게요.", 3)
    plain = night_prompt(NightInput(persona=Persona("예준"), settings=SettingsView(wake_start_level=3, wake_raise_from=1)))
    assert "일정이 있어서" not in plain and "이유를 설명하지 않는다" in plain
