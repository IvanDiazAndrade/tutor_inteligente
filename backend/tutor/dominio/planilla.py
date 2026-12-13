"""Revisión por planilla: la capa 4 (revision.py) en lote, para repartirla entre el equipo.

`exportar` escribe los problemas que esperan revisión en un YAML que se lee y se completa en
cualquier editor; `aplicar` lee las decisiones y aprueba o descarta cada problema con el nombre
de quien lo revisó. Una fila sin decisión o sin revisor no se toca.

Si la planilla trae una recomendación previa (`recomendacion_ia`), por ejemplo de una
pre-revisión asistida por IA, la decisión sigue siendo de la persona que firma, y el registro
lo deja explícito: `revisado_por` queda como "Nombre (con pre-revisión IA)".
"""

from collections import Counter
from pathlib import Path

import yaml
from sqlalchemy.orm import Session

from tutor.dominio.archivos import escribir_sin_perder
from tutor.dominio.revision import aprobar, descartar, pendientes
from tutor.dominio.verificacion import pasos_sin_verificar
from tutor.modelos import Ejercicio

DECISIONES = ("aprobar", "descartar")
# Lo que se completa después de exportar: si hay algo escrito, es trabajo de alguien.
CAMPOS_DE_REVISION = ("recomendacion_ia", "comentario_ia", "decision", "motivo", "revisor")
MARCA_IA = " (con pre-revisión IA)"
ENCABEZADO = """\
# Planilla de revisión de problemas verbales generados por el LLM (capa 4, CU-14).
#
# Para cada problema: resuélvelo tú antes de mirar la respuesta, revisa enunciado, nivel,
# pistas, errores comunes y tono, y completa los tres campos del final:
#
#   decision: aprobar o descartar   (vacío = no revisado; no se toca)
#   motivo:   obligatorio si descartas (si lo dejas vacío se usa el comentario_ia)
#   revisor:  tu nombre completo
#
# pasos_sin_verificar: pasos de la solución cuya cuenta el sistema no pudo leer (por ejemplo,
# "3 kg + 4 kg = 7 kg"). Calcúlalos tú.
#
# recomendacion_ia y comentario_ia son una pre-revisión asistida por IA: una sugerencia, no
# una decisión. Si firmas, la decisión es tuya y queda registrada como
# "Tu Nombre (con pre-revisión IA)".
#
# Aplicar: python -m tutor.dominio.revision aplicar <este archivo>
"""


def fila(e: Ejercicio) -> dict:
    return {
        "id": str(e.id),
        "unidad": e.unidad_id,
        "nivel": e.nivel,
        "triaje": e.veredicto_triaje or "sin triaje",
        "enunciado": e.enunciado,
        "respuesta": e.respuesta_final,
        "solucion": list(e.solucion_referencia),
        "pasos_sin_verificar": pasos_sin_verificar(e.solucion_referencia),
        "pistas": list(e.pistas),
        "errores_comunes": [
            f"{x['respuesta']} → {x['retroalimentacion']}" for x in e.errores_comunes
        ],
        **dict.fromkeys(CAMPOS_DE_REVISION),
    }


def exportar(sesion: Session, unidades: list[str] | None = None) -> list[dict]:
    """Los que esperan revisión, por unidad y nivel (los dudosos primero dentro de cada celda)."""
    lista = [e for e in pendientes(sesion) if not unidades or e.unidad_id in unidades]
    lista.sort(key=lambda e: (e.unidad_id, e.nivel, e.veredicto_triaje == "ok"))
    return [fila(e) for e in lista]


def _revision_perdida(anterior: dict, nueva: dict) -> bool:
    return any(anterior.get(c) and anterior[c] != nueva.get(c) for c in CAMPOS_DE_REVISION)


def escribir(filas: list[dict], ruta: Path, forzar: bool = False) -> None:
    """ValueError si la planilla que ya existe tiene otros problemas o algo escrito por quien
    la revisó."""
    escribir_sin_perder(ruta, ENCABEZADO, "problemas", filas, forzar, _revision_perdida)


def leer(ruta: Path) -> list[dict]:
    return yaml.safe_load(ruta.read_text(encoding="utf-8"))["problemas"]


def aplicar(sesion: Session, filas: list[dict]) -> tuple[Counter, list[str]]:
    """Aprueba o descarta según la planilla. Devuelve los conteos y los avisos por fila."""
    cuenta: Counter = Counter()
    avisos: list[str] = []
    for f in filas:
        corto = str(f.get("id", "?"))[:8]
        decision = (f.get("decision") or "").strip().lower()
        revisor = (f.get("revisor") or "").strip()
        if not decision:
            cuenta["sin decisión (no se tocan)"] += 1
            continue
        if decision not in DECISIONES:
            avisos.append(f"{corto}: decisión «{decision}» no válida (aprobar o descartar)")
            continue
        if not revisor:
            avisos.append(f"{corto}: tiene decisión pero no revisor; no se aplicó")
            continue
        ejercicio = sesion.get(Ejercicio, f["id"])
        if ejercicio is None:
            avisos.append(f"{corto}: no existe en esta base de datos")
            continue
        if ejercicio.estado != "verificado":
            cuenta[f"ya estaban {ejercicio.estado}"] += 1
            continue
        firma = revisor + (MARCA_IA if f.get("recomendacion_ia") else "")
        if decision == "aprobar":
            aprobar(sesion, ejercicio, firma)
            cuenta["aprobados"] += 1
        else:
            motivo = (f.get("motivo") or f.get("comentario_ia") or "").strip()
            if not motivo:
                avisos.append(f"{corto}: para descartar hay que dar un motivo")
                continue
            descartar(sesion, ejercicio, firma, motivo)
            cuenta["descartados"] += 1
    return cuenta, avisos
