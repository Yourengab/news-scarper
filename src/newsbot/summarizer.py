"""Local Ollama AI article summarizer with fallback hierarchy."""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from newsbot.config import AppConfig, OllamaConfig
from newsbot.logging_setup import log_kv
from newsbot.store.db import Database

logger = logging.getLogger(__name__)

MAX_INPUT_CHARS = 12000
MAX_CHUNKS = 3
FALLBACK_UNAVAILABLE_TEXT = "Ringkasan tidak tersedia."

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

PROMPT_TEMPLATE = """Ringkas artikel berikut ke dalam SATU paragraf berisi 2 hingga 4 kalimat.
Aturan ketat:
- WAJIB menjawab dalam bahasa Indonesia yang natural dan mudah dibaca. Bahasa artikel sumber tidak menentukan bahasa output; meskipun artikel asli berbahasa Inggris atau bahasa lain, output tetap harus berbahasa Indonesia.
- Jangan menyalin kalimat bahasa Inggris dari artikel, kecuali nama resmi, istilah teknis, atau kutipan yang memang perlu dipertahankan.
- Jelaskan topik utama, apa yang terjadi, pihak/organisasi/teknologi penting yang terlibat, serta implikasi penting jika didukung oleh isi artikel.
- Jangan mengarang fakta, angka, tanggal, atau atribusi, dan jangan menambahkan opini pribadi.
- Jangan gunakan frasa pembuka seperti "Artikel ini membahas" atau sejenisnya.
- Kembalikan HANYA teks ringkasan tanpa judul markdown, poin-poin, atau komentar tambahan.

Judul: {title}
Teks Artikel:
{text}
"""


