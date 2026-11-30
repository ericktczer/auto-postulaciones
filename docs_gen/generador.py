"""Generación de CV y carta por oferta + auditoría factual en dos pasadas (revisor LLM + código).

Flujo: el generador redacta frases -> cada frase recibe un id -> el revisor (que NO ve la oferta)
dictamina cada una contra el perfil -> el código vuelve a revisar cifras y nombres propios y
descarta texto sospechoso -> solo lo que sobrevive llega al documento. Falla cerrado: sin
veredicto, la frase se elimina; si el revisor no responde bien, no se produce nada.
"""
from __future__ import annotations

import json

from pydantic import BaseModel, ValidationError

from ai.client import ModeloDePuntaje
from ai.guard import inspeccionar
from core.models import JobPosting
from core.profile import Perfil
from docs_gen.auditoria import Corpus, revisar_con_codigo
from docs_gen.modelos import (
    Borrador,
    Linea,
    LineaEliminada,
    MaterialesAuditados,
    SeccionCV,
)
from docs_gen.prompts import (
    ESQUEMA_GENERADOR,
    ESQUEMA_REVISOR,
    construir_prompt_generador,
    construir_prompt_revisor,
)

MAX_LINEAS = 80  # tope de frases por documento: evita desbordes o abusos


class MaterialesInvalidos(Exception):
    """Generador o revisor respondieron dos veces con algo que no cumple el esquema."""


class _SeccionJson(BaseModel):
    seccion: str
    lineas: list[str]


class _BorradorJson(BaseModel):
    cv: list[_SeccionJson]
    carta: list[list[str]]
    brechas: list[str]


class _VeredictoJson(BaseModel):
    id: str
    veredicto: str
    evidencia: str


class _RevisionJson(BaseModel):
    veredictos: list[_VeredictoJson]


def _pedir(modelo: ModeloDePuntaje, prompt, esquema: dict, validar):
    """Una llamada con un reintento si la respuesta no cumple el esquema."""
    usuario = prompt.usuario
    for _ in range(2):
        texto = modelo.completar(prompt.sistema, usuario, esquema)
        try:
            return validar(json.loads(texto))
        except (ValueError, ValidationError):
            usuario = f"{prompt.usuario}\n\nTu respuesta anterior no cumplió el esquema JSON. Corrígela."
    raise MaterialesInvalidos("el modelo no devolvió JSON válido")


def _a_borrador(crudo: _BorradorJson) -> Borrador:
    contador = 0

    def nueva(texto: str, prefijo: str) -> Linea:
        nonlocal contador
        contador += 1
        return Linea(id=f"{prefijo}{contador}", texto=" ".join(texto.split()))

    secciones = [
        SeccionCV(s.seccion, [nueva(t, "cv") for t in s.lineas if t.strip()]) for s in crudo.cv
    ]
    parrafos = [[nueva(t, "ct") for t in parrafo if t.strip()] for parrafo in crudo.carta]
    borrador = Borrador(
        secciones=[s for s in secciones if s.lineas],
        parrafos=[p for p in parrafos if p],
        brechas=[b.strip() for b in crudo.brechas if b.strip()],
    )
    if len(borrador.lineas()) > MAX_LINEAS:
        raise MaterialesInvalidos(f"el borrador excede {MAX_LINEAS} frases")
    return borrador


class GeneradorDeMateriales:
    def __init__(self, generador: ModeloDePuntaje, revisor: ModeloDePuntaje):
        self._generador = generador
        self._revisor = revisor

    def producir(
        self, perfil: Perfil, oferta: JobPosting, brechas_conocidas: list[str] | None = None
    ) -> MaterialesAuditados:
        borrador = self._redactar(perfil, oferta, brechas_conocidas or [])
        veredictos = self._auditar(perfil, borrador)
        contexto = f"{oferta.titulo} {oferta.empresa} {oferta.ubicacion or ''}"
        return _filtrar(borrador, veredictos, Corpus(perfil, contexto))

    def _redactar(self, perfil: Perfil, oferta: JobPosting, brechas: list[str]) -> Borrador:
        prompt = construir_prompt_generador(perfil, oferta, brechas)
        crudo = _pedir(self._generador, prompt, ESQUEMA_GENERADOR, _BorradorJson.model_validate)
        return _a_borrador(crudo)

    def _auditar(self, perfil: Perfil, borrador: Borrador) -> dict[str, _VeredictoJson]:
        prompt = construir_prompt_revisor(perfil, borrador)
        revision = _pedir(self._revisor, prompt, ESQUEMA_REVISOR, _RevisionJson.model_validate)
        return {v.id: v for v in revision.veredictos}


def _motivo_de_eliminacion(linea: Linea, veredictos: dict, corpus: Corpus) -> str | None:
    veredicto = veredictos.get(linea.id)
    if veredicto is None:
        return "revisor: sin veredicto"
    if veredicto.veredicto not in ("RESPALDADA", "NO_FACTUAL"):
        return f"revisor: {veredicto.evidencia or 'no respaldada'}"
    motivo_codigo = revisar_con_codigo(linea.texto, corpus)
    if motivo_codigo:
        return f"código: {motivo_codigo}"
    if inspeccionar(linea.texto).sospechoso:
        return "código: texto con instrucciones sospechosas"
    return None


def _filtrar(borrador: Borrador, veredictos: dict, corpus: Corpus) -> MaterialesAuditados:
    eliminadas: list[LineaEliminada] = []

    def conservar(lineas: list[Linea]) -> list[Linea]:
        quedan = []
        for linea in lineas:
            motivo = _motivo_de_eliminacion(linea, veredictos, corpus)
            if motivo:
                eliminadas.append(LineaEliminada(linea.id, linea.texto, motivo))
            else:
                quedan.append(linea)
        return quedan

    secciones = [SeccionCV(s.clave, conservar(s.lineas)) for s in borrador.secciones]
    parrafos = [conservar(p) for p in borrador.parrafos]
    return MaterialesAuditados(
        secciones=[s for s in secciones if s.lineas],
        parrafos=[p for p in parrafos if p],
        eliminadas=eliminadas,
        brechas=borrador.brechas,
    )
