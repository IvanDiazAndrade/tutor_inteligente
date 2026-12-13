"""Banco de ejercicios: plantillas paramétricas registradas, aprobadas y reposición de celdas.

Uso (herramienta de línea de comandos del revisor, casos_de_uso.md §4):
    python -m tutor.dominio.banco registrar
    python -m tutor.dominio.banco aprobar 5B-OA4-div-resto --revisor "Nombre"
    python -m tutor.dominio.banco reponer

Una plantilla se aprueba una sola vez (modelo_dominio.md §8): desde ahí todo lo que genera
entra al banco como `activo`, sin revisión por ejercicio, porque es correcto por construcción.
Los problemas verbales del LLM tienen su propio camino: verbales.py los genera y revision.py los
aprueba uno a uno.
"""

import argparse
import random
import sys
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from tutor.db import SessionLocal
from tutor.dominio.plantillas import PLANTILLAS, EjercicioGenerado
from tutor.dominio.plantillas.base import huella
from tutor.modelos import Ejercicio, Plantilla

STOCK_OBJETIVO = 20  # paramétricos activos por celda unidad × nivel (modelo_dominio.md §5)
NIVELES = (1, 2, 3)
INTENTOS_POR_EJERCICIO = 20  # para evitar ejercicios repetidos dentro de una celda


def registrar_plantillas(sesion: Session) -> int:
    """Crea o actualiza las filas de `plantilla`. No toca la aprobación de las existentes,
    salvo que cambie la versión: una plantilla modificada debe aprobarse de nuevo."""
    for p in PLANTILLAS.values():
        sentencia = insert(Plantilla).values(id=p.id, unidad_id=p.unidad_id, version=p.version)
        sesion.execute(
            sentencia.on_conflict_do_update(
                index_elements=[Plantilla.id],
                set_={
                    "unidad_id": sentencia.excluded.unidad_id,
                    "version": sentencia.excluded.version,
                    "aprobada": Plantilla.aprobada
                    & (Plantilla.version == sentencia.excluded.version),
                },
            )
        )
    sesion.commit()
    return len(PLANTILLAS)


def aprobar_plantilla(sesion: Session, plantilla_id: str, revisor: str) -> int:
    """Aprueba la plantilla y devuelve cuántos ejercicios antiguos se retiraron.

    Si no estaba aprobada pero tiene ejercicios activos, cambió de versión: esos ejercicios
    conservan el defecto que se corrigió. Se retiran aquí y no al registrar, para que la unidad
    no quede vacía entre el despliegue y la aprobación. Después hay que reponer."""
    plantilla = sesion.get(Plantilla, plantilla_id)
    if plantilla is None:
        raise ValueError(f"No existe la plantilla {plantilla_id}; ejecuta primero 'registrar'.")
    retirados = 0
    if not plantilla.aprobada:
        retirados = sesion.execute(
            update(Ejercicio)
            .where(
                Ejercicio.plantilla_id == plantilla_id,
                Ejercicio.fuente == "parametrica",
                Ejercicio.estado == "activo",
            )
            .values(estado="retirado", motivo_descarte="versión anterior de la plantilla")
        ).rowcount
    plantilla.aprobada = True
    plantilla.aprobada_por = revisor
    plantilla.aprobada_en = datetime.now(UTC)
    sesion.commit()
    return retirados


def pendientes_de_aprobacion(sesion: Session) -> list[str]:
    """Plantillas del código que nadie ha aprobado, o que cambiaron desde su aprobación."""
    sin_aprobar = select(Plantilla.id).where(~Plantilla.aprobada).order_by(Plantilla.id)
    return [p for p in sesion.scalars(sin_aprobar) if p in PLANTILLAS]


def _a_fila(e: EjercicioGenerado, lote: str) -> Ejercicio:
    return Ejercicio(
        unidad_id=e.unidad_id,
        nivel=e.nivel,
        fuente="parametrica",
        estado="activo",
        enunciado=e.enunciado,
        representacion=e.representacion,
        formato_respuesta=e.formato_respuesta,
        respuesta_final=e.respuesta_final,
        regla_validacion=e.regla_validacion,
        solucion_referencia=e.solucion_referencia,
        errores_comunes=e.errores_comunes,
        pistas=e.pistas,
        plantilla_id=e.plantilla_id,
        lote_generacion=lote,
    )


