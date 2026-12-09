from pathlib import Path

from newsbot.config import SourceConfig
from newsbot.pipeline.ingest import ingest_feed_content
from newsbot.store.db import Database

FIXTURES = Path(__file__).parent / "fixtures"


def test_ingest_idempotent_and_deduplicates_title(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    feed_xml = (FIXTURES / "sample_feed.xml").read_text(encoding="utf-8")

    with Database(db_path) as db:
        src_ids = db.sync_sources(
            [SourceConfig(name="Sample", feed_url="https://example.com/rss", category="tech")]
        )
        run1 = db.start_run()
        stats1 = ingest_feed_content(
            db=db,
            source_id=src_ids["Sample"],
            source_name="Sample",
            run_id=run1,
            feed_xml=feed_xml,
            dedup_window_days=7,
        )
        assert stats1["ingested"] == 2
        assert stats1["duplicate_title"] == 1

        # Second run with identical feed must not insert any new rows (NFR-1 / KP-3)
        run2 = db.start_run()
        stats2 = ingest_feed_content(
            db=db,
            source_id=src_ids["Sample"],
            source_name="Sample",
            run_id=run2,
            feed_xml=feed_xml,
            dedup_window_days=7,
        )
        assert stats2["ingested"] == 0
        assert stats2["duplicate_url"] == 3
