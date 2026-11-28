"""Endpoints REST de integración oficial MELI GROWTH AI con Mercado Libre México (solo lectura)."""

from __future__ import annotations

import json
import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth_context import CompanyContext, require_company_permission
from src.core.database import get_db, get_session_factory
from src.core.permissions import ActionEnum, ModuleEnum
from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.integrations.meli.exceptions import (
    MeliAPIException,
    MeliAuthException,
    MeliStateValidationError,
)
from src.growth.integrations.meli.sync import GrowthMeliSyncService
from src.growth.integrations.meli.webhooks import GrowthMeliWebhookService
from src.growth.models.meli_integration import (
    GrowthMeliAccountAuth,
    GrowthMeliAdsSnapshot,
    GrowthMeliErrorLog,
    GrowthMeliListing,
    GrowthMeliOrderSnapshot,
    GrowthMeliPromotionSnapshot,
    GrowthMeliSyncCursor,
)
from src.growth.schemas.meli_integration import (
    AccountCapabilitiesResponse,
    AdsSnapshotOut,
    AuthorizeUrlResponse,
    ErrorLogOut,
    ListingSnapshotOut,
    OAuthCallbackResponse,
    OrderSnapshotOut,
    PromotionSnapshotOut,
    SyncCursorOut,
    SyncTriggerRequest,
    TokenRefreshResponse,
    WebhookIngestResponse,
    WebhookRecoveryResponse,
)
from src.models.meli_account import MeliAccount

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/growth/meli", tags=["Growth - Mercado Libre Integration"])


def get_auth_service() -> GrowthMeliAuthService:
    return GrowthMeliAuthService()


def get_sync_service(
    auth_service: GrowthMeliAuthService = Depends(get_auth_service),
) -> GrowthMeliSyncService:
    return GrowthMeliSyncService(auth_service=auth_service)


def get_webhook_service(
    auth_service: GrowthMeliAuthService = Depends(get_auth_service),
    sync_service: GrowthMeliSyncService = Depends(get_sync_service),
) -> GrowthMeliWebhookService:
    return GrowthMeliWebhookService(auth_service=auth_service, sync_service=sync_service)


async def _get_company_meli_account(
    db: AsyncSession,
    *,
    company_id: UUID,
    account_id: UUID,
) -> MeliAccount:
    stmt = select(MeliAccount).where(MeliAccount.id == account_id, MeliAccount.company_id == company_id)
    account = (await db.execute(stmt)).scalar_one_or_none()
    if account is None:
        raise HTTPException(status_code=404, detail="Cuenta de Mercado Libre no encontrada para esta empresa")
    return account


async def _process_webhook_background(event_id: UUID, webhook_service: GrowthMeliWebhookService) -> None:
    try:
        session_factory = get_session_factory()
        async with session_factory() as db:
            await webhook_service.process_event(db, event_id)
            await db.commit()
    except Exception as exc:
        logger.warning("Procesamiento asíncrono diferido de webhook %s falló: %s", event_id, exc)


# ------------------------------------------------------------------
# OAuth 2.0 y autorización de cuentas
# ------------------------------------------------------------------


@router.get("/oauth/authorize-url", response_model=AuthorizeUrlResponse)
async def get_oauth_authorize_url(
    scopes: list[str] | None = Query(default=None),
    redirect_uri: str | None = Query(default=None),
    code_challenge: str | None = Query(default=None),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.CREATE)),
    auth_service: GrowthMeliAuthService = Depends(get_auth_service),
) -> AuthorizeUrlResponse:
    """Genera URL oficial de autorización OAuth 2.0 para Mercado Libre México con state firmado."""
    try:
        data = auth_service.build_authorization_url(
            company_id=ctx.company_id,
            user_id=ctx.user_id,
            scopes=scopes,
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
        )
        return AuthorizeUrlResponse(**data)
    except MeliAuthException as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/oauth/callback", response_model=OAuthCallbackResponse)
async def oauth_callback(
    code: str = Query(..., min_length=4),
    state: str = Query(..., min_length=8),
    redirect_uri: str | None = Query(default=None),
    code_verifier: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    auth_service: GrowthMeliAuthService = Depends(get_auth_service),
) -> OAuthCallbackResponse:
    """Recibe el callback OAuth 2.0, valida state anti-CSRF y guarda tokens cifrados."""
    try:
        account, auth_record = await auth_service.exchange_code_and_connect(
            db,
            code=code,
            state=state,
            redirect_uri=redirect_uri,
            code_verifier=code_verifier,
        )
        await db.commit()
        return OAuthCallbackResponse(
            meli_account_id=account.id,
            company_id=account.company_id,
            meli_user_id=account.meli_user_id,
            nickname=account.nickname,
            site_id=account.site_id,
            auth_status=auth_record.auth_status,
            granted_scopes=list(auth_record.granted_scopes or []),
            token_expires_at=account.token_expires_at,
            read_only_mode=auth_record.read_only_mode,
        )
    except (MeliStateValidationError, MeliAuthException, MeliAPIException) as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/oauth/refresh/{account_id}", response_model=TokenRefreshResponse)
