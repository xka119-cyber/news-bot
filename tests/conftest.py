"""테스트 공통 준비.

실제 게시 설정(accounts/today_news.yaml)은 실험마다 바뀐다(2026-12-02부터 '신기한 사실' 시험).
기존 테스트는 뉴스 모드 동작을 확인하는 것이라, 테스트 파일이 부르는 load_account("today_news")는
실제 설정 위에 뉴스 모드 값만 덮어쓴 것을 돌려준다. 지금 실제 설정 자체는 test_config.py·test_facts.py가 확인한다.
"""

import pytest

from newsbot import config

NEWS_HASHTAGS = ["#3분뉴스", "#오늘의뉴스", "#경제뉴스", "#뉴스요약", "#출근길뉴스"]


def news_mode(account: config.AccountConfig) -> config.AccountConfig:
    return account.model_copy(update={
        "brand_name": "오늘의 3분 뉴스",
        "collect": account.collect.model_copy(update={
            "source": "rss", "history_days": 3,
            "include_categories": ["경제", "생활", "IT", "트렌드", "날씨·교통"],
            "exclude_categories": ["정치", "선거", "사건사고", "범죄", "연예가십"]}),
        "write": account.write.model_copy(update={"focus": "money_action"}),
        "caption": account.caption.model_copy(update={"hashtags": NEWS_HASHTAGS}),
        "reels": account.reels.model_copy(update={"share_to_feed": False}),
        "publish": account.publish.model_copy(update={"carousel": True}),
    })


def load_news_account(account_key: str, *args, **kwargs) -> config.AccountConfig:
    account = config.load_account(account_key, *args, **kwargs)
    return news_mode(account) if account_key == "today_news" else account


@pytest.fixture(autouse=True)
def _news_mode_for_today_news(request, monkeypatch):
    if hasattr(request.module, "load_account"):
        monkeypatch.setattr(request.module, "load_account", load_news_account)
