"""Motor determinista y auditable de rentabilidad, precios objetivo y controles."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any


def q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class PricePointEconomics:
    list_price: Decimal
    discount_pct: Decimal
    effective_price: Decimal
    acquisition_cost: Decimal
    additional_costs: Decimal
    commission_amount: Decimal
    fixed_fee_amount: Decimal
    logistic_cost: Decimal
    applicable_tax_amount: Decimal
    total_unit_cost: Decimal
    net_profit: Decimal
    net_margin_pct: Decimal


@dataclass(frozen=True)
class PricingControlsConfig:
    min_margin_pct: Decimal = Decimal("10.00")
    target_margin_pct: Decimal = Decimal("20.00")
    max_price_variation_pct: Decimal = Decimal("15.00")
    max_discount_pct: Decimal = Decimal("20.00")
    min_change_threshold_pct: Decimal = Decimal("1.50")
    cooldown_hours: int = 24
    allow_loss_override: bool = False


def evaluate_price_point(
    *,
    list_price: Decimal,
    discount_pct: Decimal = Decimal("0.00"),
    acquisition_cost: Decimal,
    additional_costs: Decimal,
    commission_pct: Decimal | None,
    commission_fixed_amount: Decimal | None,
    fixed_fee_amount: Decimal,
    logistic_cost: Decimal,
    tax_rate: Decimal,
) -> PricePointEconomics:
    """Calcula costos totales, utilidad neta y margen porcentual sin supuestos ocultos."""
    clean_price = q2(max(list_price, Decimal("0.00")))
    disc_factor = Decimal("1.00") - (discount_pct / Decimal("100.00"))
    eff_price = q2(max(clean_price * disc_factor, Decimal("0.00")))

    if commission_pct is not None:
        comm_amt = q2(eff_price * commission_pct)
    else:
        comm_amt = q2(commission_fixed_amount or Decimal("0.00"))

    tax_amt = q2(eff_price * tax_rate) if tax_rate > 0 else Decimal("0.00")
    total_cost = q2(
        acquisition_cost
        + additional_costs
        + comm_amt
        + fixed_fee_amount
        + logistic_cost
        + tax_amt
    )
    net_profit = q2(eff_price - total_cost)
    margin_pct = q2((net_profit / eff_price) * Decimal("100")) if eff_price > 0 else Decimal("-100.00")

    return PricePointEconomics(
        list_price=clean_price,
        discount_pct=q2(discount_pct),
        effective_price=eff_price,
        acquisition_cost=q2(acquisition_cost),
        additional_costs=q2(additional_costs),
        commission_amount=comm_amt,
        fixed_fee_amount=q2(fixed_fee_amount),
        logistic_cost=q2(logistic_cost),
        applicable_tax_amount=tax_amt,
        total_unit_cost=total_cost,
        net_profit=net_profit,
        net_margin_pct=margin_pct,
    )


def solve_price_for_margin(
    *,
    desired_margin_pct: Decimal,
    discount_pct: Decimal,
    acquisition_cost: Decimal,
    additional_costs: Decimal,
    commission_pct: Decimal | None,
    commission_fixed_amount: Decimal | None,
    fixed_fee_amount: Decimal,
    logistic_cost: Decimal,
    tax_rate: Decimal,
) -> Decimal | None:
    """Resuelve analíticamente el precio de lista exacto que garantiza el margen porcentual deseado."""
    disc_factor = Decimal("1.00") - (discount_pct / Decimal("100.00"))
    if disc_factor <= 0:
        return None

    comm_rate = commission_pct if commission_pct is not None else Decimal("0.00")
    fixed_comm = Decimal("0.00") if commission_pct is not None else (commission_fixed_amount or Decimal("0.00"))

    margin_rate = desired_margin_pct / Decimal("100.00")
    eff_retention = Decimal("1.00") - comm_rate - tax_rate - margin_rate
    if eff_retention <= Decimal("0.01"):
        return None

    numerator = acquisition_cost + additional_costs + fixed_fee_amount + logistic_cost + fixed_comm
    eff_required = numerator / eff_retention
    return q2(eff_required / disc_factor)


def validate_candidate_controls(
    *,
    candidate_price: Decimal,
    current_price: Decimal,
    candidate_discount_pct: Decimal,
    economics: PricePointEconomics,
    controls: PricingControlsConfig,
    last_change_at: datetime | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Evalúa todos los controles de riesgo y anti-rotación innecesaria sobre un precio candidato."""
    now_utc = now or datetime.now(timezone.utc)
    variation_pct = (
        q2(((candidate_price - current_price) / current_price) * Decimal("100"))
        if current_price > 0
        else Decimal("0.00")
    )
    abs_var = abs(variation_pct)

    loss_blocked = (economics.net_profit <= Decimal("0.00")) and not controls.allow_loss_override
    min_margin_ok = economics.net_margin_pct >= controls.min_margin_pct
    variation_ok = abs_var <= controls.max_price_variation_pct
    discount_ok = candidate_discount_pct <= controls.max_discount_pct
    significant_change = abs_var >= controls.min_change_threshold_pct

    cooldown_active = False
    if last_change_at is not None and controls.cooldown_hours > 0:
        ref = last_change_at if last_change_at.tzinfo is not None else last_change_at.replace(tzinfo=timezone.utc)
        cooldown_active = (now_utc - ref) < timedelta(hours=controls.cooldown_hours)

    blocked_reasons: list[str] = []
    skipped_reasons: list[str] = []

    if loss_blocked:
        blocked_reasons.append(
            f"Genera pérdida neta ({economics.net_profit} MXN / {economics.net_margin_pct}%) sin autorización de pérdida."
        )
    elif not min_margin_ok and not controls.allow_loss_override:
        blocked_reasons.append(
            f"Margen ({economics.net_margin_pct}%) menor al mínimo del SKU ({controls.min_margin_pct}%)."
        )

    if not variation_ok:
        blocked_reasons.append(
            f"Variación ({variation_pct}%) excede el límite máximo permitido (±{controls.max_price_variation_pct}%)."
        )
    if not discount_ok:
        blocked_reasons.append(
            f"Descuento ({candidate_discount_pct}%) excede el límite máximo ({controls.max_discount_pct}%)."
        )

    if not significant_change:
        skipped_reasons.append(
            f"Variación ({abs_var}%) menor al umbral mínimo anti-ruido ({controls.min_change_threshold_pct}%)."
        )
    if cooldown_active:
        skipped_reasons.append(
            f"En periodo de espera (cooldown {controls.cooldown_hours}h) desde el último ajuste."
        )

    passed = (len(blocked_reasons) == 0) and (len(skipped_reasons) == 0)
    return {
        "passed": passed,
        "loss_blocked": loss_blocked,
        "min_margin_ok": min_margin_ok,
        "variation_ok": variation_ok,
        "discount_ok": discount_ok,
        "significant_change": significant_change,
        "cooldown_active": cooldown_active,
        "variation_pct": float(variation_pct),
        "blocked_reasons": blocked_reasons,
        "skipped_reasons": skipped_reasons,
    }


