"""Fixtures compartidas. Nada aquí toca la red ni la API de Claude."""
import json
from datetime import datetime

import pytest

from ai.prompts import ESQUEMA_RESPUESTA
from core.models import JobPosting
from core.profile import parsear_perfil

PERFIL_YAML = """
nombre: Persona de Prueba
ubicacion: Ciudad de México, CDMX
modalidad: [remoto, hibrido, presencial]
roles_objetivo: [Analista de datos]
anios_experiencia: 3
nivel: semi
habilidades: [Python, SQL]
educacion: [Licenciatura en Economía]
idiomas: {espanol: nativo, ingles: B2}
salario_minimo_mxn_mensual: 15000
deal_breakers: [ventas telefónicas]
autorizacion_laboral_mexico: si
contacto: {email: persona@ejemplo.test, telefono: "5500000000"}
experiencia: [{empresa: Empresa Demo, rol: Analista}]
"""
AHORA = datetime(2026, 11, 30, 12, 0)


@pytest.fixture
def perfil():
    return parsear_perfil(PERFIL_YAML)


def oferta_de_prueba(**cambios) -> JobPosting:
    datos = dict(
        portal="computrabajo", job_id="X1", titulo="Analista de Datos", empresa="Acme",
        url="https://ejemplo.mx/X1", ubicacion="Cuauhtémoc, Ciudad de México DF",
        publicada_texto="Hace 2 días", descripcion="Analiza datos con SQL y Python.",
        salario_mxn_mensual=20000, modalidad=None,
    )
    datos.update(cambios)
    return JobPosting(**datos)


def respuesta_json(**cambios) -> str:
    """Respuesta válida del modelo (dimensiones 80/70/60/90 -> total 77)."""
    datos = {
        "habilidades": {"puntaje": 80, "razon": "SQL y Python coinciden."},
        "experiencia": {"puntaje": 70, "razon": "3 años, pide 2."},
        "cultura": {"puntaje": 60, "razon": "Sin información."},
        "alineacion_carrera": {"puntaje": 90, "razon": "Rol objetivo."},
        "ubicacion": {"veredicto": "PASS", "razon": "CDMX."},
        "resumen": "Buen ajuste.",
        "brechas": [],
    }
    datos.update(cambios)
    assert set(datos) == set(ESQUEMA_RESPUESTA["required"])
    return json.dumps(datos, ensure_ascii=False)


class ModeloFalso:
    """Simula a Claude: registra lo que recibe y devuelve respuestas predefinidas."""

    def __init__(self, *respuestas):
        self.respuestas = list(respuestas)
        self.llamadas = []

    def completar(self, sistema, usuario, esquema):
        self.llamadas.append({"sistema": sistema, "usuario": usuario, "esquema": esquema})
        respuesta = self.respuestas.pop(0) if len(self.respuestas) > 1 else self.respuestas[0]
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta
