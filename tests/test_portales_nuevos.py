"""Preguntas de selección de Computrabajo, lectura de OCC y reglas de formularios endurecidas."""
import json
from pathlib import Path

import pytest

from ai.formularios import Campo, planificar, responder
from core.db import DB
from core.models import JobCard, Materials, Query
from core.pipeline import ejecutar_scan_only, ejecutar_scoring
from scoring.scorer import Scorer
from sources.base import ErrorDeLectura, JobSource, SelectorRoto
from sources.computrabajo import parsear_resultados as parsear_resultados_ct
from sources.computrabajo_kq import parsear_preguntas
from sources.occ import (
    OccSource,
    construir_url_busqueda,
    parsear_detalle,
    parsear_habilidades,
    parsear_resultados,
    salario_de_tarjetas,
)
from tests.conftest import AHORA, ModeloFalso, respuesta_json

FIXTURES = Path(__file__).parent / "fixtures"
MATERIALES = Materials(cv_path="/tmp/cv.docx", carta="Carta")


def leer(ruta: str) -> str:
    return (FIXTURES / ruta).read_text(encoding="utf-8")


def modelo_responde(valor, confianza=0.95, motivo="perfil") -> ModeloFalso:
    return ModeloFalso(json.dumps({"valor": valor, "confianza": confianza, "motivo": motivo}))


# === Computrabajo: preguntas de selección ================================================
def test_kq_lee_las_seis_preguntas_reales_en_orden():
    preguntas = parsear_preguntas(leer("computrabajo/preguntas_kq.html"))
    assert [p.paso for p in preguntas] == [1, 2, 3, 4, 5, 6]
    assert [p.tipo for p in preguntas] == ["radio", "radio", "radio", "texto", "texto", "radio"]
    primera = preguntas[0]
    assert "experiencia en análisis y migración" in primera.texto and len(primera.opciones) == 3
    assert preguntas[5].opciones[0].texto == "CDMX"


def test_kq_nunca_expone_el_score_de_las_opciones():
    preguntas = parsear_preguntas(leer("computrabajo/preguntas_kq.html"))
    assert not any(hasattr(o, "score") for p in preguntas for o in p.opciones)
    assert "score" not in repr(preguntas)


def test_kq_convierte_a_campos_y_recupera_el_value_de_la_opcion():
    preguntas = parsear_preguntas(leer("computrabajo/preguntas_kq.html"))
    campo = preguntas[5].a_campo()
    assert (campo.tipo, campo.requerido, campo.opciones[0]) == ("radio", True, "CDMX")
    assert preguntas[5].valor_de("CDMX") == "35971952"
    assert preguntas[3].a_campo().tipo == "textarea"


def test_kq_estructura_rota_es_selector_roto():
    for html in ("<p>nada</p>", "<form form-apply-kq></form>",
                 '<form form-apply-kq><div data-div-kq-id="1" data-step="1"><label data-kq-question-text="¿Q?"></label></div></form>',
                 '<form form-apply-kq><div data-div-kq-id="1" data-kq-radio data-step="1"><label data-kq-question-text="¿Q?"></label></div></form>'):
        with pytest.raises(SelectorRoto):
            parsear_preguntas(html)


def test_kq_pretension_economica_se_responde_por_regla_y_dato_sensible_o_desconocido_pausa(perfil):
    campos = [p.a_campo() for p in parsear_preguntas(leer("computrabajo/preguntas_kq.html"))]
    plan = planificar(campos, perfil, MATERIALES, None)  # sin modelo: solo las reglas
    pretension = next(c for c in campos if "pretensi" in c.etiqueta)
    assert plan.respuestas[pretension.id].valor == "15000" and plan.respuestas[pretension.id].origen == "regla"
    assert len(plan.pendientes) == 5  # el resto exige al modelo o a una persona


def test_cards_de_computrabajo_marcan_ya_postulada_cuando_el_portal_lo_muestra():
    html = leer("computrabajo/resultados.html")
    assert not any(t.ya_postulada for t in parsear_resultados_ct(html))
    visible = html.replace('applied-offer-tag="" class="tag postulated hide"', 'applied-offer-tag="" class="tag postulated"', 1)
    visible = visible if visible != html else html.replace("tag postulated hide", "tag postulated", 1)
    assert sum(t.ya_postulada for t in parsear_resultados_ct(visible)) == 1


