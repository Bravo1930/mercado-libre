"""Servicio centralizado de autorizaciones, validación y ejecución controlada (APPROVAL CENTER)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth_context import CompanyContext
from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.integrations.meli.client import GrowthMeliAPIClient
from src.growth.integrations.meli.exceptions import MeliAPIException
from src.growth.models.advertising_analytics import (
    GrowthAdsBudgetGuardrail,
    GrowthAdsRecommendation,
)
from src.growth.models.ai_agent import GrowthAiAgentRecommendation
from src.growth.models.approval_center import (
    GrowthApprovalActionPolicy,
    GrowthApprovalDecision,
    GrowthApprovalExecutionLog,
    GrowthApprovalProposal,
)
from src.growth.models.listing_optimizer import GrowthListingOptimization
from src.growth.models.meli_integration import GrowthMeliListing
from src.growth.models.pricing_engine import GrowthPricingProposal
from src.models.meli_account import MeliAccount
from src.models.product import ProductVariant
from src.models.supplier import PurchaseOrder, PurchaseOrderItem, Supplier
from src.models.warehouse import Warehouse

VALID_ACTION_TYPES: frozenset[str] = frozenset(
    {
        "price_update",
        "listing_update",
        "photos_update",
        "promotion_activate",
        "promotion_deactivate",
        "ad_campaign_update",
        "ad_budget_update",
        "inventory_operation",
        "purchase_recommendation",
        "meli_account_action",
    }
)


def compute_data_version_hash(
    *,
    company_id: UUID,
    meli_account_id: UUID,
    action_type: str,
    target_resource_id: str,
    before_state: dict[str, Any],
    effective_after_state: dict[str, Any],
) -> str:
    """Genera hash SHA-256 determinista que vincula cuenta, acción y versión exacta de datos."""
    canonical = json.dumps(
        {
            "company_id": str(company_id),
            "meli_account_id": str(meli_account_id),
            "action_type": action_type,
            "target_resource_id": str(target_resource_id),
            "before_state": before_state,
            "after_state": effective_after_state,
        },
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_before_after_diff(
    before_state: dict[str, Any], after_state: dict[str, Any]
) -> list[dict[str, Any]]:
    """Construye comparación campo por campo entre estado anterior y propuesto."""
    all_keys = sorted(set(before_state.keys()) | set(after_state.keys()))
    diffs: list[dict[str, Any]] = []
    for k in all_keys:
        b_val = before_state.get(k)
        a_val = after_state.get(k)
        if b_val != a_val:
            diffs.append({"field": k, "before": b_val, "after": a_val})
    return diffs


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _num_close(a: Any, b: Any) -> bool:
    try:
        return abs(Decimal(str(a)) - Decimal(str(b))) <= Decimal("0.01")
    except Exception:
        return str(a) == str(b)


class ApprovalCenterService:
    """Orquestador seguro de propuestas, aprobaciones, revalidación, ejecución y recuperación."""

    def __init__(
        self,
        *,
        auth_service: GrowthMeliAuthService | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http_transport = http_transport
        self.auth_service = auth_service or GrowthMeliAuthService(http_transport=http_transport)

    async def get_or_default_policy(
        self, db: AsyncSession, *, company_id: UUID, action_type: str
    ) -> GrowthApprovalActionPolicy:
        stmt = select(GrowthApprovalActionPolicy).where(
            GrowthApprovalActionPolicy.company_id == company_id,
            GrowthApprovalActionPolicy.action_type == action_type,
        )
        policy = (await db.execute(stmt)).scalar_one_or_none()
        if policy is None:
            policy = GrowthApprovalActionPolicy(
                company_id=company_id,
                action_type=action_type,
                allowed_approve_roles=["company_admin", "director", "financial_manager"],
                allowed_execute_roles=["company_admin", "director"],
                max_financial_impact_mxn=None,
                requires_dual_control=False,
                default_ttl_hours=48,
                auto_recover_on_mismatch=True,
            )
            db.add(policy)
            await db.flush()
        return policy

    async def upsert_policy(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        action_type: str,
        payload: dict[str, Any],
    ) -> GrowthApprovalActionPolicy:
        if action_type not in VALID_ACTION_TYPES:
            raise MeliAPIException(f"Tipo de acción no soportado: {action_type}", status_code=400)
        policy = await self.get_or_default_policy(db, company_id=company_id, action_type=action_type)
        policy.allowed_approve_roles = list(payload.get("allowed_approve_roles") or [])
        policy.allowed_execute_roles = list(payload.get("allowed_execute_roles") or [])
        policy.max_financial_impact_mxn = payload.get("max_financial_impact_mxn")
        policy.requires_dual_control = bool(payload.get("requires_dual_control", False))
        policy.default_ttl_hours = int(payload.get("default_ttl_hours", 48))
        policy.auto_recover_on_mismatch = bool(payload.get("auto_recover_on_mismatch", True))
        await db.flush()
        return policy

    async def list_policies(
        self, db: AsyncSession, *, company_id: UUID
    ) -> list[GrowthApprovalActionPolicy]:
        existing = {
            p.action_type: p
            for p in (
                await db.execute(
                    select(GrowthApprovalActionPolicy).where(
                        GrowthApprovalActionPolicy.company_id == company_id
                    )
                )
            )
            .scalars()
            .all()
        }
        out: list[GrowthApprovalActionPolicy] = []
        for action_t in sorted(VALID_ACTION_TYPES):
            out.append(
                existing.get(action_t)
                or await self.get_or_default_policy(db, company_id=company_id, action_type=action_t)
            )
        return out

    async def create_proposal(
        self,
        db: AsyncSession,
        *,
        ctx: CompanyContext,
        payload: dict[str, Any],
    ) -> GrowthApprovalProposal:
        action_type = str(payload["action_type"])
        if action_type not in VALID_ACTION_TYPES:
            raise MeliAPIException(f"Acción inválida: {action_type}", status_code=400)

        meli_account_id: UUID = payload["meli_account_id"]
        acct = (
            await db.execute(
                select(MeliAccount).where(
                    MeliAccount.id == meli_account_id,
                    MeliAccount.company_id == ctx.company_id,
                )
            )
        ).scalar_one_or_none()
        if acct is None:
            raise MeliAPIException("Cuenta de Mercado Libre no encontrada para la empresa.", status_code=404)

        policy = await self.get_or_default_policy(
            db, company_id=ctx.company_id, action_type=action_type
        )
        now = datetime.now(timezone.utc)
        expires_at = payload.get("expires_at")
        if expires_at is None:
            ttl = int(payload.get("expires_in_hours") or policy.default_ttl_hours or 48)
            expires_at = now + timedelta(hours=ttl)
        else:
            expires_at = _ensure_utc(expires_at)

        before_state = dict(payload.get("before_state") or {})
        after_state = dict(payload.get("after_state") or {})
        target_res_id = str(payload["target_resource_id"])
        version_hash = compute_data_version_hash(
            company_id=ctx.company_id,
            meli_account_id=meli_account_id,
            action_type=action_type,
            target_resource_id=target_res_id,
            before_state=before_state,
            effective_after_state=after_state,
        )

        prop = GrowthApprovalProposal(
            company_id=ctx.company_id,
            meli_account_id=meli_account_id,
            source_module=str(payload.get("source_module") or "manual"),
            source_reference_id=payload.get("source_reference_id"),
            action_type=action_type,
            target_resource_type=str(payload.get("target_resource_type") or "meli_item"),
            target_resource_id=target_res_id,
            title=str(payload["title"])[:255],
            summary=str(payload.get("summary") or ""),
            before_state=before_state,
            after_state=after_state,
            modified_after_state=None,
            before_after_diff=compute_before_after_diff(before_state, after_state),
            estimated_financial_impact_mxn=payload.get("estimated_financial_impact_mxn"),
            estimated_impact_detail=dict(payload.get("estimated_impact_detail") or {}),
            risk_level=str(payload.get("risk_level") or "medium"),
            risk_reason=str(payload.get("risk_reason") or ""),
            data_version_hash=version_hash,
            expires_at=expires_at,
            status="pending",
            proposed_by_user_id=ctx.user_id,
            proposed_by_email=ctx.user.email,
            rollback_payload=before_state,
        )
        db.add(prop)
        await db.flush()

        db.add(
            GrowthApprovalDecision(
                company_id=ctx.company_id,
                proposal_id=prop.id,
                meli_account_id=meli_account_id,
                action_type=action_type,
                bound_data_version_hash=version_hash,
                decision="create",
                actor_user_id=ctx.user_id,
                actor_email=ctx.user.email,
                actor_role=ctx.effective_role,
                before_snapshot=before_state,
                after_snapshot=after_state,
                reason="Propuesta ingresada al Centro de Aprobaciones.",
                decided_at=now,
            )
        )
        await db.flush()
        return prop

    async def import_from_growth_module(
        self,
        db: AsyncSession,
        *,
        ctx: CompanyContext,
        source_module: str,
        source_reference_id: UUID,
        meli_account_id: UUID | None = None,
        expires_in_hours: int = 48,
    ) -> GrowthApprovalProposal:
        """Importa una recomendación verificada desde otro módulo Growth hacia Approval Center."""
        if source_module == "pricing_engine":
            src = (
                await db.execute(
                    select(GrowthPricingProposal).where(
                        GrowthPricingProposal.id == source_reference_id,
                        GrowthPricingProposal.company_id == ctx.company_id,
                    )
                )
            ).scalar_one_or_none()
            if src is None:
                raise MeliAPIException("Propuesta de Pricing Engine no encontrada.", status_code=404)
            target_p = src.prepared_price or src.recommended_price or src.current_price
            return await self.create_proposal(
                db,
                ctx=ctx,
                payload={
                    "meli_account_id": src.meli_account_id,
                    "source_module": "pricing_engine",
                    "source_reference_id": src.id,
                    "action_type": "price_update",
                    "target_resource_type": "meli_item",
                    "target_resource_id": src.meli_item_id,
                    "title": f"Ajuste de precio {src.meli_item_id} (${src.current_price} -> ${target_p})",
                    "summary": src.recommendation_reason,
                    "before_state": {
                        "price": float(src.current_price),
                        "min_profitable_price": float(src.min_profitable_price)
                        if src.min_profitable_price is not None
                        else None,
                    },
                    "after_state": {"price": float(target_p)},
                    "estimated_financial_impact_mxn": src.recommended_net_profit,
                    "estimated_impact_detail": {
                        "current_margin_pct": float(src.current_margin_pct)
                        if src.current_margin_pct is not None
                        else None,
                        "recommended_margin_pct": float(src.recommended_margin_pct)
                        if src.recommended_margin_pct is not None
                        else None,
                    },
                    "risk_level": "high" if src.insufficient_margin else "medium",
                    "risk_reason": "Validar margen mínimo contra cambios recientes en costos/comisiones.",
                    "expires_in_hours": expires_in_hours,
                },
            )

        if source_module == "listing_optimizer":
            src_opt = (
                await db.execute(
                    select(GrowthListingOptimization).where(
                        GrowthListingOptimization.id == source_reference_id,
                        GrowthListingOptimization.company_id == ctx.company_id,
                    )
                )
            ).scalar_one_or_none()
            if src_opt is None:
                raise MeliAPIException("Optimización de publicación no encontrada.", status_code=404)
            return await self.create_proposal(
                db,
                ctx=ctx,
                payload={
                    "meli_account_id": src_opt.meli_account_id,
                    "source_module": "listing_optimizer",
                    "source_reference_id": src_opt.id,
                    "action_type": "listing_update",
                    "target_resource_type": "meli_item",
                    "target_resource_id": src_opt.meli_item_id,
                    "title": f"Optimizar publicación {src_opt.meli_item_id}",
                    "summary": f"Calidad actual {src_opt.overall_quality_score}/100 ({src_opt.quality_classification}).",
                    "before_state": {
                        "title": src_opt.original_title,
                        "description": src_opt.original_description,
                    },
                    "after_state": {
                        "title": src_opt.human_modified_title or src_opt.proposed_primary_title,
                        "description": src_opt.human_modified_description or src_opt.proposed_description,
                    },
                    "risk_level": "low",
                    "risk_reason": "Preserva versión original en caso de reversión.",
                    "expires_in_hours": expires_in_hours,
                },
            )

        if source_module == "advertising_analytics":
            src_ads = (
                await db.execute(
                    select(GrowthAdsRecommendation).where(
                        GrowthAdsRecommendation.id == source_reference_id,
                        GrowthAdsRecommendation.company_id == ctx.company_id,
                    )
                )
            ).scalar_one_or_none()
            if src_ads is None:
                raise MeliAPIException("Recomendación publicitaria no encontrada.", status_code=404)
            return await self.create_proposal(
                db,
                ctx=ctx,
                payload={
                    "meli_account_id": src_ads.meli_account_id,
                    "source_module": "advertising_analytics",
                    "source_reference_id": src_ads.id,
                    "action_type": "ad_budget_update",
                    "target_resource_type": "meli_ad_campaign",
                    "target_resource_id": str(src_ads.campaign_id or src_ads.id),
                    "title": src_ads.title,
                    "summary": src_ads.rationale,
                    "before_state": {
                        "advertiser_id": src_ads.advertiser_id,
                        "campaign_id": src_ads.campaign_id,
                        "budget": float(src_ads.current_budget or 0),
                    },
                    "after_state": {
                        "advertiser_id": src_ads.advertiser_id,
                        "campaign_id": src_ads.campaign_id,
                        "budget": float(src_ads.human_approved_budget or src_ads.recommended_budget or 0),
                    },
                    "estimated_financial_impact_mxn": src_ads.budget_delta_mxn,
                    "risk_level": "medium" if src_ads.within_investment_limits else "high",
                    "risk_reason": src_ads.limit_check_detail or "Sujeto a límites de inversión configurados.",
                    "expires_in_hours": expires_in_hours,
                },
            )

        # ai_agent
        src_ai = (
            await db.execute(
                select(GrowthAiAgentRecommendation).where(
                    GrowthAiAgentRecommendation.id == source_reference_id,
                    GrowthAiAgentRecommendation.company_id == ctx.company_id,
                )
            )
        ).scalar_one_or_none()
        if src_ai is None:
            raise MeliAPIException("Recomendación de AI Agent no encontrada.", status_code=404)
        target_acct = meli_account_id or src_ai.meli_account_id
        if target_acct is None:
            raise MeliAPIException("Debes especificar meli_account_id para vincular la propuesta.", status_code=400)
        mapped_action = (
            "price_update"
            if "pricing" in src_ai.action_type
            else "listing_update"
            if "listing" in src_ai.action_type
            else "ad_budget_update"
            if "ads_" in src_ai.action_type
            else "purchase_recommendation"
            if "inventory" in src_ai.action_type or "replenish" in src_ai.action_type
            else "meli_account_action"
        )
        return await self.create_proposal(
            db,
            ctx=ctx,
            payload={
                "meli_account_id": target_acct,
                "source_module": "ai_agent",
                "source_reference_id": src_ai.id,
                "action_type": mapped_action,
                "target_resource_type": "meli_item" if src_ai.meli_item_id else "erp_purchase_order",
                "target_resource_id": src_ai.meli_item_id or src_ai.target_sku or str(src_ai.id),
                "title": src_ai.title,
                "summary": f"{src_ai.proposed_action} | {src_ai.reasoning_summary}",
                "before_state": src_ai.evidence,
                "after_state": {"proposed_action": src_ai.proposed_action, **(src_ai.estimated_impact or {})},
                "estimated_impact_detail": src_ai.estimated_impact or {},
                "risk_level": "medium",
                "risk_reason": "Generado por AI Agent; validar datos antes de ejecutar.",
                "expires_in_hours": expires_in_hours,
            },
        )

    async def decide_proposal(
        self,
        db: AsyncSession,
        *,
        ctx: CompanyContext,
        proposal_id: UUID,
        decision: str,
        reason: str | None = None,
        modified_after_state: dict[str, Any] | None = None,
    ) -> GrowthApprovalProposal:
        """Aprobar, rechazar o modificar una propuesta registrando trazabilidad en el backend."""
        prop = (
            await db.execute(
                select(GrowthApprovalProposal).where(
                    GrowthApprovalProposal.id == proposal_id,
                    GrowthApprovalProposal.company_id == ctx.company_id,
                )
            )
        ).scalar_one_or_none()
        if prop is None:
            raise MeliAPIException("Propuesta no encontrada.", status_code=404)

        now = datetime.now(timezone.utc)
        if _ensure_utc(prop.expires_at) <= now:
            prop.status = "expired"
            db.add(
                GrowthApprovalDecision(
                    company_id=prop.company_id,
                    proposal_id=prop.id,
                    meli_account_id=prop.meli_account_id,
                    action_type=prop.action_type,
                    bound_data_version_hash=prop.data_version_hash,
                    decision="expire",
                    actor_user_id=ctx.user_id,
                    actor_email=ctx.user.email,
                    actor_role=ctx.effective_role,
                    before_snapshot=prop.before_state,
                    after_snapshot=prop.modified_after_state or prop.after_state,
                    reason="Propuesta expirada antes de decidir.",
                    decided_at=now,
                )
            )
            await db.flush()
            raise MeliAPIException("La propuesta ha expirado y ya no puede aprobarse ni modificarse.", status_code=409)

        if prop.status in {"executed", "executing", "recovered"}:
            raise MeliAPIException(
                f"No se puede decidir sobre una propuesta en estado '{prop.status}'.", status_code=409
            )

        policy = await self.get_or_default_policy(
            db, company_id=ctx.company_id, action_type=prop.action_type
        )

        if decision == "modify":
            if not modified_after_state:
                raise MeliAPIException("Debes enviar modified_after_state para modificar.", status_code=400)
            new_after = dict(modified_after_state)
            new_hash = compute_data_version_hash(
                company_id=prop.company_id,
                meli_account_id=prop.meli_account_id,
                action_type=prop.action_type,
                target_resource_id=prop.target_resource_id,
                before_state=prop.before_state,
                effective_after_state=new_after,
            )
            prop.modified_after_state = new_after
            prop.before_after_diff = compute_before_after_diff(prop.before_state, new_after)
            prop.data_version_hash = new_hash
            # Regla crítica: cualquier modificación anula autorización previa
            prop.status = "pending"
            prop.authorized_by_user_id = None
            prop.authorized_by_email = None
            prop.authorized_at = None
            prop.backend_authorization_id = None

            db.add(
                GrowthApprovalDecision(
                    company_id=prop.company_id,
                    proposal_id=prop.id,
                    meli_account_id=prop.meli_account_id,
                    action_type=prop.action_type,
                    bound_data_version_hash=new_hash,
                    decision="modify",
                    actor_user_id=ctx.user_id,
                    actor_email=ctx.user.email,
                    actor_role=ctx.effective_role,
                    before_snapshot=prop.before_state,
                    after_snapshot=new_after,
                    reason=reason or "Parámetros ajustados; requiere nueva aprobación.",
                    decided_at=now,
                )
            )
            await db.flush()
            return prop

        if decision == "reject":
            prop.status = "rejected"
            prop.authorized_by_user_id = None
            prop.authorized_by_email = None
            prop.authorized_at = None
            prop.backend_authorization_id = None
            db.add(
                GrowthApprovalDecision(
                    company_id=prop.company_id,
                    proposal_id=prop.id,
                    meli_account_id=prop.meli_account_id,
                    action_type=prop.action_type,
                    bound_data_version_hash=prop.data_version_hash,
                    decision="reject",
                    actor_user_id=ctx.user_id,
                    actor_email=ctx.user.email,
                    actor_role=ctx.effective_role,
                    before_snapshot=prop.before_state,
                    after_snapshot=prop.modified_after_state or prop.after_state,
                    reason=reason or "Propuesta rechazada.",
                    decided_at=now,
                )
            )
            await db.flush()
            return prop

        # decision == "approve"
        if policy.allowed_approve_roles and ctx.effective_role not in policy.allowed_approve_roles:
            raise MeliAPIException(
                f"El rol '{ctx.effective_role}' no está habilitado por política para aprobar '{prop.action_type}'.",
                status_code=403,
            )
        if policy.requires_dual_control and prop.proposed_by_user_id == ctx.user_id:
            raise MeliAPIException(
                "Control dual activo: el usuario que propuso la acción no puede aprobarla.",
                status_code=403,
            )
        if (
            policy.max_financial_impact_mxn is not None
            and prop.estimated_financial_impact_mxn is not None
            and abs(prop.estimated_financial_impact_mxn) > policy.max_financial_impact_mxn
            and ctx.effective_role != "company_admin"
        ):
            raise MeliAPIException(
                f"El impacto MXN {prop.estimated_financial_impact_mxn} supera el límite de política (${policy.max_financial_impact_mxn}); requiere company_admin.",
                status_code=403,
            )

        auth_id = uuid4()
        effective_after = prop.modified_after_state or prop.after_state
        prop.status = "approved"
        prop.authorized_by_user_id = ctx.user_id
        prop.authorized_by_email = ctx.user.email
        prop.authorized_at = now
        prop.backend_authorization_id = auth_id

        db.add(
            GrowthApprovalDecision(
                id=auth_id,
                company_id=prop.company_id,
                proposal_id=prop.id,
                meli_account_id=prop.meli_account_id,
                action_type=prop.action_type,
                bound_data_version_hash=prop.data_version_hash,
                decision="approve",
                actor_user_id=ctx.user_id,
                actor_email=ctx.user.email,
                actor_role=ctx.effective_role,
                before_snapshot=prop.before_state,
                after_snapshot=effective_after,
                reason=reason or "Autorización confirmada en backend.",
                decided_at=now,
            )
        )
        await db.flush()
        return prop

    async def _log_blocked_execution(
        self,
        db: AsyncSession,
        *,
        prop: GrowthApprovalProposal,
        ctx: CompanyContext,
        reason: str,
        now: datetime,
    ) -> None:
        db.add(
            GrowthApprovalExecutionLog(
                company_id=prop.company_id,
                proposal_id=prop.id,
                meli_account_id=prop.meli_account_id,
                action_type=prop.action_type,
                operation_kind="execute",
                idempotency_key=f"blocked:{prop.id}:{uuid4().hex[:8]}",
                bound_data_version_hash=prop.data_version_hash,
                actor_user_id=ctx.user_id,
                actor_email=ctx.user.email,
                target_endpoint="pre_execution_validation",
                request_method="NONE",
                request_payload={},
                meli_http_status=None,
                meli_response_payload=None,
                verification_passed=False,
                status="blocked",
                error_message=reason,
                executed_at=now,
            )
        )
        await db.flush()

    async def _revalidate_live_data(
        self,
        db: AsyncSession,
        *,
        prop: GrowthApprovalProposal,
        effective_after: dict[str, Any],
        client: GrowthMeliAPIClient | None,
    ) -> None:
        """Revalida datos actuales en MeLi/ERP y reglas financieras antes de ejecutar."""
        if prop.action_type in {"price_update", "listing_update", "photos_update", "inventory_operation", "meli_account_action"}:
            if client is not None and prop.target_resource_id.startswith("ML"):
                live_item = await client.get_item(prop.target_resource_id)
                if "price" in prop.before_state and live_item.get("price") is not None:
                    if not _num_close(prop.before_state["price"], live_item["price"]):
                        raise MeliAPIException(
                            f"STALE_DATA_VERSION: El precio actual en MeLi (${live_item['price']}) ya cambió respecto a la versión aprobada (${prop.before_state['price']}).",
                            status_code=409,
                        )
                if "available_quantity" in prop.before_state and live_item.get("available_quantity") is not None:
                    if int(prop.before_state["available_quantity"]) != int(live_item["available_quantity"]):
                        raise MeliAPIException(
                            f"STALE_DATA_VERSION: El stock actual en MeLi ({live_item['available_quantity']}) cambió respecto a la versión aprobada.",
                            status_code=409,
                        )

        if prop.action_type == "price_update":
            new_p = Decimal(str(effective_after.get("price") or 0))
            if new_p <= Decimal("0"):
                raise MeliAPIException("Precio propuesto inválido (<= 0).", status_code=422)
            min_p = prop.before_state.get("min_profitable_price")
            if min_p is not None and new_p < Decimal(str(min_p)):
                raise MeliAPIException(
                    f"Bloqueado en revalidación: precio ${new_p} < precio mínimo rentable ${min_p}.",
                    status_code=422,
                )

        if prop.action_type == "inventory_operation":
            qty = int(effective_after.get("available_quantity", -1))
            if qty < 0:
                raise MeliAPIException("Stock objetivo no puede ser negativo.", status_code=422)

        if prop.action_type == "ad_budget_update":
            guardrail = (
                await db.execute(
                    select(GrowthAdsBudgetGuardrail).where(
                        GrowthAdsBudgetGuardrail.meli_account_id == prop.meli_account_id
                    )
                )
            ).scalar_one_or_none()
            new_b = Decimal(str(effective_after.get("budget") or 0))
            if guardrail is not None and new_b > guardrail.max_campaign_budget_mxn:
                raise MeliAPIException(
                    f"Bloqueado en revalidación: presupuesto MXN {new_b} excede tope configurado MXN {guardrail.max_campaign_budget_mxn}.",
                    status_code=422,
                )

    def _build_meli_write_spec(
        self, prop: GrowthApprovalProposal, state_payload: dict[str, Any]
    ) -> tuple[str, str, dict[str, Any]]:
        """Mapea cada acción comercial hacia su endpoint oficial de Mercado Libre."""
        at = prop.action_type
        item_id = prop.target_resource_id
        if at == "price_update":
            return "PUT", f"/items/{item_id}", {"price": round(float(state_payload["price"]), 2)}
        if at == "listing_update":
            body: dict[str, Any] = {}
            if "title" in state_payload:
                body["title"] = str(state_payload["title"])
            if "attributes" in state_payload:
                body["attributes"] = list(state_payload["attributes"])
            if not body and "description" in state_payload:
                return "PUT", f"/items/{item_id}/description", {"plain_text": str(state_payload["description"])}
            return "PUT", f"/items/{item_id}", body
        if at == "photos_update":
            return "PUT", f"/items/{item_id}", {"pictures": list(state_payload.get("pictures") or [])}
        if at == "promotion_activate":
            promo_id = state_payload.get("promotion_id")
            return (
                "POST",
                f"/seller-promotions/items/{item_id}",
                {k: v for k, v in state_payload.items() if k in {"promotion_id", "promotion_type", "deal_price", "top_deal_price"}}
                | ({"promotion_id": promo_id} if promo_id else {}),
            )
        if at == "promotion_deactivate":
            return "DELETE", f"/seller-promotions/items/{item_id}", dict(state_payload)
        if at in {"ad_campaign_update", "ad_budget_update"}:
            adv_id = state_payload.get("advertiser_id") or prop.before_state.get("advertiser_id")
            camp_id = state_payload.get("campaign_id") or item_id
            allowed = {k: v for k, v in state_payload.items() if k in {"budget", "status", "name", "roas_target"}}
            return "PUT", f"/advertising/advertisers/{adv_id}/product_ads/campaigns/{camp_id}", allowed
        if at == "inventory_operation":
            return "PUT", f"/items/{item_id}", {"available_quantity": int(state_payload["available_quantity"])}
        # meli_account_action
        return "PUT", f"/items/{item_id}", dict(state_payload)

    async def _verify_post_execution(
        self,
        *,
        prop: GrowthApprovalProposal,
        expected_state: dict[str, Any],
        client: GrowthMeliAPIClient | None,
    ) -> tuple[bool, dict[str, Any]]:
        """Comprueba el resultado real en Mercado Libre después de ejecutar."""
        if client is None or not prop.target_resource_id.startswith("ML"):
            return True, dict(expected_state)

        if prop.action_type in {"price_update", "listing_update", "photos_update", "inventory_operation", "meli_account_action"}:
            live = await client.get_item(prop.target_resource_id)
            if prop.action_type == "price_update":
                passed = _num_close(live.get("price"), expected_state.get("price"))
                return passed, {"price": live.get("price")}
            if prop.action_type == "inventory_operation":
                passed = int(live.get("available_quantity", -1)) == int(expected_state.get("available_quantity", -2))
                return passed, {"available_quantity": live.get("available_quantity")}
            if prop.action_type == "listing_update" and "title" in expected_state:
                passed = str(live.get("title") or "").strip() == str(expected_state["title"]).strip()
                return passed, {"title": live.get("title")}
            if prop.action_type == "photos_update":
                live_pics = live.get("pictures") or []
                exp_pics = expected_state.get("pictures") or []
                passed = len(live_pics) == len(exp_pics)
                return passed, {"pictures": live_pics}
            return True, live
        return True, dict(expected_state)

    async def _execute_purchase_erp(
        self,
        db: AsyncSession,
        *,
        prop: GrowthApprovalProposal,
        ctx: CompanyContext,
        effective_after: dict[str, Any],
        now: datetime,
    ) -> dict[str, Any]:
        """Ejecuta una recomendación de compra creando Orden de Compra borrador auditable en ERP."""
        supplier = (
            await db.execute(select(Supplier).where(Supplier.company_id == prop.company_id).limit(1))
        ).scalar_one_or_none()
        variant = None
        if effective_after.get("sku"):
            variant = (
                await db.execute(
                    select(ProductVariant).where(
                        ProductVariant.company_id == prop.company_id,
                        ProductVariant.sku == str(effective_after["sku"]),
                    )
                )
            ).scalar_one_or_none()
        if variant is None:
            variant = (
                await db.execute(
                    select(ProductVariant).where(ProductVariant.company_id == prop.company_id).limit(1)
                )
            ).scalar_one_or_none()

        if supplier is None or variant is None:
            raise MeliAPIException(
                "No existe proveedor o variante vinculada en ERP para generar orden de compra.",
                status_code=422,
            )

        qty = int(effective_after.get("quantity") or 1)
        unit_cost = float(effective_after.get("unit_cost") or variant.cogs_cost or 0)
        subtotal = round(qty * unit_cost, 2)
        wh = (
            await db.execute(select(Warehouse).where(Warehouse.company_id == prop.company_id).limit(1))
        ).scalar_one_or_none()

        po = PurchaseOrder(
            company_id=prop.company_id,
            supplier_id=supplier.id,
            warehouse_id=wh.id if wh else None,
            po_number=f"OC-AC-{uuid4().hex[:8].upper()}",
            status="draft",
            order_date=now,
            subtotal=subtotal,
            total_amount=subtotal,
            approved_by_user_id=prop.authorized_by_user_id,
            approved_at=prop.authorized_at,
            notes=f"Generada por Approval Center propuesta {prop.id} (ejecutada por {ctx.user.email})",
        )
        db.add(po)
        await db.flush()
        db.add(
            PurchaseOrderItem(
                purchase_order_id=po.id,
                product_id=variant.product_id,
                variant_id=variant.id,
                sku=variant.sku,
                product_name=variant.variant_name,
                quantity_ordered=qty,
                quantity_pending=qty,
                unit_cost=unit_cost,
                total_cost=subtotal,
            )
        )
        await db.flush()
        return {"purchase_order_id": str(po.id), "po_number": po.po_number, "status": po.status}

    async def execute_proposal(
        self,
        db: AsyncSession,
        *,
        ctx: CompanyContext,
        proposal_id: UUID,
        confirm_execution: bool,
        expected_data_version_hash: str | None = None,
    ) -> dict[str, Any]:
        """Ejecuta propuesta ÚNICAMENTE tras verificar autorización backend, expiración, versión e idempotencia."""
        if not confirm_execution:
            raise MeliAPIException("Debes confirmar confirm_execution=true.", status_code=400)

        prop = (
            await db.execute(
                select(GrowthApprovalProposal).where(
                    GrowthApprovalProposal.id == proposal_id,
                    GrowthApprovalProposal.company_id == ctx.company_id,
                )
            )
        ).scalar_one_or_none()
        if prop is None:
            raise MeliAPIException("Propuesta no encontrada.", status_code=404)

        now = datetime.now(timezone.utc)

        # 1. Prevenir ejecuciones duplicadas (idempotencia estricta)
        idem_key = f"{prop.id}:{prop.data_version_hash}"
        existing_success = (
            await db.execute(
                select(GrowthApprovalExecutionLog).where(
                    GrowthApprovalExecutionLog.proposal_id == prop.id,
                    GrowthApprovalExecutionLog.idempotency_key == idem_key,
                    GrowthApprovalExecutionLog.status == "succeeded",
                )
            )
        ).scalar_one_or_none()
        if prop.status in {"executed", "executing"} or existing_success is not None:
            await self._log_blocked_execution(
                db, prop=prop, ctx=ctx, reason="DUPLICATE_EXECUTION_BLOCKED", now=now
            )
            raise MeliAPIException(
                "DUPLICATE_EXECUTION_BLOCKED: Esta propuesta ya fue ejecutada previamente para esta versión.",
                status_code=409,
            )

        # 2. Verificar autorización real registrada en backend (no basta un status visual)
        if (
            prop.status != "approved"
            or prop.backend_authorization_id is None
            or prop.authorized_by_user_id is None
        ):
            reason = f"BACKEND_AUTHORIZATION_REQUIRED: estado='{prop.status}' sin autorización backend."
            await self._log_blocked_execution(db, prop=prop, ctx=ctx, reason=reason, now=now)
            raise MeliAPIException(reason, status_code=403)

        auth_decision = (
            await db.execute(
                select(GrowthApprovalDecision).where(
                    GrowthApprovalDecision.id == prop.backend_authorization_id,
                    GrowthApprovalDecision.proposal_id == prop.id,
                    GrowthApprovalDecision.meli_account_id == prop.meli_account_id,
                    GrowthApprovalDecision.action_type == prop.action_type,
                    GrowthApprovalDecision.bound_data_version_hash == prop.data_version_hash,
                    GrowthApprovalDecision.decision == "approve",
                )
            )
        ).scalar_one_or_none()
        if auth_decision is None:
            reason = (
                "BACKEND_AUTHORIZATION_REQUIRED: No existe registro inmutable de decisión vinculado "
                "a esta acción, cuenta y versión de datos."
            )
            await self._log_blocked_execution(db, prop=prop, ctx=ctx, reason=reason, now=now)
            raise MeliAPIException(reason, status_code=403)

        # 3. Verificar política multiusuario de ejecución
        policy = await self.get_or_default_policy(
            db, company_id=ctx.company_id, action_type=prop.action_type
        )
        if policy.allowed_execute_roles and ctx.effective_role not in policy.allowed_execute_roles:
            raise MeliAPIException(
                f"El rol '{ctx.effective_role}' no tiene permiso para ejecutar '{prop.action_type}'.",
                status_code=403,
            )

        # 4. Verificar fecha de expiración
        if _ensure_utc(prop.expires_at) <= now:
            prop.status = "expired"
            await self._log_blocked_execution(
                db, prop=prop, ctx=ctx, reason="PROPOSAL_EXPIRED", now=now
            )
            raise MeliAPIException("PROPOSAL_EXPIRED: La propuesta expiró y no puede ejecutarse.", status_code=409)

        # 5. Verificar hash explícito si el cliente lo envió
        if expected_data_version_hash and expected_data_version_hash != prop.data_version_hash:
            await self._log_blocked_execution(
                db, prop=prop, ctx=ctx, reason="VERSION_HASH_MISMATCH", now=now
            )
            raise MeliAPIException(
                "VERSION_HASH_MISMATCH: La versión de la propuesta cambió antes de ejecutar.",
                status_code=409,
            )

        effective_after = prop.modified_after_state or prop.after_state
        prop.status = "executing"
        await db.flush()

        # 6. Ejecutar según tipo (ERP local vs API oficial Mercado Libre)
        if prop.action_type == "purchase_recommendation":
            try:
                await self._revalidate_live_data(
                    db, prop=prop, effective_after=effective_after, client=None
                )
                po_res = await self._execute_purchase_erp(
                    db, prop=prop, ctx=ctx, effective_after=effective_after, now=now
                )
                prop.status = "executed"
                prop.executed_by_user_id = ctx.user_id
                prop.executed_at = now
                prop.execution_idempotency_key = idem_key
                prop.verification_status = "verified"
                prop.verified_state_after = po_res
                log_row = GrowthApprovalExecutionLog(
                    company_id=prop.company_id,
                    proposal_id=prop.id,
                    meli_account_id=prop.meli_account_id,
                    action_type=prop.action_type,
                    operation_kind="execute",
                    idempotency_key=idem_key,
                    bound_data_version_hash=prop.data_version_hash,
                    actor_user_id=ctx.user_id,
                    actor_email=ctx.user.email,
                    target_endpoint="erp://purchase_orders",
                    request_method="CREATE",
                    request_payload=effective_after,
                    meli_http_status=201,
                    meli_response_payload=po_res,
                    verification_passed=True,
                    verified_snapshot=po_res,
                    status="succeeded",
                    executed_at=now,
                )
                db.add(log_row)
                await db.flush()
                return {"proposal": prop, "execution_log": log_row}
            except Exception as exc:
                prop.status = "execution_failed"
                await self._log_blocked_execution(db, prop=prop, ctx=ctx, reason=str(exc), now=now)
                raise

        async with GrowthMeliAPIClient(
            db=db,
            meli_account_id=prop.meli_account_id,
            company_id=prop.company_id,
            auth_service=self.auth_service,
            http_transport=self._http_transport,
        ) as client:
            try:
                # Revalidación obligatoria contra datos vivos antes de enviar mutación
                await self._revalidate_live_data(
                    db, prop=prop, effective_after=effective_after, client=client
                )
            except Exception as exc:
                prop.status = "execution_failed"
                await self._log_blocked_execution(db, prop=prop, ctx=ctx, reason=str(exc), now=now)
                raise

            method, endpoint, req_payload = self._build_meli_write_spec(prop, effective_after)
            try:
                meli_res = await client.execute_authorized_action(
                    method=method,
                    endpoint=endpoint,
                    json_payload=req_payload,
                    authorization_confirmed=True,
                    approval_backend_verified=True,
                    operation=f"approval_{prop.action_type}",
                )
            except Exception as exc:
                prop.status = "execution_failed"
                err_log = GrowthApprovalExecutionLog(
                    company_id=prop.company_id,
                    proposal_id=prop.id,
                    meli_account_id=prop.meli_account_id,
                    action_type=prop.action_type,
                    operation_kind="execute",
                    idempotency_key=idem_key,
                    bound_data_version_hash=prop.data_version_hash,
                    actor_user_id=ctx.user_id,
                    actor_email=ctx.user.email,
                    target_endpoint=endpoint,
                    request_method=method,
                    request_payload=req_payload,
                    meli_http_status=getattr(exc, "status_code", 500),
                    meli_response_payload={"error": str(exc)},
                    verification_passed=False,
                    status="failed",
                    error_message=str(exc),
                    executed_at=now,
                )
                db.add(err_log)
                await db.flush()
                raise

            # Comprobar resultado después de ejecutar en Mercado Libre
            verified_ok, verified_snap = await self._verify_post_execution(
                prop=prop, expected_state=effective_after, client=client
            )

            exec_log = GrowthApprovalExecutionLog(
                company_id=prop.company_id,
                proposal_id=prop.id,
                meli_account_id=prop.meli_account_id,
                action_type=prop.action_type,
                operation_kind="execute",
                idempotency_key=idem_key,
                bound_data_version_hash=prop.data_version_hash,
                actor_user_id=ctx.user_id,
                actor_email=ctx.user.email,
                target_endpoint=endpoint,
                request_method=method,
                request_payload=req_payload,
                meli_http_status=meli_res.get("http_status"),
                meli_response_payload=meli_res.get("payload"),
                verification_passed=verified_ok,
                verified_snapshot=verified_snap,
                status="succeeded" if verified_ok else "mismatch",
                error_message=None if verified_ok else "Post-verificación detectó discrepancia en MeLi.",
                executed_at=now,
            )
            db.add(exec_log)

            # Si hubo mismatch post-ejecución y la política tiene auto_recover_on_mismatch, revertir
            if not verified_ok and policy.auto_recover_on_mismatch and prop.rollback_payload:
                prop.verification_status = "mismatch"
                prop.verified_state_after = verified_snap
                await self._perform_recovery(
                    db, prop=prop, ctx=ctx, client=client, reason="Auto-recuperación por mismatch post-ejecución"
                )
                await db.flush()
                return {"proposal": prop, "execution_log": exec_log}

            # Actualizar snapshot local si corresponde
            if prop.action_type == "price_update" and "price" in effective_after:
                listing = (
                    await db.execute(
                        select(GrowthMeliListing).where(
                            GrowthMeliListing.meli_account_id == prop.meli_account_id,
                            GrowthMeliListing.meli_item_id == prop.target_resource_id,
                        )
                    )
                ).scalar_one_or_none()
                if listing is not None:
                    listing.price = Decimal(str(effective_after["price"]))

            prop.status = "executed"
            prop.executed_by_user_id = ctx.user_id
            prop.executed_at = now
            prop.execution_idempotency_key = idem_key
            prop.verification_status = "verified" if verified_ok else "mismatch"
            prop.verified_state_after = verified_snap
            await db.flush()
            return {"proposal": prop, "execution_log": exec_log}

    async def _perform_recovery(
        self,
        db: AsyncSession,
        *,
        prop: GrowthApprovalProposal,
        ctx: CompanyContext,
        client: GrowthMeliAPIClient | None,
        reason: str,
    ) -> GrowthApprovalExecutionLog:
        now = datetime.now(timezone.utc)
        rollback_state = dict(prop.rollback_payload or prop.before_state or {})
        if prop.action_type == "purchase_recommendation":
            po_id = (prop.verified_state_after or {}).get("purchase_order_id")
            if po_id:
                po = (
                    await db.execute(
                        select(PurchaseOrder).where(
                            PurchaseOrder.id == UUID(str(po_id)),
                            PurchaseOrder.company_id == prop.company_id,
                        )
                    )
                ).scalar_one_or_none()
                if po is not None:
                    po.status = "cancelled"
                    po.cancellation_reason = reason
            prop.status = "recovered"
            prop.recovered_by_user_id = ctx.user_id
            prop.recovered_at = now
            rec_log = GrowthApprovalExecutionLog(
                company_id=prop.company_id,
                proposal_id=prop.id,
                meli_account_id=prop.meli_account_id,
                action_type=prop.action_type,
                operation_kind="recover",
                idempotency_key=f"recover:{prop.id}:{uuid4().hex[:8]}",
                bound_data_version_hash=prop.data_version_hash,
                actor_user_id=ctx.user_id,
                actor_email=ctx.user.email,
                target_endpoint="erp://purchase_orders/cancel",
                request_method="CANCEL",
                request_payload={"purchase_order_id": po_id},
                meli_http_status=200,
                meli_response_payload={"status": "cancelled"},
                verification_passed=True,
                status="recovered",
                executed_at=now,
            )
            db.add(rec_log)
            await db.flush()
            return rec_log

        assert client is not None
        rb_action = "promotion_deactivate" if prop.action_type == "promotion_activate" else prop.action_type
        rb_prop = GrowthApprovalProposal(
            company_id=prop.company_id,
            meli_account_id=prop.meli_account_id,
            action_type=rb_action,
            target_resource_id=prop.target_resource_id,
            before_state=prop.before_state,
            after_state=rollback_state,
        )
        method, endpoint, req_payload = self._build_meli_write_spec(rb_prop, rollback_state)
        try:
            meli_res = await client.execute_authorized_action(
                method=method,
                endpoint=endpoint,
                json_payload=req_payload,
                authorization_confirmed=True,
                approval_backend_verified=True,
                operation=f"recover_{prop.action_type}",
            )
            prop.status = "recovered"
            prop.recovered_by_user_id = ctx.user_id
            prop.recovered_at = now
            rec_log = GrowthApprovalExecutionLog(
                company_id=prop.company_id,
                proposal_id=prop.id,
                meli_account_id=prop.meli_account_id,
                action_type=prop.action_type,
                operation_kind="recover",
                idempotency_key=f"recover:{prop.id}:{uuid4().hex[:8]}",
                bound_data_version_hash=prop.data_version_hash,
                actor_user_id=ctx.user_id,
                actor_email=ctx.user.email,
                target_endpoint=endpoint,
                request_method=method,
                request_payload=req_payload,
                meli_http_status=meli_res.get("http_status"),
                meli_response_payload=meli_res.get("payload"),
                verification_passed=True,
                status="recovered",
                executed_at=now,
            )
            db.add(rec_log)
            db.add(
                GrowthApprovalDecision(
                    company_id=prop.company_id,
                    proposal_id=prop.id,
                    meli_account_id=prop.meli_account_id,
                    action_type=prop.action_type,
                    bound_data_version_hash=prop.data_version_hash,
                    decision="recover",
                    actor_user_id=ctx.user_id,
                    actor_email=ctx.user.email,
                    actor_role=ctx.effective_role,
                    before_snapshot=prop.modified_after_state or prop.after_state,
                    after_snapshot=rollback_state,
                    reason=reason,
                    decided_at=now,
                )
            )
            await db.flush()
            return rec_log
        except Exception as exc:
            prop.status = "recovery_failed"
            fail_log = GrowthApprovalExecutionLog(
                company_id=prop.company_id,
                proposal_id=prop.id,
                meli_account_id=prop.meli_account_id,
                action_type=prop.action_type,
                operation_kind="recover",
                idempotency_key=f"recover_fail:{prop.id}:{uuid4().hex[:8]}",
                bound_data_version_hash=prop.data_version_hash,
                actor_user_id=ctx.user_id,
                actor_email=ctx.user.email,
                target_endpoint=endpoint,
                request_method=method,
                request_payload=req_payload,
                verification_passed=False,
                status="failed",
                error_message=str(exc),
                executed_at=now,
            )
            db.add(fail_log)
            await db.flush()
            raise

    async def recover_proposal(
        self,
        db: AsyncSession,
        *,
        ctx: CompanyContext,
        proposal_id: UUID,
        reason: str,
    ) -> dict[str, Any]:
        """Ejecuta mecanismo de recuperación manual hacia el estado original (before_state)."""
        prop = (
            await db.execute(
                select(GrowthApprovalProposal).where(
                    GrowthApprovalProposal.id == proposal_id,
                    GrowthApprovalProposal.company_id == ctx.company_id,
                )
            )
        ).scalar_one_or_none()
        if prop is None:
            raise MeliAPIException("Propuesta no encontrada.", status_code=404)
        if prop.status not in {"executed", "execution_failed"}:
            raise MeliAPIException(
                f"Solo pueden recuperarse propuestas en estado executed/execution_failed (actual: {prop.status}).",
                status_code=409,
            )
        if prop.action_type == "purchase_recommendation":
            rec_log = await self._perform_recovery(db, prop=prop, ctx=ctx, client=None, reason=reason)
            return {"proposal": prop, "recovery_log": rec_log}

        async with GrowthMeliAPIClient(
            db=db,
            meli_account_id=prop.meli_account_id,
            company_id=prop.company_id,
            auth_service=self.auth_service,
            http_transport=self._http_transport,
        ) as client:
            rec_log = await self._perform_recovery(db, prop=prop, ctx=ctx, client=client, reason=reason)
            return {"proposal": prop, "recovery_log": rec_log}

    async def list_proposals(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        status: str | None = None,
        action_type: str | None = None,
        risk_level: str | None = None,
        meli_account_id: UUID | None = None,
        limit: int = 50,
    ) -> list[GrowthApprovalProposal]:
        stmt = select(GrowthApprovalProposal).where(GrowthApprovalProposal.company_id == company_id)
        if status:
            stmt = stmt.where(GrowthApprovalProposal.status == status)
        if action_type:
            stmt = stmt.where(GrowthApprovalProposal.action_type == action_type)
        if risk_level:
            stmt = stmt.where(GrowthApprovalProposal.risk_level == risk_level)
        if meli_account_id:
            stmt = stmt.where(GrowthApprovalProposal.meli_account_id == meli_account_id)
        stmt = stmt.order_by(desc(GrowthApprovalProposal.created_at)).limit(limit)
        return list((await db.execute(stmt)).scalars().all())
