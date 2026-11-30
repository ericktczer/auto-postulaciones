"""Preguntas de selección de Computrabajo (conversación tipo chatbot), leídas del HTML.

Estructura verificada contra HTML real (tests/fixtures/computrabajo/preguntas_kq.html):
  form[form-apply-kq] > div[data-div-kq-id][data-step]
    - radio: div[data-kq-radio] con label[data-kq-question-text] y label.radio > input[type=radio] + span.label_box
    - texto: div[data-kq-text] con label[data-kq-question-text] (se responde en #inputText)

Cada opción trae un atributo `score` (la opción "que filtra a favor"). NO se lee ni se usa jamás: se
contesta solo con lo que respalda el perfil. Elegir por `score` sería manipular el filtro.
"""
from __future__ import annotations

from dataclasses import dataclass

from bs4 import BeautifulSoup

from ai.formularios import Campo
from sources.base import SelectorRoto


@dataclass(frozen=True)
class OpcionKQ:
    valor: str  # value del input (id interno de la opción)
    texto: str


@dataclass(frozen=True)
class PreguntaKQ:
    id: str
    paso: int
    texto: str
    tipo: str  # "radio" | "texto"
    opciones: tuple[OpcionKQ, ...] = ()

    def a_campo(self) -> Campo:
        if self.tipo == "radio":
            return Campo(self.id, self.texto, "radio", tuple(o.texto for o in self.opciones), requerido=True)
        return Campo(self.id, self.texto, "textarea", (), requerido=True)

    def valor_de(self, texto_de_opcion: str) -> str:
        """value del input de la opción elegida por su texto."""
        return next(o.valor for o in self.opciones if o.texto == texto_de_opcion)


def parsear_preguntas(html: str) -> list[PreguntaKQ]:
    """Preguntas del cuestionario en orden. SelectorRoto si falta el formulario o una pieza esencial."""
    sopa = BeautifulSoup(html, "lxml")
    formulario = sopa.select_one("form[form-apply-kq]")
    if formulario is None:
        raise SelectorRoto("kq: no se encontró form[form-apply-kq]")
    preguntas = []
    for bloque in formulario.select("div[data-div-kq-id]"):
        etiqueta = bloque.select_one("label[data-kq-question-text]")
        texto = " ".join(str(etiqueta.get("data-kq-question-text", "")).split()) if etiqueta else ""
        if not texto:
            raise SelectorRoto("kq: pregunta sin texto")
        identificador = str(bloque["data-div-kq-id"])
        paso = int(bloque.get("data-step") or len(preguntas) + 1)
        if bloque.has_attr("data-kq-radio"):
            opciones = tuple(
                OpcionKQ(str(entrada["value"]), " ".join(rotulo.get_text().split()))
                for entrada in bloque.select("label.radio input[type=radio]")
                if (rotulo := entrada.find_next("span", class_="label_box")) is not None
            )
            if not opciones:
                raise SelectorRoto(f"kq: pregunta {identificador} sin opciones")
            preguntas.append(PreguntaKQ(identificador, paso, texto, "radio", opciones))
        elif bloque.has_attr("data-kq-text"):
            preguntas.append(PreguntaKQ(identificador, paso, texto, "texto"))
        else:
            raise SelectorRoto(f"kq: tipo de pregunta desconocido ({identificador})")
    if not preguntas:
        raise SelectorRoto("kq: el formulario no trae preguntas")
    return sorted(preguntas, key=lambda p: p.paso)
