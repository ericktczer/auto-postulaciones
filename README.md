# auto-postulaciones

Automatizador de postulaciones de trabajo para México (LinkedIn, Indeed, Computrabajo, OCC).

- `docs/ANALISIS_REPOS.md`: análisis de los dos repos de referencia.
- `docs/PROMPT_AUTOMATIZADOR.md`: prompt para construir el sistema con Claude Code.

## ⚠️ Avisos

Indeed, Computrabajo, OCC y LinkedIn prohíben o restringen la automatización en sus términos de uso. El modo automático puede provocar CAPTCHAs, bloqueos de cuenta o postulaciones erróneas. El uso es bajo tu responsabilidad: empieza siempre con `dry_run`. Las claves van solo en variables de entorno, nunca en archivos.

## Estado

**Fase 1 (Base) completa:** config, modelos, perfil validado, SQLite, interfaz `JobSource` y panel mínimo.

**Fase 2 (lectura de Computrabajo MX) completa, solo contra fixtures:** `sources/computrabajo.py` (parseo de resultados y detalle) y `core/pipeline.py` (`scan_only`). Aún no hay obtención de HTML en vivo ni envío.

**Fase 3 (scoring) completa, probada con un modelo simulado:** gates deterministas (`scoring/gates.py`), guard anti-injection (`ai/guard.py`), puntaje con Claude por rúbrica (`scoring/scorer.py`, `ai/`) y `ejecutar_scoring` en `core/pipeline.py`. Al modelo solo se envía una lista blanca de campos del perfil (nunca nombre, contacto, CV ni salario). Prueba en vivo opcional: `POSTULA_PRUEBA_EN_VIVO=1` (usa la API y cuesta).

**Fase 4 (materiales) completa, probada con modelos simulados:** `docs_gen/` genera CV y carta por oferta (DOCX) con auditoría factual en dos capas: un revisor LLM que no ve la oferta y una capa de código que elimina cifras y nombres propios que el perfil no respalda. Falla cerrado. Los archivos van a `data/materiales/` (ignorado por git; contiene tus datos).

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
