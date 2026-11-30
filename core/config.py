"""Configuración desde variables de entorno. Nunca lee ni imprime claves."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


class Modo(str, Enum):
    SCAN_ONLY = "scan_only"
    DRY_RUN = "dry_run"
    AUTO = "auto"


PORTALES = ("linkedin", "indeed", "computrabajo", "occ")
# Límites diarios conservadores por portal (configurables).
LIMITES_DIARIOS_DEFECTO = {"linkedin": 10, "indeed": 15, "computrabajo": 20, "occ": 20}


@dataclass(frozen=True)
class Settings:
    modo: Modo = Modo.DRY_RUN
    db_path: Path = RAIZ / "data" / "postulaciones.sqlite"
    perfil_path: Path = RAIZ / "perfil" / "perfil.yaml"
    modelo_claude: str = "claude-sonnet-5-5"
    umbral_auto: int = 75
    umbral_materiales: int = 60  # puntaje mínimo para gastar llamadas en CV y carta
    materiales_dir: Path = RAIZ / "data" / "materiales"
    # Envío real: además de `modo=auto` exige esta confirmación explícita (POSTULA_CONFIRMO_ENVIO_REAL=1).
    confirmo_envio_real: bool = False
    umbral_confianza_formulario: float = 0.75
    pausa_entre_postulaciones_s: tuple[float, float] = (20.0, 60.0)
    max_errores_seguidos: int = 3
    capturas_dir: Path = RAIZ / "screenshots"
    chrome_profile_dir: Path = RAIZ / "chrome_profile"
    lock_path: Path = RAIZ / "data" / "sesion.lock"
    host: str = "127.0.0.1"
    port: int = 5000
    limites_diarios: dict[str, int] = field(default_factory=lambda: dict(LIMITES_DIARIOS_DEFECTO))

    @property
    def api_key_configurada(self) -> bool:
        """Solo indica si la variable existe; nunca expone su valor."""
        return bool(os.environ.get("ANTHROPIC_API_KEY"))


def cargar_settings(env: dict[str, str] | None = None) -> Settings:
    e = os.environ if env is None else env
    modo = Modo(e.get("POSTULA_MODO", Modo.DRY_RUN.value))
    return Settings(
        modo=modo,
        db_path=Path(e["POSTULA_DB"]) if e.get("POSTULA_DB") else Settings.db_path,
        perfil_path=Path(e["POSTULA_PERFIL"]) if e.get("POSTULA_PERFIL") else Settings.perfil_path,
        modelo_claude=e.get("POSTULA_MODELO", Settings.modelo_claude),
        umbral_auto=int(e.get("POSTULA_UMBRAL", Settings.umbral_auto)),
        umbral_materiales=int(e.get("POSTULA_UMBRAL_MATERIALES", Settings.umbral_materiales)),
        port=int(e.get("POSTULA_PORT", Settings.port)),
        confirmo_envio_real=e.get("POSTULA_CONFIRMO_ENVIO_REAL") == "1",
    )
