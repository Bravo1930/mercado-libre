"""Motor determinista de economía unitaria, competencia observable y scoring 0-100."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from statistics import median
from typing import Any


def _q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _to_dec(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


@dataclass(frozen=True)
class UnitEconomicsResult:
    my_price: Decimal
    unit_cost: Decimal | None
    cost_source: str
    commission_amount: Decimal | None
    commission_pct: Decimal | None
    fixed_fee_amount: Decimal | None
    commission_source: str
    shipping_cost: Decimal | None
    shipping_source: str
    packaging_handling_cost: Decimal | None
    tax_retention_amount: Decimal | None
    net_margin_mxn: Decimal | None
    net_margin_pct: Decimal | None
    break_even_price: Decimal | None
    recommended_floor_price: Decimal | None
    profitable_at_current_price: bool | None
    profitable_to_match_min_comp: bool | None
    margin_at_min_comp_mxn: Decimal | None
    margin_at_min_comp_pct: Decimal | None


def compute_unit_economics(
    *,
    my_price: Decimal,
    unit_cost: Decimal | None,
    cost_source: str,
    commission_amount: Decimal | None,
    commission_pct: Decimal | None,
    fixed_fee_amount: Decimal | None,
    commission_source: str,
    shipping_cost: Decimal | None,
    shipping_source: str,
    packaging_handling_cost: Decimal = Decimal("0.00"),
    tax_retention_rate: Decimal = Decimal("0.00"),
    comp_min_price: Decimal | None = None,
    target_margin_pct: Decimal = Decimal("0.15"),
) -> UnitEconomicsResult:
    """Calcula rentabilidad neta real sin asumir costos faltantes ni confundir precio bajo con margen."""
    resolved_fixed = fixed_fee_amount if fixed_fee_amount is not None else Decimal("0.00")
    resolved_shipping = shipping_cost if shipping_cost is not None else Decimal("0.00")
    resolved_pkg = packaging_handling_cost or Decimal("0.00")

    # Resolvemos tasa de comisión efectiva para simulaciones exactas de break-even y match.
    eff_comm_pct = commission_pct
    if eff_comm_pct is None and commission_amount is not None and my_price > 0:
        eff_comm_pct = (commission_amount / my_price).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    resolved_comm_amt = commission_amount
    if resolved_comm_amt is None and eff_comm_pct is not None and my_price > 0:
        resolved_comm_amt = _q2(my_price * eff_comm_pct)

    tax_amt: Decimal | None = _q2(my_price * tax_retention_rate) if my_price > 0 and tax_retention_rate > 0 else Decimal("0.00")

    net_margin_mxn: Decimal | None = None
    net_margin_pct: Decimal | None = None
    break_even_price: Decimal | None = None
    recommended_floor_price: Decimal | None = None
    profitable_at_current: bool | None = None
    profitable_to_match: bool | None = None
    margin_at_min_mxn: Decimal | None = None
    margin_at_min_pct: Decimal | None = None

    has_cost = unit_cost is not None and unit_cost > 0
    has_fee = resolved_comm_amt is not None and commission_source != "unavailable"
    has_shipping_known = shipping_source != "unavailable"

    if has_cost and has_fee and has_shipping_known and my_price > 0:
        total_deductions = (
            unit_cost
            + resolved_comm_amt
            + resolved_fixed
            + resolved_shipping
            + resolved_pkg
            + (tax_amt or Decimal("0.00"))
        )
        net_margin_mxn = _q2(my_price - total_deductions)
        net_margin_pct = _q2((net_margin_mxn / my_price) * Decimal("100"))
        profitable_at_current = net_margin_mxn > Decimal("0.00")

        var_rate = (eff_comm_pct or Decimal("0.00")) + tax_retention_rate
        fixed_costs = unit_cost + resolved_fixed + resolved_shipping + resolved_pkg
        if var_rate < Decimal("1.00"):
            break_even_price = _q2(fixed_costs / (Decimal("1.00") - var_rate))
        if (var_rate + target_margin_pct) < Decimal("1.00"):
            recommended_floor_price = _q2(fixed_costs / (Decimal("1.00") - var_rate - target_margin_pct))

        if comp_min_price is not None and comp_min_price > 0 and eff_comm_pct is not None:
            match_comm = _q2(comp_min_price * eff_comm_pct)
            match_tax = _q2(comp_min_price * tax_retention_rate) if tax_retention_rate > 0 else Decimal("0.00")
            margin_at_min_mxn = _q2(
                comp_min_price - unit_cost - match_comm - resolved_fixed - resolved_shipping - resolved_pkg - match_tax
            )
            margin_at_min_pct = _q2((margin_at_min_mxn / comp_min_price) * Decimal("100"))
            profitable_to_match = margin_at_min_mxn > Decimal("0.00")

    return UnitEconomicsResult(
        my_price=_q2(my_price),
        unit_cost=_q2(unit_cost) if unit_cost is not None else None,
        cost_source=cost_source,
        commission_amount=resolved_comm_amt,
        commission_pct=eff_comm_pct,
        fixed_fee_amount=resolved_fixed if fixed_fee_amount is not None else None,
        commission_source=commission_source,
        shipping_cost=resolved_shipping if has_shipping_known else None,
        shipping_source=shipping_source,
        packaging_handling_cost=_q2(resolved_pkg),
        tax_retention_amount=tax_amt,
        net_margin_mxn=net_margin_mxn,
        net_margin_pct=net_margin_pct,
        break_even_price=break_even_price,
        recommended_floor_price=recommended_floor_price,
        profitable_at_current_price=profitable_at_current,
        profitable_to_match_min_comp=profitable_to_match,
        margin_at_min_comp_mxn=margin_at_min_mxn,
        margin_at_min_comp_pct=margin_at_min_pct,
    )


def compute_comparable_stats(
    my_price: Decimal,
    comparable_prices: list[Decimal],
) -> dict[str, Any]:
    """Calcula estadísticas observables reales de precios sin inventar competidores."""
    valid = sorted(p for p in comparable_prices if p > 0)
    if not valid:
        return {
            "comparable_count": 0,
            "comp_min_price": None,
            "comp_median_price": None,
            "comp_avg_price": None,
            "comp_max_price": None,
            "price_diff_vs_min_mxn": None,
            "price_diff_vs_min_pct": None,
            "price_diff_vs_median_mxn": None,
            "price_diff_vs_median_pct": None,
            "price_position": "no_comparables",
        }

    comp_min = _q2(valid[0])
    comp_max = _q2(valid[-1])
    comp_med = _q2(Decimal(str(median([float(x) for x in valid]))))
    comp_avg = _q2(sum(valid, Decimal("0.00")) / Decimal(len(valid)))

    diff_min_mxn = _q2(my_price - comp_min)
    diff_min_pct = _q2((diff_min_mxn / comp_min) * Decimal("100")) if comp_min > 0 else None

    diff_med_mxn = _q2(my_price - comp_med)
    diff_med_pct = _q2((diff_med_mxn / comp_med) * Decimal("100")) if comp_med > 0 else None

    if my_price <= comp_min:
        pos = "cheapest"
    elif my_price >= comp_max:
        pos = "most_expensive"
    elif diff_med_pct is not None and abs(diff_med_pct) <= Decimal("2.00"):
        pos = "at_median"
    elif my_price < comp_med:
        pos = "below_median"
    else:
        pos = "above_median"

    return {
        "comparable_count": len(valid),
        "comp_min_price": comp_min,
        "comp_median_price": comp_med,
        "comp_avg_price": comp_avg,
        "comp_max_price": comp_max,
        "price_diff_vs_min_mxn": diff_min_mxn,
        "price_diff_vs_min_pct": diff_min_pct,
        "price_diff_vs_median_mxn": diff_med_mxn,
        "price_diff_vs_median_pct": diff_med_pct,
        "price_position": pos,
    }


def compute_confidence(
    *,
    has_cost: bool,
    has_commission: bool,
    has_shipping: bool,
    comparable_count: int,
    has_own_orders: bool,
    has_own_visits: bool,
    has_attributes_or_catalog: bool,
    trends_available: bool,
) -> tuple[int, str, dict[str, Any]]:
    """Calcula nivel de confianza del análisis (0-100) y lista explícita de datos faltantes."""
    score = 0
    missing_fields: list[str] = []

    if has_cost:
        score += 20
    else:
        missing_fields.append("Costo unitario (COGS) no vinculado en ERP")

    if has_commission:
        score += 15
    else:
        missing_fields.append("Comisión oficial MeLi no proporcionada por endpoint")

    if has_shipping:
        score += 10
    else:
        missing_fields.append("Costo de envío oficial no proporcionado")

    if comparable_count >= 3:
        score += 25
    elif comparable_count >= 1:
        score += 12
        missing_fields.append(f"Poca competencia observable ({comparable_count} comparables)")
    else:
        missing_fields.append("Sin productos comparables accesibles en búsqueda oficial MeLi")

    if has_own_orders or has_own_visits:
        score += 15 if (has_own_orders and has_own_visits) else 10
    if not has_own_orders:
        missing_fields.append("Sin historial propio de órdenes sincronizado (últimos 30 días)")
    if not has_own_visits:
        missing_fields.append("Visitas propias no disponibles o sin permiso en API MeLi")

    if has_attributes_or_catalog:
        score += 10
    else:
        missing_fields.append("Ficha de atributos/catálogo oficial no disponible")

    if trends_available:
        score += 5
    else:
        missing_fields.append("Tendencias oficiales de categoría no disponibles o restringidas")

    score = min(max(score, 0), 100)
    if score >= 75:
        level = "high"
    elif score >= 45:
        level = "medium"
    else:
        level = "low"

    availability = {
        "has_cost": has_cost,
        "has_commission": has_commission,
        "has_shipping": has_shipping,
        "comparable_count": comparable_count,
        "has_own_orders": has_own_orders,
        "has_own_visits": has_own_visits,
        "has_attributes_or_catalog": has_attributes_or_catalog,
        "trends_available": trends_available,
        "third_party_sales_or_visits_invented": False,
        "missing_fields": missing_fields,
    }
    return score, level, availability


def compute_opportunity_and_classification(
    *,
    economics: UnitEconomicsResult,
    comp_stats: dict[str, Any],
    catalog_opportunity: bool,
    attributes_completeness_ratio: float,
    own_orders_30d: int | None,
    own_visits_30d: int | None,
    trend_match_count: int,
    confidence_score: int,
) -> tuple[int, dict[str, Any], str, bool, list[str], list[dict[str, Any]]]:
    """
    Puntúa oportunidad de 0 a 100 y clasifica el producto de forma transparente.
    Regla estricta: nunca premia una bajada de precio que destruya el margen neto.
    """
    recommendations: list[dict[str, Any]] = []
    growth_reasons: list[str] = []

    # 1. Dimensión Rentabilidad (0-30 pts)
    profitability_pts = 0
    if economics.net_margin_pct is not None:
        m = economics.net_margin_pct
        if m >= Decimal("25.0"):
            profitability_pts = 30
        elif m >= Decimal("15.0"):
            profitability_pts = 24
        elif m >= Decimal("8.0"):
            profitability_pts = 16
        elif m > Decimal("0.0"):
            profitability_pts = 8
        else:
            profitability_pts = 0
            recommendations.append(
                {
                    "type": "margin_alert",
                    "priority": "high",
                    "action_required": "human_review_only",
                    "message": (
                        f"Margen neto negativo o nulo ({economics.net_margin_pct}%). "
                        f"Punto de equilibrio estimado: ${economics.break_even_price} MXN."
                    ),
                }
            )
    else:
        profitability_pts = 6  # Neutro bajo por falta de costo/comisión real

    # 2. Dimensión Competitividad de Precio + Viabilidad (0-25 pts)
    price_pts = 0
    diff_med_pct = comp_stats.get("price_diff_vs_median_pct")
    diff_min_pct = comp_stats.get("price_diff_vs_min_pct")
    pos = comp_stats.get("price_position")

    if pos == "no_comparables":
        price_pts = 8
    elif economics.profitable_at_current_price is False:
        # Si ya pierde dinero, no se premia bajar más el precio.
        price_pts = 2
    elif pos in ("cheapest", "below_median", "at_median"):
        if economics.profitable_at_current_price is True and (economics.net_margin_pct or Decimal("0")) >= Decimal("15"):
            price_pts = 22
            if diff_med_pct is not None and diff_med_pct < Decimal("-8.0"):
                recommendations.append(
                    {
                        "type": "price_headroom",
                        "priority": "medium",
                        "action_required": "human_review_only",
                        "message": (
                            f"Tu precio está {abs(diff_med_pct)}% debajo de la mediana observable "
                            f"con margen sano ({economics.net_margin_pct}%); evalúa capturar margen gradualmente."
                        ),
                    }
                )
        else:
            price_pts = 15
    else:
        # Estamos arriba de la mediana observable
        if economics.profitable_to_match_min_comp is True:
            price_pts = 25  # Brecha real recuperable SIN perder rentabilidad
            recommendations.append(
                {
                    "type": "competitive_price_gap",
                    "priority": "high",
                    "action_required": "human_review_only",
                    "message": (
                        f"Estás {diff_med_pct}% arriba de la mediana observable, pero igualar al mínimo "
                        f"(${comp_stats['comp_min_price']}) conserva margen neto positivo "
                        f"({economics.margin_at_min_comp_pct}%)."
                    ),
                }
            )
        elif economics.profitable_to_match_min_comp is False:
            price_pts = 5  # Precio alto pero igualar al mínimo destruiría margen
            recommendations.append(
                {
                    "type": "do_not_match_price_war",
                    "priority": "high",
                    "action_required": "human_review_only",
                    "message": (
                        f"No igualar precio mínimo observable (${comp_stats['comp_min_price']}): "
                        f"generaría pérdida estimada de ${economics.margin_at_min_comp_mxn} MXN/u "
                        f"({economics.margin_at_min_comp_pct}%). Piso recomendado: ${economics.recommended_floor_price}."
                    ),
                }
            )
        else:
            price_pts = 12  # Sin costos conocidos en ERP: no se puede confirmar si bajar es rentable

    # 3. Dimensión Catálogo & Atributos (0-20 pts)
    catalog_attr_pts = 0
    if catalog_opportunity:
        catalog_attr_pts += 14
        recommendations.append(
            {
                "type": "catalog_opportunity",
                "priority": "high",
                "action_required": "human_review_only",
                "message": "Se detectó producto elegible en catálogo oficial MeLi; evalúa competir en BuyBox sin guerra de precios.",
            }
        )
    else:
        catalog_attr_pts += 6
    catalog_attr_pts += int(round(min(max(attributes_completeness_ratio, 0.0), 1.0) * 6))
    if attributes_completeness_ratio < 0.7:
        recommendations.append(
            {
                "type": "attribute_improvement",
                "priority": "medium",
                "action_required": "human_review_only",
                "message": "Completa atributos clave de ficha técnica para mejorar posicionamiento orgánico sin bajar precio.",
            }
        )

    # 4. Dimensión Evidencia de Demanda y Tendencias (0-15 pts)
    demand_pts = 0
    if own_orders_30d is not None and own_orders_30d > 0:
        demand_pts += 8 if own_orders_30d >= 5 else 5
        growth_reasons.append(f"Ventas propias verificadas en últimos 30 días: {own_orders_30d} órdenes")
    if own_visits_30d is not None and own_visits_30d > 0:
        demand_pts += 4 if own_visits_30d >= 50 else 2
        growth_reasons.append(f"Tráfico propio autorizado: {own_visits_30d} visitas")
    if trend_match_count > 0:
        demand_pts += 3
        growth_reasons.append(f"Coincidencia con {trend_match_count} tendencia(s) oficial(es) de la categoría MLM")
    demand_pts = min(demand_pts, 15)

    # 5. Confianza de Datos (0-10 pts)
    confidence_pts = int(round((confidence_score / 100.0) * 10))

    total_score = min(max(profitability_pts + price_pts + catalog_attr_pts + demand_pts + confidence_pts, 0), 100)

    # Potencial de crecimiento basado en evidencia real (nunca simulado)
    has_real_demand_signal = (
        (own_orders_30d is not None and own_orders_30d >= 2)
        or (own_visits_30d is not None and own_visits_30d >= 30)
        or trend_match_count > 0
    )
    has_healthy_margin_or_catalog = (
        economics.profitable_at_current_price is True
        and (
            (economics.net_margin_pct is not None and economics.net_margin_pct >= Decimal("10"))
            or catalog_opportunity
            or economics.profitable_to_match_min_comp is True
        )
    )
    growth_potential = bool(has_real_demand_signal and has_healthy_margin_or_catalog)
    if growth_potential and economics.profitable_to_match_min_comp is True:
        growth_reasons.append("Margen neto suficiente para optimizar precio y capturar mayor participación")
    if growth_potential and catalog_opportunity:
        growth_reasons.append("Candidato a publicación de catálogo manteniendo rentabilidad")

    # Clasificación determinista
    if confidence_score < 35 or (comp_stats["comparable_count"] == 0 and economics.unit_cost is None):
        classification = "insufficient_data"
    elif economics.net_margin_mxn is not None and economics.net_margin_mxn <= Decimal("0.00"):
        classification = "margin_at_risk"
    elif (
        diff_min_pct is not None
        and diff_min_pct > Decimal("5.00")
        and economics.profitable_to_match_min_comp is False
    ):
        classification = "uncompetitive_unprofitable"
    elif total_score >= 70 and economics.profitable_at_current_price is True:
        classification = "high_opportunity"
    elif catalog_opportunity and economics.profitable_at_current_price is not False:
        classification = "catalog_opportunity"
    elif growth_potential:
        classification = "growth_candidate"
    elif pos in ("cheapest", "below_median", "at_median") and economics.profitable_at_current_price is True:
        classification = "margin_protected"
    else:
        classification = "monitor"

    breakdown = {
        "profitability_pts": profitability_pts,
        "profitability_max": 30,
        "price_competitiveness_pts": price_pts,
        "price_competitiveness_max": 25,
        "catalog_attributes_pts": catalog_attr_pts,
        "catalog_attributes_max": 20,
        "demand_trends_pts": demand_pts,
        "demand_trends_max": 15,
        "data_confidence_pts": confidence_pts,
        "data_confidence_max": 10,
        "total_score": total_score,
    }
    return total_score, breakdown, classification, growth_potential, growth_reasons, recommendations
