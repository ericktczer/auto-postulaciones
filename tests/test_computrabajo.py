"""Fase 2: lectura de Computrabajo MX contra HTML real saneado (sin red ni navegador)."""
from pathlib import Path

import pytest

from core.db import DB
from core.models import JobCard, JobPosting, Materials, Query
from core.pipeline import ejecutar_scan_only
from sources.base import ErrorDeLectura, JobSource, SelectorRoto
from sources.computrabajo import (
    ComputrabajoSource,
    construir_url_busqueda,
    parsear_detalle,
    parsear_resultados,
)

FIXTURES = Path(__file__).parent / "fixtures" / "computrabajo"
ID_DETALLE = "88B4B62DB7E216FC61373E686DCF3405"


@pytest.fixture(scope="module")
def html_resultados() -> str:
    return (FIXTURES / "resultados.html").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def html_detalle() -> str:
    return (FIXTURES / "detalle_88B4B62D.html").read_text(encoding="utf-8")


def fuente_con_fixtures(html_resultados, html_detalle) -> ComputrabajoSource:
    def obtener(url: str) -> str:
        if "trabajo-de-analista-de-datos" in url and "oferta" not in url:
            return html_resultados
        if ID_DETALLE in url:
            return html_detalle
        raise OSError("sin fixture para esta URL")

    return ComputrabajoSource(obtener)


# --- búsqueda -------------------------------------------------------------
def test_url_de_busqueda_coincide_con_la_canonica_del_portal():
    q = Query(texto="Analista de datos", ubicacion="Ciudad de México, CDMX")
    assert construir_url_busqueda(q) == (
        "https://mx.computrabajo.com/trabajo-de-analista-de-datos-en-ciudad-de-mexico"
    )
    assert construir_url_busqueda(Query(texto="Ingeniero Sr.")).endswith("trabajo-de-ingeniero-sr")


def test_parsea_las_20_tarjetas(html_resultados):
    tarjetas = parsear_resultados(html_resultados)
    assert len(tarjetas) == 20
    assert len({t.job_id for t in tarjetas}) == 20
    assert all(len(t.job_id) == 32 for t in tarjetas)
    assert all(t.url.startswith("https://mx.computrabajo.com/ofertas-de-trabajo/") for t in tarjetas)
    assert all("#" not in t.url for t in tarjetas)  # sin rastreo
    assert all(t.ubicacion and t.publicada_texto for t in tarjetas)


def test_primera_tarjeta_exacta(html_resultados):
    t = parsear_resultados(html_resultados)[0]
    assert t.titulo == "Analista de Base de Datos IA"
    assert t.empresa == "Importante empresa del sector"
    assert t.ubicacion == "Miguel Hidalgo, Ciudad de México DF"
    assert t.publicada_texto == "Hace 1 hora"
    assert t.job_id == "B22B91142C9C939561373E686DCF3405"


def test_empresa_con_enlace_y_calificacion_no_incluye_la_estrella(html_resultados):
    por_titulo = {t.job_id: t for t in parsear_resultados(html_resultados)}
    ntt = next(t for t in por_titulo.values() if "NTT" in t.empresa)
    assert ntt.empresa == "NTT Data México"


def test_max_resultados_se_respeta(html_resultados, html_detalle):
    fuente = fuente_con_fixtures(html_resultados, html_detalle)
    assert len(fuente.search(Query(texto="analista de datos", max_resultados=5))) == 5


# --- detalle --------------------------------------------------------------
def test_detalle_extrae_campos(html_resultados, html_detalle):
    tarjeta = next(t for t in parsear_resultados(html_resultados) if t.job_id == ID_DETALLE)
    oferta = parsear_detalle(html_detalle, tarjeta)
    assert oferta.titulo == "Analista Sistemas Base de Datos"
    assert oferta.salario_mxn_mensual == 20000
    assert oferta.modalidad == "presencial"
    assert "Gestionar y mantener la base de datos central." in oferta.descripcion
    assert "Educación mínima: Educación superior - Licenciatura" in oferta.descripcion
    assert oferta.externa is False


