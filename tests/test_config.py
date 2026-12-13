import copy

import pytest
import yaml
from pydantic import ValidationError

from newsbot.config import ACCOUNTS_DIR, AccountConfig, load_account


@pytest.fixture
def raw():
    return yaml.safe_load((ACCOUNTS_DIR / "today_news.yaml").read_text(encoding="utf-8"))


def test_today_news_loads():
    account = load_account("today_news")
    assert account.account_key == "today_news"
    assert account.slots == ["07:30", "18:00"]   # 2026-11-11: 출근·퇴근 2번
    assert account.design.card_size == (1080, 1350)


def test_missing_account_file():
    with pytest.raises(FileNotFoundError):
        load_account("no_such_account")


@pytest.mark.parametrize(
    "change",
    [
        lambda c: c["caption"].update(hashtags=[f"#t{i}" for i in range(6)]),
        lambda c: c["caption"].update(hashtags=["태그"]),
        lambda c: c.update(slots=["25:00", "12:00", "18:00", "21:30"]),
        lambda c: c.update(slots=["07:30", "07:30", "18:00", "21:30"]),
        lambda c: c["approval"].update(on_timeout="later"),
        lambda c: c["design"]["colors"].update(bg="white"),
        lambda c: c["secrets"].update(ig_access_token="real-token-value"),
        lambda c: c.update(format_plan={"week1": {"07:30": "reel"}, "week2": {"07:30": "reel"}}),
        lambda c: c["reels"].update(beat_seconds=0.5),
        lambda c: c.update(unknown_setting=True),
        lambda c: c.update(timezone="Asia/Nowhere"),
    ],
)
def test_invalid_settings_are_rejected(raw, change):
    broken = copy.deepcopy(raw)
    change(broken)
    with pytest.raises(ValidationError):
        AccountConfig.model_validate(broken)


def test_live_today_news_runs_finance_reels():
    """실제 게시 설정이 경제·금융 소식 + 1.2배속 릴스인지(2026-12-13 훈 결정). 판을 바꾸면 이 테스트를 같이 고친다."""
    from newsbot import config

    account = config.load_account("today_news")   # conftest가 덮어쓰지 않은 실제 설정
    assert account.collect.source == "rss" and account.collect.history_days == 3
    assert account.write.focus == "finance_benefit" and "금융" in account.collect.include_categories
    assert account.publish.carousel is False and account.reels.share_to_feed is True
    assert account.reels.speed == 1.2 and account.reels.voice_rate == "+38%"
    assert (account.reels.hook_seconds, account.reels.beat_seconds, account.reels.end_seconds) == (1.25, 2.0, 2.75)
