"""Excepciones específicas de la integración oficial MELI GROWTH AI (solo lectura)."""

from src.connectors.meli.exceptions import (
    MeliAPIException,
    MeliAuthException,
    MeliRateLimitException,
    MeliResourceNotFoundException,
    MeliTokenExpiredException,
)


class MeliReadOnlyViolationError(MeliAPIException):
    """Se dispara si se intenta invocar una operación de escritura sobre publicaciones o precios."""

    def __init__(self, method: str, endpoint: str) -> None:
        super().__init__(
            f"Operación de escritura bloqueada en modo solo lectura/pruebas: {method} {endpoint}",
            status_code=403,
            error_code="read_only_mode_violation",
        )


class MeliPermissionDeniedError(MeliAPIException):
    """La cuenta o aplicación no cuenta con los permisos/scopes requeridos para este recurso."""

    def __init__(self, message: str, *, status_code: int = 403, error_code: str = "insufficient_scope") -> None:
        super().__init__(message, status_code=status_code, error_code=error_code)


class MeliStateValidationError(MeliAuthException):
    """El parámetro state de OAuth 2.0 es inválido, manipuló la firma o expiró."""


__all__ = [
    "MeliAPIException",
    "MeliAuthException",
    "MeliTokenExpiredException",
    "MeliRateLimitException",
    "MeliResourceNotFoundException",
    "MeliReadOnlyViolationError",
    "MeliPermissionDeniedError",
    "MeliStateValidationError",
]