def _extractive_fallback(text: str, max_sentences: int = 3) -> str:
    """Return the first few sentences of text as a local extractive fallback."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return ""
    sentences = _SENTENCE_SPLIT_RE.split(cleaned)
    selected = " ".join(sentences[:max_sentences]).strip()
    if len(selected) > 500:
        selected = selected[:497].rstrip() + "..."
    return selected


def _split_text_chunks(text: str, chunk_size: int = MAX_INPUT_CHARS, max_chunks: int = MAX_CHUNKS) -> list[str]:
    """Split long text into bounded chunks."""
    if len(text) <= chunk_size:
        return [text]
    chunks: list[str] = []
    for i in range(0, len(text), chunk_size):
        chunks.append(text[i : i + chunk_size])
        if len(chunks) >= max_chunks:
            break
    return chunks


class OllamaSummarizer:
    """Client for local Ollama HTTP API."""

    def __init__(self, cfg: OllamaConfig, client: httpx.Client | None = None) -> None:
        self.cfg = cfg
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=cfg.base_url.rstrip("/"),
            timeout=cfg.timeout,
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> OllamaSummarizer:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def is_available(self) -> bool:
        """Check if Ollama server is reachable."""
        try:
            resp = self._client.get("/api/tags", timeout=5.0)
            ok = resp.status_code == 200
            log_kv(
                logger,
                logging.INFO if ok else logging.WARNING,
                "ollama_availability_check",
                available=ok,
                status_code=resp.status_code,
                model=self.cfg.model,
            )
            return ok
        except Exception as exc:
            log_kv(
                logger,
                logging.WARNING,
                "ollama_availability_check",
                available=False,
                error=str(exc),
                model=self.cfg.model,
            )
            return False

    def _call_generate(self, prompt: str) -> str:
        """Send a single generation request to Ollama and validate the response."""
        resp = self._client.post(
            "/api/generate",
            json={
                "model": self.cfg.model,
                "prompt": prompt,
                "stream": False,
                "options": {
                    "num_ctx": self.cfg.num_ctx,
                    "num_predict": self.cfg.num_predict,
                },
            },
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError("Malformed Ollama response: expected JSON object")
        summary = (data.get("response") or "").strip()
        if not summary:
            raise ValueError("Empty summary returned by Ollama")
        return summary

    def summarize(self, title: str, text: str) -> str:
        """Summarize article text in Indonesian, handling long inputs via chunking."""
        cleaned = (text or "").strip()
        if not cleaned:
            raise ValueError("Article text is empty")

        if len(cleaned) <= MAX_INPUT_CHARS:
            return self._call_generate(PROMPT_TEMPLATE.format(title=title, text=cleaned))

        log_kv(
            logger,
            logging.INFO,
            "summarization_long_article_chunked",
            title=title,
            original_chars=len(cleaned),
            max_chunk_chars=MAX_INPUT_CHARS,
        )
        chunks = _split_text_chunks(cleaned, MAX_INPUT_CHARS, MAX_CHUNKS)
        partial_summaries = [
            self._call_generate(PROMPT_TEMPLATE.format(title=title, text=chunk))
            for chunk in chunks
        ]
        if len(partial_summaries) == 1:
            return partial_summaries[0]

        combined = "\n".join(partial_summaries)
        return self._call_generate(PROMPT_TEMPLATE.format(title=title, text=combined))


def _apply_fallback(
    *,
    db: Database,
    article_id: int,
    model: str,
    content_hash: str | None,
    rss_summary: str,
    content_text: str,
    reason: str,
) -> str:
    """Apply fallback hierarchy and persist result. Returns 'fallback' or 'failed'."""
    rss_clean = (rss_summary or "").strip()
    if rss_clean:
        db.save_article_summary(
            article_id=article_id,
            summary=rss_clean,
            model=model,
            content_hash=content_hash,
            status="fallback",
        )
        log_kv(
            logger,
            logging.WARNING,
            "summarization_fallback",
            article_id=article_id,
            source="rss_summary",
            reason=reason,
        )
        return "fallback"

    extractive = _extractive_fallback(content_text)
    if extractive:
        db.save_article_summary(
            article_id=article_id,
            summary=extractive,
            model=model,
            content_hash=content_hash,
            status="fallback",
        )
        log_kv(
            logger,
            logging.WARNING,
            "summarization_fallback",
            article_id=article_id,
            source="extractive",
            reason=reason,
        )
        return "fallback"

    db.save_article_summary(
        article_id=article_id,
        summary=FALLBACK_UNAVAILABLE_TEXT,
        model=model,
        content_hash=content_hash,
        status="failed",
    )
    log_kv(
        logger,
        logging.ERROR,
        "summarization_failed",
        article_id=article_id,
        reason=reason,
    )
    return "failed"


def run_summarize(
    *,
    db: Database,
    config: AppConfig,
    run_id: int,
    client: httpx.Client | None = None,
) -> dict[str, int]:
    """Summarize extracted articles for a specific run_id using Ollama with fallback."""
    stats = {"total": 0, "success": 0, "reused": 0, "fallback": 0, "failed": 0}
    articles = db.get_extracted_articles_for_run(run_id)
    if not articles:
        return stats

    stats["total"] = len(articles)
    model = config.ollama.model

    with OllamaSummarizer(config.ollama, client=client) as summarizer:
        ollama_up = summarizer.is_available()

        for row in articles:
            article_id = int(row["id"])
            content_hash = row["content_hash"]

            if db.has_valid_summary(article_id, model, content_hash):
                stats["reused"] += 1
                log_kv(
                    logger,
                    logging.INFO,
                    "summary_reused",
                    article_id=article_id,
                    model=model,
                )
                continue

            content_text = (row["content_text"] or "").strip()
            rss_summary = (row["rss_summary"] or "").strip()

            if not ollama_up:
                outcome = _apply_fallback(
                    db=db,
                    article_id=article_id,
                    model=model,
                    content_hash=content_hash,
                    rss_summary=rss_summary,
                    content_text=content_text,
                    reason="ollama_unavailable",
                )
                stats[outcome] += 1
                continue

            log_kv(
                logger,
                logging.INFO,
                "summarization_started",
                article_id=article_id,
                model=model,
            )
            try:
                summary_text = summarizer.summarize(row["title"], content_text or rss_summary)
                db.save_article_summary(
                    article_id=article_id,
                    summary=summary_text,
                    model=model,
                    content_hash=content_hash,
                    status="success",
                )
                stats["success"] += 1
                log_kv(
                    logger,
                    logging.INFO,
                    "summarization_completed",
                    article_id=article_id,
                    model=model,
                    chars=len(summary_text),
                )
            except Exception as exc:
                outcome = _apply_fallback(
                    db=db,
                    article_id=article_id,
                    model=model,
                    content_hash=content_hash,
                    rss_summary=rss_summary,
                    content_text=content_text,
                    reason=str(exc),
                )
                stats[outcome] += 1

    return stats
