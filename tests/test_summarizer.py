import json
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import ValidationError

from newsbot.config import AppConfig, GlobalConfig, OllamaConfig, SourceConfig
from newsbot.store.db import Database
from newsbot.summarizer import FALLBACK_UNAVAILABLE_TEXT, MAX_INPUT_CHARS, run_summarize


def _make_config(tmp_path: Path, model: str = "qwen3:4b") -> AppConfig:
    return AppConfig(
        **{
            "global": GlobalConfig(db_path=str(tmp_path / "test.db")),
            "sources": [SourceConfig(name="TestSrc", feed_url="https://example.com/rss")],
            "ollama": OllamaConfig(base_url="http://127.0.0.1:11434", model=model, timeout=10.0),
        }
    )


def _insert_extracted_article(
    db: Database,
    source_id: int,
    run_id: int,
    url: str = "https://example.com/a1",
    title: str = "AI News",
    text: str = "Full article text about AI in Python.",
    rss_summary: str = "RSS summary text.",
    content_hash: str = "hash1",
) -> int:
    aid = db.insert_article(
        source_id=source_id,
        run_id=run_id,
        url_original=url,
        url_canonical=url,
        title=title,
        title_norm=title.lower(),
        rss_summary=rss_summary,
        published_at="2026-12-09T05:00:00+00:00",
        status="extracted",
    )
    assert aid is not None
    db.update_article_status(aid, status="extracted", run_id=run_id, content_hash=content_hash)
    if text:
        db.save_article_content(aid, text)
    return aid


@respx.mock
def test_summarizer_success_and_reuse_and_regeneration(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path, model="qwen3:4b")
    respx.get("http://127.0.0.1:11434/api/tags").mock(return_value=httpx.Response(200, json={"models": []}))
    gen_route = respx.post("http://127.0.0.1:11434/api/generate").mock(
        return_value=httpx.Response(
            200,
            json={"response": "Pengembangan AI dengan Python terus meningkat pesat di berbagai sektor."},
        )
    )

    with Database(cfg.global_cfg.db_path) as db:
        sids = db.sync_sources(cfg.sources)
        run_id = db.start_run()
        aid = _insert_extracted_article(db, sids["TestSrc"], run_id)

        stats1 = run_summarize(db=db, config=cfg, run_id=run_id)
        assert stats1 == {"total": 1, "success": 1, "reused": 0, "fallback": 0, "failed": 0}
        assert gen_route.call_count == 1

        sent_payload = json.loads(gen_route.calls[0].request.content.decode("utf-8"))
        assert sent_payload["model"] == "qwen3:4b"
        assert sent_payload["stream"] is False
        assert sent_payload["options"] == {"num_ctx": 4096, "num_predict": 300}
        assert "WAJIB menjawab dalam bahasa Indonesia" in sent_payload["prompt"]

        row = db.get_article_summary(aid)
        assert row is not None
        assert row["status"] == "success"
        assert "Python" in row["summary"]

        # Second run with same model & content_hash -> reused, no new Ollama call
        stats2 = run_summarize(db=db, config=cfg, run_id=run_id)
        assert stats2 == {"total": 1, "success": 0, "reused": 1, "fallback": 0, "failed": 0}
        assert gen_route.call_count == 1

        # Change model -> regenerates
        cfg_v2 = _make_config(tmp_path, model="qwen3:8b")
        stats3 = run_summarize(db=db, config=cfg_v2, run_id=run_id)
        assert stats3["success"] == 1
        assert gen_route.call_count == 2

        # Change content_hash -> regenerates
        db.update_article_status(aid, status="extracted", run_id=run_id, content_hash="hash2")
        stats4 = run_summarize(db=db, config=cfg_v2, run_id=run_id)
        assert stats4["success"] == 1
        assert gen_route.call_count == 3


@respx.mock
def test_summarizer_empty_and_invalid_response_triggers_fallback(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    respx.get("http://127.0.0.1:11434/api/tags").mock(return_value=httpx.Response(200, json={"models": []}))
    respx.post("http://127.0.0.1:11434/api/generate").mock(
        side_effect=[
            httpx.Response(200, json={"response": "   "}),
            httpx.Response(200, text="not-json"),
        ]
    )

    with Database(cfg.global_cfg.db_path) as db:
        sids = db.sync_sources(cfg.sources)
        run_id = db.start_run()
        a1 = _insert_extracted_article(db, sids["TestSrc"], run_id, url="https://example.com/1", rss_summary="RSS 1")
        a2 = _insert_extracted_article(
            db, sids["TestSrc"], run_id, url="https://example.com/2", rss_summary="", text="Kalimat pertama. Kalimat kedua."
        )

        stats = run_summarize(db=db, config=cfg, run_id=run_id)
        assert stats["fallback"] == 2
        assert db.get_article_summary(a1)["summary"] == "RSS 1"
        assert "Kalimat pertama." in db.get_article_summary(a2)["summary"]


@respx.mock
def test_summarizer_connection_failure_and_timeout_and_no_content(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    respx.get("http://127.0.0.1:11434/api/tags").mock(side_effect=httpx.ConnectError("Connection refused"))

    with Database(cfg.global_cfg.db_path) as db:
        sids = db.sync_sources(cfg.sources)
        run_id = db.start_run()
        a1 = _insert_extracted_article(db, sids["TestSrc"], run_id, url="https://example.com/1", rss_summary="", text="")

        stats = run_summarize(db=db, config=cfg, run_id=run_id)
        assert stats["failed"] == 1
        assert db.get_article_summary(a1)["summary"] == FALLBACK_UNAVAILABLE_TEXT

    # Timeout during generate
    respx.reset()
    respx.get("http://127.0.0.1:11434/api/tags").mock(return_value=httpx.Response(200, json={}))
    respx.post("http://127.0.0.1:11434/api/generate").mock(side_effect=httpx.ReadTimeout("Timed out"))

    with Database(cfg.global_cfg.db_path) as db:
        sids = db.sync_sources(cfg.sources)
        run_id2 = db.start_run()
        a2 = _insert_extracted_article(db, sids["TestSrc"], run_id2, url="https://example.com/2", rss_summary="Fallback RSS")
        stats2 = run_summarize(db=db, config=cfg, run_id=run_id2)
        assert stats2["fallback"] == 1
        assert db.get_article_summary(a2)["summary"] == "Fallback RSS"


@respx.mock
def test_summarizer_long_article_chunking(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    respx.get("http://127.0.0.1:11434/api/tags").mock(return_value=httpx.Response(200, json={}))
    gen_route = respx.post("http://127.0.0.1:11434/api/generate").mock(
        return_value=httpx.Response(200, json={"response": "Ringkasan bagian."})
    )

    long_text = "A" * (MAX_INPUT_CHARS + 500)
    with Database(cfg.global_cfg.db_path) as db:
        sids = db.sync_sources(cfg.sources)
        run_id = db.start_run()
        _insert_extracted_article(db, sids["TestSrc"], run_id, text=long_text)
        stats = run_summarize(db=db, config=cfg, run_id=run_id)
        assert stats["success"] == 1
        # 2 chunks + 1 synthesis call = 3 calls
        assert gen_route.call_count == 3


def test_ollama_config_positive_integer_validation() -> None:
    with pytest.raises(ValidationError):
        OllamaConfig(num_ctx=0)
    with pytest.raises(ValidationError):
        OllamaConfig(num_predict=-10)
