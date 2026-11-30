"""Utilidades de texto compartidas por el guard y los gates."""
from __future__ import annotations

import unicodedata


def plano(texto: str) -> str:
    """Minúsculas, sin acentos y con espacios colapsados (para comparar sin sorpresas)."""
    sin_acentos = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(sin_acentos.lower().split())


def plano_con_mapa(texto: str) -> tuple[str, list[int]]:
    """Como `plano`, pero devuelve también, por cada carácter resultante, su posición original.

    Sirve para localizar un patrón en el texto normalizado y reemplazarlo en el original.
    No colapsa espacios: cada carácter conserva una posición.
    """
    salida: list[str] = []
    mapa: list[int] = []
    for indice, caracter in enumerate(texto):
        for pieza in unicodedata.normalize("NFKD", caracter):
            if unicodedata.combining(pieza):
                continue
            ascii_pieza = pieza.encode("ascii", "ignore").decode().lower()
            for letra in ascii_pieza:
                salida.append(letra)
                mapa.append(indice)
    return "".join(salida), mapa
