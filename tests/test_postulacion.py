"""Motor de postulación y orquestación con salvaguardas (navegador y portal simulados)."""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta

import pytest

from ai.formularios import Campo
from core.config import Modo, Settings
from core.db import DB
from core.models import ApplyResult, JobCard, JobPosting, Materials, Query
from core.postulacion import SesionEnCurso, SesionUnica, ejecutar_postulaciones
from sources.base import BloqueoDetectado, JobSource, PreguntaSinRespuesta, SelectorRoto, YaPostulada
from sources.computrabajo import ComputrabajoSource
from sources.postulacion import aplicar
from tests.conftest import oferta_de_prueba

OFERTA = oferta_de_prueba()
MATERIALES = Materials(cv_path="/tmp/cv.docx", carta="Carta")
CAMPOS_OK = [
    Campo("email", "Correo electrónico", "texto", requerido=True),
    Campo("cv", "Adjunta tu CV", "archivo", requerido=True),
    Campo("coment", "Comentarios", "texto"),
]
HTML_NORMAL = "<html><body><h1>Postular</h1></body></html>"
SI = lambda resumen: True  # noqa: E731  (autorización humana simulada)


class NavegadorFalso:
    def __init__(self, campos=CAMPOS_OK, html=HTML_NORMAL, confirmacion="¡Postulación enviada!", puede_ensayar=True, postulada=False):
        self._campos, self._html, self._confirmacion = campos, html, confirmacion
        self.puede_ensayar, self._postulada = puede_ensayar, postulada
        self.llenados, self.eventos = {}, []

    def ya_postulada(self):
        return self._postulada

    def abrir(self, oferta):
        self.eventos.append("abrir")

    def html(self):
        return self._html

    def campos(self):
        self.eventos.append("campos")
        return self._campos

    def llenar(self, campo, valor):
        self.llenados[campo.id] = valor

    def captura(self, nombre):
        self.eventos.append(f"captura:{nombre}")
        return f"/capturas/{nombre}.png"

    def enviar(self):
        self.eventos.append("enviar")
        return self._confirmacion


# --- aplicar() ---------------------------------------------------------------
def test_dry_run_llena_hasta_el_final_y_no_envia(perfil):
    nav = NavegadorFalso()
    r = aplicar(OFERTA, MATERIALES, nav, perfil, None, dry_run=True)
    assert r.estado == "dry_run" and r.enviado is False
    assert nav.llenados == {"email": "persona@ejemplo.test", "cv": "/tmp/cv.docx"}  # el opcional sin regla se omite
    assert "enviar" not in nav.eventos and "captura:antes_de_enviar" in nav.eventos
    assert r.captura == "/capturas/antes_de_enviar.png" and "2 de 3" in r.motivo


def test_dry_run_es_el_valor_por_defecto_del_motor(perfil):
    nav = NavegadorFalso()
    assert aplicar(OFERTA, MATERIALES, nav, perfil, None).estado == "dry_run"
    assert "enviar" not in nav.eventos


def test_envio_real_solo_cuenta_si_el_portal_confirma(perfil):
    ok = aplicar(OFERTA, MATERIALES, NavegadorFalso(), perfil, None, dry_run=False, confirmar=SI)
    assert ok.estado == "enviada" and ok.enviado and "Postulación enviada" in ok.motivo
    sin_confirmar = aplicar(OFERTA, MATERIALES, NavegadorFalso(confirmacion="  "), perfil, None, dry_run=False, confirmar=SI)
    assert sin_confirmar.estado == "error" and not sin_confirmar.enviado


def test_bloqueo_al_abrir_se_detiene_con_captura_y_sin_llenar(perfil):
    nav = NavegadorFalso(html="<h1>Verifica que eres humano</h1>")
    with pytest.raises(BloqueoDetectado) as e:
        aplicar(OFERTA, MATERIALES, nav, perfil, None, dry_run=False)
    assert e.value.captura == "/capturas/bloqueo_al_abrir.png"
    assert nav.llenados == {} and "enviar" not in nav.eventos


def test_pregunta_sin_respuesta_pausa_antes_de_llenar_nada(perfil):
    campos = [*CAMPOS_OK, Campo("civil", "Estado civil", "texto", requerido=True)]
    nav = NavegadorFalso(campos=campos)
    with pytest.raises(PreguntaSinRespuesta) as e:
        aplicar(OFERTA, MATERIALES, nav, perfil, None, dry_run=False)
    assert e.value.etiquetas == ["Estado civil"] and nav.llenados == {} and "enviar" not in nav.eventos


