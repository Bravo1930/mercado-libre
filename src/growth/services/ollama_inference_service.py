"""Servicio independiente de inferencia local mediante Ollama."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import logging
import math
import os
import re
import time
from typing import Any

import httpx

from src.growth.services.ai_agent_security import redact_sensitive_data, validate_local_ollama_url

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[a-zA-ZáéíóúñÁÉÍÓÚÑ0-9_]{2,}")


@dataclass(frozen=True)
class OllamaAvailabilityResult:
    """Diagnóstico de disponibilidad y modelos instalados en Ollama local."""

    status: str  # online | model_missing | offline | timeout | blocked
    reachable: bool
    model_available: bool
    base_url: str
    configured_model: str
    installed_models: list[str] = field(default_factory=list)
    latency_ms: int = 0
    error_message: str | None = None


@dataclass(frozen=True)
class OllamaInferenceResult:
    """Resultado estructurado de inferencia con telemetría completa de consumo y latencia."""

    success: bool
    provider_used: str  # ollama_local | deterministic_fallback | blocked
    model_name: str
    parsed_json: dict[str, Any] | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: int
    ollama_total_duration_ms: int | None
    status: str  # success | timeout | error | invalid_json | security_blocked
    error_message: str | None = None


@dataclass(frozen=True)
class OllamaEmbeddingResult:
    """Vector generado por Ollama local o respaldo determinista local."""

    vector: list[float]
    provider_used: str  # ollama_local | deterministic_embedding_fallback
    model_name: str
    latency_ms: int
    prompt_tokens: int = 0
    error_message: str | None = None


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Similitud coseno verificable entre dos vectores de igual dimensión."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=True))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a <= 1e-12 or norm_b <= 1e-12:
        return 0.0
    return round(dot / (norm_a * norm_b), 6)


def deterministic_local_embedding(text: str, dims: int = 64) -> list[float]:
    """Embedding determinista por hashing de tokens cuando Ollama embed no está activo."""
    vec = [0.0] * dims
    tokens = _WORD_RE.findall((text or "").lower())
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:2], "big") % dims
        sign = 1.0 if (digest[2] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 1e-12:
        vec = [round(v / norm, 6) for v in vec]
    return vec


def _extract_json_dict(raw_text: str) -> dict[str, Any] | None:
    """Extrae objeto JSON válido aunque el LLM agregue fences markdown."""
    txt = (raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        parsed = json.loads(txt)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        start = txt.find("{")
        end = txt.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(txt[start : end + 1])
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
        return None


def _model_matches(configured: str, installed: list[str]) -> bool:
    cfg = (configured or "").strip().lower()
    if not cfg:
        return False
    cfg_base = cfg.split(":")[0]
    for item in installed:
        low = item.strip().lower()
        if low == cfg or low.split(":")[0] == cfg_base:
            return True
    return False


class OllamaInferenceService:
    """Cliente desacoplado de Ollama local con control de timeout, telemetría y respaldo seguro."""

    DEFAULT_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    DEFAULT_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")

    def __init__(self, http_transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http_transport = http_transport

    async def check_availability(
        self,
        *,
        base_url: str | None = None,
        model_name: str | None = None,
        timeout_seconds: float = 5.0,
        strict_local_only: bool = True,
    ) -> OllamaAvailabilityResult:
        """Consulta /api/tags en Ollama local para verificar salud, latencia y modelos disponibles."""
        target_model = (model_name or self.DEFAULT_MODEL).strip()
        try:
            clean_url = validate_local_ollama_url(
                base_url or self.DEFAULT_BASE_URL, strict_local_only=strict_local_only
            )
        except ValueError as exc:
            return OllamaAvailabilityResult(
                status="blocked",
                reachable=False,
                model_available=False,
                base_url=base_url or self.DEFAULT_BASE_URL,
                configured_model=target_model,
                installed_models=[],
                latency_ms=0,
                error_message=str(exc),
            )

        tags_url = (
            f"{clean_url[:-3]}/api/tags" if clean_url.endswith("/v1") else f"{clean_url}/api/tags"
        )
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(max(1.0, min(timeout_seconds, 30.0))),
                trust_env=False,
                transport=self._http_transport,
            ) as client:
                resp = await client.get(tags_url)
            latency_ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code != 200:
                return OllamaAvailabilityResult(
                    status="offline",
                    reachable=False,
                    model_available=False,
                    base_url=clean_url,
                    configured_model=target_model,
                    installed_models=[],
                    latency_ms=latency_ms,
                    error_message=f"Ollama respondió HTTP {resp.status_code}.",
                )
            data = resp.json()
            installed = [
                str(m.get("name") or "")
                for m in (data.get("models") or [])
                if isinstance(m, dict) and m.get("name")
            ]
            has_model = _model_matches(target_model, installed)
            return OllamaAvailabilityResult(
                status="online" if has_model else "model_missing",
                reachable=True,
                model_available=has_model,
                base_url=clean_url,
                configured_model=target_model,
                installed_models=installed,
                latency_ms=latency_ms,
                error_message=None if has_model else f"Modelo '{target_model}' no descargado en Ollama.",
            )
        except httpx.TimeoutException:
            return OllamaAvailabilityResult(
                status="timeout",
                reachable=False,
                model_available=False,
                base_url=clean_url,
                configured_model=target_model,
                installed_models=[],
                latency_ms=int((time.perf_counter() - t0) * 1000),
                error_message="Tiempo de espera agotado al consultar Ollama local.",
            )
        except Exception as exc:
            return OllamaAvailabilityResult(
                status="offline",
                reachable=False,
                model_available=False,
                base_url=clean_url,
                configured_model=target_model,
                installed_models=[],
                latency_ms=int((time.perf_counter() - t0) * 1000),
                error_message=redact_sensitive_data(f"Ollama no accesible: {type(exc).__name__}"),
            )

    async def generate_structured_json(
        self,
        *,
        base_url: str,
        model_name: str,
        system_prompt: str,
        user_payload: dict[str, Any],
        temperature: float = 0.15,
        max_tokens: int = 1500,
        timeout_seconds: float = 20.0,
        strict_local_only: bool = True,
    ) -> OllamaInferenceResult:
        """Ejecuta inferencia estructurada JSON contra Ollama local con control de tiempo y errores."""
        try:
            clean_url = validate_local_ollama_url(base_url, strict_local_only=strict_local_only)
        except ValueError as exc:
            return OllamaInferenceResult(
                success=False,
                provider_used="blocked",
                model_name=model_name,
                parsed_json=None,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                latency_ms=0,
                ollama_total_duration_ms=None,
                status="security_blocked",
                error_message=str(exc),
            )

        is_v1 = clean_url.endswith("/v1")
        endpoint = f"{clean_url}/chat/completions" if is_v1 else f"{clean_url}/api/chat"
        safe_user_content = redact_sensitive_data(json.dumps(user_payload, ensure_ascii=False))
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": safe_user_content},
        ]
        if is_v1:
            req_body: dict[str, Any] = {
                "model": model_name,
                "messages": messages,
                "temperature": max(0.0, min(float(temperature), 0.5)),
                "max_tokens": max(128, min(int(max_tokens), 4096)),
                "response_format": {"type": "json_object"},
            }
        else:
            req_body = {
                "model": model_name,
                "messages": messages,
                "stream": False,
                "format": "json",
                "options": {
                    "temperature": max(0.0, min(float(temperature), 0.5)),
                    "num_predict": max(128, min(int(max_tokens), 4096)),
                },
            }

        clamped_timeout = max(1.0, min(float(timeout_seconds), 120.0))
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(clamped_timeout),
                trust_env=False,
                transport=self._http_transport,
            ) as client:
                resp = await client.post(endpoint, json=req_body)
            latency_ms = int((time.perf_counter() - t0) * 1000)

            if resp.status_code != 200:
                return OllamaInferenceResult(
                    success=False,
                    provider_used="ollama_local",
                    model_name=model_name,
                    parsed_json=None,
                    prompt_tokens=0,
                    completion_tokens=0,
                    total_tokens=0,
                    latency_ms=latency_ms,
                    ollama_total_duration_ms=None,
                    status="error",
                    error_message=f"Ollama devolvió HTTP {resp.status_code}.",
                )

            raw = resp.json()
            if is_v1:
                content_str = str((((raw.get("choices") or [{}])[0]).get("message") or {}).get("content") or "")
                usage = raw.get("usage") or {}
                prompt_toks = int(usage.get("prompt_tokens") or 0)
                comp_toks = int(usage.get("completion_tokens") or 0)
                total_toks = int(usage.get("total_tokens") or (prompt_toks + comp_toks))
                duration_ms = None
            else:
                content_str = str((raw.get("message") or {}).get("content") or "")
                prompt_toks = int(raw.get("prompt_eval_count") or 0)
                comp_toks = int(raw.get("eval_count") or 0)
                total_toks = prompt_toks + comp_toks
                total_ns = raw.get("total_duration")
                duration_ms = int(int(total_ns) / 1_000_000) if total_ns else None

            parsed = _extract_json_dict(content_str)
            if parsed is None:
                return OllamaInferenceResult(
                    success=False,
                    provider_used="ollama_local",
                    model_name=str(raw.get("model") or model_name),
                    parsed_json=None,
                    prompt_tokens=prompt_toks,
                    completion_tokens=comp_toks,
                    total_tokens=total_toks,
                    latency_ms=latency_ms,
                    ollama_total_duration_ms=duration_ms,
                    status="invalid_json",
                    error_message="Ollama no devolvió un JSON estructurado válido.",
                )

            return OllamaInferenceResult(
                success=True,
                provider_used="ollama_local",
                model_name=str(raw.get("model") or model_name),
                parsed_json=parsed,
                prompt_tokens=prompt_toks,
                completion_tokens=comp_toks,
                total_tokens=total_toks,
                latency_ms=latency_ms,
                ollama_total_duration_ms=duration_ms,
                status="success",
                error_message=None,
            )
        except httpx.TimeoutException:
            return OllamaInferenceResult(
                success=False,
                provider_used="ollama_local",
                model_name=model_name,
                parsed_json=None,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                latency_ms=int((time.perf_counter() - t0) * 1000),
                ollama_total_duration_ms=None,
                status="timeout",
                error_message=f"Timeout ({clamped_timeout}s) excedido esperando respuesta de Ollama.",
            )
        except Exception as exc:
            logger.info("Fallo controlado invocando Ollama local: %s", exc)
            return OllamaInferenceResult(
                success=False,
                provider_used="ollama_local",
                model_name=model_name,
                parsed_json=None,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                latency_ms=int((time.perf_counter() - t0) * 1000),
                ollama_total_duration_ms=None,
                status="error",
                error_message=redact_sensitive_data(f"Error de conexión Ollama: {type(exc).__name__}"),
            )

    async def generate_embedding(
        self,
        *,
        base_url: str,
        embedding_model: str,
        text: str,
        timeout_seconds: float = 10.0,
        strict_local_only: bool = True,
    ) -> OllamaEmbeddingResult:
        """Genera embedding mediante Ollama (/api/embed o /api/embeddings) con respaldo determinista."""
        clean_text = redact_sensitive_data(text)[:2000]
        try:
            clean_url = validate_local_ollama_url(base_url, strict_local_only=strict_local_only)
        except ValueError as exc:
            return OllamaEmbeddingResult(
                vector=deterministic_local_embedding(clean_text),
                provider_used="deterministic_embedding_fallback",
                model_name="deterministic_bow_64",
                latency_ms=0,
                error_message=str(exc),
            )

        root_url = clean_url[:-3] if clean_url.endswith("/v1") else clean_url
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(max(1.0, min(timeout_seconds, 30.0))),
                trust_env=False,
                transport=self._http_transport,
            ) as client:
                resp = await client.post(
                    f"{root_url}/api/embed",
                    json={"model": embedding_model, "input": clean_text},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    embeddings = data.get("embeddings") or []
                    if embeddings and isinstance(embeddings[0], list) and embeddings[0]:
                        vec = [float(x) for x in embeddings[0]]
                        return OllamaEmbeddingResult(
                            vector=vec,
                            provider_used="ollama_local",
                            model_name=str(data.get("model") or embedding_model),
                            latency_ms=int((time.perf_counter() - t0) * 1000),
                            prompt_tokens=int(data.get("prompt_eval_count") or 0),
                        )

                resp_legacy = await client.post(
                    f"{root_url}/api/embeddings",
                    json={"model": embedding_model, "prompt": clean_text},
                )
                if resp_legacy.status_code == 200:
                    data_leg = resp_legacy.json()
                    emb = data_leg.get("embedding") or []
                    if emb and isinstance(emb, list):
                        return OllamaEmbeddingResult(
                            vector=[float(x) for x in emb],
                            provider_used="ollama_local",
                            model_name=embedding_model,
                            latency_ms=int((time.perf_counter() - t0) * 1000),
                        )
        except Exception as exc:
            logger.debug("Fallback determinista para embedding (%s)", exc)

        return OllamaEmbeddingResult(
            vector=deterministic_local_embedding(clean_text),
            provider_used="deterministic_embedding_fallback",
            model_name="deterministic_bow_64",
            latency_ms=int((time.perf_counter() - t0) * 1000),
            error_message="Ollama embedding endpoint no disponible; se usó vector determinista local.",
        )
