"""Gates deterministas: se prueban sin red ni modelo."""
from datetime import datetime, timedelta

from scoring.gates import dias_de_antiguedad, evaluar_gates
from tests.conftest import AHORA, oferta_de_prueba


def evaluar(perfil, **cambios):
    return evaluar_gates(perfil, oferta_de_prueba(**cambios), ahora=AHORA)


def test_oferta_normal_pasa_sin_fallos(perfil):
    r = evaluar(perfil)
    assert r.pasa and r.fallos == [] and r.avisos == []


def test_salario_bajo_el_minimo_falla(perfil):
    r = evaluar(perfil, salario_mxn_mensual=13000)
    assert not r.pasa and "13,000" in r.fallos[0] and "15,000" in r.fallos[0]


def test_salario_igual_al_minimo_pasa_y_sin_salario_solo_es_nota(perfil):
    assert evaluar(perfil, salario_mxn_mensual=15000).pasa
    r = evaluar(perfil, salario_mxn_mensual=None)
    assert r.pasa and "salario no publicado" in r.notas and r.avisos == []


def test_deal_breaker_sin_importar_acentos_ni_mayusculas(perfil):
    r = evaluar(perfil, descripcion="Puesto de VENTAS TELEFONICAS en call center")
    assert not r.pasa and "deal-breaker: ventas telefónicas" in r.fallos


def test_modalidad_no_aceptada_falla(perfil):
    perfil.modalidad = [m for m in perfil.modalidad if m.value == "remoto"]
    assert not evaluar(perfil, modalidad="presencial").pasa
    assert evaluar(perfil, modalidad="presencial y remoto").pasa  # basta una aceptada


def test_ubicacion_distinta_es_aviso_no_fallo(perfil):
    r = evaluar(perfil, ubicacion="Monterrey, Nuevo León", modalidad="presencial")
    assert r.pasa and any("ubicación fuera de" in a for a in r.avisos)
    assert evaluar(perfil, ubicacion="Monterrey, Nuevo León", modalidad="remoto").avisos == []


def test_perfil_que_empieza_por_la_alcaldia_acepta_otras_alcaldias_de_la_ciudad(perfil):
    perfil.ubicacion = "Iztacalco, Ciudad de México"
    assert evaluar(perfil, ubicacion="Tlalpan, Ciudad de México DF", modalidad="presencial").avisos == []
    assert evaluar(perfil, ubicacion="Iztacalco, Ciudad de México DF").avisos == []
    assert evaluar(perfil, ubicacion="Zapopan, Jalisco", modalidad="presencial").avisos != []


def test_sin_autorizacion_laboral_falla_todo(perfil):
    perfil.autorizacion_laboral_mexico = False
    assert not evaluar(perfil).pasa


def test_ciudadania_extranjera_falla_y_visa_solo_avisa(perfil):
    assert not evaluar(perfil, descripcion="Requisito: US citizen con security clearance").pasa
    r = evaluar(perfil, descripcion="Deseable visa americana vigente para viajar")
    assert r.pasa and any("visa" in a for a in r.avisos)


def test_ingles_requerido_mucho_mayor_falla(perfil):
    perfil.idiomas.ingles = "A2"
    assert not evaluar(perfil, descripcion="Inglés avanzado (C1) indispensable").pasa


def test_ingles_un_nivel_mayor_avisa_y_suficiente_pasa(perfil):  # perfil B2
    r = evaluar(perfil, descripcion="Requiere inglés avanzado")
    assert r.pasa and any("inglés" in a for a in r.avisos)
    assert evaluar(perfil, descripcion="Inglés B2 deseable").avisos == []
    assert evaluar(perfil, descripcion="Sin idiomas requeridos").avisos == []


def test_nivel_de_ingles_irreconocible_avisa(perfil):
    perfil.idiomas.ingles = "me defiendo"
    r = evaluar(perfil, descripcion="Se requiere inglés intermedio")
    assert any("no es reconocible" in a for a in r.avisos)


def test_antiguedad_desde_texto_y_desde_fecha():
    assert dias_de_antiguedad("Hace 1 hora", None, AHORA) == 0
    assert dias_de_antiguedad("Ayer", None, AHORA) == 1
    assert dias_de_antiguedad("Hace 2 días", None, AHORA) == 2
    assert dias_de_antiguedad("Hace 3 semanas", None, AHORA) == 21
    assert dias_de_antiguedad("Hace 30+ días", None, AHORA) == 30
    assert dias_de_antiguedad("rara", None, AHORA) is None
    assert dias_de_antiguedad("Hace 1 hora", AHORA - timedelta(days=10), AHORA) == 10  # la fecha manda


def test_oferta_vieja_falla(perfil):
    assert not evaluar(perfil, publicada_texto="Hace 2 meses").pasa
    assert not evaluar(perfil, publicada=datetime(2026, 9, 1)).pasa
    assert evaluar(perfil, publicada_texto="Hace 30 días").pasa


def test_todas_las_razones_se_reportan_juntas(perfil):
    r = evaluar(perfil, salario_mxn_mensual=1000, descripcion="ventas telefónicas", publicada_texto="Hace 3 meses")
    assert len(r.fallos) == 3
