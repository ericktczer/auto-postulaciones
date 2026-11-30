"""Perfil: única fuente de verdad. Validado al cargarse; nunca se inventan datos."""
from __future__ import annotations

from enum import Enum
from typing import Any
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


class Modalidad(str, Enum):
    REMOTO = "remoto"
    HIBRIDO = "hibrido"
    PRESENCIAL = "presencial"


class Nivel(str, Enum):
    JUNIOR = "junior"
    SEMI = "semi"
    SENIOR = "senior"


class Idiomas(BaseModel):
    model_config = ConfigDict(extra="allow")
    espanol: str = "nativo"
    ingles: str


class Perfil(BaseModel):
    # Los campos centrales son obligatorios; los demás (experiencia, proyectos...) se conservan.
    model_config = ConfigDict(extra="allow")

    nombre: str = Field(min_length=1)
    ubicacion: str = Field(min_length=1)
    modalidad: list[Modalidad] = Field(min_length=1)
    roles_objetivo: list[str] = Field(min_length=1)
    anios_experiencia: float = Field(ge=0)
    nivel: Nivel
    habilidades: list[Any] | dict[str, Any]
    educacion: list[Any] = Field(default_factory=list)
    idiomas: Idiomas
    salario_minimo_mxn_mensual: int = Field(ge=0)
    deal_breakers: list[str] = Field(default_factory=list)
    autorizacion_laboral_mexico: bool
    cv_maestro: str = "perfil/cv_maestro.pdf"

    @field_validator("autorizacion_laboral_mexico", mode="before")
    @classmethod
    def _si_no(cls, v):
        # YAML 1.1 convierte `no` en False; `si` llega como texto.
        if isinstance(v, str):
            t = v.strip().lower()
            if t in ("si", "sí"):
                return True
            if t == "no":
                return False
        return v

    @field_validator("nombre", "ubicacion", "roles_objetivo", "habilidades")
    @classmethod
    def _sin_plantilla(cls, v):
        if not v:
            raise ValueError("campo vacío")
        items = v if isinstance(v, list) else [v]
        if any(isinstance(i, str) and i.strip() in ("", "<>") for i in items):
            raise ValueError("campo sin rellenar (plantilla)")
        return v


class PerfilInvalido(ValueError):
    def __init__(self, errores: list[str]):
        super().__init__("; ".join(errores))
        self.errores = errores


def parsear_perfil(texto: str) -> Perfil:
    try:
        datos = yaml.safe_load(texto)
    except yaml.YAMLError:
        raise PerfilInvalido(["YAML inválido: revisa la sintaxis"]) from None
    if not isinstance(datos, dict):
        raise PerfilInvalido(["El perfil debe ser un mapa YAML"])
    try:
        return Perfil.model_validate(datos)
    except ValidationError as exc:
        # Solo ruta y mensaje; nunca el valor, para no volcar datos personales.
        raise PerfilInvalido(
            [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
        ) from None


def cargar_perfil(path: Path) -> Perfil:
    return parsear_perfil(Path(path).read_text(encoding="utf-8"))
