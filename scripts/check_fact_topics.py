"""신기한 사실 주제 목록(newsbot/collect/fact_topics.tsv) 점검: 주제마다 위키백과 문서 길이와 무료 영상 수를 센다.

사용법: python scripts/check_fact_topics.py  (프로젝트 폴더에서, .env의 PIXABAY_API_KEY 필요)
'영상'은 검색어 낱말이 태그에 모두 들어 있고 4초 넘는 영상 수. 4개 장면에 서로 다른 영상을 쓰려면 4개 이상이어야 한다.
영상이 4개보다 적거나 문서가 짧은 주제는 ⚠️로 표시한다 → 목록에서 빼거나 검색어를 고친다.
"""

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

from newsbot.collect.wiki import MIN_EXTRACT_CHARS, fetch_extracts, load_topics  # noqa: E402
from newsbot.config import ROOT  # noqa: E402
from newsbot.design.reels_v3 import V3Unavailable, rank_clips, search_clips  # noqa: E402

MIN_CLIPS = 4
SCENE_SECONDS = 4.0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    load_dotenv(ROOT / ".env")
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        print("❌ .env에 PIXABAY_API_KEY가 없습니다.")
        return 1
    topics = load_topics()
    extracts = fetch_extracts([t.page for t in topics])
    bad = 0
    for topic in topics:
        chars = len(extracts.get(topic.page, ""))
        try:
            ranked = rank_clips(search_clips(topic.search, key), SCENE_SECONDS, set(), topic.search)
            clips = sum(1 for c in ranked if c["match"] == "full")
        except V3Unavailable as error:
            print(f"⚠️ {topic.name}: {error}")
            bad += 1
            continue
        ok = chars >= MIN_EXTRACT_CHARS and clips >= MIN_CLIPS
        bad += 0 if ok else 1
        print(f"{'✅' if ok else '⚠️'} {topic.name}\t문서 {chars}자\t영상 {clips}개\t({topic.search})")
        time.sleep(0.7)  # 영상 창고는 1분에 100번까지
    print(f"\n주제 {len(topics)}개 중 문제 {bad}개")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
