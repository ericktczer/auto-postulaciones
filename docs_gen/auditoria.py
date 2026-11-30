"""Capa determinista de la auditoría factual (código, no LLM).

Es una red de seguridad independiente del revisor: aunque el modelo revisor dé por buena una frase,
si trae una cifra o un nombre propio que no existe en el perfil, se elimina. Prefiere quitar de más
(falso positivo) que dejar pasar un dato inventado.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from core.profile import Perfil
from core.textos import plano

_CIFRA = re.compile(r"\d+(?:[.,]\d+)*")
_PALABRA = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ][\wÁÉÍÓÚÜÑáéíóúüñ+#.]*")


def _hojas(valor: Any) -> Iterable[str]:
    """Claves, textos y números que contiene el perfil, a cualquier profundidad."""
    if isinstance(valor, dict):
        for clave, contenido in valor.items():
            yield str(clave).replace("_", " ")  # las claves también nombran cosas (p. ej. un proyecto)
            yield from _hojas(contenido)
    elif isinstance(valor, (list, tuple, set)):
        for contenido in valor:
            yield from _hojas(contenido)
    elif isinstance(valor, bool) or valor is None:
        return
    elif isinstance(valor, float) and valor.is_integer():
        yield str(int(valor))
    else:
        yield str(valor)


def _cifras(texto: str) -> set[str]:
    return {coincidencia.replace(",", "").rstrip(".") for coincidencia in _CIFRA.findall(texto)}


def _ficha(palabra: str) -> str:
    return plano(palabra).strip(".+#").rstrip("s")


class Corpus:
    """Lo que el perfil respalda: sus cifras y sus palabras (más el contexto de la oferta)."""

    def __init__(self, perfil: Perfil, contexto_de_la_oferta: str = ""):
        textos = list(_hojas(perfil.model_dump(mode="json")))
        base = "\n".join(textos)
        self.cifras = _cifras(base) | _cifras(contexto_de_la_oferta)
        self.palabras = {_ficha(p) for p in _PALABRA.findall(base)}
        self.palabras |= {_ficha(p) for p in _PALABRA.findall(contexto_de_la_oferta)}


def _nombres_propios(frase: str) -> list[str]:
    """Palabras con mayúscula inicial o siglas, salvo la primera de la frase."""
    palabras = _PALABRA.findall(frase)
    return [p for p in palabras[1:] if len(p) >= 2 and p[0].isupper()]


def revisar_con_codigo(frase: str, corpus: Corpus) -> str | None:
    """Motivo de eliminación, o None si la frase pasa la capa determinista."""
    sin_respaldo = sorted(c for c in _cifras(frase) if c not in corpus.cifras)
    if sin_respaldo:
        return f"cifra no respaldada: {', '.join(sin_respaldo)}"
    desconocidos = [p for p in _nombres_propios(frase) if _ficha(p) not in corpus.palabras]
    if desconocidos:
        return f"nombre o término no respaldado: {', '.join(desconocidos)}"
    return None
