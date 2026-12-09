from pathlib import Path

from newsbot.config import AppConfig, CategoryConfig, GlobalConfig, SourceConfig
from newsbot.pipeline.select import run_select
from newsbot.store.db import Database


def test_select_ranks_and_applies_max_per_run(tmp_path: Path) -> None:
    cfg = AppConfig(
        **{
            "global": GlobalConfig(db_path=str(tmp_path / "test.db"), default_max_per_run=2),
            "categories": {"tech": CategoryConfig(keywords=["python", "ai", "llm"])},
            "sources": [
                SourceConfig(
                    name="TechSrc",
                    feed_url="https://example.com/rss",
                    category="tech",
                    max_per_run=2,
                )
            ],
        }
    )

    with Database(cfg.global_cfg.db_path) as db:
        src_ids = db.sync_sources(cfg.sources, default_max_per_run=2)
        run_id = db.start_run()
        sid = src_ids["TechSrc"]

        # 0 matches -> skipped (no_keyword_match)
        db.insert_article(
            source_id=sid,
            run_id=run_id,
            url_original="https://example.com/1",
            url_canonical="https://example.com/1",
            title="Cooking pasta",
            title_norm="cooking pasta",
            rss_summary="Boil water.",
            published_at="2026-12-09T01:00:00+00:00",
        )
        # 1 match
        db.insert_article(
            source_id=sid,
            run_id=run_id,
            url_original="https://example.com/2",
            url_canonical="https://example.com/2",
            title="Python 3.13 released",
            title_norm="python 313 released",
            rss_summary="New features.",
            published_at="2026-12-09T01:00:00+00:00",
        )
        # 3 matches -> highest score
        db.insert_article(
            source_id=sid,
            run_id=run_id,
            url_original="https://example.com/3",
            url_canonical="https://example.com/3",
            title="AI and LLM in Python",
            title_norm="ai and llm in python",
            rss_summary="Great combination.",
            published_at="2026-12-09T01:00:00+00:00",
        )
        # 2 matches
        db.insert_article(
            source_id=sid,
            run_id=run_id,
            url_original="https://example.com/4",
            url_canonical="https://example.com/4",
            title="AI with Python",
            title_norm="ai with python",
            rss_summary="Tutorial.",
            published_at="2026-12-09T01:00:00+00:00",
        )

        stats = run_select(db=db, config=cfg, run_id=run_id)
        assert stats["selected"] == 2
        assert stats["skipped_no_match"] == 1
        assert stats["skipped_rank_cutoff"] == 1

        selected = db.get_articles_by_status("selected")
        selected_urls = {row["url_canonical"] for row in selected}
        assert selected_urls == {"https://example.com/3", "https://example.com/4"}
