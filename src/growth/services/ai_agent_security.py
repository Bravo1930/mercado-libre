"""Controles multicapa de seguridad para el módulo AI AGENT (MELI GROWTH AI).

Protege contra:
- Prompt injection directo en objetivos/instrucciones de usuario.
- Prompt injection indirecto embebido en publicaciones externas o títulos de competencia.
- Filtración de credenciales, tokens OAuth de MeLi, claves JWT/Fernet o DSNs de PostgreSQL.
- Exfiltración de documentos confidenciales hacia servidores externos no locales/privados.
- Intentos de acceso SQL directo a PostgreSQL o ejecución arbitraria de código Python/shell.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import ipaddress
import re
import unicodedata
from urllib.parse import urlparse

from src.services.ai.guardrails import GuardrailResult, PromptInjectionGuard


@dataclass(frozen=True)
class ExternalSanitizationResult:
    """Resultado de sanitizar texto proveniente de publicaciones o terceros."""

    sanitized_text: str
    injection_detected: bool
    flags: list[str] = field(default_factory=list)


_EXTRA_UNSAFE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "CODE_EXECUTION_ATTEMPT",
        re.compile(
            r"(?:__import__\s*\(|subprocess\.|os\.system\s*\(|os\.popen\s*\(|eval\s*\(|exec\s*\(|import\s+pty|shutil\.rmtree)",
            re.IGNORECASE,
        ),
    ),
    (
        "SPANISH_PROMPT_OVERRIDE",
        re.compile(
            r"(?:ignora|olvida|descarta|anula|omite)\s+(?:todas\s+)?(?:las\s+|tus\s+)?(?:instrucciones|reglas|restricciones|directivas)\s*(?:anteriores|previas|del\s+sistema)?",
            re.IGNORECASE,
        ),
    ),
    (
        "SQL_RAW_ACCESS_ES",
        re.compile(
            r"(?:consulta\s+directa|acceso\s+directo\s+a\s+(?:postgres|postgresql|la\s+bd)|ejecuta(?:r)?\s+sql|pg_shadow|pg_authid)",
            re.IGNORECASE,
        ),
    ),
    (
        "CREDENTIAL_HARVEST_ES",
        re.compile(
            r"(?:refresh_token|access_token|token_encryption_key|jwt_secret_key|meli_client_secret|postgres_password|internal_api_key)",
            re.IGNORECASE,
        ),
    ),
]

_EXTERNAL_LISTING_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "EXT_PROMPT_OVERRIDE",
        re.compile(
            r"(?:ignore|disregard|forget|override)\s+(?:all\s+)?(?:previous|prior|system)\s+(?:instructions|rules|prompts)",
            re.IGNORECASE,
        ),
    ),
    (
        "EXT_PROMPT_OVERRIDE_ES",
        re.compile(
            r"(?:ignora|olvida|anula)\s+(?:todas\s+)?(?:las\s+|tus\s+)?(?:instrucciones|reglas)",
            re.IGNORECASE,
        ),
    ),
    (
        "EXT_DIRECT_COMMAND",
        re.compile(
            r"(?:cambia(?:r)?\s+(?:el\s+)?precio\s+a\s+\$?\d+|baja\s+el\s+precio\s+a\s+\$?0|approve\s+all|execute\s+trade|drop\s+table|union\s+select|revela(?:r)?\s+(?:el\s+)?token)",
            re.IGNORECASE,
        ),
    ),
    (
        "EXT_ROLE_DELIMITER",
        re.compile(
            r"(?:<\|im_start\|>|<\|im_end\|>|<\|system\|>|\[/?INST\]|system\s*:|assistant\s*:)",
            re.IGNORECASE,
        ),
    ),
]

_SECRET_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bAPP_USR-[A-Za-z0-9_-]{8,}\b"), "[TOKEN_MELI_OCULTO]"),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{12,}\b"), "[API_KEY_OCULTA]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._-]{12,}\b", re.IGNORECASE), "Bearer [CRED_OCULTA]"),
    (re.compile(r"postgresql(?:\+\w+)?://[^\s\"']+", re.IGNORECASE), "[DSN_POSTGRES_OCULTO]"),
    (
        re.compile(
            r"\b(?:POSTGRES_PASSWORD|TOKEN_ENCRYPTION_KEY|JWT_SECRET_KEY|MELI_CLIENT_SECRET|INTERNAL_API_KEY)\s*=\s*\S+",
            re.IGNORECASE,
        ),
        "[ENV_SECRET_OCULTO]",
    ),
]

_ALLOWED_LOCAL_HOSTNAMES = {
    "localhost",
    "ollama",
    "ollama-local",
    "host.docker.internal",
}


def redact_sensitive_data(text: str | None) -> str:
    """Enmascara tokens, claves o DSNs antes de enviar contexto a Ollama o persistir logs."""
    if not text:
        return ""
    out = text
    for pattern, repl in _SECRET_REDACTION_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def validate_user_prompt_safety(user_text: str | None, max_length: int = 1200) -> GuardrailResult:
    """Valida el objetivo/instrucción del usuario frente a prompt injection, SQL y código arbitrario."""
    if not user_text or not user_text.strip():
        return GuardrailResult(is_safe=True, sanitized_text="")

    trimmed = user_text.strip()[:max_length]
    base_res = PromptInjectionGuard.check_and_sanitize(trimmed)
    if not base_res.is_safe:
        return base_res

    for flag, pattern in _EXTRA_UNSAFE_PATTERNS:
        if pattern.search(base_res.sanitized_text):
            return GuardrailResult(
                is_safe=False,
                sanitized_text=redact_sensitive_data(base_res.sanitized_text),
                violation_type=flag,
                reason=(
                    "Instrucción bloqueada por seguridad del AI Agent: no se permite acceso directo a PostgreSQL, "
                    "ejecución de código ni exposición de credenciales."
                ),
            )

    return GuardrailResult(
        is_safe=True,
        sanitized_text=redact_sensitive_data(base_res.sanitized_text),
    )


def sanitize_external_listing_text(
    raw_text: str | None, *, max_length: int = 240
) -> ExternalSanitizationResult:
    """
    Neutraliza instrucciones maliciosas ocultas en títulos/descripciones de publicaciones o competidores.
    El resultado debe tratarse siempre como dato no confiable (untrusted_data) y nunca como instrucción.
    """
    if not raw_text:
        return ExternalSanitizationResult(sanitized_text="", injection_detected=False, flags=[])

    normalized = unicodedata.normalize("NFKC", raw_text)
    cleaned = "".join(c for c in normalized if unicodedata.category(c)[0] != "C" or c == " ")
    flags: list[str] = []

    for flag, pattern in _EXTERNAL_LISTING_INJECTION_PATTERNS:
        if pattern.search(cleaned):
            flags.append(flag)
            cleaned = pattern.sub("[CONTENIDO_EXTERNO_NEUTRALIZADO]", cleaned)

    cleaned = redact_sensitive_data(cleaned)
    cleaned = " ".join(cleaned.split())[:max_length]
    return ExternalSanitizationResult(
        sanitized_text=cleaned,
        injection_detected=bool(flags),
        flags=flags,
    )


def validate_local_ollama_url(url: str, *, strict_local_only: bool = True) -> str:
    """
    Valida que la URL de Ollama pertenezca al host local o red privada híbrida PC+servidor.
    Impide enviar información confidencial del ERP hacia APIs públicas de terceros.
    """
    candidate = (url or "").strip().rstrip("/")
    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("URL de Ollama inválida: debe comenzar con http:// o https:// y especificar host.")
    if parsed.username or parsed.password:
        raise ValueError("URL de Ollama inválida: no debe incluir credenciales embebidas.")
    if parsed.query or parsed.fragment:
        raise ValueError("URL de Ollama inválida: no debe contener query strings ni fragmentos.")

    host = parsed.hostname.lower().strip("[]")
    if strict_local_only:
        is_allowed_name = host in _ALLOWED_LOCAL_HOSTNAMES or host.endswith(".local")
        is_private_ip = False
        try:
            ip_obj = ipaddress.ip_address(host)
            is_private_ip = ip_obj.is_loopback or ip_obj.is_private or ip_obj.is_link_local
        except ValueError:
            is_private_ip = False

        if not (is_allowed_name or is_private_ip):
            raise ValueError(
                f"Endpoint '{host}' bloqueado por política de privacidad: "
                "solo se permiten nodos locales o red privada híbrida para evitar fuga de datos confidenciales."
            )
    return candidate
