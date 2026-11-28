"""Motor matemático determinista de métricas Product Ads, rentabilidad, redistribución y simulación."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any


def q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def q4(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class AdsGuardrailLimits:
    max_daily_budget_mxn: Decimal = Decimal("3000.00")
    max_monthly_budget_mxn: Decimal = Decimal("90000.00")
    max_campaign_budget_mxn: Decimal = Decimal("1500.00")
    max_target_acos_pct: Decimal = Decimal("25.00")
    min_acceptable_roas: Decimal = Decimal("4.00")


def compute_ad_performance_metrics(
    *,
    ad_spend: Decimal,
    direct_revenue: Decimal | None,
    indirect_revenue: Decimal | None,
    explicit_total_revenue: Decimal | None,
    impressions: int | None,
    clicks: int | None,
    attributed_units: int | None,
    pre_ads_margin_pct: Decimal | None,
    guardrails: AdsGuardrailLimits,
) -> dict[str, Any]:
    """Calcula ROAS, ACOS, CPC, CTR y rentabilidad post-publicidad sin atribuir ventas sin evidencia."""
    missing: list[str] = []

    attributed_rev: Decimal | None = None
    if explicit_total_revenue is not None:
        attributed_rev = q2(explicit_total_revenue)
    elif direct_revenue is not None or indirect_revenue is not None:
        attributed_rev = q2((direct_revenue or Decimal("0.00")) + (indirect_revenue or Decimal("0.00")))
    else:
        missing.append("Ingresos atribuidos oficiales no proporcionados; no se atribuyen ventas orgánicas")

    if attributed_units is None:
        missing.append("Unidades atribuidas no reportadas por Product Ads")
    if impressions is None:
        missing.append("Impresiones no disponibles")
    if clicks is None:
        missing.append("Clics no disponibles")

    roas: Decimal | None = None
    acos_pct: Decimal | None = None
    if ad_spend > 0 and attributed_rev is not None:
        roas = q4(attributed_rev / ad_spend)
        acos_pct = q2((ad_spend / attributed_rev) * Decimal("100")) if attributed_rev > 0 else None
    elif ad_spend > 0 and attributed_rev is None:
        missing.append("Sin atribución verificable para calcular ROAS/ACOS")

    cpc: Decimal | None = None
    if clicks is not None and clicks > 0 and ad_spend >= 0:
        cpc = q4(ad_spend / Decimal(clicks))

    ctr_pct: Decimal | None = None
    if impressions is not None and impressions > 0 and clicks is not None:
        ctr_pct = q2((Decimal(clicks) / Decimal(impressions)) * Decimal("100"))

    est_net_profit_after_ads: Decimal | None = None
    if pre_ads_margin_pct is not None and attributed_rev is not None:
        gross_margin_before_ads = attributed_rev * (pre_ads_margin_pct / Decimal("100.00"))
        est_net_profit_after_ads = q2(gross_margin_before_ads - ad_spend)
    elif pre_ads_margin_pct is None:
        missing.append("Margen de contribución pre-publicidad no disponible (falta COGS ERP)")

    # Clasificación de rendimiento real
    if ad_spend <= 0:
        status = "no_spend"
    elif attributed_rev is None:
        status = "insufficient_attribution"
    elif attributed_rev == 0:
        status = "underperforming"
    elif est_net_profit_after_ads is not None and est_net_profit_after_ads < Decimal("0.00"):
        status = "underperforming"
    elif (acos_pct is not None and acos_pct <= guardrails.max_target_acos_pct) and (
        roas is not None and roas >= guardrails.min_acceptable_roas
    ):
        status = "profitable"
    elif est_net_profit_after_ads is not None and est_net_profit_after_ads >= Decimal("0.00"):
        status = "break_even"
    else:
        status = "underperforming"

    return {
        "ad_spend": q2(ad_spend),
        "attributed_revenue": attributed_rev,
        "roas": roas,
        "acos_pct": acos_pct,
        "cpc": cpc,
        "ctr_pct": ctr_pct,
        "estimated_net_profit_after_ads_mxn": est_net_profit_after_ads,
        "performance_status": status,
        "missing_data_notices": missing,
    }


def compare_ad_periods(
    *,
    curr_spend: Decimal,
    curr_rev: Decimal | None,
    curr_roas: Decimal | None,
    curr_acos: Decimal | None,
    prev_spend: Decimal | None,
    prev_rev: Decimal | None,
    prev_roas: Decimal | None,
    prev_acos: Decimal | None,
) -> dict[str, Any]:
    if prev_spend is None:
        return {"available": False, "notice": "Sin métricas del periodo previo para comparar"}

    def _pct_delta(curr: Decimal | None, prev: Decimal | None) -> float | None:
        if curr is None or prev is None or prev == 0:
            return None
        return float(q2(((curr - prev) / prev) * Decimal("100")))

    return {
        "available": True,
        "prev_spend": float(prev_spend),
        "prev_attributed_revenue": float(prev_rev) if prev_rev is not None else None,
        "prev_roas": float(prev_roas) if prev_roas is not None else None,
        "prev_acos_pct": float(prev_acos) if prev_acos is not None else None,
        "spend_delta_pct": _pct_delta(curr_spend, prev_spend),
        "attributed_revenue_delta_pct": _pct_delta(curr_rev, prev_rev),
        "roas_delta": float(q4(curr_roas - prev_roas)) if (curr_roas is not None and prev_roas is not None) else None,
        "acos_delta_pts": float(q2(curr_acos - prev_acos)) if (curr_acos is not None and prev_acos is not None) else None,
    }


def build_budget_reallocation_plan(
    *,
    campaigns: list[dict[str, Any]],
    guardrails: AdsGuardrailLimits,
) -> list[dict[str, Any]]:
    """Genera recomendaciones de redistribución respetando los topes de inversión configurados."""
    recs: list[dict[str, Any]] = []
    profitable = [c for c in campaigns if c.get("performance_status") == "profitable" and (c.get("budget") or Decimal("0")) > 0]
    underperforming = [c for c in campaigns if c.get("performance_status") == "underperforming" and (c.get("budget") or Decimal("0")) > 0]

    total_current_daily_budget = sum(Decimal(str(c.get("budget") or 0)) for c in campaigns)
    freed_budget = Decimal("0.00")

    for low in underperforming:
        cur_b = Decimal(str(low["budget"]))
        cut = q2(cur_b * Decimal("0.25"))
        new_b = q2(max(cur_b - cut, Decimal("10.00")))
        actual_cut = cur_b - new_b
        freed_budget += actual_cut
        recs.append(
            {
                "campaign_id": low["campaign_id"],
                "campaign_name": low.get("campaign_name"),
                "recommendation_type": "decrease_budget",
                "title": f"Reducir 25% presupuesto en campaña con bajo rendimiento ({low.get('campaign_name') or low['campaign_id']})",
                "rationale": (
                    f"ACOS ({low.get('acos_pct') or 'N/D'}%) / ROAS ({low.get('roas') or 'N/D'}) por debajo de meta "
                    f"(ROAS >= {guardrails.min_acceptable_roas}, ACOS <= {guardrails.max_target_acos_pct}%)."
                ),
                "evidence": {
                    "ad_spend": float(low["ad_spend"]),
                    "attributed_revenue": float(low["attributed_revenue"]) if low.get("attributed_revenue") is not None else None,
                    "roas": float(low["roas"]) if low.get("roas") is not None else None,
                    "acos_pct": float(low["acos_pct"]) if low.get("acos_pct") is not None else None,
                },
                "current_budget": cur_b,
                "recommended_budget": new_b,
                "budget_delta_mxn": -actual_cut,
                "within_investment_limits": True,
                "limit_check_detail": "Reducción segura que disminuye exposición en campaña deficitaria.",
                "expected_impact_detail": f"Libera ${actual_cut} MXN/día para reasignar a campañas rentables.",
            }
        )

    # Redistribuir el presupuesto liberado (o margen disponible bajo max_daily_budget_mxn) a las rentables
    headroom_daily = max(guardrails.max_daily_budget_mxn - (total_current_daily_budget - freed_budget), Decimal("0.00"))
    available_to_allocate = min(freed_budget if freed_budget > 0 else headroom_daily * Decimal("0.20"), headroom_daily)

    profitable_sorted = sorted(profitable, key=lambda x: float(x.get("roas") or 0), reverse=True)
    for win in profitable_sorted:
        if available_to_allocate <= Decimal("0.00"):
            break
        cur_b = Decimal(str(win["budget"]))
        desired_inc = min(q2(cur_b * Decimal("0.20")), available_to_allocate)
        candidate_b = q2(cur_b + desired_inc)
        capped_b = min(candidate_b, guardrails.max_campaign_budget_mxn)
        actual_inc = q2(max(capped_b - cur_b, Decimal("0.00")))
        if actual_inc <= Decimal("0.00"):
            recs.append(
                {
                    "campaign_id": win["campaign_id"],
                    "campaign_name": win.get("campaign_name"),
                    "recommendation_type": "reallocate_budget",
                    "title": f"Campaña rentable alcanzó tope máximo configurado ({win.get('campaign_name') or win['campaign_id']})",
                    "rationale": f"ROAS sólido ({win.get('roas')}), pero presupuesto actual (${cur_b}) ya iguala límite por campaña (${guardrails.max_campaign_budget_mxn}).",
                    "evidence": {"roas": float(win.get("roas") or 0), "current_budget": float(cur_b)},
                    "current_budget": cur_b,
                    "recommended_budget": cur_b,
                    "budget_delta_mxn": Decimal("0.00"),
                    "within_investment_limits": True,
                    "limit_check_detail": f"Límite max_campaign_budget_mxn=${guardrails.max_campaign_budget_mxn} respetado.",
                    "expected_impact_detail": "Sin incremento sugerido por tope de seguridad.",
                }
            )
            continue

        available_to_allocate -= actual_inc
        recs.append(
            {
                "campaign_id": win["campaign_id"],
                "campaign_name": win.get("campaign_name"),
                "recommendation_type": "reallocate_budget",
                "title": f"Reasignar +${actual_inc}/día hacia campaña rentable ({win.get('campaign_name') or win['campaign_id']})",
                "rationale": f"ROAS observado {win.get('roas')}x y ACOS {win.get('acos_pct')}% dentro de meta.",
                "evidence": {
                    "ad_spend": float(win["ad_spend"]),
                    "attributed_revenue": float(win["attributed_revenue"]) if win.get("attributed_revenue") is not None else None,
                    "roas": float(win["roas"]) if win.get("roas") is not None else None,
                    "acos_pct": float(win["acos_pct"]) if win.get("acos_pct") is not None else None,
                },
                "current_budget": cur_b,
                "recommended_budget": capped_b,
                "budget_delta_mxn": actual_inc,
                "within_investment_limits": True,
                "limit_check_detail": f"Dentro de tope campaña (${guardrails.max_campaign_budget_mxn}) y diario (${guardrails.max_daily_budget_mxn}).",
                "expected_impact_detail": (
                    f"Proyección lineal al ROAS observado ({win.get('roas')}x): ~${q2(actual_inc * Decimal(str(win.get('roas') or 0)))} MXN/día en ventas atribuidas."
                    if win.get("roas")
                    else "Escalamiento controlado."
                ),
            }
        )

    return recs


def simulate_ad_investment(
    *,
    daily_budget_mxn: Decimal,
    days: int,
    observed_roas: Decimal | None,
    observed_cpc: Decimal | None,
    avg_product_margin_pct: Decimal | None,
    guardrails: AdsGuardrailLimits,
) -> dict[str, Any]:
    """Simula inversión publicitaria verificando límites y usando métricas observadas."""
    total_spend = q2(daily_budget_mxn * Decimal(days))
    violations: list[str] = []
    if daily_budget_mxn > guardrails.max_daily_budget_mxn:
        violations.append(
            f"Presupuesto diario (${daily_budget_mxn}) supera el límite máximo diario (${guardrails.max_daily_budget_mxn})."
        )
    if (daily_budget_mxn * Decimal("30")) > guardrails.max_monthly_budget_mxn:
        violations.append(
            f"Proyección mensual (${q2(daily_budget_mxn * Decimal('30'))}) supera límite mensual (${guardrails.max_monthly_budget_mxn})."
        )

    est_clicks: int | None = None
    if observed_cpc is not None and observed_cpc > 0:
        est_clicks = int((total_spend / observed_cpc).to_integral_value(rounding=ROUND_HALF_UP))

    est_attr_rev: Decimal | None = None
    est_acos: Decimal | None = None
    est_profit_after_ads: Decimal | None = None
    if observed_roas is not None and observed_roas > 0:
        est_attr_rev = q2(total_spend * observed_roas)
        est_acos = q2((total_spend / est_attr_rev) * Decimal("100")) if est_attr_rev > 0 else None
        if avg_product_margin_pct is not None:
            est_profit_after_ads = q2((est_attr_rev * (avg_product_margin_pct / Decimal("100.00"))) - total_spend)

    return {
        "daily_budget_mxn": float(q2(daily_budget_mxn)),
        "days": days,
        "projected_spend_mxn": float(total_spend),
        "observed_roas_used": float(observed_roas) if observed_roas is not None else None,
        "observed_cpc_used": float(observed_cpc) if observed_cpc is not None else None,
        "estimated_clicks": est_clicks,
        "estimated_attributed_revenue_mxn": float(est_attr_rev) if est_attr_rev is not None else None,
        "estimated_acos_pct": float(est_acos) if est_acos is not None else None,
        "estimated_net_profit_after_ads_mxn": float(est_profit_after_ads) if est_profit_after_ads is not None else None,
        "within_limits": len(violations) == 0,
        "limit_violations": violations,
        "disclaimer": (
            "Simulación paramétrica basada en métricas observadas; no garantiza rendimiento futuro ni atribuye ventas orgánicas."
        ),
    }
