"""'신기한 사실' 릴스용 후보를 위키백과에서 모은다 (2026-12-02 시험).

뉴스(RSS) 대신: 미리 골라 둔 주제 목록(fact_topics.tsv)에서 아직 안 쓴 것을 몇 개 뽑고,
영어 위키백과 문서 첫머리(요약)를 받아 후보로 만든다. Claude는 그 요약에 적힌 사실만 쓴다.
영어판을 쓰는 이유: 한국어판 동물 문서는 짧아서 숫자·특징이 거의 없다(12-02 확인).
"""

import json
import logging
import random
import ssl
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from newsbot.collect.rss import Article, CollectResult, load_history, title_similarity
from newsbot.config import AccountConfig

log = logging.getLogger(__name__)

TOPICS_FILE = Path(__file__).parent / "fact_topics.tsv"
API = "https://en.wikipedia.org/w/api.php"
# 위키미디어 정책: 누가 보내는 요청인지 알 수 있는 이름을 붙인다(개인 정보는 넣지 않는다)
USER_AGENT = "newsbot-facts/1.0 (short educational reels; https://github.com/xka119-cyber/news-bot)"
SOURCE = "위키백과"
EXTRACT_MAX_CHARS = 1500
MIN_EXTRACT_CHARS = 250   # 이보다 짧은 문서는 쓸 사실이 없다
BATCH = 20                # 문서 첫머리는 한 번에 20개까지 받을 수 있다


@dataclass(frozen=True)
class Topic:
    name: str      # 한국어 이름 (대본에서 이 이름으로 부른다)
    page: str      # 영어 위키백과 문서 제목
    search: str    # 무료 영상 창고 검색어
    category: str  # 동물 / 자연


def load_topics(path: Path = TOPICS_FILE) -> list[Topic]:
    topics = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("\t")]
        if len(parts) != 4 or not all(parts):
            raise ValueError(f"주제 목록 줄이 잘못됐습니다(탭으로 나눈 4칸이어야 함): {line!r}")
        topics.append(Topic(*parts))
    return topics


def page_url(page: str) -> str:
    return "https://en.wikipedia.org/wiki/" + urllib.parse.quote(page.replace(" ", "_"))


def _ssl_context() -> ssl.SSLContext:
    """certifi의 인증서 묶음으로 확인한다. 윈도우 기본 저장소가 오래되면 위키백과 인증서를 '만료'로 잘못 본다(12-02 이 PC)."""
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def fetch_json(url: str, timeout: int = 20) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout, context=_ssl_context()) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_extracts(pages: list[str], fetch=fetch_json) -> dict[str, str]:
    """{문서 제목: 첫머리 글}. 넘겨주기(redirect)·제목 정리로 이름이 바뀌어도 요청한 제목으로 돌려준다."""
    found: dict[str, str] = {}
    for start in range(0, len(pages), BATCH):
        batch = pages[start : start + BATCH]
        query = urllib.parse.urlencode({
            "action": "query", "format": "json", "formatversion": "2", "prop": "extracts", "exintro": "1",
            "explaintext": "1", "exlimit": str(BATCH), "redirects": "1", "titles": "|".join(batch),
        })
        data = fetch(f"{API}?{query}").get("query", {})
        renamed = {}  # 최종 제목 → 요청한 제목
        for step in data.get("normalized", []) + data.get("redirects", []):
            renamed[step["to"]] = renamed.pop(step["from"], step["from"])
        for page in data.get("pages", []):
            text = " ".join((page.get("extract") or "").split())
            if text:
                found[renamed.get(page["title"], page["title"])] = text
    return found


def _cut(text: str, limit: int = EXTRACT_MAX_CHARS) -> str:
    """문장 끝에서 자른다(숫자가 반쯤 잘려 다른 숫자로 읽히지 않게)."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    end = head.rfind(". ")
    return head[: end + 1] if end > limit // 2 else head.rstrip() + "…"


def collect_facts(account: AccountConfig, history_path: Path, now: datetime | None = None, fetch=fetch_json,
                  rng: random.Random | None = None) -> CollectResult:
    """아직 안 쓴 주제를 섞어 collect.facts_per_run개 뽑고, 문서 첫머리를 붙여 후보로 돌려준다."""
    now = now or datetime.now(timezone.utc)
    cfg = account.collect
    rng = rng or random.Random()
    topics = [t for t in load_topics() if t.category in cfg.include_categories]
    history = load_history(history_path, now, days=cfg.history_days)
    used_links = {item["link"] for item in history}
    used_titles = [item["title"] for item in history]
    fresh = [t for t in topics
             if page_url(t.page) not in used_links and not any(title_similarity(t.name, u) >= 0.99 for u in used_titles)]
    result = CollectResult(candidates=[], fetched=len(topics), used_before=len(topics) - len(fresh))
    if not fresh:   # 목록을 한 바퀴 다 돌았다 → 다시 처음부터 (같은 대상이라도 다른 사실을 고르게 된다)
        log.warning("주제 목록을 모두 써서 처음부터 다시 고릅니다")
        fresh = topics
    picked = rng.sample(fresh, min(cfg.facts_per_run, len(fresh)))
    try:
        extracts = fetch_extracts([t.page for t in picked], fetch)
    except Exception as error:  # 위키백과가 잠깐 안 열리면 후보 없음으로 끝낸다(다음 tick에서 다시)
        log.warning("위키백과 읽기 실패 (%s)", type(error).__name__)
        result.failed_feeds.append(SOURCE)
        return result
    for topic in picked:
        text = extracts.get(topic.page, "")
        if len(text) < MIN_EXTRACT_CHARS:
            result.excluded.append((Article(SOURCE, topic.name, text, page_url(topic.page), now), "문서가 너무 짧음"))
            continue
        result.candidates.append(Article(SOURCE, topic.name, _cut(text), page_url(topic.page), now,
                                         hint=topic.search, category=topic.category))
    result.recent = len(result.candidates)
    return result
