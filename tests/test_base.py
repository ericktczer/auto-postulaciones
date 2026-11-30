"""Pruebas de la Fase 1: config, perfil, SQLite, interfaz JobSource y panel."""
import re
import subprocess
import sys

import pytest

from app.server import crear_app
from core.config import Modo, Settings, cargar_settings
from core.db import DB
from core.models import ApplyResult, JobCard, JobPosting, Materials, Query
from core.profile import PerfilInvalido, parsear_perfil
from sources.base import JobSource, adaptadores, registrar

PERFIL_VALIDO = """
nombre: Persona de Prueba
ubicacion: Ciudad de México, CDMX
modalidad: [remoto, hibrido]
roles_objetivo: [Analista de datos]
anios_experiencia: 3
nivel: semi
habilidades: [Python, SQL]
educacion: [Licenciatura en Economía]
idiomas: {espanol: nativo, ingles: B2}
salario_minimo_mxn_mensual: 25000
deal_breakers: [ventas telefónicas]
autorizacion_laboral_mexico: si
cv_maestro: perfil/cv_maestro.pdf
"""


def tarjeta(**cambios) -> JobCard:
    datos = dict(portal="computrabajo", job_id="A1", titulo="Analista de Datos",
                 empresa="Acme", url="https://ejemplo.mx/A1")
    datos.update(cambios)
    return JobCard(**datos)


# --- config ---------------------------------------------------------------
def test_config_por_defecto_es_dry_run():
    assert cargar_settings({}).modo is Modo.DRY_RUN


def test_config_lee_entorno_y_no_expone_clave():
    s = cargar_settings({"POSTULA_MODO": "scan_only", "POSTULA_UMBRAL": "80"})
    assert s.modo is Modo.SCAN_ONLY and s.umbral_auto == 80
    assert "key" not in repr(s).lower()


def test_modo_invalido_falla():
    with pytest.raises(ValueError):
        cargar_settings({"POSTULA_MODO": "yolo"})


# --- perfil ---------------------------------------------------------------
def test_perfil_valido():
    p = parsear_perfil(PERFIL_VALIDO)
    assert p.autorizacion_laboral_mexico is True
    assert p.salario_minimo_mxn_mensual == 25000


def test_perfil_acepta_no_de_yaml():
    p = parsear_perfil(PERFIL_VALIDO.replace("autorizacion_laboral_mexico: si",
                                             "autorizacion_laboral_mexico: no"))
    assert p.autorizacion_laboral_mexico is False


def test_perfil_plantilla_sin_rellenar_falla():
    with pytest.raises(PerfilInvalido):
        parsear_perfil(PERFIL_VALIDO.replace("Persona de Prueba", "<>"))


def test_perfil_campo_faltante_falla_y_extras_se_conservan():
    with pytest.raises(PerfilInvalido) as e:
        parsear_perfil(PERFIL_VALIDO.replace("nivel: semi\n", ""))
    assert any("nivel" in m for m in e.value.errores)
    extra = parsear_perfil(PERFIL_VALIDO + "proyectos: [uno]\n")
    assert extra.model_extra["proyectos"] == ["uno"]


def test_habilidades_pueden_ser_mapa():
    p = parsear_perfil(PERFIL_VALIDO.replace("habilidades: [Python, SQL]",
                                             "habilidades: {tecnicas: [Python], blandas: [equipo]}"))
    assert "tecnicas" in p.habilidades


def test_errores_de_perfil_no_vuelcan_valores():
    with pytest.raises(PerfilInvalido) as e:
        parsear_perfil(PERFIL_VALIDO.replace("salario_minimo_mxn_mensual: 25000",
                                             "salario_minimo_mxn_mensual: SECRETO123"))
    assert "SECRETO123" not in str(e.value)


def test_yaml_roto_falla_limpio():
    with pytest.raises(PerfilInvalido):
        parsear_perfil("a: [sin cerrar")


# --- SQLite ---------------------------------------------------------------
def test_db_crea_tablas():
    db = DB(":memory:")
    for tabla in ("jobs", "applications", "materials", "events", "alerts"):
        assert db.listar(tabla) == []


def test_dedupe_por_id_y_por_titulo_empresa():
    db = DB(":memory:")
    assert db.insertar_job(tarjeta()) is True
    assert db.insertar_job(tarjeta()) is False  # mismo portal + id
    otra = tarjeta(portal="occ", job_id="Z9", titulo="  analista de DATOS ", empresa="ACME")
    assert db.insertar_job(otra) is False  # otro portal, misma vacante
    assert len(db.listar("jobs")) == 1