async def refresh_account_oauth_token(
    account_id: UUID,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    auth_service: GrowthMeliAuthService = Depends(get_auth_service),
) -> TokenRefreshResponse:
    """Rota manualmente el refresh_token de un solo uso bajo lock distribuido."""
    account = await _get_company_meli_account(db, company_id=ctx.company_id, account_id=account_id)
    try:
        await auth_service.refresh_account_token(db, meli_account_id=account.id, force_refresh=True)
        await db.commit()
        await db.refresh(account)
        return TokenRefreshResponse(
            meli_account_id=account.id,
            auth_status="authorized",
            refreshed=True,
            token_expires_at=account.token_expires_at,
        )
    except MeliAPIException as exc:
        await db.commit()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


# ------------------------------------------------------------------
# Permisos, vendedor y consultas en modo solo lectura
# ------------------------------------------------------------------


@router.get("/accounts/{account_id}/capabilities", response_model=AccountCapabilitiesResponse)
async def get_account_capabilities(
    account_id: UUID,
    probe: bool = Query(default=True, description="Si es True consulta endpoints oficiales en modo lectura"),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    auth_service: GrowthMeliAuthService = Depends(get_auth_service),
) -> AccountCapabilitiesResponse:
    """Verifica permisos reales y endpoints disponibles para la cuenta conectada."""
    account = await _get_company_meli_account(db, company_id=ctx.company_id, account_id=account_id)
    if probe:
        try:
            auth_record = await auth_service.check_account_capabilities(db, account.id)
            await db.commit()
            return AccountCapabilitiesResponse.model_validate(auth_record)
        except MeliAPIException as exc:
            await db.rollback()
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    stmt = select(GrowthMeliAccountAuth).where(GrowthMeliAccountAuth.meli_account_id == account.id)
    auth_record = (await db.execute(stmt)).scalar_one_or_none()
    if auth_record is None:
        raise HTTPException(status_code=404, detail="No existe diagnóstico registrado para esta cuenta; ejecuta probe=true")
    return AccountCapabilitiesResponse.model_validate(auth_record)


