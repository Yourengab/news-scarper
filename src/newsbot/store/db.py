"""SQLite database repository and migration runner."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from newsbot.config import SourceConfig

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """SQLite store for Newsbot."""

    def __init__(self, db_path: str | Path = "history.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.conn.execute("PRAGMA journal_mode = WAL;")
        self.migrate()

    def close(self) -> None:
        """Close the database connection."""
        self.conn.close()

    def __enter__(self) -> Database:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def migrate(self) -> None:
        """Apply any unapplied SQL migrations in order."""
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            )
            """
        )
        applied = {
            row["version"]
            for row in self.conn.execute("SELECT version FROM schema_migrations").fetchall()
        }
        migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        for path in migration_files:
            version = path.stem
            if version in applied:
                continue
            sql = path.read_text(encoding="utf-8")
            with self.conn:
                self.conn.executescript(sql)
                self.conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (version, utc_now_iso()),
                )

    # --- Sources ---

    def sync_sources(
        self,
        sources: list[SourceConfig],
        default_max_per_run: int = 4,
        default_delay_seconds: float = 3.0,
    ) -> dict[str, int]:
        """Upsert configured sources and return a mapping of source name -> id."""
        mapping: dict[str, int] = {}
        with self.conn:
            for src in sources:
                max_per_run = src.max_per_run if src.max_per_run is not None else default_max_per_run
                delay = src.delay_seconds if src.delay_seconds is not None else default_delay_seconds
                self.conn.execute(
                    """
                    INSERT INTO sources (name, feed_url, enabled, max_per_run, delay_seconds)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(name) DO UPDATE SET
                        feed_url = excluded.feed_url,
                        enabled = excluded.enabled,
                        max_per_run = excluded.max_per_run,
                        delay_seconds = excluded.delay_seconds
                    """,
                    (src.name, src.feed_url, int(src.enabled), max_per_run, delay),
                )
                row = self.conn.execute(
                    "SELECT id FROM sources WHERE name = ?", (src.name,)
                ).fetchone()
                mapping[src.name] = int(row["id"])
        return mapping

    def list_sources(self, enabled_only: bool = False) -> list[sqlite3.Row]:
        """Return configured sources from the database."""
        query = "SELECT * FROM sources"
        if enabled_only:
            query += " WHERE enabled = 1"
        query += " ORDER BY id ASC"
        return self.conn.execute(query).fetchall()

    # --- Runs ---

    def start_run(self) -> int:
        """Create a new run record and return its id."""
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO runs (started_at, status, stats) VALUES (?, 'running', '{}')",
                (utc_now_iso(),),
            )
            return int(cur.lastrowid)

    def finish_run(self, run_id: int, status: str, stats: dict[str, Any]) -> None:
        """Finalize a run record with status and JSON stats."""
        with self.conn:
            self.conn.execute(
                """
                UPDATE runs
                SET finished_at = ?, status = ?, stats = ?
                WHERE id = ?
                """,
                (utc_now_iso(), status, json.dumps(stats), run_id),
            )

    def get_last_run(self) -> sqlite3.Row | None:
        """Return the most recent run record."""
        return self.conn.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT 1"
        ).fetchone()

    # --- Articles ---

    def article_exists_by_canonical(self, url_canonical: str) -> bool:
        """Check if an article with the given canonical URL already exists."""
        row = self.conn.execute(
            "SELECT 1 FROM articles WHERE url_canonical = ? LIMIT 1",
            (url_canonical,),
        ).fetchone()
        return row is not None

    def title_exists_within_days(self, title_norm: str, days: int) -> bool:
        """Check if a normalized title already exists within the dedup window."""
        if not title_norm:
            return False
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        row = self.conn.execute(
            """
            SELECT 1 FROM articles
            WHERE title_norm = ?
              AND discovered_at >= ?
              AND status != 'skipped'
            LIMIT 1
            """,
            (title_norm, cutoff),
        ).fetchone()
        return row is not None

    def insert_article(
        self,
        *,
        source_id: int,
        run_id: int,
        url_original: str,
        url_canonical: str,
        title: str,
        title_norm: str,
        rss_summary: str,
        published_at: str | None,
        status: str = "discovered",
        skip_reason: str | None = None,
    ) -> int | None:
        """Insert a new article. Returns article id, or None if url_canonical already exists."""
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT OR IGNORE INTO articles (
                    source_id, run_id, url_original, url_canonical,
                    title, title_norm, rss_summary, published_at,
                    discovered_at, status, skip_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id,
                    run_id,
                    url_original,
                    url_canonical,
                    title,
                    title_norm,
                    rss_summary,
                    published_at,
                    utc_now_iso(),
                    status,
                    skip_reason,
                ),
            )
            if cur.rowcount == 0:
                return None
            return int(cur.lastrowid)

    def get_articles_by_status(
        self, status: str, run_id: int | None = None
    ) -> list[sqlite3.Row]:
        """Fetch articles with a given status, optionally filtered by run_id."""
        query = """
            SELECT a.*, s.name AS source_name, s.delay_seconds AS source_delay_seconds,
                   s.max_per_run AS source_max_per_run
            FROM articles a
            JOIN sources s ON s.id = a.source_id
            WHERE a.status = ?
        """
        params: list[Any] = [status]
        if run_id is not None:
            query += " AND a.run_id = ?"
            params.append(run_id)
        query += " ORDER BY a.id ASC"
        return self.conn.execute(query, params).fetchall()

    def update_article_status(
        self,
        article_id: int,
        *,
        status: str,
        run_id: int,
        skip_reason: str | None = None,
        score: float | None = None,
        last_error: str | None = None,
        html_raw: str | None = None,
        content_source: str | None = None,
        content_hash: str | None = None,
        increment_retry: bool = False,
    ) -> None:
        """Update article status and optional metadata."""
        sets = ["status = ?", "run_id = ?"]
        params: list[Any] = [status, run_id]

        if skip_reason is not None:
            sets.append("skip_reason = ?")
            params.append(skip_reason)
        if score is not None:
            sets.append("score = ?")
            params.append(score)
        if last_error is not None:
            sets.append("last_error = ?")
            params.append(last_error)
        if html_raw is not None:
            sets.append("html_raw = ?")
            params.append(html_raw)
        if content_source is not None:
            sets.append("content_source = ?")
            params.append(content_source)
        if content_hash is not None:
            sets.append("content_hash = ?")
            params.append(content_hash)
        if increment_retry:
            sets.append("retry_count = retry_count + 1")

        params.append(article_id)
        with self.conn:
            self.conn.execute(
                f"UPDATE articles SET {', '.join(sets)} WHERE id = ?",
                params,
            )

    def save_article_content(self, article_id: int, text: str) -> None:
        """Store or update extracted article text."""
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO article_content (article_id, text, fetched_at)
                VALUES (?, ?, ?)
                ON CONFLICT(article_id) DO UPDATE SET
                    text = excluded.text,
                    fetched_at = excluded.fetched_at
                """,
                (article_id, text, utc_now_iso()),
            )

    def log_fetch_attempt(
        self,
        *,
        article_id: int,
        attempt: int,
        status_code: int | None,
        duration_ms: int,
        error: str | None = None,
    ) -> None:
        """Record an HTTP fetch attempt in fetch_log."""
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO fetch_log (article_id, attempt, status_code, duration_ms, error, at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (article_id, attempt, status_code, duration_ms, error, utc_now_iso()),
            )

    def get_status_counts(self) -> dict[str, int]:
        """Return article counts grouped by status."""
        rows = self.conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM articles GROUP BY status"
        ).fetchall()
        return {row["status"]: int(row["cnt"]) for row in rows}

    def get_retryable_failed_articles(self, max_retries: int) -> list[sqlite3.Row]:
        """Return failed articles that have not exceeded max_retries."""
        return self.conn.execute(
            """
            SELECT a.*, s.name AS source_name, s.delay_seconds AS source_delay_seconds
            FROM articles a
            JOIN sources s ON s.id = a.source_id
            WHERE a.status = 'failed' AND a.retry_count < ?
            ORDER BY a.id ASC
            """,
            (max_retries,),
        ).fetchall()

    def export_articles(self, date_str: str | None = None) -> list[dict[str, Any]]:
        """Export extracted/scraped articles with their content for a given date (YYYY-MM-DD)."""
        query = """
            SELECT
                a.id,
                s.name AS source,
                a.title,
                a.url_canonical AS url,
                a.published_at,
                a.discovered_at,
                a.status,
                a.content_source,
                a.content_hash,
                a.rss_summary,
                c.text AS content_text
            FROM articles a
            JOIN sources s ON s.id = a.source_id
            LEFT JOIN article_content c ON c.article_id = a.id
            WHERE a.status = 'extracted'
        """
        params: list[Any] = []
        if date_str:
            query += " AND substr(a.discovered_at, 1, 10) = ?"
            params.append(date_str)
        query += " ORDER BY a.id ASC"
        rows = self.conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    # --- Summaries & Newsletter ---

    def save_article_summary(
        self,
        *,
        article_id: int,
        summary: str,
        model: str,
        content_hash: str | None,
        status: str,
    ) -> None:
        """Persist or update an AI/fallback summary for an article."""
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO article_summaries (
                    article_id, summary, model, content_hash, status, summarized_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(article_id) DO UPDATE SET
                    summary = excluded.summary,
                    model = excluded.model,
                    content_hash = excluded.content_hash,
                    status = excluded.status,
                    summarized_at = excluded.summarized_at
                """,
                (article_id, summary, model, content_hash, status, utc_now_iso()),
            )

    def get_article_summary(self, article_id: int) -> sqlite3.Row | None:
        """Return the stored summary row for an article, if any."""
        return self.conn.execute(
            "SELECT * FROM article_summaries WHERE article_id = ?",
            (article_id,),
        ).fetchone()

    def has_valid_summary(
        self, article_id: int, model: str, content_hash: str | None
    ) -> bool:
        """Check whether an article already has a valid summary for the same model and content."""
        row = self.conn.execute(
            """
            SELECT model, content_hash, status
            FROM article_summaries
            WHERE article_id = ?
            """,
            (article_id,),
        ).fetchone()
        if row is None:
            return False
        if row["status"] != "success":
            return False
        if row["model"] != model:
            return False
        if content_hash is not None and row["content_hash"] != content_hash:
            return False
        return True

    def get_extracted_articles_for_run(self, run_id: int) -> list[sqlite3.Row]:
        """Return extracted articles belonging to a specific run, with content and summary."""
        return self.conn.execute(
            """
            SELECT
                a.id,
                a.title,
                a.url_canonical,
                a.published_at,
                a.rss_summary,
                a.content_hash,
                a.content_source,
                s.name AS source_name,
                c.text AS content_text,
                sm.summary AS ai_summary,
                sm.status AS summary_status,
                sm.model AS summary_model
            FROM articles a
            JOIN sources s ON s.id = a.source_id
            LEFT JOIN article_content c ON c.article_id = a.id
            LEFT JOIN article_summaries sm ON sm.article_id = a.id
            WHERE a.run_id = ? AND a.status = 'extracted'
            ORDER BY a.id ASC
            """,
            (run_id,),
        ).fetchall()

    def is_newsletter_sent(self, run_id: int) -> bool:
        """Return True if a newsletter was already sent for this run_id."""
        row = self.conn.execute(
            "SELECT 1 FROM newsletter_deliveries WHERE run_id = ? AND status = 'sent'",
            (run_id,),
        ).fetchone()
        return row is not None

    def record_newsletter_delivery(
        self, run_id: int, status: str, error: str | None = None
    ) -> None:
        """Record newsletter delivery outcome for a run_id."""
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO newsletter_deliveries (run_id, sent_at, status, error)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    sent_at = excluded.sent_at,
                    status = excluded.status,
                    error = excluded.error
                """,
                (run_id, utc_now_iso(), status, error),
            )