def test_casilla_de_privacidad_requerida_impide_el_envio(perfil):
    campos = [*CAMPOS_OK, Campo("p", "Acepto el aviso de privacidad", "checkbox", requerido=True)]
    with pytest.raises(PreguntaSinRespuesta):
        aplicar(OFERTA, MATERIALES, NavegadorFalso(campos=campos), perfil, None, dry_run=False)


def test_bloqueo_tras_enviar_no_se_da_por_exito_silencioso(perfil):
    class Nav(NavegadorFalso):
        def enviar(self):
            self._html = "<p>Demasiadas solicitudes</p>"
            return "ok"

    with pytest.raises(BloqueoDetectado):
        aplicar(OFERTA, MATERIALES, Nav(), perfil, None, dry_run=False, confirmar=SI)


# --- orquestador ----------------------------------------------------------------
class FuenteFalsa:
    def __init__(self, nombre="computrabajo", comportamiento=None):
        self.nombre = nombre
        self.comportamiento = comportamiento or (lambda dry: ApplyResult(enviado=not dry, estado="dry_run" if dry else "enviada", motivo="ok", captura="/c.png"))
        self.llamadas = []

    def search(self, query: Query) -> list[JobCard]:
        return []

    def scan(self, card):
        return JobPosting(**card.model_dump())

    def apply(self, posting, materials, dry_run=True):
        self.llamadas.append((posting.job_id, dry_run, materials.cv_path))
        return self.comportamiento(dry_run)


def preparar(db: DB, cuantas=1, puntaje=90, portal="computrabajo", estado="materiales"):
    for i in range(cuantas):
        db.insertar_job(oferta_de_prueba(job_id=f"J{i}", titulo=f"Analista {i}", empresa=f"Empresa {i}", portal=portal))
    for fila in db.listar_por_estado("nueva"):
        db.actualizar_puntaje(fila["id"], estado, "ok", puntaje, "{}")
        db.guardar_materiales(fila["id"], f"/m/{fila['job_id']}/cv.docx", "carta", "{}")


def ajustes(tmp_path, modo=Modo.DRY_RUN, confirmo=False, **extra) -> Settings:
    base = dict(modo=modo, confirmo_envio_real=confirmo, lock_path=tmp_path / "sesion.lock",
                pausa_entre_postulaciones_s=(1.0, 2.0), limites_diarios={"computrabajo": 10, "occ": 10, "indeed": 10})
    base.update(extra)
    return Settings(**base)


def estados(db):
    return {f["job_id"]: f["estado"] for f in db.listar("jobs")}


def test_scan_only_no_postula(tmp_path):
    db, fuente = DB(":memory:"), FuenteFalsa()
    preparar(db)
    r = ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path, Modo.SCAN_ONLY), lambda s: None)
    assert fuente.llamadas == [] and r.ensayadas == 0


def test_dry_run_ensaya_registra_y_no_envia(tmp_path):
    db, fuente = DB(":memory:"), FuenteFalsa()
    preparar(db, cuantas=2, puntaje=10)  # en dry_run el umbral no aplica: se ensaya todo
    r = ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path), lambda s: None)
    assert r.ensayadas == 2 and r.enviadas == 0
    assert all(dry is True for _, dry, _ in fuente.llamadas)
    assert set(estados(db).values()) == {"dry_run_ok"}
    filas = db.listar("applications")
    assert {f["estado"] for f in filas} == {"dry_run"} and filas[0]["captura"] == "/c.png"
    assert fuente.llamadas[0][2].endswith("cv.docx")  # materiales de la base


def test_auto_sin_confirmacion_se_degrada_a_dry_run(tmp_path):
    db, fuente = DB(":memory:"), FuenteFalsa()
    preparar(db)
    r = ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path, Modo.AUTO, confirmo=False), lambda s: None)
    assert r.forzado_a_dry_run and r.enviadas == 0 and fuente.llamadas[0][1] is True


