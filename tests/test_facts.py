"""'신기한 사실' 릴스 시험(2026-12-02): 위키백과 수집기, 전용 대본 틀, 엄격한 숫자 검사, 릴스만 게시."""

import json
import random
from datetime import datetime, timedelta, timezone

import pytest

from newsbot.collect import wiki
from newsbot.collect.rss import Article, collect, record_used
from newsbot.config import load_account
from newsbot.design import reels_v3
from newsbot.storage import drafts
from newsbot.write.checks import check_draft, unknown_numbers
from newsbot.write.llm import WriteError, build_prompt, write_post
from test_publish import FakeIG, FakeTG, make_record, run
from test_write import FakeClient, make

NOW = datetime(2026, 12, 2, 3, 0, tzinfo=timezone.utc)
LONG = "Otters are carnivorous mammals. " + "They can stay under water for 8 minutes and weigh up to 45 kg. " * 6


@pytest.fixture
def account():
    return load_account("fun_facts")


def fake_wiki(texts: dict, renamed: dict | None = None):
    """요청한 문서 제목마다 준비한 첫머리 글을 돌려주는 가짜 위키백과. renamed = {요청 제목: 실제 제목}"""
    renamed = renamed or {}
    asked = []

    def fetch(url):
        from urllib.parse import parse_qs, urlsplit

        titles = parse_qs(urlsplit(url).query)["titles"][0].split("|")
        asked.append(titles)
        return {"query": {
            "redirects": [{"from": t, "to": renamed[t]} for t in titles if t in renamed],
            "pages": [{"title": renamed.get(t, t), "extract": texts.get(t, LONG)} for t in titles],
        }}
    fetch.asked = asked
    return fetch


def test_topic_list_is_well_formed():
    topics = wiki.load_topics()
    assert len(topics) >= 90
    assert len({t.name for t in topics}) == len(topics) and len({t.page for t in topics}) == len(topics)
    assert {t.category for t in topics} == {"동물", "자연"}
    assert all(t.search == t.search.lower() and t.search.replace(" ", "").isalpha() for t in topics)


def test_bad_topic_line_is_reported(tmp_path):
    path = tmp_path / "t.tsv"
    path.write_text("# 설명\n수달\tOtter\totter\n", encoding="utf-8")
    with pytest.raises(ValueError, match="4칸"):
        wiki.load_topics(path)


def test_extracts_come_back_under_the_asked_title():
    fetch = fake_wiki({"Orca": "Killer whale text"}, renamed={"Orca": "Killer whale"})
    assert wiki.fetch_extracts(["Orca", "Otter"], fetch) == {"Orca": "Killer whale text", "Otter": " ".join(LONG.split())}


def test_extracts_are_asked_twenty_at_a_time():
    fetch = fake_wiki({})
    pages = [f"P{n}" for n in range(45)]
    assert len(wiki.fetch_extracts(pages, fetch)) == 45
    assert [len(batch) for batch in fetch.asked] == [20, 20, 5]


def test_collect_facts_gives_candidates_with_search_hint(account, tmp_path):
    result = wiki.collect_facts(account, tmp_path / "h.json", NOW, fake_wiki({}), random.Random(1))
    assert len(result.candidates) == account.collect.facts_per_run == 12
    first = result.candidates[0]
    topic = next(t for t in wiki.load_topics() if t.name == first.title)
    assert first.source == "위키백과" and first.hint == topic.search and first.category == topic.category
    assert first.link == wiki.page_url(topic.page) and first.summary.startswith("Otters are")
    assert len(first.summary) <= wiki.EXTRACT_MAX_CHARS


def test_used_topics_are_not_offered_again_for_a_year(account, tmp_path):
    history = tmp_path / "h.json"
    topics = wiki.load_topics()
    used = [Article("위키백과", t.name, "", wiki.page_url(t.page), NOW) for t in topics[:-5]]
    record_used(history, used, NOW - timedelta(days=200), days=account.collect.history_days)
    result = wiki.collect_facts(account, history, NOW, fake_wiki({}), random.Random(1))
    assert {a.title for a in result.candidates} == {t.name for t in topics[-5:]}
    assert result.used_before == len(topics) - 5
    # 뉴스 기본값(3일)이었다면 200일 전 기록은 사라져 같은 동물이 또 나온다
    record_used(history, [], NOW)
    assert json.loads(history.read_text(encoding="utf-8"))["items"] == []


