"""Claude가 쓴 문구를 코드로 검사한다. 결과는 경고 목록(텔레그램 미리보기에 ⚠️로 표시)."""

import re

from newsbot.collect.rss import Article

LIMITS = {"cover_title": 22, "cover_sub": 30, "point_title": 14, "point_line": 35, "why_it_matters": 60, "caption_intro": 60,
          "reel_hook": 12, "reel_beat": 20, "reel_takeaway": 24,
          # v3 장면: 읽는 문장 4개가 합쳐 약 13초(1초에 6~7자) 안에 끝나야 한다
          "scene_say": 26, "scene_caption": 12,
          # 첫 장면 후킹 문구(2026-12-13): 1.2배속으로 1.5초 안팎에 읽히게 짧게, 자막은 아주 크게 띄우니 줄을 짧게
          "catch_say": 20, "catch_caption": 9}
SCENES = 4
_SEARCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 -]{2,39}")   # 영어 낱말(숫자·하이픈 허용: "4k city", "wi-fi router")
COPY_RUN = 20  # 공백 빼고 이만큼 똑같이 이어지면 베낀 것으로 본다

_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
# 한글로 풀어 쓴 큰 수("스무 시간", "수백 마리")는 숫자 대조를 빠져나간다(12-02 실제 대본: 코알라 '스무 시간') → 엄격 모드에서 다시 쓰게 한다.
# 열 미만("두 마리")은 원문의 two·three를 옮긴 자연스러운 말이라 그대로 둔다.
_UNITS = r"(?:시간|년|살|개|마리|배|미터|킬로미터|킬로그램|킬로|톤|분|초|종|번|명|가지)"
_NATIVE = r"(?:열|스무|스물|서른|마흔|쉰|예순|일흔|여든|아흔)(?:\s?(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉))?"   # 열두, 스물세
_SINO = (r"(?:(?:수|몇)[십백천만억]+"                                    # 수백, 몇백, 수십억
         r"|[일이삼사오육칠팔구][십백천만억]+[일이삼사오육칠팔구십백천만억]*"   # 이십, 삼천, 오십이
         r"|[십백천만억]{2,}[일이삼사오육칠팔구십백천만억]*"                  # 백만, 천만
         r"|백[일이삼사오육칠팔구]십?)")                                    # 백이십
_WORD_NUMBER_RE = re.compile(
    r"(?<![가-힣])(?:(?:" + _NATIVE + "|" + _SINO + r")(?:\s?여)?(?:\s?" + _UNITS + r"|\s도)"
    # 한 글자 수(백·천·만)는 띄어 쓴 경우만: '만개(활짝 핌)', '만년설', '백조'를 잘못 잡지 않게
    r"|(?:십|백|천|만|억)\s+" + _UNITS + ")")


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER_RE.findall(text)}


# 영어 원문(위키백과)은 작은 수를 낱말로 적는다("up to twenty hours") → 그 수를 아라비아 숫자로 써도 원문에 있는 것으로 본다
_ENGLISH_NUMBERS = {word: str(n) for n, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty".split())} | {"thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70",
                                            "eighty": "80", "ninety": "90", "hundred": "100", "thousand": "1000"}


def _spelled_numbers(text: str) -> set[str]:
    """one은 뺀다: 문서 첫머리에 늘 있는 'one of the largest' 때문에 지어낸 '1위'·'1마리'가 통과한다(검토 12-02).
    'two of the', 'three of its'처럼 뒤에 of가 오는 것도 수를 센 말이 아니라서 뺀다."""
    words = re.findall(r"\b([a-z]+)\b(?!\s+of\b)", text.lower())
    return {_ENGLISH_NUMBERS[w] for w in words if w in _ENGLISH_NUMBERS and w != "one"}


def unknown_numbers(written: str, source: Article) -> set[str]:
    """출력에 있는데 원문 제목·요약에는 없는 숫자."""
    original = f"{source.title} {source.summary}"
    return _numbers(written) - _numbers(original) - _spelled_numbers(original)


