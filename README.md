# auto-postulaciones

Automatizador de postulaciones de trabajo para México (LinkedIn, Indeed, Computrabajo, OCC).

- `docs/ANALISIS_REPOS.md`: análisis de los dos repos de referencia.
- `docs/PROMPT_AUTOMATIZADOR.md`: prompt para construir el sistema con Claude Code.

## ⚠️ Avisos

Indeed, Computrabajo, OCC y LinkedIn prohíben o restringen la automatización en sus términos de uso. El modo automático puede provocar CAPTCHAs, bloqueos de cuenta o postulaciones erróneas. El uso es bajo tu responsabilidad: empieza siempre con `dry_run`. Las claves van solo en variables de entorno, nunca en archivos.

## Estado

**Fase 1 (Base) completa:** config, modelos, perfil validado, SQLite, interfaz `JobSource` y panel mínimo. Aún no hay portales ni scoring.

## Uso

```powershell
uv venv .venv
uv pip install -r requirements.txt --python .venv\Scripts\python.exe
.venv\Scripts\python.exe -m pytest          # pruebas
.venv\Scripts\python.exe -m app.server      # panel en http://127.0.0.1:5000
```

Variables de entorno (ver `.env.example`): `ANTHROPIC_API_KEY`, `POSTULA_MODO` (`scan_only` | `dry_run` | `auto`; por defecto `dry_run`), `POSTULA_MODELO`, `POSTULA_UMBRAL`, `POSTULA_PORT`.

Tu perfil vive en `perfil/perfil.yaml` (ignorado por git). Los campos centrales son obligatorios (ver `core/profile.py`); los demás se conservan.

Dependencias: `requirements.in` → `requirements.txt` fijado con `uv pip compile`.
