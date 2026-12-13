"""경제·금융 소식 릴스 (2026-12-13 훈 결정).

- 고르는 기준: prompts/focus_finance_benefit.md (금리·예적금·대출·세금·환급·지원금·카드 혜택·연말정산)
- 첫 장면: '놓치면 안 되는 혜택·정보' 후킹 문구(reel.catch)를 크게 띄우고 목소리가 먼저 읽는다
- 약 1.4배속(12-13 샘플 보고 1.2 → 1.4): 목소리 +61%, 배경 영상 1.4배, 문장 앞뒤 빈 소리 자르기(tighten)
"""

import shutil
import subprocess

import pytest
from PIL import Image

from newsbot import config
from newsbot.design import reels, reels_v3
from newsbot.write.checks import check_draft
from newsbot.write.llm import LLMDraft, build_prompt, write_post
from test_cards import make_draft
from test_reels_v3 import REEL, SCENES, ffmpeg
from test_write import CANDIDATES, GOOD_REEL, NOW, FakeClient, make

CATCH = {"say": "이거 모르면 손해예요.", "caption": ["모르면 손해", "이번 달 혜택"]}


@pytest.fixture
def finance():
    return config.load_account("today_news")   # conftest가 뉴스 모드로 덮어쓰지 않은 실제 설정


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    """가짜 재료: 세로 영상 8초, 1초짜리 소리, 앞뒤에 0.5초씩 빈 소리가 붙은 1초짜리 소리."""
    folder = tmp_path_factory.mktemp("finmedia")
    clip, voice, padded = folder / "clip.mp4", folder / "voice.mp3", folder / "padded.wav"
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=720x1280:rate=24:duration=8", "-pix_fmt", "yuv420p", str(clip))
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=1", str(voice))
    ffmpeg("-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-f", "lavfi", "-i", "sine=frequency=440:duration=1:sample_rate=48000",
           "-filter_complex", "[0:a]atrim=0:0.5[s1];[0:a]atrim=0:0.5[s2];[s1][1:a][s2]concat=n=3:v=0:a=1[a]",
           "-map", "[a]", str(padded))
    return clip, voice, padded


@pytest.fixture
def fakes(monkeypatch, media):
    clip, voice, _ = media
    calls = {"speak": [], "search": [], "segments": []}

    def speak(text, voice_name, rate, out):
        calls["speak"].append((text, rate))
        shutil.copy(voice, out)
        return out

    def search(query, key):
        calls["search"].append(query)
        return [{"id": 500 + n + 10 * len(calls["search"]), "duration": 8, "tags": query,
                 "videos": {"medium": {"url": f"https://cdn.pixabay.com/video/{n}.mp4", "width": 720, "height": 1280}}}
                for n in range(6)]

    real_segment = reels_v3.make_segment

    def segment(clip_path, start, seconds, caption, out, size, fps, speed=1.0):
        calls["segments"].append((out.name, round(start, 2), round(seconds, 2), speed))
        return real_segment(clip_path, start, seconds, caption, out, size, fps, speed)

    monkeypatch.setattr(reels_v3, "speak", speak)
    monkeypatch.setattr(reels_v3, "search_clips", search)
    monkeypatch.setattr(reels_v3, "download", lambda url, dest: shutil.copy(clip, dest) and dest)
    monkeypatch.setattr(reels_v3, "pick_by_eye", lambda *args, **kwargs: None)
    monkeypatch.setattr(reels_v3, "make_segment", segment)
    return calls


# ---------- 설정·대본 규칙 ----------

def test_finance_prompt_has_benefit_rules_and_catch(finance):
    prompt = build_prompt(finance, CANDIDATES)
    assert "{" not in prompt and prompt.count("## 뉴스 후보") == 1
    assert prompt.index("놓치면 안 되는 경제·금융 혜택 소식") < prompt.index("## 뉴스 후보")
    assert "연말정산" in prompt and "예금·적금 금리" in prompt and "주가·코인·환율 시세" in prompt
    assert "reel.catch (꼭 씁니다)" in prompt and "- catch:" in prompt
    assert "지금 할 일 1개" not in prompt   # 11-19 money_action 틀이 섞이지 않는다


