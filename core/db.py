"""SQLite: jobs, applications, materials, events, alerts."""
from __future__ import annotations

import csv
import sqlite3
from contextlib import closing
from pathlib import Path

from core.models import JobCard, JobPosting, dedupe_hash, dedupe_key

ESQUEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    dedupe_key TEXT NOT NULL UNIQUE,
    dedupe_hash TEXT NOT NULL,
    portal TEXT NOT NULL,
    job_id TEXT NOT NULL,
    titulo TEXT NOT NULL,
    empresa TEXT NOT NULL,
    url TEXT NOT NULL,
    ubicacion TEXT,
    descripcion TEXT DEFAULT '',
    salario_mxn_mensual INTEGER,
    modalidad TEXT,
    publicada_texto TEXT,
    publicada TEXT,
    puntaje INTEGER,
    razon TEXT,
    puntaje_detalle TEXT,
    estado TEXT NOT NULL DEFAULT 'nueva',
    creada TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_jobs_hash ON jobs(dedupe_hash);
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    modo TEXT NOT NULL,
    estado TEXT NOT NULL,
    motivo TEXT,
    captura TEXT,
    creada TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    cv_path TEXT,
    carta TEXT,
    respuestas TEXT,
    auditoria TEXT,
    creada TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    portal TEXT,
    tipo TEXT NOT NULL,
    detalle TEXT,
    creada TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY,
    portal TEXT,
    tipo TEXT NOT NULL,
    mensaje TEXT NOT NULL,
    captura TEXT,
    resuelta INTEGER NOT NULL DEFAULT 0,
    creada TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

TABLAS = ("jobs", "applications", "materials", "events", "alerts")


class DB:
    """Una conexión por operación (archivo) o una compartida (`:memory:`, para tests)."""

    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._mem = sqlite3.connect(":memory:") if self.path == ":memory:" else None
        with closing(self._conn()) as c:
            c.executescript(ESQUEMA)
            c.commit()

    def _conn(self):
        if self._mem is not None:
            self._mem.row_factory = sqlite3.Row
            return _NoClose(self._mem)
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        return c

    def existe(self, card: JobCard) -> bool:
        """True si la oferta ya está guardada (por id de portal o por título+empresa)."""
        h = dedupe_hash(card.titulo, card.empresa)
        with closing(self._conn()) as c:
            fila = c.execute(
                "SELECT 1 FROM jobs WHERE dedupe_key = ? OR dedupe_hash = ?",
                (dedupe_key(card.portal, card.job_id), h),
            ).fetchone()
        return fila is not None

    def insertar_job(self, card: JobCard, descripcion: str = "") -> bool:
        """True si es nueva; False si ya existía. Acepta JobCard o JobPosting."""
        if self.existe(card):
            return False
        posting = card if isinstance(card, JobPosting) else None
        with closing(self._conn()) as c:
            cur = c.execute(
                "INSERT OR IGNORE INTO jobs (dedupe_key, dedupe_hash, portal, job_id, titulo,"
                " empresa, url, ubicacion, descripcion, salario_mxn_mensual, modalidad,"
                " publicada_texto, publicada) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (dedupe_key(card.portal, card.job_id), dedupe_hash(card.titulo, card.empresa),
                 card.portal, card.job_id, card.titulo, card.empresa, card.url, card.ubicacion,
                 descripcion or (posting.descripcion if posting else ""),
                 posting.salario_mxn_mensual if posting else None,
                 posting.modalidad if posting else None, card.publicada_texto,
                 posting.publicada.isoformat() if posting and posting.publicada else None),
            )
            c.commit()
            return cur.rowcount == 1

    def cambiar_estado(self, id_interno: int, estado: str) -> None:
        self._ejecutar("UPDATE jobs SET estado = ? WHERE id = ?", (estado, id_interno))

    def guardar_materiales(self, id_interno: int, cv_path: str, carta: str, auditoria: str) -> None:
        self._ejecutar(
            "INSERT INTO materials (job_id, cv_path, carta, auditoria) VALUES (?,?,?,?)",
            (id_interno, cv_path, carta, auditoria),
        )

    def listar_por_estado(self, estado: str) -> list[dict]:
        with closing(self._conn()) as c:
            filas = c.execute("SELECT * FROM jobs WHERE estado = ? ORDER BY id", (estado,))
            return [dict(f) for f in filas]

    def actualizar_puntaje(self, id_interno: int, estado: str, razon: str,
                           puntaje: int | None = None, detalle: str | None = None) -> None:
        """Guarda el resultado de gates/puntaje y mueve la oferta de estado."""
        self._ejecutar(
            "UPDATE jobs SET estado = ?, razon = ?, puntaje = ?, puntaje_detalle = ? WHERE id = ?",
            (estado, razon, puntaje, detalle, id_interno),
        )

    def registrar_evento(self, tipo: str, detalle: str = "", portal: str | None = None) -> None:
        self._ejecutar("INSERT INTO events (portal, tipo, detalle) VALUES (?,?,?)",
                       (portal, tipo, detalle))

    def crear_alerta(self, tipo: str, mensaje: str, portal: str | None = None,
                     captura: str | None = None) -> None:
        self._ejecutar("INSERT INTO alerts (portal, tipo, mensaje, captura) VALUES (?,?,?,?)",
                       (portal, tipo, mensaje, captura))

    def _ejecutar(self, sql: str, params: tuple = ()) -> None:
        with closing(self._conn()) as c:
            c.execute(sql, params)
            c.commit()

    def listar(self, tabla: str, limite: int = 200) -> list[dict]:
        if tabla not in TABLAS:
            raise ValueError(f"tabla desconocida: {tabla}")
        with closing(self._conn()) as c:
            filas = c.execute(f"SELECT * FROM {tabla} ORDER BY id DESC LIMIT ?", (limite,))
            return [dict(f) for f in filas]

    def exportar_csv(self, tabla: str, destino: Path | str) -> int:
        filas = self.listar(tabla, limite=1_000_000)
        with open(destino, "w", newline="", encoding="utf-8") as f:
            if filas:
                w = csv.DictWriter(f, fieldnames=list(filas[0]))
                w.writeheader()
                w.writerows(filas)
        return len(filas)


class _NoClose:
    """Evita que `closing` cierre la conexión compartida en memoria."""

    def __init__(self, c: sqlite3.Connection):
        self._c = c

    def __getattr__(self, n):
        return getattr(self._c, n)

    def close(self):
        pass
