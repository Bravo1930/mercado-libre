"""Servicio orquestador de LISTING OPTIMIZER con auditoría, Ollama y aprobación humana."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import and_, desc, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.integrations.meli.client import GrowthMeliAPIClient
from src.growth.integrations.meli.exceptions import (
    MeliAPIException,
    MeliPermissionDeniedError,
    MeliResourceNotFoundException,
)
from src.growth.models.listing_optimizer import (
    GrowthListingOptimization,
    GrowthListingOptimizationAuditLog,
)
from src.growth.models.meli_integration import GrowthMeliListing
from src.growth.services.listing_audit_engine import (
    CONTACT_OR_LINK_PATTERNS,
    audit_attributes_and_catalog,
    audit_description,
    audit_pictures,
    audit_title,
    detect_publication_errors,
    extract_verified_fact_sheet,
    sanitize_title_policy,
    verify_and_sanitize_proposal,
)
from src.growth.services.ollama_listing_optimizer import OllamaListingOptimizerClient
from src.models.meli_account import MeliAccount
from src.models.product import Product, ProductSKU, ProductVariant

logger = logging.getLogger(__name__)


class ListingOptimizerService:
    """Analiza publicaciones reales en solo lectura, genera propuestas Ollama y gestiona aprobaciones."""

    def __init__(
        self,
        *,
        auth_service: GrowthMeliAuthService | None = None,
        ollama_client: OllamaListingOptimizerClient | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http_transport = http_transport
        self.auth_service = auth_service or GrowthMeliAuthService(http_transport=http_transport)
        self.ollama_client = ollama_client or OllamaListingOptimizerClient()

    async def _resolve_erp_facts(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        meli_item_id: str,
        seller_custom_field: str | None,
    ) -> dict[str, Any]:
        stmt = (
            select(ProductVariant, Product)
            .join(ProductSKU, ProductSKU.variant_id == ProductVariant.id)
            .join(Product, Product.id == ProductVariant.product_id)
            .where(
                ProductSKU.meli_account_id == meli_account_id,
                ProductSKU.meli_item_id == meli_item_id,
            )
        )
        pair = (await db.execute(stmt)).first()
        if pair is None and seller_custom_field:
            stmt2 = (
                select(ProductVariant, Product)
                .join(Product, Product.id == ProductVariant.product_id)
                .where(Product.company_id == company_id, ProductVariant.sku == seller_custom_field)
            )
            pair = (await db.execute(stmt2)).first()

        if pair is None:
            return {}
        variant, product = pair
        return {
            "product_name": product.name,
            "brand": product.brand,
            "model": product.model,
            "variant_name": variant.variant_name,
            "barcode_ean": variant.barcode_ean,
            "attributes": dict(variant.attributes or {}),
        }

    async def analyze_account_listings(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        actor_user_id: UUID | None = None,
        item_ids: list[str] | None = None,
        max_listings: int = 10,
    ) -> dict[str, Any]:
        """Lee publicaciones reales desde API oficial MeLi (solo GET) y genera propuestas auditadas."""
        account = (
            await db.execute(
                select(MeliAccount).where(
                    MeliAccount.id == meli_account_id,
                    MeliAccount.company_id == company_id,
                    MeliAccount.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if account is None:
            raise MeliAPIException("Cuenta de Mercado Libre no encontrada para esta empresa", status_code=404)

        target_ids = list(item_ids or [])
        if not target_ids:
            synced_ids = list(
                (
                    await db.execute(
                        select(GrowthMeliListing.meli_item_id)
                        .where(GrowthMeliListing.meli_account_id == account.id)
                        .order_by(desc(GrowthMeliListing.last_synced_at))
                        .limit(max_listings)
                    )
                )
                .scalars()
                .all()
            )
            target_ids = synced_ids

        cat_attrs_cache: dict[str, list[dict[str, Any]]] = {}
        trends_cache: dict[str, list[str]] = {}
        results: list[GrowthListingOptimization] = []

        async with GrowthMeliAPIClient(
            db=db,
            meli_account_id=account.id,
            company_id=company_id,
            auth_service=self.auth_service,
            http_transport=self._http_transport,
        ) as client:
            if not target_ids:
                search_res = await client.search_item_ids(account.meli_user_id, limit=max_listings)
                target_ids = [str(i) for i in (search_res.get("results") or [])][:max_listings]

            for iid in target_ids[:max_listings]:
                opt = await self._optimize_single_listing(
                    db,
                    client=client,
                    account=account,
                    meli_item_id=iid,
                    actor_user_id=actor_user_id,
                    cat_attrs_cache=cat_attrs_cache,
                    trends_cache=trends_cache,
                )
                results.append(opt)

        await db.flush()
        return {
            "meli_account_id": str(account.id),
            "listings_optimized": len(results),
            "read_only_mode": True,
            "optimizations": [
                {
                    "id": str(o.id),
                    "meli_item_id": o.meli_item_id,
                    "version_number": o.version_number,
                    "overall_quality_score": o.overall_quality_score,
                    "quality_classification": o.quality_classification,
                    "approval_status": o.approval_status,
                }
                for o in results
            ],
        }

    async def _optimize_single_listing(
        self,
        db: AsyncSession,
        *,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        meli_item_id: str,
        actor_user_id: UUID | None,
        cat_attrs_cache: dict[str, list[dict[str, Any]]],
        trends_cache: dict[str, list[str]],
    ) -> GrowthListingOptimization:
        # 1. Lectura en vivo desde API oficial MeLi (GET únicamente)
        item = await client.get_item(meli_item_id)
        try:
            desc_data = await client.get_item_description(meli_item_id)
            orig_desc = str(desc_data.get("plain_text") or desc_data.get("text") or "").strip()
        except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
            orig_desc = ""

        # Salud y recomendaciones oficiales de Mercado Libre
        meli_health_available = False
        meli_recommendations: dict[str, Any] | None = None
        health_data: dict[str, Any] | None = None
        try:
            health_data = await client.get_item_health(meli_item_id)
            actions_data: dict[str, Any] = {}
            try:
                actions_data = await client.get_item_health_actions(meli_item_id)
            except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                actions_data = {}
            meli_health_available = True
            meli_recommendations = {
                "level": health_data.get("level"),
                "score": health_data.get("score"),
                "goals": health_data.get("goals") or [],
                "actions": actions_data.get("actions") or health_data.get("actions") or [],
            }
        except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
            meli_health_available = False
            meli_recommendations = {
                "available": False,
                "notice": "Endpoint oficial /items/{id}/health no disponible o sin permisos para esta cuenta/categoría.",
            }

        category_id = item.get("category_id")
        if category_id:
            if category_id not in cat_attrs_cache:
                try:
                    cat_attrs_cache[category_id] = await client.get_category_attributes(category_id)
                except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                    cat_attrs_cache[category_id] = []
            category_attributes = cat_attrs_cache[category_id]
        else:
            category_attributes = []

        # Tendencias y compatibilidad de catálogo
        trend_key = category_id or "__SITE__"
        if trend_key not in trends_cache:
            try:
                t_raw = await client.get_category_trends(site_id=account.site_id, category_id=category_id)
                trends_cache[trend_key] = [str(t.get("keyword")) for t in t_raw if t.get("keyword")][:15]
            except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                trends_cache[trend_key] = []
        trend_keywords = trends_cache[trend_key]

        title = str(item.get("title") or "")
        try:
            domains = await client.discover_domain(site_id=account.site_id, query=title[:60])
        except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
            domains = []

        try:
            cat_search = await client.search_catalog_products(site_id=account.site_id, query=title[:60], limit=5)
            catalog_candidates = list(cat_search.get("results") or [])
        except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
            catalog_candidates = []

        # 2. Hechos verificados desde ERP (sin inventar atributos)
        erp_facts = await self._resolve_erp_facts(
            db,
            company_id=account.company_id,
            meli_account_id=account.id,
            meli_item_id=meli_item_id,
            seller_custom_field=item.get("seller_custom_field"),
        )
        verified_facts = extract_verified_fact_sheet(item=item, description=orig_desc, erp_facts=erp_facts)

        # 3. Auditorías deterministas
        t_audit = audit_title(
            title,
            brand=verified_facts["attributes"].get("BRAND") or erp_facts.get("brand"),
            model=verified_facts["attributes"].get("MODEL") or erp_facts.get("model"),
        )
        d_audit = audit_description(orig_desc)
        p_audit = audit_pictures(list(item.get("pictures") or []))
        a_audit, catalog_compat, attr_actions, incomplete_flags = audit_attributes_and_catalog(
            item=item,
            category_attributes=category_attributes,
            discovered_domains=domains,
            catalog_candidates=catalog_candidates,
            erp_facts=erp_facts,
        )
        pub_errors = detect_publication_errors(
            item=item,
            title_audit=t_audit,
            desc_audit=d_audit,
            pics_audit=p_audit,
            attr_audit=a_audit,
            health_data=health_data,
        )

        overall_score = int(
            round(
                t_audit["score"] * 0.25
                + d_audit["score"] * 0.25
                + p_audit["score"] * 0.25
                + a_audit["score"] * 0.25
            )
        )
        if any(e.get("severity") == "critical" for e in pub_errors) or overall_score < 45:
            quality_cls = "critical_errors"
        elif overall_score >= 85:
            quality_cls = "excellent"
        elif overall_score >= 65:
            quality_cls = "good"
        else:
            quality_cls = "needs_improvement"

        audits_bundle = {
            "overall_quality_score": overall_score,
            "quality_classification": quality_cls,
            "title_audit": t_audit,
            "description_audit": d_audit,
            "pictures_audit": p_audit,
            "attributes_audit": a_audit,
            "incomplete_info_flags": incomplete_flags,
            "publication_errors": pub_errors,
        }

        # 4. Generación con Ollama + sanitización estricta de políticas y especificaciones
        ai_raw = await self.ollama_client.generate_optimization(
            db,
            company_id=account.company_id,
            verified_facts=verified_facts,
            audits=audits_bundle,
            trends_keywords=trend_keywords,
        )

        verified_proposal = verify_and_sanitize_proposal(
            proposed_title=ai_raw["primary_title"],
            proposed_alternatives=ai_raw["alternative_titles"],
            proposed_description=ai_raw["optimized_description"],
            verified_facts=verified_facts,
        )

        # Combinar palabras clave oficiales (tendencias + atributos faltantes + sugerencias IA)
        keywords = list(dict.fromkeys([*trend_keywords[:8], *(ai_raw.get("keyword_opportunities") or [])]))[:12]

        # Versionamiento: conservar originales y marcar versiones anteriores como históricas
        prev_max = (
            await db.execute(
                select(func.max(GrowthListingOptimization.version_number)).where(
                    GrowthListingOptimization.meli_account_id == account.id,
                    GrowthListingOptimization.meli_item_id == meli_item_id,
                )
            )
        ).scalar_one_or_none() or 0

        await db.execute(
            update(GrowthListingOptimization)
            .where(
                GrowthListingOptimization.meli_account_id == account.id,
                GrowthListingOptimization.meli_item_id == meli_item_id,
                GrowthListingOptimization.is_latest.is_(True),
            )
            .values(is_latest=False)
        )

        synced_listing = (
            await db.execute(
                select(GrowthMeliListing).where(
                    GrowthMeliListing.meli_account_id == account.id,
                    GrowthMeliListing.meli_item_id == meli_item_id,
                )
            )
        ).scalar_one_or_none()

        now = datetime.now(timezone.utc)
        opt = GrowthListingOptimization(
            company_id=account.company_id,
            meli_account_id=account.id,
            listing_id=synced_listing.id if synced_listing else None,
            meli_item_id=meli_item_id,
            version_number=prev_max + 1,
            is_latest=True,
            original_title=title[:255],
            original_description=orig_desc,
            original_pictures=[
                {
                    "id": str(p.get("id") or f"pic_{i}"),
                    "url": str(p.get("secure_url") or p.get("url") or ""),
                    "size": p.get("size"),
                    "max_size": p.get("max_size"),
                }
                for i, p in enumerate(item.get("pictures") or [])
                if isinstance(p, dict)
            ],
            original_attributes=[
                {"id": a.get("id"), "name": a.get("name"), "value_name": a.get("value_name")}
                for a in (item.get("attributes") or [])
                if isinstance(a, dict)
            ],
            original_category_id=category_id,
            original_domain_id=item.get("domain_id"),
            original_catalog_product_id=item.get("catalog_product_id"),
            original_catalog_listing=bool(item.get("catalog_listing", False)),
            original_status=str(item.get("status") or "active"),
            original_sub_status=list(item.get("sub_status") or []),
            title_audit=t_audit,
            description_audit=d_audit,
            pictures_audit=p_audit,
            attributes_audit=a_audit,
            incomplete_info_flags=incomplete_flags,
            keyword_opportunities=keywords,
            catalog_compatibility=catalog_compat,
            publication_errors=pub_errors,
            meli_health_available=meli_health_available,
            meli_official_recommendations=meli_recommendations,
            overall_quality_score=overall_score,
            quality_classification=quality_cls,
            ai_provider_used=ai_raw["provider"],
            ai_model_name=ai_raw["model_name"],
            ai_semantic_analysis={
                **(ai_raw.get("semantic_analysis") or {}),
                "quality_evaluation": ai_raw.get("quality_evaluation") or {},
                "optimization_proposals": ai_raw.get("optimization_proposals") or [],
            },
            proposed_primary_title=verified_proposal["proposed_primary_title"],
            proposed_alternative_titles=verified_proposal["proposed_alternative_titles"],
            proposed_description=verified_proposal["proposed_description"],
            proposed_pictures_order={
                "suggested_order_ids": p_audit["suggested_order_ids"],
                "reordering_recommended": p_audit["reordering_recommended"],
                "recommendations": ai_raw.get("photo_recommendations") or [],
            },
            proposed_attribute_actions=attr_actions,
            policy_validation=verified_proposal["policy_validation"],
            approval_status="pending_review",
            publication_applied=False,
            analyzed_at=now,
        )
        db.add(opt)
        await db.flush()

        db.add(
            GrowthListingOptimizationAuditLog(
                company_id=account.company_id,
                meli_account_id=account.id,
                optimization_id=opt.id,
                meli_item_id=meli_item_id,
                event_type="generated",
                actor_user_id=actor_user_id,
                previous_status=None,
                new_status="pending_review",
                changes_diff={"version_number": opt.version_number, "ai_provider": opt.ai_provider_used},
                notes="Propuesta generada en modo lectura (original preservado).",
            )
        )
        await db.flush()
        return opt

    # ------------------------------------------------------------------
    # Flujo de aprobación, edición manual y rechazo con bitácora inmutable
    # ------------------------------------------------------------------

    async def decide_optimization(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        optimization_id: UUID,
        actor_user_id: UUID,
        action: str,
        edited_title: str | None = None,
        edited_description: str | None = None,
        edited_pictures_order: list[str] | None = None,
        notes: str | None = None,
    ) -> GrowthListingOptimization:
        stmt = select(GrowthListingOptimization).where(
            GrowthListingOptimization.id == optimization_id,
            GrowthListingOptimization.company_id == company_id,
        )
        opt = (await db.execute(stmt)).scalar_one_or_none()
        if opt is None:
            raise MeliAPIException("Propuesta de optimización no encontrada para esta empresa", status_code=404)

        prev_status = opt.approval_status
        diff: dict[str, Any] = {}
        now = datetime.now(timezone.utc)

        if action == "approve":
            opt.approval_status = "approved"
            event_type = "approved"
            diff = {"approved_title": opt.human_modified_title or opt.proposed_primary_title}
        elif action == "edit_and_approve":
            if edited_title is not None:
                clean_t, stripped_t = sanitize_title_policy(edited_title, opt.proposed_primary_title)
                if stripped_t:
                    raise MeliAPIException(
                        f"El título editado viola políticas MLM (términos restringidos: {stripped_t})",
                        status_code=422,
                    )
                opt.human_modified_title = clean_t
                diff["edited_title"] = clean_t
            if edited_description is not None:
                if any(re.search(p, edited_description, re.IGNORECASE) for p in CONTACT_OR_LINK_PATTERNS):
                    raise MeliAPIException(
                        "La descripción editada contiene enlaces externos o datos de contacto prohibidos",
                        status_code=422,
                    )
                opt.human_modified_description = re.sub(r"<[^>]+>", "", edited_description).strip()
                diff["edited_description_chars"] = len(opt.human_modified_description)
            if edited_pictures_order is not None:
                opt.human_modified_pictures_order = edited_pictures_order
                diff["edited_pictures_order"] = edited_pictures_order
            opt.approval_status = "approved_edited"
            event_type = "edited"
        elif action == "reject":
            opt.approval_status = "rejected"
            event_type = "rejected"
            diff = {"rejected_version": opt.version_number}
        else:
            raise MeliAPIException(f"Acción no válida: {action}", status_code=400)

        opt.decision_notes = notes
        opt.decided_by_user_id = actor_user_id
        opt.decided_at = now
        # Nunca aplica cambios comerciales automáticamente en Mercado Libre
        opt.publication_applied = False

        db.add(
            GrowthListingOptimizationAuditLog(
                company_id=opt.company_id,
                meli_account_id=opt.meli_account_id,
                optimization_id=opt.id,
                meli_item_id=opt.meli_item_id,
                event_type=event_type,
                actor_user_id=actor_user_id,
                previous_status=prev_status,
                new_status=opt.approval_status,
                changes_diff=diff,
                notes=notes,
            )
        )
        await db.flush()
        return opt

    async def list_optimizations(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID | None = None,
        approval_status: str | None = None,
        quality_classification: str | None = None,
        has_errors: bool | None = None,
        search: str | None = None,
        latest_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> list[GrowthListingOptimization]:
        conditions = [GrowthListingOptimization.company_id == company_id]
        if latest_only:
            conditions.append(GrowthListingOptimization.is_latest.is_(True))
        if meli_account_id is not None:
            conditions.append(GrowthListingOptimization.meli_account_id == meli_account_id)
        if approval_status:
            conditions.append(GrowthListingOptimization.approval_status == approval_status)
        if quality_classification:
            conditions.append(GrowthListingOptimization.quality_classification == quality_classification)
        if search and search.strip():
            term = f"%{search.strip()}%"
            conditions.append(
                or_(
                    GrowthListingOptimization.original_title.ilike(term),
                    GrowthListingOptimization.meli_item_id.ilike(term),
                )
            )
        stmt = (
            select(GrowthListingOptimization)
            .where(and_(*conditions))
            .order_by(desc(GrowthListingOptimization.analyzed_at))
            .offset(offset)
            .limit(limit)
        )
        rows = list((await db.execute(stmt)).scalars().all())
        if has_errors is True:
            rows = [r for r in rows if len(r.publication_errors or []) > 0]
        elif has_errors is False:
            rows = [r for r in rows if len(r.publication_errors or []) == 0]
        return rows
