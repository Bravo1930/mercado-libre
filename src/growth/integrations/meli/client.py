"""Cliente HTTP oficial de Mercado Libre México en modo estricto de solo lectura."""

from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, AsyncIterator
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import get_settings
from src.core.ssrf_protection import validate_safe_url
from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.integrations.meli.exceptions import (
    MeliAPIException,
    MeliPermissionDeniedError,
    MeliRateLimitException,
    MeliReadOnlyViolationError,
    MeliResourceNotFoundException,
)
from src.growth.models.meli_integration import GrowthMeliErrorLog

logger = logging.getLogger(__name__)


@dataclass
class RateLimitState:
    """Último estado reportado por encabezados x-ratelimit de Mercado Libre."""

    limit: int | None = None
    remaining: int | None = None
    reset_seconds: float | None = None
    updated_at: datetime | None = None


class GrowthMeliAPIClient:
    """Cliente asíncrono oficial de Mercado Libre México (exclusivamente operaciones GET)."""

    MAX_ITEMS_BATCH = 20
    MAX_VISITS_BATCH = 50
    DEFAULT_PAGE_SIZE = 50

    def __init__(
        self,
        *,
        db: AsyncSession,
        meli_account_id: UUID,
        company_id: UUID,
        auth_service: GrowthMeliAuthService | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
        max_retries: int = 3,
        base_backoff_seconds: float = 0.5,
        max_concurrency: int = 4,
    ) -> None:
        self.settings = get_settings()
        self.db = db
        self.meli_account_id = meli_account_id
        self.company_id = company_id
        self.auth_service = auth_service or GrowthMeliAuthService(http_transport=http_transport)
        self._http_transport = http_transport
        self.max_retries = max_retries
        self.base_backoff_seconds = base_backoff_seconds
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self.rate_limit = RateLimitState()

        api_base = (self.settings.MELI_API_BASE_URL or "https://api.mercadolibre.com").rstrip("/")
        validate_safe_url(api_base, resolve_dns=False)
        self._api_base = api_base
        self._client = httpx.AsyncClient(
            base_url=api_base,
            timeout=httpx.Timeout(25.0),
            trust_env=False,
            transport=http_transport,
        )

    async def __aenter__(self) -> GrowthMeliAPIClient:
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    def _update_rate_limits(self, headers: httpx.Headers) -> None:
        try:
            if "x-ratelimit-limit" in headers:
                self.rate_limit.limit = int(headers["x-ratelimit-limit"])
            if "x-ratelimit-remaining" in headers:
                self.rate_limit.remaining = int(headers["x-ratelimit-remaining"])
            if "x-ratelimit-reset" in headers:
                self.rate_limit.reset_seconds = float(headers["x-ratelimit-reset"])
            self.rate_limit.updated_at = datetime.now(timezone.utc)
        except (TypeError, ValueError):
            pass

    async def _respect_rate_limit_window(self) -> None:
        if self.rate_limit.remaining is not None and self.rate_limit.remaining <= 1:
            wait_s = min(max(self.rate_limit.reset_seconds or 0.5, 0.1), 3.0)
            await asyncio.sleep(wait_s)

    async def _record_error(
        self,
        *,
        operation: str,
        endpoint: str,
        http_status: int | None,
        error_code: str | None,
        message: str,
        retryable: bool,
        attempt_number: int,
    ) -> None:
        self.db.add(
            GrowthMeliErrorLog(
                company_id=self.company_id,
                meli_account_id=self.meli_account_id,
                operation=operation,
                endpoint=endpoint[:256],
                http_status=http_status,
                error_code=error_code,
                message=message[:2000],
                retryable=retryable,
                attempt_number=attempt_number,
            )
        )
        await self.db.flush()

    async def get(
        self,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        operation: str = "meli_get",
        method: str = "GET",
    ) -> Any:
        """Ejecuta exclusivamente peticiones GET oficiales con refresh automático y backoff."""
        if method.upper() != "GET":
            raise MeliReadOnlyViolationError(method.upper(), endpoint)

        normalized_endpoint = endpoint if endpoint.startswith("/") else f"/{endpoint}"
        token = await self.auth_service.get_valid_access_token(self.db, self.meli_account_id)
        refreshed_after_401 = False

        async with self._semaphore:
            await self._respect_rate_limit_window()

            for attempt in range(1, self.max_retries + 2):
                headers = {
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                }
                if extra_headers:
                    headers.update(extra_headers)

                try:
                    resp = await self._client.request(
                        "GET",
                        normalized_endpoint,
                        params=params,
                        headers=headers,
                    )
                except httpx.RequestError as exc:
                    retryable = attempt <= self.max_retries
                    await self._record_error(
                        operation=operation,
                        endpoint=normalized_endpoint,
                        http_status=None,
                        error_code="network_error",
                        message=str(exc),
                        retryable=retryable,
                        attempt_number=attempt,
                    )
                    if retryable:
                        await asyncio.sleep(self._compute_backoff(attempt))
                        continue
                    raise MeliAPIException(f"Error de red consultando {normalized_endpoint}: {exc}") from exc

                self._update_rate_limits(resp.headers)

                if resp.status_code == 401 and not refreshed_after_401:
                    refreshed_after_401 = True
                    token = await self.auth_service.get_valid_access_token(
                        self.db,
                        self.meli_account_id,
                        force_refresh=True,
                        failed_access_token=token,
                    )
                    continue

                if resp.status_code == 429:
                    retry_after = float(resp.headers.get("Retry-After") or self._compute_backoff(attempt))
                    retryable = attempt <= self.max_retries
                    await self._record_error(
                        operation=operation,
                        endpoint=normalized_endpoint,
                        http_status=429,
                        error_code="rate_limit_exceeded",
                        message=f"Rate limit 429 en {normalized_endpoint} (retry_after={retry_after}s)",
                        retryable=retryable,
                        attempt_number=attempt,
                    )
                    if retryable:
                        await asyncio.sleep(min(retry_after, 5.0))
                        continue
                    raise MeliRateLimitException(
                        f"Límite de solicitudes excedido en {normalized_endpoint}",
                        retry_after=retry_after,
                    )

                if resp.status_code >= 500:
                    body = self._safe_json(resp)
                    retryable = attempt <= self.max_retries
                    await self._record_error(
                        operation=operation,
                        endpoint=normalized_endpoint,
                        http_status=resp.status_code,
                        error_code=str(body.get("error") or "server_error"),
                        message=str(body.get("message") or f"HTTP {resp.status_code}"),
                        retryable=retryable,
                        attempt_number=attempt,
                    )
                    if retryable:
                        await asyncio.sleep(self._compute_backoff(attempt))
                        continue
                    raise MeliAPIException(
                        str(body.get("message") or f"Error del servidor Mercado Libre ({resp.status_code})"),
                        status_code=resp.status_code,
                        error_code=str(body.get("error") or "server_error"),
                    )

                if resp.status_code == 403:
                    body = self._safe_json(resp)
                    msg = str(body.get("message") or body.get("error") or "Permiso denegado en Mercado Libre")
                    code = str(body.get("error") or "forbidden")
                    await self._record_error(
                        operation=operation,
                        endpoint=normalized_endpoint,
                        http_status=403,
                        error_code=code,
                        message=msg,
                        retryable=False,
                        attempt_number=attempt,
                    )
                    raise MeliPermissionDeniedError(msg, status_code=403, error_code=code)

                if resp.status_code == 404:
                    body = self._safe_json(resp)
                    raise MeliResourceNotFoundException(
                        normalized_endpoint,
                        str(body.get("message") or "404"),
                    )

                if resp.status_code >= 400:
                    body = self._safe_json(resp)
                    msg = str(body.get("message") or body.get("error") or f"Error HTTP {resp.status_code}")
                    code = str(body.get("error") or "bad_request")
                    await self._record_error(
                        operation=operation,
                        endpoint=normalized_endpoint,
                        http_status=resp.status_code,
                        error_code=code,
                        message=msg,
                        retryable=False,
                        attempt_number=attempt,
                    )
                    raise MeliAPIException(msg, status_code=resp.status_code, error_code=code)

                if not resp.content:
                    return {}
                return resp.json()

        raise MeliAPIException(f"Se agotaron los reintentos consultando {normalized_endpoint}")

    def _compute_backoff(self, attempt: int) -> float:
        jitter = random.uniform(0.05, 0.25)
        return (self.base_backoff_seconds * (2 ** (attempt - 1))) + jitter

    @staticmethod
    def _safe_json(resp: httpx.Response) -> dict[str, Any]:
        try:
            data = resp.json()
            return data if isinstance(data, dict) else {"raw": data}
        except Exception:
            return {"message": resp.text[:500]}

    # ------------------------------------------------------------------
    # 5. Consulta de información del vendedor
    # ------------------------------------------------------------------

    async def get_seller_info(self) -> dict[str, Any]:
        return await self.get("/users/me", operation="get_seller_info")

    # ------------------------------------------------------------------
    # 6. Consulta de publicaciones (paginada + multiget hasta 20)
    # ------------------------------------------------------------------

    async def search_item_ids(
        self,
        meli_user_id: int,
        *,
        offset: int = 0,
        limit: int = DEFAULT_PAGE_SIZE,
        status: str | None = None,
        scroll_id: str | None = None,
        use_scan: bool = False,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": min(max(limit, 1), 100)}
        if use_scan:
            params["search_type"] = "scan"
            if scroll_id:
                params["scroll_id"] = scroll_id
        else:
            params["offset"] = max(offset, 0)
        if status:
            params["status"] = status
        return await self.get(
            f"/users/{meli_user_id}/items/search",
            params=params,
            operation="search_item_ids",
        )

    async def iter_all_item_ids(
        self,
        meli_user_id: int,
        *,
        status: str | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
        max_pages: int = 200,
    ) -> AsyncIterator[list[str]]:
        """Itera páginas de IDs usando offset y cambia a scan/scroll_id si supera 1000 resultados."""
        first = await self.search_item_ids(meli_user_id, offset=0, limit=limit, status=status)
        total = int((first.get("paging") or {}).get("total") or 0)
        results = [str(i) for i in (first.get("results") or [])]

        if total > 1000:
            scroll_id: str | None = None
            seen_scrolls: set[str] = set()
            for _ in range(max_pages):
                page = await self.search_item_ids(
                    meli_user_id, limit=min(limit, 100), status=status, scroll_id=scroll_id, use_scan=True
                )
                batch = [str(i) for i in (page.get("results") or [])]
                if not batch:
                    break
                yield batch
                next_scroll = page.get("scroll_id")
                if not next_scroll or next_scroll in seen_scrolls:
                    break
                seen_scrolls.add(str(next_scroll))
                scroll_id = str(next_scroll)
            return

        if results:
            yield results
        offset = len(results)
        pages = 1
        while offset < total and pages < max_pages:
            page = await self.search_item_ids(meli_user_id, offset=offset, limit=limit, status=status)
            batch = [str(i) for i in (page.get("results") or [])]
            if not batch:
                break
            yield batch
            offset += len(batch)
            pages += 1

    async def get_items_batch(self, item_ids: list[str]) -> list[dict[str, Any]]:
        """Consulta detalle de publicaciones en lotes de hasta 20 vía multiget oficial."""
        items: list[dict[str, Any]] = []
        for idx in range(0, len(item_ids), self.MAX_ITEMS_BATCH):
            chunk = item_ids[idx : idx + self.MAX_ITEMS_BATCH]
            if not chunk:
                continue
            resp = await self.get(
                "/items",
                params={"ids": ",".join(chunk), "include_attributes": "all"},
                operation="get_items_batch",
            )
            if isinstance(resp, list):
                for entry in resp:
                    if isinstance(entry, dict) and entry.get("code") == 200 and isinstance(entry.get("body"), dict):
                        items.append(entry["body"])
        return items

    async def get_item(self, item_id: str) -> dict[str, Any]:
        return await self.get(f"/items/{item_id}", params={"include_attributes": "all"}, operation="get_item")

    async def get_item_description(self, item_id: str) -> dict[str, Any]:
        return await self.get(f"/items/{item_id}/description", operation="get_item_description")

    # ------------------------------------------------------------------
    # 7. Consulta de precios
    # ------------------------------------------------------------------

    async def get_item_prices(self, item_id: str) -> dict[str, Any]:
        try:
            data = await self.get(f"/items/{item_id}/prices", operation="get_item_prices")
            return data if isinstance(data, dict) else {"prices": []}
        except MeliResourceNotFoundException:
            return {"id": item_id, "prices": []}

    # ------------------------------------------------------------------
    # 8. Consulta de ventas y órdenes (incremental paginado)
    # ------------------------------------------------------------------

    async def search_orders(
        self,
        meli_user_id: int,
        *,
        offset: int = 0,
        limit: int = DEFAULT_PAGE_SIZE,
        date_updated_from: datetime | None = None,
        date_created_from: datetime | None = None,
        sort: str = "date_desc",
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "seller": meli_user_id,
            "offset": max(offset, 0),
            "limit": min(max(limit, 1), 50),
            "sort": sort,
        }
        if date_updated_from is not None:
            dt = date_updated_from.astimezone(timezone.utc)
            params["order.date_last_updated.from"] = dt.strftime("%Y-%m-%dT%H:%M:%S.000-00:00")
        if date_created_from is not None:
            dt = date_created_from.astimezone(timezone.utc)
            params["order.date_created.from"] = dt.strftime("%Y-%m-%dT%H:%M:%S.000-00:00")
        return await self.get("/orders/search", params=params, operation="search_orders")

    async def iter_orders(
        self,
        meli_user_id: int,
        *,
        date_updated_from: datetime | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
        max_pages: int = 200,
    ) -> AsyncIterator[list[dict[str, Any]]]:
        offset = 0
        for _ in range(max_pages):
            page = await self.search_orders(
                meli_user_id,
                offset=offset,
                limit=limit,
                date_updated_from=date_updated_from,
                sort="date_asc",
            )
            results = page.get("results") or []
            if not results:
                break
            yield results
            paging = page.get("paging") or {}
            total = int(paging.get("total") or 0)
            offset += len(results)
            if offset >= total:
                break

    async def get_order(self, order_id: int) -> dict[str, Any]:
        return await self.get(f"/orders/{order_id}", operation="get_order")

    # ------------------------------------------------------------------
    # 9. Consulta de inventario cuando esté disponible
    # ------------------------------------------------------------------

    async def get_user_product_stock(self, user_product_id: str) -> dict[str, Any]:
        return await self.get(f"/user-products/{user_product_id}/stock", operation="get_user_product_stock")

    async def get_fulfillment_operations(
        self,
        meli_user_id: int,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        return await self.get(
            "/stock/fulfillment/operations/search",
            params={"seller_id": meli_user_id, "offset": offset, "limit": limit},
            operation="get_fulfillment_operations",
        )

    # ------------------------------------------------------------------
    # 10. Consulta de visitas y métricas autorizadas
    # ------------------------------------------------------------------

    async def get_items_visits(self, item_ids: list[str]) -> dict[str, int]:
        aggregated: dict[str, int] = {}
        for idx in range(0, len(item_ids), self.MAX_VISITS_BATCH):
            chunk = item_ids[idx : idx + self.MAX_VISITS_BATCH]
            if not chunk:
                continue
            resp = await self.get("/visits/items", params={"ids": ",".join(chunk)}, operation="get_items_visits")
            if isinstance(resp, dict):
                for k, v in resp.items():
                    if isinstance(v, (int, float)):
                        aggregated[str(k)] = int(v)
        return aggregated

    async def get_item_visits_time_window(
        self,
        item_id: str,
        *,
        last: int = 30,
        unit: str = "day",
    ) -> dict[str, Any]:
        return await self.get(
            f"/items/{item_id}/visits/time_window",
            params={"last": last, "unit": unit},
            operation="get_item_visits_time_window",
        )

    # ------------------------------------------------------------------
    # 11. Consulta de promociones (solo lectura)
    # ------------------------------------------------------------------

    async def get_seller_promotions(
        self,
        meli_user_id: int,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        try:
            data = await self.get(
                f"/seller-promotions/users/{meli_user_id}",
                params={"app_version": "v2", "limit": limit, "offset": offset},
                operation="get_seller_promotions",
            )
            return data if isinstance(data, dict) else {"results": []}
        except MeliResourceNotFoundException:
            return {"results": []}

    async def get_promotion_items(
        self,
        promotion_id: str,
        promotion_type: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        try:
            data = await self.get(
                f"/seller-promotions/promotions/{promotion_id}/items",
                params={
                    "promotion_type": promotion_type,
                    "app_version": "v2",
                    "limit": limit,
                    "offset": offset,
                },
                operation="get_promotion_items",
            )
            return data if isinstance(data, dict) else {"results": []}
        except MeliResourceNotFoundException:
            return {"results": []}

    # ------------------------------------------------------------------
    # 12. Consulta de publicidad (Product Ads) si existen permisos
    # ------------------------------------------------------------------

    async def get_product_ads_advertisers(self) -> list[dict[str, Any]]:
        resp = await self.get(
            "/advertising/advertisers",
            params={"product_id": "PADS"},
            extra_headers={"Api-Version": "1"},
            operation="get_product_ads_advertisers",
        )
        if isinstance(resp, dict):
            return list(resp.get("advertisers") or [])
        return []

    async def get_product_ads_campaigns(
        self,
        advertiser_id: int,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "limit": limit,
            "offset": offset,
            "metrics": (
                "clicks,prints,cost,cpc,ctr,direct_amount,indirect_amount,"
                "total_amount,direct_units_quantity,indirect_units_quantity,acos,roas"
            ),
        }
        if date_from is not None:
            params["date_from"] = date_from.isoformat()
        if date_to is not None:
            params["date_to"] = date_to.isoformat()
        return await self.get(
            f"/advertising/advertisers/{advertiser_id}/product_ads/campaigns/search",
            params=params,
            extra_headers={"Api-Version": "1"},
            operation="get_product_ads_campaigns",
        )

    async def get_product_ads_ads(
        self,
        advertiser_id: int,
        *,
        campaign_id: int | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "limit": limit,
            "offset": offset,
            "metrics": (
                "clicks,prints,cost,cpc,ctr,direct_amount,indirect_amount,"
                "total_amount,direct_units_quantity,indirect_units_quantity,acos,roas"
            ),
        }
        if campaign_id is not None:
            params["campaign_id"] = campaign_id
        if date_from is not None:
            params["date_from"] = date_from.isoformat()
        if date_to is not None:
            params["date_to"] = date_to.isoformat()
        data = await self.get(
            f"/advertising/advertisers/{advertiser_id}/product_ads/ads/search",
            params=params,
            extra_headers={"Api-Version": "2"},
            operation="get_product_ads_ads",
        )
        return data if isinstance(data, dict) else {"results": []}

    async def get_product_ads_items(
        self,
        advertiser_id: int,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "limit": limit,
            "offset": offset,
            "metrics": (
                "clicks,prints,cost,cpc,ctr,direct_amount,indirect_amount,"
                "total_amount,direct_units_quantity,indirect_units_quantity,acos,roas"
            ),
        }
        if date_from is not None:
            params["date_from"] = date_from.isoformat()
        if date_to is not None:
            params["date_to"] = date_to.isoformat()
        data = await self.get(
            f"/advertising/advertisers/{advertiser_id}/product_ads/items",
            params=params,
            extra_headers={"Api-Version": "2"},
            operation="get_product_ads_items",
        )
        return data if isinstance(data, dict) else {"results": []}

    # ------------------------------------------------------------------
    # 13. Búsqueda pública, catálogo, tarifas y tendencias (solo lectura)
    # ------------------------------------------------------------------

    async def search_site_items(
        self,
        *,
        site_id: str = "MLM",
        query: str | None = None,
        category_id: str | None = None,
        catalog_product_id: str | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"offset": max(offset, 0), "limit": min(max(limit, 1), 50)}
        if query:
            params["q"] = query
        if category_id:
            params["category"] = category_id
        if catalog_product_id:
            params["catalog_product_id"] = catalog_product_id
        data = await self.get(f"/sites/{site_id}/search", params=params, operation="search_site_items")
        return data if isinstance(data, dict) else {"results": []}

    async def get_catalog_product(self, catalog_product_id: str) -> dict[str, Any]:
        data = await self.get(f"/products/{catalog_product_id}", operation="get_catalog_product")
        return data if isinstance(data, dict) else {}

    async def search_catalog_products(
        self,
        *,
        site_id: str = "MLM",
        query: str,
        limit: int = 5,
    ) -> dict[str, Any]:
        data = await self.get(
            "/products/search",
            params={"site_id": site_id, "status": "active", "q": query, "limit": min(max(limit, 1), 20)},
            operation="search_catalog_products",
        )
        return data if isinstance(data, dict) else {"results": []}

    async def get_catalog_product_items(self, catalog_product_id: str, *, limit: int = 20) -> dict[str, Any]:
        data = await self.get(
            f"/products/{catalog_product_id}/items",
            params={"limit": min(max(limit, 1), 50)},
            operation="get_catalog_product_items",
        )
        return data if isinstance(data, dict) else {"results": []}

    async def get_listing_prices(
        self,
        *,
        site_id: str = "MLM",
        price: float,
        category_id: str | None = None,
        listing_type_id: str | None = None,
    ) -> Any:
        params: dict[str, Any] = {"price": price}
        if category_id:
            params["category_id"] = category_id
        if listing_type_id:
            params["listing_type_id"] = listing_type_id
        return await self.get(f"/sites/{site_id}/listing_prices", params=params, operation="get_listing_prices")

    async def get_item_shipping_options(self, item_id: str) -> dict[str, Any]:
        data = await self.get(f"/items/{item_id}/shipping_options", operation="get_item_shipping_options")
        return data if isinstance(data, dict) else {}

    async def get_category_trends(self, *, site_id: str = "MLM", category_id: str | None = None) -> list[dict[str, Any]]:
        endpoint = f"/trends/{site_id}/{category_id}" if category_id else f"/trends/{site_id}"
        data = await self.get(endpoint, operation="get_category_trends")
        return list(data) if isinstance(data, list) else []

    # ------------------------------------------------------------------
    # 14. Calidad de publicación, salud oficial y atributos de categoría
    # ------------------------------------------------------------------

    async def get_item_health(self, item_id: str) -> dict[str, Any]:
        data = await self.get(f"/items/{item_id}/health", operation="get_item_health")
        return data if isinstance(data, dict) else {}

    async def get_item_health_actions(self, item_id: str) -> dict[str, Any]:
        data = await self.get(f"/items/{item_id}/health/actions", operation="get_item_health_actions")
        return data if isinstance(data, dict) else {}

    async def get_category_attributes(self, category_id: str) -> list[dict[str, Any]]:
        data = await self.get(f"/categories/{category_id}/attributes", operation="get_category_attributes")
        return list(data) if isinstance(data, list) else []

    async def get_category_detail(self, category_id: str) -> dict[str, Any]:
        data = await self.get(f"/categories/{category_id}", operation="get_category_detail")
        return data if isinstance(data, dict) else {}

    async def discover_domain(self, *, site_id: str = "MLM", query: str) -> list[dict[str, Any]]:
        data = await self.get(
            f"/sites/{site_id}/domain_discovery/search",
            params={"q": query},
            operation="discover_domain",
        )
        return list(data) if isinstance(data, list) else []

    # ------------------------------------------------------------------
    # 15. Ejecución explícitamente autorizada por usuario (Pricing Engine)
    # ------------------------------------------------------------------

    async def update_item_price_authorized(
        self,
        item_id: str,
        new_price: float,
        *,
        authorization_confirmed: bool = False,
    ) -> dict[str, Any]:
        """Envía PUT /items/{id} ÚNICAMENTE cuando existe autorización humana confirmada."""
        endpoint = f"/items/{item_id}"
        if not authorization_confirmed:
            raise MeliReadOnlyViolationError("PUT", endpoint)

        token = await self.auth_service.get_valid_access_token(self.db, self.meli_account_id)
        async with self._semaphore:
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
            resp = await self._client.request(
                "PUT",
                endpoint,
                json={"price": round(float(new_price), 2)},
                headers=headers,
            )
            self._update_rate_limits(resp.headers)
            if resp.status_code == 401:
                token = await self.auth_service.get_valid_access_token(
                    self.db,
                    self.meli_account_id,
                    force_refresh=True,
                    failed_access_token=token,
                )
                headers["Authorization"] = f"Bearer {token}"
                resp = await self._client.request(
                    "PUT",
                    endpoint,
                    json={"price": round(float(new_price), 2)},
                    headers=headers,
                )
            if resp.status_code >= 400:
                body = self._safe_json(resp)
                msg = str(body.get("message") or body.get("error") or f"HTTP {resp.status_code}")
                await self._record_error(
                    operation="update_item_price_authorized",
                    endpoint=endpoint,
                    http_status=resp.status_code,
                    error_code=str(body.get("error") or "price_update_failed"),
                    message=msg,
                    retryable=resp.status_code >= 500,
                    attempt_number=1,
                )
                raise MeliAPIException(msg, status_code=resp.status_code)
            return resp.json() if resp.content else {"id": item_id, "price": round(float(new_price), 2)}

    async def execute_authorized_action(
        self,
        *,
        method: str,
        endpoint: str,
        json_payload: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        authorization_confirmed: bool = False,
        approval_backend_verified: bool = False,
        operation: str = "approval_center_action",
    ) -> dict[str, Any]:
        """
        Ejecuta acciones autorizadas sobre APIs oficiales de Mercado Libre.
        Exige confirmación dual de autorización y verificación backend registrada.
        """
        upper_method = method.upper().strip()
        normalized_endpoint = endpoint if endpoint.startswith("/") else f"/{endpoint}"
        if not authorization_confirmed or not approval_backend_verified:
            raise MeliReadOnlyViolationError(upper_method, normalized_endpoint)

        if upper_method not in {"PUT", "POST", "DELETE"}:
            raise MeliReadOnlyViolationError(upper_method, normalized_endpoint)

        allowed_prefixes = (
            "/items/",
            "/seller-promotions/",
            "/advertising/",
            "/users/",
        )
        if not normalized_endpoint.startswith(allowed_prefixes):
            raise MeliAPIException(
                f"Endpoint '{normalized_endpoint}' fuera de lista blanca oficial de Approval Center.",
                status_code=400,
            )

        token = await self.auth_service.get_valid_access_token(self.db, self.meli_account_id)
        async with self._semaphore:
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
            if extra_headers:
                headers.update(extra_headers)
            resp = await self._client.request(
                upper_method,
                normalized_endpoint,
                json=json_payload,
                headers=headers,
            )
            self._update_rate_limits(resp.headers)
            if resp.status_code == 401:
                token = await self.auth_service.get_valid_access_token(
                    self.db,
                    self.meli_account_id,
                    force_refresh=True,
                    failed_access_token=token,
                )
                headers["Authorization"] = f"Bearer {token}"
                resp = await self._client.request(
                    upper_method,
                    normalized_endpoint,
                    json=json_payload,
                    headers=headers,
                )

            body = self._safe_json(resp) if resp.content else {}
            if resp.status_code >= 400:
                msg = str(body.get("message") or body.get("error") or f"HTTP {resp.status_code}")
                await self._record_error(
                    operation=operation,
                    endpoint=normalized_endpoint,
                    http_status=resp.status_code,
                    error_code=str(body.get("error") or "authorized_action_failed"),
                    message=msg,
                    retryable=resp.status_code >= 500,
                    attempt_number=1,
                )
                raise MeliAPIException(
                    msg,
                    status_code=resp.status_code,
                    error_code=str(body.get("error") or "authorized_action_failed"),
                )
            return {
                "http_status": resp.status_code,
                "payload": body if isinstance(body, dict) else {"raw": body},
            }
