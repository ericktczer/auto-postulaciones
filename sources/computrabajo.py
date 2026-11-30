"""Adaptador de lectura de Computrabajo México.

El parseo es puro (HTML -> modelos) y se prueba con fixtures reales saneados. La red/navegador
se inyecta como `obtener_html`, así que importar este módulo no abre nada.

Selectores verificados contra HTML real (tests/fixtures/computrabajo):
  - Resultados: `div.box_grid` > `article.box_offer#<id>`.
  - Detalle (panel de la página de resultados): `div.description_offer`.
Sin verificar: que la página de detalle independiente (URL de la oferta) use el mismo bloque.
Si falta algo esencial se lanza `SelectorRoto` en lugar de devolver datos a medias.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

from bs4 import BeautifulSoup, Tag

from core.models import ApplyResult, JobCard, JobPosting, Materials, Query
from sources.base import ErrorDeLectura, SelectorRoto, registrar

BASE = "https://mx.computrabajo.com"
PERIODOS_NO_MENSUALES = ("quincenal", "semanal", "diario", "anual", "por hora")


def _texto(nodo: Tag | None) -> str:
    return " ".join(nodo.get_text(" ", strip=True).split()) if nodo else ""


def _slug(texto: str) -> str:
    plano = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plano).strip("-")


def construir_url_busqueda(query: Query) -> str:
    """`trabajo-de-<puesto>[-en-<lugar>]`, como en la URL canónica del portal.

    Solo se toma la ciudad (lo anterior a la primera coma); `remoto` no se mapea porque el
    parámetro del portal no está verificado.
    """
    url = f"{BASE}/trabajo-de-{_slug(query.texto)}"
    if query.ubicacion:
        ciudad = _slug(query.ubicacion.split(",")[0])
        if ciudad:
            url += f"-en-{ciudad}"
    return url


def _empresa(tarjeta: Tag) -> str:
    """Primer <p> de la tarjeta: enlace de empresa, o texto plano si es anónima."""
    parrafo = tarjeta.find("p", recursive=False)
    if parrafo is None:
        raise SelectorRoto("tarjeta sin párrafo de empresa")
    enlace = parrafo.find("a")
    if enlace is not None:
        return _texto(enlace)
    # Sin enlace puede traer calificación ("4.3") antes del nombre: se descarta.
    for estrella in parrafo.select("span.fx_none"):
        estrella.decompose()
    return _texto(parrafo)


def parsear_resultados(html: str) -> list[JobCard]:
    """Tarjetas de una página de resultados. Lista vacía solo si el contenedor existe vacío."""
    sopa = BeautifulSoup(html, "lxml")
    if sopa.select_one("div.box_grid") is None:
        raise SelectorRoto("resultados: no se encontró div.box_grid")
    tarjetas = []
    for articulo in sopa.select("div.box_grid article.box_offer"):
        enlace = articulo.select_one("h2 a.js-o-link")
        identificador = articulo.get("id")
        if enlace is None or not enlace.get("href") or not identificador:
            raise SelectorRoto("resultados: tarjeta sin enlace o id")
        ubicacion = articulo.select_one("p.fs16 > span.mr10")
        publicada = articulo.select_one("p.fc_aux")
        tarjetas.append(
            JobCard(
                portal="computrabajo",
                job_id=str(identificador),
                titulo=_texto(enlace),
                empresa=_empresa(articulo),
                url=str(enlace["href"]).split("#")[0],  # fuera el rastreo (#lc=...)
                ubicacion=_texto(ubicacion) or None,
                publicada_texto=_texto(publicada) or None,
            )
        )
    return tarjetas


def _salario_mensual(texto: str) -> int | None:
    """'$ 20,000.00 (Mensual)' -> 20000. Otros periodos no se convierten (se prefiere None)."""
    minusculas = texto.lower()
    if "mensual" not in minusculas or any(p in minusculas for p in PERIODOS_NO_MENSUALES):
        return None
    cifra = re.search(r"\$\s*([\d,]+(?:\.\d+)?)", texto)
    return int(float(cifra.group(1).replace(",", ""))) if cifra else None


def parsear_detalle(html: str, tarjeta: JobCard) -> JobPosting:
    """Completa una tarjeta con el detalle (descripción, salario, modalidad)."""
    sopa = BeautifulSoup(html, "lxml")
    bloque = sopa.select_one("div.description_offer")
    cuerpo = bloque.select_one("[data-testid=offer-description]") if bloque else None
    if bloque is None or cuerpo is None:
        raise SelectorRoto("detalle: no se encontró description_offer / offer-description")

    for salto in cuerpo.find_all("br"):
        salto.replace_with("\n")
    lineas = [" ".join(linea.split()) for linea in cuerpo.get_text().splitlines()]
    descripcion = "\n".join(linea for linea in lineas if linea)

    requisitos = [_texto(li) for li in bloque.select("ul li")]
    if requisitos:
        descripcion += "\n\nRequerimientos:\n" + "\n".join(f"- {r}" for r in requisitos)

    resumen = {
        icono: _texto(parrafo.parent)
        for parrafo in bloque.select("p.dFlex > span.icon")
        for icono in parrafo.get("class", [])
        if icono.startswith("i_")
    }
    modalidad = resumen.get("i_company")
    return JobPosting(
        **tarjeta.model_dump(),
        descripcion=descripcion,
        salario_mxn_mensual=_salario_mensual(resumen.get("i_money", "")),
        modalidad=_slug(modalidad) if modalidad else None,
    )


@registrar
class ComputrabajoSource:
    """Lectura (search/scan). `apply` llega en la Fase 5 y por ahora nunca envía."""

    nombre = "computrabajo"

    def __init__(self, obtener_html: Callable[[str], str]):
        self._obtener_html = obtener_html

    def _leer(self, url: str) -> str:
        try:
            return self._obtener_html(url)
        except SelectorRoto:
            raise
        except Exception as exc:
            raise ErrorDeLectura(f"no se pudo leer {url}: {type(exc).__name__}") from exc

    def search(self, query: Query) -> list[JobCard]:
        tarjetas = parsear_resultados(self._leer(construir_url_busqueda(query)))
        return tarjetas[: query.max_resultados]

    def scan(self, card: JobCard) -> JobPosting:
        return parsear_detalle(self._leer(card.url), card)

    def apply(self, posting: JobPosting, materials: Materials) -> ApplyResult:
        return ApplyResult(enviado=False, motivo="apply no implementado (Fase 5)")
