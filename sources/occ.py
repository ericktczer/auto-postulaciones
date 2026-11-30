"""Adaptador de lectura de OCC Mundial.

Verificado contra HTML real (tests/fixtures/occ):
  - Resultados: `li[data-vacancy-card][data-id]` (título, empresa, sueldo, lugar y antigüedad).
    Las tarjetas no traen enlace: la URL se arma como /empleo/oferta/<id>-<slug-del-título>, el patrón
    que usa el JSON-LD de la propia página.
  - "Ya te postulaste": `.vacancy-card__applied` sin la clase `hidden`.
  - Panel de detalle de la página de resultados: `#jobcard-detail .rich-text`.
  - Modal de nivel de conocimientos previo al envío: `div.modal_skills` (ver `parsear_habilidades`).
Sin verificar: la página independiente de una oferta (scan usa JSON-LD si existe, si no falla claro) y
el parámetro de búsqueda por URL. Si falta algo esencial se lanza `SelectorRoto`.
"""
from __future__ import annotations

import html as htmllib
import re
from collections.abc import Callable

from bs4 import BeautifulSoup

from ai.formularios import Campo
from core.models import ApplyResult, JobCard, JobPosting, Materials, Query
from core.textos import plano
from sources.base import ErrorDeLectura, SelectorRoto, registrar
from sources.jsonld import detalle_desde_json_ld, texto_con_saltos

BASE = "https://www.occ.com.mx"
NIVELES = ("Ninguno", "Básico", "Medio", "Avanzado", "Experto")  # data-rating 0..4