def test_catch_is_required_only_in_finance_mode():
    no_catch = make()
    assert any("후킹 문구(catch)가 없음" in p for p in check_draft(no_catch, CANDIDATES[0], [], need_catch=True)["retry"])
    assert not any("catch" in p for p in check_draft(no_catch, CANDIDATES[0], [])["retry"])
    good = make(reel={**GOOD_REEL, "catch": CATCH})
    assert check_draft(good, CANDIDATES[0], [], need_catch=True)["retry"] == []
    long = make(reel={**GOOD_REEL, "catch": {"say": "가" * 21, "caption": ["가" * 10, "나", "다"]}})
    problems = check_draft(long, CANDIDATES[0], [], need_catch=True)["retry"]
    assert any("후킹 문구 읽는 문장" in p for p in problems) and any("자막이 3줄" in p for p in problems)
    assert any("후킹 문구 자막 1줄" in p for p in problems)


def test_catch_numbers_are_checked_against_the_article():
    invented = make(reel={**GOOD_REEL, "catch": {"say": "13만 원 돌려받아요.", "caption": ["13만 원 환급"]}})
    assert any("13" in w for w in check_draft(invented, CANDIDATES[0], [])["warn"])


def test_broken_catch_is_dropped_but_reel_kept():
    draft = LLMDraft.model_validate({**make().model_dump(), "reel": {**GOOD_REEL, "catch": {"say": 3}}})
    assert draft.reel is not None and draft.reel.catch is None and len(draft.reel.scenes) == 4


def test_write_post_in_finance_mode_retries_without_catch_and_keeps_it(finance, tmp_path):
    with_catch = make(category="금융", reel={**GOOD_REEL, "catch": CATCH})
    client = FakeClient([make(category="금융"), with_catch])
    result = write_post(finance, CANDIDATES, tmp_path / "c.json", client=client, now=NOW)
    assert result.attempts == 2 and "후킹 문구(catch)가 없음" in client.calls[1]["messages"][-1]["content"]
    assert result.draft["reel"]["catch"] == CATCH and result.draft["focus"] == "finance_benefit"


# ---------- 영상 ----------

def test_tighten_cuts_silence_so_lines_follow_at_once(media, tmp_path):
    _, _, padded = media
    assert reels_v3.media_seconds(padded) == pytest.approx(2.0, abs=0.05)
    tight = reels_v3.tighten(padded, tmp_path / "tight.wav")
    assert reels_v3.media_seconds(tight) == pytest.approx(1.0 + reels_v3.VOICE_GAP, abs=0.06)


def test_catch_of_needs_words_and_caption():
    assert reels_v3.catch_of({"reel": {**REEL, "catch": CATCH}}) == CATCH
    assert reels_v3.catch_of({"reel": REEL}) is None
    assert reels_v3.catch_of({"reel": {**REEL, "catch": {"say": "", "caption": ["모르면 손해"]}}}) is None
    assert reels_v3.catch_of({"reel": {**REEL, "catch": {"say": "놓치지 마세요.", "caption": [" "]}}}) is None


def test_catch_caption_is_bigger_than_normal_caption(finance):
    normal = reels_v3.caption_image(["모르면 손해"], finance, "")
    big = reels_v3.caption_image(["모르면 손해"], finance, "", big=True)
    box_normal = normal.crop((0, 700, 1080, 1300)).getbbox()
    box_big = big.crop((0, 700, 1080, 1300)).getbbox()
    assert (box_big[2] - box_big[0]) > (box_normal[2] - box_normal[0]) * 1.3
    rgb = big.convert("RGB")
    accent = tuple(int(finance.design.colors.accent[i:i + 2], 16) for i in (1, 3, 5))
    assert any(rgb.getpixel((x, 980)) == accent for x in range(100, 980)), "후킹 문구는 강조색"