# === OCC =====================================================================================
def test_occ_url_de_busqueda():
    assert construir_url_busqueda(Query(texto="Data Scientist, SQL")) == "https://www.occ.com.mx/empleos/de-data-scientist-sql/"


def test_occ_lee_las_20_tarjetas_reales():
    tarjetas = parsear_resultados(leer("occ/resultados.html"))
    assert len(tarjetas) == 20 and len({t.job_id for t in tarjetas}) == 20
    assert all(t.portal == "occ" and t.ubicacion and t.publicada_texto for t in tarjetas)
    tercera = tarjetas[2]
    assert tercera.titulo == "Data Scientist | Python, SQL & Anomaly Detection"
    assert tercera.url == "https://www.occ.com.mx/empleo/oferta/21424370-data-scientist-python-sql-anomaly-detection"
    assert tercera.ubicacion == "Benito Juárez, Ciudad de México" and tercera.publicada_texto == "Hace 3 días"


def test_occ_sueldo_es_la_cota_superior_mensual():
    sueldos = salario_de_tarjetas(leer("occ/resultados.html"))
    assert sueldos["21440729"] == 30000 and sueldos["21413428"] == 70000  # "$ 25,000 - $ 30,000 Mensual"
    assert sueldos["21416217"] is None  # "Sueldo no mostrado por la empresa"


def test_occ_ya_te_postulaste_se_detecta_cuando_es_visible():
    html = leer("occ/resultados.html")
    assert not any(t.ya_postulada for t in parsear_resultados(html))  # el fixture las neutraliza
    visible = html.replace('class="vacancy-card__applied hidden"', 'class="vacancy-card__applied"', 1)
    assert sum(t.ya_postulada for t in parsear_resultados(visible)) == 1


def test_occ_detalle_desde_el_panel():
    html = leer("occ/resultados.html")
    tarjeta = parsear_resultados(html)[2]
    oferta = parsear_detalle(html, tarjeta, salario=None)
    assert "Advanced proficiency in Python and SQL" in oferta.descripcion and "Advanced English" in oferta.descripcion
    assert "Postularme" not in oferta.descripcion


def test_occ_estructura_rota_es_selector_roto():
    with pytest.raises(SelectorRoto):
        parsear_resultados("<html><body>otra cosa</body></html>")
    with pytest.raises(SelectorRoto):
        parsear_detalle("<html></html>", JobCard(portal="occ", job_id="1", titulo="t", empresa="e", url="u"))


def test_occ_modal_de_habilidades_real():
    campos = parsear_habilidades(leer("occ/modal_habilidades.html"))
    assert [c.etiqueta for c in campos] == [
        "Nivel de conocimiento: Applied Statistics & Anomaly Detection",  # sin &amp; doble
        "Nivel de conocimiento: Production Monitoring",
        "Nivel de conocimiento: Advanced Python and SQL",
        "Nivel de conocimiento: ETL/ELT & Data Pipelines",
    ]
    assert all(c.tipo == "nivel" and c.requerido and c.opciones[0] == "Ninguno" and c.opciones[-1] == "Experto" for c in campos)
    assert 'selected="selected"' not in leer("occ/modal_habilidades.html")  # no se guarda tu autoevaluación previa


def test_occ_modal_alterado_es_selector_roto():
    html = leer("occ/modal_habilidades.html")
    with pytest.raises(SelectorRoto):
        parsear_habilidades(html.replace("skills-apply", "otro"))
    with pytest.raises(SelectorRoto):
        parsear_habilidades(html.replace("Experto", "Maestro"))


def test_occ_fuente_search_scan_y_sin_flujo_nunca_envia():
    html = leer("occ/resultados.html")
    fuente = OccSource(lambda url: html)
    assert isinstance(fuente, JobSource)
    tarjetas = fuente.search(Query(texto="data scientist", max_resultados=5))
    assert len(tarjetas) == 5
    tercera = parsear_resultados(html)[2]
    assert "Python and SQL" in fuente.scan(tercera).descripcion
    assert fuente.apply(fuente.scan(tercera), MATERIALES, dry_run=False).enviado is False

    def cae(url):
        raise TimeoutError

    with pytest.raises(ErrorDeLectura):
        OccSource(cae).search(Query(texto="x"))


