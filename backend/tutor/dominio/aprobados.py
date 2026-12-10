"""Problemas verbales aprobados por el equipo, como archivo del repositorio.

La revisión humana (revision.py, planilla.py) se hace en una base de datos; este módulo lleva
lo aprobado a datos/verbales_aprobados.yaml para que viaje con el código y se cargue en otra
base (Render) al arrancar, igual que el catálogo y las lecciones:

    python -m tutor.dominio.aprobados exportar     # base local -> archivo (después de revisar)
    python -m tutor.dominio.aprobados importar     # archivo -> base (en cada arranque)

Importar solo agrega los que faltan, con su mismo id y la firma de quien los aprobó. Nunca
modifica ni reactiva uno que ya existe: si en producción se retiró un problema, sigue retirado.
"""

import argparse
import sys
import uuid
from datetime import datetime
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutor.modelos import Ejercicio

RUTA_POR_DEFECTO = Path(__file__).resolve().parents[2] / "datos" / "verbales_aprobados.yaml"
ENCABEZADO = """\
# Problemas verbales generados por el LLM y aprobados por el equipo (capa 4, CU-14).
# Generado con: python -m tutor.dominio.aprobados exportar   (no editar a mano)
# Se cargan en cada arranque con: python -m tutor.dominio.aprobados importar
"""
CAMPOS = (
    "unidad_id",
    "nivel",
    "enunciado",
    "formato_respuesta",
    "respuesta_final",
    "regla_validacion",
    "solucion_referencia",
    "errores_comunes",
    "pistas",
    "lote_generacion",
    "version_prompt",
    "veredicto_triaje",
    "revisado_por",
)


def exportar(sesion: Session) -> list[dict]:
    activos = sesion.scalars(
        select(Ejercicio)
        .where(Ejercicio.fuente == "llm", Ejercicio.estado == "activo")
        .order_by(Ejercicio.unidad_id, Ejercicio.nivel, Ejercicio.creado_en)
    )
    return [
        {
            "id": str(e.id),
            **{campo: getattr(e, campo) for campo in CAMPOS},
            "revisado_en": e.revisado_en.isoformat() if e.revisado_en else None,
        }
        for e in activos
    ]


def escribir(filas: list[dict], ruta: Path = RUTA_POR_DEFECTO) -> None:
    cuerpo = yaml.safe_dump({"ejercicios": filas}, allow_unicode=True, sort_keys=False, width=100)
    ruta.write_text(ENCABEZADO + "\n" + cuerpo, encoding="utf-8")


def leer(ruta: Path = RUTA_POR_DEFECTO) -> list[dict]:
    if not ruta.exists():
        return []
    return yaml.safe_load(ruta.read_text(encoding="utf-8"))["ejercicios"] or []


def importar(sesion: Session, filas: list[dict]) -> int:
    """Agrega los que faltan. Devuelve cuántos agregó."""
    existentes = set(sesion.scalars(select(Ejercicio.id)))
    nuevos = 0
    for f in filas:
        ident = uuid.UUID(f["id"])
        if ident in existentes:
            continue
        revisado_en = f.get("revisado_en")
        sesion.add(
            Ejercicio(
                id=ident,
                fuente="llm",
                estado="activo",
                **{campo: f.get(campo) for campo in CAMPOS},
                revisado_en=datetime.fromisoformat(revisado_en) if revisado_en else None,
            )
        )
        nuevos += 1
    sesion.commit()
    return nuevos


def main(argumentos: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    analizador = argparse.ArgumentParser(prog="python -m tutor.dominio.aprobados")
    analizador.add_argument("orden", choices=("exportar", "importar"))
    analizador.add_argument("--archivo", type=Path, default=RUTA_POR_DEFECTO)
    args = analizador.parse_args(argumentos)

    from tutor.db import SessionLocal  # aquí y no arriba: las pruebas usan su propia sesión

    with SessionLocal() as sesion:
        if args.orden == "exportar":
            filas = exportar(sesion)
            escribir(filas, args.archivo)
            print(f"{len(filas)} problemas aprobados en {args.archivo}.")
        else:
            print(
                f"Problemas verbales aprobados agregados: {importar(sesion, leer(args.archivo))}."
            )


if __name__ == "__main__":
    main()
