"""Estructuras de los materiales. Cada frase lleva un id para poder auditarla y, si hace falta, quitarla."""
from __future__ import annotations

from dataclasses import dataclass, field

# Orden canónico del CV; el modelo solo puede elegir entre estas claves.
SECCIONES_CV = {
    "resumen": "Resumen",
    "experiencia": "Experiencia",
    "proyectos": "Proyectos",
    "habilidades": "Habilidades",
    "educacion": "Educación",
    "certificaciones": "Certificaciones",
}


@dataclass(frozen=True)
class Linea:
    id: str
    texto: str


@dataclass
class SeccionCV:
    clave: str
    lineas: list[Linea]


@dataclass
class Borrador:
    secciones: list[SeccionCV]
    parrafos: list[list[Linea]]  # carta: párrafos, cada uno una lista de frases
    brechas: list[str] = field(default_factory=list)

    def lineas(self) -> list[Linea]:
        todas = [linea for seccion in self.secciones for linea in seccion.lineas]
        return todas + [linea for parrafo in self.parrafos for linea in parrafo]


@dataclass(frozen=True)
class LineaEliminada:
    id: str
    texto: str
    motivo: str  # "revisor: ..." o "cifra no respaldada: 10", etc.


@dataclass
class MaterialesAuditados:
    secciones: list[SeccionCV]
    parrafos: list[list[Linea]]
    eliminadas: list[LineaEliminada]
    brechas: list[str]

    @property
    def vacio(self) -> bool:
        return not any(s.lineas for s in self.secciones) or not any(self.parrafos)

    def a_dict(self) -> dict:
        return {
            "eliminadas": [vars(e) for e in self.eliminadas],
            "brechas": self.brechas,
            "lineas_conservadas": sum(len(s.lineas) for s in self.secciones) + sum(map(len, self.parrafos)),
        }