def test_auto_confirmado_envia_solo_sobre_el_umbral(tmp_path):
    db, fuente = DB(":memory:"), FuenteFalsa()
    preparar(db, cuantas=1, puntaje=90)
    db.insertar_job(oferta_de_prueba(job_id="BAJO", titulo="Otra", empresa="Otra"))
    bajo = db.listar_por_estado("nueva")[0]
    db.actualizar_puntaje(bajo["id"], "materiales", "ok", 70, "{}")
    db.guardar_materiales(bajo["id"], "/m/cv.docx", "c", "{}")
    r = ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path, Modo.AUTO, confirmo=True), lambda s: None)
    assert r.enviadas == 1 and r.omitidas_por_umbral == 1
    assert estados(db) == {"J0": "postulada", "BAJO": "materiales"}
    assert all(dry is False for _, dry, _ in fuente.llamadas)


def test_auto_confirmado_tambien_toma_los_ensayos_previos(tmp_path):
    db, fuente = DB(":memory:"), FuenteFalsa()
    preparar(db, estado="dry_run_ok")
    assert ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path, Modo.AUTO, confirmo=True), lambda s: None).enviadas == 1


def test_limite_diario_incluye_ensayos(tmp_path):
    db, fuente = DB(":memory:"), FuenteFalsa()
    preparar(db, cuantas=3)
    ajuste = ajustes(tmp_path, limites_diarios={"computrabajo": 2})
    r = ejecutar_postulaciones(db, {"computrabajo": fuente}, ajuste, lambda s: None)
    assert r.ensayadas == 2 and r.omitidas_por_limite == 1 and len(fuente.llamadas) == 2
    again = ejecutar_postulaciones(db, {"computrabajo": fuente}, ajuste, lambda s: None)
    assert again.ensayadas == 0 and len(fuente.llamadas) == 2  # ya no hay cupo hoy


def test_pausa_aleatoria_entre_postulaciones_pero_no_antes_de_la_primera(tmp_path):
    db, pausas = DB(":memory:"), []
    preparar(db, cuantas=3)
    ejecutar_postulaciones(db, {"computrabajo": FuenteFalsa()}, ajustes(tmp_path), pausas.append)
    assert len(pausas) == 2 and all(1.0 <= p <= 2.0 for p in pausas)


def test_bloqueo_detiene_el_portal_alerta_y_no_se_reintenta(tmp_path):
    db = DB(":memory:")
    preparar(db, cuantas=3)

    def bloquear(dry):
        raise BloqueoDetectado("desafío CAPTCHA visible", "/c/bloqueo.png")

    fuente = FuenteFalsa(comportamiento=bloquear)
    r = ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path), lambda s: None)
    assert r.portales_detenidos == ["computrabajo"] and len(fuente.llamadas) == 1  # no sigue con las demás
    alerta = db.listar("alerts")[0]
    assert alerta["tipo"] == "captcha" and alerta["captura"] == "/c/bloqueo.png"
    assert db.listar("applications")[0]["estado"] == "bloqueada"
    # otra corrida: el portal sigue detenido hasta que alguien resuelva la alerta
    r2 = ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path), lambda s: None)
    assert r2.portales_detenidos == ["computrabajo"] and len(fuente.llamadas) == 1


def test_selector_roto_desactiva_el_portal(tmp_path):
    db = DB(":memory:")
    preparar(db, cuantas=2)

    def roto(dry):
        raise SelectorRoto("no se encontró el botón de envío")

    fuente = FuenteFalsa(comportamiento=roto)
    r = ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path), lambda s: None)
    assert r.portales_detenidos == ["computrabajo"] and len(fuente.llamadas) == 1
    assert db.listar("alerts")[0]["tipo"] == "selector_roto" and db.portal_detenido("computrabajo")


def test_pregunta_sin_respuesta_pausa_esa_oferta_y_sigue_con_las_demas(tmp_path):
    db, intento = DB(":memory:"), []
    preparar(db, cuantas=2)

    def comportamiento(dry):
        intento.append(1)
        if len(intento) == 1:
            raise PreguntaSinRespuesta(["Estado civil"], "/c/pregunta.png")
        return ApplyResult(enviado=False, estado="dry_run", motivo="ok")

    r = ejecutar_postulaciones(db, {"computrabajo": FuenteFalsa(comportamiento=comportamiento)}, ajustes(tmp_path), lambda s: None)
    assert r.pausadas == 1 and r.ensayadas == 1 and r.portales_detenidos == []
    assert sorted(estados(db).values()) == ["dry_run_ok", "pausada"]
    alerta = db.listar("alerts")[0]
    assert alerta["tipo"] == "pregunta_sin_respuesta" and "Estado civil" in alerta["mensaje"]
    assert "Persona de Prueba" not in alerta["mensaje"]