def _slug(texto: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", plano(texto)).strip("-")


def construir_url_busqueda(query: Query) -> str:
    """`/empleos/de-<puesto>/`, como en la URL canónica del portal. La ubicación no se mapea (sin verificar)."""
    return f"{BASE}/empleos/de-{_slug(query.texto)}/"


def _texto(nodo) -> str:
    return " ".join(nodo.get_text(" ", strip=True).split()) if nodo else ""


def _salario_maximo_mensual(texto: str) -> int | None:
    """'$ 25,000 - $ 30,000 Mensual' -> 30000 (la cota superior: no se descarta por el piso del rango)."""
    if "mensual" not in plano(texto):
        return None
    cifras = [int(c.replace(",", "")) for c in re.findall(r"\$\s*([\d,]+)", texto)]
    return max(cifras) if cifras else None


def parsear_resultados(html: str) -> list[JobCard]:
    sopa = BeautifulSoup(html, "lxml")
    tarjetas_html = sopa.select("li[data-vacancy-card]")
    if not tarjetas_html:
        raise SelectorRoto("occ resultados: no se encontró li[data-vacancy-card]")
    tarjetas = []
    for li in tarjetas_html:
        titulo = _texto(li.select_one(".vacancy-card__title"))
        empresa = _texto(li.select_one(".vacancy-card__company-text"))
        identificador = li.get("data-id")
        if not (titulo and empresa and identificador):
            raise SelectorRoto("occ resultados: tarjeta sin título, empresa o id")
        lugar = [_texto(span) for span in li.select(".vacancy-card__location > span")]
        aplicada = li.select_one(".vacancy-card__applied")
        tarjetas.append(
            JobCard(
                portal="occ", job_id=str(identificador), titulo=titulo, empresa=empresa,
                url=f"{BASE}/empleo/oferta/{identificador}-{_slug(titulo)}",
                ubicacion=lugar[0] if lugar else None,
                publicada_texto=lugar[1] if len(lugar) > 1 else None,
                ya_postulada=aplicada is not None and "hidden" not in (aplicada.get("class") or []),
            )
        )
    return tarjetas


def salario_de_tarjetas(html: str) -> dict[str, int | None]:
    """Sueldo (cota superior mensual) por id de oferta, leído de las tarjetas."""
    sopa = BeautifulSoup(html, "lxml")
    return {
        str(li.get("data-id")): _salario_maximo_mensual(_texto(li.select_one(".vacancy-card__salary")))
        for li in sopa.select("li[data-vacancy-card]")
    }


def parsear_detalle(html: str, tarjeta: JobCard, salario: int | None = None) -> JobPosting:
    """Detalle desde el panel de la página de resultados o, si no, desde el JSON-LD de la oferta."""
    sopa = BeautifulSoup(html, "lxml")
    cuerpo = sopa.select_one("#jobcard-detail .rich-text")
    if cuerpo is not None:
        return JobPosting(
            **tarjeta.model_dump(), descripcion=texto_con_saltos(cuerpo), salario_mxn_mensual=salario
        )
    oferta = detalle_desde_json_ld(sopa, tarjeta)
    if oferta is None:
        raise SelectorRoto("occ detalle: sin #jobcard-detail .rich-text ni JobPosting JSON-LD")
    if oferta.salario_mxn_mensual is None:
        oferta.salario_mxn_mensual = salario
    return oferta


def parsear_habilidades(html: str) -> list[Campo]:
    """Modal 'Completa el nivel de conocimientos para postularte': un campo por habilidad.

    Cada habilidad se contesta con uno de Ninguno/Básico/Medio/Avanzado/Experto. El nivel previamente
    seleccionado en la cuenta (`selected`) se ignora: aquí solo se lee la estructura.
    """
    sopa = BeautifulSoup(html, "lxml")
    modal = sopa.select_one("div.modal_skills")
    if modal is None:
        raise SelectorRoto("occ habilidades: no se encontró div.modal_skills")
    campos = []
    for fila in modal.select("[data-skill-item]"):
        nombre = htmllib.unescape(_texto(fila.select_one("p")))  # el portal lo escapa dos veces
        botones = fila.select("button[skill-rating]")
        niveles = tuple(_texto(b) for b in sorted(botones, key=lambda b: int(b["data-rating"])))
        if not nombre or niveles != NIVELES:
            raise SelectorRoto(f"occ habilidades: fila inesperada ({nombre or 'sin nombre'})")
        campos.append(Campo(str(botones[0]["data-id"]), f"Nivel de conocimiento: {nombre}", "nivel", niveles, requerido=True))
    if modal.select_one("button[skills-apply]") is None:
        raise SelectorRoto("occ habilidades: no se encontró button[skills-apply]")
    if not campos:
        raise SelectorRoto("occ habilidades: el modal no trae habilidades")
    return campos


@registrar
class OccSource:
    """Lectura (search/scan). La postulación se delega en el flujo inyectado; sin él, nunca envía."""

    nombre = "occ"

    def __init__(
        self,
        obtener_html: Callable[[str], str],
        postular: Callable[[JobPosting, Materials, bool], ApplyResult] | None = None,
    ):
        self._obtener_html = obtener_html
        self._postular = postular
        self._salarios: dict[str, int | None] = {}  # el sueldo solo viene en las tarjetas de resultados

    def _leer(self, url: str) -> str:
        try:
            return self._obtener_html(url)
        except SelectorRoto:
            raise
        except Exception as exc:
            raise ErrorDeLectura(f"no se pudo leer {url}: {type(exc).__name__}") from exc

    def search(self, query: Query) -> list[JobCard]:
        html = self._leer(construir_url_busqueda(query))
        tarjetas = parsear_resultados(html)
        self._salarios.update(salario_de_tarjetas(html))
        return tarjetas[: query.max_resultados]

    def scan(self, card: JobCard) -> JobPosting:
        return parsear_detalle(self._leer(card.url), card, self._salarios.get(card.job_id))

    def apply(self, posting: JobPosting, materials: Materials, dry_run: bool = True) -> ApplyResult:
        if self._postular is None:
            return ApplyResult(enviado=False, estado="error", motivo="flujo de postulación no configurado")
        return self._postular(posting, materials, dry_run)
