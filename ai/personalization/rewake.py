"""바로 끊으면 다시 걸기(11/30 팀 확정). AI 몫: 굿나잇콜 안내 문장 두 가지와 "실제로 안내했는지" 판정.

상태 계산(최근 받은 세션 5개 중 바로 끊음 2개 이상 → 켜기 대기, 3세션 연속 기상 확인 → 해제, 변경 뒤 3세션 잠금)과
5분 뒤 자동 연결은 서버·앱 몫이다. 바로 끊음 판정 함수는 tasks.transcript.answered_first_question.

- ON(켜짐 안내): 켜기 전에 미리 알린다. 서버가 NightInput.rewake_notice="ON"으로 넘기고, 통화 뒤 rewake_announced(AI 발화, "ON")가
  True일 때만 켠다(못 하면 다음 굿나잇콜까지 대기). 볼륨 상승 알림(wake_volume.raise_announced)과 같은 방식.
- OFF(해제 안내): 이미 끈 뒤 알린다(사용자에게 유리하므로 미리 묻지 않음). 못 하면 다음 굿나잇콜에서 한 번 더, 그래도 못 하면 넘어간다.
"""
import re

NOTICES = ("ON", "OFF")
SAY = {
    "ON": {"FORMAL": "참, 요즘 아침에 전화를 받자마자 끊으신 날이 있어서요. 내일부터는 바로 끊으면 5분 뒤에 한 번 더 전화할게요. 원하지 않으시면 설정에서 끌 수 있어요.",
           "CASUAL": "참, 요즘 아침에 전화 받자마자 끊은 날이 있었지. 내일부터는 바로 끊으면 5분 뒤에 한 번 더 전화할게. 싫으면 설정에서 끌 수 있어."},
    "OFF": {"FORMAL": "참, 요즘 아침에 잘 일어나셔서, 바로 끊으면 다시 걸던 건 이제 껐어요.",
            "CASUAL": "참, 요즘 아침에 잘 일어나서 바로 끊으면 다시 걸던 건 이제 껐어."},
}

_AGAIN = re.compile(r"(다시|한 번 더|한번 더)\s*(전화|걸|거)")       # 걸게요·걸리는·거는
_OFF = re.compile(r"(껐|껏|꺼\s*(두|뒀|놓|놨|드|져|진)|끌게|끕니다|안 할게|안 걸|하지 않|그만)")   # 껐어요·꺼 두었어요·꺼져 있어요


def rewake_announced(ai_text: str, notice: str) -> bool:
    """밤 대화에서 AI가 다시 걸기 모드를 실제로 안내했는지(AI 발화만 이어 붙인 글). 서버가 상태를 바꾸기 전에 부른다.
    ON: "다시/한 번 더 + 전화/걸"과 "5분"(오 분·다섯 분)이 함께 있어야 한다. OFF: "다시 + 전화/걸"과 끈다는 말(껐·그만 등)이 함께 있어야 한다."""
    text = str(ai_text or "")
    if notice == "ON":
        return bool(_AGAIN.search(text) and re.search(r"(5|오|다섯)\s*분", text))     # 말로 읽으면 "오 분"으로 받아써진다
    if notice == "OFF":
        return bool(_AGAIN.search(text) and _OFF.search(text))
    return False


def rewake_notice_block(inp) -> str:
    """굿나잇콜 지시문 블록. rewake_notice가 ON/OFF가 아니면 빈 문자열."""
    notice = getattr(inp, "rewake_notice", "") or ""
    if notice not in NOTICES:
        return ""
    tone = "CASUAL" if getattr(inp.persona, "tone", "") == "CASUAL" else "FORMAL"
    say = SAY[notice][tone]
    what = ("내일부터 '바로 끊으면 다시 걸기'가 켜진다. 사용자가 아침 전화를 받자마자(첫 질문에 답하기 전에) 끊는 날이 잦아서, 바로 끊으면 5분 뒤 한 번 다시 전화한다"
            if notice == "ON" else "'바로 끊으면 다시 걸기'를 이미 껐다. 요즘 아침에 잘 일어나서다")
    return ("[다시 걸기 안내]\n"
            f"- {what}. 마무리하기 전에 반드시 한 번 알린다.\n"
            f"- 내일 이야기(목표·특이사항)에 대한 사용자의 답을 들은 뒤, 마무리 인사(작별 인사나 '내일의 나에게 남길 한마디' 녹음 안내)를 하는 그 응답의 맨 앞에 이 안내를 한 번만 말한다. "
            f"이 안내를 빼고 마무리 인사나 녹음 안내를 하지 않는다. 예) \"{say}\" "
            "탓하거나 설득하지 않고, 사용자의 답을 따로 기다리지 않는다. 내일 알람 볼륨 안내가 있으면 그 안내와 답을 먼저 마친 뒤에 한다.")