def test_short_or_missing_pages_are_left_out(account, tmp_path):
    names = {t.page: t.name for t in wiki.load_topics()}
    result = wiki.collect_facts(account, tmp_path / "h.json", NOW,
                                fake_wiki({page: "Too short." for page in list(names)[:60]}), random.Random(3))
    assert result.candidates and all(len(a.summary) >= wiki.MIN_EXTRACT_CHARS for a in result.candidates)
    assert len(result.candidates) + len(result.excluded) == 12 and result.excluded[0][1] == "문서가 너무 짧음"


def test_wikipedia_down_means_no_candidates_not_a_crash(account, tmp_path):
    def down(url):
        raise OSError("down")
    result = wiki.collect_facts(account, tmp_path / "h.json", NOW, down)
    assert result.candidates == [] and result.failed_feeds == ["위키백과"]


def test_collect_uses_wikipedia_only_when_configured(account, tmp_path, monkeypatch):
    monkeypatch.setattr(wiki, "fetch_json", fake_wiki({}))
    assert collect(account, tmp_path / "h.json", NOW).candidates[0].source == "위키백과"
    news = load_account("today_news")
    assert news.collect.source == "rss" and news.publish.carousel is True and news.collect.history_days == 3


def test_prompt_is_the_fact_template_with_search_hints(account):
    candidates = [Article("위키백과", "수달", LONG, "https://en.wikipedia.org/wiki/Otter", NOW, hint="otter", category="동물")]
    prompt = build_prompt(account, candidates, avoid=["문어"])
    assert "[1] (위키백과) 수달\n    분야: 동물 / 영상 검색어: otter\n    요약: Otters are" in prompt
    assert "후보 설명에 적힌 사실만" in prompt and "{" not in prompt
    assert "뉴스 후보" not in prompt and "지금 할 일 1개" not in prompt   # 뉴스용 틀·돈 기준이 섞이지 않는다
    assert "- 문어\n" in prompt and "이미 다뤘으니 고르지 마세요" in prompt
    news_prompt = build_prompt(load_account("today_news"), candidates)
    assert "후보 설명에 적힌 사실만" not in news_prompt


FACT_REEL = {"hook": ["수달은 물속에서", "8분을 버텨요"], "beats": ["수달은 잠수 선수", "물속에서 8분", "몸무게는 45kg까지"],
             "takeaway": "수달은 8분 잠수해요",
             "scenes": [
                 {"say": "수달은 물속에서 8분을 버텨요.", "caption": ["수달은 물속에서", "8분"], "search": "otter"},
                 {"say": "숨을 참고 먹이를 찾아요.", "caption": ["숨 참고 사냥"], "search": "otter swimming"},
                 {"say": "몸무게는 45kg까지 나가요.", "caption": ["몸무게 45kg"], "search": "otter water"},
                 {"say": "귀여운 얼굴의 잠수 선수예요.", "caption": ["잠수 선수"], "search": "otter close"},
             ]}


def fact_draft(reel=FACT_REEL, **kwargs):
    return make(cover_title="수달은 8분 동안 잠수해요", category="동물", why="수달은 잠수를 아주 잘해요", reel=reel,
                points=[{"title": "얼마나 잠수하나", "lines": ["수달은 물속에서 8분을 버텨요", "숨을 참고 먹이를 찾아요"]},
                        {"title": "얼마나 큰가", "lines": ["몸무게는 45kg까지 나가요", "몸은 길고 날씬해요"]}], **kwargs)


SOURCE = Article("위키백과", "수달", LONG, "https://en.wikipedia.org/wiki/Otter", NOW, hint="otter", category="동물")


def test_number_not_in_the_description_blocks_only_in_strict_mode():
    wrong = fact_draft(reel={**FACT_REEL, "takeaway": "수달은 20분 잠수해요"})
    assert check_draft(fact_draft(), SOURCE, [], strict_numbers=True)["block"] == []
    assert check_draft(wrong, SOURCE, [], strict_numbers=True)["block"] == ["원문에 없는 숫자: 20"]
    loose = check_draft(wrong, SOURCE, [])
    assert loose["block"] == [] and loose["warn"] == ["원문에 없는 숫자: 20"]


