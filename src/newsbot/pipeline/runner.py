"""Pipeline orchestrator for full runs and single-stage runs."""

from __future__ import annotations

import logging
from typing import Any

from newsbot.config import AppConfig
from newsbot.logging_setup import log_kv
from newsbot.newsletter import send_newsletter_for_run
from newsbot.pipeline.extract import run_extract
from newsbot.pipeline.fetch import fetch_articles
from newsbot.pipeline.ingest import run_ingest
from newsbot.pipeline.select import run_select
from newsbot.store.db import Database
from newsbot.summarizer import run_summarize

logger = logging.getLogger(__name__)

VALID_STAGES = ("ingest", "select", "fetch", "extract", "summarize")


def execute_pipeline(
    *,
    db: Database,
    config: AppConfig,
    stage: str | None = None,
) -> tuple[int, str, dict[str, Any]]:
    """Run the full pipeline or a single stage. Returns (run_id, status, stats)."""
    if stage is not None and stage not in VALID_STAGES:
        raise ValueError(f"Invalid stage '{stage}'. Must be one of: {', '.join(VALID_STAGES)}")

    source_ids = db.sync_sources(
        config.sources,
        default_max_per_run=config.global_cfg.default_max_per_run,
        default_delay_seconds=config.global_cfg.default_delay_seconds,
    )

    run_id = db.start_run()
    stats: dict[str, Any] = {"stage": stage or "all"}
    run_status = "success"

    try:
        stages_to_run = [stage] if stage else list(VALID_STAGES)

        if "ingest" in stages_to_run:
            stats["ingest"] = run_ingest(db=db, config=config, run_id=run_id, source_ids=source_ids)
            if stats["ingest"]["feeds_failed"] > 0:
                run_status = "partial"

        if "select" in stages_to_run:
            stats["select"] = run_select(db=db, config=config, run_id=run_id)

        if "fetch" in stages_to_run:
            stats["fetch"] = fetch_articles(db=db, config=config, run_id=run_id)
            if stats["fetch"]["failed"] > 0:
                run_status = "partial"

        if "extract" in stages_to_run:
            stats["extract"] = run_extract(db=db, config=config, run_id=run_id)

        if "summarize" in stages_to_run:
            try:
                stats["summarize"] = run_summarize(db=db, config=config, run_id=run_id)
            except Exception as exc:
                log_kv(logger, logging.ERROR, "summarization_stage_error", run_id=run_id, error=str(exc))
                stats["summarize"] = {"total": 0, "success": 0, "reused": 0, "fallback": 0, "failed": 0}

        db.finish_run(run_id, run_status, stats)
        log_kv(logger, logging.INFO, "run_finished", run_id=run_id, status=run_status)

        if stage is None and run_status in ("success", "partial"):
            send_newsletter_for_run(
                db=db,
                config=config,
                run_id=run_id,
                run_status=run_status,
                stats=stats,
            )

        return run_id, run_status, stats
    except Exception as exc:
        run_status = "failed"
        stats["error"] = str(exc)
        db.finish_run(run_id, run_status, stats)
        log_kv(logger, logging.ERROR, "run_failed", run_id=run_id, error=str(exc))
        raise