def compute_pricing_recommendation_and_scenarios(
    *,
    current_price: Decimal,
    discount_pct: Decimal,
    acquisition_cost: Decimal | None,
    additional_costs: Decimal,
    commission_pct: Decimal | None,
    commission_fixed_amount: Decimal | None,
    fixed_fee_amount: Decimal,
    logistic_cost: Decimal | None,
    tax_rate: Decimal,
    controls: PricingControlsConfig,
    comp_min_price: Decimal | None,
    comp_median_price: Decimal | None,
    available_quantity: int,
    units_sold_30d: int | None,
    last_change_at: datetime | None,
) -> dict[str, Any]:
    """Ejecuta cálculos completos, detecta competitividad/margen, recomienda precio y simula escenarios."""
    missing: list[str] = []
    if acquisition_cost is None or acquisition_cost <= 0:
        missing.append("Costo de adquisición no disponible en ERP ni regla SKU")
    if commission_pct is None and commission_fixed_amount is None:
        missing.append("Comisión oficial de Mercado Libre no disponible")
    if logistic_cost is None:
        missing.append("Costo logístico / de envío oficial no disponible")

    daily_rot = (
        (Decimal(units_sold_30d) / Decimal("30")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if units_sold_30d is not None
        else None
    )
    days_inv = (
        q2(Decimal(available_quantity) / daily_rot)
        if (daily_rot is not None and daily_rot > 0 and available_quantity > 0)
        else None
    )

    is_uncompetitive = False
    if comp_median_price is not None and comp_median_price > 0:
        disc_factor = Decimal("1.00") - (discount_pct / Decimal("100.00"))
        eff_curr = q2(current_price * disc_factor)
        is_uncompetitive = eff_curr > q2(comp_median_price * Decimal("1.03"))

    if missing:
        return {
            "missing_data_notices": missing,
            "daily_rotation_units": daily_rot,
            "days_of_inventory": days_inv,
            "is_uncompetitive": is_uncompetitive,
            "insufficient_margin": False,
            "approval_status": "recommended",
            "controls_passed": False,
            "control_checks": {
                "passed": False,
                "blocked_reasons": ["Faltan datos reales obligatorios (costo/comisión/logística); no se inventan cifras."],
                "skipped_reasons": [],
            },
            "scenarios": [],
            "recommendation_reason": "No es posible calcular margen ni precio mínimo sin costo, comisión y logística reales.",
        }

    assert acquisition_cost is not None and logistic_cost is not None
    curr_econ = evaluate_price_point(
        list_price=current_price,
        discount_pct=discount_pct,
        acquisition_cost=acquisition_cost,
        additional_costs=additional_costs,
        commission_pct=commission_pct,
        commission_fixed_amount=commission_fixed_amount,
        fixed_fee_amount=fixed_fee_amount,
        logistic_cost=logistic_cost,
        tax_rate=tax_rate,
    )

    min_prof_price = solve_price_for_margin(
        desired_margin_pct=controls.min_margin_pct,
        discount_pct=discount_pct,
        acquisition_cost=acquisition_cost,
        additional_costs=additional_costs,
        commission_pct=commission_pct,
        commission_fixed_amount=commission_fixed_amount,
        fixed_fee_amount=fixed_fee_amount,
        logistic_cost=logistic_cost,
        tax_rate=tax_rate,
    )
    target_price = solve_price_for_margin(
        desired_margin_pct=controls.target_margin_pct,
        discount_pct=discount_pct,
        acquisition_cost=acquisition_cost,
        additional_costs=additional_costs,
        commission_pct=commission_pct,
        commission_fixed_amount=commission_fixed_amount,
        fixed_fee_amount=fixed_fee_amount,
        logistic_cost=logistic_cost,
        tax_rate=tax_rate,
    )

    insufficient_margin = (curr_econ.net_profit <= Decimal("0.00")) or (
        curr_econ.net_margin_pct < controls.min_margin_pct
    )

    # Selección determinista de precio recomendado:
    # 1) Si el margen actual es insuficiente o hay pérdida -> elevar hacia min_profitable_price / target_price
    # 2) Si está no competitivo -> acercarse a comp_median o comp_min respetando min_profitable_price
    # 3) Respetar variación máxima por ajuste (clamping controlado)
    if insufficient_margin and min_prof_price is not None:
        raw_ideal = target_price if (target_price and target_price >= min_prof_price) else min_prof_price
        reason = (
            f"Margen actual insuficiente ({curr_econ.net_margin_pct}% < {controls.min_margin_pct}% mínimo). "
            f"Se recomienda ajustar hacia piso rentable / objetivo (${raw_ideal})."
        )
    elif is_uncompetitive and comp_median_price is not None:
        floor = min_prof_price or current_price
        # Si inventario lento (>60 días), buscar precio competitivo dentro del piso rentable; si inventario bajo (<7 días), proteger margen objetivo
        if days_inv is not None and days_inv < Decimal("7.0"):
            desired_comp = max(comp_median_price, target_price or floor)
        else:
            desired_comp = max(comp_median_price, floor)
        raw_ideal = max(desired_comp, floor)
        reason = (
            f"Precio actual arriba de la mediana observable (${comp_median_price}). "
            f"Ajuste hacia ${raw_ideal} manteniendo margen >= {controls.min_margin_pct}%."
        )
    elif comp_median_price is not None and curr_econ.net_margin_pct >= controls.target_margin_pct:
        raw_ideal = current_price
        reason = f"Precio competitivo y margen saludable ({curr_econ.net_margin_pct}%). Sin cambio requerido."
    else:
        raw_ideal = target_price or current_price
        reason = "Optimización hacia margen objetivo configurado."

    # Aplicar límite de variación máxima sobre el precio actual sin cruzar debajo del piso rentable si corrige pérdida
    max_up = q2(current_price * (Decimal("1.00") + controls.max_price_variation_pct / Decimal("100.00")))
    max_down = q2(current_price * (Decimal("1.00") - controls.max_price_variation_pct / Decimal("100.00")))
    bounded = min(max(raw_ideal, max_down), max_up)
    if min_prof_price is not None and bounded < min_prof_price and not controls.allow_loss_override:
        # Si la variación máxima hacia arriba no alcanza aún al piso rentable, marcamos explícitamente en controles
        pass

    rec_econ = evaluate_price_point(
        list_price=bounded,
        discount_pct=discount_pct,
        acquisition_cost=acquisition_cost,
        additional_costs=additional_costs,
        commission_pct=commission_pct,
        commission_fixed_amount=commission_fixed_amount,
        fixed_fee_amount=fixed_fee_amount,
        logistic_cost=logistic_cost,
        tax_rate=tax_rate,
    )

    checks = validate_candidate_controls(
        candidate_price=bounded,
        current_price=current_price,
        candidate_discount_pct=discount_pct,
        economics=rec_econ,
        controls=controls,
        last_change_at=last_change_at,
    )

    if checks["loss_blocked"] or (not checks["min_margin_ok"] and bounded < (min_prof_price or Decimal("0"))):
        status = "blocked_loss_risk"
    elif checks["cooldown_active"] or not checks["significant_change"]:
        status = "skipped_cooldown"
    else:
        status = "recommended"

    # Simulación de escenarios determinista
    scenario_candidates: list[tuple[str, str, Decimal | None]] = [
        ("current", "Precio Actual", current_price),
        ("min_profitable", f"Mínimo Rentable ({controls.min_margin_pct}%)", min_prof_price),
        ("target", f"Precio Objetivo ({controls.target_margin_pct}%)", target_price),
        ("recommended", "Precio Recomendado Controlado", bounded),
        ("match_comp_median", "Igualar Mediana Competencia", comp_median_price),
        ("match_comp_min", "Igualar Mínimo Competencia", comp_min_price),
    ]
    scenarios: list[dict[str, Any]] = []
    for key, label, s_price in scenario_candidates:
        if s_price is None or s_price <= 0:
            continue
        se = evaluate_price_point(
            list_price=s_price,
            discount_pct=discount_pct,
            acquisition_cost=acquisition_cost,
            additional_costs=additional_costs,
            commission_pct=commission_pct,
            commission_fixed_amount=commission_fixed_amount,
            fixed_fee_amount=fixed_fee_amount,
            logistic_cost=logistic_cost,
            tax_rate=tax_rate,
        )
        s_checks = validate_candidate_controls(
            candidate_price=s_price,
            current_price=current_price,
            candidate_discount_pct=discount_pct,
            economics=se,
            controls=controls,
            last_change_at=None,
        )
        scenarios.append(
            {
                "key": key,
                "label": label,
                "list_price": float(se.list_price),
                "effective_price": float(se.effective_price),
                "total_unit_cost": float(se.total_unit_cost),
                "commission_amount": float(se.commission_amount),
                "net_profit": float(se.net_profit),
                "net_margin_pct": float(se.net_margin_pct),
                "allowed_by_controls": len(s_checks["blocked_reasons"]) == 0,
                "blocked_reasons": s_checks["blocked_reasons"],
            }
        )

    return {
        "missing_data_notices": [],
        "current_econ": curr_econ,
        "recommended_econ": rec_econ,
        "min_profitable_price": min_prof_price,
        "target_price": target_price,
        "recommended_price": bounded,
        "price_variation_pct": Decimal(str(checks["variation_pct"])),
        "daily_rotation_units": daily_rot,
        "days_of_inventory": days_inv,
        "is_uncompetitive": is_uncompetitive,
        "insufficient_margin": insufficient_margin,
        "controls_passed": checks["passed"],
        "control_checks": checks,
        "approval_status": status,
        "scenarios": scenarios,
        "recommendation_reason": reason,
    }
