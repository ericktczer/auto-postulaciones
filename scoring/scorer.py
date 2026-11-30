"""Puntaje con rúbrica. El LLM da las dimensiones; el total y la banda los calcula el código."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from ai.client import ModeloDePuntaje
from ai.prompts import DIMENSIONES, ESQUEMA_RESPUESTA, PESOS, construir_prompt
from core.models import JobPosting
from core.profile import Perfil

BANDAS = ((75, "Strong"), (60, "Good"), (45, "Moderate"), (30, "Weak"), (0, "Poor"))


class PuntajeInvalido(Exception):
    """El modelo respondió, pero dos veces seguidas con algo que no cumple el esquema."""


class _Dimension(BaseModel):
    puntaje: int = Field(ge=0, le=100)
    razon: str


class _Ubicacion(BaseModel):
    veredicto: Literal["PASS", "FAIL", "FLAG"]
    razon: str


class _RespuestaDelModelo(BaseModel):
    habilidades: _Dimension
    experiencia: _Dimension
    cultura: _Dimension
    alineacion_carrera: _Dimension
    ubicacion: _Ubicacion
    resumen: str
    brechas: list[str]


@dataclass
class ResultadoPuntaje:
    puntaje_total: int
    banda: str
    dimensiones: dict[str, dict]
    ubicacion: dict
    resumen: str
    brechas: list[str]
    intento_de_injection: bool = False
    patrones_sospechosos: list[str] = field(default_factory=list)

    def a_dict(self) -> dict:
        return self.__dict__.copy()


def banda_de(puntaje: int) -> str:
    return next(nombre for minimo, nombre in BANDAS if puntaje >= minimo)


def calcular_total(respuesta: _RespuestaDelModelo) -> int:
    suma = sum(getattr(respuesta, nombre).puntaje * PESOS[nombre] for nombre in DIMENSIONES)
    return round(suma / sum(PESOS.values()))


class Scorer:
    def __init__(self, modelo: ModeloDePuntaje):
        self._modelo = modelo

    def puntuar(self, perfil: Perfil, oferta: JobPosting) -> ResultadoPuntaje:
        prompt = construir_prompt(perfil, oferta)
        usuario = prompt.usuario
        ultimo_error = "respuesta vacía"
        for intento in range(2):
            texto = self._modelo.completar(prompt.sistema, usuario, ESQUEMA_RESPUESTA)
            try:
                respuesta = _RespuestaDelModelo.model_validate(json.loads(texto))
            except (ValueError, ValidationError) as exc:
                ultimo_error = type(exc).__name__
                usuario = f"{prompt.usuario}\n\nTu respuesta anterior no cumplió el esquema JSON. Corrígela."
                continue
            total = calcular_total(respuesta)
            return ResultadoPuntaje(
                puntaje_total=total,
                banda=banda_de(total),
                dimensiones={n: getattr(respuesta, n).model_dump() for n in DIMENSIONES},
                ubicacion=respuesta.ubicacion.model_dump(),
                resumen=respuesta.resumen,
                brechas=respuesta.brechas,
                intento_de_injection=prompt.sospechoso,
                patrones_sospechosos=prompt.patrones,
            )
        raise PuntajeInvalido(f"el modelo no devolvió JSON válido ({ultimo_error})")
