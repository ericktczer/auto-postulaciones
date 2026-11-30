"""Render a DOCX. El encabezado (nombre, contacto) lo pone el código en local; nunca pasó por la API."""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.shared import Pt

from core.models import JobPosting
from core.profile import Perfil
from core.textos import plano
from docs_gen.modelos import SECCIONES_CV, MaterialesAuditados


def _contacto(perfil: Perfil) -> str:
    datos = (perfil.model_extra or {}).get("contacto")
    if not isinstance(datos, dict):
        return ""
    return " | ".join(str(v) for v in datos.values() if isinstance(v, str) and v.strip())


def _saludo(oferta: JobPosting) -> str:
    anonima = plano(oferta.empresa).startswith("importante empresa")
    return "Estimado equipo de reclutamiento:" if anonima else f"Estimado equipo de {oferta.empresa}:"


def texto_de_carta(perfil: Perfil, oferta: JobPosting, materiales: MaterialesAuditados) -> str:
    cuerpo = ["\n".join([] + [" ".join(linea.texto for linea in parrafo)]) for parrafo in materiales.parrafos]
    return "\n\n".join([_saludo(oferta), *cuerpo, f"Atentamente,\n{perfil.nombre}"])


def renderizar(perfil: Perfil, oferta: JobPosting, materiales: MaterialesAuditados, carpeta: Path) -> tuple[Path, Path]:
    """Escribe cv.docx y carta.docx en `carpeta` y devuelve sus rutas."""
    carpeta.mkdir(parents=True, exist_ok=True)
    return _escribir_cv(perfil, materiales, carpeta / "cv.docx"), _escribir_carta(
        perfil, oferta, materiales, carpeta / "carta.docx"
    )


def _escribir_cv(perfil: Perfil, materiales: MaterialesAuditados, ruta: Path) -> Path:
    documento = Document()
    documento.add_heading(perfil.nombre, level=0)
    contacto = _contacto(perfil)
    if contacto:
        documento.add_paragraph(contacto)
    por_clave = {s.clave: s for s in materiales.secciones}
    for clave, titulo in SECCIONES_CV.items():
        seccion = por_clave.get(clave)
        if seccion is None:
            continue
        documento.add_heading(titulo, level=1)
        for linea in seccion.lineas:
            if clave == "resumen":
                documento.add_paragraph(linea.texto)
            else:
                documento.add_paragraph(linea.texto, style="List Bullet")
    documento.save(ruta)
    return ruta


def _escribir_carta(perfil: Perfil, oferta: JobPosting, materiales: MaterialesAuditados, ruta: Path) -> Path:
    documento = Document()
    documento.styles["Normal"].font.size = Pt(11)
    documento.add_paragraph(_saludo(oferta))
    for parrafo in materiales.parrafos:
        documento.add_paragraph(" ".join(linea.texto for linea in parrafo))
    documento.add_paragraph("Atentamente,")
    documento.add_paragraph(perfil.nombre)
    documento.save(ruta)
    return ruta
