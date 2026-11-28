"""Auditor determinista de calidad, políticas MLM y guardrails anti-alucinación."""

from __future__ import annotations

import re
from typing import Any

# Palabras promocionales o restringidas por las políticas de publicación de Mercado Libre México
BANNED_PROMO_PATTERNS = [
    r"\benv[ií]o\s+gratis\b",
    r"\boferta\b",
    r"\bdescuento\b",
    r"\bremate\b",
    r"\bmejor\s+precio\b",
    r"\bregalo\b",
    r"\bliquidaci[oó]n\b",
    r"\baprovecha\b",
    r"\bpromo(?:ci[oó]n)?\b",
    r"\bbarato\b",
    r"\bwhatsapp\b",
    r"\bcel\b",
]

CONTACT_OR_LINK_PATTERNS = [
    r"https?://\S+",
    r"\bwww\.\S+",
    r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+",
    r"\b(?:\+?52\s*)?(?:\d[\s-]*){10}\b",
    r"\bwhatsapp\b",
]

TECH_SPEC_REGEX = re.compile(
    r"\b(\d+(?:[.,]\d+)?\s*(?:mah|gb|tb|mb|ghz|mhz|w|kw|v|hz|cm|mm|m|kg|g|l|ml|oz|pulgadas?|años?|meses?|horas?|piezas?|pcs?|ip\d{2}))\b",
    re.IGNORECASE,
)


def _normalize_spec_token(token: str) -> str:
    return re.sub(r"\s+", "", token.lower().replace(",", "."))


