from pathlib import Path
from unittest.mock import patch

from newsbot.config import AppConfig, GlobalConfig, SourceConfig
from newsbot.pipeline.runner import execute_pipeline
from newsbot.store.db import Database


def _make_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        **{
            "global": GlobalConfig(db_path=str(tmp_path / "test.db")),
            "sources": [SourceConfig(name="TestSrc", feed_url="https://example.com/rss")],
        }
    )


def test_full_pipeline_runs_summarize_and_sends_newsletter(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    with Database(cfg.global_cfg.db_path) as db:
        with (
            patch("newsbot.pipeline.runner.run_ingest", return_value={"feeds_ok": 1, "feeds_failed": 0, "ingested": 1}),
            patch("newsbot.pipeline.runner.run_select", return_value={"selected": 1}),
            patch("newsbot.pipeline.runner.fetch_articles", return_value={"scraped": 1, "failed": 0}),
            patch("newsbot.pipeline.runner.run_extract", return_value={"extracted_full": 1, "extracted_rss": 0}),
            patch("newsbot.pipeline.runner.run_summarize", return_value={"total": 1, "success": 1, "reused": 0, "fallback": 0, "failed": 0}) as mock_sum,
            patch("newsbot.pipeline.runner.send_newsletter_for_run", return_value=True) as mock_news,
        ):
            run_id, status, stats = execute_pipeline(db=db, config=cfg, stage=None)
            assert status == "success"
            assert mock_sum.call_count == 1
            assert mock_news.call_count == 1
            assert stats["summarize"]["success"] == 1


def test_single_stage_does_not_send_newsletter(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    with Database(cfg.global_cfg.db_path) as db:
        with (
            patch("newsbot.pipeline.runner.run_ingest", return_value={"feeds_ok": 1, "feeds_failed": 0, "ingested": 0}),
            patch("newsbot.pipeline.runner.send_newsletter_for_run") as mock_news,
        ):
            _, status, _ = execute_pipeline(db=db, config=cfg, stage="ingest")
            assert status == "success"
            assert mock_news.call_count == 0


def test_ollama_and_smtp_failures_do_not_fail_scraping_run(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    with Database(cfg.global_cfg.db_path) as db:
        with (
            patch("newsbot.pipeline.runner.run_ingest", return_value={"feeds_ok": 1, "feeds_failed": 0, "ingested": 1}),
            patch("newsbot.pipeline.runner.run_select", return_value={"selected": 1}),
            patch("newsbot.pipeline.runner.fetch_articles", return_value={"scraped": 1, "failed": 0}),
            patch("newsbot.pipeline.runner.run_extract", return_value={"extracted_full": 1, "extracted_rss": 0}),
            patch("newsbot.pipeline.runner.run_summarize", side_effect=RuntimeError("Ollama down")),
            patch("newsbot.newsletter.send_notification", return_value=False),
        ):
            _, status, _ = execute_pipeline(db=db, config=cfg, stage=None)
            assert status == "success"