def reponer_parametricos(
    sesion: Session, azar: random.Random | None = None, objetivo: int = STOCK_OBJETIVO
) -> dict[tuple[str, int], int]:
    """Completa cada celda unidad × nivel de las plantillas aprobadas hasta `objetivo`
    ejercicios paramétricos activos (los verbales van aparte: no les quitan lugar). Devuelve
    cuántos se agregaron por celda."""
    azar = azar or random.Random()
    lote = f"param-{datetime.now(UTC):%Y%m%d}"
    aprobadas = sesion.scalars(select(Plantilla).where(Plantilla.aprobada)).all()
    agregados: dict[tuple[str, int], int] = {}
    for fila in aprobadas:
        plantilla = PLANTILLAS.get(fila.id)
        if plantilla is None:
            continue  # registrada en la base pero ya no existe en el código
        for nivel in NIVELES:
            activos = sesion.execute(
                select(
                    Ejercicio.enunciado, Ejercicio.representacion, Ejercicio.regla_validacion
                ).where(
                    Ejercicio.unidad_id == fila.unidad_id,
                    Ejercicio.nivel == nivel,
                    Ejercicio.estado == "activo",
                    Ejercicio.fuente == "parametrica",
                )
            ).all()
            vistos = {huella(*fila_activa) for fila_activa in activos}
            faltan = objetivo - len(activos)
            nuevos = 0
            for _ in range(max(faltan, 0) * INTENTOS_POR_EJERCICIO):
                if nuevos == faltan:
                    break
                e = plantilla.instanciar(nivel, azar)
                clave = huella(e.enunciado, e.representacion, e.regla_validacion)
                if clave in vistos:
                    continue
                vistos.add(clave)
                sesion.add(_a_fila(e, lote))
                nuevos += 1
            if nuevos:
                agregados[(fila.unidad_id, nivel)] = nuevos
    sesion.commit()
    return agregados


def stock_por_celda(sesion: Session) -> dict[tuple[str, int], int]:
    filas = sesion.execute(
        select(Ejercicio.unidad_id, Ejercicio.nivel, func.count())
        .where(Ejercicio.estado == "activo", Ejercicio.fuente != "gold")
        .group_by(Ejercicio.unidad_id, Ejercicio.nivel)
    ).all()
    return {(u, n): c for u, n, c in filas}


def main(argumentos: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    analizador = argparse.ArgumentParser(prog="python -m tutor.dominio.banco")
    ordenes = analizador.add_subparsers(dest="orden", required=True)
    ordenes.add_parser("registrar", help="registra las plantillas del código en la base")
    aprobar = ordenes.add_parser("aprobar", help="aprueba una plantilla (revisión única)")
    aprobar.add_argument("plantilla")
    aprobar.add_argument("--revisor", required=True)
    ordenes.add_parser("reponer", help="completa las celdas de las plantillas aprobadas")
    args = analizador.parse_args(argumentos)

    with SessionLocal() as sesion:
        if args.orden == "registrar":
            print(f"Plantillas registradas: {registrar_plantillas(sesion)}.")
            if pendientes := pendientes_de_aprobacion(sesion):
                print(f"Pendientes de aprobación: {', '.join(pendientes)}.")
        elif args.orden == "aprobar":
            retirados = aprobar_plantilla(sesion, args.plantilla, args.revisor)
            agregados = reponer_parametricos(sesion)
            print(f"Plantilla {args.plantilla} aprobada por {args.revisor}.")
            print(f"Ejercicios retirados: {retirados}. Agregados: {sum(agregados.values())}.")
        else:
            agregados = reponer_parametricos(sesion)
            print(f"Ejercicios agregados: {sum(agregados.values())}.")
            for (unidad, nivel), cantidad in sorted(stock_por_celda(sesion).items()):
                print(f"  {unidad} nivel {nivel}: {cantidad} activos")


if __name__ == "__main__":
    main()
