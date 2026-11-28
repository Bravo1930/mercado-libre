"""Detector determinista de 10 tipos de oportunidades de venta (sin inventar datos ni causalidad)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any


def _q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class ListingSignalContext:
    product_name: str
    seller_sku: str | None
    meli_item_id: str
    price: Decimal
    available_quantity: int
    warehouse_available: int | None
    min_stock: int | None
    safety_stock: int | None
    units_7d: int | None
    units_14d: int | None
    units_prev_14d: int | None
    units_30d: int | None
    units_prev_30d: int | None
    history_days_covered: int
    visits_30d: int | None
    net_margin_pct: Decimal | None
    net_profit_mxn: Decimal | None
    comp_median_price: Decimal | None
    is_uncompetitive: bool
    quality_score: int | None
    quality_errors_count: int
    catalog_opportunity: bool
    missing_mandatory_attrs_count: int
    has_active_promo: bool
    min_profitable_price: Decimal | None
    trends_matched: list[str]
    missing_data_fields: list[str]


def detect_opportunities_for_listing(ctx: ListingSignalContext) -> list[dict[str, Any]]:
    """Evalúa las 10 dimensiones de oportunidad usando únicamente datos reales disponibles."""
    signals: list[str] = []
    candidates: list[dict[str, Any]] = []

    daily_vel = (Decimal(ctx.units_30d) / Decimal("30")) if ctx.units_30d is not None else None
    days_inv = (
        (Decimal(ctx.available_quantity) / daily_vel).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        if (daily_vel is not None and daily_vel > 0)
        else None
    )
    conv_pct = (
        Decimal(str(round((ctx.units_30d / ctx.visits_30d) * 100.0, 2)))
        if (ctx.visits_30d is not None and ctx.visits_30d > 0 and ctx.units_30d is not None)
        else None
    )

    def _conf(base: int) -> tuple[int, str]:
        score = max(min(base - min(len(ctx.missing_data_fields) * 8, 40), 100), 15)
        lvl = "high" if score >= 75 else ("medium" if score >= 45 else "low")
        return score, lvl

    # 1. Muchas visitas y pocas ventas
    if ctx.visits_30d is not None and ctx.units_30d is not None and ctx.visits_30d >= 80 and (conv_pct is not None and conv_pct < Decimal("1.50")):
        signals.append("high_visits_low_sales")
        conf_s, conf_l = _conf(82 if ctx.comp_median_price is not None and ctx.quality_score is not None else 60)
        # Correlación observada != única causa; clasificar requiere investigación si falta competencia o causa ambigua
        cause_unknown = (ctx.comp_median_price is None) or (
            (not ctx.is_uncompetitive) and (ctx.quality_score is None or ctx.quality_score >= 70)
        )
        cls = "requiere_investigacion" if (cause_unknown or conf_l == "low") else "oportunidad_alta"
        impact_mxn: Decimal | None = None
        if ctx.net_profit_mxn is not None and ctx.net_profit_mxn > 0:
            # Simulación conservadora llevando conversión al 2.0%
            extra_units = max(int(round(ctx.visits_30d * 0.02)) - ctx.units_30d, 1)
            impact_mxn = _q2(ctx.net_profit_mxn * Decimal(extra_units))
        candidates.append(
            {
                "opportunity_type": "high_visits_low_sales",
                "classification": cls,
                "detected_problem": f"Tráfico elevado ({ctx.visits_30d} visitas/30d) con baja conversión ({conv_pct}%, {ctx.units_30d} u.).",
                "evidence": {
                    "visits_30d": ctx.visits_30d,
                    "units_sold_30d": ctx.units_30d,
                    "conversion_pct": float(conv_pct),
                    "is_uncompetitive": ctx.is_uncompetitive,
                    "quality_score": ctx.quality_score,
                    "missing_data_fields": ctx.missing_data_fields,
                },
                "causality_note": (
                    "Correlación observada entre alto tráfico y baja conversión; NO demuestra una causa única. "
                    "Valida precio vs competencia, calidad de fotos, preguntas sin responder o tiempos de envío."
                ),
                "recommendation": "Auditar objeciones de compra, competitividad de precio, fotografías y atributos obligatorios.",
                "estimated_impact_mxn": impact_mxn,
                "estimated_impact_detail": (
                    f"Impacto neto mensual estimado llevando conversión a 2.0% (~${impact_mxn} MXN) según margen verificado."
                    if impact_mxn is not None
                    else "Impacto monetario no cuantificable sin margen neto verificado."
                ),
                "risk_level": "medium" if cls == "requiere_investigacion" else "low",
                "risk_detail": "Bajar precio sin validar causalidad puede reducir margen si el freno real son fotos o atributos.",
                "confidence_score": conf_s,
                "confidence_level": conf_l,
                "proposed_action": "Revisar comparativa en Competitive Intelligence y optimizar ficha en Listing Optimizer antes de ajustar precio.",
                "priority_score": 86 if cls == "oportunidad_alta" else 74,
            }
        )

    # 2. Ventas crecientes
    if (
        ctx.units_14d is not None
        and ctx.units_prev_14d is not None
        and ctx.units_prev_14d > 0
        and ctx.units_14d >= 3
        and Decimal(ctx.units_14d) >= Decimal(ctx.units_prev_14d) * Decimal("1.25")
    ):
        signals.append("growing_sales")
        growth_pct = round(((ctx.units_14d - ctx.units_prev_14d) / ctx.units_prev_14d) * 100, 1)
        conf_s, conf_l = _conf(84)
        impact_mxn = _q2(ctx.net_profit_mxn * Decimal(ctx.units_14d - ctx.units_prev_14d)) if (ctx.net_profit_mxn and ctx.net_profit_mxn > 0) else None
        candidates.append(
            {
                "opportunity_type": "growing_sales",
                "classification": "oportunidad_alta" if (ctx.net_margin_pct is not None and ctx.net_margin_pct >= Decimal("15")) else "oportunidad_media",
                "detected_problem": f"Aceleración de ventas +{growth_pct}% (14d recientes: {ctx.units_14d} u. vs 14d previos: {ctx.units_prev_14d} u.).",
                "evidence": {
                    "units_14d": ctx.units_14d,
                    "units_prev_14d": ctx.units_prev_14d,
                    "growth_pct": growth_pct,
                    "available_quantity": ctx.available_quantity,
                    "missing_data_fields": ctx.missing_data_fields,
                },
                "causality_note": "Tendencia positiva observada en órdenes propias; puede responder a demanda orgánica, precio temporal o menor stock competidor.",
                "recommendation": "Proteger stock disponible y evaluar escalar visibilidad/catálogo preservando margen neto.",
                "estimated_impact_mxn": impact_mxn,
                "estimated_impact_detail": (
                    f"Contribución adicional observada reciente: ${impact_mxn} MXN/14d."
                    if impact_mxn is not None
                    else "Sin margen neto verificado para cuantificar contribución."
                ),
                "risk_level": "low",
                "risk_detail": "Riesgo de quiebre de stock si el inventario no cubre el nuevo ritmo de demanda.",
                "confidence_score": conf_s,
                "confidence_level": conf_l,
                "proposed_action": "Asegurar inventario para >= 21 días y revisar posición de margen en Pricing Engine.",
                "priority_score": 82,
            }
        )

    # 3. Ventas decrecientes
    if (
        ctx.units_14d is not None
        and ctx.units_prev_14d is not None
        and ctx.units_prev_14d >= 3
        and Decimal(ctx.units_14d) <= Decimal(ctx.units_prev_14d) * Decimal("0.65")
    ):
        signals.append("declining_sales")
        drop_pct = round(((ctx.units_prev_14d - ctx.units_14d) / ctx.units_prev_14d) * 100, 1)
        conf_s, conf_l = _conf(78 if ctx.comp_median_price is not None else 52)
        needs_inv = (ctx.visits_30d is None) or (ctx.comp_median_price is None) or (not ctx.is_uncompetitive)
        cls = "requiere_investigacion" if needs_inv else "oportunidad_alta"
        impact_mxn = _q2(ctx.net_profit_mxn * Decimal(ctx.units_prev_14d - ctx.units_14d)) if (ctx.net_profit_mxn and ctx.net_profit_mxn > 0) else None
        candidates.append(
            {
                "opportunity_type": "declining_sales",
                "classification": cls,
                "detected_problem": f"Caída de ventas de -{drop_pct}% ({ctx.units_prev_14d} u. -> {ctx.units_14d} u. en 14d).",
                "evidence": {
                    "units_14d": ctx.units_14d,
                    "units_prev_14d": ctx.units_prev_14d,
                    "drop_pct": drop_pct,
                    "is_uncompetitive": ctx.is_uncompetitive,
                    "visits_30d": ctx.visits_30d,
                    "missing_data_fields": ctx.missing_data_fields,
                },
                "causality_note": "La caída temporal es una correlación; no asumas que un solo factor la causó sin descartar quiebre previo, pérdida de BuyBox, estacionalidad o reputación.",
                "recommendation": "Comparar precio frente a competidores observables y revisar pérdida de exposición o pausas recientes.",
                "estimated_impact_mxn": impact_mxn,
                "estimated_impact_detail": (
                    f"Utilidad en riesgo por desaceleración: ~${impact_mxn} MXN/quincena recuperables si el margen es positivo."
                    if impact_mxn is not None
                    else "Sin margen neto verificado."
                ),
                "risk_level": "high",
                "risk_detail": "Riesgo de pérdida sostenida de relevancia orgánica si continúa cayendo la rotación.",
                "confidence_score": conf_s,
                "confidence_level": conf_l,
                "proposed_action": "Investigar competencia observable y salud de publicación antes de aplicar descuentos.",
                "priority_score": 84,
            }
        )

    # 4 & 9. Bajo inventario y necesidad de reposición
    low_stock_threshold = ctx.min_stock if ctx.min_stock is not None else 5
    has_demand = (ctx.units_30d or 0) > 0
    if has_demand and (ctx.available_quantity <= low_stock_threshold or (days_inv is not None and days_inv <= Decimal("7.0"))):
        signals.append("low_inventory")
        conf_s, conf_l = _conf(88)
        impact_mxn = _q2(ctx.net_profit_mxn * Decimal(ctx.units_30d or 1)) if (ctx.net_profit_mxn and ctx.net_profit_mxn > 0) else None
        candidates.append(
            {
                "opportunity_type": "low_inventory",
                "classification": "oportunidad_alta",
                "detected_problem": f"Inventario crítico en publicación ({ctx.available_quantity} u.; cobertura: {days_inv if days_inv is not None else 'N/D'} días).",
                "evidence": {
                    "available_quantity": ctx.available_quantity,
                    "min_stock_rule": low_stock_threshold,
                    "units_30d": ctx.units_30d,
                    "days_of_inventory": float(days_inv) if days_inv is not None else None,
                    "missing_data_fields": ctx.missing_data_fields,
                },
                "causality_note": "Riesgo operativo directo: un quiebre de stock detiene ventas y afecta el posicionamiento en el algoritmo de MeLi.",
                "recommendation": "Transferir stock de almacén o pausar promociones agresivas mientras se repone inventario.",
                "estimated_impact_mxn": impact_mxn,
                "estimated_impact_detail": (
                    f"Ingreso neto mensual en riesgo de quiebre: ~${impact_mxn} MXN."
                    if impact_mxn is not None
                    else "Margen neto no disponible; proteger rotación activa."
                ),
                "risk_level": "high",
                "risk_detail": "Alto riesgo de quiebre inmediato y penalización de relevancia.",
                "confidence_score": conf_s,
                "confidence_level": conf_l,
                "proposed_action": "Generar orden de reposición / envío a Full de forma prioritaria.",
                "priority_score": 92,
            }
        )

    replenish_days = days_inv is not None and days_inv <= Decimal("14.0")
    low_wh = ctx.warehouse_available is not None and ctx.safety_stock is not None and ctx.warehouse_available <= ctx.safety_stock
    if has_demand and (replenish_days or low_wh):
        signals.append("replenishment_needed")
        conf_s, conf_l = _conf(86)
        target_qty = max(int(round(float(daily_vel or Decimal("0.5")) * 30)) - ctx.available_quantity, 5)
        impact_mxn = _q2(ctx.net_profit_mxn * Decimal(target_qty)) if (ctx.net_profit_mxn and ctx.net_profit_mxn > 0) else None
        candidates.append(
            {
                "opportunity_type": "replenishment_needed",
                "classification": "oportunidad_alta" if (days_inv is not None and days_inv <= Decimal("10")) else "oportunidad_media",
                "detected_problem": f"Requiere reposición de inventario (cobertura: {days_inv if days_inv is not None else 'N/D'} días; almacén ERP: {ctx.warehouse_available if ctx.warehouse_available is not None else 'N/D'}).",
                "evidence": {
                    "available_quantity": ctx.available_quantity,
                    "warehouse_available": ctx.warehouse_available,
                    "safety_stock": ctx.safety_stock,
                    "days_of_inventory": float(days_inv) if days_inv is not None else None,
                    "suggested_replenish_units_30d": target_qty,
                },
                "causality_note": "Cálculo basado en rotación real observada y stock de seguridad configurado en ERP.",
                "recommendation": f"Planificar compra o reposición de al menos {target_qty} unidades para cubrir 30 días.",
                "estimated_impact_mxn": impact_mxn,
                "estimated_impact_detail": (
                    f"Utilidad potencial protegida con reposición de {target_qty} u.: ~${impact_mxn} MXN."
                    if impact_mxn is not None
                    else "Protección de continuidad operativa."
                ),
                "risk_level": "medium",
                "risk_detail": "Demoras de proveedor pueden causar faltantes si no se repone a tiempo.",
                "confidence_score": conf_s,
                "confidence_level": conf_l,
                "proposed_action": "Preparar solicitud de compra con proveedor o transferencia a bodega.",
                "priority_score": 80,
            }
        )

    # 5. Margen elevado (con capacidad de escalar)
    if ctx.net_margin_pct is not None and ctx.net_margin_pct >= Decimal("25.0"):
        signals.append("high_margin")
        conf_s, conf_l = _conf(88)
        candidates.append(
            {
                "opportunity_type": "high_margin",
                "classification": "oportunidad_alta" if ctx.available_quantity >= 10 else "oportunidad_media",
                "detected_problem": f"Producto con margen neto elevado ({ctx.net_margin_pct}%) con espacio comercial para escalar volumen.",
                "evidence": {
                    "net_margin_pct": float(ctx.net_margin_pct),
                    "net_profit_mxn": float(ctx.net_profit_mxn) if ctx.net_profit_mxn is not None else None,
                    "available_quantity": ctx.available_quantity,
                    "units_30d": ctx.units_30d,
                },
                "causality_note": "Un margen alto por unidad no garantiza demanda automática; se debe validar elasticidad antes de invertir en Ads o descuentos.",
                "recommendation": "Evaluar campañas Product Ads controladas, kits o ajuste estratégico dentro de Pricing Engine.",
                "estimated_impact_mxn": _q2(ctx.net_profit_mxn * Decimal("3")) if ctx.net_profit_mxn else None,
                "estimated_impact_detail": "Estimación base equivalente a +3 ventas mensuales adicionales verificando demanda.",
                "risk_level": "low",
                "risk_detail": "Amplio colchón de rentabilidad ante variaciones de comisión o envío.",
                "confidence_score": conf_s,
                "confidence_level": conf_l,
                "proposed_action": "Evaluar estrategia de crecimiento manteniendo margen mínimo protegido.",
                "priority_score": 76,
            }
        )

    # 6. Publicación con baja calidad
    if ctx.quality_score is not None and (ctx.quality_score < 65 or ctx.quality_errors_count > 0):
        signals.append("low_listing_quality")
        conf_s, conf_l = _conf(86)
        candidates.append(
            {
                "opportunity_type": "low_listing_quality",
                "classification": "oportunidad_alta" if ctx.quality_errors_count > 0 else "oportunidad_media",
                "detected_problem": f"Calidad de publicación baja ({ctx.quality_score}/100) con {ctx.quality_errors_count} error(es) detectado(s).",
                "evidence": {
                    "quality_score": ctx.quality_score,
                    "quality_errors_count": ctx.quality_errors_count,
                    "missing_mandatory_attrs_count": ctx.missing_mandatory_attrs_count,
                },
                "causality_note": "Publicaciones con errores de atributos o fotos pierden exposición orgánica y conversión en búsquedas filtradas.",
                "recommendation": "Corregir errores de título, fotos de alta resolución y atributos obligatorios vía Listing Optimizer.",
                "estimated_impact_mxn": None,
                "estimated_impact_detail": "Mejora de calidad y exposición orgánica; impacto en ventas depende de demanda de categoría.",
                "risk_level": "low",
                "risk_detail": "Riesgo mínimo al aprobar manualmente cambios verificados.",
                "confidence_score": conf_s,
                "confidence_level": conf_l,
                "proposed_action": "Abrir propuesta en Listing Optimizer para revisión y aprobación.",
                "priority_score": 78 if ctx.quality_errors_count > 0 else 62,
            }
        )

    # 7. Oportunidad de optimización (catálogo / precio / atributos)
    if ctx.catalog_opportunity or ctx.missing_mandatory_attrs_count > 0 or ctx.is_uncompetitive:
        signals.append("optimization_opportunity")
        conf_s, conf_l = _conf(80 if ctx.comp_median_price is not None else 60)
        candidates.append(
            {
                "opportunity_type": "optimization_opportunity",
                "classification": "oportunidad_media" if not ctx.catalog_opportunity else "oportunidad_alta",
                "detected_problem": "Oportunidad de optimización estructural (catálogo oficial, atributos o posicionamiento de precio).",
                "evidence": {
                    "catalog_opportunity": ctx.catalog_opportunity,
                    "missing_mandatory_attrs_count": ctx.missing_mandatory_attrs_count,
                    "is_uncompetitive": ctx.is_uncompetitive,
                    "trends_matched": ctx.trends_matched,
                },
                "causality_note": "Integrar catálogo o completar atributos mejora elegibilidad en BuyBox, sujeto a precio y logística competitivos.",
                "recommendation": "Completar ficha de catálogo y validar precio objetivo rentable.",
                "estimated_impact_mxn": None,
                "estimated_impact_detail": "Mejora competitiva condicionada a elegibilidad BuyBox y rentabilidad.",
                "risk_level": "low",
                "risk_detail": "Sin modificación automática ni riesgo de pérdida financiera.",
                "confidence_score": conf_s,
                "confidence_level": conf_l,
                "proposed_action": "Revisar atributos faltantes en Listing Optimizer y precio competitivo en Pricing Engine.",
                "priority_score": 72 if ctx.catalog_opportunity else 58,
            }
        )

    # 8. Estacionalidad (SOLO si existe evidencia multi-periodo >= 45 días o tendencia oficial)
    if (
        ctx.history_days_covered >= 45
        and ctx.units_30d is not None
        and ctx.units_prev_30d is not None
        and ctx.units_prev_30d >= 2
        and Decimal(ctx.units_30d) >= Decimal(ctx.units_prev_30d) * Decimal("1.40")
    ) or len(ctx.trends_matched) >= 2:
        signals.append("seasonality")
        conf_s, conf_l = _conf(72 if ctx.history_days_covered >= 45 else 48)
        candidates.append(
            {
                "opportunity_type": "seasonality",
                "classification": "oportunidad_media" if ctx.history_days_covered >= 45 else "requiere_investigacion",
                "detected_problem": "Señal de estacionalidad / pico de demanda respecto al periodo histórico previo o tendencias MLM.",
                "evidence": {
                    "history_days_covered": ctx.history_days_covered,
                    "units_30d": ctx.units_30d,
                    "units_prev_30d": ctx.units_prev_30d,
                    "trends_matched": ctx.trends_matched,
                },
                "causality_note": "Correlación temporal observada; confirmar si responde a temporada recurrente o promoción puntual antes de sobreinventariarse.",
                "recommendation": "Ajustar pronóstico temporal de inventario y proteger margen durante picos de demanda.",
                "estimated_impact_mxn": None,
                "estimated_impact_detail": "Requiere validar duración del pico estacional para proyectar ingreso incremental seguro.",
                "risk_level": "medium",
                "risk_detail": "Riesgo de sobrestock si la demanda se normaliza rápidamente.",
                "confidence_score": conf_s,
                "confidence_level": conf_l,
                "proposed_action": "Monitorear rotación semanal y validar ventana estacional en tendencias oficiales.",
                "priority_score": 60,
            }
        )

    # 10. Oportunidad de promoción (solo si hay margen neto suficiente y no está ya en promo)
    if (
        not ctx.has_active_promo
        and ctx.net_margin_pct is not None
        and ctx.net_margin_pct >= Decimal("18.0")
        and ctx.available_quantity >= 5
    ):
        signals.append("promotion_opportunity")
        conf_s, conf_l = _conf(84)
        promo_disc = Decimal("0.08")
        unit_profit_after_promo = (
            _q2(ctx.net_profit_mxn - (ctx.price * promo_disc))
            if ctx.net_profit_mxn is not None
            else None
        )
        profitable_promo = unit_profit_after_promo is not None and unit_profit_after_promo > Decimal("0.00")
        if profitable_promo:
            candidates.append(
                {
                    "opportunity_type": "promotion_opportunity",
                    "classification": "oportunidad_media" if (ctx.units_30d or 0) < 5 else "oportunidad_alta",
                    "detected_problem": f"Candidato rentable a promoción temporal (margen actual {ctx.net_margin_pct}%, stock {ctx.available_quantity} u., sin promo activa).",
                    "evidence": {
                        "current_net_margin_pct": float(ctx.net_margin_pct),
                        "simulated_8pct_discount_unit_profit": float(unit_profit_after_promo),
                        "has_active_promo": False,
                        "available_quantity": ctx.available_quantity,
                    },
                    "causality_note": "Un descuento aumenta atractivo comercial pero reduce margen por unidad; solo conviene si eleva conversión neta.",
                    "recommendation": "Simular descuento acotado (5%–8%) en Pricing Engine verificando límite por SKU antes de participar en campañas.",
                    "estimated_impact_mxn": _q2(unit_profit_after_promo * Decimal("4")),
                    "estimated_impact_detail": f"Proyección conservadora de +4 u./mes conservando ${unit_profit_after_promo} MXN/u. neto.",
                    "risk_level": "low",
                    "risk_detail": "Riesgo acotado al validar límite de descuento y margen mínimo en Pricing Engine.",
                    "confidence_score": conf_s,
                    "confidence_level": conf_l,
                    "proposed_action": "Simular descuento acotado en Pricing Engine y solicitar autorización humana.",
                    "priority_score": 70,
                }
            )

    # Anexar resumen completo de señales detectadas en el mismo artículo
    for cand in candidates:
        cand["all_detected_signals"] = list(dict.fromkeys(signals))

    return candidates
