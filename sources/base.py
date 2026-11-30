"""Interfaz común de portales. Importar este módulo nunca abre un navegador."""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from core.models import ApplyResult, JobCard, JobPosting, Materials, Query


@runtime_checkable
class JobSource(Protocol):
    nombre: str

    def search(self, query: Query) -> list[JobCard]: ...

    def scan(self, card: JobCard) -> JobPosting: ...

    def apply(self, posting: JobPosting, materials: Materials, dry_run: bool = True) -> ApplyResult: ...


_REGISTRO: dict[str, type] = {}


def registrar(cls: type) -> type:
    """Decorador: registra el adaptador por `nombre` sin instanciarlo."""
    _REGISTRO[cls.nombre] = cls
    return cls


def adaptadores() -> dict[str, type]:
    return dict(_REGISTRO)


class ErrorDeFuente(Exception):
    """Fallo al leer un portal."""


class ErrorDeLectura(ErrorDeFuente):
    """Una página concreta no se pudo obtener; se puede seguir con las demás."""


class SelectorRoto(ErrorDeFuente):
    """El HTML ya no tiene la estructura esperada: se detiene el portal."""


class BloqueoDetectado(ErrorDeFuente):
    """CAPTCHA, verificación de seguridad o límite del portal. Se detiene el portal; no se evade."""

    def __init__(self, motivo: str, captura: str | None = None):
        super().__init__(motivo)
        self.captura = captura


class PreguntaSinRespuesta(ErrorDeFuente):
    """El formulario pide algo que el perfil no resuelve con confianza: decide una persona."""

    def __init__(self, etiquetas: list[str], captura: str | None = None):
        super().__init__("; ".join(etiquetas))
        self.etiquetas = etiquetas
        self.captura = captura


class YaPostulada(ErrorDeFuente):
    """El portal ya marca la oferta como postulada en la cuenta: no se repite jamás."""
