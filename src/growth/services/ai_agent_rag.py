"""Servicio RAG ligero sobre PostgreSQL + embeddings locales de Ollama."""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.growth.models.ai_agent import GrowthAiKnowledgeChunk
from src.growth.services.ai_agent_security import redact_sensitive_data, sanitize_external_listing_text
from src.growth.services.ollama_inference_service import (
    OllamaInferenceService,
    cosine_similarity,
    deterministic_local_embedding,
)

DEFAULT_MLM_PLAYBOOKS: list[dict[str, str]] = [
    {
        "doc_key": "mlm_pricing_margin_rule",
        "category": "pricing",
        "title": "Regla de rentabilidad mínima en Mercado Libre México",
        "content_text": (
            "Nunca igualar el precio de un competidor si el margen neto resulta menor al margen mínimo "
            "por SKU después de restar costo de adquisición, comisión MLM, envío por rango de peso e IVA/ISR."
        ),
    },
    {
        "doc_key": "mlm_listing_conversion_rule",
        "category": "listings",
        "title": "Buenas prácticas de conversión y catálogo MLM",
        "content_text": (
            "Publicaciones con título claro menor a 60 caracteres, marca y modelo verificados, mínimo 6 fotos "
            "con fondo blanco en portada y ficha técnica completa convierten mejor que rebajar precio sin optimizar."
        ),
    },
    {
        "doc_key": "mlm_ads_attribution_rule",
        "category": "advertising",
        "title": "Control de ACOS y protección de stock en Product Ads",
        "content_text": (
            "Diferenciar siempre ventas atribuidas a publicidad de ventas orgánicas totales. Pausar o reducir pujas "
            "si ACOS supera el margen neto pre-publicidad o si el inventario tiene menos de 7 días de cobertura."
        ),
    },
]


class AiAgentKnowledgeService:
    """Indexa y recupera conocimiento operativo interno mediante embeddings locales."""

    def __init__(self, inference_service: OllamaInferenceService | None = None) -> None:
        self._inference = inference_service or OllamaInferenceService()

    async def ensure_default_playbooks(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        ollama_base_url: str,
        embedding_model: str,
        strict_local_only: bool = True,
    ) -> list[GrowthAiKnowledgeChunk]:
        existing = (
            await db.execute(
                select(GrowthAiKnowledgeChunk).where(GrowthAiKnowledgeChunk.company_id == company_id)
            )
        ).scalars().all()
        if existing:
            return list(existing)

        created: list[GrowthAiKnowledgeChunk] = []
        for doc in DEFAULT_MLM_PLAYBOOKS:
            chunk = await self.upsert_chunk(
                db,
                company_id=company_id,
                doc_key=doc["doc_key"],
                category=doc["category"],
                title=doc["title"],
                content_text=doc["content_text"],
                ollama_base_url=ollama_base_url,
                embedding_model=embedding_model,
                strict_local_only=strict_local_only,
            )
            created.append(chunk)
        return created

    async def upsert_chunk(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        doc_key: str,
        category: str,
        title: str,
        content_text: str,
        ollama_base_url: str,
        embedding_model: str,
        strict_local_only: bool = True,
    ) -> GrowthAiKnowledgeChunk:
        safe_title = sanitize_external_listing_text(title, max_length=180).sanitized_text
        safe_body = redact_sensitive_data(content_text).strip()[:3000]
        content_hash = hashlib.sha256(f"{safe_title}\n{safe_body}".encode("utf-8")).hexdigest()

        emb_res = await self._inference.generate_embedding(
            base_url=ollama_base_url,
            embedding_model=embedding_model,
            text=f"{safe_title}. {safe_body}",
            strict_local_only=strict_local_only,
        )

        stmt = select(GrowthAiKnowledgeChunk).where(
            GrowthAiKnowledgeChunk.company_id == company_id,
            GrowthAiKnowledgeChunk.doc_key == doc_key,
        )
        row = (await db.execute(stmt)).scalar_one_or_none()
        if row is None:
            row = GrowthAiKnowledgeChunk(
                company_id=company_id,
                doc_key=doc_key,
                category=category,
                title=safe_title,
                content_text=safe_body,
                embedding_vector=emb_res.vector,
                embedding_model=emb_res.model_name,
                content_hash=content_hash,
            )
            db.add(row)
        else:
            row.category = category
            row.title = safe_title
            row.content_text = safe_body
            row.embedding_vector = emb_res.vector
            row.embedding_model = emb_res.model_name
            row.content_hash = content_hash

        await db.flush()
        return row

    async def retrieve_relevant_chunks(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        query_text: str,
        ollama_base_url: str,
        embedding_model: str,
        top_k: int = 3,
        strict_local_only: bool = True,
    ) -> list[dict[str, Any]]:
        chunks = (
            await db.execute(
                select(GrowthAiKnowledgeChunk).where(GrowthAiKnowledgeChunk.company_id == company_id)
            )
        ).scalars().all()
        if not chunks:
            return []

        query_emb = await self._inference.generate_embedding(
            base_url=ollama_base_url,
            embedding_model=embedding_model,
            text=query_text,
            strict_local_only=strict_local_only,
        )

        scored: list[tuple[float, GrowthAiKnowledgeChunk]] = []
        for ch in chunks:
            stored_vec = list(ch.embedding_vector or [])
            if len(stored_vec) == len(query_emb.vector):
                sim = cosine_similarity(query_emb.vector, stored_vec)
            else:
                # Si cambió dimensión del modelo respecto al snapshot guardado, comparar con BoW local homogéneo
                sim = cosine_similarity(
                    deterministic_local_embedding(query_text),
                    deterministic_local_embedding(f"{ch.title}. {ch.content_text}"),
                )
            scored.append((sim, ch))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            {
                "doc_key": ch.doc_key,
                "category": ch.category,
                "title": ch.title,
                "content_text": ch.content_text,
                "similarity": sim,
                "embedding_model": ch.embedding_model,
            }
            for sim, ch in scored[:top_k]
        ]