def test_envio_real_sin_confirmacion_no_se_reintenta_solo(tmp_path):
    db = DB(":memory:")
    preparar(db)
    fuente = FuenteFalsa(comportamiento=lambda dry: ApplyResult(enviado=False, estado="error", motivo="sin confirmación"))
    ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path, Modo.AUTO, confirmo=True), lambda s: None)
    assert estados(db) == {"J0": "revision"}  # podría haberse enviado: lo revisa una persona
    ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path, Modo.AUTO, confirmo=True), lambda s: None)
    assert len(fuente.llamadas) == 1  # nunca un segundo envío


def test_excepcion_inesperada_en_envio_real_va_a_revision_y_no_filtra_detalles(tmp_path):
    db = DB(":memory:")
    preparar(db)

    def falla(dry):
        raise RuntimeError("detalle interno con token=abc123")

    ejecutar_postulaciones(db, {"computrabajo": FuenteFalsa(comportamiento=falla)}, ajustes(tmp_path, Modo.AUTO, confirmo=True), lambda s: None)
    assert estados(db) == {"J0": "revision"}
    assert "abc123" not in json.dumps(db.listar("applications"))


def test_errores_seguidos_detienen_el_portal(tmp_path):
    db = DB(":memory:")
    preparar(db, cuantas=5)
    fuente = FuenteFalsa(comportamiento=lambda dry: ApplyResult(enviado=False, estado="error", motivo="raro"))
    r = ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path, max_errores_seguidos=3), lambda s: None)
    assert len(fuente.llamadas) == 3 and r.portales_detenidos == ["computrabajo"]
    assert db.listar("alerts")[0]["tipo"] == "errores_seguidos"


def test_solo_se_procesan_los_portales_automaticos_con_fuente(tmp_path):
    db, ct, li = DB(":memory:"), FuenteFalsa(), FuenteFalsa("linkedin")
    preparar(db, portal="linkedin")
    ejecutar_postulaciones(db, {"computrabajo": ct, "linkedin": li}, ajustes(tmp_path), lambda s: None)
    assert ct.llamadas == [] and li.llamadas == []  # LinkedIn va por cola de aprobación (Fase 6)


# --- sesión única -----------------------------------------------------------------
def test_una_sola_sesion_a_la_vez(tmp_path):
    ruta = tmp_path / "sesion.lock"
    with SesionUnica(ruta):
        with pytest.raises(SesionEnCurso):
            with SesionUnica(ruta):
                pass
    with SesionUnica(ruta):  # se libera al terminar
        pass
    assert not ruta.exists()


def test_la_sesion_se_libera_aunque_haya_error_y_un_candado_viejo_se_reemplaza(tmp_path):
    ruta = tmp_path / "sesion.lock"
    with pytest.raises(RuntimeError):
        with SesionUnica(ruta):
            raise RuntimeError
    ruta.write_text("")
    viejo = (datetime.now() - timedelta(hours=3)).timestamp()
    os.utime(ruta, (viejo, viejo))
    with SesionUnica(ruta):
        pass


def test_una_sesion_activa_bloquea_la_corrida(tmp_path):
    db = DB(":memory:")
    preparar(db)
    ajuste = ajustes(tmp_path)
    with SesionUnica(ajuste.lock_path):
        with pytest.raises(SesionEnCurso):
            ejecutar_postulaciones(db, {"computrabajo": FuenteFalsa()}, ajuste, lambda s: None)


# --- fuente Computrabajo + imports ------------------------------------------------
def test_computrabajo_sin_flujo_configurado_nunca_envia():
    r = ComputrabajoSource(lambda url: "").apply(OFERTA, MATERIALES, dry_run=False)
    assert r.enviado is False and r.estado == "error"


def test_computrabajo_delega_en_el_flujo_inyectado():
    vistos = []
    fuente = ComputrabajoSource(lambda url: "", postular=lambda o, m, d: vistos.append(d) or ApplyResult(enviado=False, estado="dry_run", motivo="ok"))
    assert fuente.apply(OFERTA, MATERIALES).estado == "dry_run" and vistos == [True]  # dry_run por defecto
    assert isinstance(fuente, JobSource)


