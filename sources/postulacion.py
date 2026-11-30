"""Motor de postulación, independiente del portal.

Cada portal solo implementa `NavegadorDePostulacion` (los selectores y clics). Todo lo demás vive aquí:
detección de bloqueos, plan de respuestas, capturas, `dry_run`, confirmación humana y la regla de que
un envío solo cuenta si el portal confirma.

Importante: en Computrabajo y OCC pulsar "Postularme" puede enviar la postulación al instante (las
ofertas sin preguntas no tienen paso previo) y nada en la página avisa de antemano. Por eso esos
portales declaran `puede_ensayar = False`: un `dry_run` solo verifica la página y el botón, sin pulsarlo.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ai.client import ModeloDePuntaje
from ai.formularios import Campo, planificar
from browser.bloqueos import detectar_bloqueo
from core.models import ApplyResult, JobPosting, Materials
from core.profile import Perfil
from sources.base import BloqueoDetectado, PreguntaSinRespuesta, YaPostulada


class NavegadorDePostulacion(Protocol):
    """Lo que un portal debe saber hacer. Sus selectores se verifican contra HTML real de ese portal."""

    puede_ensayar: bool
    """True si leer los campos NO puede enviar nada. False si pulsar 'Postular' puede enviar al instante."""

    def abrir(self, oferta: JobPosting) -> None:
        """Abre la oferta (con la sesión ya iniciada a mano). No pulsa 'Postular'."""
        ...

    def ya_postulada(self) -> bool:
        """True si el portal ya marca la oferta como postulada en esta cuenta."""
        ...

    def html(self) -> str:
        """HTML actual de la página, para detectar bloqueos."""
        ...

    def campos(self) -> list[Campo]:
        """Campos/preguntas del formulario. Si `puede_ensayar` es False, esto pulsa 'Postular'."""
        ...

    def llenar(self, campo: Campo, valor: str) -> None: ...

    def captura(self, nombre: str) -> str:
        """Guarda una captura de pantalla y devuelve su ruta."""
        ...

    def enviar(self) -> str:
        """Paso final de envío; devuelve el texto de confirmación del portal ('' si no hubo)."""
        ...


@dataclass
class ResumenDeEnvio:
    """Lo que una persona ve antes de autorizar un envío real."""

    portal: str
    titulo: str
    empresa: str
    respuestas: dict[str, str] = field(default_factory=dict)  # etiqueta -> valor (ya decididas)
    envia_al_pulsar: bool = False  # True: al pulsar 'Postular' se envía sin paso intermedio posible


Confirmar = Callable[[ResumenDeEnvio], bool]


def _revisar_bloqueo(navegador: NavegadorDePostulacion, momento: str) -> None:
    motivo = detectar_bloqueo(navegador.html())
    if motivo:
        raise BloqueoDetectado(f"{motivo} ({momento})", navegador.captura(f"bloqueo_{momento}"))


def aplicar(
    oferta: JobPosting,
    materiales: Materials,
    navegador: NavegadorDePostulacion,
    perfil: Perfil,
    modelo: ModeloDePuntaje | None,
    dry_run: bool = True,
    umbral_confianza: float = 0.75,
    confirmar: Confirmar | None = None,
) -> ApplyResult:
    """Postula (o ensaya) una oferta. `dry_run=True` por defecto: nunca envía."""
    navegador.abrir(oferta)
    _revisar_bloqueo(navegador, "al_abrir")
    if navegador.ya_postulada():
        raise YaPostulada(f"{oferta.portal}/{oferta.job_id} ya está postulada en esta cuenta")

    if dry_run and not navegador.puede_ensayar:
        return ApplyResult(
            enviado=False, estado="dry_run", captura=navegador.captura("ensayo_limitado"),
            motivo="ensayo limitado: la página y el botón están bien, pero este portal puede enviar al pulsar "
            "'Postular', así que no se pulsó",
        )

    resumen = ResumenDeEnvio(oferta.portal, oferta.titulo, oferta.empresa, envia_al_pulsar=not navegador.puede_ensayar)
    if not dry_run and not navegador.puede_ensayar and not _autorizado(confirmar, resumen):
        return _omitida(navegador, "rechazado por la persona antes de pulsar 'Postular'")

    campos = navegador.campos()  # si no puede_ensayar, esto ya pulsó 'Postular'
    plan = planificar(campos, perfil, materiales, modelo, umbral_confianza)
    if plan.pendientes:
        raise PreguntaSinRespuesta(plan.pendientes, navegador.captura("pregunta_sin_respuesta"))

    llenados = 0
    for campo in campos:
        respuesta = plan.respuestas[campo.id]
        if respuesta.resuelta:
            navegador.llenar(campo, respuesta.valor)
            resumen.respuestas[campo.etiqueta] = respuesta.valor
            llenados += 1
    _revisar_bloqueo(navegador, "al_llenar")
    antes = navegador.captura("antes_de_enviar")

    if dry_run:
        return ApplyResult(
            enviado=False, estado="dry_run", captura=antes,
            motivo=f"{llenados} de {len(campos)} campos llenados; no se envió (dry_run)",
        )
    if navegador.puede_ensayar and not _autorizado(confirmar, resumen):
        return _omitida(navegador, "rechazado por la persona antes del envío", antes)

    confirmacion = navegador.enviar()
    despues = navegador.captura("tras_enviar")
    _revisar_bloqueo(navegador, "tras_enviar")
    if not confirmacion.strip():
        return ApplyResult(
            enviado=False, estado="error", captura=despues,
            motivo="el portal no confirmó el envío: no se da por enviada",
        )
    return ApplyResult(enviado=True, estado="enviada", captura=despues, motivo=f"confirmación: {confirmacion.strip()[:120]}")


def _autorizado(confirmar: Confirmar | None, resumen: ResumenDeEnvio) -> bool:
    """Sin función de confirmación no hay envío real: la autorización humana es obligatoria."""
    return confirmar is not None and bool(confirmar(resumen))


def _omitida(navegador: NavegadorDePostulacion, motivo: str, captura: str | None = None) -> ApplyResult:
    return ApplyResult(enviado=False, estado="omitida", motivo=motivo, captura=captura or navegador.captura("omitida"))
