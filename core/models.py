"""Modelos de dominio compartidos por fuentes, scoring y panel."""
from __future__ import annotations

import hashlib
import unicodedata
from datetime import datetime

from pydantic import BaseModel, Field


class Query(BaseModel):
    texto: str
    ubicacion: str | None = None
    remoto: bool = False
    max_resultados: int = 25


class JobCard(BaseModel):
    portal: str
    job_id: str
    titulo: str
    empresa: str
    url: str
    ubicacion: str | None = None
    publicada_texto: str | None = None  # tal como lo muestra el portal ("Hace 2 días")
    ya_postulada: bool = False  # el portal ya la marca como postulada en tu cuenta: nunca se repite


class JobPosting(JobCard):
    descripcion: str = ""
    salario_mxn_mensual: int | None = None
    modalidad: str | None = None
    publicada: datetime | None = None
    externa: bool = False  # formulario fuera del portal: solo se registra el enlace


class Materials(BaseModel):
    cv_path: str | None = None
    carta: str | None = None
    respuestas: dict[str, str] = Field(default_factory=dict)


class ApplyResult(BaseModel):
    """`estado`: enviada | dry_run | error. Pausas y bloqueos se señalan con excepciones."""

    enviado: bool
    motivo: str
    captura: str | None = None
    estado: str = "error"


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return " ".join(s.lower().split())


def dedupe_key(portal: str, job_id: str | None) -> str:
    return f"{portal}:{job_id}"


def dedupe_hash(titulo: str, empresa: str) -> str:
    """Respaldo cuando dos portales publican la misma vacante."""
    return hashlib.sha256(f"{_norm(titulo)}|{_norm(empresa)}".encode()).hexdigest()[:16]
