"""Cliente Ollama especializado para Listing Optimizer (con respaldo seguro sin alucinaciones)."""

from __future__ import annotations

import json
import logging
import os
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.growth.services.listing_audit_engine import sanitize_title_policy
from src.models.ai import AISettings

logger = logging.getLogger(__name__)


class OllamaListingOptimizerClient:
    """Ejecuta análisis semántico y generación controlada vía Ollama local (o respaldo verificable)."""

    DEFAULT_OLLAMA_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    DEFAULT_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")

    def __init__(self, http_transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http_transport = http_transport

    async def _resolve_endpoint_and_model(
        self,
        db: AsyncSession,
        company_id: UUID,
    ) -> tuple[str, str, float]:
        stmt = select(AISettings).where(AISettings.company_id == company_id, AISettings.is_active.is_(True))
        ai_cfg = (await db.execute(stmt)).scalar_one_or_none()
        if ai_cfg is not None and ai_cfg.provider == "local_ollama":
            base = (ai_cfg.base_url or self.DEFAULT_OLLAMA_URL).rstrip("/")
            model = ai_cfg.model_name or self.DEFAULT_MODEL
            temp = min(float(ai_cfg.temperature or 0.2), 0.4)
            return base, model, temp
        return self.DEFAULT_OLLAMA_URL.rstrip("/"), self.DEFAULT_MODEL, 0.2

    @staticmethod
    def _build_system_prompt() -> str:
        return (
            "Eres un especialista senior en SEO y conversión para Mercado Libre México (MLM).\n"
            "REGLAS INQUEBRANTABLES:\n"
            "1. Usa ÚNICAMENTE los datos verificados en `verified_facts`.\n"
            "2. NUNCA inventes especificaciones técnicas, medidas, materiales, compatibilidades, garantías ni certificaciones.\n"
            "3. Respetar políticas de Mercado Libre: títulos de máximo 60 caracteres, sin MAYÚSCULAS sostenidas, "
            "sin palabras promocionales ('oferta', 'envío gratis', 'mejor precio', 'descuento', 'regalo'), sin emojis, "
            "sin HTML, teléfonos, WhatsApp, correos ni enlaces externos.\n"
            "4. Responde EXCLUSIVAMENTE en JSON válido con las llaves exactas:\n"
            "   semantic_analysis (dict: buyer_intent, clarity_score_0_100, conversion_blockers, strengths),\n"
            "   quality_evaluation (dict: summary, conversion_readiness),\n"
            "   classification (string: excellent | good | needs_improvement | critical_errors),\n"
            "   primary_title (string <= 60 chars),\n"
            "   alternative_titles (list de dicts {title, focus}),\n"
            "   optimized_description (string texto plano estructurado),\n"
            "   keyword_opportunities (list de strings),\n"
            "   photo_recommendations (list de strings),\n"
            "   optimization_proposals (list de strings)."
        )

    @staticmethod
    def _deterministic_grounded_fallback(
        *,
        verified_facts: dict[str, Any],
        audits: dict[str, Any],
        trends_keywords: list[str],
        model_name: str,
    ) -> dict[str, Any]:
        """Genera propuesta conservadora 100% basada en hechos verificados si Ollama no responde."""
        orig_title = verified_facts.get("title") or "Producto"
        attrs = verified_facts.get("attributes") or {}
        erp = verified_facts.get("erp") or {}

        brand = attrs.get("BRAND") or erp.get("brand")
        model = attrs.get("MODEL") or erp.get("model")
        color = attrs.get("COLOR")

        base_clean, _ = sanitize_title_policy(orig_title, orig_title)
        parts = [p for p in [base_clean, brand if brand and brand.lower() not in base_clean.lower() else None, model if model and model.lower() not in base_clean.lower() else None, color if color and color.lower() not in base_clean.lower() else None] if p]
        primary, _ = sanitize_title_policy(" ".join(parts), base_clean)

        alt_titles: list[dict[str, Any]] = []
        if brand and model:
            t_bm, _ = sanitize_title_policy(f"{brand} {model} {base_clean}", primary)
            alt_titles.append({"title": t_bm, "focus": "marca_y_modelo"})
        if color:
            t_col, _ = sanitize_title_policy(f"{base_clean} Color {color}", primary)
            alt_titles.append({"title": t_col, "focus": "atributo_color"})
        if not alt_titles:
            alt_titles.append({"title": primary, "focus": "limpieza_politicas_mlm"})

        orig_desc = (verified_facts.get("description") or "").strip()
        attr_bullets = "\n".join(f"- {k}: {v}" for k, v in attrs.items())
        sections = [primary]
        if orig_desc:
            sections.append(f"\nDescripción del producto:\n{orig_desc}")
        if attr_bullets:
            sections.append(f"\nEspecificaciones verificadas:\n{attr_bullets}")
        sections.append("\nNota: Completa cualquier atributo faltante únicamente con información confirmada del fabricante.")
        desc_out = "\n".join(sections).strip()

        blockers = []
        for k in ("title_audit", "description_audit", "pictures_audit"):
            blockers.extend((audits.get(k) or {}).get("issues") or [])
        blockers.extend(audits.get("incomplete_info_flags") or [])

        return {
            "provider": "deterministic_fallback",
            "model_name": model_name,
            "semantic_analysis": {
                "buyer_intent": "búsqueda directa de producto por tipo/marca verificada",
                "clarity_score_0_100": int(audits.get("overall_quality_score") or 50),
                "conversion_blockers": blockers[:6],
                "strengths": [f"{len(attrs)} atributo(s) verificado(s) presente(s)"],
            },
            "quality_evaluation": {
                "summary": f"Calidad actual {audits.get('overall_quality_score', 0)}/100; optimización basada en reglas MLM y hechos verificados.",
                "conversion_readiness": audits.get("quality_classification", "needs_improvement"),
            },
            "classification": audits.get("quality_classification", "needs_improvement"),
            "primary_title": primary,
            "alternative_titles": alt_titles,
            "optimized_description": desc_out,
            "keyword_opportunities": trends_keywords[:8],
            "photo_recommendations": [
                "Colocar imagen principal de mayor resolución con fondo blanco limpio (#FFFFFF).",
                "Incluir tomas de detalle técnico, ángulos laterales y empaque real (mínimo 6 fotos >= 1200x1200px).",
            ],
            "optimization_proposals": blockers[:5],
        }

    async def generate_optimization(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        verified_facts: dict[str, Any],
        audits: dict[str, Any],
        trends_keywords: list[str],
    ) -> dict[str, Any]:
        """Invoca Ollama (/api/chat o /v1/chat/completions) y hace fallback seguro si no está disponible."""
        base_url, model_name, temperature = await self._resolve_endpoint_and_model(db, company_id)

        user_payload = {
            "verified_facts": {
                "title": verified_facts.get("title"),
                "description": verified_facts.get("description"),
                "attributes": verified_facts.get("attributes"),
                "condition": verified_facts.get("condition"),
                "warranty": verified_facts.get("warranty"),
                "erp": verified_facts.get("erp"),
            },
            "audits_summary": {
                "overall_quality_score": audits.get("overall_quality_score"),
                "quality_classification": audits.get("quality_classification"),
                "title_issues": (audits.get("title_audit") or {}).get("issues"),
                "description_issues": (audits.get("description_audit") or {}).get("issues"),
                "pictures_issues": (audits.get("pictures_audit") or {}).get("issues"),
                "incomplete_info_flags": audits.get("incomplete_info_flags"),
                "publication_errors": audits.get("publication_errors"),
                "authorized_trend_keywords": trends_keywords[:10],
            },
        }

        system_prompt = self._build_system_prompt()
        user_msg = json.dumps(user_payload, ensure_ascii=False)

        is_openai_compat = base_url.endswith("/v1")
        endpoint = f"{base_url}/chat/completions" if is_openai_compat else f"{base_url}/api/chat"
        if is_openai_compat:
            req_body: dict[str, Any] = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_msg},
                ],
                "temperature": temperature,
                "response_format": {"type": "json_object"},
            }
        else:
            req_body = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_msg},
                ],
                "stream": False,
                "format": "json",
                "options": {"temperature": temperature},
            }

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(30.0),
                trust_env=False,
                transport=self._http_transport,
            ) as client:
                resp = await client.post(endpoint, json=req_body)
                if resp.status_code != 200:
                    logger.warning("Ollama devolvió HTTP %s; usando respaldo determinista.", resp.status_code)
                    return self._deterministic_grounded_fallback(
                        verified_facts=verified_facts,
                        audits=audits,
                        trends_keywords=trends_keywords,
                        model_name=model_name,
                    )
                raw = resp.json()
                if is_openai_compat:
                    content_str = str((((raw.get("choices") or [{}])[0]).get("message") or {}).get("content") or "{}")
                else:
                    content_str = str((raw.get("message") or {}).get("content") or "{}")
                parsed = json.loads(content_str)
                if not isinstance(parsed, dict) or not parsed.get("primary_title"):
                    raise ValueError("Respuesta JSON de Ollama incompleta")
                return {
                    "provider": "ollama",
                    "model_name": str(raw.get("model") or model_name),
                    "semantic_analysis": parsed.get("semantic_analysis") or {},
                    "quality_evaluation": parsed.get("quality_evaluation") or {},
                    "classification": str(parsed.get("classification") or audits.get("quality_classification", "needs_improvement")),
                    "primary_title": str(parsed.get("primary_title") or ""),
                    "alternative_titles": list(parsed.get("alternative_titles") or []),
                    "optimized_description": str(parsed.get("optimized_description") or ""),
                    "keyword_opportunities": list(parsed.get("keyword_opportunities") or []),
                    "photo_recommendations": list(parsed.get("photo_recommendations") or []),
                    "optimization_proposals": list(parsed.get("optimization_proposals") or []),
                }
        except Exception as exc:
            logger.info("Ollama no accesible o inválido (%s); usando respaldo determinista verificable.", exc)
            return self._deterministic_grounded_fallback(
                verified_facts=verified_facts,
                audits=audits,
                trends_keywords=trends_keywords,
                model_name=model_name,
            )