def test_detalle_no_incluye_botones_ni_ruido(html_resultados, html_detalle):
    tarjeta = parsear_resultados(html_resultados)[0]
    descripcion = parsear_detalle(html_detalle, tarjeta).descripcion
    assert "Postularme" not in descripcion and "Denunciar" not in descripcion


# --- selectores rotos -----------------------------------------------------
def test_html_de_otra_estructura_lanza_selector_roto():
    with pytest.raises(SelectorRoto):
        parsear_resultados("<html><body><p>Cambiamos todo</p></body></html>")
    tarjeta = JobCard(portal="computrabajo", job_id="x", titulo="t", empresa="e", url="u")
    with pytest.raises(SelectorRoto):
        parsear_detalle("<html><body></body></html>", tarjeta)


def test_contenedor_vacio_es_lista_vacia_no_error():
    assert parsear_resultados('<div class="box_grid"></div>') == []


def test_tarjeta_sin_enlace_es_selector_roto():
    with pytest.raises(SelectorRoto):
        parsear_resultados('<div class="box_grid"><article class="box_offer" id="a"></article></div>')


# --- fuente y seguridad ---------------------------------------------------
def test_cumple_protocolo_y_apply_nunca_envia(html_resultados, html_detalle):
    fuente = fuente_con_fixtures(html_resultados, html_detalle)
    assert isinstance(fuente, JobSource)
    tarjeta = fuente.search(Query(texto="analista de datos"))[0]
    oferta = JobPosting(**tarjeta.model_dump())
    resultado = fuente.apply(oferta, Materials())
    assert resultado.enviado is False


def test_error_de_red_se_convierte_en_error_de_lectura():
    def falla(url: str) -> str:
        raise TimeoutError("lento")

    with pytest.raises(ErrorDeLectura):
        ComputrabajoSource(falla).search(Query(texto="x"))


# --- scan_only de punta a punta -------------------------------------------
def test_scan_only_produce_la_tabla_correcta(html_resultados, html_detalle):
    db = DB(":memory:")
    fuente = fuente_con_fixtures(html_resultados, html_detalle)
    resumen = ejecutar_scan_only(fuente, Query(texto="analista de datos"), db)
    assert resumen.encontradas == 20
    assert resumen.nuevas == 1 and resumen.errores == 19  # solo hay fixture de 1 detalle
    assert resumen.portal_detenido is False
    filas = db.listar("jobs")
    assert len(filas) == 1
    fila = filas[0]
    assert fila["portal"] == "computrabajo" and fila["job_id"] == ID_DETALLE
    assert fila["titulo"] == "Analista Sistemas Base de Datos"
    assert fila["salario_mxn_mensual"] == 20000 and fila["modalidad"] == "presencial"
    assert fila["estado"] == "nueva" and "base de datos central" in fila["descripcion"]
    assert db.listar("applications") == []  # scan_only nunca postula


def test_segunda_corrida_no_duplica(html_resultados, html_detalle):
    db = DB(":memory:")
    fuente = fuente_con_fixtures(html_resultados, html_detalle)
    ejecutar_scan_only(fuente, Query(texto="analista de datos"), db)
    otra = ejecutar_scan_only(fuente, Query(texto="analista de datos"), db)
    assert otra.nuevas == 0 and otra.duplicadas == 1
    assert len(db.listar("jobs")) == 1


def test_selector_roto_detiene_el_portal_y_crea_alerta():
    db = DB(":memory:")
    fuente = ComputrabajoSource(lambda url: "<html><body>captcha o cambio de DOM</body></html>")
    resumen = ejecutar_scan_only(fuente, Query(texto="x"), db)
    assert resumen.portal_detenido is True and resumen.nuevas == 0
    alerta = db.listar("alerts")[0]
    assert alerta["tipo"] == "selector_roto" and alerta["portal"] == "computrabajo"