def extract_verified_fact_sheet(
    *,
    item: dict[str, Any],
    description: str,
    erp_facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construye la fuente única de especificaciones verificadas del producto."""
    attr_map: dict[str, str] = {}
    for a in item.get("attributes") or []:
        if isinstance(a, dict) and a.get("id") and a.get("value_name"):
            attr_map[str(a["id"])] = str(a["value_name"]).strip()

    erp = erp_facts or {}
    verified_corpus = " ".join(
        filter(
            None,
            [
                str(item.get("title") or ""),
                description or "",
                " ".join(f"{k} {v}" for k, v in attr_map.items()),
                str(erp.get("brand") or ""),
                str(erp.get("model") or ""),
                str(erp.get("product_name") or ""),
                str(erp.get("variant_name") or ""),
                " ".join(f"{k} {v}" for k, v in (erp.get("attributes") or {}).items()),
            ],
        )
    )
    verified_specs = {_normalize_spec_token(m) for m in TECH_SPEC_REGEX.findall(verified_corpus)}
    return {
        "title": str(item.get("title") or "").strip(),
        "description": description or "",
        "attributes": attr_map,
        "condition": item.get("condition"),
        "warranty": item.get("warranty"),
        "erp": erp,
        "verified_specs": sorted(verified_specs),
        "verified_corpus_lower": verified_corpus.lower(),
    }


def audit_title(title: str, *, brand: str | None = None, model: str | None = None) -> dict[str, Any]:
    clean = (title or "").strip()
    issues: list[str] = []
    banned_hits: list[str] = []

    if not clean:
        issues.append("Título vacío")
    if len(clean) > 60:
        issues.append(f"Excede el límite recomendado de 60 caracteres en MLM ({len(clean)} caracteres)")
    elif len(clean) < 25:
        issues.append(f"Título demasiado corto ({len(clean)} caracteres); desaprovecha palabras clave")

    for pat in BANNED_PROMO_PATTERNS:
        m = re.search(pat, clean, re.IGNORECASE)
        if m:
            banned_hits.append(m.group(0))
    if banned_hits:
        issues.append(f"Contiene términos promocionales/restringidos: {', '.join(banned_hits)}")

    letters = [c for c in clean if c.isalpha()]
    if letters and (sum(1 for c in letters if c.isupper()) / len(letters)) > 0.65:
        issues.append("Uso excesivo de MAYÚSCULAS sostenidas")

    if any(re.search(p, clean, re.IGNORECASE) for p in CONTACT_OR_LINK_PATTERNS):
        issues.append("Contiene enlaces externos o datos de contacto no permitidos")

    if "!" in clean or "?" in clean or "*" in clean:
        issues.append("Contiene signos de exclamación/símbolos innecesarios en título")

    if brand and brand.lower() not in clean.lower():
        issues.append(f"La marca verificada '{brand}' no aparece en el título")
    if model and model.lower() not in clean.lower():
        issues.append(f"El modelo verificado '{model}' no aparece en el título")

    score = 100
    score -= min(len(issues) * 18, 80)
    return {
        "char_count": len(clean),
        "max_recommended_chars": 60,
        "banned_terms_found": banned_hits,
        "issues": issues,
        "score": max(score, 0),
    }


def audit_description(description: str) -> dict[str, Any]:
    clean = (description or "").strip()
    issues: list[str] = []
    policy_violations: list[str] = []

    if not clean:
        issues.append("Descripción vacía o ausente")
    elif len(clean) < 120:
        issues.append(f"Descripción muy breve ({len(clean)} caracteres); falta detalle estructurado del producto")

    if re.search(r"<[a-zA-Z][^>]*>", clean):
        policy_violations.append("Contiene etiquetas HTML (Mercado Libre exige texto plano)")

    for pat in CONTACT_OR_LINK_PATTERNS:
        if re.search(pat, clean, re.IGNORECASE):
            policy_violations.append("Contiene URLs externas, teléfonos, WhatsApp o correos electrónicos")
            break

    for pat in BANNED_PROMO_PATTERNS:
        m = re.search(pat, clean, re.IGNORECASE)
        if m and m.group(0).lower() in ("whatsapp", "cel"):
            policy_violations.append(f"Dato prohibido detectado: {m.group(0)}")

    issues.extend(policy_violations)
    has_structure = "\n" in clean or "-" in clean or "•" in clean
    if clean and not has_structure:
        issues.append("Bloque de texto plano sin viñetas ni secciones legibles para comprador móvil")

    score = 100 if clean else 10
    if clean and len(clean) < 120:
        score -= 25
    if clean and not has_structure:
        score -= 15
    score -= len(policy_violations) * 25
    return {
        "char_count": len(clean),
        "has_structure": has_structure,
        "policy_violations": policy_violations,
        "issues": issues,
        "score": max(score, 0),
    }


def _parse_resolution(size_str: str | None) -> tuple[int, int] | None:
    if not size_str or "x" not in str(size_str).lower():
        return None
    try:
        w, h = str(size_str).lower().split("x", 1)
        return int(w.strip()), int(h.strip())
    except ValueError:
        return None


def audit_pictures(pictures: list[dict[str, Any]]) -> dict[str, Any]:
    issues: list[str] = []
    scored_pics: list[dict[str, Any]] = []
    low_res_count = 0
    insecure_urls = 0
    seen_urls: set[str] = set()
    duplicate_count = 0

    for idx, pic in enumerate(pictures or []):
        url = str(pic.get("secure_url") or pic.get("url") or "")
        size_str = pic.get("max_size") or pic.get("size")
        dims = _parse_resolution(size_str)
        min_dim = min(dims) if dims else None

        pic_notes: list[str] = []
        rank_score = 50
        if min_dim is not None:
            if min_dim >= 1200:
                rank_score += 40
            elif min_dim >= 500:
                rank_score += 20
            else:
                low_res_count += 1
                rank_score -= 30
                pic_notes.append(f"Baja resolución ({size_str} < 500px mínimo recomendado)")
        else:
            pic_notes.append("Resolución no reportada por API")

        if url.startswith("https://"):
            rank_score += 10
        elif url:
            insecure_urls += 1
            pic_notes.append("URL sin HTTPS")

        if url and url in seen_urls:
            duplicate_count += 1
            rank_score -= 20
            pic_notes.append("URL de imagen duplicada")
        if url:
            seen_urls.add(url)

        scored_pics.append(
            {
                "id": str(pic.get("id") or f"pic_{idx}"),
                "original_position": idx + 1,
                "url": url,
                "resolution": size_str,
                "min_dimension_px": min_dim,
                "quality_score": max(min(rank_score, 100), 0),
                "notes": pic_notes,
            }
        )

    total = len(scored_pics)
    if total == 0:
        issues.append("La publicación no tiene fotografías registradas")
    elif total < 3:
        issues.append(f"Solo {total} fotografía(s); se recomiendan mínimo 6 para mostrar ángulos y detalles")
    elif total < 6:
        issues.append(f"Tiene {total} fotografías; agregar hasta 6–8 mejora conversión")

    if low_res_count:
        issues.append(f"{low_res_count} imagen(es) con resolución menor a 500x500 px")
    if duplicate_count:
        issues.append(f"{duplicate_count} imagen(es) duplicada(s)")

    ordered = sorted(scored_pics, key=lambda p: p["quality_score"], reverse=True)
    order_changed = [p["id"] for p in ordered] != [p["id"] for p in scored_pics]

    score = 0 if total == 0 else min(100, 35 + min(total, 8) * 8 - low_res_count * 15 - duplicate_count * 10)
    return {
        "total_pictures": total,
        "recommended_min_pictures": 6,
        "low_res_count": low_res_count,
        "duplicate_count": duplicate_count,
        "insecure_urls": insecure_urls,
        "issues": issues,
        "pictures_evaluated": scored_pics,
        "suggested_order_ids": [p["id"] for p in ordered],
        "reordering_recommended": order_changed,
        "score": max(score, 0),
    }


def audit_attributes_and_catalog(
    *,
    item: dict[str, Any],
    category_attributes: list[dict[str, Any]],
    discovered_domains: list[dict[str, Any]],
    catalog_candidates: list[dict[str, Any]],
    erp_facts: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], list[str]]:
    """Revisa atributos obligatorios de la categoría, datos incompletos y compatibilidad de catálogo."""
    existing_attrs = {
        str(a.get("id")): str(a.get("value_name") or "").strip()
        for a in (item.get("attributes") or [])
        if isinstance(a, dict) and a.get("id") and a.get("value_name")
    }

    missing_required: list[dict[str, Any]] = []
    missing_catalog_required: list[dict[str, Any]] = []
    missing_recommended: list[dict[str, Any]] = []
    proposed_attr_actions: list[dict[str, Any]] = []
    erp = erp_facts or {}
    erp_attrs = {str(k).upper(): v for k, v in (erp.get("attributes") or {}).items() if v}

    for cat_attr in category_attributes:
        aid = str(cat_attr.get("id") or "")
        if not aid:
            continue
        name = str(cat_attr.get("name") or aid)
        tags = cat_attr.get("tags") or {}
        is_req = bool(tags.get("required") or cat_attr.get("required"))
        is_cat_req = bool(tags.get("catalog_required"))
        is_rec = bool(tags.get("recommended") or tags.get("allow_variations"))

        if aid in existing_attrs:
            continue

        # Solo proponemos valor si existe evidencia verificada en el ERP (nunca inventamos!)
        verified_candidate: str | None = None
        if aid == "BRAND" and erp.get("brand"):
            verified_candidate = str(erp["brand"])
        elif aid == "MODEL" and erp.get("model"):
            verified_candidate = str(erp["model"])
        elif aid in ("GTIN", "EAN") and erp.get("barcode_ean"):
            verified_candidate = str(erp["barcode_ean"])
        elif aid.upper() in erp_attrs:
            verified_candidate = str(erp_attrs[aid.upper()])

        entry = {"id": aid, "name": name, "required": is_req, "catalog_required": is_cat_req}
        if is_req:
            missing_required.append(entry)
        elif is_cat_req:
            missing_catalog_required.append(entry)
        elif is_rec:
            missing_recommended.append(entry)

        if is_req or is_cat_req:
            proposed_attr_actions.append(
                {
                    "attribute_id": aid,
                    "attribute_name": name,
                    "severity": "mandatory" if is_req else "catalog_required",
                    "proposed_value": verified_candidate,
                    "source": "erp_verified" if verified_candidate else "missing_unverified",
                    "requires_user_input": verified_candidate is None,
                }
            )

    incomplete_flags: list[str] = []
    if missing_required:
        incomplete_flags.append(
            f"Faltan {len(missing_required)} atributo(s) obligatorio(s): {', '.join(a['id'] for a in missing_required)}"
        )
    if missing_catalog_required:
        incomplete_flags.append(
            f"Faltan {len(missing_catalog_required)} atributo(s) para catálogo: {', '.join(a['id'] for a in missing_catalog_required)}"
        )
    if not item.get("warranty"):
        incomplete_flags.append("Garantía no especificada explícitamente en la publicación")

    attr_score = 100
    attr_score -= len(missing_required) * 20
    attr_score -= len(missing_catalog_required) * 10
    attr_score -= min(len(missing_recommended) * 4, 20)

    attributes_audit = {
        "filled_attributes_count": len(existing_attrs),
        "category_attributes_inspected": len(category_attributes),
        "missing_required": missing_required,
        "missing_catalog_required": missing_catalog_required,
        "missing_recommended": missing_recommended[:10],
        "score": max(attr_score, 0),
    }

    catalog_listing = bool(item.get("catalog_listing", False))
    catalog_product_id = item.get("catalog_product_id")
    ready_for_catalog = not missing_required and not missing_catalog_required

    catalog_compatibility = {
        "is_catalog_listing": catalog_listing,
        "catalog_product_id": catalog_product_id,
        "ready_for_catalog": ready_for_catalog,
        "missing_catalog_attributes_count": len(missing_catalog_required),
        "discovered_domains": [
            {"domain_id": d.get("domain_id"), "domain_name": d.get("domain_name"), "category_id": d.get("category_id")}
            for d in discovered_domains[:3]
        ],
        "matching_catalog_products": [
            {"id": c.get("id"), "name": c.get("name"), "status": c.get("status")}
            for c in catalog_candidates[:3]
        ],
    }

    return attributes_audit, catalog_compatibility, proposed_attr_actions, incomplete_flags


def detect_publication_errors(
    *,
    item: dict[str, Any],
    title_audit: dict[str, Any],
    desc_audit: dict[str, Any],
    pics_audit: dict[str, Any],
    attr_audit: dict[str, Any],
    health_data: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    status = str(item.get("status") or "")
    sub_status = list(item.get("sub_status") or [])

    if status in ("paused", "closed", "under_review", "inactive") or sub_status:
        errors.append(
            {
                "code": "status_or_moderation_issue",
                "severity": "critical" if sub_status else "warning",
                "message": f"Estado '{status}' con sub_status={sub_status}",
            }
        )
    if title_audit.get("banned_terms_found"):
        errors.append(
            {
                "code": "title_policy_violation",
                "severity": "high",
                "message": f"Título con términos restringidos: {title_audit['banned_terms_found']}",
            }
        )
    if title_audit.get("char_count", 0) > 60:
        errors.append(
            {
                "code": "title_exceeds_60_chars",
                "severity": "medium",
                "message": f"Título de {title_audit['char_count']} caracteres supera 60.",
            }
        )
    for pv in desc_audit.get("policy_violations") or []:
        errors.append({"code": "description_policy_violation", "severity": "high", "message": pv})
    if pics_audit.get("low_res_count", 0) > 0:
        errors.append(
            {
                "code": "low_resolution_pictures",
                "severity": "high",
                "message": f"{pics_audit['low_res_count']} imagen(es) debajo de 500x500 px",
            }
        )
    if attr_audit.get("missing_required"):
        errors.append(
            {
                "code": "missing_mandatory_attributes",
                "severity": "critical",
                "message": f"Faltan atributos obligatorios: {[a['id'] for a in attr_audit['missing_required']]}",
            }
        )
    if health_data:
        for action in health_data.get("actions") or []:
            if isinstance(action, dict):
                errors.append(
                    {
                        "code": str(action.get("id") or "meli_health_action"),
                        "severity": "medium",
                        "message": str(action.get("description") or action.get("id") or "Acción oficial de salud MeLi"),
                    }
                )
    return errors


def sanitize_title_policy(raw_title: str, fallback_title: str) -> tuple[str, list[str]]:
    """Limpia palabras promocionales/enlaces y recorta respetando 60 caracteres sin cortar palabras a la mitad."""
    stripped: list[str] = []
    text = (raw_title or "").strip()
    for pat in BANNED_PROMO_PATTERNS + CONTACT_OR_LINK_PATTERNS:
        found = re.findall(pat, text, re.IGNORECASE)
        if found:
            stripped.extend([str(f) for f in found])
            text = re.sub(pat, " ", text, flags=re.IGNORECASE)
    text = re.sub(r"[!*¡¿]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()

    if len(text) > 60:
        cut = text[:60].rsplit(" ", 1)[0].strip()
        text = cut if len(cut) >= 15 else text[:60].strip()
    if len(text) < 10:
        text = fallback_title[:60].strip()
    return text, stripped


def verify_and_sanitize_proposal(
    *,
    proposed_title: str,
    proposed_alternatives: list[dict[str, Any]],
    proposed_description: str,
    verified_facts: dict[str, Any],
) -> dict[str, Any]:
    """Verifica cumplimiento de políticas MLM y bloquea especificaciones técnicas inventadas."""
    verified_specs = set(verified_facts.get("verified_specs") or [])
    fallback_title = verified_facts.get("title") or "Producto"
    warnings: list[str] = []
    stripped_terms: list[str] = []

    def _has_unverified_specs(text: str) -> list[str]:
        found = {_normalize_spec_token(m) for m in TECH_SPEC_REGEX.findall(text or "")}
        return sorted(found - verified_specs)

    clean_primary, s1 = sanitize_title_policy(proposed_title, fallback_title)
    stripped_terms.extend(s1)
    unverified_title = _has_unverified_specs(clean_primary)
    if unverified_title:
        warnings.append(f"Título IA intentó agregar especificaciones no verificadas {unverified_title}; revertido a título seguro.")
        clean_primary, _ = sanitize_title_policy(fallback_title, fallback_title)

    clean_alts: list[dict[str, Any]] = []
    for alt in proposed_alternatives:
        raw_t = str(alt.get("title") or "")
        c_t, s_alt = sanitize_title_policy(raw_t, clean_primary)
        stripped_terms.extend(s_alt)
        unv = _has_unverified_specs(c_t)
        if unv:
            warnings.append(f"Título alternativo '{raw_t}' bloqueado por especificación no verificada {unv}.")
            continue
        clean_alts.append(
            {
                "title": c_t,
                "focus": str(alt.get("focus") or "seo_general"),
                "char_count": len(c_t),
                "policy_compliant": True,
            }
        )

    # Sanitizar descripción contra HTML, links, teléfonos e invención de specs
    clean_desc = re.sub(r"<[^>]+>", "", proposed_description or "").strip()
    for pat in CONTACT_OR_LINK_PATTERNS:
        if re.search(pat, clean_desc, re.IGNORECASE):
            stripped_terms.append("enlace_o_contacto_removido")
            clean_desc = re.sub(pat, "[REMOVIDO_POR_POLITICA]", clean_desc, flags=re.IGNORECASE)

    unverified_desc = _has_unverified_specs(clean_desc)
    if unverified_desc:
        warnings.append(
            f"Descripción IA contenía especificaciones no verificadas {unverified_desc}; se restauró descripción basada únicamente en datos reales."
        )
        base_desc = verified_facts.get("description") or clean_primary
        attrs_lines = [f"- {k}: {v}" for k, v in (verified_facts.get("attributes") or {}).items()]
        clean_desc = base_desc
        if attrs_lines:
            clean_desc = f"{base_desc}\n\nEspecificaciones verificadas:\n" + "\n".join(attrs_lines)

    return {
        "proposed_primary_title": clean_primary,
        "proposed_alternative_titles": clean_alts,
        "proposed_description": clean_desc,
        "policy_validation": {
            "passed": len(warnings) == 0,
            "verified_specs_only": len(unverified_title) == 0 and len(unverified_desc) == 0,
            "warnings": warnings,
            "stripped_or_blocked_terms": list(dict.fromkeys(stripped_terms)),
        },
    }
