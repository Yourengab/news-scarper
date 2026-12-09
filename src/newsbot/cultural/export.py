"""Dataset export for Bali Cultural Research Dataset (JSON, JSONL, CSV)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from newsbot.cultural.repo import CulturalRepository


def export_cultural_dataset(
    *,
    repo: CulturalRepository,
    output_path: str | Path,
    fmt: str = "json",
) -> int:
    """Export cultural entities with provenance and relations to JSON, JSONL, or CSV."""
    fmt_norm = fmt.lower()
    if fmt_norm not in ("json", "jsonl", "csv"):
        raise ValueError(f"Unsupported export format: {fmt}")

    rows = repo.export_full_entities()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    if fmt_norm == "json":
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    elif fmt_norm == "jsonl":
        lines = [json.dumps(r, ensure_ascii=False) for r in rows]
        out.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    else:
        fieldnames = [
            "id",
            "name",
            "slug",
            "entity_type",
            "category_name",
            "location_name",
            "regency",
            "verification_status",
            "description",
            "cultural_context",
            "attributes_json",
            "evidence_json",
            "media_json",
            "relations_json",
            "created_at",
            "updated_at",
        ]
        with out.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for r in rows:
                writer.writerow(
                    {
                        "id": r["id"],
                        "name": r["name"],
                        "slug": r["slug"],
                        "entity_type": r["entity_type"],
                        "category_name": r["category_name"],
                        "location_name": r["location_name"],
                        "regency": r["regency"],
                        "verification_status": r["verification_status"],
                        "description": r["description"],
                        "cultural_context": r["cultural_context"],
                        "attributes_json": json.dumps(r["attributes"], ensure_ascii=False),
                        "evidence_json": json.dumps(r["evidence"], ensure_ascii=False),
                        "media_json": json.dumps(r["media"], ensure_ascii=False),
                        "relations_json": json.dumps(r["relations"], ensure_ascii=False),
                        "created_at": r["created_at"],
                        "updated_at": r["updated_at"],
                    }
                )

    return len(rows)
