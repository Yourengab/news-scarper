-- Migration 002: AI article summaries and newsletter delivery tracking

CREATE TABLE IF NOT EXISTS article_summaries (
    article_id INTEGER PRIMARY KEY REFERENCES articles(id) ON DELETE CASCADE,
    summary TEXT NOT NULL,
    model TEXT NOT NULL,
    content_hash TEXT,
    status TEXT NOT NULL CHECK (status IN ('success', 'fallback', 'failed')),
    summarized_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_article_summaries_status ON article_summaries(status);
CREATE INDEX IF NOT EXISTS idx_article_summaries_model ON article_summaries(model);

CREATE TABLE IF NOT EXISTS newsletter_deliveries (
    run_id INTEGER PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
    sent_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('sent', 'failed')),
    error TEXT
);