def test_importar_el_sistema_no_carga_selenium_ni_abre_navegador():
    codigo = (
        "import sys, core.postulacion, browser.driver, browser.bloqueos, sources.postulacion, ai.formularios;"
        "assert 'selenium' not in sys.modules, 'selenium se importó al cargar los módulos'"
    )
    r = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# --- confirmación humana, ensayo limitado y "ya postulada" -----------------------------
def test_sin_confirmacion_humana_no_hay_envio_real(perfil):
    nav = NavegadorFalso()
    r = aplicar(OFERTA, MATERIALES, nav, perfil, None, dry_run=False)  # sin `confirmar`
    assert r.estado == "omitida" and "enviar" not in nav.eventos
    nav2 = NavegadorFalso()
    assert aplicar(OFERTA, MATERIALES, nav2, perfil, None, dry_run=False, confirmar=lambda r: False).estado == "omitida"
    assert "enviar" not in nav2.eventos


def test_la_persona_ve_las_respuestas_antes_de_autorizar(perfil):
    vistos = []
    aplicar(OFERTA, MATERIALES, NavegadorFalso(), perfil, None, dry_run=False, confirmar=lambda r: vistos.append(r) or True)
    assert vistos[0].respuestas["Correo electrónico"] == "persona@ejemplo.test"
    assert vistos[0].titulo == OFERTA.titulo and vistos[0].envia_al_pulsar is False


def test_portal_que_envia_al_pulsar_el_dry_run_no_pulsa_nada(perfil):
    nav = NavegadorFalso(puede_ensayar=False)
    r = aplicar(OFERTA, MATERIALES, nav, perfil, None, dry_run=True)
    assert r.estado == "dry_run" and "ensayo limitado" in r.motivo
    assert "campos" not in nav.eventos and "enviar" not in nav.eventos and nav.llenados == {}


def test_portal_que_envia_al_pulsar_pide_autorizacion_antes_de_pulsar(perfil):
    nav, vistos = NavegadorFalso(puede_ensayar=False), []
    r = aplicar(OFERTA, MATERIALES, nav, perfil, None, dry_run=False, confirmar=lambda res: vistos.append(res) or False)
    assert r.estado == "omitida" and "campos" not in nav.eventos  # nunca se pulsó
    assert vistos[0].envia_al_pulsar is True
    ok = aplicar(OFERTA, MATERIALES, NavegadorFalso(puede_ensayar=False), perfil, None, dry_run=False, confirmar=SI)
    assert ok.estado == "enviada"


def test_oferta_ya_postulada_en_la_cuenta_no_se_toca(perfil):
    nav = NavegadorFalso(postulada=True)
    with pytest.raises(YaPostulada):
        aplicar(OFERTA, MATERIALES, nav, perfil, None, dry_run=False, confirmar=SI)
    assert "campos" not in nav.eventos and "enviar" not in nav.eventos


def test_orquestador_marca_ya_postulada_y_no_la_reintenta(tmp_path):
    db = DB(":memory:")
    preparar(db)

    def ya(dry):
        raise YaPostulada("ya")

    fuente = FuenteFalsa(comportamiento=ya)
    r = ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path), lambda s: None)
    assert r.ya_postuladas == 1 and estados(db) == {"J0": "ya_postulada"}
    ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path), lambda s: None)
    assert len(fuente.llamadas) == 1


def test_orquestador_cuenta_las_omitidas_por_la_persona(tmp_path):
    db = DB(":memory:")
    preparar(db)
    fuente = FuenteFalsa(comportamiento=lambda dry: ApplyResult(enviado=False, estado="omitida", motivo="rechazado"))
    r = ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path, Modo.AUTO, confirmo=True), lambda s: None)
    assert r.omitidas_por_persona == 1 and r.errores == 0 and estados(db) == {"J0": "materiales"}  # sigue disponible


def test_solo_limita_la_corrida_a_las_ofertas_indicadas(tmp_path):
    db, fuente = DB(":memory:"), FuenteFalsa()
    preparar(db, cuantas=3)
    ejecutar_postulaciones(db, {"computrabajo": fuente}, ajustes(tmp_path), lambda s: None, solo={"J1"})
    assert [j for j, _, _ in fuente.llamadas] == ["J1"]
