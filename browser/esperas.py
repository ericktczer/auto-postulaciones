"""Pausas aleatorias entre acciones (el reloj y el azar se inyectan para poder probarlas)."""
from __future__ import annotations

import random
import time
from collections.abc import Callable


def pausa_aleatoria(
    rango: tuple[float, float],
    dormir: Callable[[float], None] = time.sleep,
    azar: Callable[[float, float], float] = random.uniform,
) -> float:
    """Duerme un tiempo al azar dentro de `rango` (segundos) y devuelve cuánto durmió."""
    segundos = azar(*rango)
    dormir(segundos)
    return segundos