def test_follow_caption_for_finance():
    assert reels_v3.follow_caption({"focus": "finance_benefit"}) == ["팔로우하고", "돈 되는 소식 받기"]


def test_finance_reel_reads_catch_first_and_runs_at_1_2x(finance, fakes, monkeypatch, tmp_path):
    monkeypatch.setenv("PIXABAY_API_KEY", "test-key")
    draft = {**make_draft(), "focus": "finance_benefit", "reel": {**REEL, "catch": CATCH}}
    result = reels.render_reel(draft, finance, [], tmp_path)
    assert result.style == "v3" and result.warnings == []
    assert [text for text, _ in fakes["speak"]] == [CATCH["say"]] + [s["say"] for s in SCENES]   # 후킹 문구를 먼저 읽는다
    assert all(rate == finance.reels.voice_rate for _, rate in fakes["speak"])
    voice = 1.0 + reels_v3.VOICE_GAP
    speed = finance.reels.speed
    end_hold = reels_v3.END_HOLD / speed
    assert result.seconds == pytest.approx(5 * voice + end_hold, abs=0.05)
    assert abs(reels_v3.media_seconds(result.video) - result.seconds) < 0.2
    names = [name for name, *_ in fakes["segments"]]
    assert names == ["seg_catch.mp4", "seg0.mp4", "seg1.mp4", "seg2.mp4", "seg3.mp4", "seg_follow.mp4"]
    assert all(s == speed for *_, s in fakes["segments"])
    catch_seg, first = fakes["segments"][0], fakes["segments"][1]
    assert first[1] == pytest.approx(catch_seg[1] + catch_seg[2] * speed, abs=0.02), "장면 ①은 후킹 장면 영상을 이어서"
    assert fakes["segments"][-1][2] == pytest.approx(end_hold, abs=0.01)
    assert len(result.clips) == 4, "후킹 문구는 장면 ①의 영상을 같이 써서 고른 영상 수는 그대로"
    with Image.open(result.cover) as im:
        assert im.size == (1080, 1920)
    info = subprocess.run([reels.ffmpeg_exe(), "-i", str(result.video)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stderr
    assert "1080x1920" in info and "30 fps" in info and "aac" in info


def test_saved_clips_still_match_when_catch_is_added(finance, fakes, monkeypatch, tmp_path):
    """게시 때 다시 만들 때 기록해 둔 영상 4개를 그대로 쓴다(후킹 문구가 있어도 장면 수 = 영상 수)."""
    monkeypatch.delenv("PIXABAY_API_KEY", raising=False)
    saved = [{"id": n, "url": f"https://cdn.pixabay.com/video/saved{n}.mp4", "page": "", "start": 0.5} for n in range(4)]
    result = reels.render_reel({**make_draft(), "reel": {**REEL, "catch": CATCH}}, finance, [], tmp_path, clips=saved)
    assert result.style == "v3" and result.clips == saved and fakes["search"] == []


def test_make_segment_at_1_2x_keeps_the_requested_length(finance, media, tmp_path):
    """진짜 ffmpeg로: 1.2배로 빨리 돌려도 결과 길이는 요청한 초와 같다(원본 끝을 넘으면 이어 붙여 돈다)."""
    clip, _, _ = media
    caption = tmp_path / "cap.png"
    reels_v3.caption_image(["모르면 손해"], finance, "").save(caption)
    for start, seconds in ((0.5, 2.0), (7.0, 1.5)):
        out = tmp_path / f"seg_{start}.mp4"
        reels_v3.make_segment(clip, start, seconds, caption, out, (1080, 1920), 30, 1.2)
        assert reels_v3.media_seconds(out) == pytest.approx(seconds, abs=0.05)
