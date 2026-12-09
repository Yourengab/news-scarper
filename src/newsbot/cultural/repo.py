"""Repository for Bali Cultural Research Dataset tables."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from newsbot.store.db import Database, utc_now_iso

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(text: str) -> str:
    """Convert text into a lowercase URL-safe slug."""
    return _SLUG_RE.sub("-", text.lower()).strip("-")


class CulturalRepository:
    """CRUD and query operations for cultural dataset tables."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.conn = db.conn

    def get_or_create_category(self, name: str, description: str = "") -> int:
        slug = slugify(name)
        with self.conn:
            self.conn.execute(
                """
                INSERT OR IGNORE INTO cultural_categories (name, slug, description)
                VALUES (?, ?, ?)
                """,
                (name, slug, description),
            )
            row = self.conn.execute(
                "SELECT id FROM cultural_categories WHERE slug = ?", (slug,)
            ).fetchone()
            return int(row["id"])

    def get_or_create_location(
        self,
        *,
        name: str,
        province: str = "Bali",
        regency: str | None = None,
        district: str | None = None,
        village: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
        location_description: str | None = None,
    ) -> int:
        row = self.conn.execute(
            "SELECT id FROM cultural_locations WHERE name = ? AND province = ?",
            (name, province),
        ).fetchone()
        if row is not None:
            return int(row["id"])
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO cultural_locations (
                    name, province, regency, district, village,
                    latitude, longitude, location_description
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (name, province, regency, district, village, latitude, longitude, location_description),
            )
            return int(cur.lastrowid)

    def get_or_create_source(
        self,
        *,
        name: str,
        url: str,
        source_type: str,
        access_method: str,
        institution: str | None = None,
        publisher: str | None = None,
        license: str | None = None,
    ) -> int:
        with self.conn:
            self.conn.execute(
                """
                INSERT OR IGNORE INTO cultural_sources (
                    name, url, institution, source_type, publisher, license, access_method, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (name, url, institution, source_type, publisher, license, access_method, utc_now_iso()),
            )
            row = self.conn.execute(
                "SELECT id FROM cultural_sources WHERE url = ?", (url,)
            ).fetchone()
            return int(row["id"])

    def upsert_entity(
        self,
        *,
        name: str,
        entity_type: str,
        category_id: int,
        origin_location_id: int | None = None,
        description: str | None = None,
        cultural_context: str | None = None,
        verification_status: str = "unverified",
    ) -> int:
        slug = slugify(name)
        now = utc_now_iso()
        existing = self.conn.execute(
            "SELECT id FROM cultural_entities WHERE slug = ?", (slug,)
        ).fetchone()
        if existing is not None:
            entity_id = int(existing["id"])
            with self.conn:
                self.conn.execute(
                    """
                    UPDATE cultural_entities
                    SET description = COALESCE(description, ?),
                        cultural_context = COALESCE(cultural_context, ?),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (description, cultural_context, now, entity_id),
                )
            return entity_id

        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO cultural_entities (
                    name, slug, entity_type, category_id, origin_location_id,
                    description, cultural_context, verification_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name,
                    slug,
                    entity_type,
                    category_id,
                    origin_location_id,
                    description,
                    cultural_context,
                    verification_status,
                    now,
                    now,
                ),
            )
            return int(cur.lastrowid)

    def add_attribute(
        self,
        *,
        entity_id: int,
        attr_key: str,
        attr_value: Any,
        value_type: str = "text",
    ) -> int:
        val_str = json.dumps(attr_value, ensure_ascii=False) if value_type == "json" else str(attr_value)
        existing = self.conn.execute(
            """
            SELECT id FROM cultural_attributes
            WHERE entity_id = ? AND attr_key = ? AND attr_value = ?
            """,
            (entity_id, attr_key, val_str),
        ).fetchone()
        if existing is not None:
            return int(existing["id"])
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO cultural_attributes (entity_id, attr_key, attr_value, value_type)
                VALUES (?, ?, ?, ?)
                """,
                (entity_id, attr_key, val_str, value_type),
            )
            return int(cur.lastrowid)

    def add_evidence(
        self,
        *,
        entity_id: int,
        source_id: int,
        evidence_text: str,
        source_url: str,
        extraction_method: str,
        attribute_id: int | None = None,
        publication_date: str | None = None,
        verification_status: str = "unverified",
    ) -> int:
        existing = self.conn.execute(
            """
            SELECT id FROM cultural_evidence
            WHERE entity_id = ? AND source_id = ? AND source_url = ? AND evidence_text = ?
            """,
            (entity_id, source_id, source_url, evidence_text),
        ).fetchone()
        if existing is not None:
            return int(existing["id"])
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO cultural_evidence (
                    entity_id, source_id, attribute_id, evidence_text, source_url,
                    publication_date, collected_at, extraction_method, verification_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entity_id,
                    source_id,
                    attribute_id,
                    evidence_text,
                    source_url,
                    publication_date,
                    utc_now_iso(),
                    extraction_method,
                    verification_status,
                ),
            )
            return int(cur.lastrowid)

    def add_media(
        self,
        *,
        entity_id: int,
        source_id: int,
        media_type: str,
        url: str,
        title: str | None = None,
        description: str | None = None,
        license: str | None = None,
        attribution: str | None = None,
        file_format: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        existing = self.conn.execute(
            "SELECT id FROM cultural_media WHERE entity_id = ? AND url = ?",
            (entity_id, url),
        ).fetchone()
        if existing is not None:
            return int(existing["id"])
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO cultural_media (
                    entity_id, source_id, media_type, url, title, description,
                    license, attribution, file_format, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entity_id,
                    source_id,
                    media_type,
                    url,
                    title,
                    description,
                    license,
                    attribution,
                    file_format,
                    json.dumps(metadata or {}, ensure_ascii=False),
                ),
            )
            return int(cur.lastrowid)

    def add_relation(
        self,
        *,
        source_entity_id: int,
        target_entity_id: int,
        relation_type: str,
        description: str | None = None,
        evidence_id: int | None = None,
    ) -> int:
        existing = self.conn.execute(
            """
            SELECT id FROM cultural_relations
            WHERE source_entity_id = ? AND target_entity_id = ? AND relation_type = ?
            """,
            (source_entity_id, target_entity_id, relation_type),
        ).fetchone()
        if existing is not None:
            return int(existing["id"])
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO cultural_relations (
                    source_entity_id, target_entity_id, relation_type, description, evidence_id
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (source_entity_id, target_entity_id, relation_type, description, evidence_id),
            )
            return int(cur.lastrowid)

    def get_entity(self, slug: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM cultural_entities WHERE slug = ?", (slug,)
        ).fetchone()

    def get_collected_source_urls(self) -> set[str]:
        """Return all source URLs already recorded in cultural_evidence."""
        rows = self.conn.execute("SELECT DISTINCT source_url FROM cultural_evidence").fetchall()
        return {str(r["source_url"]) for r in rows}

    def get_stats(self) -> dict[str, int]:
        tables = (
            "cultural_categories",
            "cultural_entities",
            "cultural_attributes",
            "cultural_sources",
            "cultural_evidence",
            "cultural_media",
            "cultural_relations",
        )
        return {
            t: int(self.conn.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()["c"])
            for t in tables
        }

    def export_full_entities(self) -> list[dict[str, Any]]:
        """Return all cultural entities with category, location, attributes, evidence, media, relations."""
        entities = self.conn.execute(
            """
            SELECT e.*, c.name AS category_name, l.name AS location_name, l.regency
            FROM cultural_entities e
            JOIN cultural_categories c ON c.id = e.category_id
            LEFT JOIN cultural_locations l ON l.id = e.origin_location_id
            ORDER BY e.id ASC
            """
        ).fetchall()

        results: list[dict[str, Any]] = []
        for ent in entities:
            eid = int(ent["id"])
            attrs = [
                {"key": r["attr_key"], "value": r["attr_value"], "type": r["value_type"]}
                for r in self.conn.execute(
                    "SELECT attr_key, attr_value, value_type FROM cultural_attributes WHERE entity_id = ?",
                    (eid,),
                ).fetchall()
            ]
            evidence = [
                dict(r)
                for r in self.conn.execute(
                    """
                    SELECT ev.evidence_text, ev.source_url, ev.publication_date,
                           ev.collected_at, ev.extraction_method, ev.verification_status,
                           s.name AS source_name, s.license AS source_license
                    FROM cultural_evidence ev
                    JOIN cultural_sources s ON s.id = ev.source_id
                    WHERE ev.entity_id = ?
                    """,
                    (eid,),
                ).fetchall()
            ]
            media = [
                dict(r)
                for r in self.conn.execute(
                    "SELECT media_type, url, title, license, attribution, file_format FROM cultural_media WHERE entity_id = ?",
                    (eid,),
                ).fetchall()
            ]
            relations = [
                dict(r)
                for r in self.conn.execute(
                    """
                    SELECT r.relation_type, r.description, t.name AS target_name, t.slug AS target_slug
                    FROM cultural_relations r
                    JOIN cultural_entities t ON t.id = r.target_entity_id
                    WHERE r.source_entity_id = ?
                    """,
                    (eid,),
                ).fetchall()
            ]
            item = dict(ent)
            item["attributes"] = attrs
            item["evidence"] = evidence
            item["media"] = media
            item["relations"] = relations
            results.append(item)
        return results
