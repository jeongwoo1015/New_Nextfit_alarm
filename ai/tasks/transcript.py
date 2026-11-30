"""RS_NIGHT_RAW.TRANSCRIPT([{role, text, at}])를 AI에 넘길 글자로 바꾼다. 아침 브리핑 통화의 대답 판정(11/30)도 여기 있다."""
import json
import re

USER_ROLES = {"user", "human", "사용자"}
AI_ROLES = {"assistant", "model", "ai", "bot"}   # 정의서에 role 값이 정해져 있지 않아 흔한 이름을 모두 받는다
MAX_CHARS = 12000


def normalize(transcript) -> list[tuple[str, str]]:
    """[(화자, 글자)] 목록. 화자는 '사용자'/'AI'. 빈 글자와 알 수 없는 형식은 버린다. JSON 문자열도 받는다."""
    if isinstance(transcript, str):
        try:
            transcript = json.loads(transcript)
        except json.JSONDecodeError:
            return []
    out = []
    for turn in transcript or []:
        if not isinstance(turn, dict):
            continue
        text = str(turn.get("text") or "").strip()
        if not text:
            continue
        role = str(turn.get("role") or "").strip().lower()
        out.append(("사용자" if role in USER_ROLES else "AI", text))
    return out


def has_user_speech(turns: list[tuple[str, str]]) -> bool:
    return any(who == "사용자" for who, _ in turns)


def to_text(turns: list[tuple[str, str]]) -> str:
    """너무 길면 앞부분을 버리고 뒷부분을 남긴다 (마무리에 동의 내용이 나오기 때문)."""
    text = "\n".join(f"{who}: {t}" for who, t in turns)
    return text[-MAX_CHARS:]


# ---------------- 브리핑 통화 대답 판정(11/30, 서버가 부른다) ----------------
_SPOKEN = re.compile(r"[가-힣ㄱ-ㅎㅏ-ㅣA-Za-z0-9]")


def _answers(transcript) -> int:
    """넥스티 첫 발화 뒤의 사용자 대답 수. 글자(한글·영문·숫자)가 한 자 이상인 발화를 대답으로 보고("네", "응"도 대답),
    AI 발화 사이에 이어진 사용자 발화 여러 줄은 대답 한 번으로 센다(받아쓰기가 한 대답을 나눠 보내도 한 번)."""
    count, ai_spoke, in_answer = 0, False, False
    for who, text in normalize(transcript):
        if who != "사용자":
            ai_spoke, in_answer = True, False
        elif ai_spoke and _SPOKEN.search(text) and not in_answer:
            count, in_answer = count + 1, True
    return count


def answered_first_question(transcript) -> bool:
    """첫 질문에 대답했나(바로 끊음 판정). 넥스티 첫 발화 뒤에 사용자 발화가 하나라도 있으면 True.
    transcript는 브리핑 통화 하나(앱이 보낸 [{role, text, at}] 또는 JSON 문자열). 비어 있으면 False지만,
    기록이 아예 안 온 세션은 바로 끊음으로 치지 않는다(11/30 결정) — 그 구분은 서버가 한다."""
    return _answers(transcript) > 0


def answer_count(*transcripts) -> int:
    """브리핑 통화에서 사용자가 대답한 횟수(준수 확인 reward.length_compliant의 입력). 코칭·포춘 통화는 넣지 않는다.
    다시 건 통화가 있으면 두 브리핑 통화를 함께 넘긴다(합한다)."""
    return sum(_answers(t) for t in transcripts)