def test_numbers_spelled_in_korean_are_caught_in_strict_mode():
    """12-02 실제 대본: '하루에 최대 스무 시간을 자요'가 숫자 대조를 빠져나갔다."""
    spelled = fact_draft(reel={**FACT_REEL, "takeaway": "하루 스무 시간을 자요"})
    assert check_draft(spelled, SOURCE, [], strict_numbers=True)["block"] == [
        "한글로 풀어 쓴 수(설명의 숫자를 아라비아 숫자 그대로 쓰기): 스무 시간"]
    assert check_draft(spelled, SOURCE, [])["block"] == []
    small = fact_draft(reel={**FACT_REEL, "takeaway": "수달 두 마리가 천천히 놀아요"})   # 열 미만·'천천히'는 그대로
    assert check_draft(small, SOURCE, [], strict_numbers=True)["block"] == []
    many = fact_draft(reel={**FACT_REEL, "takeaway": "수백 마리가 모여 살아요"})
    assert "수백 마리" in check_draft(many, SOURCE, [], strict_numbers=True)["block"][0]


def test_numbers_spelled_out_in_the_english_source_count_as_present():
    """12-02 샘플: 원문이 'up to twenty hours'라서 '20시간'을 못 쓰고 숫자 없는 밋밋한 대본이 됐다."""
    koala = Article("위키백과", "코알라", "Koalas sleep up to twenty hours a day and live 13 to 18 years.", "https://w/k", NOW)
    assert unknown_numbers("코알라는 하루 20시간을 자고 13년에서 18년을 살아요", koala) == set()
    assert unknown_numbers("코알라는 하루 22시간을 자요", koala) == {"22"}


@pytest.mark.parametrize("phrase", ["열두 시간", "스물세 마리", "수백만 마리", "백만 년", "수십억 개", "이십 년", "오십 미터",
                                    "백이십 년", "몇백 마리", "천 마리", "서른여 종"])
def test_spelled_numbers_caught(phrase):
    draft = fact_draft(reel={**FACT_REEL, "takeaway": f"수달은 {phrase} 정도예요"})
    assert phrase in check_draft(draft, SOURCE, [], strict_numbers=True)["block"][0]


@pytest.mark.parametrize("phrase", ["일본 열도에 살아요", "천천히 헤엄쳐요", "벚꽃이 만개해요", "만년설이 덮여요", "백조처럼 떠요",
                                    "두 마리가 놀아요", "열대 바다에 살아요", "이 분야의 선수예요"])
def test_ordinary_words_are_not_mistaken_for_numbers(phrase):
    draft = fact_draft(reel={**FACT_REEL, "takeaway": phrase})
    assert check_draft(draft, SOURCE, [], strict_numbers=True)["block"] == []


def test_one_of_the_does_not_license_the_number_one():
    source = Article("위키백과", "기린", "It is one of the tallest animals; two of its relatives are extinct. It has two horns.", "u", NOW)
    assert unknown_numbers("기린은 키가 1위예요", source) == {"1"}
    assert unknown_numbers("기린은 뿔이 2개예요", source) == set()
    only_of = Article("위키백과", "기린", "It is one of the tallest; two of its relatives are extinct.", "u", NOW)
    assert unknown_numbers("기린은 뿔이 2개예요", only_of) == {"2"}


def test_caption_text_is_number_checked_only_in_strict_mode():
    draft = fact_draft()
    draft.caption_intro = "수달이 시속 100km로 헤엄친다고요?"
    draft.hashtags = ["수달", "99종"]
    assert check_draft(draft, SOURCE, [], strict_numbers=True)["block"] == ["원문에 없는 숫자: 100, 99"]
    assert check_draft(draft, SOURCE, []) == {"retry": [], "warn": [], "block": []}   # 뉴스 모드는 예전처럼 캡션을 보지 않는다


