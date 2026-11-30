"""Lectura del `JobPosting` JSON-LD (schema.org) que incluyen varias páginas de oferta."""
from __future__ import annotations

import json
from datetime import datetime

from bs4 import BeautifulSoup

from core.models import JobCard, JobPosting


def texto_con_saltos(html_o_nodo) -> str:
    """HTML con <br> -> líneas de texto limpias (el contenido del portal nunca se interpreta)."""
    nodo = BeautifulSoup(html_o_nodo, "lxml") if isinstance(html_o_nodo, str) else html_o_nodo
    for salto in nodo.find_all("br"):
        salto.replace_with("\n")
    lineas = [" ".join(linea.split()) for linea in nodo.get_text().splitlines()]
    return "\n".join(linea for linea in lineas if linea)


def json_ld_empleo(sopa: BeautifulSoup) -> dict | None:
    """El `JobPosting` de schema.org que la página independiente incluye en su JSON-LD."""
    for guion in sopa.select('script[type="application/ld+json"]'):
        try:
            datos = json.loads(guion.string or "")
        except ValueError:
            continue
        candidatos = datos.get("@graph", [datos]) if isinstance(datos, dict) else datos
        for elemento in candidatos:
            if isinstance(elemento, dict) and elemento.get("@type") == "JobPosting":
                return elemento
    return None


def detalle_desde_json_ld(sopa: BeautifulSoup, tarjeta: JobCard) -> JobPosting | None:
    """Página independiente de la oferta. No informa modalidad: se deja en None."""
    empleo = json_ld_empleo(sopa)
    if empleo is None or not empleo.get("description"):
        return None
    sueldo = (empleo.get("baseSalary") or {}).get("value") or {}
    mensual = isinstance(sueldo.get("value"), int | float) and sueldo.get("unitText") == "MONTH"
    try:
        publicada = datetime.fromisoformat(empleo["datePosted"]) if empleo.get("datePosted") else None
    except ValueError:
        publicada = None
    return JobPosting(
        **tarjeta.model_dump(),
        descripcion=texto_con_saltos(str(empleo["description"])),
        salario_mxn_mensual=int(sueldo["value"]) if mensual else None,
        publicada=publicada,
        externa=empleo.get("directApply") is False,
    )