def longest_copy(written: str, source: Article) -> str:
    """출력과 원문 사이 가장 긴 공통 구간(공백 제외)."""
    a = re.sub(r"\s", "", written)
    b = re.sub(r"\s", "", f"{source.title}{source.summary}")
    best = ""
    prev = [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > len(best):
                    best = a[i - cur[j] : i]
        prev = cur
    return best


def _over(label: str, text: str, limit: int) -> str | None:
    return f"{label} {len(text)}자 (최대 {limit}자)" if len(text) > limit else None


def length_problems(draft, need_catch: bool = False) -> list[str]:
    found = [
        _over("표지 제목", draft.cover_title, LIMITS["cover_title"]),
        _over("표지 설명", draft.cover_sub, LIMITS["cover_sub"]),
        _over("한 줄 해석", draft.why_it_matters, LIMITS["why_it_matters"]),
        _over("캡션 첫 문장", draft.caption_intro, LIMITS["caption_intro"]),
    ]
    for n, point in enumerate(draft.points, start=1):
        found.append(_over(f"{n}번 소제목", point.title, LIMITS["point_title"]))
        if not 2 <= len(point.lines) <= 3:
            found.append(f"{n}번 카드가 {len(point.lines)}줄 (2~3줄이어야 함)")
        for k, line in enumerate(point.lines, start=1):
            found.append(_over(f"{n}번 카드 {k}줄", line, LIMITS["point_line"]))
    # 릴스 대본 문제는 다시 쓰게 하고, 두 번째에도 남으면 경고만 한다(릴스는 카드 문구로 대신 만든다)
    reel = getattr(draft, "reel", None)
    if reel is None:
        found.append("릴스 대본(reel)이 없음")
    else:
        if len(reel.hook) != 2:
            found.append(f"릴스 첫 화면이 {len(reel.hook)}줄 (2줄이어야 함)")
        if len(reel.beats) != 3:
            found.append(f"릴스 핵심이 {len(reel.beats)}줄 (3줄이어야 함)")
        for k, line in enumerate(reel.hook, start=1):
            found.append(_over(f"릴스 첫 화면 {k}줄", line, LIMITS["reel_hook"]))
        for k, line in enumerate(reel.beats, start=1):
            found.append(_over(f"릴스 핵심 {k}줄", line, LIMITS["reel_beat"]))
        found.append(_over("릴스 마무리", reel.takeaway, LIMITS["reel_takeaway"]))
        scenes = getattr(reel, "scenes", [])
        if len(scenes) != SCENES:
            found.append(f"릴스 장면(scenes)이 {len(scenes)}개 ({SCENES}개여야 함)")
        for n, scene in enumerate(scenes, start=1):
            found.append(_over(f"릴스 {n}번 장면 읽는 문장", scene.say, LIMITS["scene_say"]))
            if not 1 <= len(scene.caption) <= 2:
                found.append(f"릴스 {n}번 장면 자막이 {len(scene.caption)}줄 (1~2줄이어야 함)")
            for k, line in enumerate(scene.caption, start=1):
                found.append(_over(f"릴스 {n}번 장면 자막 {k}줄", line, LIMITS["scene_caption"]))
            if not _SEARCH_RE.fullmatch(scene.search.strip()):
                found.append(f"릴스 {n}번 장면 검색어는 영어 2~3단어여야 함: {scene.search!r}")
        catch = getattr(reel, "catch", None)
        if catch is None:
            if need_catch:
                found.append("릴스 첫 장면 후킹 문구(catch)가 없음")
        else:
            found.append(_over("릴스 후킹 문구 읽는 문장", catch.say, LIMITS["catch_say"]))
            if not 1 <= len(catch.caption) <= 2:
                found.append(f"릴스 후킹 문구 자막이 {len(catch.caption)}줄 (1~2줄이어야 함)")
            for k, line in enumerate(catch.caption, start=1):
                found.append(_over(f"릴스 후킹 문구 자막 {k}줄", line, LIMITS["catch_caption"]))
    return [p for p in found if p]


def draft_text(draft) -> str:
    parts = [draft.cover_title, draft.cover_sub, draft.why_it_matters]
    for point in draft.points:
        parts += [point.title, *point.lines]
    reel = getattr(draft, "reel", None)
    if reel is not None:
        parts += [*reel.hook, *reel.beats, reel.takeaway]
        for scene in getattr(reel, "scenes", []):
            parts += [scene.say, *scene.caption]
        catch = getattr(reel, "catch", None)
        if catch is not None:
            parts += [catch.say, *catch.caption]
    return " ".join(parts)


def check_draft(draft, source: Article, exclude_keywords: list[str], strict_numbers: bool = False,
                need_catch: bool = False) -> dict[str, list[str]]:
    """{'retry': 다시 쓰게 할 문제, 'warn': 사람이 확인할 경고, 'block': 다시 써도 남으면 올리지 않을 문제}

    strict_numbers(신기한 사실, 2026-12-02): 원문에 없는 숫자를 경고가 아니라 'block'으로 돌려준다."""
    retry = length_problems(draft, need_catch)
    warn: list[str] = []
    block: list[str] = []
    text = draft_text(draft)
    # 사실 모드: 인스타 캡션에 그대로 올라가는 첫 문장·해시태그도 숫자 검사에 넣는다(검토 12-02). 뉴스 모드는 예전 그대로
    checked = " ".join([text, draft.caption_intro, *getattr(draft, "hashtags", [])]) if strict_numbers else text
    copied = longest_copy(text, source)
    if len(copied) >= COPY_RUN:
        retry.append(f"원문을 {len(copied)}자 그대로 옮김: '{copied[:25]}…'")
    missing = unknown_numbers(checked, source)
    if missing:
        (block if strict_numbers else warn).append(f"원문에 없는 숫자: {', '.join(sorted(missing))}")
    if strict_numbers:
        spelled = sorted({m.group(0) for m in _WORD_NUMBER_RE.finditer(checked)})
        if spelled:
            block.append(f"한글로 풀어 쓴 수(설명의 숫자를 아라비아 숫자 그대로 쓰기): {', '.join(spelled)}")
    banned = [w for w in exclude_keywords if w in text]
    if banned:
        warn.append(f"제외 단어 포함: {', '.join(banned)}")
    return {"retry": retry, "warn": warn, "block": block}
