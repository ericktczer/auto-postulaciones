"""Pipeline. `scan_only` (search -> dedupe -> scan) y scoring (gates -> puntaje). Nunca postula."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ai.client import ErrorDeModelo, RechazoDelModelo
from core.db import DB
from core.models import JobPosting, Query
from core.profile import Perfil
from docs_gen.generador import GeneradorDeMateriales, MaterialesInvalidos
from docs_gen.render import renderizar, texto_de_carta
from scoring.gates import MAX_DIAS_POR_DEFECTO, evaluar_gates
from scoring.scorer import PuntajeInvalido, Scorer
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


# --- Fase 3: gates + puntaje -------------------------------------------------
@dataclass
class ResumenScoring:
    descartadas: int = 0
    puntuadas: int = 0
    en_revision: int = 0
    pendientes: int = 0  # error del modelo: siguen 'nueva' para reintentar
    detalles: list[str] = field(default_factory=list)


def _posting_de_fila(fila: dict) -> JobPosting:
    publicada = datetime.fromisoformat(fila["publicada"]) if fila.get("publicada") else None
    return JobPosting(
        portal=fila["portal"], job_id=fila["job_id"], titulo=fila["titulo"],
        empresa=fila["empresa"], url=fila["url"], ubicacion=fila["ubicacion"],
        publicada_texto=fila["publicada_texto"], descripcion=fila["descripcion"] or "",
        salario_mxn_mensual=fila["salario_mxn_mensual"], modalidad=fila["modalidad"],
        publicada=publicada,
    )


def ejecutar_scoring(
    db: DB, perfil: Perfil, scorer: Scorer, ahora: datetime | None = None,
    max_dias: int = MAX_DIAS_POR_DEFECTO,
) -> ResumenScoring:
    """Gates (sin LLM) y, solo a las que pasan, puntaje. Nunca postula.

    Estados: 'descartada' (falló un gate; no se gasta una llamada), 'puntuada', 'revision'
    (aviso de gate, posible inyección, rechazo del modelo o ubicación FAIL/FLAG: decide una persona).
    """
    resumen = ResumenScoring()
    for fila in db.listar_por_estado("nueva"):
        oferta = _posting_de_fila(fila)
        gates = evaluar_gates(perfil, oferta, ahora=ahora, max_dias=max_dias)
        if not gates.pasa:
            db.actualizar_puntaje(fila["id"], "descartada", "; ".join(gates.fallos))
            resumen.descartadas += 1
            continue
        try:
            resultado = scorer.puntuar(perfil, oferta)
        except RechazoDelModelo as exc:
            db.actualizar_puntaje(fila["id"], "revision", f"modelo declinó: {exc}")
            resumen.en_revision += 1
            continue
        except (ErrorDeModelo, PuntajeInvalido) as exc:
            db.registrar_evento("error_puntaje", str(exc), fila["portal"])
            resumen.pendientes += 1
            resumen.detalles.append(f"{fila['job_id']}: {exc}")
            continue

        motivos = list(gates.avisos)
        if resultado.intento_de_injection:
            motivos.append("la oferta contiene instrucciones dirigidas a la IA")
        if resultado.ubicacion["veredicto"] != "PASS":
            motivos.append(f"ubicación {resultado.ubicacion['veredicto']}: {resultado.ubicacion['razon']}")
        estado = "revision" if motivos else "puntuada"
        razon = " | ".join([resultado.resumen, *motivos, *gates.notas])
        db.actualizar_puntaje(
            fila["id"], estado, razon, resultado.puntaje_total,
            json.dumps(resultado.a_dict(), ensure_ascii=False),
        )
        if estado == "revision":
            resumen.en_revision += 1
        else:
            resumen.puntuadas += 1
    db.registrar_evento("scoring", f"{resumen.puntuadas} puntuadas, {resumen.descartadas} descartadas")
    return resumen


# --- Fase 4: CV y carta con auditoría factual ----------------------------------
@dataclass
class ResumenMateriales:
    generados: int = 0
    sin_contenido: int = 0  # la auditoría eliminó casi todo: no se entrega nada
    pendientes: int = 0  # error del modelo: la oferta sigue 'puntuada' para reintentar
    detalles: list[str] = field(default_factory=list)


def generar_materiales(
    db: DB, perfil: Perfil, generador: GeneradorDeMateriales, carpeta: Path, minimo: int = 60
) -> ResumenMateriales:
    """CV y carta para las ofertas 'puntuada' con puntaje >= minimo. Nunca postula.

    Deja la oferta en 'materiales' y guarda archivo, carta y el informe de auditoría (qué frases se
    eliminaron y por qué). Las de 'revision' no entran: primero las mira una persona.
    """
    resumen = ResumenMateriales()
    for fila in db.listar_por_estado("puntuada"):
        if (fila["puntaje"] or 0) < minimo:
            continue
        oferta = _posting_de_fila(fila)
        brechas = (json.loads(fila["puntaje_detalle"]).get("brechas") if fila["puntaje_detalle"] else []) or []
        try:
            materiales = generador.producir(perfil, oferta, brechas)
        except (ErrorDeModelo, MaterialesInvalidos) as exc:
            db.registrar_evento("error_materiales", str(exc), fila["portal"])
            resumen.pendientes += 1
            resumen.detalles.append(f"{fila['job_id']}: {exc}")
            continue
        if materiales.vacio:
            db.actualizar_puntaje(fila["id"], "revision", "materiales vacíos tras la auditoría factual", fila["puntaje"], fila["puntaje_detalle"])
            resumen.sin_contenido += 1
            continue
        destino = carpeta / f"{fila['portal']}_{fila['job_id']}"
        cv_path, _ = renderizar(perfil, oferta, materiales, destino)
        db.guardar_materiales(
            fila["id"], str(cv_path), texto_de_carta(perfil, oferta, materiales),
            json.dumps(materiales.a_dict(), ensure_ascii=False),
        )
        db.cambiar_estado(fila["id"], "materiales")
        resumen.generados += 1
    db.registrar_evento("materiales", f"{resumen.generados} generados")
    return resumen
