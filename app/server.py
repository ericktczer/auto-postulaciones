"""Panel web local. Solo 127.0.0.1, sin CORS, con token CSRF en los POST."""
from __future__ import annotations

import hmac
import secrets

from flask import Flask, abort, redirect, render_template, request, session, url_for

from core.config import Settings, cargar_settings
from core.db import DB
from core.profile import PerfilInvalido, parsear_perfil

PESTANAS = {
    "ofertas": ("Ofertas", "jobs"),
    "cola": ("Cola de aprobación", None),
    "ejecucion": ("Ejecución", None),
    "historial": ("Historial", "applications"),
    "alertas": ("Alertas", "alerts"),
}


def crear_app(settings: Settings | None = None, db: DB | None = None) -> Flask:
    """Fábrica de la app; no abre navegador ni red al importarse."""
    config = settings or cargar_settings()
    base = db or DB(config.db_path)
    app = Flask(__name__)
    app.config["SECRET_KEY"] = secrets.token_hex(32)  # solo en memoria; no se guarda

    def token_csrf() -> str:
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return session["csrf"]

    app.jinja_env.globals.update(csrf_token=token_csrf, pestanas=PESTANAS)

    @app.before_request
    def verificar_csrf():
        if request.method == "POST":
            enviado = request.form.get("csrf", "")
            esperado = session.get("csrf", "")
            if not esperado or not hmac.compare_digest(enviado, esperado):
                abort(400, "Token CSRF inválido")

    @app.after_request
    def cabeceras(respuesta):
        respuesta.headers["X-Content-Type-Options"] = "nosniff"
        respuesta.headers["X-Frame-Options"] = "DENY"
        respuesta.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'unsafe-inline'"
        return respuesta

    @app.get("/")
    def inicio():
        return redirect(url_for("perfil"))

    @app.route("/perfil", methods=["GET", "POST"])
    def perfil():
        ruta = config.perfil_path
        errores: list[str] = []
        guardado = False
        if request.method == "POST":
            texto = request.form.get("yaml", "")
            try:
                parsear_perfil(texto)
                ruta.parent.mkdir(parents=True, exist_ok=True)
                ruta.write_text(texto, encoding="utf-8")
                guardado = True
            except PerfilInvalido as exc:
                errores = exc.errores
        else:
            texto = ruta.read_text(encoding="utf-8") if ruta.exists() else ""
        return render_template("perfil.html", activa="perfil", texto=texto,
                               errores=errores, guardado=guardado)

    @app.post("/alertas/<int:id_alerta>/resolver")
    def resolver_alerta(id_alerta: int):
        base.resolver_alerta(id_alerta)
        return redirect(url_for("tabla", pestana="alertas"))

    @app.get("/<pestana>")
    def tabla(pestana: str):
        if pestana not in PESTANAS:
            abort(404)
        titulo, nombre_tabla = PESTANAS[pestana]
        filas = base.listar(nombre_tabla) if nombre_tabla else []
        extra = None
        if pestana == "ejecucion":
            extra = {
                "Modo": config.modo.value,
                "Umbral de envío automático": config.umbral_auto,
                "Modelo de Claude": config.modelo_claude,
                "Envío real confirmado": "sí" if config.confirmo_envio_real else "no (auto se ejecuta como dry_run)",
                "ANTHROPIC_API_KEY definida": "sí" if config.api_key_configurada else "no",
                "Límites diarios": ", ".join(f"{k}: {v}" for k, v in config.limites_diarios.items()),
            }
        return render_template("tabla.html", activa=pestana, titulo=titulo, filas=filas, extra=extra)

    return app


def main() -> None:
    config = cargar_settings()
    crear_app(config).run(host=config.host, port=config.port, debug=False)


if __name__ == "__main__":
    main()
