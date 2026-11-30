"""Gates deterministas (código, no LLM). FALLO descarta; AVISO pide revisión; NOTA solo informa."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from core.models import JobPosting
from core.profile import Perfil
from core.textos import plano

MAX_DIAS_POR_DEFECTO = 30

# Rango aproximado de nivel de idioma (A1=1 ... C2=6).
_CEFR = {"a1": 1, "a2": 2, "b1": 3, "b2": 4, "c1": 5, "c2": 6}
_PALABRAS_NIVEL = (
    ("nativo", 6), ("bilingue", 6), ("fluido", 6), ("avanzado", 5),
    ("intermedio alto", 4), ("intermedio", 3), ("basico", 2),
)
_REQUISITO_INGLES = (
    (r"\bc2\b", 6), (r"\bc1\b", 5), (r"\bb2\b", 4), (r"\bb1\b", 3),
    (r"(ingles|english)\W+(?:\w+\W+){0,3}(avanzado|advanced|fluido|fluent|bilingue|bilingual)", 5),
    (r"(avanzado|advanced|fluido|fluent|bilingue|bilingual)\W+(?:\w+\W+){0,3}(ingles|english)", 5),
    (r"(ingles|english)\W+(?:\w+\W+){0,3}(intermedio|intermediate)", 3),
    (r"(ingles|english)\W+(?:\w+\W+){0,3}(basico|basic)", 2),
)
_CIUDADANIA_EXTRANJERA = re.compile(
    r"ciudadania (americana|estadounidense|canadiense)|\bus citizen|security clearance|green card|"
    r"authorized to work in the (us|united states)|permiso de trabajo (en|para) (estados unidos|usa)"
)
_VISA = re.compile(r"visa (americana|estadounidense|usa|b1|b2)|\bvisa vigente")


@dataclass
class ResultadoGates:
    fallos: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)  # una persona debe revisar la oferta
    notas: list[str] = field(default_factory=list)  # informativas: no bloquean ni piden revisión

    @property
    def pasa(self) -> bool:
        return not self.fallos


def evaluar_gates(
    perfil: Perfil,
    oferta: JobPosting,
    ahora: datetime | None = None,
    max_dias: int = MAX_DIAS_POR_DEFECTO,
) -> ResultadoGates:
    """Aplica todos los gates; no se detiene en el primer fallo para dar la razón completa."""
    resultado = ResultadoGates()
    texto = plano(f"{oferta.titulo}\n{oferta.descripcion}")

    if not perfil.autorizacion_laboral_mexico:
        resultado.fallos.append("el perfil no tiene autorización laboral en México")
    if _CIUDADANIA_EXTRANJERA.search(texto):
        resultado.fallos.append("exige ciudadanía/permiso extranjero o clearance")
    elif _VISA.search(texto):
        resultado.avisos.append("menciona visa: revisar si es requisito")

    _gate_salario(perfil, oferta, resultado)
    _gate_modalidad_y_lugar(perfil, oferta, resultado)
    _gate_deal_breakers(perfil, texto, resultado)
    _gate_ingles(perfil, texto, resultado)
    _gate_antiguedad(oferta, ahora or datetime.now(), max_dias, resultado)
    return resultado


def _gate_salario(perfil: Perfil, oferta: JobPosting, resultado: ResultadoGates) -> None:
    if oferta.salario_mxn_mensual is None:
        resultado.notas.append("salario no publicado")
    elif oferta.salario_mxn_mensual < perfil.salario_minimo_mxn_mensual:
        resultado.fallos.append(
            f"salario {oferta.salario_mxn_mensual:,} < mínimo {perfil.salario_minimo_mxn_mensual:,} MXN"
        )


def _modalidades(texto: str | None) -> set[str]:
    base = plano(texto or "")
    return {nombre for clave, nombre in (("remot", "remoto"), ("hibrid", "hibrido"), ("presencial", "presencial")) if clave in base}


def _gate_modalidad_y_lugar(perfil: Perfil, oferta: JobPosting, resultado: ResultadoGates) -> None:
    ofrecidas = _modalidades(oferta.modalidad)
    aceptadas = {m.value for m in perfil.modalidad}
    if ofrecidas and not (ofrecidas & aceptadas):
        resultado.fallos.append(f"modalidad {sorted(ofrecidas)} no está entre las aceptadas {sorted(aceptadas)}")
        return
    solo_remoto = ofrecidas == {"remoto"}
    # El perfil puede empezar por la alcaldía ("Iztacalco, Ciudad de México"): basta que coincida
    # cualquier componente (alcaldía o ciudad) con la ubicación de la oferta.
    componentes = [plano(parte) for parte in perfil.ubicacion.split(",") if plano(parte)]
    if not solo_remoto and oferta.ubicacion and not any(c in plano(oferta.ubicacion) for c in componentes):
        resultado.avisos.append(f"ubicación fuera de {perfil.ubicacion}: {oferta.ubicacion}")


def _gate_deal_breakers(perfil: Perfil, texto: str, resultado: ResultadoGates) -> None:
    for termino in perfil.deal_breakers:
        buscado = plano(termino)
        if buscado and buscado in texto:
            resultado.fallos.append(f"deal-breaker: {termino}")


def _rango_perfil(nivel: str) -> int | None:
    base = plano(nivel)
    encontrado = re.search(r"\b([abc][12])\b", base)
    if encontrado:
        return _CEFR[encontrado.group(1)]
    for palabra, rango in _PALABRAS_NIVEL:
        if palabra in base:
            return rango
    return None


def _gate_ingles(perfil: Perfil, texto: str, resultado: ResultadoGates) -> None:
    if "ingles" not in texto and "english" not in texto:
        return
    requeridos = [rango for patron, rango in _REQUISITO_INGLES if re.search(patron, texto)]
    if not requeridos:
        return
    requerido = max(requeridos)
    propio = _rango_perfil(perfil.idiomas.ingles)
    if propio is None:
        resultado.avisos.append("la oferta pide inglés y el nivel del perfil no es reconocible")
    elif requerido - propio >= 2:
        resultado.fallos.append("el nivel de inglés requerido supera por mucho al del perfil")
    elif requerido - propio == 1:
        resultado.avisos.append("el inglés requerido es un nivel mayor que el del perfil")


def dias_de_antiguedad(texto: str | None, publicada: datetime | None, ahora: datetime) -> int | None:
    """Días desde la publicación: fecha exacta si existe; si no, 'Hace 2 días', 'Ayer', etc."""
    if publicada is not None:
        return max((ahora - publicada).days, 0)
    base = plano(texto or "")
    if not base:
        return None
    if "hoy" in base:
        return 0
    if "ayer" in base:
        return 1
    encontrado = re.search(r"hace\s+\+?(\d+)\+?\s+(minuto|hora|dia|semana|mes|ano)", base)
    if not encontrado:
        return None
    cantidad, unidad = int(encontrado.group(1)), encontrado.group(2)
    return cantidad * {"minuto": 0, "hora": 0, "dia": 1, "semana": 7, "mes": 30, "ano": 365}[unidad]


def _gate_antiguedad(oferta: JobPosting, ahora: datetime, max_dias: int, resultado: ResultadoGates) -> None:
    dias = dias_de_antiguedad(oferta.publicada_texto, oferta.publicada, ahora)
    if dias is None:
        resultado.notas.append("antigüedad desconocida")
    elif dias > max_dias:
        resultado.fallos.append(f"publicada hace {dias} días (máximo {max_dias})")
