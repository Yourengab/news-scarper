import json
from pathlib import Path

import httpx
import respx

from newsbot.config import AppConfig, GlobalConfig, OllamaConfig
from newsbot.cultural.collector import collect_cultural_dataset
from newsbot.cultural.discovery import discover_from_sitemap
from newsbot.cultural.repo import CulturalRepository
from newsbot.store.db import Database


@respx.mock
def test_cultural_collector_end_to_end_with_mocks(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    cfg = AppConfig(
        **{
            "global": GlobalConfig(
                db_path=str(tmp_path / "cultural.db"),
                default_delay_seconds=0.0,
            ),
            "ollama": OllamaConfig(base_url="http://127.0.0.1:11434", model="qwen2.5:3b"),
        }
    )

    # Mock Tavily Search API returning diverse domains
    respx.post("https://api.tavily.com/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"url": "https://disbud.baliprov.go.id/banten-canang"},
                    {"url": "https://jurnal.isi-dps.ac.id/gagal"},
                ]
            },
        )
    )
    respx.get("https://disbud.baliprov.go.id/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://jurnal.isi-dps.ac.id/robots.txt").mock(return_value=httpx.Response(404))

    article_html = """
    <html><head><title>Canang Sari dalam Tradisi Bali</title></head>
    <body><article>
      <h1>Canang Sari dalam Tradisi Bali</h1>
      <p>
        Canang sari adalah salah satu bentuk banten atau sarana persembahan harian
        masyarakat Hindu di Bali. Canang sari terbuat dari janur kelapa yang dibentuk
        menjadi wadah kecil dan diisi dengan berbagai bunga berwarna-warni serta porosan.
        Sarana ini melambangkan rasa syukur kepada Ida Sang Hyang Widhi Wasa.
      </p>
    </article></body></html>
    """
    respx.get("https://disbud.baliprov.go.id/banten-canang").mock(
        return_value=httpx.Response(200, text=article_html)
    )
    respx.get("https://jurnal.isi-dps.ac.id/gagal").mock(
        return_value=httpx.Response(404)
    )

    ollama_json = {
        "is_relevant": True,
        "entities": [
            {
                "name": "Canang Sari",
                "entity_type": "object",
                "category": "Tradisi",
                "description": "Sarana persembahan harian masyarakat Hindu di Bali.",
                "cultural_context": "Melambangkan rasa syukur.",
                "location": "Bali",
                "attributes": {"bahan": "janur kelapa, bunga, porosan"},
                "evidence_quote": "Canang sari terbuat dari janur kelapa yang dibentuk menjadi wadah kecil.",
            }
        ],
    }
    respx.post("http://127.0.0.1:11434/api/generate").mock(
        return_value=httpx.Response(200, json={"response": json.dumps(ollama_json)})
    )

    with Database(cfg.global_cfg.db_path) as db:
        stats = collect_cultural_dataset(
            db=db,
            config=cfg,
            limit=5,
            queries=("banten canang sari bali",),
        )
        assert stats["discovered"] == 2
        assert stats["scraped"] == 1
        assert stats["relevant_pages"] == 1
        assert stats["entities_saved"] == 1

        repo = CulturalRepository(db)
        ent = repo.get_entity("canang-sari")
        assert ent is not None
        assert ent["entity_type"] == "object"

        # Second run with same URLs must skip already-collected URL
        stats2 = collect_cultural_dataset(
            db=db,
            config=cfg,
            limit=5,
            queries=("banten canang sari bali",),
        )
        assert stats2["skipped_existing"] == 1


@respx.mock
def test_discover_from_sitemap() -> None:
    sitemap_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://example.com/bali/subak/</loc></url>
      <url><loc>https://example.com/bali/lontar/</loc></url>
    </urlset>
    """
    respx.get("https://example.com/sitemap.xml").mock(
        return_value=httpx.Response(200, text=sitemap_xml)
    )
    urls = discover_from_sitemap(sitemap_url="https://example.com/sitemap.xml", limit=5)
    assert len(urls) == 2
    assert urls[0].url == "https://example.com/bali/subak"


@respx.mock
def test_discover_from_tavily_search(monkeypatch) -> None:
    from newsbot.cultural.discovery import discover_from_search

    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    respx.post("https://api.tavily.com/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"url": "https://disbud.baliprov.go.id/banten"},
                    {"url": "https://jurnal.isi-dps.ac.id/index.php/mudra/article/1"},
                ]
            },
        )
    )
    urls = discover_from_search(queries=("banten bali",), limit_per_query=5)
    assert [u.url for u in urls] == [
        "https://disbud.baliprov.go.id/banten",
        "https://jurnal.isi-dps.ac.id/index.php/mudra/article/1",
    ]


@respx.mock
def test_extractor_handles_code_fences_list_attributes_and_malformed_json() -> None:
    from newsbot.cultural.extractor import CulturalExtractor

    fenced_response = """```json
    {
      "is_relevant": true,
      "entities": [
        {
          "name": "Canang Sari",
          "entity_type": "object",
          "category": "Tradisi",
          "attributes": {"components": ["janur", "bunga", "porosan"]},
          "evidence_quote": "Canang sari terbuat dari janur."
        }
      ]
    }
    ```"""
    respx.post("http://127.0.0.1:11434/api/generate").mock(
        side_effect=[
            httpx.Response(200, json={"response": fenced_response}),
            httpx.Response(200, json={"response": '{"is_relevant": true, "entities": [{"name": "Unterminated'}),
        ]
    )

    with CulturalExtractor() as ext:
        res1 = ext.extract(title="Canang", url="https://example.com/1", text="Canang sari terbuat dari janur.")
        assert res1.is_relevant is True
        assert res1.entities[0].attributes["components"] == '["janur", "bunga", "porosan"]'

        res2 = ext.extract(title="Broken", url="https://example.com/2", text="Some text")
        assert res2.is_relevant is False
        assert res2.entities == []
