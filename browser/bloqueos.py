"""Detección de CAPTCHA, verificaciones de seguridad y límites del portal.

Solo detecta. Ante un bloqueo el sistema se detiene y avisa; nunca intenta resolverlo ni evadirlo.
Usa el texto VISIBLE (sin scripts) y solo iframes de desafío, no los badges invisibles de reCAPTCHA v3
que muchas páginas normales cargan.
"""
from __future__ import annotations

from bs4 import BeautifulSoup

from core.textos import plano

FRASES_DE_BLOQUEO = (
    "no soy un robot", "verifica que eres humano", "verifica que no eres un robot",
    "verificacion de seguridad", "actividad inusual", "trafico inusual", "acceso denegado",
    "demasiadas solicitudes", "has superado el limite", "cuenta restringida", "cuenta suspendida",
    "confirm you are human", "verify you are human", "unusual activity", "access denied",
    "too many requests", "checking your browser", "just a moment", "security check",
    "resuelve el captcha", "complete the captcha",
)
IFRAMES_DE_DESAFIO = ("recaptcha/api2/bframe", "hcaptcha.com/captcha", "challenges.cloudflare.com")


def detectar_bloqueo(html: str) -> str | None:
    """Motivo del bloqueo si la página parece un desafío o una restricción; si no, None."""
    sopa = BeautifulSoup(html, "lxml")
    for marco in sopa.find_all("iframe"):
        origen = str(marco.get("src") or "")
        if any(huella in origen for huella in IFRAMES_DE_DESAFIO):
            return "desafío CAPTCHA visible"
    for etiqueta in sopa(["script", "style", "noscript"]):
        etiqueta.decompose()
    texto = plano(sopa.get_text(" "))
    for frase in FRASES_DE_BLOQUEO:
        if frase in texto:
            return f"verificación o restricción del portal: «{frase}»"
    return None
