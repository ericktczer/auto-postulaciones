"""Cliente de Claude (SDK oficial de Anthropic). `anthropic` solo se importa al construirlo."""
from __future__ import annotations

from typing import Protocol

from ai.prompts import BloqueSistema


class ErrorDeModelo(Exception):
    """El modelo no pudo dar un puntaje (red, credenciales, límite, rechazo, truncado)."""


class RechazoDelModelo(ErrorDeModelo):
    """El modelo declinó la solicitud (`stop_reason == "refusal"`)."""


class ModeloDePuntaje(Protocol):
    def completar(self, sistema: list[BloqueSistema], usuario: str, esquema: dict) -> str:
        """Devuelve el JSON (texto) que cumple `esquema`."""
        ...


class ClienteAnthropic:
    """Una sola llamada a `messages.create` con salida estructurada. Sin herramientas."""

    def __init__(self, modelo: str, max_tokens: int = 4000, esfuerzo: str = "medium", cliente=None):
        import anthropic

        self._anthropic = anthropic
        # Lee ANTHROPIC_API_KEY (u otra credencial del SDK) del entorno; nunca de archivos.
        self._cliente = cliente or anthropic.Anthropic()
        self._modelo = modelo
        self._max_tokens = max_tokens
        self._esfuerzo = esfuerzo

    def completar(self, sistema: list[BloqueSistema], usuario: str, esquema: dict) -> str:
        bloques = []
        for bloque in sistema:
            datos = {"type": "text", "text": bloque.texto}
            if bloque.cacheable:
                datos["cache_control"] = {"type": "ephemeral"}
            bloques.append(datos)
        try:
            respuesta = self._cliente.messages.create(
                model=self._modelo,
                max_tokens=self._max_tokens,
                system=bloques,
                messages=[{"role": "user", "content": usuario}],
                output_config={
                    "effort": self._esfuerzo,
                    "format": {"type": "json_schema", "schema": esquema},
                },
            )
        except self._anthropic.APIError as exc:
            # Solo el tipo: el mensaje del SDK podría incluir fragmentos de la petición.
            raise ErrorDeModelo(f"fallo de la API: {type(exc).__name__}") from None
        if respuesta.stop_reason == "refusal":
            raise RechazoDelModelo("el modelo declinó evaluar esta oferta")
        if respuesta.stop_reason == "max_tokens":
            raise ErrorDeModelo("respuesta truncada por max_tokens")
        texto = next((b.text for b in respuesta.content if b.type == "text"), None)
        if texto is None:
            raise ErrorDeModelo("la respuesta no trae texto")
        return texto
