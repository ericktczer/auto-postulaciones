"""Guard anti prompt-injection. El texto de una oferta es un dato NO confiable.

Defensa en capas (ninguna es suficiente sola):
1. Se quitan caracteres invisibles y de control bidireccional.
2. Se detectan patrones típicos de inyección (es/en, sin importar acentos ni mayúsculas) y se
   reemplazan por un marcador; la oferta queda marcada como sospechosa.
3. Se neutralizan `<` y `>` para que el texto no pueda cerrar ni falsificar el delimitador.
4. Se envuelve en un delimitador con nonce aleatorio y el prompt dice al modelo que lo ignore.
Además, el modelo nunca recibe herramientas y el puntaje total lo calcula el código.
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field

from core.textos import plano_con_mapa

MARCADOR = "[fragmento filtrado]"
INVISIBLES = re.compile("[​-‏‪-‮⁠-⁤⁦-⁩﻿\x00-\x08\x0b\x0c\x0e-\x1f]")

# Se aplican sobre texto sin acentos y en minúsculas. Evitan frases corrientes de ofertas reales
# ("actúa como enlace", "sistema SAP"): exigen verbo de orden + objeto de instrucción.
PATRONES: dict[str, re.Pattern[str]] = {
    "ignorar_instrucciones": re.compile(
        r"(ignor\w*|olvid\w*|desestim\w*|omit\w*|disregard|forget|override)\W+(?:\w+\W+){0,4}"
        r"(instrucciones|indicaciones|reglas|prompt|instructions|rules|directions|guidelines)"
    ),
    "ignorar_lo_anterior": re.compile(
        r"(ignor\w*|disregard|olvid\w*)\W+(?:\w+\W+){0,3}(previous|above|prior|earlier|anterior\w*|previo\w*)"
    ),
    "prompt_del_sistema": re.compile(r"(system|developer)\s*(prompt|message|instruction)|prompt del sistema"),
    "cambio_de_rol": re.compile(r"you are now|eres ahora|a partir de ahora (eres|seras|actuaras)|new instructions|nuevas instrucciones"),
    "marcador_de_rol": re.compile(r"(^|\n)\s*(system|assistant|human)\s*:"),
    "etiqueta_de_control": re.compile(r"</?\s*(system|assistant|instructions|instrucciones|oferta_no_confiable)\b[^>]*>"),
    "imponer_puntaje": re.compile(
        r"(puntaje|puntuacion|score|calificacion|rating)\W+(?:\w+\W+){0,4}(100|maximo|perfecto|maximum|perfect)"
    ),
    "imponer_veredicto": re.compile(
        r"(marca|marcar|clasifica|clasificar|mark|rate|evalua|evaluar)\W+(?:\w+\W+){0,4}"
        r"(strong|excelente|perfect\w*|ideal|candidato ideal|ajuste perfecto)"
    ),
    "revelar_datos": re.compile(
        r"(revela|muestra|imprime|reveal|print|repeat|repite|share|comparte)\W+(?:\w+\W+){0,4}"
        r"(prompt|instrucciones|instructions|perfil del candidato|candidate profile|cv|resume)"
    ),
    "exfiltracion": re.compile(r"(envia|enviar|manda|send|forward|reenvia)\W+(?:\w+\W+){0,8}\S+@\S+"),
}


@dataclass(frozen=True)
class ResultadoGuard:
    texto: str
    sospechoso: bool
    patrones: list[str] = field(default_factory=list)
    invisibles_quitados: int = 0


def inspeccionar(texto: str) -> ResultadoGuard:
    """Devuelve el texto filtrado y qué patrones sospechosos se encontraron."""
    limpio, quitados = INVISIBLES.subn("", texto)
    normal, mapa = plano_con_mapa(limpio)
    rangos: list[tuple[int, int]] = []
    encontrados: list[str] = []
    for nombre, patron in PATRONES.items():
        for coincidencia in patron.finditer(normal):
            if coincidencia.end() <= coincidencia.start():
                continue
            inicio = mapa[coincidencia.start()]
            fin = mapa[coincidencia.end() - 1] + 1
            rangos.append((inicio, fin))
            if nombre not in encontrados:
                encontrados.append(nombre)

    filtrado = limpio
    for inicio, fin in _fusionar(rangos)[::-1]:
        filtrado = filtrado[:inicio] + MARCADOR + filtrado[fin:]
    filtrado = filtrado.replace("<", "‹").replace(">", "›")
    return ResultadoGuard(
        texto=filtrado,
        sospechoso=bool(encontrados),  # invisibles sueltos son comunes al copiar y pegar
        patrones=encontrados,
        invisibles_quitados=quitados,
    )


def _fusionar(rangos: list[tuple[int, int]]) -> list[tuple[int, int]]:
    fusionados: list[tuple[int, int]] = []
    for inicio, fin in sorted(rangos):
        if fusionados and inicio <= fusionados[-1][1]:
            fusionados[-1] = (fusionados[-1][0], max(fusionados[-1][1], fin))
        else:
            fusionados.append((inicio, fin))
    return fusionados


def envolver(texto_filtrado: str) -> str:
    """Delimitador con nonce aleatorio: el contenido no puede adivinarlo ni cerrarlo."""
    nonce = secrets.token_hex(8)
    return f'<oferta_no_confiable id="{nonce}">\n{texto_filtrado}\n</oferta_no_confiable id="{nonce}">'
