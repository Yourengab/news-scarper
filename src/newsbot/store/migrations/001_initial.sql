-- Initial schema for Newsbot

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    feed_url TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    max_per_run INTEGER NOT NULL DEFAULT 4,
    delay_seconds REAL NOT NULL DEFAULT 3.0
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('running', 'success', 'partial', 'failed')),
    stats TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    run_id INTEGER REFERENCES runs(id),
    url_original TEXT NOT NULL,
    url_canonical TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    title_norm TEXT NOT NULL,
    rss_summary TEXT NOT NULL DEFAULT '',
    published_at TEXT,
    discovered_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('discovered', 'selected', 'scraped', 'extracted', 'skipped', 'failed')),
    skip_reason TEXT,
    score REAL NOT NULL DEFAULT 0.0,
    content_source TEXT NOT NULL DEFAULT 'none' CHECK (content_source IN ('full', 'rss_summary', 'none')),
    content_hash TEXT,
    last_error TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    html_raw TEXT
);

CREATE INDEX IF NOT EXISTS idx_articles_status ON articles(status);
CREATE INDEX IF NOT EXISTS idx_articles_published_at ON articles(published_at);
CREATE INDEX IF NOT EXISTS idx_articles_title_norm ON articles(title_norm);

CREATE TABLE IF NOT EXISTS article_content (
    article_id INTEGER PRIMARY KEY REFERENCES articles(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fetch_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    attempt INTEGER NOT NULL,
    status_code INTEGER,
    duration_ms INTEGER NOT NULL,
    error TEXT,
    at TEXT NOT NULL
);
