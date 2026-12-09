-- Migration 003: Bali Cultural Research Dataset tables

CREATE TABLE IF NOT EXISTS cultural_categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    slug TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS cultural_locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    province TEXT NOT NULL DEFAULT 'Bali',
    regency TEXT,
    district TEXT,
    village TEXT,
    latitude REAL,
    longitude REAL,
    location_description TEXT
);

CREATE TABLE IF NOT EXISTS cultural_entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    entity_type TEXT NOT NULL,
    category_id INTEGER NOT NULL REFERENCES cultural_categories(id),
    origin_location_id INTEGER REFERENCES cultural_locations(id),
    description TEXT,
    cultural_context TEXT,
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN ('unverified', 'source_verified', 'expert_verified', 'disputed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cultural_entities_slug ON cultural_entities(slug);
CREATE INDEX IF NOT EXISTS idx_cultural_entities_type ON cultural_entities(entity_type);
CREATE INDEX IF NOT EXISTS idx_cultural_entities_status ON cultural_entities(verification_status);

CREATE TABLE IF NOT EXISTS cultural_attributes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id INTEGER NOT NULL REFERENCES cultural_entities(id) ON DELETE CASCADE,
    attr_key TEXT NOT NULL,
    attr_value TEXT NOT NULL,
    value_type TEXT NOT NULL DEFAULT 'text' CHECK (value_type IN ('text', 'json'))
);

CREATE INDEX IF NOT EXISTS idx_cultural_attributes_entity_key ON cultural_attributes(entity_id, attr_key);

CREATE TABLE IF NOT EXISTS cultural_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    institution TEXT,
    source_type TEXT NOT NULL,
    publisher TEXT,
    license TEXT,
    access_method TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cultural_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id INTEGER NOT NULL REFERENCES cultural_entities(id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL REFERENCES cultural_sources(id) ON DELETE CASCADE,
    attribute_id INTEGER REFERENCES cultural_attributes(id) ON DELETE SET NULL,
    evidence_text TEXT NOT NULL,
    source_url TEXT NOT NULL,
    publication_date TEXT,
    collected_at TEXT NOT NULL,
    extraction_method TEXT NOT NULL CHECK (extraction_method IN ('api', 'rss', 'html', 'llm_assisted', 'manual')),
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN ('unverified', 'source_verified', 'expert_verified', 'disputed'))
);

CREATE INDEX IF NOT EXISTS idx_cultural_evidence_entity_source ON cultural_evidence(entity_id, source_id);

CREATE TABLE IF NOT EXISTS cultural_media (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id INTEGER NOT NULL REFERENCES cultural_entities(id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL REFERENCES cultural_sources(id) ON DELETE CASCADE,
    media_type TEXT NOT NULL CHECK (media_type IN ('image', 'audio', 'video', 'document')),
    url TEXT NOT NULL,
    title TEXT,
    description TEXT,
    license TEXT,
    attribution TEXT,
    file_format TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS cultural_relations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_entity_id INTEGER NOT NULL REFERENCES cultural_entities(id) ON DELETE CASCADE,
    target_entity_id INTEGER NOT NULL REFERENCES cultural_entities(id) ON DELETE CASCADE,
    relation_type TEXT NOT NULL,
    description TEXT,
    evidence_id INTEGER REFERENCES cultural_evidence(id) ON DELETE SET NULL
);
