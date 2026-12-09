import csv
import json
from pathlib import Path

import httpx
import respx

from newsbot.cultural.connectors.wikimedia_commons import collect_commons_media
from newsbot.cultural.connectors.wikipedia import collect_wikipedia_entity
from newsbot.cultural.export import export_cultural_dataset
from newsbot.cultural.repo import CulturalRepository
from newsbot.store.db import Database


def test_cultural_repository_crud_provenance_dedup_and_conflicts(tmp_path: Path) -> None:
    db_path = tmp_path / "cultural.db"
    with Database(db_path) as db:
        repo = CulturalRepository(db)

        cat_id = repo.get_or_create_category("Seni", "Seni dan ekspresi budaya Bali")
        loc_id = repo.get_or_create_location(name="Gianyar", regency="Gianyar")
        src1 = repo.get_or_create_source(
            name="Sumber A",
            url="https://example.org/a",
            source_type="academic",
            access_method="api",
            license="CC BY 4.0",
        )
        src2 = repo.get_or_create_source(
            name="Sumber B",
            url="https://example.org/b",
            source_type="museum",
            access_method="html",
            license="CC BY-SA 4.0",
        )

        # Upsert entity & deduplicate by slug
        e1 = repo.upsert_entity(
            name="Gamelan Gong Kebyar",
            entity_type="artwork",
            category_id=cat_id,
            origin_location_id=loc_id,
            description="Ensambel gamelan Bali.",
            verification_status="source_verified",
        )
        e1_dup = repo.upsert_entity(
            name="Gamelan Gong Kebyar",
            entity_type="artwork",
            category_id=cat_id,
        )
        assert e1 == e1_dup

        # Attributes & conflicting evidence preserved separately
        a1 = repo.add_attribute(entity_id=e1, attr_key="laras", attr_value="Pelog 5 nada")
        repo.add_evidence(
            entity_id=e1,
            source_id=src1,
            attribute_id=a1,
            evidence_text="Gong Kebyar menggunakan laras pelog 5 nada.",
            source_url="https://example.org/a/1",
            extraction_method="api",
            verification_status="source_verified",
        )
        repo.add_evidence(
            entity_id=e1,
            source_id=src2,
            attribute_id=a1,
            evidence_text="Variasi tertentu memiliki penalaan berbeda.",
            source_url="https://example.org/b/1",
            extraction_method="html",
            verification_status="disputed",
        )

        # Relation
        e2 = repo.upsert_entity(
            name="Tari Oleg Tamulilingan",
            entity_type="artwork",
            category_id=cat_id,
        )
        repo.add_relation(
            source_entity_id=e2,
            target_entity_id=e1,
            relation_type="accompanied_by",
            description="Diiringi oleh Gamelan Gong Kebyar",
        )

        stats = repo.get_stats()
        assert stats["cultural_entities"] == 2
        assert stats["cultural_evidence"] == 2
        assert stats["cultural_relations"] == 1


@respx.mock
def test_cultural_connectors_and_exports(tmp_path: Path) -> None:
    respx.get("https://id.wikipedia.org/w/api.php").mock(
        return_value=httpx.Response(
            200,
            json={
                "query": {
                    "pages": {
                        "123": {
                            "pageid": 123,
                            "title": "Gamelan Bali",
                            "extract": "Gamelan Bali adalah ensambel musik tradisional dari Bali.",
                            "fullurl": "https://id.wikipedia.org/wiki/Gamelan_Bali",
                        }
                    }
                }
            },
        )
    )
    respx.get("https://commons.wikimedia.org/w/api.php").mock(
        return_value=httpx.Response(
            200,
            json={
                "query": {
                    "search": [
                        {"title": "File:Gamelan_Bali.jpg"},
                        {"title": "File:Gamelan_audio.ogg"},
                    ]
                }
            },
        )
    )

    db_path = tmp_path / "cultural.db"
    with Database(db_path) as db:
        repo = CulturalRepository(db)
        eid = collect_wikipedia_entity(
            repo=repo,
            page_title="Gamelan_Bali",
            category_name="Seni",
            entity_type="artwork",
        )
        assert eid is not None
        media_count = collect_commons_media(
            repo=repo,
            entity_id=eid,
            search_query="Gamelan Bali",
            limit=2,
        )
        assert media_count == 2

        json_out = tmp_path / "out.json"
        jsonl_out = tmp_path / "out.jsonl"
        csv_out = tmp_path / "out.csv"

        assert export_cultural_dataset(repo=repo, output_path=json_out, fmt="json") == 1
        assert export_cultural_dataset(repo=repo, output_path=jsonl_out, fmt="jsonl") == 1
        assert export_cultural_dataset(repo=repo, output_path=csv_out, fmt="csv") == 1

        data = json.loads(json_out.read_text(encoding="utf-8"))
        assert data[0]["name"] == "Gamelan Bali"
        assert len(data[0]["evidence"]) == 1
        assert len(data[0]["media"]) == 2

        with csv_out.open("r", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == 1
        assert rows[0]["category_name"] == "Seni"
