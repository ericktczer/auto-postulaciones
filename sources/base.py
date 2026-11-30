"""Interfaz común de portales. Importar este módulo nunca abre un navegador."""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from core.models import ApplyResult, JobCard, JobPosting, Materials, Query


@runtime_checkable
class JobSource(Protocol):
    nombre: str

    def search(self, query: Query) -> list[JobCard]: ...

    def scan(self, card: JobCard) -> JobPosting: ...

    def apply(self, posting: JobPosting, materials: Materials) -> ApplyResult: ...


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
