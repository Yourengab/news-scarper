from pathlib import Path

from newsbot.config import AppConfig, GlobalConfig, SourceConfig
from newsbot.pipeline.extract import run_extract
from newsbot.store.db import Database

FIXTURES = Path(__file__).parent / "fixtures"


def test_extract_full_fallback_and_no_content(tmp_path: Path) -> None:
    cfg = AppConfig(
        **{
            "global": GlobalConfig(db_path=str(tmp_path / "test.db"), min_content_chars=100),
            "sources": [SourceConfig(name="Src", feed_url="https://example.com/rss")],
        }
    )
    sample_html = (FIXTURES / "sample_article.html").read_text(encoding="utf-8")

    with Database(cfg.global_cfg.db_path) as db:
        src_ids = db.sync_sources(cfg.sources)
        run_id = db.start_run()
        sid = src_ids["Src"]

        # 1. Full HTML extraction
        a1 = db.insert_article(
            source_id=sid,
            run_id=run_id,
            url_original="https://example.com/1",
            url_canonical="https://example.com/1",
            title="Full Article",
            title_norm="full article",
            rss_summary="Short summary",
            published_at=None,
            status="scraped",
        )
        assert a1 is not None
        db.update_article_status(a1, status="scraped", run_id=run_id, html_raw=sample_html)

        # 2. Fallback to RSS summary when HTML is empty
        a2 = db.insert_article(
            source_id=sid,
            run_id=run_id,
            url_original="https://example.com/2",
            url_canonical="https://example.com/2",
            title="RSS Fallback",
            title_norm="rss fallback",
            rss_summary="Fallback summary from RSS.",
            published_at=None,
            status="scraped",
        )
        assert a2 is not None
        db.update_article_status(a2, status="scraped", run_id=run_id, html_raw="<html></html>")

        # 3. No content at all -> failed
        a3 = db.insert_article(
            source_id=sid,
            run_id=run_id,
            url_original="https://example.com/3",
            url_canonical="https://example.com/3",
            title="Empty",
            title_norm="empty",
            rss_summary="",
            published_at=None,
            status="scraped",
        )
        assert a3 is not None
        db.update_article_status(a3, status="scraped", run_id=run_id, html_raw="<html></html>")

        stats = run_extract(db=db, config=cfg, run_id=run_id)
        assert stats["extracted_full"] == 1
        assert stats["extracted_rss"] == 1
        assert stats["failed_no_content"] == 1