def test_eventos_alertas_y_csv(tmp_path):
    db = DB(tmp_path / "t.sqlite")
    db.insertar_job(tarjeta())
    db.registrar_evento("scan", "ok", portal="computrabajo")
    db.crear_alerta("captcha", "Verificación detectada", portal="occ")
    assert db.listar("alerts")[0]["resuelta"] == 0
    destino = tmp_path / "jobs.csv"
    assert db.exportar_csv("jobs", destino) == 1
    assert "Analista de Datos" in destino.read_text(encoding="utf-8")


def test_listar_rechaza_tabla_desconocida():
    with pytest.raises(ValueError):
        DB(":memory:").listar("jobs; DROP TABLE jobs")


# --- JobSource ------------------------------------------------------------
def test_jobsource_protocolo_y_registro():
    @registrar
    class Falso:
        nombre = "falso"

        def search(self, query: Query) -> list[JobCard]:
            return [tarjeta()]

        def scan(self, card: JobCard) -> JobPosting:
            return JobPosting(**card.model_dump())

        def apply(self, posting: JobPosting, materials: Materials, dry_run: bool = True) -> ApplyResult:
            return ApplyResult(enviado=False, motivo="dry_run")

    fuente = adaptadores()["falso"]()
    assert isinstance(fuente, JobSource)
    assert fuente.apply(fuente.scan(fuente.search(Query(texto="x"))[0]), Materials()).enviado is False


def test_ningun_import_abre_navegador():
    codigo = (
        "import sys, core.config, core.db, core.models, core.profile, sources.base, sources.computrabajo, core.pipeline, docs_gen.generador, docs_gen.render, app.server;"
        "malos = [m for m in sys.modules if m.split('.')[0] in ('selenium','undetected_chromedriver')];"
        "assert not malos, malos"
    )
    r = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# --- panel ----------------------------------------------------------------
@pytest.fixture
def cliente(tmp_path):
    settings = Settings(perfil_path=tmp_path / "perfil.yaml", db_path=tmp_path / "x.sqlite")
    app = crear_app(settings, DB(":memory:"))
    app.config["TESTING"] = True
    return app.test_client(), settings


def csrf_de(cliente) -> str:
    html = cliente.get("/perfil").get_data(as_text=True)
    return re.search(r'name="csrf" value="([0-9a-f]+)"', html).group(1)


def test_pestanas_responden(cliente):
    c, _ = cliente
    for ruta in ("/perfil", "/ofertas", "/cola", "/ejecucion", "/historial", "/alertas"):
        assert c.get(ruta).status_code == 200
    assert c.get("/inexistente").status_code == 404


def test_panel_sin_cors_y_con_cabeceras(cliente):
    c, _ = cliente
    r = c.get("/ofertas", headers={"Origin": "https://malo.example"})
    assert "Access-Control-Allow-Origin" not in r.headers
    assert r.headers["X-Frame-Options"] == "DENY"


def test_ejecucion_no_muestra_clave(cliente, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-valor-secreto")
    c, _ = cliente
    html = c.get("/ejecucion").get_data(as_text=True)
    assert "sk-ant-valor-secreto" not in html
    assert "ANTHROPIC_API_KEY definida" in html


def test_post_sin_csrf_rechazado(cliente):
    c, settings = cliente
    assert c.post("/perfil", data={"yaml": PERFIL_VALIDO}).status_code == 400
    assert not settings.perfil_path.exists()


def test_guardar_perfil_valido_e_invalido(cliente):
    c, settings = cliente
    token = csrf_de(c)
    malo = c.post("/perfil", data={"yaml": "nombre: <>", "csrf": token})
    assert not settings.perfil_path.exists()
    assert "error" in malo.get_data(as_text=True)
    ok = c.post("/perfil", data={"yaml": PERFIL_VALIDO, "csrf": token})
    assert "guardado" in ok.get_data(as_text=True)
    assert settings.perfil_path.exists()


def test_html_se_escapa(cliente):
    c, _ = cliente
    token = csrf_de(c)
    r = c.post("/perfil", data={"yaml": "<script>alert(1)</script>", "csrf": token})
    assert "<script>alert(1)</script>" not in r.get_data(as_text=True)


def test_resolver_alerta_desde_el_panel_reanuda_el_portal(tmp_path):
    db = DB(":memory:")
    db.crear_alerta("captcha", "occ detenido", portal="occ")
    app = crear_app(Settings(perfil_path=tmp_path / "p.yaml"), db)
    app.config["TESTING"] = True
    c = app.test_client()
    assert db.portal_detenido("occ")
    html = c.get("/alertas").get_data(as_text=True)
    assert "Resolver" in html
    token = re.search(r'name="csrf" value="([0-9a-f]+)"', html).group(1)
    assert c.post("/alertas/1/resolver").status_code == 400  # sin CSRF
    assert db.portal_detenido("occ")
    assert c.post("/alertas/1/resolver", data={"csrf": token}).status_code == 302
    assert not db.portal_detenido("occ")
    assert "Resolver" not in c.get("/alertas").get_data(as_text=True)  # ya resuelta