def test_occ_scan_only_de_punta_a_punta_con_el_sueldo_de_la_tarjeta():
    html = leer("occ/resultados.html")
    db = DB(":memory:")
    resumen = ejecutar_scan_only(OccSource(lambda url: html), Query(texto="data scientist"), db)
    assert resumen.encontradas == 20 and resumen.nuevas == 20  # cada scan lee el panel de la fixture
    por_id = {f["job_id"]: f for f in db.listar("jobs")}
    assert por_id["21440729"]["salario_mxn_mensual"] == 30000
    assert por_id["21416217"]["salario_mxn_mensual"] is None


def test_una_oferta_ya_postulada_entra_marcada_y_no_se_puntua(perfil):
    html = leer("occ/resultados.html").replace('class="vacancy-card__applied hidden"', 'class="vacancy-card__applied"', 1)
    db = DB(":memory:")
    ejecutar_scan_only(OccSource(lambda url: html), Query(texto="data scientist"), db)
    estados = [f["estado"] for f in db.listar("jobs")]
    assert estados.count("ya_postulada") == 1
    modelo = ModeloFalso(respuesta_json())
    ejecutar_scoring(db, perfil, Scorer(modelo), ahora=AHORA)
    assert not any(f["estado"] == "ya_postulada" and f["puntaje"] for f in db.listar("jobs"))


# === Reglas de formularios endurecidas ====================================================
NIVEL = Campo("h", "Nivel de conocimiento: Advanced Python and SQL", "nivel", ("Ninguno", "Básico", "Medio", "Avanzado", "Experto"), True)


def test_nunca_se_declara_el_nivel_maximo_automaticamente(perfil):
    r = responder(NIVEL, perfil, MATERIALES, modelo_responde("Experto", 0.99))
    assert r.valor is None and r.origen == "pausa" and "nivel máximo" in r.motivo


def test_nivel_no_maximo_con_alta_confianza_se_acepta(perfil):
    r = responder(NIVEL, perfil, MATERIALES, modelo_responde("Medio", 0.95))
    assert (r.valor, r.origen) == ("Medio", "modelo")


def test_las_afirmaciones_con_opciones_exigen_mas_confianza_que_el_texto(perfil):
    opcion = Campo("q", "¿Cuántos años usando ETL?", "radio", ("Menos de 3 años", "3 años o más"), True)
    assert responder(opcion, perfil, MATERIALES, modelo_responde("3 años o más", 0.8)).origen == "pausa"  # 0.8 < 0.9
    assert responder(opcion, perfil, MATERIALES, modelo_responde("3 años o más", 0.95)).origen == "modelo"
    texto = Campo("t", "Cuéntanos sobre tu experiencia", "textarea", (), True)
    assert responder(texto, perfil, MATERIALES, modelo_responde("Trabajo con Python y SQL.", 0.8)).origen == "modelo"


def test_texto_libre_con_cifras_o_herramientas_ajenas_al_perfil_pausa(perfil):
    texto = Campo("t", "¿Cómo se ajusta tu experiencia?", "textarea", (), True)
    inventa = modelo_responde("Tengo 8 años usando Informatica PowerCenter y DataStage.", 0.95)
    r = responder(texto, perfil, MATERIALES, inventa)
    assert r.valor is None and r.origen == "pausa" and "no respaldada" in r.motivo
    honesta = modelo_responde("Trabajo con Python y SQL en Empresa Demo.", 0.95)
    assert responder(texto, perfil, MATERIALES, honesta).origen == "modelo"


def test_el_modelo_recibe_la_instruccion_de_no_inflar_niveles(perfil):
    modelo = modelo_responde("Medio", 0.95)
    responder(NIVEL, perfil, MATERIALES, modelo)
    assert "MÁS BAJO" in modelo.llamadas[0]["sistema"][0].texto
