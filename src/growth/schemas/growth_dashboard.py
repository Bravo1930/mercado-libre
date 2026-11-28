"""Esquemas Pydantic del DASHBOARD EJECUTIVO de MELI GROWTH AI."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from pydantic import BaseModel, Field


class IndicatorValueOut(BaseModel):
    """Indicador ejecutivo con trazabilidad estricta: confirmado vs estimado vs no disponible."""

    key: str
    label: str
    value: float | int | None = None
    unit: str = "count"  # MXN | pct | count
    data_nature: str  # confirmed | estimated | unavailable
    previous_value: float | int | None = None
    delta_value: float | None = None
    delta_pct: float | None = None
    source_note: str


class GrowthDashboardRefreshRequest(BaseModel):
    meli_account_id: UUID | None = None
    preset: str = "30d"
    date_from: date | None = None
    date_to: date | None = None
    sku: str | None = Field(default=None, max_length=120)
    category_id: str | None = Field(default=None, max_length=64)
    compare: bool = True
    rescan_opportunities: bool = True