def test_fact_with_made_up_number_is_rewritten_then_refused(account, tmp_path):
    wrong = fact_draft(reel={**FACT_REEL, "takeaway": "수달은 20분 잠수해요"})
    fixed = write_post(account, [SOURCE], tmp_path / "c.json", client=FakeClient([wrong, fact_draft()]), now=NOW)
    assert fixed.attempts == 2 and fixed.warnings == []
    assert fixed.draft["focus"] == "fun_fact" and fixed.draft["clip_hint"] == "otter"
    with pytest.raises(WriteError, match="설명에 없는 숫자"):
        write_post(account, [SOURCE], tmp_path / "c.json", client=FakeClient([wrong, wrong]), now=NOW)


def test_scene_clip_falls_back_to_the_topic_itself(account, monkeypatch):
    def hit(clip_id, tags):
        return {"id": clip_id, "tags": tags, "duration": 20, "pageURL": "",
                "videos": {"medium": {"url": f"https://v/{clip_id}.mp4", "width": 1280, "height": 720, "thumbnail": ""}}}
    asked = []

    def search(query, key):
        asked.append(query)
        return {"otter eating": [hit(1, "fish, river")], "otter": [hit(2, "otter, animal")]}.get(query, [])
    monkeypatch.setattr(reels_v3, "search_clips", search)
    clip, doubt = reels_v3.find_clip("otter eating", "동물", "k", 3.0, set(), wide="otter")
    assert asked == ["otter eating", "otter"] and clip["id"] == 2 and "otter" in doubt
    assert reels_v3.FALLBACK_SEARCH["동물"] == "wild animals"


@pytest.fixture
def reels_only():
    """초안 도우미(make_record)가 today_news 폴더에 만들므로, 뉴스 설정에서 '릴스만'만 켠다."""
    news = load_account("today_news")
    return news.model_copy(update={"publish": news.publish.model_copy(update={"carousel": False})})


def test_reels_only_skips_the_carousel_and_records_the_topic(reels_only, tmp_path):
    account = reels_only
    draft_id = make_record(tmp_path, "approved", reel=True)
    ig, tg, uploads = FakeIG(), FakeTG(), []
    outcomes = run(account, tmp_path, ig, tg, uploads)
    assert [(o.status, o.reel_status) for o in outcomes] == [("published", "published")]
    assert [call[0] for call in ig.calls if call[0] in ("carousel", "item", "reel")] == ["reel"]
    assert uploads == [("drafts/today_news/2026-11-04/2130", ["reel.mp4", "reel_cover.jpg"])]
    record = drafts.load(tmp_path, draft_id)
    assert record["status"] == "published" and record["reel"]["status"] == "published" and "media_urls" not in record
    texts = [params["text"] for method, params in tg.sent if method == "sendMessage"]
    assert len(texts) == 1 and texts[0].startswith("🎬 릴스가 올라갔어요! 제목")
    assert json.loads((tmp_path / "history.json").read_text(encoding="utf-8"))["items"][0]["title"] == "원문 제목"
    assert run(account, tmp_path, FakeIG(), FakeTG(), []) == []   # 두 번째 실행은 아무것도 안 함


def test_reels_only_failure_is_reported_and_can_be_retried(reels_only, tmp_path):
    account = reels_only
    draft_id = make_record(tmp_path, "approved", reel=True)
    tg = FakeTG()
    outcomes = run(account, tmp_path, FakeIG(fail_reel=True), tg, [])
    assert [(o.status, o.reel_status) for o in outcomes] == [("published", "failed")]
    assert "릴스를 올리지 못했어요" in tg.sent[-1][1]["text"] and "카드뉴스는 올라감" not in tg.sent[-1][1]["text"]
    retried = run(account, tmp_path, FakeIG(), FakeTG(), [], only_id=draft_id)
    assert [(o.status, o.reel_status) for o in retried] == [("published", "published")]


def test_follow_caption_matches_focus():
    assert reels_v3.follow_caption({"focus": "fun_fact"})[1] == "매일 신기한 사실 받기"
    assert reels_v3.follow_caption({"focus": "money_action"}) == reels_v3.FOLLOW_CAPTION
    assert reels_v3.follow_caption({}) == reels_v3.FOLLOW_CAPTION
