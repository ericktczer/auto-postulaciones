"""Orquestación de postulaciones con salvaguardas. Fase 5.

Reglas que este módulo hace cumplir (no los adaptadores):
- `scan_only` no postula; `dry_run` llena hasta el último paso y no envía; `auto` solo envía de verdad
  con confirmación explícita (`POSTULA_CONFIRMO_ENVIO_REAL=1`) y puntaje >= umbral. Sin confirmación,
  `auto` se ejecuta como `dry_run`.
- Límite diario por portal, pausas aleatorias y una sola sesión a la vez.
- CAPTCHA/verificación o selector roto: se detiene ese portal, se guarda captura y se alerta. No se evade.
- Un envío real que falla o no se confirma NO se reintenta solo: pasa a `revision` para evitar duplicados.
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from browser.esperas import pausa_aleatoria
from core.config import Modo, Settings
from core.db import DB
from core.models import Materials
from core.pipeline import _posting_de_fila
from sources.base import BloqueoDetectado, JobSource, PreguntaSinRespuesta, SelectorRoto, YaPostulada

PORTALES_AUTOMATICOS = ("computrabajo", "occ", "indeed")  # LinkedIn va por cola de aprobación (Fase 6)
LOCK_VENCE_DESPUES = timedelta(hours=2)


class SesionEnCurso(Exception):
    """Ya hay otra sesión de postulación activa."""


class SesionUnica:
    """Candado de archivo: una sola sesión a la vez. Un candado de más de 2 h se considera abandonado."""

    def __init__(self, ruta: Path, ahora: Callable[[], datetime] = datetime.now):
        self._ruta = ruta
        self._ahora = ahora

    def __enter__(self) -> SesionUnica:
        self._ruta.parent.mkdir(parents=True, exist_ok=True)
        if self._ruta.exists():
            antiguedad = self._ahora() - datetime.fromtimestamp(self._ruta.stat().st_mtime)
            if antiguedad < LOCK_VENCE_DESPUES:
                raise SesionEnCurso(f"ya hay una sesión activa ({self._ruta.name})")
            self._ruta.unlink(missing_ok=True)
        try:
            descriptor = os.open(self._ruta, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise SesionEnCurso(f"ya hay una sesión activa ({self._ruta.name})") from None
        os.close(descriptor)
        return self

    def __exit__(self, *_) -> None:
        self._ruta.unlink(missing_ok=True)


@dataclass
class ResumenPostulacion:
    ensayadas: int = 0
    enviadas: int = 0
    pausadas: int = 0
    errores: int = 0
    omitidas_por_umbral: int = 0
    omitidas_por_limite: int = 0
    omitidas_por_persona: int = 0
    ya_postuladas: int = 0
    portales_detenidos: list[str] = field(default_factory=list)
    forzado_a_dry_run: bool = False
    detalles: list[str] = field(default_factory=list)


def ejecutar_postulaciones(
    db: DB,
    fuentes: dict[str, JobSource],
    settings: Settings,
    dormir: Callable[[float], None] = time.sleep,
    solo: set[str] | None = None,
) -> ResumenPostulacion:
    """`solo`: ids de oferta (job_id) a los que limitar la corrida; útil para el primer envío supervisado."""
    resumen = ResumenPostulacion()
    if settings.modo is Modo.SCAN_ONLY:
        resumen.detalles.append("modo scan_only: no se postula")
        return resumen

    real = settings.modo is Modo.AUTO and settings.confirmo_envio_real
    resumen.forzado_a_dry_run = settings.modo is Modo.AUTO and not real
    estados = ("materiales", "dry_run_ok") if real else ("materiales",)

    with SesionUnica(settings.lock_path):
        for portal in PORTALES_AUTOMATICOS:
            if portal in fuentes:
                _procesar_portal(db, portal, fuentes[portal], settings, real, estados, resumen, dormir, solo)
    db.registrar_evento("postulaciones", f"{resumen.enviadas} enviadas, {resumen.ensayadas} ensayos, {resumen.pausadas} pausadas")
    return resumen


def _procesar_portal(db, portal, fuente, settings, real, estados, resumen, dormir, solo=None) -> None:
    if db.portal_detenido(portal):
        resumen.portales_detenidos.append(portal)
        return
    limite = settings.limites_diarios.get(portal, 0)
    errores_seguidos = 0
    intentos_en_esta_corrida = 0
    ofertas = [fila for estado in estados for fila in db.listar_por_estado(estado) if fila["portal"] == portal]
    if solo is not None:
        ofertas = [fila for fila in ofertas if fila["job_id"] in solo]

    for fila in ofertas:
        if real and (fila["puntaje"] or 0) < settings.umbral_auto:
            resumen.omitidas_por_umbral += 1
            continue
        if db.intentos_de_hoy(portal) >= limite:
            resumen.omitidas_por_limite += 1
            continue
        guardados = db.materiales_de(fila["id"])
        if guardados is None:
            resumen.detalles.append(f"{portal}/{fila['job_id']}: sin materiales")
            continue
        if intentos_en_esta_corrida:
            pausa_aleatoria(settings.pausa_entre_postulaciones_s, dormir)
        intentos_en_esta_corrida += 1

        modo = "auto" if real else "dry_run"
        materiales = Materials(cv_path=guardados["cv_path"], carta=guardados["carta"])
        try:
            resultado = fuente.apply(_posting_de_fila(fila), materiales, dry_run=not real)
        except BloqueoDetectado as exc:
            _registrar(db, fila, modo, "bloqueada", str(exc), exc.captura)
            db.crear_alerta("captcha", f"{portal} detenido: {exc}", portal, exc.captura)
            resumen.portales_detenidos.append(portal)
            return
        except SelectorRoto as exc:
            _registrar(db, fila, modo, "error", f"selector roto: {exc}")
            db.crear_alerta("selector_roto", f"{portal} detenido: {exc}", portal)
            resumen.portales_detenidos.append(portal)
            return
        except YaPostulada:
            _registrar(db, fila, modo, "ya_postulada", "el portal ya la marca como postulada")
            db.cambiar_estado(fila["id"], "ya_postulada")
            resumen.ya_postuladas += 1
            continue
        except PreguntaSinRespuesta as exc:
            _registrar(db, fila, modo, "pausada", f"preguntas sin respuesta: {exc}", exc.captura)
            db.crear_alerta(
                "pregunta_sin_respuesta",
                f"{portal} · «{fila['titulo']}» ({fila['empresa']}): {exc}", portal, exc.captura,
            )
            db.cambiar_estado(fila["id"], "pausada")
            resumen.pausadas += 1
            continue
        except Exception as exc:  # un fallo imprevisto de un adaptador no debe tumbar a los demás
            _registrar(db, fila, modo, "error", f"fallo inesperado: {type(exc).__name__}")
            db.cambiar_estado(fila["id"], "revision" if real else fila["estado"])
            resumen.errores += 1
            errores_seguidos += 1
            if errores_seguidos >= settings.max_errores_seguidos:
                resumen.portales_detenidos.append(portal)
                db.crear_alerta("errores_seguidos", f"{portal} detenido tras {errores_seguidos} errores seguidos", portal)
                return
            continue

        errores_seguidos = 0 if resultado.estado != "error" else errores_seguidos + 1
        if resultado.estado == "enviada":
            _registrar(db, fila, modo, "enviada", resultado.motivo, resultado.captura)
            db.cambiar_estado(fila["id"], "postulada")
            resumen.enviadas += 1
        elif resultado.estado == "omitida":
            _registrar(db, fila, modo, "omitida", resultado.motivo, resultado.captura)
            resumen.omitidas_por_persona += 1
        elif resultado.estado == "dry_run":
            _registrar(db, fila, "dry_run", "dry_run", resultado.motivo, resultado.captura)
            db.cambiar_estado(fila["id"], "dry_run_ok")
            resumen.ensayadas += 1
        else:
            _registrar(db, fila, modo, "error", resultado.motivo, resultado.captura)
            if real:  # puede haberse enviado: que lo mire una persona antes de reintentar
                db.cambiar_estado(fila["id"], "revision")
            resumen.errores += 1
            if errores_seguidos >= settings.max_errores_seguidos:
                resumen.portales_detenidos.append(portal)
                db.crear_alerta("errores_seguidos", f"{portal} detenido tras {errores_seguidos} errores seguidos", portal)
                return


def _registrar(db: DB, fila: dict, modo: str, estado: str, motivo: str, captura: str | None = None) -> None:
    db.registrar_postulacion(fila["id"], modo, estado, motivo, captura)
