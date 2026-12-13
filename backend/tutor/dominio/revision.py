"""Revisión humana de los problemas verbales: capa 4 del pipeline (CU-14; modelo_dominio.md §8).

Herramienta de línea de comandos del revisor (casos_de_uso.md §4: sin pantallas de
administración en la app). Nada generado por el LLM llega a los estudiantes sin pasar por aquí.

    python -m tutor.dominio.revision generar                 # repone las celdas (necesita la clave)
    python -m tutor.dominio.revision generar --unidades 4B-OA7   # solo esas unidades
    python -m tutor.dominio.revision pendientes              # dudosos y sin triaje primero
    python -m tutor.dominio.revision mostrar <id>            # el ejercicio completo
    python -m tutor.dominio.revision aprobar <id> --revisor "Nombre"
    python -m tutor.dominio.revision descartar <id> --revisor "Nombre" --motivo "..."
    python -m tutor.dominio.revision descartados             # para auditar las capas 1 y 2
    python -m tutor.dominio.revision exportar planilla.yaml  # revisión en lote (planilla.py)
    python -m tutor.dominio.revision aplicar planilla.yaml   # aplica las decisiones firmadas

El <id> puede ser el UUID completo o sus primeros caracteres (los que muestra "pendientes").
`exportar` no reemplaza una planilla con decisiones escritas, salvo con --forzar. Si un comando no
pudo hacer lo que se le pidió, termina con un código distinto de 0.
"""

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import String, case, cast, select
from sqlalchemy.orm import Session

from tutor.dominio.verificacion import pasos_sin_verificar
from tutor.modelos import Ejercicio, Unidad


class NoEncontrado(Exception):
    pass


def pendientes(sesion: Session) -> list[Ejercicio]:
    """Los verificados que esperan revisión: primero los dudosos y los que no tuvieron triaje."""
    return list(
        sesion.scalars(
            select(Ejercicio)
            .where(Ejercicio.estado == "verificado")
            .order_by(case((Ejercicio.veredicto_triaje == "ok", 1), else_=0), Ejercicio.creado_en)
        )
    )


def buscar(sesion: Session, prefijo: str) -> Ejercicio:
    encontrados = sesion.scalars(
        select(Ejercicio).where(cast(Ejercicio.id, String).startswith(prefijo.lower()))
    ).all()
    if len(encontrados) != 1:
        raise NoEncontrado(
            f"{'Ningún' if not encontrados else 'Más de un'} ejercicio empieza con «{prefijo}»."
        )
    return encontrados[0]


def aprobar(sesion: Session, ejercicio: Ejercicio, revisor: str) -> None:
    if ejercicio.estado != "verificado":
        raise ValueError(f"Solo se aprueban ejercicios verificados (este está {ejercicio.estado}).")
    ejercicio.estado = "activo"
    ejercicio.revisado_por, ejercicio.revisado_en = revisor, datetime.now(UTC)
    sesion.commit()


def descartar(sesion: Session, ejercicio: Ejercicio, revisor: str, motivo: str) -> None:
    if ejercicio.estado not in ("verificado", "activo"):
        raise ValueError(f"Este ejercicio ya está {ejercicio.estado}.")
    # Uno activo que ya se sirvió se retira (conserva el historial); uno verificado, se descarta.
    ejercicio.estado = "retirado" if ejercicio.estado == "activo" else "descartado"
    ejercicio.motivo_descarte = f"revisión: {motivo}"
    ejercicio.revisado_por, ejercicio.revisado_en = revisor, datetime.now(UTC)
    sesion.commit()


def ficha(e: Ejercicio) -> str:
    """El ejercicio completo, como lo revisa una persona."""
    lineas = [
        f"{e.id}  ·  {e.unidad_id} nivel {e.nivel}  ·  {e.estado}"
        + (f"  ·  triaje: {e.veredicto_triaje}" if e.veredicto_triaje else "  ·  sin triaje"),
        "",
        f"ENUNCIADO: {e.enunciado}",
        f"RESPUESTA: {e.respuesta_final}  ({e.formato_respuesta})",
        "SOLUCIÓN:",
        *[f"  {i}. {paso}" for i, paso in enumerate(e.solucion_referencia, 1)],
        "PISTAS:",
        *[f"  {i}. {pista}" for i, pista in enumerate(e.pistas, 1)],
        "ERRORES COMUNES:",
        *[
            f"  · {err['respuesta']}: {err['causa']} → {err['retroalimentacion']}"
            for err in e.errores_comunes
        ],
    ]
    if e.fuente == "llm" and (sin_verificar := pasos_sin_verificar(e.solucion_referencia)):
        lineas.append(f"PASOS SIN VERIFICAR: {', '.join(map(str, sin_verificar))}")
    if e.motivo_descarte:
        lineas.append(f"MOTIVO DEL DESCARTE: {e.motivo_descarte}")
    return "\n".join(lineas)


def _linea(e: Ejercicio) -> str:
    triaje = e.veredicto_triaje or "sin triaje"
    return f"{str(e.id)[:8]}  {e.unidad_id:<8} N{e.nivel}  {triaje:<10}  {e.enunciado[:70]}"


