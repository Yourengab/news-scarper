"""Ollama LLM structured extractor for Bali cultural entities."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx
from pydantic import BaseModel, Field, field_validator

from newsbot.config import OllamaConfig
from newsbot.logging_setup import log_kv

logger = logging.getLogger(__name__)

MAX_EXTRACTOR_CHARS = 10000

EXTRACTION_PROMPT = """Ekstrak informasi objek/entitas kebudayaan Bali dari teks berikut ke dalam format JSON valid.
Aturan ketat:
- Hanya ekstrak informasi yang benar-benar ada di dalam teks sumber. JANGAN mengarang fakta, tahun, lokasi, atau atribut.
- Jika teks TIDAK membahas kebudayaan Bali (seni, tradisi, adat, sejarah, bahasa, sastra, lontar, arsitektur, kuliner, subak, masyarakat Bali), set "is_relevant": false dan "entities": [].
- Kembalikan HANYA JSON dengan struktur:
{{
  "is_relevant": true,
  "entities": [
    {{
      "name": "Nama entitas budaya",
      "entity_type": "object|practice|tradition|knowledge|person|place|document|artwork|concept",
      "category": "Nama kategori (mis. Seni, Tradisi, Sejarah, Bahasa, Arsitektur, Kuliner, Lingkungan, Sosial, Warisan Budaya)",
      "description": "Ringkasan deskripsi faktual berdasarkan teks",
      "cultural_context": "Konteks budaya jika ada di teks, atau null",
      "location": "Nama lokasi/daerah di Bali jika disebut, atau null",
      "attributes": {{"kunci": "nilai"}},
      "evidence_quote": "Kutipan singkat langsung dari teks yang mendukung entitas ini"
    }}
  ]
}}

Judul: {title}
URL: {url}
Teks:
{text}
"""


class ExtractedEntity(BaseModel):
    name: str = Field(min_length=1)
    entity_type: str = "concept"
    category: str = "Warisan Budaya"
    description: str | None = None
    cultural_context: str | None = None
    location: str | None = None
    attributes: dict[str, str] = Field(default_factory=dict)
    evidence_quote: str = ""

    @field_validator("attributes", mode="before")
    @classmethod
    def _normalize_attributes(cls, raw: Any) -> dict[str, str]:
        if not isinstance(raw, dict):
            return {}
        normalized: dict[str, str] = {}
        for k, v in raw.items():
            if v is None:
                continue
            key = str(k).strip()
            if not key:
                continue
            if isinstance(v, list):
                normalized[key] = json.dumps(v, ensure_ascii=False)
            elif isinstance(v, dict):
                normalized[key] = json.dumps(v, ensure_ascii=False)
            else:
                normalized[key] = str(v).strip()
        return normalized


class ExtractionResult(BaseModel):
    is_relevant: bool = False
    entities: list[ExtractedEntity] = Field(default_factory=list)


def _clean_json_text(raw: str) -> str:
    """Strip markdown code fences and extract the outermost JSON object."""
    text = (raw or "").strip()
    fence_match = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    return text


class CulturalExtractor:
    """Extracts structured Bali cultural entities using local Ollama."""

    def __init__(
        self,
        cfg: OllamaConfig | None = None,
        model_override: str = "qwen2.5:3b",
        client: httpx.Client | None = None,
    ) -> None:
        self.cfg = cfg or OllamaConfig(model=model_override)
        self.model = model_override or self.cfg.model
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=self.cfg.base_url.rstrip("/"),
            timeout=self.cfg.timeout,
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> CulturalExtractor:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def extract(self, *, title: str, url: str, text: str) -> ExtractionResult:
        """Extract and validate cultural entities from scraped page text."""
        trimmed = (text or "").strip()[:MAX_EXTRACTOR_CHARS]
        if not trimmed:
            return ExtractionResult(is_relevant=False, entities=[])

        prompt = EXTRACTION_PROMPT.format(title=title, url=url, text=trimmed)
        try:
            resp = self._client.post(
                "/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "format": "json",
                    "stream": False,
                    "options": {
                        "num_ctx": self.cfg.num_ctx,
                        "num_predict": max(self.cfg.num_predict, 600),
                    },
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            raw_json = _clean_json_text(payload.get("response") or "")
            parsed = json.loads(raw_json)
            return ExtractionResult.model_validate(parsed)
        except Exception as exc:
            log_kv(
                logger,
                logging.WARNING,
                "cultural_extraction_failed",
                url=url,
                model=self.model,
                error=str(exc),
            )
            return ExtractionResult(is_relevant=False, entities=[])
