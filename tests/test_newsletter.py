from pathlib import Path
from unittest.mock import patch

from newsbot.config import AppConfig, CategoryConfig, GlobalConfig, NotificationConfig, SourceConfig
from newsbot.newsletter import (
    classify_article,
    format_newsletter,
    format_newsletter_html,
    send_newsletter_for_run,
)
from newsbot.store.db import Database


def _make_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        **{
            "global": GlobalConfig(db_path=str(tmp_path / "test.db")),
            "sources": [SourceConfig(name="The Verge", feed_url="https://example.com/rss")],
            "notifications": NotificationConfig(
                smtp_host="smtp.gmail.com",
                smtp_port=587,
                smtp_user="user@gmail.com",
                smtp_password="secret",
                smtp_from="user@gmail.com",
                smtp_to="user@gmail.com",
            ),
        }
    )


def test_newsletter_formatting_and_run_isolation_and_no_duplicate(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    with Database(cfg.global_cfg.db_path) as db:
        sids = db.sync_sources(cfg.sources)
        run1 = db.start_run()
        a_old = db.insert_article(
            source_id=sids["The Verge"],
            run_id=run1,
            url_original="https://example.com/old",
            url_canonical="https://example.com/old",
            title="Old Run Article",
            title_norm="old run article",
            rss_summary="Old summary",
            published_at="2026-12-08T05:00:00+00:00",
            status="extracted",
        )
        assert a_old is not None

        run2 = db.start_run()
        a_new = db.insert_article(
            source_id=sids["The Verge"],
            run_id=run2,
            url_original="https://example.com/new",
            url_canonical="https://example.com/new",
            title="New Run Article",
            title_norm="new run article",
            rss_summary="New RSS",
            published_at="2026-12-09T05:00:00+00:00",
            status="extracted",
        )
        assert a_new is not None
        db.save_article_summary(
            article_id=a_new,
            summary="Ringkasan AI bahasa Indonesia.",
            model="qwen3:4b",
            content_hash="h1",
            status="success",
        )

        stats = {
            "ingest": {"feeds_ok": 1, "feeds_failed": 0, "ingested": 1},
            "select": {"selected": 1},
            "fetch": {"scraped": 1},
            "extract": {"extracted_full": 1, "extracted_rss": 0},
            "summarize": {"total": 1, "success": 1, "reused": 0, "fallback": 0, "failed": 0},
        }

        articles_run2 = db.get_extracted_articles_for_run(run2)
        subject, body = format_newsletter(
            run_id=run2, run_status="success", stats=stats, articles=articles_run2
        )

        assert subject == f"Newsbot Daily Briefing - Run #{run2}"
        assert "New Run Article" in body
        assert "Old Run Article" not in body
        assert "Source: The Verge" in body
        assert "Published: 09 December 2026" in body
        assert "Ringkasan AI bahasa Indonesia." in body
        assert "https://example.com/new" in body
        assert "Articles summarized: 1" in body

        with patch("newsbot.newsletter.send_notification", return_value=True) as mock_send:
            assert send_newsletter_for_run(db=db, config=cfg, run_id=run2, run_status="success", stats=stats)
            assert mock_send.call_count == 1
            # Second call for same run_id must not send duplicate
            assert send_newsletter_for_run(db=db, config=cfg, run_id=run2, run_status="success", stats=stats)
            assert mock_send.call_count == 1


def test_newsletter_empty_digest(tmp_path: Path) -> None:
    subject, body = format_newsletter(
        run_id=99,
        run_status="success",
        stats={"ingest": {"feeds_ok": 1, "feeds_failed": 0, "ingested": 0}},
        articles=[],
    )
    assert subject == "Newsbot Daily Briefing - Run #99"
    assert "No articles were available for this run." in body
    assert "RSS feeds processed: 1" in body

    html = format_newsletter_html(
        run_id=99,
        run_status="success",
        stats={"ingest": {"feeds_ok": 1, "feeds_failed": 0, "ingested": 0}},
        articles=[],
    )
    assert "NEWSBOT DAILY BRIEFING" in html
    assert "No articles were available for this run." in html


def test_classify_article_and_html_rendering() -> None:
    cfg_cats = {
        "ai_ml": CategoryConfig(keywords=["llm", "generative ai", "ai agent"]),
        "global_economy_ai": CategoryConfig(keywords=["macroeconomic", "productivity", "inflation"]),
        "investment_markets": CategoryConfig(keywords=["etf", "stock", "venture capital"]),
        "emerging_tech": CategoryConfig(keywords=["cybersecurity", "open source", "quantum"]),
        "bali_culture_research": CategoryConfig(keywords=["bali", "subak", "lontar", "budaya"]),
        "bisnis": CategoryConfig(keywords=["earnings", "merger"]),
    }

    # 1. AI article
    assert (
        classify_article(
            title="New LLM Agent Framework Released",
            rss_summary="AI agents in Python.",
            ai_summary="Model AI terbaru.",
            config_categories=cfg_cats,
        )
        == "AI & Machine Learning"
    )
    # 2. Global economy article
    assert (
        classify_article(
            title="Federal Reserve Holds Interest Rate Amid Inflation",
            rss_summary="Macroeconomic outlook for 2027.",
            ai_summary="Bank sentral mempertahankan suku bunga.",
            config_categories=cfg_cats,
        )
        == "Global Economy & AI"
    )
    # 3. Economy + AI article
    assert (
        classify_article(
            title="How Generative AI Boosts Macroeconomic Productivity",
            rss_summary="Impact on global labor and GDP.",
            ai_summary="AI meningkatkan produktivitas tenaga kerja global.",
            config_categories=cfg_cats,
        )
        == "Global Economy & AI"
    )
    # 4. Investment article
    assert (
        classify_article(
            title="Tech ETF Inflows Surge as Venture Capital Rebounds",
            rss_summary="Stock and bond markets rally.",
            ai_summary="Investasi pasar modal meningkat.",
            config_categories=cfg_cats,
        )
        == "Investment & Financial Markets"
    )
    # 5. Cybersecurity article
    assert (
        classify_article(
            title="Zero-Day Vulnerability Found in Enterprise VPN",
            rss_summary="Cybersecurity researchers warn of ransomware.",
            ai_summary="Kerentanan keamanan baru ditemukan.",
            config_categories=cfg_cats,
        )
        == "Emerging Technology"
    )
    # 6. Software / open source article
    assert (
        classify_article(
            title="Major Open Source Cloud Database Release",
            rss_summary="Software engineering improvements.",
            ai_summary="Rilis perangkat lunak open source.",
            config_categories=cfg_cats,
        )
        == "Emerging Technology"
    )
    # 7. Bali culture article
    assert (
        classify_article(
            title="Pelestarian Lontar dan Aksara Bali di Era Digital",
            rss_summary="Upaya menjaga warisan budaya dan tradisi.",
            ai_summary="Digitalisasi manuskrip lontar Bali.",
            config_categories=cfg_cats,
        )
        == "Bali Culture & Research"
    )
    # 8. Bali academic research article
    assert (
        classify_article(
            title="Kajian Antropologi Sistem Subak di Bali",
            rss_summary="Penelitian jurnal akademik tentang pertanian tradisional.",
            ai_summary="Riset subak sebagai warisan budaya Bali.",
            config_categories=cfg_cats,
        )
        == "Bali Culture & Research"
    )
    # 9. Bali non-cultural news must NOT go to Bali Culture & Research
    assert (
        classify_article(
            title="Kemacetan Lalu Lintas di Bali Menjelang Akhir Pekan",
            rss_summary="Cuaca cerah di sekitar jalan utama.",
            ai_summary="Arus kendaraan di Bali terpantau padat.",
            config_categories=cfg_cats,
        )
        != "Bali Culture & Research"
    )
    # 10. Unmatched general article -> Other
    assert (
        classify_article(
            title="Local Flower Festival",
            rss_summary="Annual garden event.",
            ai_summary="Festival bunga tahunan.",
            config_categories=cfg_cats,
        )
        == "Other"
    )

    articles = [
        {
            "title": "Zero-Day Vulnerability Found",
            "source_name": "The Verge",
            "published_at": "2026-12-09T05:00:00+00:00",
            "ai_summary": "Kerentanan keamanan baru ditemukan.",
            "rss_summary": "Cybersecurity alert.",
            "url_canonical": "https://example.com/sec",
        }
    ]
    stats = {
        "ingest": {"feeds_ok": 1, "feeds_failed": 0, "ingested": 1},
        "select": {"selected": 1},
        "summarize": {"success": 1, "reused": 0, "fallback": 0, "failed": 0},
    }
    html = format_newsletter_html(
        run_id=10,
        run_status="success",
        stats=stats,
        articles=articles,
        run_timestamp="2026-12-09T06:00:00+00:00",
        config_categories=cfg_cats,
    )
    assert "NEWSBOT DAILY BRIEFING" in html
    assert "style=" in html
    assert "Emerging Technology" in html
    assert "Zero-Day Vulnerability Found" in html
    assert "Baca Artikel" in html
    assert "Generated by Newsbot on 2026-12-09T14:00:00+08:00" in html