def main(argumentos: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    analizador = argparse.ArgumentParser(prog="python -m tutor.dominio.revision")
    ordenes = analizador.add_subparsers(dest="orden", required=True)
    generar = ordenes.add_parser(
        "generar", help="genera y verifica problemas verbales (necesita la clave)"
    )
    generar.add_argument(
        "--unidades", nargs="+", metavar="OA", help="solo estas unidades (ej. 4B-OA7 5B-OA6)"
    )
    ordenes.add_parser("pendientes", help="lista los verificados que esperan revisión")
    ordenes.add_parser("descartados", help="lista los descartados por el pipeline o el revisor")
    mostrar = ordenes.add_parser("mostrar", help="muestra un ejercicio completo")
    mostrar.add_argument("id")
    aprobar_ = ordenes.add_parser("aprobar", help="pasa un verificado a activo")
    aprobar_.add_argument("id")
    aprobar_.add_argument("--revisor", required=True)
    descartar_ = ordenes.add_parser("descartar", help="descarta un verificado o retira un activo")
    descartar_.add_argument("id")
    descartar_.add_argument("--revisor", required=True)
    descartar_.add_argument("--motivo", required=True)
    exportar_ = ordenes.add_parser("exportar", help="escribe una planilla con los pendientes")
    exportar_.add_argument("archivo", type=Path)
    exportar_.add_argument("--unidades", nargs="+", metavar="OA")
    exportar_.add_argument(
        "--forzar", action="store_true", help="reemplaza la planilla aunque tenga decisiones"
    )
    aplicar_ = ordenes.add_parser("aplicar", help="aplica las decisiones de una planilla")
    aplicar_.add_argument("archivo", type=Path)
    args = analizador.parse_args(argumentos)

    from tutor.db import SessionLocal  # aquí y no arriba: las pruebas usan su propia sesión

    with SessionLocal() as sesion:
        try:
            _ejecutar(sesion, args)
        except (NoEncontrado, ValueError, OSError) as error:
            print(error)
            sys.exit(1)


def _exigir_unidades(sesion: Session, unidades: list[str] | None) -> None:
    """Un id mal escrito no puede terminar en «0 problemas» como si todo estuviera bien."""
    faltan = [u for u in unidades or [] if sesion.get(Unidad, u) is None]
    if faltan:
        raise ValueError(f"No existe la unidad {', '.join(faltan)}. Ejemplo: 4B-OA7.")


def _ejecutar(sesion: Session, args: argparse.Namespace) -> None:
    _exigir_unidades(sesion, getattr(args, "unidades", None))
    if args.orden == "generar":
        from tutor.dominio.verbales import reponer_verbales
        from tutor.llm.adaptador import get_adaptador

        resultado = reponer_verbales(sesion, get_adaptador(), unidades=args.unidades)
        if resultado.pospuesto and not (resultado.verificados or resultado.descartados):
            raise ValueError(
                "El LLM no está disponible (sin clave, sin presupuesto o con fallas): "
                "no se generó nada. El banco sigue sirviendo lo que tiene."
            )
        print(f"Verificados (esperan revisión): {resultado.verificados}.")
        print(f"Descartados por el pipeline: {resultado.descartados}.")
        for motivo in resultado.motivos:
            print(f"  · {motivo}")
        if resultado.en_descanso:
            print(
                "En descanso hasta mañana, por acumular descartes: "
                f"{', '.join(resultado.en_descanso)}."
            )
        if resultado.pospuesto:
            print("El LLM dejó de responder: el resto del lote queda para la próxima vez.")
    elif args.orden in ("exportar", "aplicar"):
        from tutor.dominio import planilla

        if args.orden == "exportar":
            filas = planilla.exportar(sesion, args.unidades)
            planilla.escribir(filas, args.archivo, args.forzar)
            print(f"{len(filas)} problemas en {args.archivo}.")
            return
        cuenta, avisos = planilla.aplicar(sesion, planilla.leer(args.archivo))
        for tipo, n in sorted(cuenta.items()):
            print(f"{tipo}: {n}")
        for aviso in avisos:
            print(f"  · {aviso}")
        if avisos:
            raise ValueError(f"Quedaron {len(avisos)} filas sin aplicar: corrígelas y repite.")
    elif args.orden == "pendientes":
        lista = pendientes(sesion)
        print(f"{len(lista)} ejercicios esperan revisión.")
        for e in lista:
            print(_linea(e))
    elif args.orden == "descartados":
        for e in sesion.scalars(
            select(Ejercicio)
            .where(Ejercicio.fuente == "llm", Ejercicio.estado.in_(("descartado", "retirado")))
            .order_by(Ejercicio.creado_en.desc())
        ):
            print(f"{_linea(e)}\n      motivo: {e.motivo_descarte}")
    elif args.orden == "mostrar":
        print(ficha(buscar(sesion, args.id)))
    elif args.orden == "aprobar":
        ejercicio = buscar(sesion, args.id)
        aprobar(sesion, ejercicio, args.revisor)
        print(f"Aprobado: {str(ejercicio.id)[:8]} ya está en rotación.")
    else:
        ejercicio = buscar(sesion, args.id)
        descartar(sesion, ejercicio, args.revisor, args.motivo)
        print(
            f"{'Retirado' if ejercicio.estado == 'retirado' else 'Descartado'}: "
            f"{str(ejercicio.id)[:8]}."
        )


if __name__ == "__main__":
    main()