@router.get("/accounts/{account_id}/seller")
async def get_seller_snapshot(
    account_id: UUID,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Devuelve la información normalizada del vendedor almacenada localmente."""
    account = await _get_company_meli_account(db, company_id=ctx.company_id, account_id=account_id)
    auth_record = (
        await db.execute(select(GrowthMeliAccountAuth).where(GrowthMeliAccountAuth.meli_account_id == account.id))
    ).scalar_one_or_none()
    return {
        "meli_account_id": str(account.id),
        "meli_user_id": account.meli_user_id,
        "nickname": account.nickname,
        "site_id": account.site_id,
        "read_only_mode": True,
        "seller_level_id": auth_record.seller_level_id if auth_record else None,
        "power_seller_status": auth_record.power_seller_status if auth_record else None,
        "seller_profile": auth_record.seller_profile if auth_record else None,
    }


@router.get("/accounts/{account_id}/listings", response_model=list[ListingSnapshotOut])
async def list_account_listings(
    account_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[ListingSnapshotOut]:
    await _get_company_meli_account(db, company_id=ctx.company_id, account_id=account_id)
    stmt = (
        select(GrowthMeliListing)
        .where(
            GrowthMeliListing.company_id == ctx.company_id,
            GrowthMeliListing.meli_account_id == account_id,
        )
        .order_by(desc(GrowthMeliListing.last_synced_at))
        .offset(offset)
        .limit(limit)
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [ListingSnapshotOut.model_validate(r) for r in rows]


@router.get("/accounts/{account_id}/orders", response_model=list[OrderSnapshotOut])
async def list_account_orders(
    account_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[OrderSnapshotOut]:
    await _get_company_meli_account(db, company_id=ctx.company_id, account_id=account_id)
    stmt = (
        select(GrowthMeliOrderSnapshot)
        .where(
            GrowthMeliOrderSnapshot.company_id == ctx.company_id,
            GrowthMeliOrderSnapshot.meli_account_id == account_id,
        )
        .order_by(desc(GrowthMeliOrderSnapshot.meli_date_created))
        .offset(offset)
        .limit(limit)
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [OrderSnapshotOut.model_validate(r) for r in rows]


@router.get("/accounts/{account_id}/promotions", response_model=list[PromotionSnapshotOut])
async def list_account_promotions(
    account_id: UUID,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[PromotionSnapshotOut]:
    await _get_company_meli_account(db, company_id=ctx.company_id, account_id=account_id)
    stmt = (
        select(GrowthMeliPromotionSnapshot)
        .where(
            GrowthMeliPromotionSnapshot.company_id == ctx.company_id,
            GrowthMeliPromotionSnapshot.meli_account_id == account_id,
        )
        .order_by(desc(GrowthMeliPromotionSnapshot.last_synced_at))
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [PromotionSnapshotOut.model_validate(r) for r in rows]


@router.get("/accounts/{account_id}/ads", response_model=list[AdsSnapshotOut])
async def list_account_ads(
    account_id: UUID,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[AdsSnapshotOut]:
    await _get_company_meli_account(db, company_id=ctx.company_id, account_id=account_id)
    stmt = (
        select(GrowthMeliAdsSnapshot)
        .where(
            GrowthMeliAdsSnapshot.company_id == ctx.company_id,
            GrowthMeliAdsSnapshot.meli_account_id == account_id,
        )
        .order_by(desc(GrowthMeliAdsSnapshot.last_synced_at))
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [AdsSnapshotOut.model_validate(r) for r in rows]


# ------------------------------------------------------------------
# Sincronización incremental y registro de errores
# ------------------------------------------------------------------


@router.post("/accounts/{account_id}/sync")
async def trigger_incremental_sync(
    account_id: UUID,
    body: SyncTriggerRequest | None = None,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    sync_service: GrowthMeliSyncService = Depends(get_sync_service),
) -> dict[str, Any]:
    """Ejecuta sincronización incremental de solo lectura (sin modificar publicaciones ni precios)."""
    await _get_company_meli_account(db, company_id=ctx.company_id, account_id=account_id)
    req = body or SyncTriggerRequest()
    try:
        result = await sync_service.sync_account(
            db,
            company_id=ctx.company_id,
            meli_account_id=account_id,
            resources=req.resources,
            lookback_days=req.lookback_days,
        )
        await db.commit()
        return result
    except MeliAPIException as exc:
        await db.commit()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/accounts/{account_id}/sync/status", response_model=list[SyncCursorOut])
async def get_sync_cursors(
    account_id: UUID,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[SyncCursorOut]:
    await _get_company_meli_account(db, company_id=ctx.company_id, account_id=account_id)
    stmt = (
        select(GrowthMeliSyncCursor)
        .where(
            GrowthMeliSyncCursor.company_id == ctx.company_id,
            GrowthMeliSyncCursor.meli_account_id == account_id,
        )
        .order_by(GrowthMeliSyncCursor.resource_type.asc())
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [SyncCursorOut.model_validate(r) for r in rows]


@router.get("/accounts/{account_id}/errors", response_model=list[ErrorLogOut])
async def list_account_errors(
    account_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[ErrorLogOut]:
    await _get_company_meli_account(db, company_id=ctx.company_id, account_id=account_id)
    stmt = (
        select(GrowthMeliErrorLog)
        .where(
            GrowthMeliErrorLog.company_id == ctx.company_id,
            GrowthMeliErrorLog.meli_account_id == account_id,
        )
        .order_by(desc(GrowthMeliErrorLog.created_at))
        .limit(limit)
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [ErrorLogOut.model_validate(r) for r in rows]


# ------------------------------------------------------------------
# Webhooks oficiales: recepción HTTP 200 rápida y recuperación
# ------------------------------------------------------------------


@router.post("/webhooks/meli", response_model=WebhookIngestResponse)
async def receive_meli_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    webhook_service: GrowthMeliWebhookService = Depends(get_webhook_service),
) -> WebhookIngestResponse:
    """Recibe notificaciones de Mercado Libre, valida firma/idempotencia y responde HTTP 200 inmediato."""
    try:
        raw_body = await request.body()
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Cuerpo JSON de webhook inválido") from exc

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="El webhook debe ser un objeto JSON")

    try:
        result = await webhook_service.ingest_webhook(
            db,
            payload=payload,
            x_signature=request.headers.get("x-signature"),
            x_request_id=request.headers.get("x-request-id"),
            query_data_id=request.query_params.get("data.id"),
            raw_body=raw_body,
        )
        await db.commit()
    except MeliAuthException as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    if not result.duplicate:
        background_tasks.add_task(_process_webhook_background, result.event_id, webhook_service)

    return WebhookIngestResponse(
        ok=True,
        event_id=result.event_id,
        status=result.status,
        duplicate=result.duplicate,
        signature_verified=result.signature_verified,
        topic=result.topic,
    )


@router.post("/webhooks/recover", response_model=WebhookRecoveryResponse)
async def recover_webhooks_and_sync_gaps(
    account_id: UUID | None = Query(default=None),
    stale_pending_seconds: int = Query(default=120, ge=0, le=86400),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    webhook_service: GrowthMeliWebhookService = Depends(get_webhook_service),
) -> WebhookRecoveryResponse:
    """Reintenta webhooks fallidos/estancados y reconcilia huecos mediante sincronización incremental."""
    if account_id is not None:
        await _get_company_meli_account(db, company_id=ctx.company_id, account_id=account_id)

    summary = await webhook_service.recover_missed_or_failed_events(
        db,
        company_id=ctx.company_id,
        meli_account_id=account_id,
        stale_pending_seconds=stale_pending_seconds,
    )
    await db.commit()
    return WebhookRecoveryResponse(**summary)
