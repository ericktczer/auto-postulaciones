"""Fábrica de Chrome con Selenium. `selenium` solo se importa al llamar a `crear_driver`.

Perfil persistente: el login lo haces tú a mano la primera vez (`abrir_para_login`); aquí nunca se
guardan ni se escriben contraseñas. No se usan parches de anti-detección: si el portal pide una
verificación, el sistema se detiene (ver `bloqueos.py`).
"""
from __future__ import annotations

from pathlib import Path


def crear_driver(perfil_dir: Path, headless: bool = False):
    """Abre Chrome con un perfil persistente. Selenium Manager descarga el driver necesario."""
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options

    perfil_dir.mkdir(parents=True, exist_ok=True)
    opciones = Options()
    opciones.add_argument(f"--user-data-dir={perfil_dir.resolve()}")
    opciones.add_argument("--window-size=1280,900")
    if headless:
        opciones.add_argument("--headless=new")
    return webdriver.Chrome(options=opciones)


def abrir_para_login(perfil_dir: Path, url: str):
    """Abre el portal para que inicies sesión tú; cierra el navegador cuando termines."""
    driver = crear_driver(perfil_dir)
    driver.get(url)
    return driver
