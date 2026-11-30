"""Pipeline. Fase 2: solo `scan_only` (search -> dedupe -> scan -> registrar). Nunca postula."""
from __future__ import annotations

from dataclasses import dataclass, field

from core.db import DB
from core.models import Query
from sources.base import ErrorDeLectura, JobSource, SelectorRoto


@dataclass
class ResumenScan:
    encontradas: int = 0
    nuevas: int = 0
    duplicadas: int = 0
    errores: int = 0
    portal_detenido: bool = False
    detalles: list[str] = field(default_factory=list)


def ejecutar_scan_only(fuente: JobSource, query: Query, db: DB) -> ResumenScan:
    resumen = ResumenScan()
    portal = fuente.nombre
    try:
        tarjetas = fuente.search(query)
    except SelectorRoto as exc:
        return _detener(db, resumen, portal, f"search: {exc}")
    except ErrorDeLectura as exc:
        resumen.errores += 1
        db.registrar_evento("error_lectura", str(exc), portal)
        return resumen

    resumen.encontradas = len(tarjetas)
    for tarjeta in tarjetas:
        if db.existe(tarjeta):
            resumen.duplicadas += 1
            continue
        try:
            oferta = fuente.scan(tarjeta)
        except SelectorRoto as exc:
            return _detener(db, resumen, portal, f"scan {tarjeta.job_id}: {exc}")
        except ErrorDeLectura as exc:
            resumen.errores += 1
            resumen.detalles.append(str(exc))
            db.registrar_evento("error_lectura", str(exc), portal)
            continue
        if db.insertar_job(oferta):
            resumen.nuevas += 1
        else:
            resumen.duplicadas += 1
    db.registrar_evento("scan_only", f"{resumen.nuevas} nuevas de {resumen.encontradas}", portal)
    return resumen


def _detener(db: DB, resumen: ResumenScan, portal: str, motivo: str) -> ResumenScan:
    """Selector roto: se detiene ese portal y se avisa en el panel; no se intenta nada más."""
    resumen.portal_detenido = True
    resumen.detalles.append(motivo)
    db.crear_alerta("selector_roto", f"{portal} detenido: {motivo}", portal)
    db.registrar_evento("portal_detenido", motivo, portal)
    return resumen
